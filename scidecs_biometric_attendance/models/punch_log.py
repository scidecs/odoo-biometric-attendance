# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import datetime, time, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..device import pairing, push
from .compat import approved_by_hand, cut_by_rules, sql_constraints
from .punch_device import AHEAD, MAX_BAD, OLDEST, to_local, to_utc

USED = ("used", "between", "repeat", "covered")


class PunchLog(models.Model):
    _name = "punch.log"
    _description = "Punch"
    _order = "punch_local desc, id desc"
    _rec_name = "user_code"

    device_id = fields.Many2one("punch.device", required=True, readonly=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True, index=True)
    user_code = fields.Char("User Number", readonly=True, index=True)
    punch_local = fields.Datetime("Device Time", readonly=True, help="As the device wrote it, without a time zone.")
    device_time = fields.Char("Time on Device", compute="_compute_device_time")
    punch_time = fields.Datetime("Time", readonly=True, index=True)
    status = fields.Char("In/Out Key", readonly=True)
    status_label = fields.Char("Key Pressed", compute="_compute_labels")
    verify = fields.Char("Verify Code", readonly=True)
    verify_label = fields.Char("Verified By", compute="_compute_labels")
    work_code = fields.Char(readonly=True)
    source = fields.Selection([("push", "Sent by device"), ("local", "Read by Odoo"), ("file", "File")], readonly=True, required=True)
    employee_id = fields.Many2one("hr.employee", readonly=True, index=True, ondelete="set null")
    attendance_id = fields.Many2one("hr.attendance", readonly=True, index=True, ondelete="set null")
    state = fields.Selection([
        ("new", "Waiting"),
        ("unknown", "Unknown user"),
        ("used", "Check-in or check-out"),
        ("between", "Between in and out"),
        ("repeat", "Double punch"),
        ("covered", "Inside another attendance"),
        ("closed", "In a closed period"),
        ("held", "Time can't be right"),
        ("ignored", "Set aside"),
        ("unread", "Not readable"),
        ("error", "Problem"),
    ], string="Status", required=True, default="new", readonly=True, index=True)
    note = fields.Char(readonly=True)

    sql_constraints(locals(), ("punch_unique", "unique(device_id, user_code, punch_local)", "This punch is already stored."))

    def _compute_device_time(self):
        for punch in self:
            punch.device_time = punch.punch_local and punch.punch_local.strftime("%Y-%m-%d %H:%M:%S")

    def _compute_labels(self):
        keys = {"0": self.env._("In"), "1": self.env._("Out"), "2": self.env._("Break out"), "3": self.env._("Break in"),
                "4": self.env._("Overtime in"), "5": self.env._("Overtime out")}
        for punch in self:
            punch.status_label = keys.get(punch.status, punch.status)
            punch.verify_label = push.VERIFY.get(punch.verify, punch.verify)

    # ------------------------------------------------------------------ keep
    @api.model
    def _store(self, device, rows, bad, source):
        """Add the punches that are not here yet."""
        new = self.browse()
        rows = list({(r["code"], r["time"]): r for r in reversed(rows)}.values())[::-1]
        now = fields.Datetime.now()
        for at in range(0, len(rows), 2000):
            part = rows[at:at + 2000]
            self.env.cr.execute(
                "SELECT user_code, punch_local FROM punch_log WHERE device_id = %s AND user_code = ANY(%s) AND punch_local BETWEEN %s AND %s",
                (device.id, list({r["code"] for r in part}), min(r["time"] for r in part), max(r["time"] for r in part)))
            here = set(self.env.cr.fetchall())
            vals = []
            for row in part:
                if (row["code"], row["time"]) in here:
                    continue
                moment = to_utc(row["time"], device.tz)
                vals.append({
                    "device_id": device.id, "company_id": device.company_id.id, "user_code": row["code"], "punch_local": row["time"],
                    "punch_time": moment, "status": row.get("status"), "verify": row.get("verify"), "work_code": row.get("work_code"),
                    "source": source, "state": "held" if moment > now + AHEAD or moment < OLDEST else "new"})
            new |= self.create(vals)
        for line in list(dict.fromkeys(b[:200] for b in bad))[:MAX_BAD]:
            line = line.replace("\x00", "")
            if not self.search_count([("device_id", "=", device.id), ("state", "=", "unread"), ("note", "=", line)], limit=1):
                new |= self.create({"device_id": device.id, "company_id": device.company_id.id, "source": source, "state": "unread", "note": line})
        return new

    def _set_utc(self):
        """Work the time out again from the device time. Returns how many changed."""
        now, changed, since = fields.Datetime.now(), self.browse(), {}
        for punch in self:
            moment = to_utc(punch.punch_local, punch.device_id.tz)
            if moment == punch.punch_time and punch.state != "held":
                continue
            attendance = punch.attendance_id
            if punch.state in USED and attendance and (attendance.punch_kept or not attendance.punch_made or approved_by_hand(attendance)):
                punch.punch_time = moment  # decided by a person: only the time shown here changes
                changed |= punch
                continue
            if punch.state in USED and punch.employee_id:
                since[punch.employee_id] = min(since.get(punch.employee_id, moment), moment, punch.punch_time)
            state = "held" if moment > now + AHEAD or moment < OLDEST else "new" if punch.state in USED + ("held", "closed", "error") else punch.state
            if (moment, state) != (punch.punch_time, punch.state):
                punch.write({"punch_time": moment, "state": state, "note": False})
                changed |= punch
        for employee, start in since.items():
            self._rebuild(employee, start, whole=True)
        return len(changed)

    # ------------------------------------------------------------------ whose punch
    @api.model
    def _of_users(self, users):
        """All punches with these numbers."""
        found = self.sudo().browse()
        for user in users.sudo():
            domain = [("company_id", "=", user.company_id.id), ("user_code", "=", user.code), ("punch_local", "!=", False)]
            domain.append(("device_id", "=", user.device_id.id) if user.device_id else ("device_id.own_numbers", "=", False))
            found |= found.with_context(active_test=False).search(domain)
        return found

    def _match(self):
        """Give each punch its employee. Where it was somebody else's, that person's days are paired again."""
        lines, before = {}, {}
        for punch in self.sudo().filtered("punch_local"):
            key = (punch.device_id.id if punch.device_id.own_numbers else punch.company_id.id, punch.device_id.own_numbers, punch.user_code)
            if key not in lines:
                lines[key] = self.env["punch.user"].sudo()._candidates(punch.device_id, punch.user_code).sorted(
                    lambda u: str(u.date_from or ""), reverse=True)
                if not lines[key]:
                    lines[key] = self.env["punch.user"].sudo().create({
                        "company_id": punch.company_id.id, "code": punch.user_code,
                        "device_id": punch.device_id.id if punch.device_id.own_numbers else False})
            day = punch.punch_local.date()
            line = next((u for u in lines[key] if not u.date_from or u.date_from <= day), None)
            employee = line.employee_id if line else self.env["hr.employee"].sudo()
            if punch.employee_id == employee and punch.state != "unknown":
                if not employee and punch.state == "new":
                    punch.state = "unknown"
                continue
            if punch.employee_id and punch.state in USED:
                before[punch.employee_id] = min(before.get(punch.employee_id, punch.punch_time), punch.punch_time)
            values = {"employee_id": employee.id}
            if punch.state in USED + ("new", "unknown", "error", "closed"):
                values.update(state="new" if employee else "unknown", attendance_id=False, note=False)
            punch.write(values)
        for employee, start in before.items():
            self._rebuild(employee, start)

    # ------------------------------------------------------------------ pair
    @api.model
    def _process(self, next_step=None):
        """Pair everything that waits, and close sessions whose check-out never came. next_step is called after each employee."""
        self = self.sudo().with_context(active_test=False)
        self.search([("state", "=", "new"), ("employee_id", "=", False)])._match()
        since = {}
        for punch in self.search([("state", "=", "new"), ("employee_id", "!=", False)]):
            since[punch.employee_id] = min(since.get(punch.employee_id, punch.punch_time), punch.punch_time)
        now = fields.Datetime.now()
        for attendance in self.env["hr.attendance"].sudo().search([("punch_made", "=", True), ("check_out", "=", False), ("punch_kept", "=", False)]):
            rule = self.env["punch.rule"].sudo()._for_employee(attendance.employee_id)
            if attendance.check_in + timedelta(hours=rule.longest) < now:
                since[attendance.employee_id] = min(since.get(attendance.employee_id, attendance.check_in), attendance.check_in)
        for employee, start in since.items():
            self._rebuild(employee, start)
            if next_step and not next_step():
                return

    @api.model
    def _rebuild(self, employee, start, until=None, whole=False):
        """Pair again from ``start`` as far as it matters. A problem with one employee doesn't stop the others."""
        self = self.sudo().with_context(active_test=False)
        try:
            with self.env.cr.savepoint():
                return self._pair(employee.sudo(), start, until, whole)
        except (UserError, ValidationError) as err:
            self.env.invalidate_all()
            waiting = self.search([("employee_id", "=", employee.id), ("state", "=", "new")])
            waiting.write({"state": "error", "note": str(err.args[0] if err.args else err)[:300]})
            return 0

    def _direction(self):
        used = self.device_id.direction
        return used if used in ("in", "out") else push.direction(self.status) if used == "key" else None

    @api.model
    def _pair(self, employee, start, until, whole):
        Attendance = self.env["hr.attendance"].sudo().with_company(employee.company_id).with_context(punch_engine=True)
        rule = self.env["punch.rule"].sudo()._for_employee(employee)
        longest, now = timedelta(hours=rule.longest), fields.Datetime.now()
        anchor, lock = start - longest, None
        if rule.lock_date:
            lock = to_utc(datetime.combine(rule.lock_date + timedelta(days=1), time.min), employee.tz)
            anchor = max(anchor, lock)
            self.search([("employee_id", "=", employee.id), ("state", "=", "new"), ("punch_time", "<", lock)]).write(
                {"state": "closed", "note": False})

        # What may change, and what stays as it is
        own = Attendance.search([("employee_id", "=", employee.id), ("punch_made", "=", True), ("punch_kept", "=", False),
                                 ("punch_start", ">=", anchor)], order="punch_start").filtered(lambda a: not approved_by_hand(a))
        others = Attendance.search([("employee_id", "=", employee.id), ("id", "not in", own.ids), "|", "|", ("check_out", "=", False), ("check_out", ">=", anchor), ("punch_end", ">=", anchor)])
        others = others.filtered(lambda a: a.in_mode != "technical" and not ("source_attendance_id" in a._fields and a.source_attendance_id))
        # Checked in with Odoo's own kiosk or button, and out at the device: with "first and last" a later punch moves that check-out
        moving = others.filtered(lambda a: rule.mode == pairing.FIRST_LAST and not a.punch_made and a.punch_out_id and a.check_in >= anchor
                                 and a.check_out == a.punch_out_id.punch_time and not approved_by_hand(a))
        punches = self.search([("employee_id", "=", employee.id), ("punch_time", ">=", anchor), ("state", "in", ("new", "error", "closed") + USED),
                               "|", ("attendance_id", "=", False), ("attendance_id", "in", (own | moving).ids)], order="punch_time, id")
        # Changed by hand: also the time that was cut off is decided, up to the last punch of that attendance
        ends = {a.id: max(a.check_out, a.punch_end or a.check_out) if a.check_out and a not in moving else None for a in others}
        fresh = punches.filtered(lambda p: p.state in ("new", "error", "closed"))
        previous = self.search([("employee_id", "=", employee.id), ("state", "in", USED), ("id", "not in", punches.ids),
                                ("punch_time", "<=", punches[:1].punch_time or anchor)], order="punch_time desc, id desc", limit=1)

        result = pairing.pair(
            [pairing.Punch(p.punch_time, p.id, p._direction()) for p in punches], rule.mode, timedelta(minutes=rule.repeat), longest, now,
            [pairing.Block(min(a.check_in, a.punch_start or a.check_in), ends[a.id], a.id) for a in others], previous.punch_time or None, rule.missing_hours)

        # Stop where a session starts with the same punch as before: from there on nothing can differ
        mine = {(a.punch_in_id or a.punch_out_id).id: a for a in own}
        last = max([start, until or start] + fresh.mapped("punch_time"))
        sessions, border = result.sessions, None
        if not whole:
            for at, session in enumerate(sessions):
                if session.start > last and session.key in mine:
                    sessions, border = sessions[:at], session.start
                    break
        touched = own if border is None else own.filtered(lambda a: a.punch_start < border)
        keys = {s.key for s in sessions}
        gone = touched.filtered(lambda a: (a.punch_in_id or a.punch_out_id).id not in keys)
        for attendance in gone:
            gone |= cut_by_rules(attendance)[1]
        gone.unlink()

        marks = defaultdict(list)
        changed = Attendance
        for session in sessions:
            attendance = mine.get(session.key)
            values = {"punch_in_id": session.in_id or False, "punch_out_id": session.out_id or False, "punch_problem": session.problem or False,
                      "punch_start": session.start, "punch_end": session.end or False}
            same = attendance and all((attendance[f].id if f in ("punch_in_id", "punch_out_id") else attendance[f] or False) == v for f, v in values.items())
            if not same:
                cut, parts = cut_by_rules(attendance) if attendance else (False, None)
                if cut:
                    # Start afresh, so that the parts Odoo made from the old times don't count as well
                    (attendance | parts).unlink()
                    attendance = None
                values.update(check_in=session.start, check_out=session.end or False, in_mode="device", out_mode="device" if session.end else "manual")
                if attendance:
                    attendance.write(values)
                else:
                    attendance = Attendance.create(dict(values, employee_id=employee.id, punch_made=True))
                changed |= attendance
                self._remove_absence(attendance, employee)
            for name, ids in (("used", [i for i in (session.in_id, session.out_id) if i]), ("between", session.extra), ("repeat", session.repeats)):
                marks[name, attendance.id] += ids
        for punch_id, attendance_id in result.covered.items():
            marks["covered", attendance_id].append(punch_id)
        by_id = {p.id: p for p in punches}
        for attendance_id, punch_id in result.closes.items():
            attendance, moment = Attendance.browse(attendance_id), by_id[punch_id].punch_time
            if attendance.check_out != moment:
                cut_by_rules(attendance)[1].unlink()
                attendance.write({"check_out": moment, "out_mode": "device", "punch_out_id": punch_id})
                changed |= attendance
            marks["used", attendance_id].append(punch_id)
        marks["repeat", previous.attendance_id.id] += result.earlier
        for (name, attendance_id), ids in marks.items():
            rows = self.browse([i for i in ids if border is None or by_id[i].punch_time < border]).filtered(
                lambda p: p.state != name or p.attendance_id.id != attendance_id or p.note)
            if rows:
                rows.write({"state": name, "attendance_id": attendance_id, "note": False})
        if changed:
            changed.with_context(punch_engine=False)._check_validity()
        return len(changed)

    @api.model
    def _remove_absence(self, attendance, employee):
        """Odoo marks days without attendance with a one-second entry. With the late punches that entry is wrong."""
        zone = employee.tz or "UTC"
        midnight = to_utc(to_local(attendance.check_in, zone).replace(hour=0, minute=0, second=0), zone)
        attendance.search([("employee_id", "=", employee.id), ("in_mode", "=", "technical"), ("punch_made", "=", False),
                           ("check_in", ">=", midnight), ("check_in", "<=", attendance.check_out or attendance.check_in)]).unlink()

    # ------------------------------------------------------------------ buttons
    @api.model
    def action_process(self):
        self._must_be_user()
        self.sudo().search([("state", "=", "error")]).write({"state": "new"})
        self.env["punch.run"]._go()
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _must_be_user(self):
        if not self.env.su and not self.env.user.has_group("scidecs_biometric_attendance.group_punch_user"):
            raise UserError(self.env._("Only a user of Biometric Attendance can do this."))

    def _mine(self):
        """The same punches with full rights, after checking that the user may see them."""
        self._must_be_user()
        allowed = self.search([("id", "in", self.ids)])
        if len(allowed) != len(self):
            raise UserError(self.env._("You can't change these punches."))
        return allowed.sudo()

    def action_ignore(self):
        """Set punches aside: they stay in the log but no longer count."""
        punches = self._mine().filtered(lambda p: p.state not in ("ignored", "unread"))
        since = {}
        for punch in punches.filtered(lambda p: p.employee_id and p.state in USED):
            since[punch.employee_id] = min(since.get(punch.employee_id, punch.punch_time), punch.punch_time)
        punches.write({"state": "ignored", "attendance_id": False, "note": self.env._("Set aside by %s", self.env.user.name)})
        for employee, start in since.items():
            self._rebuild(employee, start)

    def action_restore(self):
        punches = self._mine().filtered(lambda p: p.state in ("ignored", "held", "error"))
        punches.write({"state": "new", "note": False, "employee_id": False})
        self.env["punch.run"]._go()

    def unlink(self):
        if not self.env.su:
            raise UserError(self.env._("Punches can't be deleted. Set them aside instead."))
        return super().unlink()
