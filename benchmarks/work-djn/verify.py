"""Validate the committed evidence without changing frozen fixtures or reports."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text())


def workers(report):
    return [worker for run in report["runs"] for worker in run["workers"]]


def main():
    for extension, limit in (("docx", 200), ("pptx", 160)):
        before, after = (load(f"{stage}/{extension}.json") for stage in ("before", "after"))
        for key in ("fixture_sha256", "output_sha256", "output_bytes", "python", "platform", "dependencies"):
            assert before[key] == after[key], (extension, key)
        assert after["peak_rss_mib"] < limit
    for sample in load("frozen-repeats.json")["samples"]:
        for candidate in sample["reports"]:
            old = load(f"before/{candidate['format']}.json")
            for key in ("fixture_sha256", "output_sha256", "output_bytes", "python", "platform", "dependencies"):
                assert candidate[key] == old[key], (sample["stage"], candidate["format"], key)
            if sample["stage"] == "after":
                assert candidate["peak_rss_mib"] < (200 if candidate["format"] == "docx" else 160)
    baseline = {w["case"]: w for w in workers(load("scaling-before.json"))}
    for name in ("scaling-after.json", "scaling-after-during-build.json"):
        for candidate in workers(load(name)):
            old = baseline[candidate["case"]]
            for key in ("fixture_sha256", "output_sha256", "output_bytes", "dependencies"):
                assert candidate[key] == old[key], (name, candidate["case"], key)
    for name in ("container-before.json", "container-after.json", "container-concurrent.json"):
        report = load(name)
        assert report["consumer_baseline_bytes"] is None
        for candidate in workers(report):
            old = baseline[candidate["case"]]
            for key in ("fixture_sha256", "output_sha256", "output_bytes", "dependencies"):
                assert candidate[key] == old[key], (name, candidate["case"], key)
        for run in report["runs"]:
            before, after = run["cgroup_before"], run["cgroup_after"]
            # This kernel rounds Docker's decimal 1.5 GB limit down to 4 KiB.
            assert int(after["memory.max"]) == 1_500_000_000 // 4096 * 4096
            assert int(after["memory.swap.max"]) == 0
            for event in ("oom", "oom_kill", "max"):
                assert before["memory.events"][event] == after["memory.events"][event] == 0
            assert int(after["memory.peak"]) < 1_000_000_000
    assert len(workers(load("container-concurrent.json"))) == 3
    print("All output/input hashes, dependency versions, strict RSS/cgroup budgets and OOM checks pass.")


if __name__ == "__main__":
    main()
