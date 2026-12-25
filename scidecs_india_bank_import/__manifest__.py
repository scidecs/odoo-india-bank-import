# -*- coding: utf-8 -*-
{
    "name": "India Bank Statements",
    "summary": "Import Indian bank statements from Excel or CSV",
    "description": """
India Bank Statements
=====================
Import Indian bank statements from Excel or CSV files into a bank journal. Finds the heading row, date order,
debit and credit columns, Indian number formats and opening and closing balance; shows every row before the
import; checks the running balance; and leaves out transactions that are already in Odoo.
Free, for Odoo 17, 18, 19 and 20.
""",
    "version": "18.0.1.0.1",
    "category": "Accounting",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-india-bank-import",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["account", "mail"],
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/india_bank_import_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
