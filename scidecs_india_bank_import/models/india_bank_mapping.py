# -*- coding: utf-8 -*-
from odoo import api, fields, models

from ..tools import statement as st
from .compat import sql_constraints


class IndiaBankMapping(models.Model):
    """The columns a person confirmed for one bank journal, learned from the file they imported."""
    _name = "india.bank.mapping"
    _description = "Saved Bank Statement Columns"
    _order = "journal_id"
    _rec_name = "journal_id"
    _check_company_auto = True

    journal_id = fields.Many2one("account.journal", string="Bank Journal", required=True, ondelete="cascade",
                                 readonly=True, check_company=True)
    company_id = fields.Many2one(related="journal_id.company_id", store=True, index=True)
    columns = fields.Json(string="Column Data", readonly=True, help="Heading, occurrence and use of each column.")
    summary = fields.Text(string="Columns", compute="_compute_summary")
    date_order = fields.Selection([("dmy", "Day first (31/12/2026)"), ("mdy", "Month first (12/31/2026)")],
                                  string="Date Order", readonly=True)
    import_count = fields.Integer(string="Imports", readonly=True)
    last_import = fields.Datetime(string="Last Import", readonly=True)

    sql_constraints(locals(), ("journal_uniq", "unique(journal_id)", "The columns of this journal are already saved."))

    @api.depends("columns")
    def _compute_summary(self):
        for rec in self:
            rec.summary = ", ".join("%s: %s" % (st.ROLE_LABELS.get(role, role), name)
                                    for name, _nth, role in rec.columns or [] if role != "ignore")

    def _find_in(self, rows):
        """(index, roles) of the first row that has every saved heading, or (None, None)."""
        self.ensure_one()
        wanted = {(name, nth): role for name, nth, role in self.columns or [] if role != "ignore"}
        if not wanted:
            return None, None
        for index, row in enumerate(rows[:100]):
            keys = st.header_keys(row)
            if wanted.keys() <= set(keys):
                return index, [wanted.get(key, "ignore") for key in keys]
        return None, None

    @api.model
    def _learn(self, journal, header, roles, date_order):
        """Save the columns. Two imports at once collide on this row, so Odoo retries the second one."""
        columns = [[name, nth, role] for (name, nth), role in zip(st.header_keys(header), roles)]
        mapping = self.search([("journal_id", "=", journal.id)], limit=1) or self.create({"journal_id": journal.id})
        mapping.write({"columns": columns, "date_order": date_order, "last_import": fields.Datetime.now(),
                       "import_count": mapping.import_count + 1})
        mapping.flush_recordset()
        return mapping
