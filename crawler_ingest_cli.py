"""Entry point for packaged and source crawler-ingest commands."""

import argparse
from importlib import import_module
from pathlib import Path
import sys


COMMANDS = {
    "pdf-to-md": "Convert a PDF to Markdown",
    "docx-to-md": "Convert Word documents to Markdown",
    "pptx-to-md": "Convert PowerPoint presentations to Markdown",
    "xlsx-to-md": "Convert Excel and CSV files to Markdown",
    "image-dedup": "Find duplicate images",
    "image-to-text": "Describe images or ping the vision provider",
    "clean-md": "Remove duplicate image references from Markdown",
    "inject-descriptions": "Replace image references with descriptions",
    "office-pipeline": "Convert an Office document and describe its images",
    "pipeline": "Run the full PDF pipeline",
}


def main():
    parser = argparse.ArgumentParser(prog="crawler-ingest", description="Convert documents and process images")
    version = Path(__file__).with_name("version.txt").read_text().strip()
    parser.add_argument("--version", action="version", version=f"%(prog)s {version}")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in COMMANDS.items():
        commands.add_parser(name, help=help_text, add_help=False)

    command = parser.parse_args(sys.argv[1:2]).command
    sys.argv = [f"crawler-ingest {command}", *sys.argv[2:]]
    # The frozen interpreter does not honor PYTHONUNBUFFERED. A Port caller
    # needs each complete line while the converter is still running.
    sys.stdout.reconfigure(line_buffering=True)
    return import_module(command.replace("-", "_")).main()


if __name__ == "__main__":
    raise SystemExit(main())
