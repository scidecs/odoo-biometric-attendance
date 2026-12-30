# -*- coding: utf-8 -*-
"""The addresses an attendance device calls by itself (ADMS / push).

These calls carry no sign-in, only the serial number. So: only registered devices are heard, only from the addresses and
over the connection their settings allow, with a limit on size and speed. Nothing can be read from Odoo here, and no
employee data is ever sent to a device.
"""
import logging
import time
from collections import OrderedDict

from odoo import SUPERUSER_ID, http
from odoo.http import request

from ..device import push
from ..models.punch_device import MAX_BAD

_logger = logging.getLogger(__name__)
MAX_BYTES = 4 * 1024 * 1024
MAX_LINES = 50000
PER_MINUTE, STRANGER_PER_MINUTE = 240, 20
# The ZKT and the eSSL app share the addresses. Odoo opens one of the two controllers, which then looks in both.
DEVICES = ("punch.device", "essl.device")
_calls = OrderedDict()  # in the memory of this worker


def too_fast(key, limit):
    minute = int(time.monotonic() // 60)
    then, count = _calls.pop(key, (minute, 0))
    count = count + 1 if then == minute else 1
    _calls[key] = (minute, count)
    while len(_calls) > 2000:
        _calls.popitem(last=False)
    return count > limit


class PunchReceiver(http.Controller):

    def _say(self, text, status=200):
        return request.make_response(text, headers=[("Content-Type", "text/plain; charset=utf-8"), ("Cache-Control", "no-store")], status=status)

    def _open(self):
        """(device, None) or (None, refusal)"""
        web = request.httprequest
        serial = push.serial(web.args.get("SN"))
        if not serial:
            return None, self._say("ERROR", 400)
        db, address = request.env.cr.dbname, web.remote_addr
        apps = [request.env[name].with_user(SUPERUSER_ID) for name in DEVICES if name in request.env]
        device = next((found for found in (devices._by_serial(serial) for devices in apps) if found), None)
        known = device and device.state == "active" and device.route == "push" and device._address_ok(address) and (
            not device.https_only or web.scheme == "https")
        # Count strangers by address, so that they can't use up the limit of a real device
        if too_fast((db, serial, address) if known else (db, address), PER_MINUTE if known else STRANGER_PER_MINUTE):
            return None, self._say("ERROR", 429)
        if not known:
            if not device:
                for devices in apps:
                    devices._note_unknown(serial)
            return None, self._say("ERROR", 403)
        return device.with_company(device.company_id), None

    def _commands(self, device):
        return request.env[device._name.replace("device", "command")].with_user(SUPERUSER_ID)

    def _body(self):
        """The text of the message, or None if it is too large."""
        web = request.httprequest
        if (web.content_length or 0) > MAX_BYTES:
            return None
        if web.form:
            # Sent as a form: Odoo has read it already
            return "&".join(key + ("=" + value if value else "") for key, value in web.form.items(multi=True))
        data = web.get_data()  # kept by the request, so it is still there if Odoo has to start again
        if len(data) > MAX_BYTES:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1252", "replace")

    @http.route("/iclock/cdata", type="http", auth="public", methods=["GET", "POST"], csrf=False, save_session=False, max_content_length=MAX_BYTES)
    def cdata(self, **kw):
        device, refusal = self._open()
        if refusal:
            return refusal
        web = request.httprequest
        device._touch()
        if web.method != "POST":
            return self._say(push.options(device.serial, device.stamp, device.zone_value))
        table = (web.args.get("table") or "").upper()
        if table not in ("ATTLOG", "OPERLOG", "USERINFO"):
            return self._say("OK")  # pictures, templates and the like: not read
        text = self._body()
        if text is None:
            return self._say("ERROR", 413)
        if table != "ATTLOG":
            device._take_names(push.users(text))
            return self._say("OK")
        rows, bad = push.punches(text)
        if len(rows) + len(bad) > MAX_LINES:
            return self._say("ERROR", 413)
        if not device._room(len(rows)):
            _logger.warning("Attendance device %s sent more punches than allowed for one day", device.id)
            return self._say("ERROR", 503)
        if bad and not rows and len(bad) > MAX_BAD:
            # Another form than expected: say no, so that the device keeps its punches
            device._take([], bad)
            return self._say("ERROR", 503)
        device._take(rows, bad, "push", web.args.get("Stamp") or "")
        return self._say("OK: %s" % (len(rows) + len(bad)))

    @http.route("/iclock/getrequest", type="http", auth="public", methods=["GET"], csrf=False, save_session=False, max_content_length=MAX_BYTES)
    def getrequest(self, **kw):
        device, refusal = self._open()
        if refusal:
            return refusal
        device._touch()
        return self._say(self._commands(device)._next_for(device) or "OK")

    @http.route("/iclock/devicecmd", type="http", auth="public", methods=["POST"], csrf=False, save_session=False, max_content_length=MAX_BYTES)
    def devicecmd(self, **kw):
        device, refusal = self._open()
        if refusal:
            return refusal
        text = self._body()
        if text is None:
            return self._say("ERROR", 413)
        self._commands(device)._answered(device, push.answers(text))
        return self._say("OK")

    @http.route("/iclock/ping", type="http", auth="public", methods=["GET"], csrf=False, save_session=False, max_content_length=MAX_BYTES)
    def ping(self, **kw):
        """Without a serial number: shows that the address leads to this app."""
        if not request.httprequest.args.get("SN"):
            return self._say("OK")
        device, refusal = self._open()
        if refusal:
            return refusal
        device._touch()
        return self._say("OK")

    @http.route(["/iclock/fdata", "/iclock/registry", "/iclock/push"], type="http", auth="public", methods=["GET", "POST"], csrf=False,
                save_session=False, max_content_length=MAX_BYTES)
    def other(self, **kw):
        """Pictures and first questions of some models: answered, not read."""
        _device, refusal = self._open()
        return refusal or self._say("OK")
