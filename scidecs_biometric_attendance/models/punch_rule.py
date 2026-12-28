# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PunchRule(models.Model):
    _name = "punch.rule"
    _description = "Rule for Pairing Punches"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    department_ids = fields.Many2many("hr.department", string="Departments", check_company=True,
                                      help="Empty: everybody without a rule of their own. Departments below are included.")
    mode = fields.Selection([
        ("first_last", "First and last punch"),
        ("every", "Every punch: in, out, in, out"),
        ("direction", "Entry and exit"),
    ], string="How to Pair", required=True, default="first_last",
        help="First and last: breaks count as work. Every punch: each second punch is a check-out. "
             "Entry and exit: by the device used, or by the In/Out key pressed on it.")
    longest = fields.Float("Longest Shift", default=14, help="Hours. A check-out that comes later belongs to a new shift.")
    repeat = fields.Integer("Double Punch", default=2, help="Minutes. A second punch within this time doesn't count.")
    missing_hours = fields.Float("Hours if the Check-out Is Missing", default=0,
                                 help="0: the attendance gets no hours until somebody corrects it.")
    lock_date = fields.Date("Closed Until", help="Attendances up to this day are never changed, for example after payroll.")

    @api.constrains("longest", "repeat", "missing_hours")
    def _check_numbers(self):
        for rule in self:
            if not 1 <= rule.longest <= 36 or not 0 <= rule.repeat <= 120 or not 0 <= rule.missing_hours <= rule.longest:
                raise ValidationError(_("Enter 1 to 36 hours for a shift, 0 to 120 minutes for a double punch, and not more hours than the shift."))

    @api.model
    def _for_employee(self, employee):
        rules = self.with_context(active_test=True).search([("company_id", "=", employee.company_id.id)])
        department, own = employee.department_id, self.browse()
        while department and not own:
            own = rules.filtered(lambda r: department in r.department_ids)[:1]
            department = department.parent_id
        return own or rules.filtered(lambda r: not r.department_ids)[:1] or self.new({"company_id": employee.company_id.id})
