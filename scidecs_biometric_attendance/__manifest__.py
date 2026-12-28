# -*- coding: utf-8 -*-
{
    "name": "Biometric Attendance",
    "summary": "ZKTeco and eSSL device punches into Odoo Attendances",
    "description": """
Biometric Attendance
====================
ZKTeco and eSSL device punches into Odoo Attendances. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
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
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
