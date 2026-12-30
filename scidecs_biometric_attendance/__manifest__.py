# -*- coding: utf-8 -*-
{
    "name": "ZKT Odoo Attendance",
    "summary": "ZKTeco (ZKT) fingerprint and face devices to Odoo Attendances: ADMS push, port 4370 or file",
    "description": """
ZKT Odoo Attendance
===================
Punches from ZKTeco attendance devices go into Odoo Attendances: sent by the device, read by Odoo on port 4370, or
imported from a file. Every punch is kept once, paired into check-in and check-out, and never changes what a person corrected.
Works with devices that have a Cloud Server or ADMS setting, or port 4370. Fingerprints and faces stay on the device. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.

What this app sends: nothing, until an administrator allows it. It then sends Scidecs, once a day and after an update,
an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts for this app and an alert contact if you entered one.
Never employee names, user numbers, punches, device serial numbers or addresses. Scidecs may look up public information about your company to understand who uses its apps.
Privacy policy: www.scidecs.com/privacy
""",
    "version": "17.0.1.1.0",
    "category": "Human Resources/Attendances",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-biometric-attendance",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "mail", "hr", "hr_attendance"],
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/punch_data.xml",
        "views/punch_device_views.xml",
        "views/punch_log_views.xml",
        "views/punch_wizard_views.xml",
        "views/hr_attendance_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
