# work-hb3 XLSX memory results

Implementation: `8bceffabe2fab4f7ff1fc4275caf91648e3748fc` on
`fix/issue-15-xlsx-memory`, following frozen benchmark commit `dd6928c`.
Benchmark evidence is committed separately from production changes. The original
baseline and all six frozen benchmark files remain unchanged. Candidate reports
were refreshed after the review fixes in `8bceffa`.

## Acceptance result

| Same frozen 30,000 x 10 workbook | Peak process RSS | Time including imports |
| --- | ---: | ---: |
| Recorded pre-fix (`dd6928c`) | 648.19 MiB | 14.28 s |
| Final implementation (`8bceffa`) | **49.55 MiB** | **6.47 s** |
| Original frozen baseline, for reference | 691.58 MiB | 14.69 s |

The strict **<90 MiB** target passed with the unchanged benchmark and interpreter.
Compared with the recorded pre-fix run, peak RSS is reduced by 92.4%
and conversion runs about 2.21x faster on the same environment.
Both runs validate all 300,000 cells and full output bytes outside the measured
process. Output remains **4,449,083 bytes**, SHA-256
`549867921d4a0fc3f8f2235fc5d8ffcd565e14919dbe0a4c1b397b976c4b02eb`.
Fixture SHA-256:
`3202e7b3a91edb18161b0a7c2ff033485a14f282c361da46d84e5831ebfecaef`.

See [before.json](before.json) and [target.json](target.json) for complete
environment, revisions, dependency versions, hashes, and sizes. The preserved
original baseline remains at `tests/fixtures/xlsx_memory_baseline.json`.
macOS arm64, Python 3.13.0, and dependency versions were the same before/after.
OS lifetime high-water marks include interpreter startup, imports, and native
allocations; nothing is subtracted. Results are single runs, not confidence
intervals or production memory bounds.

## Change and diagnosis

`xlsx_tables.write_xlsx_markdown` uses openpyxl with `read_only=True`,
`data_only=True`, and `keep_links=False`. A first pass retains only column
summaries, headers, and used ranges; a second pass emits Markdown incrementally.
It preserves column-dependent NA/type/float/date handling without keeping
worksheet rows, DataFrames, HTML/DOM trees, or whole-document strings.
Sheets are processed in workbook order. Workbook/input streams close reliably.
`convert_file` renders into a file inside a private temporary directory beside the destination,
then replaces the destination only after success and cleans up on failure. It
preserves existing destination permissions and uses normal umask permissions for
new files. XLS/CSV
retain the MarkItDown backend, imported and initialized on first legacy use.

Diagnostic measurements on the initial implementation (`0276fcc`) showed
import-only memory dropping from 124.375 MiB / 0.8646 s to
20.125 MiB / 0.0350 s for `import xlsx_to_md`. A diagnostic tracemalloc run on
the small characterization workbook retained 56.47 MiB of Python allocations
in the original path (62.43 MiB traced peak); import machinery dominated,
with openpyxl and python-pptx descriptors among the largest named allocations.
This is not total RSS and was not used for the acceptance result.

An instrumented baseline run in [baseline-stages.json](baseline-stages.json)
records cumulative OS peaks: **125.05 MiB** after MarkItDown initialization,
**151.36 MiB** after loading DataFrames, **203.16 MiB** after generating HTML,
and **641.48 MiB** after parsing/converting that HTML. These are high-water
marks, not live retained sizes or independently additive allocations.

## Scaling

Fresh worker processes measured the same deterministic inline-string workbooks
before and after. Generation and line-by-line exact output validation happen
outside the workers. Fixture hashes, output hashes, and sizes match across each
pair. The generated 30k workbook has the same output as the frozen fixture but
a different XLSX ZIP hash. No measured workloads ran concurrently on the host.

| Input | Before RSS | After RSS | Before time | After time |
| --- | ---: | ---: | ---: | ---: |
| 10k rows x 10 | 300.17 MiB | 46.75 MiB | 5.46 s | 2.23 s |
| 30k rows x 10 | 629.67 MiB | 49.55 MiB | 14.91 s | 6.41 s |
| 60k rows x 10 | 1,090.27 MiB | 53.19 MiB | 29.60 s | 12.67 s |
| 3 sheets, each 10k rows x 10 | 354.30 MiB | 48.44 MiB | 14.25 s | 6.38 s |

Raw records: [scaling-before.json](scaling-before.json),
[scaling-after.json](scaling-after.json). The baseline module was extracted
with `git show dd6928c:xlsx_to_md.py`; candidate source file hashes are recorded
in the after report. No material throughput regression was observed.

## Compatibility and failure validation

`venv/bin/python -m pytest -q`: **263 passed, 1 skipped**. The skip is the
explicitly opt-in RSS test, run separately in target mode: **1 passed**.
The full run includes existing DOCX, PPTX, PDF/boundary, dependency-lock,
pipeline, image, and cleanup regressions. External PDF loader/provider calls in
existing tests are mocked; this does not claim a new real Java/provider run.

`tests/test_xlsx_compatibility.py` creates small real workbooks and compares
exact bytes with the pinned pre-fix MarkItDown backend. Covered cases include
multiple and hidden sheets; duplicate/blank/error/typed headers and generated
name collisions; blank and ragged rows; Unicode; literal HTML/entities; pipes,
asterisks, underscores, backslashes, whitespace and control characters; numeric
strings, integer/float/scientific output, booleans and missing values; dates,
fractional dates, early years, times and positive/negative durations; cached
numeric/string/boolean/date formulas and uncached formulas; empty/header-only,
image-only, styled-empty ranges and populated chartsheets. No live providers run.

Existing mocked CLI/folder tests were adapted to the streaming writer seam;
behavior assertions remain. Real success/failure tests exercise XLSX and CSV
folder dispatch, unchanged XLS/CSV MarkItDown calls, corrupt XLSX, mid-write
failure, failed publication, preservation of existing destinations, workbook
closure, temporary cleanup, and mixed successful/failed siblings.

The three independent review regressions are covered by unchanged tests in
`tests/test_xlsx_review_regressions.py`: numeric precision, Unicode digit
identifiers, and existing/new output file permissions. All pass after `8bceffa`.

There are no intentional output differences in these characterized cases.
Pre-existing unescaped pipes, literal body control-character escapes, cached
formula semantics, and ignored ordinary-path images/chartsheets are retained.
See [review.md](review.md) for responsibilities, contracts, state ownership,
review findings and their resolutions, and coverage limits.

All six benchmark files introduced in `dd6928c` compare unchanged with:

```sh
git diff --exit-code dd6928c -- tests/test_xlsx_memory.py \
  tests/make_xlsx_memory_fixture.py \
  tests/fixtures/xlsx_memory_30000x10.xlsx \
  tests/fixtures/xlsx_memory_30000x10.expected.md \
  tests/fixtures/xlsx_memory_baseline.json \
  tests/fixtures/xlsx_memory_benchmark.md
```

## Controlled Linux concurrency experiment

[container.json](container.json) records **three concurrent ordinary XLSX
conversions** under a requested **1,500,000,000-byte** cgroup limit, no swap and
no network. The kernel rounded the limit to **1,499,996,160 bytes**.
The total cgroup peak was **116,781,056 bytes (111.37 MiB)**, including the
supervisor, workers and charged page cache. Supervisor baseline was
**8,851,456 bytes (8.44 MiB)**. No max/oom/oom_kill event occurred; all three
outputs matched the frozen expected hash and size. All jobs completed in
**4.84 s**; individual process peaks were approximately **48.4–48.7 MiB**.

This is a purpose-built ordinary-path experiment, not the actual ZAQ consumer.
The fresh image uses Linux aarch64/Python 3.13.18 with openpyxl 3.1.5,
numpy 2.5.3, lxml 6.1.3 and et-xmlfile 2.0.0. It omits unrelated application
packages, MarkItDown and provider imports. Its Python/platform differ from
the macOS acceptance environment, so its timings are not a before/after pair.
No actual consumer baseline was measured; `consumer_baseline_bytes` is null.

Reproduce from this repository:

```sh
docker build -f benchmarks/work-hb3/container.Dockerfile \
  -t work-hb3-xlsx-validation benchmarks/work-hb3
docker run --rm --network none --memory 1500000000 --memory-swap 1500000000 \
  --env PYTHONDONTWRITEBYTECODE=1 --volume "$PWD:/source:ro" \
  work-hb3-xlsx-validation python benchmarks/work-hb3/measure_container.py \
  8bceffabe2fab4f7ff1fc4275caf91648e3748fc
```

## Remaining gaps and follow-up

**work-guu** tracks the Office image integration and actual consumer validation
needed for upstream issue #15. This branch has no `office_images.py` or newer
Office image-description route. Reuse the helper for that path, retain image
placement/descriptions/references, keep imports lazy and avoid accumulating the
full document. Add table-plus-image compatibility tests with stubbed providers
and measure that path separately. Then validate three concurrent representative
jobs in the actual ZAQ consumer under its limit, recording the consumer baseline
and cgroup peaks separately. The ordinary results do not close upstream #15.

Shared-string-heavy workbooks, large style/workbook metadata, unusual Excel
encodings and the full space of pandas inference/formatting remain outside
demonstrated compatibility/RSS coverage. openpyxl can retain shared strings and
metadata, so the implementation does not promise constant memory. A process
that has already imported unrelated converters keeps their import overhead.
Atomic publication covers ordinary exceptions, not fsync/power-loss recovery.

## Local reproduction

```sh
XLSX_MEMORY_CHECK=target XLSX_MEMORY_REPORT=/tmp/work-hb3-target.json \
  venv/bin/python -m pytest tests/test_xlsx_memory.py -q -s
venv/bin/python -m pytest tests/test_xlsx_to_md.py tests/test_xlsx_compatibility.py -q
venv/bin/python -m pytest -q
venv/bin/python tests/measure_xlsx_scaling.py \
  --fixtures-dir /tmp/work-hb3-scaling --report /tmp/work-hb3-scaling.json
```

For a baseline scaling run, extract `dd6928c:xlsx_to_md.py` into a separate
directory and add `--module-dir <directory> --revision dd6928c` to the last
command, reusing the same fixtures directory. Do not overwrite frozen evidence
or run baseline mode as a required passing check after the fix.
