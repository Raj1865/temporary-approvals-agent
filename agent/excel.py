"""Read and write Excel files."""
import io
import re
import warnings
import zipfile
from datetime import date

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

SAVE_AGAIN = "The agent cannot read this kind of Excel file. In Excel, choose “Save as” and then “Excel Workbook”, and upload that file."
DAY = "yyyy-mm-dd"
TOP = {"font": Font(bold=True, color="FFFFFF"), "fill": PatternFill("solid", start_color="1F4E9C")}

# Matches formulas without a saved result, as in "<c><f>A1+1</f><v/></c>".
# Cells with t="str" are skipped, because an empty text is a valid result.
NO_RESULT = re.compile(rb'<(\w+:)?c\b(?![^>]*\bt="str")[^>]*><(\w+:)?f\b[^>]*>([^<]*</(\w+:)?f>)?(<(\w+:)?v\s*/>|<(\w+:)?v></(\w+:)?v>)?</(\w+:)?c>')


class Problem(Exception):
    """Raised when a file cannot be read."""


def read(data, largest):
    """Return the visible sheets as {name: rows of strings}, and the names of the hidden sheets."""
    with zipfile.ZipFile(io.BytesIO(data)) as parts:            # check the unpacked size
        if sum(part.file_size for part in parts.infolist()) > largest:
            raise Problem(f"This Excel file is too big. It can hold {largest // 1_000_000} MB.")
        if any(NO_RESULT.search(parts.read(name)) for name in parts.namelist() if name.startswith("xl/worksheets/")):
            raise Problem("Some cells have a formula, but its result is not in the file. Open the file in Excel, save it, and upload it again.")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                         # warnings about unsupported parts, e.g. charts
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            if not book.worksheets:                             # "Strict Open XML" format
                raise Problem(SAVE_AGAIN)
            return ({sheet.title: _rows(sheet) for sheet in book.worksheets if sheet.sheet_state == "visible"},
                    [sheet.title for sheet in book.worksheets if sheet.sheet_state != "visible"])
        finally:
            book.close()


def _rows(sheet):
    sheet.reset_dimensions()            # the stored size can be wrong
    rows = [[_as_text(cell) for cell in row] for row in sheet.iter_rows()]
    while rows and not any(rows[-1]):
        rows.pop()
    return rows


def _as_text(cell):
    """Convert a cell to text, with ISO dates and plain numbers."""
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, date):
        return f"{value:%Y-%m-%d}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Excel stores 10% as 0.1.
        if "%" in re.sub(r'"[^"]*"|\\.', "", cell.number_format):
            value *= 100
        return f"{value:.2f}".removesuffix(".00")
    return str(value).replace("_x000D_", "").strip()            # escaped carriage return


def write(sheets):
    """Create an Excel file. Each sheet is (name, [(heading, kind, description)], rows)."""
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "Temporary Approvals Agent"
    for name, columns, rows in sheets:
        sheet = book.create_sheet(name)
        sheet.freeze_panes = "A2"                               # keep the header visible
        for number, (heading, kind, explanation) in enumerate(columns, start=1):
            top, column = sheet.cell(1, number, heading), sheet.column_dimensions[get_column_letter(number)]
            top.font, top.fill = TOP["font"], TOP["fill"]
            if explanation:
                top.comment = Comment(explanation, "Temporary Approvals Agent", width=320, height=90)
            column.width = min(max(len(text) for text in [" " * 11, heading, *(row.get(heading, "") for row in rows)]) + 3, 70)
            if kind == "date":
                column.number_format = DAY                      # also applies to new rows
            for line, row in enumerate(rows, start=2):
                _fill(sheet.cell(line, number), ILLEGAL_CHARACTERS_RE.sub("", row.get(heading, "")), kind)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def _fill(cell, text, kind):
    if not text:
        return
    cell.alignment = Alignment(wrap_text=kind != "date", vertical="top")
    if kind == "date":
        cell.value, cell.number_format = date.fromisoformat(text), DAY
    elif kind == "number":
        cell.value = float(text) if "." in text else int(text)
    else:
        # Store as text, so that it cannot run as a formula.
        cell.value, cell.data_type, cell.quotePrefix = text, "s", text[0] in "=+-@"
