"""
xlsx_to_md.py — Convert .xlsx / .xls / .csv files to clean markdown.

Streams XLSX worksheet tables with openpyxl; uses markitdown for XLS/CSV.
Each sheet becomes an H2 section containing a markdown table.

Usage:
    # Single file (all sheets)
    python xlsx_to_md.py report.xlsx

    # Single file with custom output path
    python xlsx_to_md.py report.xlsx --output report.md

    # Entire folder
    python xlsx_to_md.py --input-folder ./sheets --output-folder ./markdown

    # Quiet mode
    python xlsx_to_md.py report.xlsx --quiet
"""

import argparse
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from xlsx_tables import write_xlsx_markdown

SUPPORTED_EXTENSIONS = {".xlsx", ".xls", ".csv"}

_converter = None


def _legacy_markdown(input_path: Path) -> str:
    global _converter
    if _converter is None:
        from markitdown import MarkItDown

        _converter = MarkItDown()
    return _converter.convert(str(input_path)).text_content


def _write_markdown(input_path: Path, output):
    if input_path.suffix.lower() == ".xlsx":
        write_xlsx_markdown(input_path, output)
    else:
        output.write(_legacy_markdown(input_path))


def _destination_mode(path: Path):
    try:
        return path.stat().st_mode
    except FileNotFoundError:
        return None


def convert_file(input_path: Path, output_path: Path, quiet: bool = False) -> bool:
    """Convert a single spreadsheet file to markdown. Returns True on success."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        mode = _destination_mode(output_path)
        special = mode is not None and not stat.S_ISREG(mode)
        target_path = output_path if special else output_path.resolve(strict=False)
        # Regular files stage beside the target for atomic replacement. Special
        # files can live in directories where only the destination is writable.
        with tempfile.TemporaryDirectory(
            dir=None if special else target_path.parent,
            prefix=".xlsx-to-md-", suffix=".tmp",
        ) as directory:
            temporary_path = Path(directory) / "output.md"
            with temporary_path.open("w", encoding="utf-8", newline="") as output:
                _write_markdown(input_path, output)
            mode = _destination_mode(target_path)
            if mode is not None and not stat.S_ISREG(mode):
                with temporary_path.open("rb") as completed, target_path.open("wb") as destination:
                    shutil.copyfileobj(completed, destination)
            else:
                if mode is not None:
                    temporary_path.chmod(stat.S_IMODE(mode))
                temporary_path.replace(target_path)

        if not quiet:
            print(f"  ✔  {input_path.name}  →  {output_path}")

        return True

    except Exception as e:
        print(f"  ✘  {input_path.name}: {e}", file=sys.stderr)
        return False


def process_folder(
    input_folder: Path,
    output_folder: Path,
    quiet: bool = False,
) -> dict:
    """Convert all spreadsheet files in a folder. Returns a summary dict."""
    files = sorted(
        f for f in input_folder.rglob("*") if f.suffix.lower() in SUPPORTED_EXTENSIONS
    )

    if not files:
        print(f"No spreadsheet files found in {input_folder}")
        return {"total": 0, "success": 0, "failed": 0}

    success, failed = 0, 0

    for file_path in files:
        relative = file_path.relative_to(input_folder)
        out_path = (output_folder / relative).with_suffix(".md")

        if convert_file(file_path, out_path, quiet):
            success += 1
        else:
            failed += 1

    summary = {"total": len(files), "success": success, "failed": failed}

    if not quiet:
        print(
            f"\nDone — {success}/{len(files)} converted"
            + (f", {failed} failed" if failed else "")
        )

    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert .xlsx / .xls / .csv files to markdown.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("input", nargs="?", help="Path to a single spreadsheet file")
    group.add_argument("--input-folder", type=Path, help="Folder containing spreadsheet files")

    parser.add_argument("--output", type=Path, help="Output .md path (single-file mode)")
    parser.add_argument(
        "--output-folder",
        type=Path,
        default=Path("./markdown"),
        help="Output folder (folder mode, default: ./markdown)",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress progress output")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.input_folder:
        input_folder = args.input_folder
        if not input_folder.is_dir():
            parser.error(f"--input-folder does not exist: {input_folder}")

        summary = process_folder(input_folder, args.output_folder, args.quiet)
        sys.exit(0 if summary["failed"] == 0 else 1)

    input_path = Path(args.input)
    if not input_path.is_file():
        parser.error(f"File not found: {input_path}")
    if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        parser.error(
            f"Unsupported file type: {input_path.suffix}. Expected one of {SUPPORTED_EXTENSIONS}"
        )

    output_path = args.output or input_path.with_suffix(".md")
    success = convert_file(input_path, output_path, args.quiet)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
