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


def check_write(records):
    """Raise unless the user may change these records (one call since Odoo 18, two before)."""
    if hasattr(records, "check_access"):
        records.check_access("write")
    else:
        records.check_access_rights("write")
        records.check_access_rule("write")


def approved_by_hand(attendance):
    """True if a manager has decided on this attendance, so that later punches may not change it."""
    company = attendance.employee_id.company_id
    if "attendance_validation" in company._fields:  # Odoo 20
        # With "outside tolerance" Odoo approves by itself as well, which can't be told apart. Only a refusal counts there.
        return attendance.state == "refused" or (company.attendance_validation == "manual_validation" and attendance.state == "validated")
    if "attendance_overtime_validation" in company._fields:  # Odoo 18 and 19
        return (company.attendance_overtime_validation == "by_manager" and bool(attendance.check_out)
                and attendance.overtime_status in ("approved", "refused"))
    return False


def cut_by_rules(attendance):
    """Odoo 20 cuts an attendance into parts by its time rules and leaves the parts as they are when the attendance changes.
    Returns (was it cut or marked, the other parts)."""
    if "source_attendance_id" not in attendance._fields:
        return False, attendance.browse()
    parts = attendance.search([("source_attendance_id", "=", attendance.id)])
    return bool(parts or attendance.time_rule_id), parts


def file_bytes(value):
    """The content of a Binary field: base64 until Odoo 19, an object since Odoo 20."""
    return value.content if hasattr(value, "content") else base64.b64decode(value or b"")
