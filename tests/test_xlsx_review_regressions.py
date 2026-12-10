"""Review regressions: expected behavior captured from pre-fix dd6928c."""

import os
import stat
import subprocess
import sys

from openpyxl import Workbook
import pytest

import xlsx_to_md
from xlsx_to_md import convert_file


def _workbook(path, header, values):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet"
    sheet.append([header])
    for value in values:
        sheet.append([value])
    workbook.save(path)
    workbook.close()


def test_large_numeric_column_preserves_decimal_precision(tmp_path):
    source = tmp_path / "amounts.xlsx"
    output = tmp_path / "amounts.md"
    _workbook(source, "amount", [10000000, -123456.789])

    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == (
        b"## Sheet\n| amount |\n| --- |\n"
        b"| 10000000.000 |\n| -123456.789 |"
    )


def test_unicode_digit_strings_preserve_spelling_and_leading_zeros(tmp_path):
    source = tmp_path / "identifiers.xlsx"
    output = tmp_path / "identifiers.md"
    _workbook(source, "identifier", ["٠٠١٢٣", "٠٠٤٥٦"])

    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == (
        "## Sheet\n| identifier |\n| --- |\n| ٠٠١٢٣ |\n| ٠٠٤٥٦ |"
    ).encode("utf-8")


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission contract")
def test_output_preserves_existing_and_normal_new_file_permissions(tmp_path):
    source = tmp_path / "source.xlsx"
    _workbook(source, "value", [1])
    existing = tmp_path / "existing.md"
    existing.write_text("previous contents", encoding="utf-8")
    existing.chmod(0o664)
    fresh = tmp_path / "fresh.md"
    control = tmp_path / "normal-file.md"
    # Compare with ordinary file creation under the current umask without
    # changing process-global umask state in the test runner.
    control.write_text("control", encoding="utf-8")
    expected_new_mode = stat.S_IMODE(control.stat().st_mode)

    assert convert_file(source, existing, quiet=True)
    assert convert_file(source, fresh, quiet=True)
    expected_output = b"## Sheet\n| value |\n| --- |\n| 1 |"
    assert existing.read_bytes() == fresh.read_bytes() == expected_output
    assert {
        "existing": stat.S_IMODE(existing.stat().st_mode),
        "new": stat.S_IMODE(fresh.stat().st_mode),
    } == {"existing": 0o664, "new": expected_new_mode}


@pytest.mark.parametrize("existing", [True, False], ids=["existing", "missing"])
def test_relative_output_symlink_updates_published_target(tmp_path, existing):
    source = tmp_path / "source.xlsx"
    _workbook(source, "value", [7])
    target = tmp_path / "published" / "report.md"
    target.parent.mkdir()
    if existing:
        target.write_bytes(b"previous contents")
    link = tmp_path / "report.md"
    link.symlink_to(target.relative_to(link.parent))

    assert convert_file(source, link, quiet=True)
    assert link.is_symlink()
    assert link.readlink() == target.relative_to(link.parent)
    assert link.resolve() == target.resolve()
    assert target.read_bytes() == b"## Sheet\n| value |\n| --- |\n| 7 |"


@pytest.mark.skipif(os.name != "posix", reason="POSIX FIFO contract")
@pytest.mark.parametrize("symlink", [False, True], ids=["direct", "symlink"])
def test_fifo_output_reaches_reader_and_preserves_pipe(tmp_path, symlink):
    source = tmp_path / "source.xlsx"
    _workbook(source, "value", [7])
    fifo = tmp_path / "fifo.md"
    os.mkfifo(fifo)
    original = fifo.stat()
    destination = fifo
    if symlink:
        destination = tmp_path / "report.md"
        destination.symlink_to(fifo.name)

    # Keep a reader connected while the subprocess writes a single small table.
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        subprocess.run(
            [sys.executable, xlsx_to_md.__file__, source, "--output", destination, "--quiet"],
            capture_output=True, check=True, timeout=10,
        )
        assert os.read(reader, 4096) == b"## Sheet\n| value |\n| --- |\n| 7 |"
    finally:
        os.close(reader)
    assert stat.S_ISFIFO(fifo.stat().st_mode)
    assert (fifo.stat().st_dev, fifo.stat().st_ino) == (original.st_dev, original.st_ino)
    if symlink:
        assert destination.is_symlink()
