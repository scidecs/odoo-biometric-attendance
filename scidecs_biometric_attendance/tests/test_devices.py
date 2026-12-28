# -*- coding: utf-8 -*-
import base64
import struct
from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger

try:
    from odoo.tools import BinaryBytes  # Odoo 20
except ImportError:
    BinaryBytes = base64.b64encode

from ..device import local, push
from .common import PunchMixin
from .simulator import LocalDevice, framed


@tagged("post_install", "-at_install")
class TestDevices(PunchMixin, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_punches()

    # ------------------------------------------------------------------ read by Odoo
    def test_packet_from_the_public_description(self):
        self.assertEqual(local.checksum(bytes.fromhex("0b00f38d03005a4b4661636556657273696f6e00")), 0x175A)
        self.assertEqual(local.packet(2000, 0x8DF3, 10, b"\x09").hex(), "5050827d09000000d007296af38d0a0009")
        self.assertEqual(framed(2000, 0x8DF3, 10, b"\x09"), local.packet(2000, 0x8DF3, 10, b"\x09"))
        for moment in (datetime(2026, 12, 31, 23, 59, 59), datetime(2028, 2, 29, 0, 0, 0)):
            self.assertEqual(local.decode_time(local.encode_time(moment)), moment)

    def reader(self, port):
        return self.env["punch.device"].create({"name": "Gate", "route": "local", "host": "127.0.0.1", "port": port, "tz": "Asia/Kolkata"})

    def test_read_small_and_large(self):
        clock = fields.Datetime.now() + timedelta(hours=5, minutes=30)
        small = [("12", self.at(0, "09:00"), 0, 1), ("12", self.at(0, "18:00"), 1, 15)]
        with LocalDevice(punches=small, clock=clock) as pretend:
            device = self.reader(pretend.server_address[1])
            device.action_read()
            self.assertFalse(pretend.locked, "the device is released")
            self.assertFalse({14, 15, 4, 8, 18} & set(pretend.commands), "nothing is changed on the device")
            self.assertEqual((device.health, device.punch_count, device.clock_note), ("ok", 2, False))
            self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
            pretend.punches = [("%s" % (i % 50 + 100), self.at(0, "00:00") + timedelta(minutes=i), 0, 1) for i in range(4000)]
            self.assertEqual(device._read_device(), (4000, False))
            self.assertEqual(device._read_device(), (0, False))

    def test_read_problems(self):
        rows = [("12", self.at(0, "09:00") + timedelta(minutes=i), 0, 1) for i in range(100)]
        # "Closed the connection" or "broke off", as the network happens to report it
        for more, words in (({"key": True}, "communication key"), ({"cut": True}, "connection"), ({"record": 16}, "doesn't know")):
            with LocalDevice(punches=rows, **more) as pretend:
                device = self.reader(pretend.server_address[1])
                new, error = device._read_device()
                self.assertEqual(new, 0)
                self.assertIn(words, error)
                self.assertEqual(device.health, "problem")
        # Nobody there
        new, error = device._read_device()
        self.assertIn("No answer", error)

    def test_wrong_clock_is_told(self):
        with LocalDevice(clock=datetime(2020, 1, 1)) as pretend:
            device = self.reader(pretend.server_address[1])
            device._read_device()
            self.assertIn("2020-01-01", device.clock_note)

    # ------------------------------------------------------------------ messages
    def test_lines(self):
        rows, bad = push.punches("12\t2026-03-02 09:00:00\t0\t1\t0\t0\r\n\nrubbish\n12\t2026-13-02 09:00:00\t0\n \t2026-03-02 09:00:00")
        self.assertEqual([(r["code"], r["status"], r["verify"]) for r in rows], [("12", "0", "1")])
        self.assertEqual(len(bad), 3)

    def test_only_names_are_read(self):
        text = "USER PIN=12\tName=Asha V\tPri=0\tPasswd=4321\tCard=998877\nFP PIN=12\tFID=1\tTMP=SECRET\nBIOPHOTO PIN=12\tContent=SECRET"
        self.assertEqual(push.users(text), {"12": "Asha V"})
        self.device._take_names(push.users(text))
        self.assertEqual(self.number.name, "Asha V")
        self.assertFalse([f for m in ("punch.user", "punch.log", "punch.device") for f in self.env[m]._fields
                          if any(w in f for w in ("template", "finger", "face", "photo", "password", "card"))])

    def test_options_ask_for_no_pictures_or_templates(self):
        text = push.options("SIM0001", "15")
        self.assertIn("ATTLOGStamp=15\n", text)
        flags = text.split("TransFlag=")[1].split("\n")[0]
        self.assertEqual([i for i, c in enumerate(flags, 1) if c == "1"], [1, 5, 7, 11])
        self.assertNotIn("TimeZone", text)
        self.assertIn("ATTLOGStamp=0\n", push.options("SIM0001", "1\nEvil=1"))

    # ------------------------------------------------------------------ file
    def load(self, data, **more):
        if isinstance(data, str):
            data = data.encode()
        return self.env["punch.import"].create(dict({"device_id": self.device.id, "data": BinaryBytes(data), "filename": "1_attlog.dat"}, **more))

    def test_file(self):
        day = self.monday
        text = "       12\t%s 09:00:00\t1\t0\t1\t0\r\n       12\t%s 18:00:00\t1\t1\t1\t0\r\n" % (day, day)
        wizard = self.load(text)
        self.assertIn("2 punches of 1", wizard.found)
        wizard.action_import()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        self.load(text).action_import()
        self.assertEqual(self.device.punch_count, 2)
        self.assertFalse(any(self.Log.search([]).mapped("status")))
        rows, _bad = self.load(text, key_column="4")._rows(text)
        self.assertEqual([r["status"] for r in rows], ["0", "1"])

    def test_csv_forms(self):
        day = self.monday
        rows, bad = self.load("x", date_form="dmy")._rows('User,Date,Time\n"12",%s,09:05\n12,%s 6:10 PM\n' % (day.strftime("%d/%m/%Y"), day.strftime("%d-%m-%Y")))
        self.assertEqual([r["time"] for r in rows], [self.at(0, "09:05"), self.at(0, "18:10")])
        self.assertEqual(len(bad), 1)
        self.assertIn("No punches", self.load(b"\x00\x01\xff\xfe\x99" * 40).found)
        with self.assertRaises(UserError):
            self.load(b"\x00\x01\xff\xfe\x99" * 40).action_import()

    # ------------------------------------------------------------------ care
    def test_future_is_held(self):
        soon = fields.Datetime.now() + timedelta(hours=5, minutes=30) + timedelta(hours=5)
        self.device._take([{"code": "12", "time": soon.replace(microsecond=0), "status": "0", "verify": "1", "work_code": ""}])
        self.env["punch.run"]._go()
        self.assertEqual((self.Log.search([]).state, self.seen()), ("held", []))
        self.assertTrue(self.device.clock_note)
        self.device.tz = "Asia/Tokyo"
        self.device.action_apply_tz()
        self.assertEqual(self.Log.search([]).state, "held")

    def test_quiet_device(self):
        self.device.write({"last_seen": fields.Datetime.now() - timedelta(hours=9), "responsible_id": self.env.user.id})
        self.env["punch.device"]._cron_watch()
        self.env["punch.device"]._cron_watch()
        self.assertEqual((len(self.device.activity_ids), self.device.health), (1, "quiet"))
        self.device._touch()
        self.assertEqual((len(self.device.activity_ids), self.device.health), (0, "ok"))

    def test_problem_with_one_person_does_not_stop_others(self):
        self.env["punch.user"].create({"code": "13", "employee_id": self.ravi.id})
        # Open for more than a shift, entered by hand: Odoo refuses a second open attendance
        now = fields.Datetime.now()
        self.Attendance.create({"employee_id": self.asha.id, "check_in": now - timedelta(days=3)})
        moment = now + timedelta(hours=5, minutes=20)
        self.device._take([{"code": c, "time": moment.replace(microsecond=0), "status": "0", "verify": "1", "work_code": ""} for c in ("12", "13")])
        self.env["punch.run"]._go()
        punch = self.Log.search([("user_code", "=", "12")])
        self.assertEqual((punch.state, bool(punch.note)), ("error", True))
        self.assertEqual(len(self.seen(self.ravi)), 1)

    def test_suggest(self):
        self.ravi.barcode = "0421"
        self.device._take_names({"0421": "", "55": "ravi nair", "56": "%"})
        self.env["punch.user"].action_suggest()
        found = {u.code: u.employee_id for u in self.env["punch.user"].search([])}
        self.assertEqual((found["0421"], found["55"], bool(found["56"])), (self.ravi, self.ravi, False))

    def test_checks(self):
        for values in ({"serial": "a b c d"}, {"serial": False}, {"allowed_ips": "10.0.0.300"}, {"route": "local"}, {"day_limit": 0}, {"zone_value": "8\nX=1"}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.device.write(values)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env["punch.user"].create({"code": "12"})
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception), self.cr.savepoint():
            self.env["punch.device"].create({"name": "Twin", "serial": "SIM0001"})

    # ------------------------------------------------------------------ rights
    def test_rights(self):
        self.give((0, "09:00"), (0, "18:00"), code="77")
        user, manager, other = self.person("punch_user"), self.person("punch_boss", "group_punch_manager"), self.person("punch_none", "")
        line, punch = self.env["punch.user"].search([("code", "=", "77")]), self.Log.search([("user_code", "=", "77")])[:1]
        # The user matches numbers and sets punches aside, no more
        line.with_user(user).employee_id = self.ravi
        self.assertEqual(self.seen(self.ravi), [("0 09:00", "0 18:00")])
        punch.with_user(user).action_ignore()
        self.assertEqual(punch.state, "ignored")
        for action in (lambda: self.device.with_user(user).write({"name": "x"}), lambda: self.device.with_user(user).action_ask_all(),
                       lambda: self.device.with_user(user).action_apply_tz(), lambda: self.device.with_user(user).action_read(),
                       lambda: self.env["punch.device"].with_user(user).action_listen(), lambda: self.rule.with_user(user).write({"repeat": 9}),
                       lambda: self.env["punch.again"].with_user(user).create({}), lambda: line.with_user(user).unlink()):
            with self.assertRaises(UserError), self.cr.savepoint():
                action()
        # Nobody writes or deletes punches
        for action in (lambda: punch.with_user(manager).write({"punch_time": self.at(0, "01:00")}), lambda: punch.with_user(manager).unlink(),
                       lambda: self.Log.with_user(manager).create({"device_id": self.device.id, "company_id": self.env.company.id, "source": "push"}),
                       lambda: self.env["punch.command"].with_user(manager).create({"device_id": self.device.id, "text": "REBOOT"})):
            with self.assertRaises(UserError), self.cr.savepoint():
                action()
        # Somebody without a role sees nothing
        for model in ("punch.device", "punch.log", "punch.user", "punch.rule", "punch.command"):
            with self.assertRaises(AccessError):
                self.env[model].with_user(other).search([])
        for action in (lambda: punch.with_user(other).action_ignore(), lambda: self.Log.with_user(other).action_process()):
            with self.assertRaises(UserError), self.cr.savepoint():
                action()

    def test_manager_uses_the_buttons(self):
        manager = self.person("punch_boss2", "group_punch_manager")
        self.device.with_user(manager).action_ask_all()
        self.assertEqual(self.device.command_ids.mapped("state"), ["queued"])
        with LocalDevice(punches=[("12", self.at(0, "09:00"), 0, 1), ("12", self.at(0, "18:00"), 0, 1)]) as pretend:
            self.reader(pretend.server_address[1]).with_user(manager).action_read()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        self.device.with_user(manager).action_apply_tz()
        day = "12\t%s 09:00:00\n" % (self.monday + timedelta(days=1))
        self.env["punch.import"].with_user(manager).create({"device_id": self.device.id, "data": BinaryBytes(day.encode())}).action_import()
        self.assertEqual(self.device.punch_count, 1)
        self.env["punch.again"].with_user(manager).create({"date_from": self.monday, "date_to": self.monday}).action_pair()

    def test_archived_device(self):
        self.device.active = False
        again = self.env["punch.device"].create({"name": "Again", "serial": "SIM0001"})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.device.active = True
        self.assertEqual(self.env["punch.device"]._by_serial("SIM0001"), again)

    def test_bad_address_does_not_stop_the_others(self):
        self.env["punch.device"].create({"name": "A typing error", "route": "local", "host": "192.168..5", "tz": "Asia/Kolkata"})
        with LocalDevice(punches=[("12", self.at(0, "09:00"), 0, 1)]) as pretend:
            device = self.reader(pretend.server_address[1])
            self.env["punch.device"]._cron_read()
        self.assertEqual(device.punch_count, 1)

    def test_damaged_record(self):
        good = LocalDevice(punches=[("12", self.at(0, "09:00") + timedelta(minutes=i), 0, 1) for i in range(30)])
        data = good.data()
        good.server_close()
        rows, bad = local.records(struct.pack("<I", 1240) + data[4:] + b"\0" * 40)
        self.assertEqual((len(rows), len(bad)), (30, 1))
        with self.assertRaises(local.DeviceError):
            local.records(struct.pack("<I", 80) + b"\0" * 80)

    def test_clock_of_2000(self):
        self.device._take([{"code": "12", "time": datetime(2000, 1, 1, 0, 5), "status": "0", "verify": "1", "work_code": ""}])
        self.assertEqual(self.Log.search([]).state, "held")
        self.assertTrue(self.device.clock_note)

    def test_two_companies(self):
        company = self.env["res.company"].create({"name": "Second Company"})
        device = self.env["punch.device"].create({"name": "There", "serial": "SIM0009", "company_id": company.id, "tz": "Asia/Kolkata"})
        there = self.env["hr.employee"].create({"name": "Meera Das", "company_id": company.id, "tz": "Asia/Kolkata"})
        self.give((0, "09:00"), (0, "18:00"), device=device)
        self.assertEqual(self.seen(), [], "number 12 of the other company is somebody else")
        line = self.env["punch.user"].search([("company_id", "=", company.id)])
        with self.assertRaises(Exception), self.cr.savepoint():
            line.employee_id = self.asha
        line.employee_id = there
        self.assertEqual(self.seen(there), [("0 09:00", "0 18:00")])
        manager = self.person("punch_here", "group_punch_manager")
        for model in ("punch.device", "punch.log", "punch.user"):
            self.assertFalse(self.env[model].with_user(manager).search([("company_id", "=", company.id)]))
        punches = self.Log.search([("company_id", "=", company.id)])
        with self.assertRaises(UserError), self.cr.savepoint():
            punches.with_user(manager).action_ignore()

    def test_empty(self):
        self.env["punch.run"]._go()
        for job in ("_cron_read", "_cron_watch", "_cron_night"):
            getattr(self.env["punch.device"], job)()
        self.assertEqual(self.env["punch.usage"]._stats()["punches"], 0)
