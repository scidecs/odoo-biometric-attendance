# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests.common import new_test_user

M = "scidecs_biometric_attendance."


class PunchMixin:
    @classmethod
    def _set_up_punches(cls):
        cls.env.company.partner_id.tz = "Asia/Kolkata"
        cls.env.user.tz = "Asia/Kolkata"
        cls.device = cls.env["punch.device"].create({"name": "Main entrance", "serial": "sim0001", "tz": "Asia/Kolkata"})
        cls.asha, cls.ravi = (cls.env["hr.employee"].create({"name": n, "tz": "Asia/Kolkata"}) for n in ("Asha Verma", "Ravi Nair"))
        cls.number = cls.env["punch.user"].create({"code": "12", "employee_id": cls.asha.id})
        cls.rule = cls.env.ref(M + "rule_everybody")
        cls.Log, cls.Attendance = cls.env["punch.log"], cls.env["hr.attendance"]
        # A Monday three weeks ago, so that nothing depends on the time of the test
        today = fields.Date.today()
        cls.monday = today - timedelta(days=today.weekday() + 21)

    @classmethod
    def at(cls, day, clock):
        """Device time: day after the Monday, and hour:minute."""
        hour, minute = clock.split(":")
        return datetime.combine(cls.monday, datetime.min.time()) + timedelta(days=day, hours=int(hour), minutes=int(minute))

    def give(self, *punches, code="12", device=None, pair=True):
        rows = [{"code": code, "time": self.at(p[0], p[1]), "status": p[2] if len(p) > 2 else "0", "verify": "1", "work_code": ""} for p in punches]
        new = (device or self.device)._take(rows)
        if pair:
            self.env["punch.run"]._go()
        return new

    def seen(self, employee=None, mark=False):
        """[(in, out)] in device time, as day+hour:minute."""
        def show(moment):
            if not moment:
                return None
            moment = moment + timedelta(hours=5, minutes=30)
            return "%s %s" % ((moment.date() - self.monday).days, moment.strftime("%H:%M"))
        found = self.Attendance.search([("employee_id", "=", (employee or self.asha).id)], order="check_in, id")
        if "source_attendance_id" in found._fields:
            found = found.filtered(lambda a: not a.source_attendance_id)
        def whole(attendance):
            """Odoo 20 cuts long attendances into parts."""
            parts = attendance | attendance.search([("source_attendance_id", "=", attendance.id)]) if "source_attendance_id" in found._fields else attendance
            return min(parts.mapped("check_in")), attendance.check_out and max(parts.mapped("check_out"))
        return [tuple(show(t) for t in whole(a)) + ((a.punch_problem,) if mark else ()) for a in found]

    @classmethod
    def person(cls, login, group="group_punch_user", **more):
        return new_test_user(cls.env, login=login, groups="base.group_user" + ("," + M + group if group else ""), **more)
