"""Validate committed or freshly generated Office image benchmark reports."""

import argparse
from collections import Counter
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LIMITS_MIB = {"docx": 200, "pptx": 160}
SCALING_CASES = {
    f"{name}.{extension}"
    for extension in LIMITS_MIB
    for name in ("shared-image-1", "shared-image-16", "shared-image-32", "shared-image-64", "distinct-4x4")
}
CONCURRENT_CASES = ("shared-image-64.docx", "shared-image-64.docx", "shared-image-64.pptx")
OUTPUT_KEYS = ("fixture_sha256", "output_sha256", "output_bytes")
ENVIRONMENT_KEYS = ("python", "platform", "dependencies")

PROVENANCE_KEYS = ("revision", "source_sha256")

# The original repeats recorded only the revision. These are the converter
# file hashes at those revisions, available even in shallow checkouts.
ARCHIVED_SOURCES = {
    "212a775d577f3ebe4566d48d31e570ed91d35649": {
        "docx_to_md.py": "93b8dd7138d19e9bb355855d2b325418b1c34ead69a22a2d312a0e1df82d73c2",
        "pptx_to_md.py": "62a458cda801d2d8a7bf3e68cad5632fa886c83a3748b98130069361e5dca69d",
    },
    "09acbd86b94b8070d171d8de064a0e1ee7cfb705": {
        "docx_to_md.py": "c33aa4d6ff48b29bd27cd84521070694ac85404b9876b59330cb992e8bbf6650",
        "pptx_to_md.py": "62a458cda801d2d8a7bf3e68cad5632fa886c83a3748b98130069361e5dca69d",
        "docx_images.py": "3121ecc5498af615914a39b08741f5b3c826feacd18842c30efd77c6f55821e1",
    },
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compare(actual, expected, keys, context):
    for key in keys:
        require(actual[key] == expected[key], f"{context}: {key} differs")


def verify_rss(report, extension, context):
    limit = LIMITS_MIB[extension]
    require(0 < report["peak_rss_mib"] < limit, f"{context}: expected RSS under {limit} MiB")


def converter_provenance(report, context, *, allow_archived=False):
    revision = report["revision"]
    hashes = report.get("source_sha256")
    if allow_archived and "source_sha256" not in report:
        hashes = ARCHIVED_SOURCES.get(revision)
    require(isinstance(hashes, dict) and {"docx_to_md.py", "pptx_to_md.py"} <= hashes.keys(),
            f"{context}: missing converter source hashes for {revision}")
    return {"revision": revision, "source_sha256": hashes}


def verify_repeats(path, frozen, environments):
    samples = load(path)["samples"]
    actual = Counter((sample["stage"], sample["iteration"]) for sample in samples)
    expected = Counter((stage, iteration) for stage in ("before", "after") for iteration in range(1, 4))
    require(actual == expected, f"{path}: expected one before and after sample for each of three iterations")
    provenance = {}
    for sample in samples:
        stage, iteration = sample["stage"], sample["iteration"]
        context = f"{path} ({stage}, iteration {iteration})"
        reports = sample["reports"]
        require(Counter(r["format"] for r in reports) == Counter(LIMITS_MIB.keys()),
                f"{context}: expected one DOCX and one PPTX report")
        for report in reports:
            extension = report["format"]
            label = f"{context}, {extension}"
            compare(report, frozen[extension], OUTPUT_KEYS, label)
            compare(report, environments.setdefault(extension, report), ENVIRONMENT_KEYS, label)
            identity = converter_provenance(report, label, allow_archived=True)
            compare(identity, provenance.setdefault(stage, identity), PROVENANCE_KEYS, label)
            if stage == "after":
                verify_rss(report, extension, label)
    return provenance


def case_workers(report, path, concurrent=False):
    require(report["concurrent"] is concurrent, f"{path}: expected concurrent={concurrent}")
    runs = report["runs"]
    actual = Counter(tuple(sorted(worker["case"] for worker in run["workers"])) for run in runs)
    if concurrent:
        require(actual == Counter({CONCURRENT_CASES: 1}),
                f"{path}: expected one concurrent run with DOCX, PPTX, DOCX shared-image-64 workers")
    else:
        require(actual == Counter((case,) for case in SCALING_CASES),
                f"{path}: expected one isolated run for each of the ten scaling cases")
    return [worker for run in runs for worker in run["workers"]]


def compare_workers(workers, baseline, path):
    for worker in workers:
        case = worker["case"]
        compare(worker, baseline[case], (*OUTPUT_KEYS, "dependencies"), f"{path} ({case})")


def verify_scaling(directory, provenance, *, archived=False):
    path = directory / "scaling-before.json"
    before = load(path)
    compare(before, provenance["before"], PROVENANCE_KEYS, path)
    baseline = {w["case"]: w for w in case_workers(before, path)}
    candidates = ["scaling-after.json"]
    if archived:
        candidates.append("scaling-after-during-build.json")
    for name in candidates:
        path = directory / name
        candidate = load(path)
        compare(candidate, provenance["after"], PROVENANCE_KEYS, path)
        compare_workers(case_workers(candidate, path), baseline, path)
    return baseline


def verify_containers(directory, provenance=None, *, desktop_baseline=None):
    baseline_path = directory / "container-before.json"
    candidate_path = directory / "container-after.json"
    concurrent_path = directory / "container-concurrent.json"
    before, after, concurrent = map(load, (baseline_path, candidate_path, concurrent_path))
    baseline_identity = converter_provenance(before, baseline_path)
    candidate_identity = converter_provenance(after, candidate_path)
    if provenance is None:
        frozen_path = ROOT / "before/docx.json"
        frozen_baseline = converter_provenance(load(frozen_path), frozen_path, allow_archived=True)
        compare(baseline_identity, frozen_baseline, PROVENANCE_KEYS, baseline_path)
    else:
        compare(baseline_identity, provenance["before"], PROVENANCE_KEYS, baseline_path)
        compare(candidate_identity, provenance["after"], PROVENANCE_KEYS, candidate_path)
    require(candidate_identity["source_sha256"] != baseline_identity["source_sha256"],
            f"{candidate_path}: candidate converter sources match the baseline")
    compare(concurrent, candidate_identity, PROVENANCE_KEYS, concurrent_path)

    baseline = None
    for path, report in ((baseline_path, before), (candidate_path, after), (concurrent_path, concurrent)):
        workers = case_workers(report, path, concurrent=path == concurrent_path)
        require(report["consumer_baseline_bytes"] is None, f"{path}: expected a harness-only run")
        if baseline is None:
            baseline = {worker["case"]: worker for worker in workers}
            if desktop_baseline is not None:
                compare_workers(workers, desktop_baseline, path)
        else:
            compare_workers(workers, baseline, path)
        for run in report["runs"]:
            before, after = run["cgroup_before"], run["cgroup_after"]
            # The original kernel rounds Docker's decimal 1.5 GB limit down to 4 KiB.
            require(int(after["memory.max"]) == 1_500_000_000 // 4096 * 4096,
                    f"{path}: unexpected cgroup memory limit")
            require(int(after["memory.swap.max"]) == 0, f"{path}: expected swap disabled")
            for event in ("oom", "oom_kill", "max"):
                require(before["memory.events"][event] == after["memory.events"][event] == 0,
                        f"{path}: nonzero cgroup {event} events")
            require(0 < int(after["memory.peak"]) < 1_000_000_000,
                    f"{path}: expected cgroup peak under 1 GB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path, help="Directory with fresh scaling and repeat reports")
    parser.add_argument("--container-report-dir", type=Path, help="Directory with fresh container reports")
    args = parser.parse_args()
    try:
        if args.report_dir is None and args.container_report_dir is None:
            frozen = {extension: load(ROOT / f"before/{extension}.json") for extension in LIMITS_MIB}
            for extension, before in frozen.items():
                path = ROOT / f"after/{extension}.json"
                after = load(path)
                compare(after, before, (*OUTPUT_KEYS, *ENVIRONMENT_KEYS), path)
                verify_rss(after, extension, path)
            provenance = verify_repeats(ROOT / "frozen-repeats.json", frozen, frozen.copy())
            baseline = verify_scaling(ROOT, provenance, archived=True)
            verify_containers(ROOT, provenance, desktop_baseline=baseline)
        else:
            provenance = None
            if args.report_dir is not None:
                frozen = {extension: load(ROOT / f"before/{extension}.json") for extension in LIMITS_MIB}
                provenance = verify_repeats(args.report_dir / "frozen-repeats.json", frozen, {})
                verify_scaling(args.report_dir, provenance)
            if args.container_report_dir is not None:
                verify_containers(args.container_report_dir, provenance)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Evidence verification failed: {error}\n")
    print("All supplied case matrices, repetitions, hashes, dependencies and memory checks pass.")


if __name__ == "__main__":
    main()
