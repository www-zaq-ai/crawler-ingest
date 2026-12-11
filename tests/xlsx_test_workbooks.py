"""Workbook builders for XLSX regression tests."""

from openpyxl import Workbook


def write_identifier_workbook(path, values, *, title):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(["identifier", "keep"])
    for value in values:
        sheet.append([value, 1])  # Keep missing cells, including trailing ones.
    control = book.create_sheet("Control")
    control.append(["value"])
    control.append([7])
    book.save(path)
    book.close()
