# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _
from odoo import fields, models


class PunchCommand(models.Model):
    _name = "punch.command"
    _description = "Question to an Attendance Device"
    _order = "id desc"

    device_id = fields.Many2one("punch.device", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="device_id.company_id", store=True)
    # Written by the app only. Devices also accept commands that change them, and none of those is ever sent.
    text = fields.Char("Question", required=True, readonly=True)
    state = fields.Selection([("queued", "Waiting"), ("sent", "Sent"), ("done", "Answered"), ("failed", "Failed")], required=True, default="queued",
                             string="Status", readonly=True)
    tries = fields.Integer(readonly=True)
    sent_at = fields.Datetime("Sent", readonly=True)
    result = fields.Char(readonly=True)

    def _next_for(self, device):
        """The open question of a device, at most three times and ten minutes apart."""
        now = fields.Datetime.now()
        for command in self.search([("device_id", "=", device.id), ("state", "in", ("queued", "sent"))], order="id"):
            if command.state == "sent" and now - command.sent_at < timedelta(minutes=10):
                continue
            if command.tries >= 3:
                command.write({"state": "failed", "result": _("No answer")})
                continue
            command.write({"state": "sent", "sent_at": now, "tries": command.tries + 1})
            return "C:%s:%s\n" % (command.id, command.text)
        return ""

    def _answered(self, device, answers):
        mine = {c.id: c for c in self.search([("device_id", "=", device.id), ("state", "=", "sent")])}
        for number, value in answers:
            if number in mine:
                mine[number].write({"state": "done" if value >= 0 else "failed", "result": str(value)})
