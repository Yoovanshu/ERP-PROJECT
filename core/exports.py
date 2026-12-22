"""Excel downloads in one line, with a styled header row, filters and sensible column widths.

    from core.exports import xlsx_response
    return xlsx_response("fees-mba-ba-2025-27", ["Name", "Status"], rows, sheet="Fees")

Call core.audit.log("export", ...) in the view as well; exports are always recorded.

Text that a person typed (a fee transaction reference, a profile answer, a grievance subject) reaches these sheets, and a spreadsheet program reads a cell that
starts with `=` as a formula (`=HYPERLINK(...)` can send the office's other cells to a stranger), and `+`, `-` and `@` can start one too. So every text cell, and every
header, that starts with `=`, `+`, `-`, `@`, a tab or a line break is written with a single quote in front (`'=1+1`), which makes it plain text in Excel, Numbers and
Google Sheets and keeps it plain text if the sheet is saved as CSV and opened again. The one exception is a phone number or a signed
number made only of digits, spaces, brackets and hyphens (`+91 98765 43210`, `-5`): nothing in it can call a function, so it is left as it is.
"""
import datetime
import re
from decimal import Decimal

from django.http import HttpResponse
from django.utils.functional import Promise

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")
HARMLESS = re.compile(r"[+-]?[0-9][0-9 ()-]*|[+-]")  # a phone number, a signed number, or a lone sign: not a formula that does anything


def safe_text(text):
    """`text` ready for a spreadsheet cell: a single quote in front when a program could read it as a formula (see the top of this file)."""
    if text.startswith(FORMULA_STARTS) and not HARMLESS.fullmatch(text):
        return "'" + text
    return text


def _cell(value):
    if isinstance(value, Promise):
        value = str(value)
    if isinstance(value, (list, tuple)):
        value = "; ".join(str(v) for v in value)
    elif isinstance(value, dict):
        value = ", ".join(str(v) for v in value.values() if v)
    elif isinstance(value, Decimal):
        return float(value)
    elif isinstance(value, datetime.datetime) and value.tzinfo:
        from django.utils import timezone

        return timezone.localtime(value).replace(tzinfo=None)  # Excel has no time zones: write India time
    return safe_text(value) if isinstance(value, str) else value


def workbook(header, rows, sheet="Sheet1"):
    """An openpyxl Workbook with one formatted sheet (rows is any iterable of lists)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    rows = [[_cell(v) for v in row] for row in rows]
    book = Workbook()
    ws = book.active
    ws.title = sheet[:31]
    ws.append([_cell(title) for title in header])
    for row in rows:
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F1B2D")
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    for index, title in enumerate(header, start=1):
        sample = [len(str(r[index - 1])) for r in rows[:300] if index - 1 < len(r) and r[index - 1] is not None]
        ws.column_dimensions[get_column_letter(index)].width = min(48, max(10, max([len(str(title))] + sample) + 2))
    return book


def xlsx_response(name, header, rows, sheet="Sheet1"):
    """An HttpResponse that downloads `name-YYYY-MM-DD.xlsx`."""
    response = HttpResponse(content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{name}-{datetime.date.today():%Y-%m-%d}.xlsx"'
    workbook(header, rows, sheet).save(response)
    return response
