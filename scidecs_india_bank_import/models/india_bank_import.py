# -*- coding: utf-8 -*-
from collections import defaultdict

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..tools import narration, reader
from ..tools import statement as st
from .compat import bank_account_number, binary_content

MAX_TRANSACTIONS = 5000


class IndiaBankImport(models.Model):
    _name = "india.bank.import"
    _description = "Bank Statement Import"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    journal_id = fields.Many2one(
        "account.journal", string="Bank Journal", required=True, check_company=True, index=True,
        domain="[('type', 'in', ('bank', 'credit'))]", default=lambda self: self._default_journal())
    company_id = fields.Many2one("res.company", required=True, readonly=True, index=True,
                                 compute="_compute_company", store=True, precompute=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", compute="_compute_currency")
    file = fields.Binary(string="Statement File", required=True, attachment=True)
    file_name = fields.Char()
    state = fields.Selection([("draft", "New"), ("review", "To Check"), ("done", "Imported")],
                             string="Status", default="draft", required=True, readonly=True, copy=False)

    sheet = fields.Char(string="Sheet", help="The sheet of the workbook that was read.")
    header_row = fields.Integer(string="Heading Row", help="The row number that holds the column headings.")
    date_order = fields.Selection([("dmy", "Day first (31/12/2026)"), ("mdy", "Month first (12/31/2026)")],
                                  string="Date Order", default="dmy", required=True)
    read_key = fields.Char(readonly=True, copy=False)
    layout = fields.Char(string="Columns From", readonly=True)
    column_ids = fields.One2many("india.bank.import.column", "import_id", string="Columns")
    line_ids = fields.One2many("india.bank.import.line", "import_id", string="Transactions")
    raw_preview = fields.Html(string="First Rows", readonly=True)
    left_out = fields.Html(string="Rows Left Out", readonly=True)
    left_out_count = fields.Integer(readonly=True)

    has_balance = fields.Boolean(readonly=True)
    opening_balance = fields.Monetary(readonly=True)
    closing_balance = fields.Monetary(readonly=True)
    warnings = fields.Html(readonly=True)
    warnings_ok = fields.Boolean(string="I have checked these points", copy=False)

    include_count = fields.Integer(string="To Import", compute="_compute_totals", store=True)
    duplicate_count = fields.Integer(string="Already in Odoo", compute="_compute_totals", store=True)
    maybe_count = fields.Integer(string="Possibly in Odoo", compute="_compute_totals", store=True)
    error_count = fields.Integer(string="Errors", compute="_compute_totals", store=True)
    suggestion_count = fields.Integer(compute="_compute_totals", store=True)
    total_in = fields.Monetary(string="Money In", compute="_compute_totals", store=True)
    total_out = fields.Monetary(string="Money Out", compute="_compute_totals", store=True)
    date_from = fields.Date(string="From", compute="_compute_totals", store=True)
    date_to = fields.Date(string="To", compute="_compute_totals", store=True)
    statement_id = fields.Many2one("account.bank.statement", string="Statement", readonly=True, copy=False,
                                   ondelete="set null", index="btree_not_null")

    # ---------------------------------------------------------------- computes
    @api.model
    def _default_journal(self):
        journals = self.env["account.journal"].search(
            [("type", "in", ("bank", "credit")), ("company_id", "=", self.env.company.id)], limit=2)
        return journals if len(journals) == 1 else False

    @api.depends("file_name")
    def _compute_name(self):
        for rec in self:
            rec.name = rec.file_name or _("Bank statement")

    @api.depends("journal_id")
    def _compute_company(self):
        for rec in self:
            rec.company_id = rec.journal_id.company_id or rec.company_id or self.env.company

    @api.depends("journal_id")
    def _compute_currency(self):
        for rec in self:
            rec.currency_id = rec.journal_id.currency_id or rec.company_id.currency_id or self.env.company.currency_id

    @api.depends("line_ids.include", "line_ids.status", "line_ids.amount", "line_ids.date",
                 "line_ids.partner_id", "line_ids.suggested_partner_id")
    def _compute_totals(self):
        for rec in self:
            lines, chosen = rec.line_ids, rec.line_ids.filtered("include")
            rec.include_count = len(chosen)
            rec.duplicate_count = len(lines.filtered(lambda l: l.status == "duplicate"))
            rec.maybe_count = len(lines.filtered(lambda l: l.status == "maybe"))
            rec.error_count = len(chosen.filtered(lambda l: l.status == "error"))
            rec.suggestion_count = len(chosen.filtered(lambda l: l.suggested_partner_id and not l.partner_id))
            rec.total_in = sum(l.amount for l in chosen if l.amount > 0)
            rec.total_out = -sum(l.amount for l in chosen if l.amount < 0)
            dates = [d for d in lines.mapped("date") if d]
            rec.date_from = min(dates) if dates else False
            rec.date_to = max(dates) if dates else False

    # -------------------------------------------------------------------- crud
    def write(self, vals):
        if {"file", "journal_id"} & vals.keys():
            if any(rec.state == "done" for rec in self):
                raise UserError(_("This statement is already imported. Undo the import before changing the file or the journal."))
            # Everything read from the old file is out of date.
            vals = {**vals, "state": "draft", "read_key": False, "warnings_ok": False}
            self.line_ids.unlink()
            self.column_ids.unlink()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_done(self):
        if any(rec.state == "done" and rec.statement_id for rec in self):
            raise UserError(_("An imported statement can't be deleted here. Use Undo Import first."))

    # ----------------------------------------------------------------- reading
    def action_read(self):
        """Read the file from scratch: find the sheet, heading, columns and date order."""
        self.ensure_one()
        self._check_open()
        tables = self._tables()
        mapping = self.env["india.bank.mapping"].search([("journal_id", "=", self.journal_id.id)], limit=1)
        prefer = "dmy"
        name, rows = max(tables, key=lambda t: st.table_score(t[1]))
        index, roles = None, None
        if mapping:
            for sheet, candidate in tables:
                index, roles = mapping._find_in(candidate)
                if index is not None:
                    name, rows, prefer = sheet, candidate, mapping.date_order
                    break
        if index is not None:
            layout = _("Your last import for this journal")
        else:
            index = st.find_header(rows)[0]
            if index is None:
                self.write(self._reset_values(name, rows))
                self.line_ids.unlink()
                self.column_ids.unlink()
                self.state = "review"
                self.warnings = self._bullets([_(
                    "The row with the column headings was not found. Look at the First Rows tab, type the row number in "
                    "Heading Row and choose Apply Changes.")])
                return True
            layout = st.known_layout(rows[index]) or (
                _("Read from this file; the headings differ from your last import") if mapping else _("Read from this file"))
        self._set_columns(rows, index, roles)
        order = self._detect_order(rows, index, prefer)
        self.write({**self._reset_values(name, rows), "header_row": index + 1, "date_order": order, "layout": layout,
                    "state": "review", "read_key": "%s|%s" % (name, index + 1)})
        others = [t[0] for t in tables if t[0] != name and st.table_score(t[1])]
        self._fill(rows, [_("Only the sheet '%(sheet)s' was read. These sheets also look like statements: %(others)s. "
                            "Type the sheet name and choose Apply Changes to read another one.",
                            sheet=name, others=", ".join(others))] if others else [])
        return True

    def action_apply(self):
        """Read again with the heading row, columns and date order chosen by the user."""
        self.ensure_one()
        self._check_open()
        tables = dict(self._tables())
        if self.sheet not in tables:
            raise UserError(_("The file has no sheet called '%(sheet)s'. It has: %(names)s.",
                              sheet=self.sheet or "", names=", ".join(tables)))
        rows = tables[self.sheet]
        if not 1 <= self.header_row <= len(rows):
            raise UserError(_("The heading row must be between 1 and %s.", len(rows)))
        key = "%s|%s" % (self.sheet, self.header_row)
        if key != self.read_key:
            self._set_columns(rows, self.header_row - 1, None)
            self.date_order = self._detect_order(rows, self.header_row - 1)
        self.write({**self._reset_values(self.sheet, rows), "read_key": key, "state": "review",
                    "layout": _("Your choice for this file")})
        problem = st.check_roles(self.column_ids.mapped("role"))
        if problem:
            self.line_ids.unlink()
            self.warnings = self._bullets([problem + " " + _("Set it in the Columns tab and choose Apply Changes.")])
            return True
        self._fill(rows, [])
        return True

    def _check_open(self):
        if self.state == "done":
            raise UserError(_("This statement is already imported."))
        if self.journal_id.type not in ("bank", "credit"):
            raise UserError(_("Choose a bank or credit card journal."))

    def _tables(self):
        try:
            return reader.read_tables(binary_content(self, "file"), st.table_score)
        except reader.StatementError as err:
            raise UserError(str(err)) from err

    def _reset_values(self, sheet, rows):
        width = max((len(row[:15]) for row in rows[:25]), default=0)
        cells = Markup("").join(
            Markup("<tr><th style='width:1%%'>%s</th>%s</tr>") % (number, Markup("").join(
                Markup("<td>%s</td>") % reader.cell_text(cell)[:80] for cell in (row[:15] + [None] * width)[:width]))
            for number, row in enumerate(rows[:25], 1))
        return {"sheet": sheet, "raw_preview": Markup("<table class='table table-sm table-bordered small'>%s</table>") % cells,
                "warnings": False, "warnings_ok": False, "left_out": False, "left_out_count": 0,
                "has_balance": False, "opening_balance": 0, "closing_balance": 0}

    def _set_columns(self, rows, index, roles):
        body = rows[index + 1:]
        roles = roles or st.guess_roles(rows[index], body)
        self.column_ids.unlink()
        self.env["india.bank.import.column"].create([{
            "import_id": self.id, "position": i, "name": reader.cell_text(heading) or "-", "role": roles[i],
            "sample": " | ".join([reader.cell_text(r[i])[:40] for r in body if i < len(r) and r[i] is not None][:3]),
        } for i, heading in enumerate(rows[index])])

    def _detect_order(self, rows, index, prefer="dmy"):
        date_column = self.column_ids.filtered(lambda c: c.role == "date")[:1]
        if not date_column:
            return prefer
        i = date_column.position
        return st.detect_order([r[i] for r in rows[index + 1:] if i < len(r)], prefer)

    def _fill(self, rows, notes):
        """Create the preview lines and the points to check."""
        self.ensure_one()
        self.line_ids.unlink()
        try:
            result = st.parse(rows, self.header_row - 1, self.column_ids.sorted("position").mapped("role"),
                              self.date_order, self.currency_id.decimal_places)
        except reader.StatementError as err:
            self.warnings = self._bullets([str(err)])
            return
        if len(result.transactions) > MAX_TRANSACTIONS:
            raise UserError(_("The file has %(count)s transactions. Import at most %(limit)s at a time: download a shorter period.",
                              count=len(result.transactions), limit=MAX_TRANSACTIONS))
        values = []
        for sequence, item in enumerate(result.transactions, 1):
            found = narration.details(item.description, item.reference)
            values.append({
                "import_id": self.id, "sequence": sequence, "row_number": item.row, "date": item.date, "value_date": item.value_date,
                "description": item.description, "reference": found["reference"], "transaction_type": found["type"],
                "upi_id": found["upi_id"], "amount": float(item.amount or 0), "balance": float(item.balance or 0),
                "has_balance": item.balance is not None, "status": "error" if item.error else "new",
                "note": item.error or item.breaks,
            })
        lines = self.env["india.bank.import.line"].create(values)
        lines._match_existing()
        lines._suggest_partners()
        has_balance = result.opening is not None and result.closing is not None
        self.write({
            "has_balance": has_balance, "opening_balance": float(result.opening or 0), "closing_balance": float(result.closing or 0),
            "left_out_count": len(result.left_out),
            "left_out": Markup("<table class='table table-sm small'><tr><th>%s</th><th>%s</th><th>%s</th></tr>%s</table>") % (
                _("Row"), _("Text"), _("Why"), Markup("").join(
                    Markup("<tr><td>%s</td><td>%s</td><td>%s</td></tr>") % row for row in result.left_out[:200])),
        })
        self.warnings = self._bullets(notes + result.warnings + self._journal_warnings(result))

    def _journal_warnings(self, result):
        out = []
        number = "".join(c for c in bank_account_number(self.journal_id.bank_account_id) if c.isdigit())
        if number and result.account_digits and number[-4:] != result.account_digits[-4:]:
            out.append(_("The file is for an account ending in %(file)s, but this journal's account ends in %(journal)s.",
                         file=result.account_digits[-4:], journal=number[-4:]))
        if self.maybe_count:
            out.append(_("%s row(s) have the same date and amount as a transaction already in Odoo, but other details differ. "
                         "They are not ticked. Tick the ones that are new.", self.maybe_count))
        start = self._start_balance()
        first = self.line_ids.filtered("include")[:1]
        if start is not None and first.date:
            previous = self.env["account.bank.statement"].search(
                [("journal_id", "=", self.journal_id.id), ("date", "<=", first.date)], order="first_line_index desc", limit=1)
            if previous and self.currency_id.compare_amounts(previous.balance_end_real, start):
                out.append(_("The previous statement in Odoo ends at %(old)s, but the new transactions start from %(new)s. "
                             "A statement in between may be missing.",
                             old="%.2f" % previous.balance_end_real, new="%.2f" % start))
        return out

    @api.model
    def _bullets(self, texts):
        if not texts:
            return False
        return Markup("<ul class='mb-0'>%s</ul>") % Markup("").join(Markup("<li>%s</li>") % t for t in texts)

    def _start_balance(self):
        """Balance just before the first ticked row, or None when the file has no balances."""
        if not self.has_balance:
            return None
        balance = self.opening_balance
        for line in self.line_ids.sorted("sequence"):
            if line.include:
                return balance
            balance = line.balance if line.has_balance else balance + line.amount
        return balance

    def _end_balance(self):
        """Balance just after the last ticked row."""
        balance = self.closing_balance
        for line in self.line_ids.sorted("sequence", reverse=True):
            if line.include:
                return line.balance if line.has_balance else balance
            balance -= line.amount
        return balance

    # --------------------------------------------------------------- importing
    def action_accept_suggestions(self):
        self.ensure_one()
        self._check_open()
        self.line_ids.filtered("include").action_accept_partner()
        return True

    def action_import(self):
        """Create one statement with every ticked row, or nothing at all."""
        self.ensure_one()
        self._check_open()
        if self.state != "review" or not self.line_ids:
            raise UserError(_("Read the file first."))
        lines = self.line_ids.filtered("include").sorted("sequence")
        if not lines:
            raise UserError(_("Nothing is ticked. All rows of this file may already be in Odoo."))
        errors = lines.filtered(lambda l: l.status == "error")
        if errors:
            raise UserError(_("Nothing was imported. Correct these rows, or untick them to leave them out:") + "\n" + "\n".join(
                _("Row %(row)s: %(note)s", row=l.row_number, note=l.note) for l in errors[:20]))
        if self.warnings and not self.warnings_ok:
            raise UserError(_("Read the points in the yellow box, then tick 'I have checked these points'."))
        journal = self.journal_id
        if not journal.default_account_id or not journal.suspense_account_id:
            raise UserError(_("Set a bank account and a suspense account on the journal %s first.", journal.display_name))
        columns = self.column_ids.sorted("position")
        self.env["india.bank.mapping"]._learn(journal, columns.mapped("name"), columns.mapped("role"), self.date_order)
        # Somebody may have imported the same days since the file was read.
        found = self.line_ids.sorted("sequence")._existing_matches()
        if any(line.status == "new" and found.get(line) == "duplicate" for line in lines):
            raise UserError(_("Nothing was imported. Some of these transactions were added to Odoo after you read the file. "
                              "Choose Read File Again."))
        values = {"journal_id": journal.id, "reference": self.file_name,
                  "line_ids": [(0, 0, line._statement_line_values()) for line in lines]}
        if self.has_balance:
            values.update(balance_start=self._start_balance(), balance_end_real=self._end_balance())
        with self.env.cr.savepoint():
            statement = self.env["account.bank.statement"].create(values)
            created = statement.line_ids.sorted("id")
            if len(created) != len(lines) or any(
                    self.currency_id.compare_amounts(new.amount, line.amount) or new.date != line.date
                    for new, line in zip(created, lines)):
                raise UserError(_("Odoo did not store the transactions as they are in the file. Nothing was imported."))
            for new, line in zip(created, lines):
                line.statement_line_id = new
            self.write({"state": "done", "statement_id": statement.id})
        return self.action_view_transactions()

    def action_undo(self):
        """Take the whole statement out again, unless something is already matched."""
        self.ensure_one()
        if self.state != "done":
            raise UserError(_("This statement is not imported."))
        entries = self.line_ids.statement_line_id
        if any(entries.mapped("is_reconciled")):
            raise UserError(_("Some of these transactions are already matched with invoices or payments. Undo the matching first."))
        with self.env.cr.savepoint():
            self.statement_id.unlink()
            entries.unlink()
            self.write({"state": "draft", "read_key": False})
            self.action_read()
        return True

    def action_view_transactions(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_india_bank_import.action_statement_lines")
        action.update(name=_("Imported Transactions"), domain=[("id", "in", self.line_ids.statement_line_id.ids)])
        return action

    def action_view_statement(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("account.action_bank_statement_tree")
        action.update(domain=[("id", "=", self.statement_id.id)], context={})
        return action


class IndiaBankImportColumn(models.Model):
    _name = "india.bank.import.column"
    _description = "Bank Statement File Column"
    _order = "import_id, position"

    import_id = fields.Many2one("india.bank.import", string="Statement File", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="import_id.company_id", store=True)
    position = fields.Integer(readonly=True)
    name = fields.Char(string="Heading in the File", readonly=True)
    sample = fields.Char(string="Examples", readonly=True)
    role = fields.Selection(st.ROLES, string="Use As", required=True, default="ignore")


class IndiaBankImportLine(models.Model):
    _name = "india.bank.import.line"
    _description = "Bank Statement File Row"
    _order = "import_id desc, sequence, id"
    _check_company_auto = True

    import_id = fields.Many2one("india.bank.import", string="Statement File", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="import_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="import_id.currency_id")
    state = fields.Selection(related="import_id.state", string="Import Status")
    sequence = fields.Integer(readonly=True)
    row_number = fields.Integer(string="Row", readonly=True)
    include = fields.Boolean(string="Import", default=True)
    status = fields.Selection([("new", "New"), ("duplicate", "Already in Odoo"), ("maybe", "Possibly in Odoo"), ("error", "Error")],
                              readonly=True, required=True, default="new")
    date = fields.Date(readonly=True)
    value_date = fields.Date(readonly=True)
    description = fields.Char(readonly=True)
    reference = fields.Char(readonly=True, help="From the reference column, or the UTR or UPI number in the description.")
    transaction_type = fields.Selection(narration.TYPE_LABELS, string="Type", readonly=True)
    upi_id = fields.Char(string="UPI ID", readonly=True, index="btree_not_null")
    amount = fields.Monetary(readonly=True)
    balance = fields.Monetary(readonly=True)
    has_balance = fields.Boolean(readonly=True)
    note = fields.Char(string="To Check", readonly=True)
    suggested_partner_id = fields.Many2one("res.partner", string="Suggested Partner", readonly=True, ondelete="set null")
    suggestion_reason = fields.Char(string="Why", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Partner", check_company=True, ondelete="set null")
    statement_line_id = fields.Many2one("account.bank.statement.line", readonly=True, copy=False, ondelete="set null",
                                        index="btree_not_null")

    def action_accept_partner(self):
        for line in self:
            if line.state != "done" and line.suggested_partner_id and not line.partner_id:
                line.partner_id = line.suggested_partner_id
        return True

    def write(self, vals):
        if {"include", "partner_id"} & vals.keys() and any(line.state == "done" for line in self):
            raise UserError(_("This statement is already imported."))
        return super().write(vals)

    def _statement_line_values(self):
        self.ensure_one()
        return {
            "journal_id": self.import_id.journal_id.id, "date": self.date, "amount": self.amount,
            "payment_ref": self.description or self.reference or _("Bank transaction"), "ref": self.reference or False,
            "partner_id": self.partner_id.id or False,
            "transaction_type": dict(narration.TYPE_LABELS).get(self.transaction_type) or False,
        }

    # -------------------------------------------------------------- duplicates
    def _existing_matches(self):
        """{line: 'duplicate' or 'maybe'} compared with what is already in the journal.

        Each transaction in Odoo is used once, so two equal payments on one day are both imported when only
        one of them is there. Text and reference decide; the bank's own running balance tells equal texts apart.
        """
        lines = self.filtered(lambda l: l.date and l.status != "error")
        if not lines:
            return {}
        journal = lines.import_id.journal_id
        existing = self.env["account.bank.statement.line"].search([
            ("journal_id", "=", journal.id), ("state", "!=", "cancel"),
            ("date", ">=", min(lines.mapped("date"))), ("date", "<=", max(lines.mapped("date")))])
        ours = {l.statement_line_id.id: l for l in self.search([("statement_line_id", "in", existing.ids)])}
        digits = lines[0].currency_id.decimal_places or 2
        pool = defaultdict(list)
        for entry in existing:
            pool[entry.date, round(entry.amount, digits)].append({
                "text": narration.norm_text(entry.payment_ref), "ref": narration.norm_ref(entry.ref), "ours": ours.get(entry.id)})

        def compare(line, entry):
            text, ref, mine = narration.norm_text(line.description), narration.norm_ref(line.reference), entry["ours"]
            if ref and ref == entry["ref"]:
                return "duplicate"
            if ref and entry["ref"] and mine:
                return None  # both references come from the bank and differ
            if text and text == entry["text"]:
                both = mine and mine.has_balance and line.has_balance
                return "maybe" if both and round(mine.balance - line.balance, digits) else "duplicate"
            return "maybe"

        found = {}
        for wanted in ("duplicate", "maybe"):
            for line in lines:
                if line in found:
                    continue
                entries = pool.get((line.date, round(line.amount, digits)), [])
                match = next((e for e in entries if compare(line, e) == wanted), None)
                if match:
                    entries.remove(match)
                    found[line] = wanted
        return found

    def _match_existing(self):
        for line, kind in self._existing_matches().items():
            line.write({"status": kind, "include": False})

    # ---------------------------------------------------------------- partners
    def _suggest_partners(self):
        """Suggest, never fill in: a person confirms each partner before the import."""
        lines = self.filtered(lambda l: l.status in ("new", "maybe"))
        if not lines:
            return
        company = lines[0].company_id
        domain = [("company_id", "in", [False, company.id])]
        by_upi = {}
        upi_ids = list({l.upi_id for l in lines if l.upi_id})
        if upi_ids:
            for old in self.search([("upi_id", "in", upi_ids), ("company_id", "=", company.id), ("import_id.state", "=", "done"),
                                    ("partner_id", "!=", False)], order="id"):
                by_upi[old.upi_id] = old.partner_id
        names = {}
        for partner in self.env["res.partner"].search_fetch(
                # Not is_company: Odoo 20 sets it only for contacts with a tax number.
                domain + [("name", "!=", False), ("parent_id", "=", False)], ["name"], limit=50000):
            key = narration.name_key(partner.name)
            if len(key) >= 5:
                names[key] = None if key in names else partner  # the same name twice: no suggestion
        names = {key: partner for key, partner in names.items() if partner and partner != company.partner_id}
        for line in lines:
            if by_upi.get(line.upi_id):
                line.write({"suggested_partner_id": by_upi[line.upi_id].id, "suggestion_reason": _("Same UPI ID as before")})
                continue
            partner = narration.find_name(line.description, names)
            if partner:
                line.write({"suggested_partner_id": partner.id, "suggestion_reason": _("Name is in the description")})
