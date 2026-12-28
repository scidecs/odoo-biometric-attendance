# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..device.push import CODE


class PunchUser(models.Model):
    _name = "punch.user"
    _description = "User Number on Attendance Devices"
    _order = "employee_id desc, code, date_from"
    _rec_name = "code"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, readonly=True)
    device_id = fields.Many2one("punch.device", string="Only on Device", ondelete="cascade", readonly=True,
                                help="Set for devices with their own user numbers.")
    code = fields.Char("User Number", required=True)
    name = fields.Char("Name on Device", readonly=True)
    employee_id = fields.Many2one("hr.employee", string="Employee", index=True, ondelete="set null", check_company=True,
                                  domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]")
    date_from = fields.Date("Valid From", help="Only needed if the number belonged to somebody else before.")
    punch_count = fields.Integer("Punches", compute="_compute_punches")
    last_punch = fields.Datetime("Last Punch", compute="_compute_punches")

    def init(self):
        super().init()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS punch_user_number_unique
                ON punch_user (company_id, coalesce(device_id, 0), code, coalesce(date_from, '1900-01-01'::date))""")

    def _compute_punches(self):
        for user in self:
            punches = self.env["punch.log"]._of_users(user)
            user.punch_count = len(punches)
            user.last_punch = max((p.punch_time for p in punches if p.punch_time), default=False)

    @api.constrains("code", "device_id", "date_from", "company_id")
    def _check_number(self):
        for user in self:
            if not CODE.match(user.code or ""):
                raise ValidationError(self.env._("A user number has 1 to 24 characters and no spaces."))

    @api.constrains("employee_id", "company_id")
    def _check_employee_company(self):
        for user in self.sudo():
            if user.employee_id.company_id and user.employee_id.company_id != user.company_id:
                raise ValidationError(self.env._("%(employee)s works for another company than this device.", employee=user.employee_id.name))

    # ------------------------------------------------------------------ lookup
    @api.model
    def _candidates(self, device, code):
        return self.search([("company_id", "=", device.company_id.id), ("code", "=", code),
                            ("device_id", "=", device.id if device.own_numbers else False)])

    @api.model
    def _find(self, device, code, day=None):
        """The line that counts for this number on this day."""
        lines = self._candidates(device, code)
        if day:
            lines = lines.filtered(lambda u: not u.date_from or u.date_from <= day)
        return lines.sorted(lambda u: str(u.date_from or ""), reverse=True)[:1]

    # ------------------------------------------------------------------ changes
    @api.model
    def _check_free(self, company, device, code, date_from, but=()):
        """Said before the database refuses it, which it does in words nobody understands."""
        if self.search_count([("id", "not in", list(but)), ("company_id", "=", company), ("device_id", "=", device or False),
                              ("code", "=", code), ("date_from", "=", date_from or False)]):
            raise ValidationError(self.env._("User number %s is already in the list. For a new owner, add it again with a date in Valid From.", code))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["code"] = str(vals.get("code") or "").strip()
            self._check_free(vals.get("company_id") or self.env.company.id, vals.get("device_id"), vals["code"], vals.get("date_from"))
        users = super().create(vals_list)
        users.filtered("employee_id")._match_again()
        return users

    def write(self, vals):
        if "code" in vals and any(u.code != vals["code"] and u.punch_count for u in self):
            raise UserError(self.env._("This number already has punches. Add the other number as a new line."))
        if {"code", "date_from"} & vals.keys():
            for user in self:
                self._check_free(user.company_id.id, user.device_id.id, vals.get("code", user.code), vals.get("date_from", user.date_from), user.ids)
        old = self.env["punch.log"]._of_users(self) if {"employee_id", "date_from"} & vals.keys() else None
        result = super().write(vals)
        if old is not None:
            self._match_again()
        return result

    def unlink(self):
        punches = self.env["punch.log"]._of_users(self)
        result = super().unlink()
        punches._match()
        self.env["punch.run"]._go(wait=False)
        return result

    def _match_again(self):
        """Give the punches of these numbers to the right employee, now if possible, else in the background."""
        self.env["punch.log"]._of_users(self)._match()
        self.env["punch.run"]._go(wait=False)

    def action_suggest(self):
        """Match by badge ID, then by exact name. Only when exactly one employee fits."""
        lines = (self or self.search([("company_id", "in", self.env.companies.ids)])).filtered(lambda u: not u.employee_id)
        found = 0
        for line in lines:
            Employee = self.env["hr.employee"].sudo()
            for domain in ([("barcode", "=", line.code)], [("name", "=ilike", (line.name or "").replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_"))]):
                if not domain[0][2]:
                    continue
                employee = Employee.search(domain + [("company_id", "=", line.company_id.id)], limit=2)
                if len(employee) == 1:
                    line.employee_id = employee.id
                    found += 1
                    break
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success" if found else "info", "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            "message": self.env._("%(found)s of %(all)s numbers matched. Please check them.", found=found, all=len(lines))}}
