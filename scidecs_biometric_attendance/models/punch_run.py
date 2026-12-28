# -*- coding: utf-8 -*-

import psycopg2

from odoo import api, fields, models, modules, tools



class PunchRun(models.Model):
    """One row, so that only one worker pairs punches at a time."""
    _name = "punch.run"
    _description = "Pairing Run"

    last_run = fields.Datetime(readonly=True)

    @api.model
    def _go(self, wait=True):
        """Pair what is waiting. With wait=False a run that is busy elsewhere is left to finish, and the job goes on in the background."""
        self = self.sudo()
        cron = self.env.ref("scidecs_biometric_attendance.cron_punch_process")
        try:
            with self.env.cr.savepoint(flush=True):
                self.env.cr.execute("SELECT id FROM punch_run ORDER BY id LIMIT 1 FOR UPDATE NOWAIT", log_exceptions=False)
                row = self.env.cr.fetchone()
                self.env.cr.execute("UPDATE punch_run SET last_run = %s WHERE id = %s", (fields.Datetime.now(), row and row[0]), log_exceptions=False)
        except psycopg2.OperationalError:
            if wait:
                raise  # Odoo starts the request again
            cron._trigger()
            return False
        self.env["punch.log"]._process()
        return True

    @api.model
    def _save(self):
        """Keep what a scheduled job has done so far."""
        if not (tools.config["test_enable"] or getattr(modules.module, "current_test", False)):
            self.env.cr.commit()

    @api.model
    def _cron_process(self):
        self._go(wait=False)
