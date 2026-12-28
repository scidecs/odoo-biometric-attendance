# -*- coding: utf-8 -*-
from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..models.punch_device import to_utc


class PunchAgain(models.TransientModel):
    _name = "punch.again"
    _description = "Pair Punches Again"

    date_from = fields.Date("From", required=True, default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date("Until", required=True, default=fields.Date.context_today)
    employee_ids = fields.Many2many("hr.employee", string="Employees", help="Empty: everybody.")

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        if any(w.date_from > w.date_to for w in self):
            raise ValidationError(self.env._("The first day is after the last day."))

    def action_pair(self):
        self.ensure_one()
        if not self.env.user.has_group("scidecs_biometric_attendance.group_punch_manager"):
            raise UserError(self.env._("Only a manager of Biometric Attendance can do this."))
        self.env["punch.run"]._go()
        Log = self.env["punch.log"]
        first, last = datetime.combine(self.date_from, time.min), datetime.combine(self.date_to, time.max)
        domain = [("punch_local", ">=", first), ("punch_local", "<=", last), ("employee_id", "!=", False)]
        if self.employee_ids:
            domain.append(("employee_id", "in", self.employee_ids.ids))
        # The search runs with the rights of the user, so only punches of their companies are touched
        changed, people = 0, Log.search(domain).sudo().employee_id
        for employee in people:
            changed += Log._rebuild(employee, to_utc(first, employee.tz), to_utc(last, employee.tz))
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "next": {"type": "ir.actions.act_window_close"},
            "message": self.env._("%(people)s employees checked, %(changed)s attendances changed.", people=len(people), changed=changed)}}
