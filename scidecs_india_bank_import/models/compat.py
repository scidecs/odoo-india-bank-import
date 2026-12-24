# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 18, 19 and 20."""
import base64

from odoo import models, release

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


def binary_content(record, field):
    """Bytes of a Binary field: base64 text up to Odoo 19, a value object with ``content`` in 20."""
    value = record.with_context(bin_size=False)[field]
    if not value:
        return b""
    if hasattr(value, "content"):
        return value.content
    return base64.b64decode(value)


def bank_account_number(bank):
    """``acc_number`` was renamed ``account_number`` in Odoo 20."""
    if not bank:
        return ""
    return bank["account_number" if "account_number" in bank._fields else "acc_number"] or ""
