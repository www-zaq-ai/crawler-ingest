"""
docx_to_md.py — Convert .docx files to clean markdown.

Uses markitdown[docx] for conversion.

Usage:
    # Single file
    python docx_to_md.py report.docx

    # Single file with custom output path
    python docx_to_md.py report.docx --output report.md

    # Entire folder
    python docx_to_md.py --input-folder ./docs --output-folder ./markdown

    # Describe embedded images using the existing vision configuration
    python docx_to_md.py report.docx --describe-images

    # Quiet mode
    python docx_to_md.py report.docx --quiet
"""

import argparse
import sys
from pathlib import Path

try:
    from markitdown import MarkItDown
except ImportError:
    print("markitdown is not installed. Run: pip install 'markitdown[docx]'")
    sys.exit(1)

from docx_images import OrdinaryDocxConverter

# Register only the DOCX backend here: a failed conversion must not fall back
# to the built-in DOCX converter and repeat the discarded base64 allocations.
_converter = MarkItDown(enable_builtins=False)
_converter.register_converter(OrdinaryDocxConverter())


def convert_file(input_path: Path, output_path: Path, quiet: bool = False,
                 images_dir: Path | None = None, *, describe_images: bool = False,
                 report: Path | None = None, **description_options) -> bool:
    """Convert a single .docx file to markdown. Returns True on success.

    images_dir retains extraction artifacts; describe_images produces final
    described Markdown and a JSON report. These modes are mutually exclusive.
    CLI --help lists vision options; Python uses corresponding underscored names.
    """
    try:
        from office_pipeline import _dispatch_office_mode
        handled = _dispatch_office_mode(input_path, output_path, quiet,
            images_dir=images_dir, describe_images=describe_images,
            report=report, **description_options)
        if handled is not None:
            return handled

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
    """Convert all .docx files in a folder. Returns a summary dict."""
    from office_pipeline import _prepare_folder_options
    description_options = _prepare_folder_options(
        describe_images, images_dir, report_folder, description_options)
    docx_files = sorted(input_folder.rglob("*.docx"))

    if not docx_files:
        print(f"No .docx files found in {input_folder}")
        return {"total": 0, "success": 0, "failed": 0}

    office_paths = {}
    if describe_images or images_dir is not None:
        from office_pipeline import _folder_office_paths
        office_paths = _folder_office_paths(docx_files, input_folder, output_folder,
            report_folder, describe_images=describe_images, images_dir=images_dir,
            system_prompt_file=description_options.get('system_prompt_file'))
    success, failed = 0, 0

    for docx_path in docx_files:
        relative = docx_path.relative_to(input_folder)
        out_path = (output_folder / relative).with_suffix(".md")

        options = dict(description_options) if describe_images else {}
        if office_paths:
            out_path, sidecar = office_paths[docx_path]
            if describe_images:
                options.update(describe_images=True, report=sidecar)
        if convert_file(docx_path, out_path, quiet, images_dir=images_dir, **options):
            success += 1
        else:
            failed += 1

    summary = {"total": len(docx_files), "success": success, "failed": failed}

    if not quiet:
        print(
            f"\nDone — {success}/{len(docx_files)} converted"
            + (f", {failed} failed" if failed else "")
        )

    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert .docx files to markdown (markitdown).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("input", nargs="?", help="Path to a single .docx file")
    group.add_argument("--input-folder", type=Path, help="Folder containing .docx files")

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
    if input_path.suffix.lower() != ".docx":
        parser.error(f"Expected a .docx file, got: {input_path.suffix}")

    output_path = args.output or input_path.with_suffix(".md")
    success = convert_file(input_path, output_path, args.quiet, images_dir=args.images_dir, **description_options)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
