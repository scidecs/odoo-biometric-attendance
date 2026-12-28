# -*- coding: utf-8 -*-
{
    "name": "Biometric Attendance",
    "summary": "ZKTeco and eSSL device punches into Odoo Attendances",
    "description": """
Biometric Attendance
====================
Punches from ZKTeco and eSSL attendance devices go into Odoo Attendances: sent by the device, read by Odoo on port 4370, or
imported from a file. Every punch is kept once, paired into check-in and check-out, and never changes what a person corrected.
Works with devices that have a Cloud Server or ADMS setting, or port 4370. Fingerprints and faces stay on the device. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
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
