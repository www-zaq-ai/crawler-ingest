"""Real workbooks compared with the pinned, pre-fix MarkItDown XLSX backend."""

from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
import os
import stat
from unittest.mock import MagicMock, patch
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.chart import BarChart, Reference
from openpyxl.drawing.image import Image
from PIL import Image as PILImage
import pytest

from xlsx_to_md import convert_file, process_folder
from xlsx_tables import write_xlsx_markdown


CASES = {
    "Headers": [[None, "same", "same", "same.1", None, 2, True, "a\nb"],
                [1, 2, 3, 4, 5, 6, 7, 8]],
    "Text": [["text", "blank", "NA"],
             ["  a   b\tc\nd\r e  ", None, "NA"],
             ["*a*_b\\c|d <b>&lt;", "", "null"],
             ["Héllo 世界 a\u00a0b", None, "None"]],
    "Types": [["integer", "float", "bool", "date", "datetime", "mixed", "numeric text"],
              [1, 1.25, True, date(2024, 1, 2), datetime(2024, 1, 2, 12, 3, 4), 1, "001"],
              [2, 2.5, False, date(2024, 1, 3), datetime(2024, 1, 3, 1), 1.25, "2"],
              [None, None, None, None, None, "text", None]],
    "Floats": [["a", "b", "c", "d", "e"],
               [1.12345, 0.00000012, 1e10, 1.0, 2],
               [2.1, 1.123456789, 1.2, 2.5, None]],
    "Blank rows": [["a", "b"], [None, None], [1, None], [None, None], [None, None]],
    "Empty": [],
    "Header only": [["a", "b"]],
    "No header": [[None, None], [1, "hello"], [2, "world"]],
    "Bool blanks": [["a", "b"], [True, True], [None, False], [False, None]],
    "Numeric strings": [["a", "b", "c"], ["001", "1.1", "TRUE"],
                        ["02", "2", "false"], ["NA", None, None]],
    "Dates blanks": [["date", "time", "delta"],
                     [date(2024, 1, 2), time(12, 30), timedelta(days=1, hours=2)],
                     [None, None, None],
                     [date(2024, 1, 3), time(1), timedelta(seconds=30)]],
    "Errors": [["error", "formula"], ["#DIV/0!", "=1+1"], ["#N/A", "=SUM(A1:A2)"]],
    "Ragged": [["first"], [1, "new column"], [2]],
    "NA tokens": [["a", "b"], ["#N/A N/A", "<NA>"], ["NULL", "nan"], ["N/A", "n/a"]],
    "Unnamed collisions": [[None, "Unnamed: 0", "a", "a", "a.1", None, "Unnamed: 5"],
                           [1, 2, 3, 4, 5, 6, 7]],
    "Bool numeric": [["a", "b", "c", "d"], [True, True, True, "True"],
                     [1, 2.5, "yes", "FALSE"], [2, None, False, "NA"]],
    "Fractional dates": [["dt", "td"],
                         [datetime(2024, 1, 1, 1, 2, 3, 123000), timedelta(seconds=1, microseconds=123000)],
                         [datetime(2024, 1, 2), timedelta(seconds=2)]],
    "Header types": [[datetime(2024, 1, 1), True, 1, 1.2, "#N/A"], [1, 2, 3, 4, 5]],
    "Infinities": [["a", "b"], ["inf", "+inf"], ["-inf", "-Infinity"], ["2", "3.5"]],
    "Mixed objects": [["rounding", "bool equality"], [1e-8, "TRUE"],
                      [False, True], ["text", -3], [None, 1]],
    "Day deltas": [["a", "b"], [timedelta(days=1), timedelta(seconds=-30)],
                   [timedelta(days=2), timedelta(days=-2, hours=1)]],
    "Boolean spelling": [["a", "b"], ["tRuE", "fAlse"], ["true", "FALSE"]],
    "Early dates": [["date"], [date(100, 1, 2)], [date(101, 1, 3)]],
}


def make_workbook(path, cases):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in cases.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    workbook.save(path)
    workbook.close()


def assert_compatible(source, output):
    # This is the exact backend used by dd6928c, with the same pinned packages.
    # It only sees small test workbooks, never the measured RSS worker.
    from markitdown import MarkItDown

    expected = MarkItDown().convert(str(source)).text_content
    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == expected.encode("utf-8")
    return expected


@pytest.mark.parametrize("title", CASES)
def test_cell_compatibility(tmp_path, title):
    source = tmp_path / "source.xlsx"
    make_workbook(source, {title: CASES[title]})
    assert_compatible(source, tmp_path / "output.md")


def test_explicit_empty_strings_match_blank_cells(tmp_path):
    source = tmp_path / "source.xlsx"
    # An empty rich-text run is read as an empty string by openpyxl.
    empty = CellRichText(TextBlock(InlineFont(b=True), ""))
    make_workbook(source, {
        "Empty": [[empty]],
        "Header": [[empty, "keep"], [1, 2]],
        "Interior": [["amount", "keep"], [1, 2], [empty, 3]],
        "Extent": [["value"], [1, empty], [empty]],
    })
    assert_compatible(source, tmp_path / "output.md")


@pytest.mark.parametrize("headers", [
    [1, 2.5],
    [1, "#N/A"],
    [1, 2.5, 1],
    [2 ** 63, -1, 2.5],
    [timedelta(hours=1), timedelta(days=-1, hours=1), timedelta(milliseconds=1)],
    [timedelta(days=0), timedelta(days=2)],
    [timedelta(hours=1), "#N/A"],
    [timedelta(hours=1), timedelta(hours=1)],
])
def test_typed_header_index_formatting(tmp_path, headers):
    source = tmp_path / "source.xlsx"
    make_workbook(source, {"Sheet": [headers, list(range(len(headers)))]})
    assert_compatible(source, tmp_path / "output.md")


@pytest.mark.parametrize("headers, expected", [
    (["value", "value", "value.1"], b"| value | value.2 | value.1 |"),
    ([1, True, 1], b"| 1 | True.1 | 1.1 |"),
])
def test_duplicate_header_suffixes_preserve_explicit_names_and_types(tmp_path, headers, expected):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "output.md"
    make_workbook(source, {"Sheet": [headers, [1, 2, 3]]})

    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == b"## Sheet\n" + expected + b"\n| --- | --- | --- |\n| 1 | 2 | 3 |"


def test_worksheet_heading_preserves_leading_and_interior_spaces(tmp_path):
    source = tmp_path / "source.xlsx"
    output = tmp_path / "output.md"
    make_workbook(source, {" Q1  Sales ": [["value"], [7]], "   ": [["value"], [7]]})

    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == (
        b"##  Q1  Sales\n| value |\n| --- |\n| 7 |"
        b"\n\n##\n| value |\n| --- |\n| 7 |"
    )


def test_multiple_sheets_including_hidden(tmp_path):
    source = tmp_path / "source.XLSX"
    make_workbook(source, CASES)
    workbook = load_workbook(source)
    workbook["Text"].sheet_state = "hidden"
    workbook.save(source)
    workbook.close()
    expected = assert_compatible(source, tmp_path / "output.md")
    assert expected.count("## ") == len(CASES)


def test_cached_and_uncached_formulas(tmp_path):
    source = tmp_path / "formulas.xlsx"
    make_workbook(source, {"Cached": [["number", "text", "bool", "date", "uncached"],
                                     ["=1+1", '="hello"', "=TRUE()", "=DATE(2024,1,2)", "=2+2"]]})
    workbook = load_workbook(source)
    workbook.active["D2"].number_format = "yyyy-mm-dd"
    workbook.save(source)
    workbook.close()
    # openpyxl writes formulas without cached results. Supply real cached OOXML
    # values, as Excel would, without calculating formulas in either converter.
    with ZipFile(source) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(entries["xl/worksheets/sheet1.xml"])
    values = {"A2": ("n", "2"), "B2": ("str", "hello"), "C2": ("b", "1"), "D2": ("n", "45293")}
    for cell in root.findall(".//s:c", ns):
        if cell.attrib["r"] in values:
            kind, value = values[cell.attrib["r"]]
            cell.set("t", kind)
            cell.find("s:v", ns).text = value
    entries["xl/worksheets/sheet1.xml"] = ET.tostring(root)
    with ZipFile(source, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    expected = assert_compatible(source, tmp_path / "output.md")
    assert "| 2 | hello | True | 2024-01-02 | NaN |" in expected


def test_images_chartsheets_and_styled_empty_ranges(tmp_path):
    source = tmp_path / "media.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["value"])
    sheet.append([1])
    sheet["Z100"].number_format = "0.00"  # no extra rows/columns in Markdown
    image_sheet = workbook.create_sheet("Image only")
    pixels = BytesIO()
    PILImage.new("RGB", (2, 2), "white").save(pixels, format="PNG")
    pixels.seek(0)
    image_sheet.add_image(Image(pixels), "A1")
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=1, min_row=1, max_row=2), titles_from_data=True)
    workbook.create_chartsheet("Chart").add_chart(chart)
    workbook.save(source)
    workbook.close()
    expected = assert_compatible(source, tmp_path / "output.md")
    assert "## Image only\n|\n|  |" in expected
    assert "## Chart" not in expected


def test_folder_real_workbooks_and_legacy_csv(tmp_path):
    folder = tmp_path / "input"
    folder.mkdir()
    make_workbook(folder / "book.xlsx", {"One": [["a"], [1]]})
    (folder / "values.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    output = tmp_path / "output"
    assert process_folder(folder, output, quiet=True) == {"total": 2, "success": 2, "failed": 0}
    assert "| 1 |" in (output / "book.md").read_text()
    assert (output / "values.md").read_text() == "| a | b |\n| --- | --- |\n| 1 | 2 |"


@pytest.mark.parametrize("extension", [".xls", ".csv"])
def test_legacy_dispatch_is_unchanged(tmp_path, extension):
    source = tmp_path / ("legacy" + extension)
    legacy = MagicMock()
    legacy.convert.return_value.text_content = "legacy result"
    with patch("xlsx_to_md._converter", legacy):
        assert convert_file(source, tmp_path / "output.md", quiet=True)
    legacy.convert.assert_called_once_with(str(source))
    assert (tmp_path / "output.md").read_text() == "legacy result"


@pytest.mark.parametrize("existing", [False, True])
def test_midstream_failure_preserves_destination_and_cleans_temp(tmp_path, existing):
    source = tmp_path / "input.xlsx"
    make_workbook(source, {"Sheet": [["a"], [1], [2]]})
    output = tmp_path / "output.md"
    if existing:
        output.write_bytes(b"previous contents")
    workbook = load_workbook(source, read_only=True, data_only=True)
    with patch("openpyxl.load_workbook", return_value=workbook), patch.object(workbook, "close", wraps=workbook.close) as close:
        def fail(input_path, stream):
            class BrokenOutput:
                def write(self, text):
                    stream.write(text)
                    if "---" in text:
                        raise OSError("disk full")
            write_xlsx_markdown(input_path, BrokenOutput())
        with patch("xlsx_to_md.write_xlsx_markdown", side_effect=fail):
            assert not convert_file(source, output, quiet=True)
        close.assert_called_once()
    if existing:
        assert output.read_bytes() == b"previous contents"
    else:
        assert not output.exists()
    assert {path.name for path in tmp_path.iterdir()} == ({"input.xlsx", "output.md"} if existing else {"input.xlsx"})


def test_corrupt_input_preserves_existing_output(tmp_path):
    source = tmp_path / "broken.xlsx"
    source.write_bytes(b"not a zip")
    output = tmp_path / "output.md"
    output.write_bytes(b"keep me")
    assert not convert_file(source, output, quiet=True)
    assert output.read_bytes() == b"keep me"
    assert not list(tmp_path.glob(".*.tmp"))


def test_failed_publication_preserves_existing_output(tmp_path):
    source = tmp_path / "source.xlsx"
    make_workbook(source, {"Sheet": [["a"], [1]]})
    output = tmp_path / "output.md"
    output.write_bytes(b"keep me")
    with patch("pathlib.Path.replace", side_effect=OSError("publish failed")):
        assert not convert_file(source, output, quiet=True)
    assert output.read_bytes() == b"keep me"
    assert not list(tmp_path.glob(".*.tmp"))


def test_corrupt_workbook_and_successful_sibling(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    make_workbook(source / "good.xlsx", {"Sheet": [["a"], [1]]})
    (source / "bad.xlsx").write_bytes(b"not a zip")
    output = tmp_path / "output"
    output.mkdir()
    (output / "bad.md").write_bytes(b"keep me")
    assert process_folder(source, output, quiet=True) == {"total": 2, "success": 1, "failed": 1}
    assert (output / "bad.md").read_bytes() == b"keep me"
    assert (output / "good.md").read_bytes() == b"## Sheet\n| a |\n| --- |\n| 1 |"


@pytest.mark.parametrize("extension", [".xlsx", ".csv"])
def test_long_destination_is_private_local_and_atomic(tmp_path, monkeypatch, extension):
    import xlsx_to_md

    source = tmp_path / ("source" + extension)
    if extension == ".xlsx":
        make_workbook(source, {"Sheet": [["a"], [1]]})
        expected = b"## Sheet\n| a |\n| --- |\n| 1 |"
    else:
        source.write_bytes(b"a\n1\n")
        expected = b"| a |\n| --- |\n| 1 |"
    output = tmp_path / ("a" * 240 + ".md")
    output.write_bytes(b"previous bytes")
    writer = xlsx_to_md._write_markdown

    def inspect_publication(input_path, stream):
        temporary = Path(stream.name)
        assert temporary.parent.parent == output.parent
        if os.name == "posix":
            assert stat.S_IMODE(temporary.parent.stat().st_mode) == 0o700
        writer(input_path, stream)
        stream.flush()
        assert temporary.read_bytes() == expected
        assert output.read_bytes() == b"previous bytes"

    monkeypatch.setattr(xlsx_to_md, "_write_markdown", inspect_publication)
    assert convert_file(source, output, quiet=True)
    assert output.read_bytes() == expected
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}
