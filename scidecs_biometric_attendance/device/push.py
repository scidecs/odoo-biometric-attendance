# -*- coding: utf-8 -*-
"""The messages of a device that sends to a server by itself (ADMS / push). Written from public descriptions, see README.

Only punches and, for matching, the number and name of a user are read. Everything else is thrown away unread.
"""
import re
from datetime import datetime

SERIAL = re.compile(r"^[A-Z0-9][A-Z0-9._-]{3,39}$")
CODE = re.compile(r"^[^\s\x00-\x1f]{1,24}$")
# 12 switches: punches, operations, photos of punches, new fingerprints, new users, pictures of fingerprints,
# changed users, changed fingerprints, new faces, photos of users, work codes, face pictures.
SEND_ONLY = "100010100010"
IN_CODES, OUT_CODES = {"0", "3", "4"}, {"1", "2", "5"}
VERIFY = {"0": "Password", "1": "Fingerprint", "2": "Card", "3": "Password", "4": "Card", "15": "Face", "25": "Palm"}


def serial(value):
    value = str(value or "").strip().upper()
    return value if SERIAL.match(value) else ""


def moment(value):
    """A device time without zone, or None."""
    value = str(value or "").strip().replace("T", " ")
    for form in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            found = datetime.strptime(value, form)
        except ValueError:
            continue
        return found if 2000 <= found.year <= 2099 else None
    return None


def short(value, size=8):
    value = str(value or "").strip()
    return value if re.match(r"^[\w.-]{1,%d}$" % size, value) else ""


def punches(text):
    """[{code, time, status, verify, work_code}] and the lines that can't be read."""
    rows, bad = [], []
    for line in text.replace("\r", "\n").split("\n"):
        if not line.strip("\x00 \t"):
            continue
        cells = [c.strip("\x00 ") for c in line.split("\t")]
        time = moment(cells[1]) if len(cells) > 1 else None
        if not time or not CODE.match(cells[0]):
            bad.append(line)
            continue
        cells += [""] * 5
        rows.append({"code": cells[0], "time": time, "status": short(cells[2]), "verify": short(cells[3]), "work_code": short(cells[4])})
    return rows, bad


def users(text):
    """{number: name} from the user lines. Passwords, cards and templates in the same message are not looked at."""
    found = {}
    for line in text.replace("\r", "\n").split("\n"):
        if not line.startswith("USER "):
            continue
        values = dict(cell.split("=", 1) for cell in line[5:].split("\t") if "=" in cell)
        code = values.get("PIN", "").strip()
        if CODE.match(code):
            found[code] = " ".join(re.sub(r"[\x00-\x1f]", " ", values.get("Name", "")).split())[:60]
    return found


def options(number, stamp="0", zone=""):
    """The answer to a device that asks how it should work."""
    stamp = stamp if re.match(r"^\d{1,20}$", stamp or "") else "0"
    lines = [
        "GET OPTION FROM: %s" % number,
        "Stamp=%s" % stamp, "OpStamp=0", "PhotoStamp=0",
        "ATTLOGStamp=%s" % stamp, "OPERLOGStamp=0", "ATTPHOTOStamp=0",
        "ErrorDelay=60", "Delay=30", "TransTimes=00:00;14:05", "TransInterval=1",
        "TransFlag=%s" % SEND_ONLY, "Realtime=1", "Encrypt=0", "ServerVer=2.4.1", "PushProtVer=2.4.1",
    ]
    if zone:
        lines.append("TimeZone=%s" % zone)
    return "\n".join(lines) + "\n"


def answers(text):
    """[(command number, result)] from the answer to our questions."""
    return [(int(a), int(b)) for a, b in re.findall(r"(?:^|\n|&)ID=(\d{1,12})&Return=(-?\d{1,9})(?!\d)", text)]


def ask_for(start, end):
    form = "%Y-%m-%d %H:%M:%S"
    return "DATA QUERY ATTLOG StartTime=%s\tEndTime=%s" % (start.strftime(form), end.strftime(form))


def direction(status):
    return "in" if status in IN_CODES else "out" if status in OUT_CODES else None
