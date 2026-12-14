"""Regression tests for incomplete or mismatched Office benchmark evidence."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks/office-image-memory"


@pytest.fixture
def reports(tmp_path):
    for name in ("scaling-before.json", "scaling-after.json", "frozen-repeats.json",
                 "container-before.json", "container-after.json", "container-concurrent.json"):
        shutil.copyfile(BENCHMARKS / name, tmp_path / name)
    return tmp_path


def verify(*args):
    return subprocess.run([sys.executable, str(BENCHMARKS / "verify.py"), *args],
                          text=True, capture_output=True, check=False)


def write_report(path, report):
    path.write_text(json.dumps(report), encoding="utf-8")


def test_verifies_committed_and_explicit_report_directories(reports):
    committed = verify()
    assert committed.returncode == 0, committed.stderr
    explicit = verify("--report-dir", str(reports), "--container-report-dir", str(reports))
    assert explicit.returncode == 0, explicit.stderr


@pytest.mark.parametrize("name", ["scaling-before.json", "scaling-after.json"])
def test_rejects_empty_scaling_runs(reports, name):
    path = reports / name
    report = json.loads(path.read_text(encoding="utf-8"))
    report["runs"].clear()
    write_report(path, report)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "ten scaling cases" in result.stderr


def test_rejects_changed_hash_in_fresh_scaling_report(reports):
    path = reports / "scaling-after.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["runs"][0]["workers"][0]["output_sha256"] = "0" * 64
    write_report(path, report)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "output_sha256 differs" in result.stderr


def test_rejects_empty_frozen_repeats(reports):
    path = reports / "frozen-repeats.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["samples"].clear()
    write_report(path, report)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "each of three iterations" in result.stderr


def test_rejects_missing_format_in_frozen_repeat(reports):
    path = reports / "frozen-repeats.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["samples"][0]["reports"].pop()
    write_report(path, report)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "one DOCX and one PPTX report" in result.stderr


@pytest.mark.parametrize("damage", ["split runs", "wrong formats"])
def test_rejects_incorrect_concurrent_run(reports, damage):
    path = reports / "container-concurrent.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    run = report["runs"][0]
    if damage == "split runs":
        report["runs"] = [{**run, "workers": [worker]} for worker in run["workers"]]
    else:
        run["workers"][1] = run["workers"][0]
    write_report(path, report)

    result = verify("--container-report-dir", str(reports))
    assert result.returncode == 1
    assert "one concurrent run" in result.stderr


def test_rejects_baseline_scaling_report_as_candidate(reports):
    shutil.copyfile(reports / "scaling-before.json", reports / "scaling-after.json")

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1, result.stdout


@pytest.mark.parametrize("stage", ["before", "after"])
def test_rejects_wrong_scaling_source_at_the_reported_revision(reports, stage):
    path = reports / f"scaling-{stage}.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    other_stage = "after" if stage == "before" else "before"
    other = json.loads((reports / f"scaling-{other_stage}.json").read_text(encoding="utf-8"))
    report["source_sha256"]["docx_to_md.py"] = other["source_sha256"]["docx_to_md.py"]
    write_report(path, report)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "source_sha256 differs" in result.stderr


def test_accepts_fresh_converter_sources_and_rejects_inconsistent_repeat(reports):
    repeats_path = reports / "frozen-repeats.json"
    repeats = json.loads(repeats_path.read_text(encoding="utf-8"))
    for stage, revision, source_hash in (("before", "b" * 40, "1" * 64),
                                         ("after", "a" * 40, "2" * 64)):
        path = reports / f"scaling-{stage}.json"
        scaling = json.loads(path.read_text(encoding="utf-8"))
        scaling["revision"] = revision
        scaling["source_sha256"]["docx_to_md.py"] = source_hash
        write_report(path, scaling)
        for sample in repeats["samples"]:
            if sample["stage"] == stage:
                for report in sample["reports"]:
                    report["revision"] = revision
                    report["source_sha256"] = scaling["source_sha256"].copy()
    write_report(repeats_path, repeats)

    result = verify("--report-dir", str(reports))
    assert result.returncode == 0, result.stderr

    repeats["samples"][-1]["reports"][0]["source_sha256"]["docx_to_md.py"] = "0" * 64
    write_report(repeats_path, repeats)
    result = verify("--report-dir", str(reports))
    assert result.returncode == 1
    assert "source_sha256 differs" in result.stderr


def test_rejects_baseline_container_report_as_candidate(reports):
    shutil.copyfile(reports / "container-before.json", reports / "container-after.json")

    result = verify("--container-report-dir", str(reports))
    assert result.returncode == 1
    assert "candidate converter sources match the baseline" in result.stderr


def test_rejects_swapped_container_stages_in_standalone_mode(reports):
    before_path = reports / "container-before.json"
    after_path = reports / "container-after.json"
    before, after = (json.loads(path.read_text(encoding="utf-8")) for path in (before_path, after_path))
    write_report(before_path, after)
    write_report(after_path, before)
    concurrent_path = reports / "container-concurrent.json"
    concurrent = json.loads(concurrent_path.read_text(encoding="utf-8"))
    concurrent.update(revision=before["revision"], source_sha256=before["source_sha256"])
    write_report(concurrent_path, concurrent)

    result = verify("--container-report-dir", str(reports))
    assert result.returncode == 1
    assert "container-before.json: revision differs" in result.stderr


@pytest.mark.parametrize("key", ["revision", "source_sha256"])
def test_rejects_concurrent_container_at_wrong_candidate_identity(reports, key):
    path = reports / "container-concurrent.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    if key == "revision":
        report["revision"] = "e" * 40
    else:
        report["source_sha256"]["docx_to_md.py"] = "0" * 64
    write_report(path, report)

    result = verify("--container-report-dir", str(reports))
    assert result.returncode == 1
    assert f"container-concurrent.json: {key} differs" in result.stderr


def test_matches_container_candidate_to_desktop_when_supplied(reports):
    for name in ("container-after.json", "container-concurrent.json"):
        path = reports / name
        report = json.loads(path.read_text(encoding="utf-8"))
        report["revision"] = "e" * 40
        write_report(path, report)

    standalone = verify("--container-report-dir", str(reports))
    assert standalone.returncode == 0, standalone.stderr
    result = verify("--report-dir", str(reports), "--container-report-dir", str(reports))
    assert result.returncode == 1
    assert "container-after.json: revision differs" in result.stderr


def test_matches_archived_container_baseline_sources_to_desktop(tmp_path):
    archive = tmp_path / "archive"
    shutil.copytree(BENCHMARKS, archive)
    path = archive / "container-before.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["source_sha256"]["docx_to_md.py"] = "0" * 64
    write_report(path, report)

    result = subprocess.run([sys.executable, str(archive / "verify.py")],
                            text=True, capture_output=True, check=False)
    assert result.returncode == 1
    assert "container-before.json: source_sha256 differs" in result.stderr
