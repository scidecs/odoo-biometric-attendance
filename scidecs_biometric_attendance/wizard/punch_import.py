# -*- coding: utf-8 -*-
import re
from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..device import push
from ..models.compat import check_write, file_bytes

MAX_BYTES = 15 * 1024 * 1024
FORMS = {
    "ymd": ("%Y-%m-%d", "%Y/%m/%d"),
    "dmy": ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"),
    "mdy": ("%m-%d-%Y", "%m/%d/%Y"),
}


class PunchImport(models.TransientModel):
    _name = "punch.import"
    _description = "Import a File from an Attendance Device"

    device_id = fields.Many2one("punch.device", string="Device", required=True, domain="[('state', '=', 'active')]")
    data = fields.Binary("File", required=True, attachment=False, help="The attendance log saved from the device to a USB stick, or a CSV file.")
    filename = fields.Char()
    date_form = fields.Selection([("ymd", "2026-12-28"), ("dmy", "28/12/2026"), ("mdy", "12/28/2026")], string="Dates Look Like", required=True, default="ymd")
    key_column = fields.Selection([(str(n), "Column %s" % n) for n in range(3, 8)], string="In/Out Key Is In",
                                  help="Only needed if people press In or Out on the device. Leave it empty if you are not sure.")
    sample = fields.Text("First Lines", compute="_compute_found")
    found = fields.Text("In This File", compute="_compute_found")

    def _text(self):
        raw = file_bytes(self.with_context(bin_size=False).data)
        if len(raw) > MAX_BYTES:
            raise UserError(self.env._("The file is larger than 15 MB. Split it and import the parts."))
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return raw.decode("utf-16", "replace")
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw.decode("cp1252", "replace")

    def _moment(self, text):
        text = " ".join(text.replace("T", " ").split())
        for day in FORMS[self.date_form or "ymd"]:
            for hour in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
                try:
                    found = datetime.strptime(text, day + " " + hour)
                except ValueError:
                    continue
                return found if 2000 <= found.year <= 2099 else None
        return None

    def _rows(self, text):
        rows, bad = [], []
        for line in re.split(r"[\r\n]+", text):
            if not line.strip("\x00 \t,;"):
                continue
            mark = next((m for m in "\t;," if m in line), None)
            cells = [c.strip(' \x00"') for c in (line.split(mark) if mark else re.split(r"\s{2,}", line.strip()))] + [""] * 8
            time = self._moment(cells[1])
            if not time:
                # Date and time in two columns
                time = self._moment(cells[1] + " " + cells[2])
            if not time or not push.CODE.match(cells[0]):
                bad.append(line)
                continue
            key = push.short(cells[int(self.key_column) - 1]) if self.key_column else ""
            rows.append({"code": cells[0], "time": time, "status": key, "verify": "", "work_code": ""})
        return rows, bad

    @api.depends("data", "date_form", "key_column", "device_id")
    def _compute_found(self):
        for wizard in self:
            wizard.sample = wizard.found = False
            if not wizard.data:
                continue
            text = wizard._text()
            rows, bad = wizard._rows(text)
            wizard.sample = "\n".join(line[:120].replace("\x00", "") for line in text.splitlines()[:5])
            if not rows:
                wizard.found = self.env._("No punches could be read. Try another date form, or check that this is the attendance log.")
                continue
            lines = [self.env._("%(count)s punches of %(people)s user numbers", count=len(rows), people=len({r["code"] for r in rows})),
                     self.env._("From %(first)s to %(last)s", first=min(r["time"] for r in rows), last=max(r["time"] for r in rows))]
            if bad:
                lines.append(self.env._("%s lines can't be read, for example a heading", len(bad)))
            wizard.found = "\n".join(lines)

    def action_import(self):
        self.ensure_one()
        self.device_id._must_be_manager()
        check_write(self.device_id)
        rows, bad = self._rows(self._text())
        if not rows:
            raise UserError(self.env._("No punches could be read in this file. Nothing was imported."))
        if len(bad) == 1:
            bad = []  # a heading
        Log = self.env["punch.log"].sudo()
        before = Log.search_count([("device_id", "=", self.device_id.id), ("state", "!=", "unread")])
        self.device_id.sudo()._take(rows, bad, "file")
        new = Log.search_count([("device_id", "=", self.device_id.id), ("state", "!=", "unread")]) - before
        done = self.env["punch.run"]._go()
        message = self.env._("%(new)s new punches. %(old)s were here already.", new=new, old=len({(r["code"], r["time"]) for r in rows}) - new)
        if not done:
            message += " " + self.env._("Odoo turns them into attendances in the background, which can take some minutes.")
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "next": self.device_id.action_punches(),
            "message": message}}
