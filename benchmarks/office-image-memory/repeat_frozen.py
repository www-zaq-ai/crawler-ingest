"""Three alternating baseline/candidate samples using the untouched frozen test."""

import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory


TEST = Path(__file__).resolve().parents[2] / "tests/test_office_image_memory.py"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    samples = []
    with TemporaryDirectory() as temporary:
        for iteration in range(3):
            for stage, repo in (("before", args.baseline), ("after", args.candidate)):
                reports = Path(temporary) / f"{stage}-{iteration}"
                env = {**os.environ, "OFFICE_IMAGE_MEMORY": "1", "OFFICE_IMAGE_REPORT_DIR": str(reports),
                       "OFFICE_IMAGE_REPO": str(repo.resolve())}
                for key in ("OFFICE_IMAGE_DOCX_MAX_RSS_MIB", "OFFICE_IMAGE_PPTX_MAX_RSS_MIB"):
                    env.pop(key, None)
                if stage == "after":
                    env.update(OFFICE_IMAGE_DOCX_MAX_RSS_MIB="200", OFFICE_IMAGE_PPTX_MAX_RSS_MIB="160")
                result = subprocess.run([sys.executable, "-m", "pytest", str(TEST), "-q", "-s"],
                                        cwd=TEST.parents[1], env=env, text=True, capture_output=True, timeout=180)
                assert result.returncode == 0, result.stdout + result.stderr
                samples.append({"stage": stage, "iteration": iteration + 1,
                                "reports": [json.loads((reports / f"{extension}-result.json").read_text())
                                            for extension in ("docx", "pptx")]})
    medians = {}
    for stage in ("before", "after"):
        medians[stage] = {}
        for extension in ("docx", "pptx"):
            reports = [r for sample in samples if sample["stage"] == stage
                       for r in sample["reports"] if r["format"] == extension]
            medians[stage][extension] = {key: statistics.median(r[key] for r in reports)
                                        for key in ("peak_rss_mib", "elapsed_seconds_including_import")}
    args.output.write_text(json.dumps({"samples": samples, "medians": medians}, indent=2) + "\n")
    print(json.dumps(medians, indent=2))


if __name__ == "__main__":
    main()
