# -*- coding: utf-8 -*-

import psycopg2

from odoo import api, fields, models, modules, tools

AT_ONCE = 2000  # more waiting punches than this are left to the scheduled job


class PunchRun(models.Model):
    """One row, so that only one worker pairs punches at a time."""
    _name = "punch.run"
    _description = "Pairing Run"

    last_run = fields.Datetime(readonly=True)

    @api.model
    def _go(self, wait=True, steps=False):
        """Pair what is waiting. With wait=False a run that is busy elsewhere is left to finish, and the job goes on in the background.
        With steps=True (scheduled job) each employee is saved at once, so that a long run is never lost."""
        self = self.sudo()
        cron = self.env.ref("scidecs_biometric_attendance.cron_punch_process").sudo()
        if not steps and self.env["punch.log"].search_count([("state", "=", "new")], limit=AT_ONCE + 1) > AT_ONCE:
            cron._trigger()
            return False
        if not self._lock(wait):
            cron._trigger()
            return False
        self.env["punch.log"]._process(self._next_step if steps else None)
        return True

    @api.model
    def _next_step(self):
        """Save, and go on only if no other worker has taken over."""
        self._save()
        if self._lock(False):
            return True
        self.env.ref("scidecs_biometric_attendance.cron_punch_process").sudo()._trigger()
        return False

    @api.model
    def _lock(self, wait):
        try:
            with self.env.cr.savepoint(flush=True):
                self.env.cr.execute("SELECT id FROM punch_run ORDER BY id LIMIT 1 FOR UPDATE NOWAIT", log_exceptions=False)
                row = self.env.cr.fetchone()
                self.env.cr.execute("UPDATE punch_run SET last_run = %s WHERE id = %s", (fields.Datetime.now(), row and row[0]), log_exceptions=False)
        except psycopg2.OperationalError:
            if wait:
                raise  # Odoo starts the request again
            return False
        return True

    @api.model
    def _save(self):
        """Keep what a scheduled job has done so far."""
        if not (tools.config["test_enable"] or getattr(modules.module, "current_test", False)):
            self.env.cr.commit()

    @api.model
    def _cron_process(self):
        self._go(wait=False, steps=True)
