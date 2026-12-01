"""
xlsx_to_md.py — Convert .xlsx / .xls / .csv files to clean markdown.

Uses markitdown[xlsx,xls] for conversion. Each sheet becomes an H2 section
containing a markdown table.

Usage:
    # Single file (all sheets)
    python xlsx_to_md.py report.xlsx

    # Single file with custom output path
    python xlsx_to_md.py report.xlsx --output report.md

    # Entire folder
    python xlsx_to_md.py --input-folder ./sheets --output-folder ./markdown

    # Describe embedded images using the existing vision configuration
    python xlsx_to_md.py report.xlsx --describe-images

    # Quiet mode
    python xlsx_to_md.py report.xlsx --quiet
"""

import argparse
import sys
from pathlib import Path

try:
    from markitdown import MarkItDown
except ImportError:
    print("markitdown is not installed. Run: pip install 'markitdown[xlsx,xls]'")
    sys.exit(1)

SUPPORTED_EXTENSIONS = {".xlsx", ".xls", ".csv"}

_converter = MarkItDown()


def convert_file(input_path: Path, output_path: Path, quiet: bool = False,
                 images_dir: Path | None = None, *, describe_images: bool = False,
                 report: Path | None = None, **description_options) -> bool:
    """Convert a single spreadsheet file to markdown. Returns True on success.

    images_dir retains extraction artifacts; describe_images produces final
    described Markdown and a JSON report. These modes are mutually exclusive.
    CLI --help lists vision options; Python uses corresponding underscored names.
    """
    try:
        if describe_images:
            from office_pipeline import _convert_described_file
            return _convert_described_file(input_path, output_path, quiet,
                images_dir=images_dir, report=report, **description_options)
        if report is not None or description_options:
            raise ValueError("Description options and reports require describe_images=True")
        if images_dir is not None:
            from office_images import extract_office
            manifest = extract_office(input_path, output_path, images_dir)
            if manifest['status'] != 'success':
                print(f"  ✘  {input_path.name}: image extraction {manifest['status']}; "
                      f"see {output_path}.images.json", file=sys.stderr)
                return False
            if not quiet:
                print(f"  ✔  {input_path.name}  →  {output_path}")
            return True

        result = _converter.convert(str(input_path))
        markdown = result.text_content

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")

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
    images_dir: Path | None = None,
    *, describe_images: bool = False, report_folder: Path | None = None,
    **description_options,
) -> dict:
    """Convert all spreadsheet files in a folder. Returns a summary dict."""
    if 'report' in description_options:
        raise ValueError("Use report_folder for per-document folder reports")
    if (report_folder is not None or description_options) and not describe_images:
        raise ValueError("Description options and reports require describe_images=True")
    if describe_images and images_dir is not None:
        raise ValueError("describe_images cannot be combined with images_dir")
    if describe_images and str(description_options.get('system_prompt_file')) == '-':
        description_options = {**description_options, 'system_prompt': sys.stdin.read().strip()}
        description_options.pop('system_prompt_file')
    files = sorted(
        f for f in input_folder.rglob("*") if f.suffix.lower() in SUPPORTED_EXTENSIONS
    )

    if not files:
        print(f"No spreadsheet files found in {input_folder}")
        return {"total": 0, "success": 0, "failed": 0}

    description_paths = {}
    if describe_images:
        from office_pipeline import _folder_description_paths
        description_paths = _folder_description_paths(files, input_folder, output_folder, report_folder)
    success, failed = 0, 0

    for file_path in files:
        relative = file_path.relative_to(input_folder)
        out_path = (output_folder / relative).with_suffix(".md")

        options = dict(description_options) if describe_images else {}
        if describe_images:
            options['describe_images'] = True
            out_path, options['report'] = description_paths[file_path]
        if convert_file(file_path, out_path, quiet, images_dir=images_dir, **options):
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
        description="Convert .xlsx / .xls / .csv files to markdown (markitdown).",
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
    parser.add_argument("--images-dir", type=Path, help="Caller-owned temporary image directory; also writes <output>.images.json")
    from office_pipeline import _add_description_arguments
    _add_description_arguments(parser)
    parser.add_argument("--quiet", action="store_true", help="Suppress converter messages (description progress events remain enabled)")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    from office_pipeline import _description_cli_options
    description_options = _description_cli_options(parser, args)

    if args.input_folder:
        input_folder = args.input_folder
        if not input_folder.is_dir():
            parser.error(f"--input-folder does not exist: {input_folder}")

        summary = process_folder(input_folder, args.output_folder, args.quiet, images_dir=args.images_dir, **description_options)
        sys.exit(0 if summary["failed"] == 0 else 1)

    input_path = Path(args.input)
    if not input_path.is_file():
        parser.error(f"File not found: {input_path}")
    if input_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        parser.error(
            f"Unsupported file type: {input_path.suffix}. Expected one of {SUPPORTED_EXTENSIONS}"
        )

    output_path = args.output or input_path.with_suffix(".md")
    success = convert_file(input_path, output_path, args.quiet, images_dir=args.images_dir, **description_options)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
