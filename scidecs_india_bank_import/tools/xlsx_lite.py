# -*- coding: utf-8 -*-
"""Values of the visible sheets of an .xlsx file, for servers without openpyxl (Odoo 17 does not ship it)."""
import io
import posixpath
import re
import zipfile
from datetime import datetime, timedelta

from lxml import etree

DATE_IDS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))
OPTIONS = {"resolve_entities": False, "no_network": True}


def _name(node):
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _all(root, name):
    return [n for n in root.iter() if _name(n) == name]


def _text(node):
    """Text of a string item without the phonetic hints some languages add."""
    return "".join(t.text or "" for t in _all(node, "t") if _name(t.getparent()) != "rPh")


def _is_date_format(code):
    return bool(re.search(r"[dmyhs]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.|_.|\*.', "", code), re.I)) and "general" not in code.lower()


def _date_styles(archive, names):
    if "xl/styles.xml" not in names:
        return set()
    root = etree.fromstring(archive.read("xl/styles.xml"), etree.XMLParser(**OPTIONS))
    custom = {int(n.get("numFmtId")): n.get("formatCode") or "" for n in _all(root, "numFmt")}
    styles = set()
    for group in _all(root, "cellXfs"):
        for index, xf in enumerate(n for n in group if _name(n) == "xf"):
            fmt = int(xf.get("numFmtId") or 0)
            if _is_date_format(custom[fmt]) if fmt in custom else fmt in DATE_IDS:
                styles.add(str(index))
    return styles


def _column(reference):
    number = 0
    for letter in re.match(r"[A-Z]*", reference).group(0):
        number = number * 26 + ord(letter) - 64
    return number - 1


def _value(cell, strings, dates, epoch):
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return _text(cell)
    raw = next((n.text for n in cell if _name(n) == "v"), None)
    if raw is None or kind == "e":
        return None
    if kind == "s":
        return strings[int(raw)]
    if kind == "str":
        return raw
    if kind == "b":
        return raw == "1"
    if kind == "d":
        return datetime.fromisoformat(raw.rstrip("Z"))
    number = float(raw)
    if cell.get("s") in dates and number >= 1:
        return epoch + timedelta(seconds=round(number * 86400))
    return number


def read(content, max_rows, max_cols):
    """[(sheet name, rows)]; one row more than ``max_rows`` is read so that the caller can refuse the file."""
    tables = []
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = set(archive.namelist())
        book = etree.fromstring(archive.read("xl/workbook.xml"), etree.XMLParser(**OPTIONS))
        links = etree.fromstring(archive.read("xl/_rels/workbook.xml.rels"), etree.XMLParser(**OPTIONS))
        targets = {n.get("Id"): posixpath.normpath(posixpath.join("/xl", n.get("Target") or "")).lstrip("/") for n in links}
        old_mac = any(n.get("date1904") in ("1", "true") for n in _all(book, "workbookPr"))
        epoch = datetime(1904, 1, 1) if old_mac else datetime(1899, 12, 30)
        strings = []
        if "xl/sharedStrings.xml" in names:
            root = etree.fromstring(archive.read("xl/sharedStrings.xml"), etree.XMLParser(**OPTIONS))
            strings = [_text(n) for n in root if _name(n) == "si"]
        dates = _date_styles(archive, names)
        for sheet in _all(book, "sheet"):
            link = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), None)
            if sheet.get("state", "visible") != "visible" or targets.get(link) not in names:
                continue
            rows = []
            with archive.open(targets[link]) as stream:
                for _event, node in etree.iterparse(stream, events=("end",), tag="{*}row", **OPTIONS):
                    number = int(node.get("r") or len(rows) + 1)
                    rows += [[] for _i in range(min(number, max_rows + 1) - 1 - len(rows))]
                    row = []
                    for cell in node:
                        if _name(cell) != "c":
                            continue
                        column = _column(cell.get("r") or "") if cell.get("r") else len(row)
                        if column >= max_cols:
                            break
                        row += [None] * (column - len(row))
                        row.append(_value(cell, strings, dates, epoch))
                    rows.append(row)
                    node.clear()
                    if len(rows) > max_rows:
                        break
            tables.append((sheet.get("name"), rows))
    return tables
