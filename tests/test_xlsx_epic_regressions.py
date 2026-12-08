"""work-2si: real-workbook contracts captured from 2ab0d8d, never the candidate."""

import os
from pathlib import Path
import stat
import subprocess
import sys
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

import xlsx_to_md


U64 = "18446744073709551615"
PREVIOUS = "18446744073709551614"
I64 = "9223372036854775807"
UNSIGNED = "9223372036854775808"
MIN_I64 = "-9223372036854775808"


def workbook(path, values):
    book = Workbook()
    sheet = book.active
    sheet.title = "Sheet"
    sheet.append(["identifier", "keep"])
    for value in values:
        sheet.append([value, 1])  # Retain blank rows and exercise another column.
    other = book.create_sheet("Control")
    other.append(["value"])
    other.append([7])
    book.save(path)
    book.close()


def markdown(cells):
    return (
        "## Sheet\n| identifier | keep |\n| --- | --- |\n"
        + "\n".join(f"| {cell} | 1 |" for cell in cells)
        + "\n\n## Control\n| value |\n| --- |\n| 7 |"
    ).encode("utf-8")


@pytest.mark.parametrize("values,cells", [
    ([U64, None, PREVIOUS], [U64, "", PREVIOUS]),
    ([None, PREVIOUS, U64], ["", PREVIOUS, U64]),
    ([PREVIOUS, U64, None], [PREVIOUS, U64, ""]),
    ([U64, PREVIOUS], [U64, PREVIOUS]),
    (["00" + U64, "-1", None], ["00" + U64, "-1", ""]),
    (["00" + U64, "-1"], ["00" + U64, "-1"]),
    ([U64, "-1", "1.5"], [U64, "-1", "1.5"]),
    ([U64, "1.5", None], [U64, "1.5", ""]),
    ([U64, "-1.5"], ["1.844674e+19", "-1.500000e+00"]),
    ([U64, "-0"], [U64, "0"]),
    ([UNSIGNED, None], [UNSIGNED, ""]),
    ([UNSIGNED, "-1"], [UNSIGNED, "-1"]),
    (["-1", UNSIGNED], ["-1", UNSIGNED]),
    ([U64, None, True, 1], [U64, "", "True", "1"]),
    ([U64, None, 1, True], [U64, "", "1", "True"]),
    ([U64, "-1", False, 0], [U64, "-1", "False", "0"]),
    ([I64, None], ["9.223372e+18", "NaN"]),
    ([MIN_I64, None], ["-9.223372e+18", "NaN"]),
    (["18446744073709551616", None], ["1.844674e+19", "NaN"]),
    (["-9223372036854775809", None], ["-9.223372e+18", "NaN"]),
    ([U64, "18446744073709551616", None], [U64, "18446744073709551616", ""]),
    (["001", None, "002"], ["1.0", "NaN", "2.0"]),
    (["001", "002"], ["1", "2"]),
    ([U64, None, "text"], [U64, "NaN", "text"]),
    ([U64, "NA", "text"], [U64, "NaN", "text"]),
    (["001", "\u00a0002", None], ["001", "002", "NaN"]),
])
def test_integer_inference_published_bytes(tmp_path, values, cells):
    source = tmp_path / "identifiers.xlsx"
    output = source.with_suffix(".md")
    workbook(source, values)
    assert xlsx_to_md.convert_file(source, output, quiet=True)
    assert output.read_bytes() == markdown(cells)
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}


@pytest.mark.parametrize("token", ["", "NA", "NaN", "None", "NULL", "#N/A", "<NA>"])
@pytest.mark.parametrize("boundary,fallback", [(U64, True), (UNSIGNED, True), (I64, False)])
def test_na_tokens_at_integer_boundaries(tmp_path, token, boundary, fallback):
    source = tmp_path / "tokens.xlsx"
    workbook(source, [boundary, token, "001"])
    output = source.with_suffix(".md")
    # #N/A is an Excel error cell; the backend supplies a native NaN for it.
    cells = [boundary, "NaN" if token == "#N/A" else token, "001"] if fallback else [
        "9.223372e+18", "NaN", "1.000000e+00",
    ]
    assert xlsx_to_md.convert_file(source, output, quiet=True)
    assert output.read_bytes() == markdown(cells)


@pytest.mark.parametrize("space", ["\u00a0", "\u2003", "\u2009", "\u202f", "\u3000"])
@pytest.mark.parametrize("side", ["before", "after", "both"])
def test_unicode_whitespace_keeps_leading_zeros(tmp_path, space, side):
    prefix = space if side in {"before", "both"} else ""
    suffix = space if side in {"after", "both"} else ""
    source = tmp_path / "whitespace.xlsx"
    workbook(source, [prefix + "001" + suffix, prefix + "002" + suffix])
    assert xlsx_to_md.convert_file(source, source.with_suffix(".md"), quiet=True)
    assert source.with_suffix(".md").read_bytes() == markdown(["001", "002"])


@pytest.mark.parametrize("space", [" ", "\t", "\r", "\n", "\r\n", " \t\n"])
def test_ascii_whitespace_numeric_inference(tmp_path, space):
    source = tmp_path / "ascii.xlsx"
    workbook(source, [space + "001" + space, space + "002" + space])
    assert xlsx_to_md.convert_file(source, source.with_suffix(".md"), quiet=True)
    assert source.with_suffix(".md").read_bytes() == markdown(["1", "2"])


@pytest.mark.parametrize("values", [["٠٠١", "٠٠٢"], ["００１", "００２"], ["००१", "००२"]])
def test_unicode_digit_controls(tmp_path, values):
    source = tmp_path / "digits.xlsx"
    workbook(source, values)
    assert xlsx_to_md.convert_file(source, source.with_suffix(".md"), quiet=True)
    assert source.with_suffix(".md").read_bytes() == markdown(values)


@pytest.mark.parametrize("extension", [".xlsx", ".csv"])
@pytest.mark.parametrize("existing", [False, True])
def test_long_filename_default_destination(tmp_path, extension, existing):
    source = tmp_path / ("a" * 240 + extension)
    if extension == ".xlsx":
        workbook(source, ["001", "002"])
        expected = markdown(["1", "2"])
    else:
        source.write_bytes(b"value\n1\n2\n")
        expected = b"| value |\n| --- |\n| 1 |\n| 2 |"
    output = source.with_suffix(".md")
    if existing:
        output.write_bytes(b"previous bytes")
        output.chmod(0o640)
    result = subprocess.run([sys.executable, xlsx_to_md.__file__, str(source), "--quiet"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert output.read_bytes() == expected
    if existing and os.name == "posix":
        assert stat.S_IMODE(output.stat().st_mode) == 0o640
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}


@pytest.mark.parametrize("ordinary", [False, True])
@pytest.mark.parametrize("failures", [0, 1, 2])
def test_long_filename_folder_outcomes(tmp_path, ordinary, failures):
    source = tmp_path / "input"
    source.mkdir()
    long_source = source / ("a" * 240 + ".xlsx")
    workbook(long_source, ["001", "002"])
    if ordinary:
        workbook(source / "good.xlsx", ["001", "002"])
    output = tmp_path / "output"
    output.mkdir()
    for index in range(failures):
        # A malformed OOXML archive fails in both converters. Plain text can
        # fall through to MarkItDown's text converter in the compatibility base.
        with ZipFile(source / f"bad-{index}.xlsx", "w") as archive:
            archive.writestr("xl/workbook.xml", "<broken>")
        (output / f"bad-{index}.md").write_bytes(b"keep me")
    assert xlsx_to_md.process_folder(source, output, quiet=True) == {
        "total": 1 + ordinary + failures, "success": 1 + ordinary, "failed": failures,
    }
    assert (output / long_source.with_suffix(".md").name).read_bytes() == markdown(["1", "2"])
    if ordinary:
        assert (output / "good.md").read_bytes() == markdown(["1", "2"])
    for index in range(failures):
        assert (output / f"bad-{index}.md").read_bytes() == b"keep me"
    assert len(list(output.iterdir())) == 1 + ordinary + failures


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission contract")
@pytest.mark.parametrize("mask", [0o022, 0o077])
def test_long_destination_permissions_under_umask(tmp_path, mask):
    source = tmp_path / "source.xlsx"
    workbook(source, ["001", "002"])
    output = tmp_path / ("b" * 240 + ".md")
    script = """
import os, sys
from pathlib import Path
from xlsx_to_md import convert_file
os.umask(int(sys.argv[3]))
assert convert_file(Path(sys.argv[1]), Path(sys.argv[2]), quiet=True)
"""
    result = subprocess.run([sys.executable, "-c", script, str(source), str(output), str(mask)],
                            cwd=Path(xlsx_to_md.__file__).parent, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert output.read_bytes() == markdown(["1", "2"])
    assert stat.S_IMODE(output.stat().st_mode) == (0o666 & ~mask)
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}
