#!/usr/bin/env python3
"""Verify that a release has all required archives and their matching SHA-256 files."""

import argparse
from hashlib import file_digest
from pathlib import Path
import re


TARGETS = ("linux-arm64-gnu", "linux-x86_64-gnu", "macos-arm64")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    version = Path(__file__).resolve().parents[1].joinpath("version.txt").read_text().strip()
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", args.tag) or args.tag != f"v{version}":
        parser.error(f"tag must match version.txt (v{version})")

    matrix = []
    for target in TARGETS:
        name = f"crawler-ingest-{args.tag}-{target}.tar.gz"
        archive = args.directory / name
        checksum = args.directory / f"{name}.sha256"
        if not archive.is_file() or not checksum.is_file():
            parser.error(f"missing archive or checksum for {target}")
        with archive.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if checksum.read_text().split() != [digest, name]:
            parser.error(f"SHA-256 mismatch for {name}")
        matrix.append(f"{digest}  {name}")

    print("\n".join(matrix))


if __name__ == "__main__":
    main()
