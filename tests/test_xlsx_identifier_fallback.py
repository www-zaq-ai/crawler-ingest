"""Ordered inference contracts captured from the actual 2ab0d8d converter.

These expectations are independent of the streaming implementation. Each case
publishes a real workbook, including a successful sibling worksheet.
"""

import sys

import pytest

import xlsx_to_md
from xlsx_test_workbooks import write_identifier_workbook


POSITIVE = "18446744073709551616"
NEGATIVE = "-9223372036854775809"


def assert_published(tmp_path, values, cells):
    source = tmp_path / "identifiers.xlsx"
    output = source.with_suffix(".md")
    write_identifier_workbook(source, values, title="Identifiers")
    output.write_bytes(b"previous output")

    assert xlsx_to_md.convert_file(source, output, quiet=True)
    assert output.read_bytes() == (
        "## Identifiers\n| identifier | keep |\n| --- | --- |\n"
        + "\n".join(f"| {cell} | 1 |" for cell in cells)
        + "\n\n## Control\n| value |\n| --- |\n| 7 |"
    ).encode("utf-8")
    assert {p.name for p in tmp_path.iterdir()} == {source.name, output.name}


@pytest.mark.parametrize("boundary", [POSITIVE, NEGATIVE])
@pytest.mark.parametrize("values,cells", [
    ([True, "001", "1", "BOUND"], ["True", "001", "1", "BOUND"]),
    ([True, "BOUND", "001", "1"], ["True", "BOUND", "001", "1"]),
    ([False, "000", "0", "BOUND"], ["False", "000", "0", "BOUND"]),
    ([True, 1, "001", "BOUND"], ["True", "1", "001", "BOUND"]),
    ([False, 0, "001", "BOUND"], ["False", "0", "001", "BOUND"]),
    (["001", True, "1", "BOUND"], ["1", "None", "1", "BOUND"]),
    (["BOUND", "001", True], ["BOUND", "1", "None"]),
    (["001", "BOUND", False], ["1", "BOUND", "None"]),
    ([1, True, "001", "BOUND"], ["1", "None", "1", "BOUND"]),
    ([0, False, "001", "BOUND"], ["0", "None", "1", "BOUND"]),
    (["001", "BOUND", "1"], ["1", "BOUND", "1"]),
])
def test_ordered_integer_overflow(tmp_path, boundary, values, cells):
    assert_published(tmp_path,
                     [boundary if v == "BOUND" else v for v in values],
                     [boundary if v == "BOUND" else v for v in cells])


@pytest.mark.parametrize("boundary,rendered", [
    (POSITIVE, "1.844674e+19"), (NEGATIVE, "-9.223372e+18"),
])
@pytest.mark.parametrize("values,cells", [
    ([True, "001", "BOUND", None], ["1.000000e+00", "1.000000e+00", "FLOAT", "NaN"]),
    ([None, True, "001", "BOUND"], ["NaN", "1.000000e+00", "1.000000e+00", "FLOAT"]),
    (["001", None, True, "BOUND"], ["1.000000e+00", "NaN", "1.000000e+00", "FLOAT"]),
    ([True, "001", "BOUND", "NA"], ["1.000000e+00", "1.000000e+00", "FLOAT", "NaN"]),
    ([True, "001", "BOUND", "1.5"], ["1.000000e+00", "1.000000e+00", "FLOAT", "1.500000e+00"]),
    (["1.5", "BOUND", True, "001"], ["1.500000e+00", "FLOAT", "1.000000e+00", "1.000000e+00"]),
])
def test_overflow_with_float_inference(tmp_path, boundary, rendered, values, cells):
    assert_published(tmp_path,
                     [boundary if v == "BOUND" else v for v in values],
                     [rendered if v == "FLOAT" else v for v in cells])


@pytest.mark.parametrize("values,cells", [
    ([True, "001", "9223372036854775807"], ["1", "1", "9223372036854775807"]),
    ([True, "001", "9223372036854775808"], ["1", "1", "9223372036854775808"]),
    ([True, "001", "-9223372036854775808"], ["1", "1", "-9223372036854775808"]),
    ([True, "001", "1"], ["1", "1", "1"]),
    (["001", True, "1"], ["1", "1", "1"]),
    (["-0", "1.5"], ["-0.0", "1.5"]),
    (["1.5", "-0"], ["1.5", "-0.0"]),
    (["-0", None], ["-0.0", "NaN"]),
    ([None, "-0", "1.5"], ["NaN", "-0.0", "1.5"]),
    (["-0", "1.5", "NA"], ["-0.0", "1.5", "NaN"]),
    (["-0", "1", None], ["-0.0", "1.0", "NaN"]),
    (["-0", "1"], ["0", "1"]),
    (["-00", "+0", "001"], ["0", "0", "1"]),
    (["-00", "1.5"], ["-0.0", "1.5"]),
    (["-0", "1e-8"], ["-0.000000e+00", "1.000000e-08"]),
    (["-0", "text"], ["-0", "text"]),
    (["-0", "18446744073709551615", None], ["-0", "18446744073709551615", ""]),
])
def test_range_and_signed_zero_controls(tmp_path, values, cells):
    assert_published(tmp_path, values, cells)


@pytest.mark.parametrize("values,cells", [
    ([True, "TRUE", True], ["True", "TRUE", "True"]),
    ([False, "FALSE", False], ["False", "FALSE", "False"]),
    ([True, "TRUE", False], ["True", "TRUE", "False"]),
    ([False, "TRUE", True], ["False", "TRUE", "True"]),
    ([True, "TRUE", None], ["True", "TRUE", "NaN"]),
    ([False, "TRUE", "NA"], ["False", "TRUE", "NaN"]),
    ([True, "#N/A", "TRUE"], ["True", "NaN", "TRUE"]),
    (["TRUE", True, 1], ["True", "True", "True"]),
    (["FALSE", False, 0], ["False", "False", "False"]),
    (["TRUE", False, 0], ["True", "False", "False"]),
    (["TRUE", 1, True], ["TRUE", "1", "1"]),
    (["FALSE", 0, False], ["FALSE", "0", "0"]),
    ([None, True, "TRUE"], ["NaN", "True", "True"]),
    (["NA", False, "FALSE"], ["NaN", "False", "False"]),
    ([True, 1, False], ["1", "1", "0"]),
    ([False, 0, True], ["0", "0", "1"]),
    ([True, None, False], ["1.0", "NaN", "0.0"]),
    ([True, False, True], ["True", "False", "True"]),
])
def test_boolean_retry_and_equal_integer_objects(tmp_path, values, cells):
    assert_published(tmp_path, values, cells)


@pytest.mark.parametrize("digits", [310, 5000])
def test_oversized_text_identifier_preserves_workbook(tmp_path, digits):
    identifier = "9" * digits
    assert_published(tmp_path, [identifier, "text"], [identifier, "text"])


@pytest.mark.parametrize("sign", ["", "-"])
def test_oversized_padded_identifier_preserves_column(tmp_path, sign):
    identifier = sign + "0" * 5000 + "1"
    assert_published(tmp_path, [identifier, "002"], [identifier, "002"])


def test_short_padded_values_remain_numeric(tmp_path):
    assert_published(tmp_path, ["001", "002"], ["1", "2"])


@pytest.mark.parametrize("mode", [None, "--images-dir", "--describe-images"],
                         ids=["default", "images-dir", "describe-images"])
def test_float_overflow_identifier_with_blank_preserves_identifier(tmp_path, monkeypatch, mode):
    # The legacy converter coerces the identifier to inf when a blank is present.
    identifier = "9" * 310
    values = [identifier, None]
    if mode is None:
        assert_published(tmp_path, values, [identifier, "NaN"])
        return

    source = tmp_path / "identifiers.xlsx"
    write_identifier_workbook(source, values, title="Identifiers")
    args = ["xlsx_to_md.py", str(source), "--quiet", mode]
    if mode == "--images-dir":
        args.append(str(tmp_path / "images"))
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as result:
        xlsx_to_md.main()
    assert result.value.code == 0
    markdown = source.with_suffix(".md").read_text(encoding="utf-8")
    assert f"| {identifier} | 1 |\n| NaN | 1 |" in markdown
