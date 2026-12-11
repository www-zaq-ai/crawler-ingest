"""Opt-in issue #15 benchmark: XLSX_MEMORY_CHECK=baseline or target."""

import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from xlsx_memory_helpers import environment_metadata


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/xlsx_memory_30000x10.xlsx"
EXPECTED = ROOT / "tests/fixtures/xlsx_memory_30000x10.expected.md"
WORKER = ROOT / "benchmarks/xlsx-memory/measure_worker.py"


def test_xlsx_peak_rss(tmp_path):
    mode = os.environ.get("XLSX_MEMORY_CHECK")
    if mode is None:
        pytest.skip("Set XLSX_MEMORY_CHECK=baseline or target to run the RSS benchmark")
    assert mode in {"baseline", "target"}, "Invalid XLSX_MEMORY_CHECK"
    if sys.platform not in {"darwin", "linux"}:
        pytest.skip("RSS units are supported on macOS and Linux only")

    output = tmp_path / "converted.md"
    result = subprocess.run(
        [sys.executable, str(WORKER), str(ROOT), str(FIXTURE), str(output)],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    report.update(environment_metadata())
    report.update({
        "mode": mode,
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
        ).strip(),
        "source_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                          for name in ("xlsx_to_md.py", "xlsx_tables.py")
                          if (ROOT / name).exists()},
        "fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "input_bytes": FIXTURE.stat().st_size,
        "output_bytes": output.stat().st_size,
        "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    })
    # Save evidence even if the requested threshold fails.
    evidence = json.dumps(report, indent=2) + "\n"
    print(evidence)
    report_path = Path(os.environ.get(
        "XLSX_MEMORY_REPORT", ROOT / ".benchmark-results/xlsx-memory" / f"{mode}.json",
    ))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(evidence, encoding="utf-8")

    # Prevent an empty, truncated, or dropped-row output from satisfying the target.
    lines = output.read_text(encoding="utf-8").splitlines()
    assert "## Sheet1" in lines
    rows = [line for line in lines if line.startswith("| item-")]
    assert len(rows) == 30_000
    for index, line in enumerate(rows):
        assert [cell.strip() for cell in line.split("|")[1:-1]] == [
            f"item-{index}-{column}" for column in range(10)
        ]
    # Frozen pre-fix output: include headers, separators, whitespace, ordering,
    # and end-of-file, not only the data cells. Compare outside the worker so
    # reading the expected file cannot inflate measured converter RSS.
    with output.open("rb") as actual, EXPECTED.open("rb") as expected:
        for number, (actual_line, expected_line) in enumerate(
            zip_longest(actual, expected), start=1,
        ):
            assert actual_line == expected_line, (
                f"Markdown differs from the expected file at line {number}: "
                f"expected {expected_line!r}, got {actual_line!r}"
            )
    if mode == "baseline":
        assert report["peak_rss_bytes"] > 600 * 1024**2, evidence
    else:
        assert report["peak_rss_bytes"] < 90 * 1024**2, evidence
