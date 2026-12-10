"""Fresh-interpreter OS RSS/runtime evidence; supports isolated and concurrent runs.

The supervisor collects metadata and hashes outside the worker measurements.
No application consumer, providers or tracemalloc are involved.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from office_image_benchmark import (
    assert_placements, converter_source_sha256, report_environment, worker_command,
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_rss(pids):
    """Return sampled sum of live worker + descendant RSS, excluding supervisor."""
    if sys.platform == "linux":
        stack = list(pids)
        total = 0
        while stack:
            pid = stack.pop()
            try:
                total += int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
                stack.extend(map(int, Path(f"/proc/{pid}/task/{pid}/children").read_text().split()))
            except (FileNotFoundError, ProcessLookupError):
                pass
        return total
    rows = [list(map(int, line.split())) for line in subprocess.check_output(
        ["ps", "-axo", "pid=,ppid=,rss="], text=True).splitlines()]
    family = set(pids)
    while True:
        more = {pid for pid, parent, rss in rows if parent in family} - family
        if not more:
            break
        family.update(more)
    return sum(rss * 1024 for pid, parent, rss in rows if pid in family)


def cgroup_snapshot():
    root = Path("/sys/fs/cgroup")
    if not (root / "memory.peak").exists():
        return None
    result = {name: (root / name).read_text().strip()
              for name in ("memory.current", "memory.peak", "memory.max", "memory.swap.max")}
    result["memory.events"] = {k: int(v) for k, v in
                               (line.split() for line in (root / "memory.events").read_text().splitlines())}
    return result


def run(repo, cases):
    with TemporaryDirectory() as directory:
        outputs = [Path(directory) / f"{index}.md" for index in range(len(cases))]
        before = cgroup_snapshot()
        started = time.perf_counter()
        workers = []
        sampled_peak = 0
        try:
            for source, output in zip(cases, outputs):
                workers.append(subprocess.Popen(worker_command(repo, source, output), cwd=repo, text=True,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            while any(worker.poll() is None for worker in workers):
                sampled_peak = max(sampled_peak, tree_rss([worker.pid for worker in workers]))
                if time.perf_counter() - started > 180:
                    raise TimeoutError("conversion workers exceeded 180 seconds")
                time.sleep(0.03)
            results = [worker.communicate() for worker in workers]
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                worker.wait()
        elapsed = time.perf_counter() - started
        after = cgroup_snapshot()
        assert all(worker.returncode == 0 for worker in workers), results
        reports = []
        for source, output, (stdout, stderr) in zip(cases, outputs, results):
            report = json.loads(stdout)
            report.update(case=source.name, fixture_sha256=digest(source),
                          input_bytes=source.stat().st_size, output_sha256=digest(output),
                          output_bytes=output.stat().st_size)
            # Also verify every occurrence and ordered surrounding text.
            count = 16 if source.stem == "distinct-4x4" else int(source.stem.rsplit("-", 1)[1])
            assert_placements(output.read_text(encoding="utf-8"), count)
            reports.append(report)
        return {"workers": reports, "elapsed_seconds_all_workers": elapsed,
                "sampled_process_tree_peak_bytes": sampled_peak,
                "sampling_interval_seconds": 0.03, "cgroup_before": before, "cgroup_after": after}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", help="Measured checkout revision, for containers without git")
    parser.add_argument("--concurrent", action="store_true", help="Three simultaneous jobs: DOCX, PPTX, DOCX (64 occurrences each)")
    args = parser.parse_args()
    repo = args.repo.resolve()
    fixtures = args.fixtures.resolve()
    revision = args.revision or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    cases = sorted(fixtures.glob("*.docx")) + sorted(fixtures.glob("*.pptx"))
    if args.concurrent:
        cases = [fixtures / f"shared-image-64.{extension}" for extension in ("docx", "pptx", "docx")]
        runs = [run(repo, cases)]
    else:
        runs = [run(repo, [case]) for case in cases]
    environment = report_environment(("magika", "onnxruntime"))
    dependencies = environment.pop("dependencies")
    for measured_run in runs:
        for worker in measured_run["workers"]:
            worker["dependencies"] = dependencies
    report = {"revision": revision, **environment, "concurrent": args.concurrent,
              "consumer_baseline_bytes": None,
              "consumer_note": "No ZAQ application started; cgroup baseline is supervisor/container only.",
              "source_sha256": converter_source_sha256(repo), "runs": runs}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Wrote {args.output} ({len(cases)} conversions)")


if __name__ == "__main__":
    main()
