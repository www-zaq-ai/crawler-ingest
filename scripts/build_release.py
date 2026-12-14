#!/usr/bin/env python3
"""Build the native archive from the locked build environment."""

import argparse
from hashlib import file_digest
from importlib import metadata
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile

import jdk4py
from packaging.requirements import Requirement


ROOT = Path(__file__).resolve().parents[1]


def native_target():
    machine = platform.machine()
    if platform.system() == "Darwin" and machine == "arm64":
        return "macos-arm64"
    if platform.system() == "Linux" and platform.libc_ver()[0] == "glibc":
        if machine in {"x86_64", "aarch64"}:
            return {"x86_64": "linux-x86_64-gnu", "aarch64": "linux-arm64-gnu"}[machine]
    raise SystemExit(f"Unsupported build target: {platform.system()} {machine} {platform.libc_ver()}")


def copy_notices(bundle):
    notices = bundle / "licenses"
    notices.mkdir()
    shutil.copy2(ROOT / "LICENSE", notices / "crawler-ingest.txt")
    shutil.copy2(ROOT / "packaging" / "REDISTRIBUTION.md", notices)
    shutil.copy2(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", notices / "CPython.txt")

    # Copy license notices from the exact wheel versions in the build environment.
    requirements = [Requirement(line) for line in (ROOT / "requirements.lock").read_text().splitlines()
                    if re.match(r"^\w", line)]
    names = {item.name for item in requirements if item.marker is None or item.marker.evaluate()}
    names -= {"colorama", "playwright", "pymupdf", "markdown-pdf", "linkify-it-py", "markdown-it-py", "mdurl", "uc-micro-py"}
    inventory = []
    for name in sorted(names | {"pyinstaller"}):
        dist = metadata.distribution(name)
        license_files = [file for file in dist.files or [] if any(
            part.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "THIRD_PARTY", "THIRD-PARTY"))
            for part in file.parts
        )]
        inventory.append(f"{dist.name}=={dist.version} {dist.metadata.get('License-Expression', '')}")
        for file in license_files:
            source = Path(dist.locate_file(file))
            if not source.is_file() or source.is_relative_to(jdk4py.JAVA_HOME):
                continue
            destination = notices.joinpath(name, *file.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    (notices / "python-distributions.txt").write_text("\n".join(inventory) + "\n")


def archive_entry(info):
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mtime = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    info.mode = 0o755 if info.isdir() or info.mode & 0o111 else 0o644
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", help="Assert the expected build target")
    parser.add_argument("--build-name", help="Archive label for a release or branch build")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    target = native_target()
    if args.target and target != args.target:
        parser.error(f"expected {args.target}, detected {target}")

    version = (ROOT / "version.txt").read_text().strip()
    build = args.build_name or version
    if build != version and not re.fullmatch(rf"{re.escape(version)}-[A-Za-z0-9-]+-beta", build):
        parser.error(f"expected {version} or {version}-<branch>-beta")
    name = f"crawler-ingest-v{build}-{target}.tar.gz"
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="crawler-ingest-build-") as work:
        work = Path(work)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
            str(ROOT / "packaging" / "crawler-ingest.spec"),
        ], cwd=ROOT, check=True)
        bundle = work / "dist" / "crawler-ingest"
        # Preserve the JDK's layout, executable modes, signatures and notices.
        # PyInstaller must not rewrite these separate executables or libraries.
        shutil.copytree(jdk4py.JAVA_HOME, bundle / "_internal" / "jdk4py" / "java-runtime", symlinks=True)
        copy_notices(bundle)
        (bundle / "release.txt").write_text(f"{version}\n{target}\n")

        with tarfile.open(args.output / name, "w:gz", format=tarfile.USTAR_FORMAT) as archive:
            archive.add(bundle, arcname="crawler-ingest", filter=archive_entry)
    with (args.output / name).open("rb") as archive:
        digest = file_digest(archive, "sha256").hexdigest()
    (args.output / f"{name}.sha256").write_text(f"{digest}  {name}\n")
    print(f"{name} ({(args.output / name).stat().st_size:,} bytes) SHA-256 {digest}")


if __name__ == "__main__":
    main()
