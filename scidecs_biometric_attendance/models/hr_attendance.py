# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import UserError

from .compat import check_write

TIMES = {"check_in", "check_out", "employee_id"}


class HrAttendance(models.Model):
    _inherit = "hr.attendance"

    in_mode = fields.Selection(selection_add=[("device", "Attendance Device")], ondelete={"device": "set default"})
    out_mode = fields.Selection(selection_add=[("device", "Attendance Device")], ondelete={"device": "set default"})
    punch_made = fields.Boolean("From a Device", readonly=True, copy=False, index=True)
    punch_kept = fields.Boolean("Changed by Hand", readonly=True, copy=False, help="Later punches don't change this attendance any more.")
    punch_problem = fields.Selection([("missing_in", "Check-in missing"), ("missing_out", "Check-out missing")], string="Missing Punch",
                                     readonly=True, copy=False, index=True)
    punch_in_id = fields.Many2one("punch.log", string="Check-in Punch", readonly=True, copy=False, ondelete="set null", index="btree_not_null",
                                  groups="scidecs_biometric_attendance.group_punch_user")
    punch_out_id = fields.Many2one("punch.log", string="Check-out Punch", readonly=True, copy=False, ondelete="set null", index="btree_not_null",
                                   groups="scidecs_biometric_attendance.group_punch_user")
    # What the punches say. Odoo or a person may have changed the times since.
    punch_start = fields.Datetime(readonly=True, copy=False)
    punch_end = fields.Datetime(readonly=True, copy=False)

    @api.constrains("check_in", "check_out", "employee_id")
    def _check_validity(self):
        """While several attendances of one person are changed together, they are checked at the end."""
        if self.env.context.get("punch_engine"):
            return None
        return super()._check_validity()

    def write(self, vals):
        if (TIMES & vals.keys() and vals.get("out_mode") != "auto_check_out"
                and not self.env.context.get("punch_engine") and not self.env.context.get("skip_time_rules")):
            made = self.sudo().filtered(lambda a: a.punch_made and not a.punch_kept)
            if made:
                super(HrAttendance, made.with_context(punch_engine=True)).write({"punch_kept": True, "punch_problem": False})
        return super().write(vals)

    def unlink(self):
        if not self.env.context.get("punch_engine"):
            # Somebody doesn't want this attendance: its punches must not bring it back
            self.env["punch.log"].sudo().search([("attendance_id", "in", self.ids)]).write({
                "state": "ignored", "note": _("Attendance deleted by %s", self.env.user.name)})
        return super().unlink()

    def action_punch_restore(self):
        """Forget the change by hand and take the times of the device again."""
        check_write(self)
        if not self.env.user.has_group("scidecs_biometric_attendance.group_punch_user"):
            raise UserError(_("Only a user of Biometric Attendance can do this."))
        for attendance in self.sudo().filtered(lambda a: a.punch_made and a.punch_kept):
            Log = self.env["punch.log"].sudo()
            punches = Log.search([("attendance_id", "=", attendance.id)])
            start = min(punches.mapped("punch_time") + [attendance.punch_start or attendance.check_in])
            # A value that differs from what the punches say, so that the times are written again in any case
            attendance.with_context(punch_engine=True).write({
                "punch_kept": False, "punch_end": False if attendance.punch_end else attendance.punch_start})
            punches.write({"state": "new", "attendance_id": False})
            Log._rebuild((punches.employee_id or attendance.employee_id)[:1], start)
