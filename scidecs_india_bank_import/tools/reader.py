# -*- coding: utf-8 -*-
"""Turn a CSV, XLS, XLSX or 'HTML saved as .xls' file into plain rows. No Odoo imports."""
import csv
import io
import re
import zipfile
from datetime import date, datetime

from . import xlsx_lite

try:
    import openpyxl
except ImportError:  # not shipped with Odoo 17
    openpyxl = None

MAX_BYTES = 10 * 1024 * 1024
MAX_UNPACKED = 200 * 1024 * 1024
MAX_ROWS = 20000
MAX_COLS = 60
DELIMITERS = (",", "\t", ";", "|", "^", "~")


class StatementError(Exception):
    """The file can't be used; the message is written for the person importing it."""


def clean(value):
    """One cell as None, str, int, float or datetime."""
    if value is None or isinstance(value, bool):
        return None if value is None else str(value)
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)):
        return int(value) if isinstance(value, float) and value.is_integer() and abs(value) < 1e15 else value
    text = str(value).replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    match = re.fullmatch(r'\s*="(.*)"\s*', text, re.S)  # ="00123" keeps zeros in Excel
    text = re.sub(r"\s+", " ", match.group(1) if match else text).strip()
    return text or None


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y")
    return str(value)


def _tidy(rows):
    out = []
    for row in rows:
        if len(out) >= MAX_ROWS:
            raise StatementError("The file has more than %d rows. Download a shorter period and import it in parts." % MAX_ROWS)
        cells = [clean(c) for c in list(row)[:MAX_COLS]]
        while cells and cells[-1] is None:
            cells.pop()
        out.append(cells)
    while out and not out[-1]:
        out.pop()
    return out


def _read_xlsx(content):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
                raise StatementError("The workbook is too large once opened. Download a shorter period.")
        if "xl/workbook.bin" in names:
            raise StatementError("This is an .xlsb workbook. Open it in Excel and save it as .xlsx or .csv.")
        if "xl/workbook.xml" not in names:
            raise StatementError("This is a zip file, not a statement. Unzip it and choose the CSV or Excel file inside.")
        if openpyxl is None:
            return [(name, _tidy(rows)) for name, rows in xlsx_lite.read(content, MAX_ROWS, MAX_COLS)]
        book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        tables = []
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            sheet.reset_dimensions()
            tables.append((sheet.title, _tidy(sheet.iter_rows(values_only=True))))
        book.close()
        return tables
    except StatementError:
        raise
    except Exception as err:
        raise StatementError("The Excel file could not be opened. It may be damaged; download it again from the bank.") from err


def _read_xls(content):
    import xlrd
    if "EncryptedPackage".encode("utf-16-le") in content:
        raise StatementError("The Excel file is password protected. Open it in Excel, remove the password, save it and try again.")
    try:
        book = xlrd.open_workbook(file_contents=content, logfile=io.StringIO())
    except Exception as err:
        if "ncrypt" in str(err) or "assword" in str(err):
            raise StatementError("The Excel file is password protected. Open it in Excel, remove the password, save it and try again.") from err
        raise StatementError("The Excel file could not be opened. It may be damaged; download it again from the bank.") from err

    def value(cell):
        if cell.ctype == xlrd.XL_CELL_DATE:
            try:
                return xlrd.xldate_as_datetime(cell.value, book.datemode)
            except Exception:
                return cell.value
        if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
            return None
        return cell.value

    return [(sheet.name, _tidy([value(c) for c in sheet.row(i)] for i in range(sheet.nrows)))
            for sheet in book.sheets() if not sheet.visibility]


def decode(content):
    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return content.decode("utf-16", errors="replace")
    if b"\x00" in content[:200]:
        return content.decode("utf-16-le" if content[1:2] == b"\x00" else "utf-16-be", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1")


def _read_html(text):
    from lxml import html
    try:
        root = html.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text), parser=html.HTMLParser(no_network=True))
    except Exception as err:
        raise StatementError("The web page inside this .xls file could not be read. Open it in Excel and save it as .xlsx.") from err
    # One list: banks often put the account details and each page of the list in separate tables.
    rows = []
    for tr in root.iter("tr"):
        row = []
        for cell in tr.iterchildren("td", "th"):
            row.append(None if cell.find(".//table") is not None else " ".join(cell.itertext()))
            span = cell.get("colspan") or "1"
            row += [None] * (min(int(span), MAX_COLS) - 1 if span.isdigit() else 0)
        rows.append(row)
    return [("Web page", _tidy(rows))]


def _read_text(text, score):
    best = None
    for delimiter in DELIMITERS:
        if delimiter not in text:
            continue
        try:
            rows = _tidy(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, skipinitialspace=True))
        except csv.Error:
            continue
        points = (score(rows), max((len(r) for r in rows[:100]), default=0))
        if best is None or points > best[0]:
            best = (points, rows)
    if best is None:
        raise StatementError("No columns were found in this text file. Choose the CSV or Excel download at your bank, not plain text.")
    return [("CSV", best[1])]


def read_tables(content, score):
    """[(sheet name, rows)]. ``score(rows)`` says how much some rows look like a statement."""
    if not content or not content.strip():
        raise StatementError("The file is empty.")
    if len(content) > MAX_BYTES:
        raise StatementError("The file is larger than 10 MB. Download a shorter period and import it in parts.")
    if content.lstrip()[:5] == b"%PDF-":
        raise StatementError("This is a PDF. Download the statement as Excel or CSV from your bank's website and try again.")
    if content[:4] == b"PK\x03\x04":
        tables = _read_xlsx(content)
    elif content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        tables = _read_xls(content)
    else:
        text = decode(content)
        head = text.lstrip()[:3000].lower()
        if head.startswith("<") and "urn:schemas-microsoft-com:office:spreadsheet" in head:
            raise StatementError("This is an old Excel XML file. Open it in Excel and save it as .xlsx or .csv.")
        if head.startswith("<") and "<table" in text.lower():
            tables = _read_html(text)
        else:
            tables = _read_text(text, score)
    tables = [(name, rows) for name, rows in tables if rows]
    if not tables:
        raise StatementError("The file has no rows.")
    return tables
