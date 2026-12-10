# XLSX benchmark tools

Run these commands from the repository root with the project virtualenv.
Generated measurements and review reports belong in ignored local directories,
planning attachments, or external artifacts. No generated results, including
historical baselines, are retained in this code repository. Historical work-hb3
reports are attached to Beadwork issue `work-2si.4` in `workspace-planning`.

## Acceptance check

```sh
XLSX_MEMORY_CHECK=target venv/bin/python -m pytest tests/test_xlsx_memory.py -q -s
```

This writes `.benchmark-results/xlsx-memory/target.json` by default. Set
`XLSX_MEMORY_REPORT=/absolute/path/target.json` to choose another destination;
parent directories are created. Each report records the committed HEAD and
converter source hashes, so a dirty source tree can be identified. Archive
reports with their environment and source revision in planning or external
artifacts; CI runs should upload them as CI artifacts.

The test requires peak RSS **<90 MiB** in a fresh interpreter, including imports,
and compares every published byte with the independent pre-fix correctness
oracle. The acceptance, scaling and container runners share a fresh-process
worker that reports `peak_rss_bytes` and receives the converter module directory
explicitly. Fixture setup and output checks happen outside the measured process.
See [the benchmark contract](../../tests/fixtures/xlsx_memory_benchmark.md).

## Scaling and baseline diagnosis

```sh
venv/bin/python tests/measure_xlsx_scaling.py
```

Scaling runs default to `.benchmark-results/xlsx-memory/scaling-fixtures/` and
`.benchmark-results/xlsx-memory/scaling.json`. Override them with `--fixtures-dir`
and `--report`. Relative fixture paths resolve from the caller's directory.
The runner generates inputs outside the measured workers and
checks all output lines against a separate deterministic contract. It covers
10k, 30k and 60k rows and three worksheets.

To measure the actual compatibility base with the same dependencies:

```sh
mkdir -p .benchmark-results/xlsx-memory/base
git show 2ab0d8d83d5774d595cb48f19ad131fed7514f1e:xlsx_to_md.py > .benchmark-results/xlsx-memory/base/xlsx_to_md.py
venv/bin/python tests/measure_xlsx_scaling.py \
  --fixtures-dir .benchmark-results/xlsx-memory/scaling-fixtures \
  --module-dir .benchmark-results/xlsx-memory/base \
  --revision 2ab0d8d83d5774d595cb48f19ad131fed7514f1e \
  --report .benchmark-results/xlsx-memory/scaling-before.json
venv/bin/python benchmarks/xlsx-memory/profile_baseline.py \
  .benchmark-results/xlsx-memory/base/xlsx_to_md.py \
  --revision 2ab0d8d83d5774d595cb48f19ad131fed7514f1e
```

`profile_baseline.py` records cumulative OS high-water marks at imports,
DataFrame loading, HTML generation and Markdown conversion. Its default report
is `.benchmark-results/xlsx-memory/baseline-stages.json`; use `--report` to relocate
it. These instrumented stages are diagnostic, not an allocation breakdown or
an acceptance run. Compare runs with the same interpreter, dependencies,
fixture and hardware. Baseline mode in `test_xlsx_memory.py` deliberately checks
the old **>600 MiB** reproduction and is only for an old checkout; target mode
is the current acceptance check.

## Compatibility regressions

`tests/test_xlsx_epic_regressions.py` creates real workbooks and checks published
bytes against expectations captured from the actual compatibility base. To run
those same assertions against the extracted base above with the same packages:

```sh
venv/bin/python - <<'PY'
import importlib.util
import sys
import pytest

path = ".benchmark-results/xlsx-memory/base/xlsx_to_md.py"
spec = importlib.util.spec_from_file_location("xlsx_to_md", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
sys.modules["xlsx_to_md"] = module
raise SystemExit(pytest.main(["tests/test_xlsx_epic_regressions.py", "-q"]))
PY
venv/bin/python -m pytest tests/test_xlsx_epic_regressions.py \
  tests/test_xlsx_review_regressions.py tests/test_xlsx_compatibility.py -q
```

The first command uses the base for both direct conversion and CLI subprocesses;
the second uses the current checkout. Neither regenerates expected output.

## Optional container experiment

```sh
docker build -f benchmarks/xlsx-memory/container.Dockerfile \
  -t xlsx-memory-validation benchmarks/xlsx-memory
mkdir -p .benchmark-results/xlsx-memory/container
docker run --rm --memory=768m --memory-swap=768m \
  -v "$PWD:/source:ro" \
  -v "$PWD/.benchmark-results/xlsx-memory/container:/results" \
  xlsx-memory-validation python benchmarks/xlsx-memory/measure_container.py \
  "$(git rev-parse HEAD)" --report /results/container.json
```

The container runner requires cgroup v2 and records three concurrent workers,
whole-cgroup peak and OOM counters. It checks each output against the same
independent oracle and writes to `/results/container.json` by default. Mount a
writable artifact directory there or specify another writable `--report` path.

This experiment uses a standalone pinned Python image. It does not measure the
actual Office image, ZAQ consumer baseline, provider calls or image-enabled
conversion. Those integration checks remain Beadwork `work-guu`; these tools
do not establish upstream issue #15's full deployment acceptance.
