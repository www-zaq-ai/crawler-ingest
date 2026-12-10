"""Measure one conversion in a fresh interpreter and report its peak RSS."""

import argparse
import json
from pathlib import Path
import resource
import sys
import time


def peak_rss_bytes():
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports KiB.
    return peak if sys.platform == "darwin" else peak * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module_dir", type=Path, help="Directory containing xlsx_to_md.py")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    sys.path.insert(0, str(args.module_dir.resolve()))
    started = time.perf_counter()
    from xlsx_to_md import convert_file

    if not convert_file(args.source, args.output, quiet=True):
        raise SystemExit("Conversion failed")
    elapsed = time.perf_counter() - started
    print(json.dumps({
        "peak_rss_bytes": peak_rss_bytes(),
        "elapsed_seconds_including_import": elapsed,
    }))


if __name__ == "__main__":
    main()
