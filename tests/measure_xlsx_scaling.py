"""Manual scaling evidence; generation and exact validation stay outside workers.

Example: venv/bin/python tests/measure_xlsx_scaling.py --fixtures-dir /tmp/xlsx-scale
    --report /tmp/xlsx-scale.json
Use --module-dir to measure an extracted baseline module with the same inputs.
"""

import argparse
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
import subprocess
import sys

from test_xlsx_memory import WORKER


ROOT = Path(__file__).resolve().parents[1]
CASES = {"10000x10": (1, 10_000), "30000x10": (1, 30_000),
         "60000x10": (1, 60_000), "3sheets-10000x10": (3, 10_000)}


def make_fixture(path, sheets, rows):
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    for number in range(sheets):
        sheet = workbook.create_sheet(f"Sheet{number + 1}")
        sheet.append([f"column-{column}" for column in range(10)])
        for row in range(rows):
            sheet.append([f"item-{row}-{column}" for column in range(10)])
    workbook.save(path)
    workbook.close()


def expected_lines(sheets, rows):
    for number in range(sheets):
        if number:
            yield "\n"
        yield f"## Sheet{number + 1}\n"
        yield "| " + " | ".join(f"column-{column}" for column in range(10)) + " |\n"
        yield "| " + " | ".join("---" for _ in range(10)) + " |\n"
        for row in range(rows):
            ending = " |" if number == sheets - 1 and row == rows - 1 else " |\n"
            yield "| " + " | ".join(f"item-{row}-{column}" for column in range(10)) + ending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    artifacts = ROOT / ".benchmark-results/work-hb3"
    parser.add_argument("--fixtures-dir", type=Path, default=artifacts / "scaling-fixtures")
    parser.add_argument("--module-dir", type=Path, default=ROOT)
    parser.add_argument("--revision", help="Revision of an extracted baseline module")
    parser.add_argument("--report", type=Path, default=artifacts / "scaling.json")
    args = parser.parse_args()
    args.fixtures_dir.mkdir(parents=True, exist_ok=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    report = {"revision": args.revision or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
    ).strip(), "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (args.module_dir / "xlsx_to_md.py", args.module_dir / "xlsx_tables.py") if path.exists()},
        "cases": {}}
    for name, (sheets, rows) in CASES.items():
        source = args.fixtures_dir / f"{name}.xlsx"
        if not source.exists():
            make_fixture(source, sheets, rows)
        output = args.fixtures_dir / f"{name}.md"
        result = subprocess.run([sys.executable, "-c", WORKER, str(source), str(output)],
                                cwd=args.module_dir, capture_output=True, text=True, timeout=180)
        assert result.returncode == 0, result.stdout + result.stderr
        metrics = json.loads(result.stdout)
        with output.open(encoding="utf-8") as actual:
            for number, (line, expected) in enumerate(zip_longest(actual, expected_lines(sheets, rows)), 1):
                assert line == expected, (name, number, line, expected)
        metrics.update({"fixture_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                        "output_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                        "input_bytes": source.stat().st_size, "output_bytes": output.stat().st_size,
                        "exact_output": True})
        report["cases"][name] = metrics
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(name, metrics["peak_rss_mib"], metrics["elapsed_seconds_including_import"], flush=True)


if __name__ == "__main__":
    main()
