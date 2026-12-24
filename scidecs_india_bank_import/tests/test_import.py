# -*- coding: utf-8 -*-
import base64
import os

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

HEAD = "Date,Description,Ref No,Debit,Credit,Balance\n"
FIRST = "01/04/2026,RENT APRIL,451,10.00,,90.00\n02/04/2026,UPI-ZENITH TRADERS-zenith@okbank-609112345678,609112345678,,50.00,140.00\n"


@tagged("post_install", "-at_install")
class TestImport(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.journal = cls.company_data["default_journal_bank"]
        cls.accountant = new_test_user(cls.env, "bank_importer", company_id=cls.env.company.id, company_ids=[(6, 0, cls.env.company.ids)],
                                       groups="base.group_user,scidecs_india_bank_import.group_import")
        cls.Import = cls.env["india.bank.import"].with_user(cls.accountant)
        cls.partner = cls.env["res.partner"].create({"name": "Zenith Traders Pvt Ltd", "is_company": True})

    def upload(self, text, read=True, journal=None, env_model=None, name="april.csv"):
        content = text if isinstance(text, bytes) else text.encode()
        rec = (env_model if env_model is not None else self.Import).create({
            "journal_id": (journal or self.journal).id, "file": base64.b64encode(content).decode(), "file_name": name})
        if read:
            rec.action_read()
        return rec

    def entries(self, journal=None):
        return self.env["account.bank.statement.line"].search([("journal_id", "=", (journal or self.journal).id)], order="internal_index")

    def test_import_and_undo(self):
        rec = self.upload(HEAD + FIRST)
        self.assertEqual((rec.state, rec.include_count, rec.error_count, rec.warnings), ("review", 2, 0, False))
        self.assertEqual((rec.opening_balance, rec.closing_balance, rec.total_in, rec.total_out), (100, 140, 50, 10))
        self.assertFalse(self.entries(), "Nothing is stored before the import")
        action = rec.action_import()
        self.assertEqual(action["res_model"], "account.bank.statement.line")
        lines = self.entries()
        self.assertEqual(lines.mapped("amount"), [-10, 50])
        self.assertEqual(lines.mapped("payment_ref")[0], "RENT APRIL")
        self.assertEqual(lines.mapped("ref"), ["451", "609112345678"])
        self.assertEqual(lines[1].transaction_type, "UPI")
        self.assertEqual(set(lines.mapped("state")), {"posted"})
        statement = rec.statement_id
        self.assertEqual((statement.balance_start, statement.balance_end_real), (100, 140))
        self.assertTrue(statement.is_complete)
        self.assertEqual(rec.line_ids.statement_line_id, lines)
        with self.assertRaises(UserError):
            rec.action_import()
        with self.assertRaises(UserError):
            rec.unlink()
        with self.assertRaises(UserError):
            rec.line_ids[0].include = False
        rec.action_undo()
        self.assertFalse(self.entries())
        self.assertEqual((rec.state, rec.include_count), ("review", 2))
        rec.action_import()
        self.assertEqual(len(self.entries()), 2)

    def test_same_file_and_overlap(self):
        self.upload(HEAD + FIRST).action_import()
        again = self.upload(HEAD + FIRST)
        self.assertEqual((again.duplicate_count, again.include_count), (2, 0))
        with self.assertRaises(UserError):
            again.action_import()
        longer = self.upload(HEAD + FIRST + "02/04/2026,UPI-ZENITH TRADERS-zenith@okbank-609112345679,609112345679,,50.00,190.00\n"
                             "03/04/2026,CHARGES,,5.00,,185.00\n")
        self.assertEqual((longer.duplicate_count, longer.maybe_count, longer.include_count), (2, 0, 2), "Same amount and day, other UPI number")
        self.assertFalse(longer.warnings)
        longer.action_import()
        self.assertEqual((longer.statement_id.balance_start, longer.statement_id.balance_end_real), (140, 185))
        self.assertTrue(longer.statement_id.is_complete and longer.statement_id.is_valid)
        self.assertEqual(self.entries().mapped("amount"), [-10, 50, 50, -5])

    def test_equal_rows_are_counted_not_merged(self):
        rows = "01/04/2026,ATM CASH,,10.00,,90.00\n01/04/2026,ATM CASH,,10.00,,80.00\n"
        self.upload(HEAD + rows).action_import()
        self.assertEqual(len(self.entries()), 2)
        more = self.upload(HEAD + rows + "01/04/2026,ATM CASH,,10.00,,70.00\n")
        self.assertEqual((more.duplicate_count, more.include_count), (2, 1))
        more.action_import()
        self.assertEqual(len(self.entries()), 3)
        later = self.upload(HEAD + "01/04/2026,ATM CASH,,10.00,,60.00\n")
        self.assertEqual((later.maybe_count, later.include_count), (1, 0), "Same text, other balance: the user decides")
        self.assertTrue(later.warnings)

    def test_entry_typed_by_hand_is_only_a_possible_duplicate(self):
        self.env["account.bank.statement.line"].create(
            {"journal_id": self.journal.id, "date": "2026-04-01", "amount": -10, "payment_ref": "Rent paid"})
        rec = self.upload(HEAD + FIRST)
        self.assertEqual((rec.maybe_count, rec.include_count), (1, 1))
        with self.assertRaises(UserError):
            rec.action_import()
        rec.line_ids[0].include = True
        rec.warnings_ok = True
        rec.action_import()
        self.assertEqual(len(self.entries()), 3)

    def test_added_while_reviewing(self):
        one, two = self.upload(HEAD + FIRST), self.upload(HEAD + FIRST)
        one.action_import()
        with self.assertRaises(UserError):
            two.action_import()
        self.assertEqual(len(self.entries()), 2)

    def test_all_or_nothing(self):
        rec = self.upload(HEAD + FIRST + "33/04/2026,BAD,,1.00,,139.00\n")
        self.assertEqual(rec.error_count, 1)
        with self.assertRaisesRegex(UserError, "Row 4"):
            rec.action_import()
        self.assertFalse(self.entries())
        rec.line_ids.filtered(lambda l: l.status == "error").include = False
        rec.warnings_ok = True
        rec.action_import()
        self.assertEqual(len(self.entries()), 2)

    def test_locked_period_stores_nothing(self):
        company = self.env.company.sudo()
        company["hard_lock_date" if "hard_lock_date" in company._fields else "fiscalyear_lock_date"] = "2026-04-01"
        rec = self.upload(HEAD + FIRST)
        try:
            with self.env.cr.savepoint():
                rec.action_import()
        except UserError:
            self.env.invalidate_all()
            self.assertFalse(self.entries())
            self.assertEqual(rec.state, "review")
        else:  # Odoo may move an entry out of a locked period; the app must not hide that
            self.fail("An import into a locked period must stop")

    def test_warning_must_be_ticked(self):
        rec = self.upload(HEAD + "01/04/2026,A,,10.00,,90.00\n02/04/2026,B,,10.00,,50.00\n")
        self.assertTrue(rec.warnings and rec.line_ids[1].note)
        with self.assertRaises(UserError):
            rec.action_import()
        rec.warnings_ok = True
        rec.action_import()
        self.assertFalse(rec.statement_id.is_complete, "Odoo shows the difference as well")

    def test_missing_statement_in_between(self):
        self.upload(HEAD + FIRST).action_import()
        self.assertIn("missing", self.upload(HEAD + "09/04/2026,X,,1.00,,999.00\n").warnings)

    def test_columns_by_hand_are_remembered(self):
        text = "Bank\nWhen,What,Out,In\n01/04/2026,A,5.00,\n02/04/2026,B,,7.00\n"
        rec = self.upload(text)
        self.assertEqual((rec.state, len(rec.line_ids)), ("review", 0))
        self.assertIn("Heading Row", rec.warnings)
        self.assertIn("When", rec.raw_preview)
        with self.assertRaises(UserError):
            rec.header_row = 99
            rec.action_apply()
        rec.header_row = 2
        rec.action_apply()
        self.assertFalse(rec.line_ids)
        for column, role in zip(rec.column_ids, ("date", "description", "debit", "credit")):
            column.role = role
        rec.action_apply()
        self.assertEqual(rec.line_ids.mapped("amount"), [-5, 7])
        rec.action_import()
        mapping = self.env["india.bank.mapping"].search([("journal_id", "=", self.journal.id)])
        self.assertEqual(mapping.import_count, 1)
        self.assertIn("when", mapping.summary)
        following = self.upload("Bank\n\nWhen,What,Out,In\n03/04/2026,C,1.00,\n")
        self.assertEqual((following.header_row, following.line_ids.amount), (3, -1))
        other = self.upload(HEAD + FIRST)
        self.assertEqual(other.include_count, 2, "A new layout is still found")

    def test_partner_is_suggested_and_confirmed(self):
        rec = self.upload(HEAD + FIRST)
        line = rec.line_ids[1]
        self.assertEqual((line.suggested_partner_id, line.partner_id), (self.partner, self.env["res.partner"]))
        rec.action_accept_suggestions()
        self.assertEqual(line.partner_id, self.partner)
        rec.action_import()
        self.assertEqual(self.entries()[1].partner_id, self.partner)
        self.partner.name = "Renamed Limited"
        later = self.upload(HEAD + "05/04/2026,UPI-ZT-zenith@okbank-609112345699,609112345699,,1.00,141.00\n")
        self.assertEqual(later.line_ids.suggested_partner_id, self.partner, "Known by the UPI ID")
        self.env["res.partner"].create([{"name": "Omega Works", "is_company": True}, {"name": "Omega Works Ltd", "is_company": True}])
        twice = self.upload(HEAD + "06/04/2026,NEFT OMEGA WORKS,,,1.00,142.00\n")
        self.assertFalse(twice.line_ids.suggested_partner_id, "Two partners with this name: no guess")

    def test_other_account_number(self):
        self.journal.bank_account_id = self.env["res.partner.bank"].create({
            "account_number" if "account_number" in self.env["res.partner.bank"]._fields else "acc_number": "111122223333",
            "partner_id": self.env.company.partner_id.id})
        self.assertIn("4321", self.upload("Account No,XXXX4321\n" + HEAD + FIRST).warnings)
        self.assertFalse(self.upload("Account No,XXXX3333\n" + HEAD + FIRST).warnings)

    def test_bad_files(self):
        for content in (b"", b"%PDF-1.4", b"PK\x03\x04", b"hello"):
            with self.assertRaises(UserError):
                self.upload(content or b" ")
        rec = self.upload(HEAD + "<b>x</b>,<script>alert(1)</script>,,,,\n" + FIRST)
        self.assertNotIn("<script", rec.raw_preview + rec.left_out)

    def test_new_file_clears_the_old_preview(self):
        rec = self.upload(HEAD + FIRST)
        rec.file = base64.b64encode((HEAD + "03/04/2026,Z,,1.00,,1.00\n").encode()).decode()
        self.assertEqual((rec.state, len(rec.line_ids)), ("draft", 0))
        with self.assertRaises(UserError):
            rec.action_import()
        rec.action_read()
        self.assertEqual(len(rec.line_ids), 1)

    def test_rights(self):
        billing = new_test_user(self.env, "bank_billing", groups="account.group_account_invoice", company_id=self.env.company.id,
                                company_ids=[(6, 0, self.env.company.ids)])
        plain = new_test_user(self.env, "bank_plain", groups="base.group_user")
        rec = self.upload(HEAD + FIRST)
        for user in (billing, plain):
            with self.assertRaises(AccessError), mute_logger("odoo.addons.base.models.ir_model", "odoo.addons.base.models.ir_access",
                                                            "odoo.addons.base.models.ir_rule"):
                rec.with_user(user).read(["name"])
        admin = self.env.ref("base.user_admin")
        self.assertTrue(admin.has_group("scidecs_india_bank_import.group_import"), "The administrator can start at once")

    def test_companies_are_separate(self):
        other = self.setup_other_company() if hasattr(self, "setup_other_company") else self.company_data_2  # Odoo 17
        journal = other["default_journal_bank"]
        theirs = self.upload(HEAD + FIRST, journal=journal, env_model=self.env["india.bank.import"].with_company(other["company"]))
        self.assertEqual(theirs.company_id, other["company"])
        theirs.action_import()
        self.assertFalse(self.Import.search([("id", "=", theirs.id)]))
        self.assertFalse(self.env["india.bank.mapping"].with_user(self.accountant).search([("journal_id", "=", journal.id)]))
        with self.assertRaises(AccessError), mute_logger("odoo.addons.base.models.ir_model", "odoo.addons.base.models.ir_access",
                                                        "odoo.addons.base.models.ir_rule"):
            theirs.with_user(self.accountant).line_ids.read(["amount"])
        mine = self.upload(HEAD + FIRST)
        self.assertEqual(mine.duplicate_count, 0, "Another company's journal is not compared")

    def test_empty_database_and_sample(self):
        self.assertFalse(self.Import.search([]))
        path = os.path.join(os.path.dirname(__file__), "..", "static", "samples", "sample_statement.csv")
        with open(path, "rb") as sample:
            rec = self.upload(sample.read())
        self.assertEqual((rec.include_count, rec.error_count, rec.warnings), (5, 0, False))
        self.assertEqual((rec.opening_balance, rec.closing_balance), (250000, 800631.80))
        rec.action_import()
        self.assertTrue(rec.statement_id.is_complete)
        self.assertEqual(rec.date_to, fields.Date.to_date("2026-04-07"))
        self.assertEqual(self.env["india.bank.usage"]._stats(),
                         {"imports": {"done": 1}, "transactions": 5, "saved_columns": 1})
