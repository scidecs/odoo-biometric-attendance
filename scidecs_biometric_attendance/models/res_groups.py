# -*- coding: utf-8 -*-
from odoo import api, models

MODULE = "scidecs_biometric_attendance"


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _punch_setup_groups(self):
        """Show the two groups as one drop-down on the user form: by category until Odoo 18, by privilege from 19."""
        groups = self.env.ref(MODULE + ".group_punch_user") | self.env.ref(MODULE + ".group_punch_manager")
        category = self.env.ref(MODULE + ".module_category_punch")
        if "privilege_id" not in self._fields:
            groups.write({"category_id": category.id})
            return
        privilege = self.env.ref(MODULE + ".privilege_punch", raise_if_not_found=False)
        if not privilege:
            privilege = self.env["res.groups.privilege"].create({"name": "ZKT Odoo Attendance", "category_id": category.id})
            self.env["ir.model.data"].create({
                "module": MODULE, "name": "privilege_punch", "model": "res.groups.privilege", "res_id": privilege.id, "noupdate": True})
        privilege.name = "ZKT Odoo Attendance"  # the app had another name in its first version
        groups.write({"privilege_id": privilege.id})
