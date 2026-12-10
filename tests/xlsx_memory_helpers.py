"""Fixture population and environment metadata for XLSX memory benchmarks."""

import importlib.metadata
import platform
import sys


def populate_worksheet(sheet, rows, columns):
    sheet.append([f"column-{column}" for column in range(columns)])
    for row in range(rows):
        sheet.append([f"item-{row}-{column}" for column in range(columns)])


def environment_metadata():
    dependencies = {}
    for name in ("markitdown", "openpyxl", "pandas", "numpy", "lxml", "markdownify"):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "dependencies": dependencies,
    }
