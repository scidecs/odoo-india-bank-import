# -*- coding: utf-8 -*-
"""Payment type, bank reference and UPI ID from the text of a transaction. No Odoo imports.

RBI defines the RTGS UTR as 22 characters. NEFT references of 16 characters and the 12-digit
UPI/IMPS number are common practice, not a published rule, so a match is only a help for the reader.
"""
import re

TYPES = [
    ("rtgs", r"(?<![A-Z])RTGS(?![A-Z])"),
    ("neft", r"(?<![A-Z])NEFT(?![A-Z])"),
    ("imps", r"(?<![A-Z])(?:IMPS|MMT)(?![A-Z])"),
    ("upi", r"(?<![A-Z])UPI(?![A-Z])"),
    ("ach", r"(?<![A-Z])(?:ACH|NACH|ECS)(?![A-Z])"),
    ("atm", r"(?<![A-Z])(?:ATM|ATW|NWD)(?![A-Z])"),
    ("card", r"(?<![A-Z])POS(?![A-Z])"),
    ("cheque", r"(?<![A-Z])(?:CHQ|CHEQUE|CLG|CLEARING)(?![A-Z])"),
    ("cash", r"(?<![A-Z])CASH (?:DEP|WDL|WITHDRAWAL|DEPOSIT)"),
    ("charge", r"(?<![A-Z])(?:CHARGES?|CHGS?|CHRG|GST|PENALTY)(?![A-Z])"),
    ("interest", r"(?<![A-Z])(?:INTEREST|INT ?PD|INT ?PAID|INT\.? ?COLL?)(?![A-Z])"),
]
TYPE_LABELS = [("upi", "UPI"), ("imps", "IMPS"), ("neft", "NEFT"), ("rtgs", "RTGS"), ("ach", "ACH / ECS"),
               ("cheque", "Cheque"), ("cash", "Cash"), ("atm", "ATM"), ("card", "Card"),
               ("charge", "Bank charge"), ("interest", "Interest")]
RTGS_UTR = re.compile(r"(?<![A-Z0-9])[A-Z]{4}[A-Z0-9]\d{17}(?![A-Z0-9])")
NEFT_UTR = re.compile(r"(?<![A-Z0-9])(?=[A-Z0-9]{16}(?![A-Z0-9]))[A-Z]{1,5}\d{11,15}")
RRN = re.compile(r"(?<!\d)\d{12}(?!\d)")
SUFFIXES = {"pvt", "private", "priv", "ltd", "limited", "llp", "opc", "co", "company", "p", "m", "s", "mr", "mrs", "ms"}


def norm_text(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def norm_ref(value):
    return norm_text(value).lstrip("0")


def details(text, reference=""):
    """{'type', 'reference', 'upi_id'}; the bank's own reference column wins over the text."""
    upper = str(text or "").upper()
    kind = next((key for key, pattern in TYPES if re.search(pattern, upper)), False)
    found = False
    for pattern, kinds in ((RTGS_UTR, ("rtgs",)), (NEFT_UTR, ("neft", "rtgs")), (RRN, ("upi", "imps"))):
        match = pattern.search(upper) if kind in kinds else None
        if match:
            found = match.group(0)
            break
    # A hyphen separates the parts in "UPI-NAME-ID@BANK-...", but can belong to the ID in "UPI/.../a-b@bank/...".
    hyphen = "" if upper.count("-") >= upper.count("/") else "-"
    upi_id = False
    if kind == "upi":
        match = re.search(r"(?<![\w.%s])[\w.%s]{2,}@[A-Za-z][A-Za-z0-9]+(?![\w.])" % (hyphen, hyphen), str(text), re.A)
        upi_id = match.group(0).lower() if match else False
    column = str(reference or "").strip()
    return {"type": kind, "reference": column if norm_ref(column) else found, "upi_id": upi_id}


def name_key(name):
    """'M/s Acme Traders Pvt. Ltd.' -> 'acmetraders'"""
    return "".join(name_tokens(name))


def name_tokens(name):
    tokens = [t for t in re.split(r"[^a-z0-9]+", str(name or "").lower()) if t]
    while tokens and tokens[-1] in SUFFIXES:
        tokens.pop()
    while tokens and tokens[0] in SUFFIXES:
        tokens.pop(0)
    return tokens


def find_name(text, names):
    """Longest known name (from ``{key: value}``) written as whole words in the text, or None."""
    tokens = [t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t]
    best = None
    for start in range(len(tokens)):
        key = ""
        for token in tokens[start:start + 8]:
            key += token
            if key in names and (best is None or len(key) > len(best)):
                best = key
    return names[best] if best else None
