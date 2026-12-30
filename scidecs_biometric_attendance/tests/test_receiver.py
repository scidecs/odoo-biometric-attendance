# -*- coding: utf-8 -*-
"""The open addresses, called over HTTP by the pretend device."""
import sys
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from ..controllers import main
from ..models.punch_device import LISTEN
from ..models.scidecs_usage import set_config_param
from .common import PunchMixin
from .simulator import PushDevice, line

APPS = ("scidecs_biometric" + "_attendance", "scidecs_essl_attendance")


def served():
    """With the sister app installed too, either of the two controllers may answer."""
    return [sys.modules[m] for m in ("odoo.addons.%s.controllers.main" % app for app in APPS) if m in sys.modules]


@contextmanager
def limit(name, value):
    with ExitStack() as stack:
        for module in served():
            stack.enter_context(patch.object(module, name, value))
        yield


@tagged("post_install", "-at_install")
class TestReceiver(PunchMixin, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_punches()

    def setUp(self):
        super().setUp()
        for module in served():
            module._calls.clear()
        self.pretend = PushDevice("SIM0001", self.call)

    def call(self, method, path, body, kind="text/plain"):
        if method == "GET":
            answer = self.url_open(path)
        else:
            answer = self.url_open(path, data=body.encode() if isinstance(body, str) else body, headers={"Content-Type": kind})
        self.env.invalidate_all()
        return answer.status_code, answer.text

    def test_whole_talk(self):
        status, options = self.pretend.start()
        self.assertEqual((status, options["ATTLOGStamp"], options["Realtime"]), (200, "0", "1"))
        for punch in ("09:00", "13:00", "18:00"):
            self.pretend.punch(12, self.at(0, punch))
        self.assertEqual(self.pretend.send(), (200, "OK: 3"))
        self.env["punch.run"]._go()
        self.assertEqual(self.seen(), [("0 09:00", "0 18:00")])
        self.assertEqual((self.device.stamp, self.device.health), ("3", "ok"))
        self.assertEqual(self.pretend.start()[1]["ATTLOGStamp"], "3")
        self.assertEqual(self.pretend.poll(), (200, "OK"))

    def test_gap_heals_itself(self):
        self.pretend.start()
        here = fields.Datetime.now() + timedelta(hours=5, minutes=30)
        self.pretend.punch(12, here - timedelta(days=2))
        self.pretend.confirmed = 1  # the device believes it was delivered
        self.env["punch.device"]._cron_night()
        self.assertIn("DATA QUERY ATTLOG StartTime=", self.pretend.poll()[1])
        self.assertEqual(self.device.punch_count, 1)
        self.assertEqual(self.device.command_ids.mapped("state"), ["done"])
        self.assertEqual(self.pretend.poll()[1], "OK")

    def test_strangers(self):
        for path in ("/iclock/cdata?SN=NOBODY1&options=all", "/iclock/getrequest?SN=NOBODY1"):
            self.assertEqual(self.call("GET", path, None)[0], 403)
        self.assertEqual(self.call("GET", "/iclock/cdata", None)[0], 400)
        self.assertEqual(self.call("POST", "/iclock/cdata?SN=NOBODY1&table=ATTLOG", line(12, self.at(0, "09:00")))[0], 403)
        self.assertFalse(self.Log.search([]))
        self.assertFalse(self.env["punch.device"].search([("serial", "=", "NOBODY1")]))
        self.assertEqual(self.call("GET", "/iclock/ping", None), (200, "OK"))

    def test_listening(self):
        self.env["punch.device"].action_listen()
        new = PushDevice("NEW0001", self.call)
        self.assertEqual(new.start()[0], 403, "not before somebody has accepted it")
        device = self.env["punch.device"].search([("serial", "=", "NEW0001")])
        self.assertEqual(device.state, "waiting")
        new.punch(12, self.at(0, "09:00"))
        self.assertEqual(new.send()[0], 403)
        device.action_accept()
        self.assertEqual(new.start()[0], 200)
        self.assertEqual(new.send(), (200, "OK: 1"), "the device kept its punch")
        set_config_param(self.env, LISTEN, "2020-01-01 00:00:00|%s" % self.env.company.id)
        self.assertEqual(PushDevice("NEW0002", self.call).start()[0], 403)
        self.assertFalse(self.env["punch.device"].search([("serial", "=", "NEW0002")]))

    def test_refused_by_settings(self):
        self.device.allowed_ips = "203.0.113.0/24"
        self.assertEqual(self.pretend.start()[0], 403)
        self.device.allowed_ips = "203.0.113.0/24, 127.0.0.1"
        self.assertEqual(self.pretend.start()[0], 200)
        self.device.https_only = True
        self.assertEqual(self.pretend.start()[0], 403)
        self.device.write({"https_only": False, "active": False})
        self.assertEqual(self.pretend.start()[0], 403)

    def test_limits(self):
        self.device.day_limit = 2
        for punch in ("09:00", "13:00", "18:00"):
            self.pretend.punch(12, self.at(0, punch))
        self.assertEqual(self.pretend.send()[0], 503)
        self.assertEqual((self.pretend.confirmed, self.device.punch_count), (0, 0), "nothing is lost")
        self.device.day_limit = 100
        self.assertEqual(self.pretend.send()[0], 200)
        with limit("MAX_BYTES", 50):
            self.assertEqual(self.call("POST", "/iclock/cdata?SN=SIM0001&table=ATTLOG", "x" * 60)[0], 413)
        with limit("PER_MINUTE", 3):
            self.assertEqual({self.pretend.poll()[0] for _i in range(8)} & {429}, {429})
        self.assertEqual({self.call("GET", "/iclock/ping?SN=NOBODY%s" % i, None)[0] for i in range(45)}, {403, 429})
        self.assertEqual(self.pretend.poll()[0], 200 if main.PER_MINUTE > 20 else 429, "strangers don't use up the limit of the device")

    def test_odd_messages(self):
        moment = self.at(0, "09:00")
        # As a form, which Odoo reads before the app does
        kind = "application/x-www-form-urlencoded"
        self.assertEqual(self.call("POST", "/iclock/cdata?SN=SIM0001&table=ATTLOG", line(12, moment) + "\n" + line(13, moment), kind)[1], "OK: 2")
        self.assertEqual(self.device.punch_count, 2)
        # Unreadable lines are kept, and the device is not asked for them for ever
        self.assertEqual(self.call("POST", "/iclock/cdata?SN=SIM0001&table=ATTLOG", b"\xff\xfe<b>x</b>\n" * 3)[0], 200)
        self.assertEqual(self.Log.search_count([("state", "=", "unread")]), 1)
        # Another form than expected: the device keeps its punches
        self.assertEqual(self.call("POST", "/iclock/cdata?SN=SIM0001&table=ATTLOG&Stamp=77", "\n".join("12;%s" % i for i in range(300)))[0], 503)
        self.assertTrue(self.device.last_error and self.device.stamp != "77")
        # Templates and pictures: confirmed, not kept
        for table in ("OPERLOG", "BIODATA", "ATTPHOTO"):
            self.assertEqual(self.call("POST", "/iclock/cdata?SN=SIM0001&table=" + table, "FP PIN=12\tTMP=SECRET\n"), (200, "OK"))
        self.assertEqual(self.call("POST", "/iclock/fdata?SN=SIM0001", "SECRET")[0], 200)
        self.assertFalse(self.Log.search([("note", "ilike", "SECRET")]))
        # Answers to questions of another device change nothing
        other = self.env["punch.device"].create({"name": "Other", "serial": "SIM0002"})
        question = other._ask(moment, moment)
        question.state = "sent"
        self.call("POST", "/iclock/devicecmd?SN=SIM0001", "ID=%s&Return=0&CMD=DATA" % question.id)
        self.assertEqual(question.state, "sent")
