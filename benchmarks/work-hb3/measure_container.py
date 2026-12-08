"""Run inside a fresh cgroup-v2 container with a controlled memory limit.

Mount the repo read-only at /source; pass the measured implementation revision
as argv[1]. No consumer application or provider is started by this experiment.
"""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


ROOT = Path("/source")
CGROUP = Path("/sys/fs/cgroup")
FIXTURE = ROOT / "tests/fixtures/xlsx_memory_30000x10.xlsx"
EXPECTED = ROOT / "tests/fixtures/xlsx_memory_30000x10.expected.md"
WORKER = r'''
import json, resource, sys, time
from pathlib import Path
started = time.perf_counter()
from xlsx_to_md import convert_file
success = convert_file(Path(sys.argv[1]), Path(sys.argv[2]), quiet=True)
elapsed = time.perf_counter() - started
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
if not success:
    raise SystemExit("Conversion failed")
print(json.dumps({"peak_rss_bytes": peak, "elapsed_seconds_including_import": elapsed}))
'''


def cgroup_number(name):
    return int((CGROUP / name).read_text())


def events():
    return {name: int(value) for name, value in (
        line.split() for line in (CGROUP / "memory.events").read_text().splitlines()
    )}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--report", type=Path, default=Path("/results/container.json"))
    args = parser.parse_args()
    baseline = cgroup_number("memory.current")
    before = events()
    with TemporaryDirectory() as directory:
        outputs = [Path(directory) / f"worker-{number}.md" for number in range(3)]
        started = time.perf_counter()
        workers = [subprocess.Popen([sys.executable, "-c", WORKER, str(FIXTURE), str(output)],
                                    cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                   for output in outputs]
        results = [worker.communicate(timeout=180) for worker in workers]
        elapsed = time.perf_counter() - started
        # Capture before hashing/validation/importing environment metadata.
        peak = cgroup_number("memory.peak")
        current = cgroup_number("memory.current")
        after = events()
        assert all(worker.returncode == 0 for worker in workers), results
        reports = [json.loads(stdout) for stdout, stderr in results]
        expected_hash = hashlib.sha256(EXPECTED.read_bytes()).hexdigest()
        for output, report in zip(outputs, reports):
            report["output_bytes"] = output.stat().st_size
            report["output_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
            assert report["output_sha256"] == expected_hash
        import importlib.metadata
        import platform
        report = {
            "revision": args.revision,
            "source_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                              for name in ("xlsx_to_md.py", "xlsx_tables.py")},
            "python": sys.version, "platform": platform.platform(),
            "dependencies": {name: importlib.metadata.version(name)
                             for name in ("openpyxl", "numpy", "lxml", "et-xmlfile")},
            "memory_limit_bytes": cgroup_number("memory.max"),
            "swap_limit_bytes": cgroup_number("memory.swap.max"),
            "supervisor_baseline_cgroup_bytes": baseline,
            "consumer_baseline_bytes": None,
            "consumer_baseline_note": "No ZAQ application/consumer started; supervisor only.",
            "cgroup_peak_bytes": peak, "cgroup_current_after_workers_bytes": current,
            "memory_events_before": before, "memory_events_after": after,
            "concurrent_jobs": 3, "elapsed_seconds_all_workers": elapsed,
            "fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
            "workers": reports, "all_outputs_exact": True,
        }
        assert after.get("oom_kill", 0) == before.get("oom_kill", 0)
        assert peak < report["memory_limit_bytes"]
        evidence = json.dumps(report, indent=2) + "\n"
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(evidence, encoding="utf-8")
        print(evidence)


if __name__ == "__main__":
    main()
