"""Regenerate the issue #15 workbook (outside the measured converter process)."""

import argparse
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook

from xlsx_memory_helpers import populate_worksheet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=(
        Path(__file__).resolve().parents[1]
        / ".benchmark-results/xlsx-memory/fixtures/xlsx_memory_30000x10.xlsx"
    ))
    args = parser.parse_args()
    workbook = Workbook(write_only=True)
    workbook.properties.created = datetime(2026, 1, 1)
    workbook.properties.modified = datetime(2026, 1, 1)
    sheet = workbook.create_sheet("Sheet1")
    populate_worksheet(sheet, 30_000, 10)
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    destination = args.output
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Normalize ZIP timestamps; openpyxl still updates core modified metadata.
    with ZipFile(buffer) as source, ZipFile(destination, "w") as output:
        for name in sorted(source.namelist()):
            info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            output.writestr(info, source.read(name))
    print(destination)


if __name__ == "__main__":
    main()
