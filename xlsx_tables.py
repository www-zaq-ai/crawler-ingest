"""Write XLSX tables without a DataFrame, HTML tree, or document-sized string.

Two read-only passes retain column summaries, then emit rows. openpyxl still
owns workbook metadata/shared strings; memory is not strictly constant for every
XLSX producer. The default and Office image paths share the per-worksheet writer.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
import math
import re
from sys import float_info, get_int_max_str_digits
from typing import TextIO


# pandas.read_excel's default missing-value spellings, retained for compatibility.
_NA = {"", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN",
       "-nan", "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN",
       "None", "n/a", "nan", "null"}
# The legacy numeric parser accepts ASCII digits, unlike Python int/float.
# Unicode digit strings are identifiers and must retain their original spelling.
_NUMBER = re.compile(r"[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|inf(?:inity)?)\Z", re.I | re.ASCII)
_INTEGER = re.compile(r"[+-]?\d+\Z", re.ASCII)
# Integer-to-float conversion overflows at half an ULP above the largest float.
_FLOAT_OVERFLOW_DIGITS = str(int(float_info.max) + int(math.ulp(float_info.max)) // 2)
_ASCII_WHITESPACE = " \t\r\n\v\f"
_ERROR_HEADER = float("nan")
_MIN_HEADER_DELTA = timedelta(microseconds=-(2 ** 63) + 1)
_MAX_HEADER_DELTA = timedelta(microseconds=2 ** 63 - 1)
_TRUE = {"True", "TRUE", "true"}
_FALSE = {"False", "FALSE", "false"}


def _value(cell):
    if cell.data_type == "e":
        return _ERROR_HEADER
    value = cell.value
    # Keep the Excel reader's original blank/NA spellings. Numeric inference
    # can return the original object column without normalizing missing values.
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _missing(value):
    return value is None or (isinstance(value, str) and value in _NA) or (
        isinstance(value, float) and math.isnan(value)
    )


def _numeric(value):
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        text = value.strip(_ASCII_WHITESPACE)
        if _INTEGER.fullmatch(text):
            if len(text) < len(_FLOAT_OVERFLOW_DIGITS):
                return int(text)
            # Count leading zeros toward Python's decimal conversion limit.
            # An over-limit token leaves the whole column in its original form.
            digit_limit = get_int_max_str_digits()
            if digit_limit and len(text) - (text[0] in "+-") > digit_limit:
                return None
            digits = text.lstrip("+-0")
            if (len(digits), digits) >= (len(_FLOAT_OVERFLOW_DIGITS), _FLOAT_OVERFLOW_DIGITS):
                return None
            number = int(digits or "0")
            return -number if text.startswith("-") else number
        if _NUMBER.fullmatch(text):
            return float(text)
    return None


def _timedelta_text(value):
    seconds = value.seconds
    sign = "+" if value.days < 0 else ""
    text = f"{value.days} days {sign}{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    if value.microseconds:
        text += f".{value.microseconds:06d}"
    return text


@dataclass
class _Column:
    count: int = 0
    numeric: bool = True
    boolean: bool = True
    native_boolean: bool = True
    dates: bool = True
    deltas: bool = True
    midnight: bool = True
    date_precision: int = 0
    delta_days_only: bool = True
    floating: bool = False
    signed: bool = False
    unsigned: bool = False
    overflow: bool = False
    first_boolean: bool = False
    decimals: int = 1
    whole_width: int = 0
    small: bool = False
    large: bool = False
    zero: object = None
    one: object = None

    def observe(self, value, *, first):
        if first:
            self.first_boolean = isinstance(value, bool)
        if _missing(value):
            return
        self.count += 1
        # The legacy parser interns equal int/bool objects in mixed columns.
        # Only 0/False and 1/True need representatives, not a value-sized cache.
        if isinstance(value, (int, bool)):
            if value == 0 and self.zero is None:
                self.zero = value
            elif value == 1 and self.one is None:
                self.one = value
        self.native_boolean &= isinstance(value, bool)
        self.boolean &= isinstance(value, bool) or (
            isinstance(value, str) and value in _TRUE | _FALSE
        ) or (
            isinstance(value, int) and isinstance(
                self.zero if value == 0 else self.one if value == 1 else None, bool,
            )
        )
        self.dates &= isinstance(value, datetime)
        self.deltas &= isinstance(value, timedelta)
        if isinstance(value, datetime):
            self.midnight &= not any((value.hour, value.minute, value.second, value.microsecond))
            if value.microsecond:
                self.date_precision = max(self.date_precision, 3 if value.microsecond % 1000 == 0 else 6)
        if isinstance(value, timedelta):
            self.delta_days_only &= value.seconds == 0 and value.microseconds == 0
        number = _numeric(value)
        self.numeric &= number is not None
        if number is not None:
            self.floating |= isinstance(number, float)
            if isinstance(number, int) and not isinstance(number, bool):
                # The legacy parser's signed and unsigned 64-bit arrays cannot
                # represent a uint64 together with signed integers or NA. That
                # conflict returns the raw column, even with fractional peers.
                self.signed |= -(2 ** 63) <= number < 0
                self.unsigned |= 2 ** 63 <= number < 2 ** 64
                self.overflow |= number < -(2 ** 63) or number >= 2 ** 64
            if math.isfinite(number):
                # HTML float formatting has no positive-number sign padding.
                # Counting that space can incorrectly select scientific notation
                # and round away significant decimal digits in another row.
                fixed = f"{number:.6f}"
                self.decimals = max(self.decimals, len(fixed.split(".")[1].rstrip("0")))
                self.whole_width = max(self.whole_width, len(fixed.split(".")[0]))
                self.small |= 0 < abs(number) < 1e-6
                self.large |= abs(number) > 1e6

    def render(self, value, rows):
        missing = self.count < rows
        # Overflow without floats yields a Python-int object column. Its bool
        # slots are None in the legacy parser. If the first slot is a bool,
        # the subsequent boolean inference retries the ORIGINAL values and
        # retains their spellings. Keep the first cell's type, including a
        # leading blank, to model that retry without retaining any rows.
        overflow_objects = self.overflow and not (self.floating or missing)
        raw_numeric = self.numeric and (
            (self.unsigned and (self.signed or missing))
            or (overflow_objects and self.first_boolean)
        )
        if not raw_numeric and _missing(value):
            value = None
        elif isinstance(value, float) and math.isnan(value):
            return "NaN"
        if self.count and self.dates:
            if value is None:
                return "NaT"
            text = f"{value.year}-{value.month:02d}-{value.day:02d}"
            if not self.midnight:
                text += f" {value.hour:02d}:{value.minute:02d}:{value.second:02d}"
            if self.date_precision:
                text += f".{value.microsecond:06d}"[:self.date_precision + 1]
            return text
        if self.count and self.deltas:
            if value is None:
                return "NaT"
            if self.delta_days_only:
                return f"{value.days} days"
            return _timedelta_text(value)
        if value is None:
            return "NaN"
        if self.count and self.boolean and (
            (self.native_boolean and not missing)
            or (not self.numeric and not self.first_boolean)
        ):
            # Object inference skips the boolean retry when its first value is
            # a native bool/int. Otherwise equal ints interned to bools above
            # participate too. Pure numeric bool/int columns remain numeric.
            return str(bool(value) if isinstance(value, (int, bool)) else value in _TRUE)
        if self.numeric and not raw_numeric:
            if overflow_objects and isinstance(value, bool):
                return "None"
            number = _numeric(value)
            if not self.floating and not missing:
                return str(int(number))
            # Parsing integer strings as ints during inference must not erase
            # signed zero when the final dtype is float. Integer-only columns
            # still normalize every spelling of zero to "0".
            if number == 0 and isinstance(value, str):
                number = float(value.strip(_ASCII_WHITESPACE))
            scientific = self.small or (self.large and self.whole_width + 1 + self.decimals > 12)
            return f"{number:.6e}" if scientific else f"{number:.{self.decimals}f}"
        if isinstance(value, float):
            text = f"{value:.6f}".rstrip("0")
            return text + "0" if text.endswith(".") else text
        if isinstance(value, (int, bool)) and not raw_numeric:
            if value == 0 and self.zero is not None:
                value = self.zero
            elif value == 1 and self.one is not None:
                value = self.one
        # DataFrame object columns print control characters as literal escapes.
        return str(value).replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")


def _cell_text(text, *, literal):
    text = str(text).strip().replace("  ", "\u00a0\u00a0")
    text = re.sub(r"[\t \r\n]*[\r\n][\t \r\n]*", "\n", text)
    text = re.sub(r"[\t ]+", " ", text).strip().replace("\n", " ")
    if literal:
        # Match the image path's legacy escaping before adding table separators.
        text = re.sub(r"([]\\&<`[>~=+|])", r"\\\1", text)
        text = re.sub(r"(\s|^)(-+|#{1,6})(?=\s|$)", r"\1\\\2", text)
        text = re.sub(r"((?:\s|^)[0-9]{1,9})([.)])(?=\s|$)", r"\1\\\2", text)
    return text.replace("*", r"\*").replace("_", r"\_")


def _headers(values, width):
    names = [value if value != "" else f"Unnamed: {i}" for i, value in enumerate(values)]
    names.extend(f"Unnamed: {i}" for i in range(len(names), width))
    # Reserve explicit suffixes before deduplicating (a,a,a.1 -> a,a.2,a.1).
    reserved = set(names)
    used = set()
    next_suffix = {}
    result = [None] * width
    # Explicit names take priority over names assigned to blank header cells.
    unnamed = {i for i in range(width) if i >= len(values) or values[i] == ""}
    for index in sorted(range(width), key=lambda i: i in unnamed):
        name = names[index]
        candidate = name
        if candidate in used:
            # Equal typed names can have different suffix prefixes (1 and True).
            base = str(name)
            suffix = next_suffix.get(base, 1)
            candidate = f"{base}.{suffix}"
            while candidate in reserved or candidate in used:
                suffix += 1
                candidate = f"{base}.{suffix}"
            next_suffix[base] = suffix + 1
        used.add(candidate)
        result[index] = candidate
    return _format_headers(result)


def _format_headers(names):
    # The legacy DataFrame infers the index type after duplicate names become
    # strings. Homogeneous numeric and timedelta indexes can change spelling.
    present = [name for name in names if name is not _ERROR_HEADER]
    if present and all(
        isinstance(name, timedelta) and _MIN_HEADER_DELTA <= name <= _MAX_HEADER_DELTA
        for name in present
    ):
        return ["NaT" if name is _ERROR_HEADER else _timedelta_text(name) for name in names]
    if any(type(name) is float for name in names) and all(
        type(name) in (int, float) for name in names
    ):
        integers = [name for name in names if type(name) is int]
        lowest = min(integers, default=0)
        highest = max(integers, default=0)
        # Incompatible signed and unsigned integers keep the index as objects.
        if -(2 ** 63) <= lowest and highest < 2 ** 64 and not (lowest < 0 and highest >= 2 ** 63):
            return [float(name) for name in names]
    return names


def write_worksheet_table(sheet, output: TextIO, *, literal_cells=False):
    """Write one worksheet's table into a caller-owned text stream."""
    cell_text = partial(_cell_text, literal=literal_cells)
    # Ignore dimensions: producers can leave stale or style-only used ranges.
    sheet.reset_dimensions()
    columns = []
    headers = []
    width = last_row = 0
    for row_number, row in enumerate(sheet.iter_rows(), 1):
        for index, cell in enumerate(row):
            value = _value(cell)
            if value != "":
                width = max(width, index + 1)
                last_row = row_number
            if row_number == 1:
                headers.append(value)
            else:
                while len(columns) <= index:
                    columns.append(_Column())
                columns[index].observe(value, first=row_number == 2)
    if not width:
        output.write("|\n|  |")
        return
    while len(columns) < width:
        columns.append(_Column())
    names = _headers(headers[:width], width)
    output.write("| " + " | ".join(map(cell_text, names)) + " |\n")
    output.write("| " + " | ".join("---" for _ in range(width)) + " |")
    rows = last_row - 1
    # Exhaust the iterator even after the last data row so its ZIP reader closes.
    for row_number, row in enumerate(sheet.iter_rows(), 1):
        if row_number == 1 or row_number > last_row:
            continue
        output.write("\n| ")
        for index in range(width):
            if index:
                output.write(" | ")
            value = _value(row[index]) if index < len(row) else ""
            output.write(cell_text(columns[index].render(value, rows)))
        output.write(" |")


@contextmanager
def open_xlsx_workbook(input_path):
    """Open a read-only workbook with cached formula values."""
    from openpyxl import load_workbook

    # Own the input stream too: openpyxl cannot close its archive if loading fails.
    with open(input_path, "rb") as source:
        workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
        try:
            yield workbook
        finally:
            workbook.close()


def write_xlsx_markdown(input_path, output: TextIO):
    """Write ordinary worksheet tables, skipping chartsheets and embedded images."""
    with open_xlsx_workbook(input_path) as workbook:
        for index, sheet in enumerate(workbook.worksheets):
            if index:
                output.write("\n\n")
            heading = f"## {sheet.title}".rstrip()
            output.write(heading + "\n")
            write_worksheet_table(sheet, output)
