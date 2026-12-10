"""Exercise scaling workers launched from a different working directory."""

import json
from shutil import copyfile
import sys

import measure_xlsx_scaling


def test_scaling_resolves_relative_fixtures_from_caller(tmp_path, monkeypatch):
    module_dir = tmp_path / "worker"
    module_dir.mkdir()
    for name in ("xlsx_to_md.py", "xlsx_tables.py"):
        copyfile(measure_xlsx_scaling.ROOT / name, module_dir / name)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(measure_xlsx_scaling, "CASES", {"small": (1, 2)})
    monkeypatch.setattr(sys, "argv", [
        "measure_xlsx_scaling.py", "--fixtures-dir", "fixtures", "--module-dir", "worker",
        "--report", "report.json", "--revision", "test-revision",
    ])
    measure_xlsx_scaling.main()

    assert (tmp_path / "fixtures/small.xlsx").is_file()
    assert (tmp_path / "fixtures/small.md").is_file()
    assert not (module_dir / "fixtures").exists()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["revision"] == "test-revision"
    assert report["cases"]["small"]["exact_output"]
    assert report["cases"]["small"]["peak_rss_bytes"] > 0
