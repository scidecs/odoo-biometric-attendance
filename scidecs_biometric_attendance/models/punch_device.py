# -*- coding: utf-8 -*-
import ipaddress
import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..device import local, push
from .compat import check_write
from .scidecs_usage import config_param, set_config_param

LISTEN = "scidecs_biometric_attendance.listen"
MAX_WAITING = 20
MAX_BAD = 200
AHEAD = timedelta(minutes=10)
OLDEST = datetime(2010, 1, 1)  # a device without battery starts again in 2000
MAX_OPEN_NUMBERS = 10000
_logger = logging.getLogger(__name__)


def to_utc(moment, zone):
    return moment.replace(tzinfo=ZoneInfo(zone or "UTC")).astimezone(timezone.utc).replace(tzinfo=None)


def to_local(moment, zone):
    return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone or "UTC")).replace(tzinfo=None)


def networks(text):
    return [ipaddress.ip_network(part, strict=False) for part in re.split(r"[\s,;]+", text or "") if part]


class PunchDevice(models.Model):
    _name = "punch.device"
    _description = "Attendance Device"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "state desc, name, id"

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, tracking=True)
    route = fields.Selection([
        ("push", "Device sends to Odoo"),
        ("local", "Odoo reads the device"),
        ("file", "File import only"),
    ], string="Connection", required=True, default="push", tracking=True)
    state = fields.Selection([("active", "In use"), ("waiting", "Waiting for you")], string="Status", required=True, default="active",
                             readonly=True, tracking=True)
    serial = fields.Char("Serial Number", copy=False, tracking=True, help="As shown on the device under System Information.")
    tz = fields.Selection("_tz_list", string="Time Zone", required=True, tracking=True,
                          default=lambda self: self.env.company.partner_id.tz or self.env.user.tz or "UTC",
                          help="The time zone the clock of the device is set to.")
    direction = fields.Selection([
        ("any", "Entry and exit"), ("in", "Entry only"), ("out", "Exit only"), ("key", "In/Out key on the device"),
    ], string="Used For", required=True, default="any",
        help="Counts only for pairing rules of the kind Entry and Exit.")
    own_numbers = fields.Boolean("Own User Numbers", help="Tick this if number 12 on this device is another person than number 12 on your other devices.")
    responsible_id = fields.Many2one("res.users", string="Tell", default=lambda self: self.env.user,
                                     help="Gets a to-do when the device goes quiet.")
    quiet_hours = fields.Integer("After Hours Without Contact", default=4, help="0 switches the warning off.")
    quiet = fields.Boolean(readonly=True, copy=False)

    # sends to Odoo
    allowed_ips = fields.Char("Allowed Addresses", tracking=True,
                              help="Internet addresses the device may send from, for example 203.0.113.7 or 10.0.0.0/24. Empty: any address.")
    https_only = fields.Boolean("Encrypted Connection Only", tracking=True, help="Refuse the device if it doesn't use HTTPS.")
    zone_value = fields.Char("Time Zone Sent to Device", help="Empty: Odoo doesn't send one, and the device keeps its own. Only fill it in if the manual "
                             "of your device says how, for example 8 for UTC+8.")
    nightly = fields.Boolean("Ask Again Every Night", default=True, help="Ask the device for the punches of the last seven days, so that a gap closes by itself.")
    day_limit = fields.Integer("Punches a Day at Most", default=100000, help="More than this in one day are refused. The device keeps them and sends them later.")
    day_date = fields.Date(readonly=True, copy=False)
    day_count = fields.Integer(readonly=True, copy=False)
    stamp = fields.Char(readonly=True, copy=False)
    server_url = fields.Char("Server Address", compute="_compute_server")
    server_port = fields.Char("Server Port", compute="_compute_server")

    # read by Odoo
    host = fields.Char("IP Address", tracking=True)
    port = fields.Integer(default=4370)

    last_seen = fields.Datetime("Last Contact", readonly=True, copy=False)
    last_punch = fields.Datetime("Last Punch", compute="_compute_counts")
    last_error = fields.Char("Problem", readonly=True, copy=False)
    clock_note = fields.Char("Clock", readonly=True, copy=False)
    punch_count = fields.Integer("Punches", compute="_compute_counts")
    today_count = fields.Integer("Today", compute="_compute_counts")
    pending_count = fields.Integer("To Check", compute="_compute_counts")
    health = fields.Selection([
        ("new", "No contact yet"), ("ok", "In contact"), ("quiet", "No contact"), ("problem", "Problem"), ("file", "File import"), ("waiting", "Waiting for you"),
    ], compute="_compute_health")
    command_ids = fields.One2many("punch.command", "device_id", string="Questions to the Device")

    def init(self):
        super().init()
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS punch_device_serial_unique ON punch_device (serial) WHERE active")

    @api.model
    def _check_twin(self, serial, but=()):
        if serial and self.sudo().search_count([("serial", "=", serial), ("id", "not in", list(but))]):
            raise ValidationError(self.env._("A device with serial number %s already exists.", serial))

    # ------------------------------------------------------------------ fields
    @api.model
    def _tz_list(self):
        return self.env["res.partner"]._fields["tz"]._description_selection(self.env)

    def _compute_server(self):
        base = self.env["punch.device"].get_base_url()
        found = re.match(r"^(https?)://([^/:]+)(?::(\d+))?", base or "")
        for device in self:
            device.server_url = found.group(2) if found else False
            device.server_port = (found.group(3) or ("443" if found.group(1) == "https" else "80")) if found else False

    def _compute_counts(self):
        self.env.cr.execute("""
            SELECT device_id, count(*), max(punch_time) FILTER (WHERE state != 'held'),
                   count(*) FILTER (WHERE punch_time >= %s AND state != 'held'),
                   count(*) FILTER (WHERE state IN ('new', 'unknown', 'held', 'unread', 'error'))
              FROM punch_log WHERE device_id = ANY(%s) GROUP BY device_id""",
                            (to_utc(to_local(fields.Datetime.now(), self.env.user.tz).replace(hour=0, minute=0, second=0), self.env.user.tz), self.ids or [0]))
        found = {row[0]: row[1:] for row in self.env.cr.fetchall()}
        for device in self:
            device.punch_count, device.last_punch, device.today_count, device.pending_count = found.get(device.id, (0, False, 0, 0))

    @api.depends("route", "state", "last_seen", "last_error", "quiet", "quiet_hours", "clock_note")
    def _compute_health(self):
        now = fields.Datetime.now()
        for device in self:
            if device.state == "waiting":
                device.health = "waiting"
            elif device.route == "file":
                device.health = "file"
            elif device.last_error or device.clock_note:
                device.health = "problem"
            elif not device.last_seen:
                device.health = "new"
            else:
                late = device.quiet or now - device.last_seen > timedelta(hours=device.quiet_hours or 24)
                device.health = "quiet" if late else "ok"

    # ------------------------------------------------------------------ checks
    @api.constrains("serial", "route")
    def _check_serial(self):
        for device in self:
            if device.route == "push" and not device.serial:
                raise ValidationError(self.env._("Enter the serial number. Odoo recognises the device by it."))
            if device.serial and push.serial(device.serial) != device.serial:
                raise ValidationError(self.env._("A serial number has 4 to 40 letters, digits, dots or dashes."))

    @api.constrains("allowed_ips")
    def _check_ips(self):
        for device in self:
            try:
                networks(device.allowed_ips)
            except ValueError as err:
                raise ValidationError(self.env._("Allowed Addresses: %s", err)) from err

    @api.constrains("host", "port", "route")
    def _check_host(self):
        for device in self:
            if device.route == "local":
                if not re.match(r"^[A-Za-z0-9.:-]{1,100}$", device.host or ""):
                    raise ValidationError(self.env._("Enter the IP address of the device."))
                if not 1 <= device.port <= 65535:
                    raise ValidationError(self.env._("The port is a number from 1 to 65535. Most devices use 4370."))

    @api.constrains("quiet_hours", "day_limit", "zone_value")
    def _check_numbers(self):
        for device in self:
            if device.quiet_hours < 0 or device.day_limit < 1:
                raise ValidationError(self.env._("Enter no negative hours, and at least 1 punch a day."))
            if device.zone_value and not re.match(r"^[+-]?\d{1,4}$", device.zone_value):
                raise ValidationError(self.env._("The time zone sent to the device is a whole number."))

    @api.constrains("company_id")
    def _check_company(self):
        for device in self:
            if self.env["punch.log"].sudo().search_count([("device_id", "=", device.id), ("company_id", "!=", device.company_id.id)], limit=1):
                raise ValidationError(self.env._("This device already has punches. Archive it and add it again in the other company."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("serial"):
                vals["serial"] = str(vals["serial"]).strip().upper()
                if vals.get("active", True):
                    self._check_twin(vals["serial"])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("serial"):
            vals = dict(vals, serial=str(vals["serial"]).strip().upper())
        if vals.get("serial") or vals.get("active"):
            for device in self:
                if vals.get("active", device.active):
                    device._check_twin(vals.get("serial", device.serial), device.ids)
        if "own_numbers" in vals and any(d.own_numbers != bool(vals["own_numbers"]) for d in self):
            if self.env["punch.log"].sudo().search_count([("device_id", "in", self.ids)], limit=1):
                raise UserError(self.env._("Own User Numbers can't be changed any more: this device already has punches."))
        return super().write(vals)

    # ------------------------------------------------------------------ first contact
    @api.model
    def action_listen(self):
        """For 15 minutes, devices with an unknown serial number are noted, nothing more."""
        check_write(self.env["punch.device"].browse())
        self._must_be_manager()
        until = fields.Datetime.to_string(fields.Datetime.now() + timedelta(minutes=15))
        set_config_param(self.env, LISTEN, "%s|%s" % (until, self.env.company.id))
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "info", "title": self.env._("Listening for 15 minutes"), "sticky": True,
            "message": self.env._("Enter the address of this Odoo server in the device, under Comm., Cloud Server Setting. It then appears here as Waiting for you.")}}

    def _must_be_manager(self):
        if not self.env.su and not self.env.user.has_group("scidecs_biometric_attendance.group_punch_manager"):
            raise UserError(self.env._("Only a manager of Biometric Attendance can do this."))

    @api.model
    def _note_unknown(self, serial):
        """Called for a serial number Odoo doesn't know. Without the listening time nothing is written."""
        until, _sep, company = (config_param(self.env, LISTEN) or "").partition("|")
        now = fields.Datetime.now()
        if not until or not company.isdigit() or fields.Datetime.to_datetime(until) < now:
            return
        everything = self.with_context(active_test=False)
        if everything.search_count([("state", "=", "waiting")]) >= MAX_WAITING or everything.search_count([("serial", "=", serial)]):
            return
        company = self.env["res.company"].browse(int(company)).exists()
        if company:
            self.create({"name": serial, "serial": serial, "state": "waiting", "company_id": company.id, "responsible_id": False,
                         "tz": company.partner_id.tz or "UTC", "last_seen": now})

    def action_accept(self):
        self._must_be_manager()
        check_write(self)
        self.filtered(lambda d: d.state == "waiting").write({"state": "active", "responsible_id": self.env.user.id})

    # ------------------------------------------------------------------ the device sends
    @api.model
    def _by_serial(self, serial):
        return self.search([("serial", "=", serial)], limit=1) if serial else self.browse()

    def _address_ok(self, address):
        allowed = networks(self.allowed_ips)
        if not allowed:
            return True
        try:
            address = ipaddress.ip_address(address or "")
        except ValueError:
            return False
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address.version == net.version and address in net for net in allowed)

    def _touch(self):
        """Note the contact, at most once a minute."""
        now = fields.Datetime.now()
        if not self.last_seen or now - self.last_seen > timedelta(minutes=1) or self.quiet:
            self._in_contact(now)

    def _in_contact(self, now, **more):
        if self.quiet:
            self.activity_ids.filtered("automated").action_feedback(feedback=self.env._("The device is in contact again."))
        self.write(dict({"last_seen": now, "quiet": False}, **more))

    def _room(self, count):
        """Whether today's limit still has room for so many punches."""
        used = self.day_count if self.day_date == fields.Date.today() else 0
        return used + count <= self.day_limit

    def _take(self, rows, bad=(), source="push", stamp=""):
        """Keep punches: rows as in device/push.py. Returns how many were new."""
        self.ensure_one()
        new = self.env["punch.log"]._store(self, rows, bad, source)
        values = {}
        if new and source == "push":
            today = fields.Date.today()
            values.update(day_date=today, day_count=len(new) + (self.day_count if self.day_date == today else 0))
        if re.match(r"^\d{1,20}$", stamp or ""):
            values["stamp"] = stamp
        held = new.filtered(lambda p: p.state == "held")
        if held:
            values["clock_note"] = self.env._("The device sent punches with a time that can't be right. Check its clock and the time zone here.")
        if len(bad) > MAX_BAD:
            values["last_error"] = self.env._("%s lines from this device can't be read. A few of them are under Punches.", len(bad))
        elif rows and source == "push" and self.last_error:
            values["last_error"] = False
        if values:
            self.write(values)
        if new:
            self.env.ref("scidecs_biometric_attendance.cron_punch_process").sudo()._trigger()
        return len(new)

    def _take_names(self, names):
        """Keep the names of users, only to help with matching."""
        User = self.env["punch.user"]
        room = MAX_OPEN_NUMBERS - User.search_count([("company_id", "=", self.company_id.id), ("employee_id", "=", False)])
        for code, name in list(names.items())[:5000]:
            user = User._find(self, code)
            if not user:
                if room <= 0:
                    continue
                room -= 1
                User.create({"company_id": self.company_id.id, "device_id": self.id if self.own_numbers else False, "code": code, "name": name})
            elif name and user.name != name:
                user.name = name

    def action_ask_all(self):
        """Ask for everything again. What is already here is not stored twice."""
        self._must_be_manager()
        check_write(self)
        self = self.sudo()  # checked: the questions can't be written by hand
        now = fields.Datetime.now()
        for device in self.filtered(lambda d: d.route == "push" and d.state == "active"):
            device.stamp = "0"
            device._ask(to_local(now, device.tz) - timedelta(days=730), to_local(now, device.tz) + timedelta(days=1))
        return self._told(self.env._("The question goes out at the next contact, normally within a minute."))

    def _ask(self, start, end):
        self.ensure_one()
        self.command_ids.filtered(lambda c: c.state in ("queued", "sent")).write({"state": "failed", "result": self.env._("Replaced by a newer question")})
        return self.env["punch.command"].create({"device_id": self.id, "text": push.ask_for(start, end)})

    # ------------------------------------------------------------------ Odoo reads
    def action_read(self):
        self._must_be_manager()
        self.ensure_one()
        check_write(self)
        new, error = self.sudo()._read_device()  # checked: punches can't be written by hand
        if error:
            return self._told(error, "danger")
        self.env["punch.run"]._go()
        return self._told(self.env._("%s new punches.", new))

    def _read_device(self):
        """(new punches, error message)"""
        self.ensure_one()
        now = fields.Datetime.now()
        try:
            with local.Reader(self.host, self.port) as reader:
                clock, (rows, bad) = reader.time(), reader.punches()
        except local.DeviceError as err:
            self.last_error = str(err)[:300]
            return 0, str(err)
        note = False
        if clock and abs(to_utc(clock, self.tz) - now) > timedelta(minutes=5):
            note = self.env._("The clock of the device shows %(time)s, which differs from Odoo's time in %(zone)s.", time=clock, zone=self.tz)
        self._in_contact(now, last_error=False, clock_note=note)
        return self._take(rows, bad, "local"), False

    def _told(self, message, kind="success"):
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": kind, "message": message, "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}

    # ------------------------------------------------------------------ time zone
    def action_apply_tz(self):
        """Work out all punches of this device again with its present time zone, and pair again."""
        self._must_be_manager()
        self.ensure_one()
        check_write(self)
        changed = self.env["punch.log"].sudo().search([("device_id", "=", self.id), ("punch_local", "!=", False)])._set_utc()
        self.clock_note = False
        if changed:
            self.env["punch.run"]._go()
        return self._told(self.env._("%s punches have a new time.", changed))

    # ------------------------------------------------------------------ scheduled
    @api.model
    def _cron_read(self):
        for device in self.search([("route", "=", "local"), ("state", "=", "active")]):
            try:
                with self.env.cr.savepoint():
                    device._read_device()
            except Exception:  # one device must not stop the others
                _logger.exception("Attendance device %s could not be read", device.id)
            self.env["punch.run"]._save()

    @api.model
    def _cron_watch(self):
        now = fields.Datetime.now()
        for device in self.search([("route", "!=", "file"), ("state", "=", "active"), ("quiet_hours", ">", 0), ("quiet", "=", False), ("last_seen", "!=", False)]):
            if now - device.last_seen < timedelta(hours=device.quiet_hours):
                continue
            device.quiet = True
            if device.responsible_id:
                device.activity_schedule(
                    "mail.mail_activity_data_warning", user_id=device.responsible_id.id,
                    summary=self.env._("No contact with %s", device.name),
                    note=self.env._("Check that the device is on and has a network connection. It keeps its punches and sends them later."))

    @api.model
    def _cron_night(self):
        now = fields.Datetime.now()
        for device in self.search([("route", "=", "push"), ("state", "=", "active"), ("nightly", "=", True), ("last_seen", "!=", False)]):
            here = to_local(now, device.tz)
            device._ask(here - timedelta(days=7), here + timedelta(days=1))
        self.env["punch.command"].search([("create_date", "<", now - timedelta(days=30))]).unlink()
        self.env["punch.log"].search([("state", "=", "error")]).write({"state": "new"})
        self.env["punch.run"]._go(wait=False)

    # ------------------------------------------------------------------ buttons
    def action_punches(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_biometric_attendance.action_punch_log")
        action.update(domain=[("device_id", "=", self.id)], context={})
        return action

    def action_import(self):
        return {"type": "ir.actions.act_window", "res_model": "punch.import", "view_mode": "form", "target": "new",
                "name": self.env._("Import File"), "context": {"default_device_id": self.id}}
