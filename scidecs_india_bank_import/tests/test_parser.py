# -*- coding: utf-8 -*-
import io
from datetime import date, datetime
from decimal import Decimal as D
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from ..tools import narration as n
from ..tools import reader, statement as st


def read(content):
    if isinstance(content, str):
        content = content.encode()
    _name, rows = max(reader.read_tables(content, st.table_score), key=lambda t: st.table_score(t[1]))
    index = st.find_header(rows)[0]
    roles = st.guess_roles(rows[index], rows[index + 1:])
    column = roles.index("date")
    order = st.detect_order([r[column] for r in rows[index + 1:] if column < len(r)])
    return st.parse(rows, index, roles, order), roles


def amounts(result):
    return [t.amount for t in result.transactions]


def xlsx(rows, hidden=()):
    """A workbook made with XlsxWriter, which every Odoo version ships."""
    import xlsxwriter
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True, "default_date_format": "dd/mm/yyyy"})
    for number, sheet_rows in enumerate((rows, hidden) if hidden else (rows,)):
        sheet = book.add_worksheet()
        for r, row in enumerate(sheet_rows):
            for c, value in enumerate(row):
                sheet.write(r, c, value)
        if number:
            sheet.hide()
    book.close()
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestParser(BaseCase):

    def test_amounts(self):
        good = {"1,23,456.78": "123456.78", "1,234,567.80": "1234567.80", "₹ 500": "500", "Rs. 1,000.00": "1000", "INR 12.5": "12.5",
                "(500.00)": "-500", "500.00-": "-500", "- 500": "-500", ".50": "0.5", "+7": "7", "\u2212 9.00": "-9"}
        for text, value in good.items():
            self.assertEqual(st.parse_amount(text), (D(value), 0), text)
        self.assertEqual(st.parse_amount("1,500.00 Dr"), (D(1500), -1))
        self.assertEqual(st.parse_amount("1,500.00(Cr)"), (D(1500), 1))
        self.assertEqual(st.parse_amount(1234.1), (D("1234.10"), 0))
        for text in ("", "-", "NIL", None):
            self.assertEqual(st.parse_amount(text), (None, 0))
        for text in ("1234,56", "1.234,56", "1,23", "12abc", "10.123", "1 2", "Cr"):
            with self.assertRaises(ValueError, msg=text):
                st.parse_amount(text)
        self.assertEqual(st.parse_amount("10.123", 3)[0], D("10.123"))

    def test_dates(self):
        for text in ("05/04/2026", "05-04-26", "5 Apr 2026", "05-APR-26", "05.04.2026", "2026-04-05", "20260405", "05042026",
                     "05Apr2026", "Apr 5, 2026", "05/04/2026 10:22:31", "05-04-2026 10:22 PM", "2026-04-05T10:22:31",
                     datetime(2026, 4, 5, 9)):
            self.assertEqual(st.parse_date(text), date(2026, 4, 5), text)
        for text in ("", None, "31/02/2026", "Total", "12", 45000, "1/2", "05/04/1890"):
            self.assertIsNone(st.parse_date(text), text)
        self.assertEqual(st.detect_order(["04/13/2026", "04/05/2026"]), "mdy")
        self.assertEqual(st.detect_order(["13/04/2026", "04/05/2026"]), "dmy")
        self.assertEqual(st.detect_order(["04/05/2026"]), "dmy")

    def test_separate_columns_with_summary_below(self):
        result, roles = read(
            "SOME BANK\nAccount No : 50100012345678,,,\n\n"
            "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
            "********,*****,***,***,***,***,***\n"
            '01/04/26,RENT,000451,01/04/26,"1,500.00",,"98,500.00"\n'
            ",CONTINUED HERE,,,,,\n"
            '02/04/26,SALE,0,02/04/26,,"1,00,000.00","1,98,500.00"\n\n'
            "STATEMENT SUMMARY :-\nOpening Balance,,Dr Count,Cr Count,Debits,Credits,Closing Bal\n"
            '"1,00,000.00",,1,1,"1,500.00","1,00,000.00","1,98,500.00"\nGenerated On: 03-Apr-2026\n')
        self.assertEqual(roles, ["date", "description", "reference", "value_date", "debit", "credit", "balance"])
        self.assertEqual(amounts(result), [D(-1500), D(100000)])
        self.assertEqual(result.transactions[0].description, "RENT CONTINUED HERE")
        self.assertEqual((result.stated_opening, result.opening, result.closing), (D(100000), D(100000), D(198500)))
        self.assertEqual((result.warnings, result.account_digits), ([], "50100012345678"))

    def test_one_amount_with_two_drcr_columns_newest_first(self):
        result, roles = read("Tran Date;Particulars;Amount(INR);Dr/Cr;Balance;Dr/Cr\n"
                             "03-04-2026 10:22:01;B;200.00;CR;100.00;Cr\n02-04-2026;A;300.00;DR;100.00;DR\n")
        self.assertEqual(roles, ["date", "description", "amount", "drcr", "balance", "balance_drcr"])
        self.assertTrue(result.reversed)
        self.assertEqual(amounts(result), [D(-300), D(200)])
        self.assertEqual((result.opening, result.closing), (D(200), D(100)))

    def test_signed_and_suffixed_amounts(self):
        self.assertEqual(amounts(read("Date|Details|Amount\n01/04/2026|A|-10.00\n02/04/2026|B|20.00\n")[0]), [D(-10), D(20)])
        self.assertEqual(amounts(read("Date|Details|Amount\n01/04/2026|A|10.00 Dr\n02/04/2026|B|20.00 Cr\n")[0]), [D(-10), D(20)])
        self.assertTrue(read("Date|Details|Amount\n01/04/2026|A|10.00\n02/04/2026|B|20.00\n")[0].warnings, "Direction unknown")

    def test_debits_written_as_negative_and_reversals(self):
        head = "Date,Description,Debit,Credit,Balance\n"
        self.assertEqual(amounts(read(head + "01/04/2026,A,-10,,90\n02/04/2026,B,-20,,70\n")[0]), [D(-10), D(-20)])
        result = read(head + "01/04/2026,A,10,,90\n02/04/2026,A REVERSED,-10,,100\n")[0]
        self.assertEqual(amounts(result), [D(-10), D(10)])
        self.assertFalse(result.warnings)

    def test_running_balance_break(self):
        result = read("Date,Description,Debit,Credit,Balance\n01/04/2026,A,10,,90\n02/04/2026,B,20,,50\n03/04/2026,C,,5,55\n")[0]
        self.assertEqual([bool(t.breaks) for t in result.transactions], [False, True, False])
        self.assertTrue(result.warnings)

    def test_bad_rows_are_reported_not_dropped(self):
        result = read("Date,Description,Debit,Credit,Balance\n01/04/2026,A,10,,90\n32/04/2026,B,20,,70\n"
                      '03/04/2026,C,"1234,56",,70\n04/04/2026,D,5,6,70\n,E,7,,63\n05/04/2026,F,1,,62,extra\nTotal,,43,,\n')[0]
        self.assertEqual([bool(t.error) for t in result.transactions], [False, True, True, True, True, True])

    def test_page_breaks_and_brought_forward(self):
        head = "Date,Particulars,Debit,Credit,Balance\n"
        result = read(head + "01/04/2026,B/F,,,100.00\n01/04/2026,A,10,,90\nPage Total,,10,,\n" + head +
                      ",Brought forward,,,90\n02/04/2026,B,,5,95\n,Closing Balance,,,95\n")[0]
        self.assertEqual(amounts(result), [D(-10), D(5)])
        self.assertEqual((result.opening, result.closing, result.warnings), (D(100), D(95), []))

    def test_xlsx_dates_and_numbers(self):
        result = read(xlsx([["My Bank"], [], ["Transaction Date", "Transaction Remarks", "Cheque Number", "Withdrawal Amount (INR )",
                                             "Deposit Amount (INR )", "Balance (INR )"],
                            [datetime(2026, 4, 1), "A", 451, 0, 1000.5, 1500.5], [datetime(2026, 4, 2), "B", None, 0.1, 0, 1500.4]]))[0]
        self.assertEqual(amounts(result), [D("1000.50"), D("-0.10")])
        self.assertEqual(result.transactions[0].reference, "451")
        self.assertFalse(result.warnings)

    def test_xlsx_without_openpyxl(self):
        content = xlsx([["Bank & Co"], [], [None, "Date", "Narration", "Amount"],
                        [None, datetime(2026, 4, 1, 10, 30), "caf\u00e9 <x>", -1234567.89], [None, datetime(2026, 12, 31), None, 0.1],
                        [None, "03/04/2026", "true", 5]], hidden=[["Date", "Narration", "Amount"]])
        expected = [["Bank & Co"], [], [None, "Date", "Narration", "Amount"],
                    [None, datetime(2026, 4, 1, 10, 30), "caf\u00e9 <x>", -1234567.89], [None, datetime(2026, 12, 31), None, 0.1],
                    [None, "03/04/2026", "true", 5]]
        with patch.object(reader, "openpyxl", None):
            self.assertEqual(reader.read_tables(content, st.table_score), [("Sheet1", expected)])
        if reader.openpyxl:
            self.assertEqual(reader.read_tables(content, st.table_score), [("Sheet1", expected)], "Both readers agree")
        with patch.object(reader, "openpyxl", None), patch.object(reader, "MAX_ROWS", 3), self.assertRaises(reader.StatementError):
            reader.read_tables(content, st.table_score)

    def test_old_xls(self):
        try:
            import xlwt
        except ImportError:
            self.skipTest("xlwt, needed to make an .xls file, is not installed")
        book = xlwt.Workbook()
        sheet, hidden = book.add_sheet("Statement"), book.add_sheet("Hidden")
        hidden.visibility = 1
        day = xlwt.easyxf(num_format_str="DD/MM/YYYY")
        for r, row in enumerate([["My Bank"], ["Date", "Narration", "Cheque No", "Debit", "Credit", "Balance"],
                                 [datetime(2026, 4, 1), "A", 451, 10.1, "", 89.9], [datetime(2026, 4, 2), "B", "", "", 5, 94.9]]):
            for c, value in enumerate(row):
                sheet.write(r, c, value, *([day] if isinstance(value, datetime) else []))
        out = io.BytesIO()
        book.save(out)
        result = read(out.getvalue())[0]
        self.assertEqual(amounts(result), [D("-10.10"), D(5)])
        self.assertEqual((result.transactions[0].date, result.transactions[0].reference, result.warnings), (date(2026, 4, 1), "451", []))

    def test_swapped_excel_dates_are_flagged(self):
        result = read(xlsx([["Date", "Narration", "Amount"], [datetime(2026, 5, 4), "A", -1], ["13/04/2026", "B", 2]]))[0]
        self.assertTrue(any("Excel" in w for w in result.warnings))

    def test_html_saved_as_xls_and_utf16(self):
        page = ("<html><table><tr><td>Account Number</td><td>XX1234</td></tr></table><table><tr><th>Date</th><th>Narration</th><th>Debit</th>"
                "<th>Credit</th></tr><tr><td>01/04/2026</td><td>A &amp; B</td><td>5.00</td><td></td></tr></table></html>")
        result = read(page)[0]
        self.assertEqual((result.transactions[0].description, amounts(result), result.account_digits), ("A & B", [D(-5)], "1234"))
        text = "Txn Date\tDescription\tDebit\tCredit\tBalance\n1 Apr 2026\tX\t\t5,000.00\t15,000.00\n"
        self.assertEqual(read(text.encode("utf-16"))[0].opening, D(10000))

    def test_files_that_cannot_be_used(self):
        ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        for content, word in ((b"", "empty"), (b"%PDF-1.7 x", "PDF"), (b"PK\x03\x04junk", "damaged"), (ole + b"junk", "damaged"),
                              (ole + "EncryptedPackage".encode("utf-16-le"), "password"), (b"hello", "columns"),
                              (b"x" * (reader.MAX_BYTES + 1), "10 MB")):
            with self.assertRaises(reader.StatementError) as caught:
                reader.read_tables(content, st.table_score)
            self.assertIn(word, str(caught.exception))
        with self.assertRaises(reader.StatementError):
            read("Date,Narration,Debit,Credit\nno,rows,,\n")

    def test_narration(self):
        self.assertEqual(n.details("UPI-ACME-ACMESTORES@OKAXIS-UTIB0000001-609112345678-RENT"),
                         {"type": "upi", "reference": "609112345678", "upi_id": "acmestores@okaxis"})
        self.assertEqual(n.details("UPI/DR/609112345678/ACME/ab-c@okaxis/x")["upi_id"], "ab-c@okaxis")
        self.assertEqual(n.details("RTGS-HDFCR52026040112345678-ACME")["reference"], "HDFCR52026040112345678")
        self.assertEqual(n.details("NEFT CR-SBIN0001234-ZEN-SBIN526092123456")["reference"], "SBIN526092123456")
        self.assertEqual(n.details("CHQ PAID", "000451"), {"type": "cheque", "reference": "000451", "upi_id": False})
        self.assertEqual(n.details("GROUPING", "0")["type"], False)
        self.assertIs(n.details("GROUPING", "0")["reference"], False)
        names = {n.name_key("M/s Acme Traders Pvt. Ltd."): 7}
        self.assertEqual(n.find_name("NEFT CR ACME TRADERS PRIV", names), 7)
        self.assertIsNone(n.find_name("NEFT CR ACMETRADERSX", names))
