# -*- coding: utf-8 -*-
import random
from datetime import datetime, timedelta

from odoo.tests.common import BaseCase, TransactionCase, tagged

from ..device import pairing
from .common import PunchMixin

T0 = datetime(2026, 3, 2)
H = timedelta(hours=1)


@tagged("post_install", "-at_install")
class TestPairingAlone(BaseCase):
    def pair(self, hours, mode="every", now=1000, **more):
        punches = [pairing.Punch(T0 + (h[0] if isinstance(h, tuple) else h) * H, i, h[1] if isinstance(h, tuple) else None) for i, h in enumerate(hours, 1)]
        blocks = [pairing.Block(T0 + a * H, None if b is None else T0 + b * H, i) for i, (a, b) in enumerate(more.pop("blocks", []), 100)]
        result = pairing.pair(punches, mode, timedelta(minutes=2), 16 * H, T0 + now * H, blocks, **more)
        return [((s.start - T0) / H, s.end and (s.end - T0) / H, s.problem) for s in result.sessions], result

    def test_every_punch(self):
        self.assertEqual(self.pair([9, 13, 14, 18])[0], [(9, 13, None), (14, 18, None)])
        self.assertEqual(self.pair([9, 13, 14], now=15)[0], [(9, 13, None), (14, None, None)])
        # Forgotten check-out: the next day starts clean
        self.assertEqual(self.pair([9, 33, 42])[0], [(9, 9, "missing_out"), (33, 42, None)])

    def test_first_and_last(self):
        self.assertEqual(self.pair([9, 13, 14, 18, 33, 42], "first_last")[0], [(9, 18, None), (33, 42, None)])
        self.assertEqual(self.pair([22, 30, 46, 54], "first_last")[0], [(22, 30, None), (46, 54, None)])

    def test_entry_and_exit(self):
        self.assertEqual(self.pair([(9, "in"), (13, "out"), (14, "in"), (18, "out")], "direction")[0], [(9, 13, None), (14, 18, None)])
        self.assertEqual(self.pair([(9, "in"), (14, "in"), (18, "out")], "direction")[0], [(9, 9, "missing_out"), (14, 18, None)])
        self.assertEqual(self.pair([(18, "out"), (33, "in")], "direction", now=34)[0], [(18, 18, "missing_in"), (33, None, None)])
        # A key nobody knows is treated like any punch
        self.assertEqual(self.pair([(9, None), (18, None)], "direction")[0], [(9, 18, None)])

    def test_double_punch(self):
        sessions, result = self.pair([9, 9.02, 18, 18.01])
        self.assertEqual(sessions, [(9, 18, None)])
        self.assertEqual(result.sessions[0].repeats, [2, 4])
        self.assertEqual(self.pair([9.01], last=T0 + 9 * H)[1].earlier, [1])
        # Pressed the wrong key, then the right one
        self.assertEqual(self.pair([(9, "out"), (9.01, "in"), (18, "out")], "direction")[0][1:], [(9.01, 18, None)])

    def test_missing_hours_never_overlap(self):
        self.assertEqual(self.pair([(9, "in"), (13, "in"), (18, "out")], "direction", missing_hours=8)[0], [(9, 13, "missing_out"), (13, 18, None)])
        self.assertEqual(self.pair([9], missing_hours=8)[0], [(9, 17, "missing_out")])

    def test_around_other_attendances(self):
        sessions, result = self.pair([9, 11, 20], blocks=[(10, 12)])
        self.assertEqual(sessions, [(9, 9, "missing_out"), (20, 20, "missing_out")])
        self.assertEqual(result.covered, {2: 100})
        sessions, result = self.pair([18], blocks=[(9, None)])
        self.assertEqual((sessions, result.closes), ([], {100: 1}))
        # Checked in with Odoo's kiosk, then at the device
        self.assertEqual(self.pair([9.01, 13, 18], "first_last", blocks=[(9, None)])[1].closes, {100: 3})
        self.assertEqual(self.pair([9.01, 13, 18], "first_last", blocks=[(9, None)])[1].covered, {1: 100, 2: 100})
        self.assertEqual(self.pair([13, 14, 18], blocks=[(9, None)])[0], [(14, 18, None)])
        self.assertEqual(self.pair([40], blocks=[(9, None)], now=41)[0], [(40, None, None)])

    def test_order_does_not_matter_and_nothing_overlaps(self):
        chance = random.Random(7)
        for _round in range(200):
            hours = sorted(chance.sample(range(0, 240), chance.randint(1, 25)))
            keys = [chance.choice(["in", "out", None]) for _h in hours]
            punches = [pairing.Punch(T0 + h * H, i, k) for i, (h, k) in enumerate(zip(hours, keys), 1)]
            for mode in ("every", "first_last", "direction"):
                run = lambda rows: pairing.pair(rows, mode, timedelta(minutes=2), 16 * H, T0 + 500 * H, missing_hours=8)
                one, mixed = run(punches), run(chance.sample(punches, len(punches)))
                facts = [(s.start, s.end, s.in_id, s.out_id, s.problem) for s in one.sessions]
                self.assertEqual(facts, [(s.start, s.end, s.in_id, s.out_id, s.problem) for s in mixed.sessions])
                for a, b in zip(one.sessions, one.sessions[1:]):
                    self.assertLessEqual(a.end, b.start)
                used = [i for s in one.sessions for i in [s.in_id, s.out_id] + s.extra + s.repeats if i]
                self.assertEqual(sorted(used), list(range(1, len(punches) + 1)), "each punch is used once")


@tagged("post_install", "-at_install")
class TestPairingInOdoo(PunchMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_punches()

    def test_day_and_time_zone(self):
        self.give((0, "09:00"), (0, "13:00"), (0, "18:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        attendance = self.Attendance.search([("employee_id", "=", self.asha.id)], limit=1)
        self.assertEqual(attendance.check_in, self.at(0, "03:30"))
        self.assertEqual((attendance.in_mode, attendance.out_mode, attendance.punch_made), ("device", "device", True))
        self.assertEqual(self.Log.search([("employee_id", "=", self.asha.id)], order="punch_time").mapped("state"), ["used", "between", "used"])

    def test_night_shift(self):
        self.give((0, "22:00"), (1, "06:00"), (1, "22:00"), (2, "06:05"))
        self.assertEqual(self.seen(), [("0 22:00", "1 06:00"), ("1 22:00", "2 06:05")])

    def test_never_twice(self):
        self.assertEqual(self.give((0, "09:00"), (0, "18:00")), 2)
        self.assertEqual(self.give((0, "09:00"), (0, "18:00"), (0, "18:00")), 0)
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])

    def test_late_upload(self):
        self.rule.mode = "every"
        self.give((0, "09:00"), (1, "09:00"), (1, "18:00"))
        self.assertEqual(self.seen(mark=True), [("0 09:00", "0 09:00", "missing_out"), ("1 09:00", "1 18:00", False)])
        later = self.Attendance.search([("employee_id", "=", self.asha.id)], order="check_in desc", limit=1)
        self.give((0, "18:00"))
        self.assertEqual(self.seen(mark=True), [("0 09:00", "0 18:00", False), ("1 09:00", "1 18:00", False)])
        self.assertTrue(later.exists(), "the next day is not touched")

    def test_late_upload_leaves_other_days_after_a_rule_change(self):
        self.rule.mode = "every"
        self.give((0, "09:00"), (0, "18:00"), (1, "09:00"), (1, "13:00"), (1, "14:00"), (1, "18:00"))
        self.rule.mode = "first_last"
        self.give((0, "18:30"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:30"), ("1 09:00", "1 13:00"), ("1 14:00", "1 18:00")])
        self.env["punch.again"].create({"date_from": self.monday, "date_to": self.monday + timedelta(days=1)}).action_pair()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:30"), ("1 09:00", "1 18:00")])

    def test_arriving_one_by_one_gives_the_same(self):
        punches = [(0, "09:00"), (0, "13:00"), (0, "13:40"), (0, "18:00"), (1, "22:00"), (2, "06:00"), (2, "22:10"), (3, "05:50"), (4, "09:00")]
        for mode in ("every", "first_last"):
            self.rule.mode = mode
            self.give(*punches)
            together = self.seen(mark=True)
            self.Attendance.with_context(punch_engine=True).search([("employee_id", "=", self.asha.id)]).unlink()
            self.Log.search([]).unlink()
            for punch in random.Random(3).sample(punches, len(punches)):
                self.give(punch)
            self.assertEqual(self.seen(mark=True), together)
            self.Attendance.with_context(punch_engine=True).search([("employee_id", "=", self.asha.id)]).unlink()
            self.Log.search([]).unlink()

    def test_two_devices(self):
        entry = self.env["punch.device"].create({"name": "Entry", "serial": "SIM0002", "direction": "in", "tz": "Asia/Kolkata"})
        exit_ = self.env["punch.device"].create({"name": "Exit", "serial": "SIM0003", "direction": "out", "tz": "Asia/Dubai"})
        self.rule.mode = "direction"
        self.give((0, "09:00"), device=entry)
        self.give((0, "16:30"), device=exit_)  # Dubai is one and a half hours behind India
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])

    def test_changed_by_hand_stays(self):
        self.give((0, "09:00"), (0, "18:00"))
        attendance = self.Attendance.search([("employee_id", "=", self.asha.id)], limit=1)
        attendance.check_out = attendance.check_out - timedelta(hours=1)
        self.assertTrue(attendance.punch_kept)
        self.give((0, "17:30"), (1, "09:00"), (1, "18:00"))
        self.env["punch.again"].create({"date_from": self.monday, "date_to": self.monday + timedelta(days=5)}).action_pair()
        self.assertIn(("0 09:00", "0 17:00"), self.seen())
        self.assertIn(("1 09:00", "1 18:00"), self.seen())
        attendance.action_punch_restore()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00"), ("1 09:00", "1 18:00")])

    def test_deleted_does_not_come_back(self):
        self.give((0, "09:00"), (0, "18:00"))
        self.Attendance.search([("employee_id", "=", self.asha.id)]).unlink()
        self.give((1, "09:00"), (1, "18:00"))
        self.assertEqual(self.seen(), [("1 09:00", "1 18:00")])
        self.Log.search([("state", "=", "ignored")]).action_restore()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00"), ("1 09:00", "1 18:00")])

    def test_attendance_made_in_odoo(self):
        self.Attendance.create({"employee_id": self.asha.id, "check_in": self.at(0, "03:30")})
        self.give((0, "18:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        self.give((0, "12:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        self.assertEqual(self.Log.search([("punch_local", "=", self.at(0, "12:00"))]).state, "covered")
        self.give((0, "19:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 19:00")])
        attendance = self.Attendance.search([("employee_id", "=", self.asha.id)], order="check_in", limit=1)
        attendance.check_out = self.at(0, "12:00")
        self.give((0, "20:00"))
        self.assertIn(("0 09:00", "0 17:30"), self.seen(), "corrected by a person")

    def test_hours_count_once_after_a_late_punch(self):
        self.give((0, "08:00"), (0, "20:00"))
        self.give((0, "21:00"))
        rows = self.Attendance.search([("employee_id", "=", self.asha.id)])
        self.assertEqual(sum((a.check_out - a.check_in).total_seconds() for a in rows) / 3600, 13)
        self.Log.search([("punch_local", ">=", self.at(0, "20:00"))]).action_ignore()
        rows = self.Attendance.search([("employee_id", "=", self.asha.id)])
        self.assertEqual(sum((a.check_out - a.check_in).total_seconds() for a in rows), 0)

    def test_archived_rule(self):
        rule = self.env["punch.rule"].create({"name": "Ramadan", "mode": "every", "sequence": 1})
        rule.active = False
        self.give((0, "09:00"), (0, "13:00"), (0, "18:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])

    def test_approved_by_a_manager(self):
        company = self.env.company
        if "attendance_validation" in company._fields:
            company.attendance_validation, field, value = "manual_validation", "state", "validated"
        elif "attendance_overtime_validation" in company._fields:
            return  # there only overtime is approved
        else:
            return
        self.give((0, "09:00"), (0, "18:00"))
        self.Attendance.search([("employee_id", "=", self.asha.id)]).write({field: value})
        self.give((0, "17:00"), (0, "19:00"))
        self.assertIn(("0 09:00", "0 18:00"), self.seen())

    def test_times_of_the_device_while_still_in(self):
        now = self.env.cr.now().replace(microsecond=0)
        self.device._take([{"code": "12", "time": now + timedelta(hours=4, minutes=30), "status": "0", "verify": "1", "work_code": ""}])
        self.env["punch.run"]._go()
        attendance = self.Attendance.search([("employee_id", "=", self.asha.id)])
        attendance.check_in = now - timedelta(minutes=10)
        attendance.action_punch_restore()
        self.assertEqual((attendance.check_in, attendance.punch_kept), (now - timedelta(hours=1), False))

    def test_new_time_zone_and_corrected_attendance(self):
        self.give((0, "09:00"), (0, "18:00"))
        self.Attendance.search([("employee_id", "=", self.asha.id)]).check_out = self.at(0, "11:30")
        self.device.tz = "UTC"
        self.device.action_apply_tz()
        self.assertFalse(self.Log.search([("state", "=", "new")]), "nothing waits for ever")
        self.assertEqual(self.seen(), [("0 09:00", "0 17:00")])

    def test_closed_period(self):
        self.give((0, "09:00"), (0, "18:00"))
        self.rule.lock_date = self.monday
        self.give((0, "19:00"), (1, "09:00"), (1, "18:00"))
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00"), ("1 09:00", "1 18:00")])
        self.assertEqual(self.Log.search([("punch_local", "=", self.at(0, "19:00"))]).state, "closed")

    def test_set_aside(self):
        self.give((0, "07:00"), (0, "09:00"), (0, "18:00"))
        self.Log.search([("punch_local", "=", self.at(0, "07:00"))]).action_ignore()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])

    def test_unknown_then_matched(self):
        self.give((0, "09:00"), (0, "18:00"), code="77")
        line = self.env["punch.user"].search([("code", "=", "77")])
        self.assertEqual((len(line), line.employee_id.id), (1, False))
        self.assertEqual(set(self.Log.search([("user_code", "=", "77")]).mapped("state")), {"unknown"})
        line.employee_id = self.asha
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        # Wrong person: everything moves
        line.employee_id = self.ravi
        self.assertEqual((self.seen(), self.seen(self.ravi)), ([], [("0 09:00", "0 18:00")]))
        line.unlink()
        self.assertEqual(self.seen(self.ravi), [])

    def test_number_given_to_somebody_else(self):
        self.give((0, "09:00"), (0, "18:00"), (2, "09:00"), (2, "18:00"))
        self.env["punch.user"].create({"code": "12", "employee_id": self.ravi.id, "date_from": self.monday + timedelta(days=1)})
        self.assertEqual((self.seen(), self.seen(self.ravi)), ([("0 09:00", "0 18:00")], [("2 09:00", "2 18:00")]))

    def test_wrong_time_zone_corrected(self):
        self.device.tz = "UTC"
        self.give((0, "09:00"), (0, "18:00"))
        self.assertEqual(self.seen(), [("0 14:30", "0 23:30")])
        self.device.tz = "Asia/Kolkata"
        self.device.action_apply_tz()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])

    def test_departments(self):
        parent = self.env["hr.department"].create({"name": "Plant"})
        child = self.env["hr.department"].create({"name": "Packing", "parent_id": parent.id})
        own = self.env["punch.rule"].create({"name": "Plant", "mode": "every", "department_ids": [(4, parent.id)]})
        self.asha.department_id = child
        self.assertEqual(self.env["punch.rule"]._for_employee(self.asha), own)
        self.assertEqual(self.env["punch.rule"]._for_employee(self.ravi), self.rule)

    def test_absence_entry_is_replaced(self):
        if "technical" not in dict(self.Attendance._fields["in_mode"]._description_selection(self.env)):
            return
        midnight = self.at(0, "00:00") - timedelta(hours=5, minutes=30)
        absence = self.Attendance.create({"employee_id": self.asha.id, "check_in": midnight, "check_out": midnight + timedelta(seconds=1),
                                          "in_mode": "technical", "out_mode": "technical"})
        self.give((0, "09:00"), (0, "18:00"))
        self.assertFalse(absence.exists())

    def test_still_open_then_forgotten(self):
        now = self.env.cr.now().replace(microsecond=0)
        local = now + timedelta(hours=5, minutes=30)
        self.device._take([{"code": "12", "time": local - timedelta(hours=1), "status": "0", "verify": "1", "work_code": ""}])
        self.env["punch.run"]._go()
        attendance = self.Attendance.search([("employee_id", "=", self.asha.id)])
        self.assertTrue(attendance and not attendance.check_out and not attendance.punch_problem)
        self.rule.longest = 1
        attendance.punch_in_id.write({"punch_time": now - timedelta(hours=3)})
        attendance.with_context(punch_engine=True).write({"check_in": now - timedelta(hours=3), "punch_start": now - timedelta(hours=3)})
        self.env["punch.run"]._go()
        self.assertEqual((attendance.punch_problem, attendance.worked_hours), ("missing_out", 0))
