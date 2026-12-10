# DOCX and PPTX image memory benchmarks

This change fixes ordinary DOCX's disposable per-occurrence image/base64
payloads. Ordinary PPTX is an unchanged regression control. It does **not**
implement extraction-enabled DOCX/PPTX or complete upstream issue #16.
Those paths remain in planning ticket **work-n87**, coordinated with XLSX
integration ticket **work-guu**. No push, PR publication, merge or upstream
issue closure is part of this delivery.

## Revisions and scope

- Base: `2ab0d8d83d5774d595cb48f19ad131fed7514f1e` (upstream/main).
- Frozen evidence: `212a775d577f3ebe4566d48d31e570ed91d35649`.
- Fix and real-document tests: `09acbd86b94b8070d171d8de064a0e1ee7cfb705`.
- Following commit: benchmark tooling/results/documentation only.

The frozen fixture directory still matches the evidence commit, including the
two inputs, two expected Markdown files and two baseline JSON reports. The
generator and opt-in test now share code with the scaling harness. This command
checks the frozen fixture directory:

```sh
git diff --exit-code 212a775 -- tests/fixtures/office_image_memory
```

The fix touches `docx_to_md.py`, adds `docx_images.py`, and adds
`tests/test_docx_image_references.py`. It does not change PPTX production code,
XLSX, shared test configuration, dependencies or the root README. Its paths
are disjoint from XLSX PR #18.

## Allocation diagnosis and contract

The source ZIP stores the shared 787,312-byte image once. Pinned MarkItDown
0.1.5's `DocxConverter.convert` calls Mammoth without forwarding an image
callback. Mammoth 1.11.0's `images.data_uri` opens, reads and base64-encodes the
image for every occurrence. MarkItDown's HTML Markdownifier then truncates
the URI to `data:<mime>;base64...`. Deduplicating that final output cannot
remove the earlier allocations. The observed DOCX RSS growth with occurrence
count supports this cause; ordinary PPTX does not take this base64 path.

The adapter supplies Mammoth's supported `convert_image` callback and returns
only `data:<mime>;base64,`. Mammoth still attaches each occurrence's alt text
and places its HTML element; the existing HTML converter produces the same
Markdown placeholder. The callback opens/closes the source member without
reading it, preserving missing-member and disabled external-image behavior.
There is no image decoding, base64 encoding or asset-byte cache in this path.

| Responsibility / boundary | Owner and preserved contract |
| --- | --- |
| CLI, folder traversal, output path, bool/error reporting | `docx_to_md.py`, unchanged public signatures |
| File/type detection and Markdown whitespace normalization | MarkItDown; only the ordinary DOCX adapter is registered, so failures cannot fall back to the expanding built-in DOCX backend |
| OMML math preprocessing | MarkItDown's existing `pre_process_docx` |
| Body/table/style/alt/placement interpretation | Mammoth, same `style_map` and default behavior |
| HTML-to-Markdown rendering | Existing MarkItDown `HtmlConverter`, unchanged options |
| Private preprocessed ZIP lifetime | One per conversion; explicitly closed on success and failure; caller stream remains caller-owned |
| Source asset storage/identity | Original ZIP members remain read-only; preprocessing reads each stored member once, independent of occurrence count |
| Extraction manifests, normalized assets, description calls | Absent on this branch; remain owned by the feature branch and work-n87 |

Flow: `convert_file → MarkItDown → ordinary DOCX adapter → math preprocessing
→ Mammoth + lightweight callback → existing HTML conversion → normalized
Markdown → caller output`. Errors still reach the existing `False`/stderr
boundary. The adapter rejects `keep_data_uris=True` rather than silently
presenting missing payloads as extracted images.

The structural regression uses the real 64-occurrence document. It forbids
Mammoth's default data-URI callback, counts media reads (exactly one during
ZIP preprocessing), checks all 64 intermediate image elements and limits
intermediate HTML to under 15 KB. Final Markdown matches the frozen bytes.
The intermediate therefore cannot contain 64 × 1,049,752 base64 bytes.

## Desktop results

Same macOS arm64 host, Python 3.13.0, dependencies and exact frozen inputs.
Each sample runs the real format `convert_file` in a fresh interpreter and
includes interpreter/import/native allocations in OS peak RSS. Runtime includes
converter imports and output writing. Output inspection occurs in the parent.
There are no provider calls.

Targets selected and recorded in `bw` **before implementation**:
DOCX **<200 MiB**, ordinary PPTX **<160 MiB**, exact output required. These
allow the approximately 130 MiB import baseline while demanding a substantial
DOCX reduction. The frozen README's illustrative limits were not changed.

Three alternating baseline/fixed runs after container image build completed:

| Format | Median RSS before → after | Median runtime before → after |
| --- | ---: | ---: |
| DOCX, 64 occurrences | 465.34 → 135.98 MiB | 0.818 → 0.478 s |
| Ordinary PPTX, 64 occurrences | 134.25 → 134.33 MiB | 0.470 → 0.467 s |

DOCX peak RSS falls 70.8%; runtime falls 41.5%. PPTX variation is negligible.
All six format pairs pass exact frozen output and fixture hashes; all fixed
samples pass both strict targets. Full samples and medians are in
`frozen-repeats.json`. `before/*.json` retain the initial pre-implementation
measurement; `after/*.json` retain a post-commit measurement taken during image
build activity. That run showed startup-time contention, motivating the
alternating samples instead of drawing timing conclusions from one run.

Scaling inputs are generated outside measurement. The generated 64-occurrence
inputs are byte-identical to the frozen files. Four additional distinct valid
PNG assets are each referenced four times in the distinct case. Every case
preserves all ordered before/after labels and image occurrences. Baseline/fixed
fixture, output and dependency hashes match in all ten cases.

| DOCX case | RSS before → after (MiB) | Runtime before → after (s) |
| --- | ---: | ---: |
| Shared × 1 | 139.70 → 131.55 | 0.447 → 0.439 |
| Shared × 16 | 218.23 → 132.39 | 0.524 → 0.442 |
| Shared × 32 | 304.83 → 133.48 | 0.618 → 0.451 |
| Shared × 64 | 471.39 → 134.78 | 0.816 → 0.471 |
| Four assets × 4 | 217.45 → 137.67 | 0.822 → 0.764 |

`scaling-before.json` and `scaling-after.json` contain these raw results.
An additional candidate run overlapping image-build work is retained as
`scaling-after-during-build.json`. PPTX scaling is recorded alongside DOCX:
its final peaks are 131.62–137.39 MiB, with no material runtime regression.
Startup/import timings vary; the alternating frozen samples provide the
primary runtime comparison.

## Controlled Linux experiment

Fresh Docker cgroup-v2 containers, Linux arm64, Python 3.13.18, Office backend
dependencies pinned through the unchanged `requirements.lock`. This is a
different platform from the desktop experiment; before/after comparisons are
within each platform. The validation image installs only the Office dependency
subset, not the full ZAQ application. Built image ID:
`sha256:ee08c4c1108fe00f532ef1b8ef84ddaadb90da5f9b16da814061a48665bc2a0b`.

Requested memory limit: 1,500,000,000 bytes. Kernel `memory.max`:
1,499,996,160 bytes after 4 KiB page rounding. `memory.swap.max=0`.
Preselected experiment target: total cgroup peak **<1,000,000,000 bytes**,
zero OOM/limit events, exact outputs. Isolated conversions were measured before
the concurrent run; there was no production workload.

| Linux isolated case | Worker RSS before → after | Runtime before → after |
| --- | ---: | ---: |
| DOCX, shared × 64 | 352.34 → 95.30 MiB | 0.561 → 0.273 s |
| Ordinary PPTX, shared × 64 | 93.49 → 91.93 MiB | 0.247 → 0.217 s |

The isolated containers each ran all ten scaling cases sequentially. Their
lifetime cgroup peaks were 336.55 MiB before and 91.77 MiB after. Per-worker OS
high-water RSS and 30 ms process-tree samples are recorded separately.

Three simultaneous fixed conversions (DOCX/PPTX/DOCX, 64 occurrences each):

- Cgroup peak: **204,472,320 bytes / 195.00 MiB**.
- Sampled summed worker/process-tree RSS peak: **286.86 MiB**.
- Per-worker OS RSS peaks: **93.73 / 94.52 / 95.50 MiB**.
- Per-worker runtimes including imports: **0.391 / 0.388 / 0.391 s**.
- Supervisor/container baseline: **10,059,776 bytes / 9.59 MiB**.
- `max`, `oom`, `oom_kill` events: **zero**; every output hash matches baseline.

Summed RSS can count shared library pages several times; cgroup accounting
measures charged memory and also includes the supervisor/cache. Samples can
miss short peaks, so worker OS high-water RSS and cgroup `memory.peak` are
retained. Cgroup peaks in the sequential reports are lifetime high-water marks,
not independently reset per case. No imports are subtracted from RSS.

The experiment leaves approximately 1.30 GB below the configured limit in
this harness. **Actual ZAQ application baseline/headroom is unmeasured**;
this is not a guarantee that its pod fits. No providers or application are
started by these scripts.

## Validation and reproduction

- Full regression suite: **254 passed, 2 skipped** (the opt-in frozen cases).
- Explicit frozen RSS/output benchmarks: **2 passed**; additionally all three
  alternating fixed runs pass both strict limits.
- Ten new real-document/structural cases: styles, math, mixed text/images,
  captions, Unicode/punctuation in alt text, PNG/JPEG MIME, table placement,
  distinct/repeated images, missing/disabled external images, failure output
  preservation, prepared-stream cleanup and no unsafe fallback. Ordinary PPTX
  also retains grouped-image alt text, tables, slide order and notes.
- `verify.py` checks complete case matrices, three repeats per stage, simultaneous
  worker grouping, input/output/dependency equality, strict local budgets and Linux
  cgroup limits and events. It matches scaling and container converter provenance
  to the corresponding desktop stage when both are available. Isolated and
  concurrent candidate containers must use the same revision and converter
  sources.

Run from the implementation checkout with the existing virtualenv:

```sh
git worktree add --detach /tmp/office-image-baseline 212a775
venv/bin/python benchmarks/office-image-memory/prepare_cases.py /tmp/office-image-scaling
mkdir -p /tmp/office-image-reports
venv/bin/python benchmarks/office-image-memory/measure.py --repo /tmp/office-image-baseline \
  --fixtures /tmp/office-image-scaling --output /tmp/office-image-reports/scaling-before.json
venv/bin/python benchmarks/office-image-memory/measure.py --repo . \
  --fixtures /tmp/office-image-scaling --output /tmp/office-image-reports/scaling-after.json
venv/bin/python benchmarks/office-image-memory/repeat_frozen.py \
  --baseline /tmp/office-image-baseline --candidate . \
  --output /tmp/office-image-reports/frozen-repeats.json
venv/bin/python -m pytest -q
venv/bin/python benchmarks/office-image-memory/verify.py --report-dir /tmp/office-image-reports
```

Run `venv/bin/python benchmarks/office-image-memory/verify.py` to check the committed
evidence. The alternating runs share one test harness and resolve the converter
from each selected checkout. The frozen test can also run directly using the
commands in the fixture README. Keep fresh reports outside the frozen directory.

```sh
docker build -f benchmarks/office-image-memory/container.Dockerfile -t office-image-memory-validation .
mkdir -p /tmp/office-image-container
docker run --rm --memory 1500000000 --memory-swap 1500000000 \
  -v "$PWD:/source:ro" -v /tmp/office-image-baseline:/baseline:ro \
  -v /tmp/office-image-scaling:/fixtures:ro -v /tmp/office-image-container:/reports \
  office-image-memory-validation python /source/benchmarks/office-image-memory/measure.py \
  --repo /baseline --fixtures /fixtures --output /reports/container-before.json \
  --revision 212a775d577f3ebe4566d48d31e570ed91d35649
# Run the same command in a NEW container with --repo /source,
# --output /reports/container-after.json and --revision "$(git rev-parse HEAD)".
# Then use another NEW container, add --concurrent and change the output to
# /reports/container-concurrent.json. Each container begins a fresh cgroup peak.
venv/bin/python benchmarks/office-image-memory/verify.py \
  --report-dir /tmp/office-image-reports --container-report-dir /tmp/office-image-container
```

To check container reports with the documented frozen baseline on their own,
pass only `--container-report-dir`. Use both directories when measuring a
different baseline or to check the container candidate against its desktop run.

## Remaining scope and risks

Read-only feature-branch inspection found `extract_office` calling conversion
with `keep_data_uris=True`, `_safe_labels` copying OOXML to protect alt text,
`_pptx_input` substituting malformed images, and `Extraction.rewrite` decoding
data URIs and rescanning the full Markdown prefix for every image's slide.
`Extraction.asset` owns source-SHA identity and normalized disk assets;
`office_pipeline.describe_office` owns unique-asset provider calls and temporary
directory cleanup. None of these modules exists on this main-derived branch.

Work-n87 must integrate lightweight source references there before decoding or
encoding, keep per-occurrence alt/placement/slide/order/source MIME and error
metadata, use a monotonic slide-marker cursor, preserve groups/notes/tables,
and prove unique assets and unique stub-provider calls at all scaling counts.
It must coordinate with work-guu/PR #18 for XLSX and measure the actual ZAQ
consumer baseline under concurrency. Ordinary PPTX results cannot prove the
extraction-enabled path is fixed. Upstream #16 remains open.

This ordinary adapter still uses MarkItDown's in-memory ZIP preprocessing,
which holds unique package members and a rewritten ZIP. Unique-asset bytes,
large text/DOMs and image pixel/cumulative budgets are not bounded by this
change. Pixel/cumulative budgets belong to upstream #17. The adapter imports
pinned MarkItDown implementation modules, so dependency upgrades must rerun
the real-package compatibility and allocation tests.
