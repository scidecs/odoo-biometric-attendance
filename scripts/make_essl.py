#!/usr/bin/env python3
"""make_essl.py <folder of odoo-essl-attendance>: writes the eSSL app from this one, so that both have the same code.

Names, model names and texts are replaced, so the two apps can be installed together. Not touched there: static/, .github/, .git.
"""
import pathlib, re, shutil, sys
ROOT, DEST = pathlib.Path(__file__).resolve().parent.parent, pathlib.Path(sys.argv[1]).resolve()
OLD, NEW = "scidecs_biometric_attendance", "scidecs_essl_attendance"
KEEP = '("punch.device", "essl.device")'
OWN = "device|log|user|rule|command|run|again|import"


def rename(s):
    s = s.replace(KEEP, "@BOTH@")
    s = re.sub(r"\bpunch\.(%s|usage)\b" % OWN, r"essl.\1", s)
    s = re.sub(r"(?<![a-z])punch_(%s|usage)(?=s?\b|_)" % OWN, r"essl_\1", s)
    s = re.sub(r"(?<![a-z])punch_(made|kept|problem|start|end|engine|in_id|out_id|restore|setup_groups)\b", r"essl_\1", s)
    for a, b in ((OLD, NEW), ("odoo-biometric-attendance", "odoo-essl-attendance"), ("store-biometric-attendance", "store-essl-attendance"), ("app-biometric-attendance", "app-essl-attendance"), ("ZKT Odoo Attendance\n===================\n", "eSSL Odoo Attendance\n====================\n"),
                 ("ZKTeco (ZKT)", "eSSL"), ('"19.0.1.1.0"', '"19.0.1.0.0"'), ("ZKT Odoo", "eSSL Odoo"), ("ZKTeco", "eSSL")):
        s = s.replace(a, b)
    return s.replace("@BOTH@", KEEP)


target = DEST/NEW
for old in target.glob("*"):
    if old.name != "static": shutil.rmtree(old) if old.is_dir() else old.unlink()
for f in (ROOT/OLD).rglob("*"):
    if f.is_file() and "static" not in f.parts and "__pycache__" not in f.parts and f.name != ".DS_Store":
        to = target/rename(str(f.relative_to(ROOT/OLD))); to.parent.mkdir(parents=True, exist_ok=True); to.write_text(rename(f.read_text()))
(DEST/"scripts").mkdir(exist_ok=True); shutil.copy(ROOT/"scripts/make_series.py", DEST/"scripts/make_series.py")
for name in ("LICENSE", ".gitignore"): shutil.copy(ROOT/name, DEST/name)
(DEST/"COPYRIGHT").write_text(rename((ROOT/"COPYRIGHT").read_text()))
print("written", target)
