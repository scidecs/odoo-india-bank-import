# -*- coding: utf-8 -*-
"""Find the transactions in the rows of a bank statement. No Odoo imports."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .reader import StatementError, cell_text

ROLES = [
    ("ignore", "Not used"), ("date", "Transaction date"), ("value_date", "Value date"),
    ("description", "Description"), ("reference", "Reference / cheque no."),
    ("debit", "Money out (debit)"), ("credit", "Money in (credit)"), ("amount", "Amount (one column)"),
    ("drcr", "Dr / Cr of the amount"), ("balance", "Balance"), ("balance_drcr", "Dr / Cr of the balance"),
]
MULTIPLE = {"ignore", "description", "reference"}
ROLE_LABELS = dict(ROLES)

SYNONYMS = {
    "date": "date|txn date|transaction date|tran date|trans date|post date|posting date|posted date|txn posted date|"
            "date of transaction|transaction dt|txn dt|tran dt|booking date|entry date|entrydate|transaction date time",
    "value_date": "value date|value dt|val date|val dt|valuedate",
    "description": "narration|description|particulars|transaction remarks|remarks|details|transaction details|"
                   "transaction description|transaction particulars|transaction narration",
    "reference": "chq ref no|chq ref number|ref no cheque no|cheque no|chq no|chqno|cheque number|chq number|instrument no|"
                 "instrument id|utr|utr no|utr number|reference no|ref no|reference number|reference|transaction id|tran id|"
                 "txn id|cheque ref no|cheque no ref no|ref cheque no",
    "debit": "debit|debits|dr|debit amount|debit amt|dr amount|dr amt|withdrawal|withdrawals|withdrawal amt|"
             "withdrawal amount|withdrawal dr|withdrawl dr|withdrawals dr|paid out|amount debited",
    "credit": "credit|credits|cr|credit amount|credit amt|cr amount|cr amt|deposit|deposits|deposit amt|deposit amount|"
              "deposit cr|deposits cr|paid in|amount credited",
    "amount": "amount|transaction amount|txn amount|tran amount|amt",
    "drcr": "dr cr|cr dr|debit credit|credit debit|drcr|crdr|dr cr indicator|type|transaction type|txn type",
    "balance": "balance|closing balance|closing bal|running balance|available balance|balance amount|balance amt|bal|"
               "account balance|ledger balance",
}
EXACT = {name: role for role, names in SYNONYMS.items() for name in names.split("|")}
FUZZY = [
    ("drcr", r"\b(dr|debit)\b.*\b(cr|credit)\b|\b(cr|credit)\b.*\b(dr|debit)\b"),
    ("value_date", r"\bvalue\b.*\b(date|dt)\b"), ("balance", r"\bbalance\b"), ("date", r"\bdate\b"),
    ("description", r"narration|particular|description|remarks"),
    ("debit", r"withdraw|\bdebit"), ("credit", r"deposit|\bcredit"),
    ("reference", r"\b(chq|cheque|utr|ref|reference)\b"), ("amount", r"\bamount\b"),
]
# Only layouts whose full column list is published by several independent public sources; no bank
# publishes an official specification of its download, and none of these was tried with a real file.
KNOWN_LAYOUTS = [
    ("HDFC Bank column names, as published by others; not tested with a real HDFC file",
     ["date", "narration", "chq ref no", "value dt", "withdrawal amt", "deposit amt", "closing balance"]),
]
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
OPENING = r"(?:opening bal(?:ance)?|bal(?:ance)?\.? ?b ?/? ?f|b ?/ ?f|(?:balance )?brought forward)"
CLOSING = r"(?:closing bal(?:ance)?|bal(?:ance)?\.? ?c ?/? ?f|c ?/ ?f|(?:balance )?carried forward)"
FOOTER = re.compile(r"statement summary|end of statement|computer generated|system generated|^\W*(grand |page |sub |sub-)?totals?\b"
                    r"|^\W*(legends?|disclaimer|note|important)\b|unless the constituent|does not require (any )?signature", re.I)
DRCR = {"dr": -1, "d": -1, "debit": -1, "cr": 1, "c": 1, "credit": 1}


def norm(value):
    if value is None or isinstance(value, (int, float, datetime)):
        return ""
    text = re.sub(r"[^a-z0-9]+", " ", str(value).lower())
    text = re.sub(r"\b(inr|rs|rupees|in rs|dd mm yyyy|dd mm yy|dd mmm yyyy)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def header_role(value):
    """(role, strength) of a heading; strength 2 for a known heading, 1 for a likely one."""
    key = norm(value)
    if not key or len(key) > 45:
        return None, 0
    if key in EXACT:
        return EXACT[key], 2
    for role, pattern in FUZZY:
        if re.search(pattern, key):
            return role, 1
    return None, 0


def header_score(row):
    roles, points = set(), 0
    for cell in row:
        if isinstance(cell, (int, float, datetime)):
            return 0
        role, strength = header_role(cell)
        if role and role not in roles:
            roles.add(role)
            points += strength
    if len(roles) < 3 or not roles & {"date", "value_date"} or not roles & {"debit", "credit", "amount"}:
        return 0
    return points


def find_header(rows):
    """(index, score) of the heading row, or (None, 0)."""
    best, points = None, 0
    for index, row in enumerate(rows[:100]):
        score = header_score(row)
        if score > points:
            best, points = index, score
    return best, points


def table_score(rows):
    return find_header(rows)[1]


def header_keys(row):
    """[(normalised heading, 1st/2nd/... time it occurs)]"""
    seen, keys = {}, []
    for cell in row:
        name = norm(cell)
        seen[name] = seen.get(name, 0) + 1
        keys.append((name, seen[name]))
    return keys


def guess_roles(header, body):
    """One role per column."""
    found = [header_role(cell) for cell in header]
    roles = ["ignore"] * len(header)
    for wanted in (2, 1):
        for i, (role, strength) in enumerate(found):
            if strength == wanted and role and role != "drcr" and (role == "reference" or role not in roles):
                roles[i] = role
    if "debit" in roles and "credit" in roles:
        roles = ["ignore" if r == "amount" else r for r in roles]
    markers = []
    for i, (role, _strength) in enumerate(found):
        if role == "drcr":
            values = [norm(r[i]) for r in body[:200] if i < len(r) and norm(r[i])]
            if values and sum(v in DRCR for v in values) >= 0.8 * len(values):
                markers.append(i)
    balance = roles.index("balance") if "balance" in roles else None
    if markers and "amount" in roles:
        first = markers.pop(0)
        roles[first] = "drcr"
    if markers and balance is not None and any(i > balance for i in markers):
        roles[next(i for i in markers if i > balance)] = "balance_drcr"
    if "date" not in roles and "value_date" in roles:
        roles[roles.index("value_date")] = "date"
    return roles


def known_layout(header):
    names = [norm(c) for c in header if norm(c)]
    return next((label for label, wanted in KNOWN_LAYOUTS if names == wanted), None)


def check_roles(roles):
    """Text of what is wrong with a column choice, or None."""
    for role in ROLE_LABELS:
        if role not in MULTIPLE and roles.count(role) > 1:
            return "Two columns are set to '%s'. Keep one." % ROLE_LABELS[role]
    if "date" not in roles:
        return "Choose which column holds the transaction date."
    if "amount" in roles and ("debit" in roles or "credit" in roles):
        return "Use either one amount column, or separate money in and money out columns, not both."
    if "amount" not in roles and "debit" not in roles and "credit" not in roles:
        return "Choose which column holds the amount, or the money in and money out columns."
    if "amount" not in roles and not ("debit" in roles and "credit" in roles):
        return "Choose both the money in and the money out column."
    return None


# --------------------------------------------------------------------- values
def _year(text):
    return int(text) + 2000 if len(text) <= 2 else int(text)


def parse_date(value, order="dmy"):
    """date, or None when the cell isn't one."""
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    text = re.sub(r"[ T,]+\d{1,2}[:.]\d{2}([:.]\d{2})?(\.\d+)?\s*([AaPp]\.?[Mm]\.?)?$", "", str(value).strip().lstrip("'"))
    try:
        if re.fullmatch(r"\d{8}", text):
            if text[:2] in ("19", "20") and 1 <= int(text[4:6]) <= 12:
                return date(int(text[:4]), int(text[4:6]), int(text[6:]))
            return date(int(text[4:]), int(text[2:4]), int(text[:2]))
        parts = [p for p in re.split(r"[-/.,\s]+", text) if p]
        if len(parts) == 1:
            match = re.fullmatch(r"(\d{1,2})([A-Za-z]{3,9})(\d{4}|\d{2})", text)
            parts = list(match.groups()) if match else parts
        if len(parts) != 3:
            return None
        a, b, c = parts
        if b.isalpha() and a.isdigit() and c.isdigit():
            month = MONTHS.get(b[:3].lower())
            out = date(_year(c), month, int(a)) if len(a) < 3 else date(int(a), month, int(c))
        elif a.isalpha() and b.isdigit() and c.isdigit():
            out = date(_year(c), MONTHS.get(a[:3].lower()), int(b))
        elif not (a.isdigit() and b.isdigit() and c.isdigit()) or len(c) == 3:
            return None
        elif len(a) == 4:
            out = date(int(a), int(b), int(c))
        elif order == "mdy":
            out = date(_year(c), int(a), int(b))
        else:
            out = date(_year(c), int(b), int(a))
        return out if 1990 <= out.year <= 2100 else None
    except (ValueError, TypeError):
        return None


def detect_order(values, prefer="dmy"):
    """The order that fits more dates; ``prefer`` when both fit, as in 03/04/2026."""
    texts = [v for v in values if isinstance(v, str) and re.match(r"\s*\d{1,2}[-/. ]\d{1,2}[-/. ]\d{2,4}", v)]
    day_first = sum(parse_date(v, "dmy") is not None for v in texts)
    month_first = sum(parse_date(v, "mdy") is not None for v in texts)
    return prefer if month_first == day_first else "mdy" if month_first > day_first else "dmy"


NUMBER = re.compile(r"(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})?(?:\.\d+)?")


def parse_amount(value, digits=2):
    """(Decimal or None, -1/1/0 for a Dr/Cr mark). ValueError when it isn't an amount."""
    if value is None:
        return None, 0
    if isinstance(value, datetime):
        raise ValueError("a date, not an amount")
    step = Decimal(1).scaleb(-digits)
    if isinstance(value, (int, float)):
        number = Decimal(repr(value))
        if not number.is_finite():
            raise ValueError("not an amount")
        rounded = number.quantize(step)
        if abs(rounded - number) > Decimal("0.00001"):
            raise ValueError("more than %d decimal places" % digits)
        return rounded, 0
    text = str(value).strip().lstrip("'").replace("\u2212", "-").replace("\u2013", "-")
    if text.lower() in ("", "-", "--", "nil", "na", "n/a", "n.a.", "."):
        return None, 0
    mark = 0
    match = re.search(r"\(?(cr|dr|c|d)\.?\)?$", text, re.I)
    if match and re.search(r"\d", text[:match.start()]):
        mark, text = DRCR[match.group(1).lower()], text[:match.start()].strip()
    negative = False
    if re.fullmatch(r"\(.*\)", text):
        negative, text = True, text[1:-1].strip()
    text = re.sub(r"^([-+]?)\s*(?:₹|inr\b|rs\b\.?|rs\.)\s*", r"\1", text, flags=re.I)
    if text[:1] in "+-":
        negative, text = negative or text[0] == "-", text[1:].strip()
    elif text[-1:] in "+-":
        negative, text = negative or text[-1] == "-", text[:-1].strip()
    if not re.search(r"\d", text) or not NUMBER.fullmatch(text):
        raise ValueError("not an amount")
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation as err:
        raise ValueError("not an amount") from err
    rounded = number.quantize(step)
    if rounded != number:
        raise ValueError("more than %d decimal places" % digits)
    return (-rounded if negative else rounded), mark


# ------------------------------------------------------------------ statement
@dataclass
class Transaction:
    row: int
    date: object = None
    value_date: object = None
    description: str = ""
    reference: str = ""
    amount: object = None
    balance: object = None
    error: str = ""
    breaks: str = ""
    side: str = ""


@dataclass
class Statement:
    transactions: list = field(default_factory=list)
    opening: object = None
    closing: object = None
    stated_opening: object = None
    stated_closing: object = None
    warnings: list = field(default_factory=list)
    left_out: list = field(default_factory=list)
    reversed: bool = False
    account_digits: str = ""


def _signed(pair):
    number, mark = pair
    return number if number is None or not mark else mark * abs(number)


def _label_value(rows, index, pattern, digits):
    """(found, amount) for 'Opening Balance 1,000.00' in this row, the next cell or the cell below."""
    row = rows[index]
    for col, cell in enumerate(row):
        match = isinstance(cell, str) and re.match(r"\W*%s\b\s*(?:\(?(?:inr|rs\.?|₹)\)?)?\s*[:\-=]*\s*(.*)$" % pattern, cell, re.I)
        if not match:
            continue
        rest = match.group(1).strip()
        after = next((c for c in row[col + 1:] if c is not None), None)
        below = rows[index + 1][col] if index + 1 < len(rows) and col < len(rows[index + 1]) else None
        for value in ([rest] if rest else [after, below]):
            try:
                amount = _signed(parse_amount(value, digits))
            except ValueError:
                continue
            if amount is not None:
                return True, amount
        if not rest:
            return True, None
    return False, None


def _account_digits(rows):
    for row in rows:
        text = " ".join(cell_text(c) for c in row if c is not None)
        match = re.search(r"\b(?:a/?c|account)\s*(?:no|number|num)\b\.?\s*[:\-]*\s*'?([0-9Xx* ]{6,24})", text, re.I)
        if match:
            tail = re.search(r"\d{4,}$", match.group(1).replace(" ", ""))
            if tail:
                return tail.group(0)
    return ""


def _breaks(transactions, opening):
    known, pending, out = opening, Decimal(0), []
    for t in transactions:
        if t.amount is None:
            known = None
        else:
            pending += t.amount
        if t.balance is None:
            continue
        if known is not None and known + pending != t.balance:
            out.append((t, known + pending))
        known, pending = t.balance, Decimal(0)
    return out


def parse(rows, header_index, roles, order="dmy", digits=2):
    """Read every row below the heading. Rows that can't be read come back with ``error`` set."""
    problem = check_roles(roles)
    if problem:
        raise StatementError(problem)
    header = rows[header_index]
    width = len(header)
    where = {}
    for i, role in enumerate(roles):
        where.setdefault(role, []).append(i)
    out = Statement(account_digits=_account_digits(rows[:header_index]))

    def cell(row, role):
        for i in where.get(role, []):
            if i < len(row) and row[i] is not None:
                return row[i]
        return None

    for index in range(header_index):
        for name, pattern in (("stated_opening", OPENING), ("stated_closing", CLOSING)):
            found, amount = _label_value(rows, index, pattern, digits)
            if found and amount is not None and getattr(out, name) is None:
                setattr(out, name, amount)

    header_norm = [norm(c) for c in header]
    footer = unmarked = marked = False
    kinds = set()
    for index in range(header_index + 1, len(rows)):
        row, number = rows[index], index + 1
        texts = [cell_text(c) for c in row]
        joined = " ".join(t for t in texts if t)
        if not re.search(r"\w", joined) or [norm(c) for c in row] == header_norm:
            continue

        def leave_out(why):
            out.left_out.append((number, joined[:160], why))

        errors = []

        def amount_of(role):
            try:
                return parse_amount(cell(row, role), digits)
            except ValueError as err:
                errors.append("%s: '%s' is %s" % (ROLE_LABELS[role], cell_text(cell(row, role))[:40], err))
                return None, 0

        day = parse_date(cell(row, "date"), order)
        balance_pair = amount_of("balance")
        balance_mark = DRCR.get(norm(cell(row, "balance_drcr")), 0)
        balance = _signed((balance_pair[0], balance_mark or balance_pair[1]))
        balance_errors, errors[:] = list(errors), []

        label = False
        for name, pattern in (("stated_opening", OPENING), ("stated_closing", CLOSING)):
            found, amount = _label_value(rows, index, pattern, digits)
            if found:
                label = True
                amount = balance if balance is not None else amount
                first_opening = out.stated_opening is None and (
                    not out.transactions or footer or "opening" in joined.lower())
                if amount is not None and (name == "stated_closing" or first_opening):
                    setattr(out, name, amount)
                if out.transactions and not day:
                    footer = True
        if label:
            leave_out("Opening or closing balance line")
            continue

        raw = {role: cell(row, role) for role in ("debit", "credit", "amount")}
        debit, credit, single = amount_of("debit")[0], amount_of("credit")[0], amount_of("amount")
        has_amount = any(v for v in (debit, credit, single[0])) or bool(errors)

        if not day:
            if FOOTER.search(joined) or any(FOOTER.search(t) for t in texts if t):
                footer = True
                leave_out("Total or footer")
            elif footer:
                leave_out("Below the end of the list")
            elif any(v for v in (debit, credit, single[0])):
                shown = cell_text(cell(row, "date"))
                out.transactions.append(Transaction(
                    row=number, description=cell_text(cell(row, "description")) or joined[:200], balance=balance,
                    error="Date '%s' was not understood" % shown[:40] if shown else "The date is missing"))
            elif out.transactions and [i for i, c in enumerate(row) if c is not None] == where.get("description", [])[:1]:
                last = out.transactions[-1]
                last.description = (last.description + " " + texts[where["description"][0]]).strip()
            else:
                leave_out("No date and no amount")
            continue

        footer = False
        kinds.add("excel" if isinstance(cell(row, "date"), datetime) else
                  "text" if re.match(r"\s*\d{1,2}[-/. ]\d{1,2}[-/. ]", cell_text(cell(row, "date"))) else "clear")
        item = Transaction(row=number, date=day, value_date=parse_date(cell(row, "value_date"), order), balance=balance)
        item.description = " / ".join(texts[i] for i in where.get("description", []) if i < len(texts) and texts[i])
        item.reference = cell_text(cell(row, "reference")).lstrip("'")
        errors += balance_errors
        extra = [t for t in texts[width:] if t]
        if extra:
            errors.append("The line has more columns than the heading (is there a comma inside an amount or a description?)")
        if "amount" in where:
            value, mark = single
            sign = DRCR.get(norm(cell(row, "drcr")), 0) or mark
            if value and "drcr" in where and not sign and raw["amount"] is not None:
                errors.append("No Dr or Cr next to the amount")
            if value:
                item.amount = sign * abs(value) if sign else value
                marked = marked or bool(sign) or value < 0
                unmarked = unmarked or not sign
        else:
            if debit and credit:
                errors.append("Money in and money out are both filled")
            elif debit:
                item.amount, item.side = -debit, "debit"
            elif credit:
                item.amount, item.side = credit, "credit"
        if errors:
            item.error, item.amount = "; ".join(errors), None
        elif not item.amount:
            if out.stated_opening is None and not out.transactions and balance is not None:
                out.stated_opening = balance
            leave_out("No amount on this line")
            continue
        out.transactions.append(item)

    items = out.transactions
    if not items:
        raise StatementError("No transactions were found below row %d. Check the heading row and the columns." % (header_index + 1))

    # "-500.00" in every debit is just how the bank writes a debit; in a few of them it is a reversal.
    debits = [t for t in items if t.side == "debit" and t.amount is not None]
    if debits and all(t.amount > 0 for t in debits):
        for t in debits:
            t.amount = -t.amount
    if unmarked and not marked:
        out.warnings.append("Nothing in the file says whether an amount is money in or money out, so every row is read as money in. "
                            "Set the Dr / Cr column if there is one.")

    # Oldest first, whichever way the bank lists them.
    backwards = items[::-1]
    forward_breaks, backward_breaks = len(_breaks(items, out.stated_opening)), len(_breaks(backwards, out.stated_opening))
    dates = [t.date for t in items if t.date]
    downs = sum(a > b for a, b in zip(dates, dates[1:]))
    ups = sum(a < b for a, b in zip(dates, dates[1:]))
    if backward_breaks < forward_breaks or (backward_breaks == forward_breaks and downs > ups):
        out.reversed, out.transactions = True, backwards
        items, downs = backwards, ups
    if downs:
        out.warnings.append("The dates go back and forth in %d place(s). If the file was opened and saved in Excel, days and months "
                            "may have been swapped; use a fresh download." % downs)
    if {"excel", "text"} <= kinds:
        out.warnings.append("Some dates are real Excel dates and others are text. This happens when Excel swaps day and month on "
                            "part of a file. Compare the dates with the bank, or use a fresh download.")

    broken = _breaks(items, out.stated_opening)
    for t, expected in broken:
        t.breaks = "Balance should be %s" % expected
    if broken:
        out.warnings.append("The running balance does not add up on %d row(s). A row may be missing, or a column may be set wrongly." % len(broken))

    known = [i for i, t in enumerate(items) if t.balance is not None]
    readable = all(t.amount is not None for t in items)
    if known:
        first, last = known[0], known[-1]
        head, tail = [t.amount for t in items[:first + 1]], [t.amount for t in items[last + 1:]]
        out.opening = out.stated_opening
        if out.opening is None and None not in head:
            out.opening = items[first].balance - sum(head)
        if None not in tail:
            out.closing = items[last].balance + sum(tail)
    elif readable and out.stated_opening is not None:
        out.opening = out.stated_opening
        out.closing = out.opening + sum(t.amount for t in items)
    elif readable and out.stated_closing is not None:
        out.closing = out.stated_closing
        out.opening = out.closing - sum(t.amount for t in items)
    if out.stated_closing is not None and out.closing is not None and out.stated_closing != out.closing:
        out.warnings.append("The file gives a closing balance of %s, but the transactions end at %s." % (out.stated_closing, out.closing))
    return out
