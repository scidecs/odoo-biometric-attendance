# ZKT Odoo Attendance

Punches from ZKTeco attendance devices into Odoo Attendances. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
For eSSL devices there is a sister app, eSSL Odoo Attendance. Both can be installed together.
The technical name is still `scidecs_biometric_attendance`, from the first version called Biometric Attendance.
Published by [Scidecs](https://www.scidecs.com).

Punches from attendance devices go into Odoo's own **Attendances**. Every punch is kept in a log first, then paired into check-in and
check-out.

> **Models differ, so try yours with a few punches first.** The device protocols were written from public descriptions, not
> from the makers' own documents, and there is no list of confirmed models yet. Tell us the model and what you saw: hello@scidecs.com.

## Three ways in

| | How | When |
|---|---|---|
| Device sends to Odoo | The device calls Odoo at `/iclock/...` (the menu is called ADMS, Cloud Server or Cloud Server Setting, all the same thing) | Odoo is online, devices are anywhere |
| Odoo reads the device | Odoo connects to port 4370 every half hour. Reads only, never clears the device | Odoo runs in the same network |
| File import | `attlog.dat` from a USB stick, or CSV | Anything else |

## What it does

- **Never loses or repeats a punch.** The device gets its confirmation only after the punch is saved. The same punch sent twice counts once.
  Every night Odoo asks sending devices again for the last days, to fill gaps.
- **Pairs** by first and last punch, by every punch, or by entry and exit. Night shifts, double taps, several devices and late uploads are covered.
- **Shows what is missing.** No check-out means no hours, marked "Check-out missing", unless you set a fixed number.
- **Respects people.** An attendance changed, approved or deleted by hand is not changed again. Days up to a closing date stay closed.
- **Finds unknown numbers.** They are listed until somebody matches them; older punches follow by themselves.
- **Watches devices.** Last contact, wrong clock, and a to-do for the person in charge when a device goes quiet.

## Fingerprints and faces

They stay on the device. The app doesn't ask for templates or photos, and drops them unread if a device sends them anyway.
Kept are: user number, name as entered on the device, time, In/Out key and method (finger, face, card, password).

## Start

1. *ZKT Odoo Attendance > Devices*: press **Listen for New Devices**, or create the device with its serial number. Choose its time zone.
2. On the device, open *Comm. > Cloud Server Setting* (or ADMS). Server mode ADMS, *Enable Domain Name* on, then enter the address shown in Odoo without
   `https://`. Turn *HTTPS* on if your Odoo uses it, proxy off. With a domain name there is no field for the port. Restart the device.
   If the device stays silent, check the DNS server on its Ethernet screen.
3. Accept the device in Odoo. Make a punch.
4. *User Numbers*: match numbers to employees. **Match Automatically** uses the badge ID, then the exact name.
5. *Configuration > Pairing Rules*: choose how to pair, and the longest shift (14 hours at first).

For the other way choose *Odoo reads the device*, enter its address and press **Read Now**.

### Your server

- **Several databases:** a device can't choose a database. Give each database its own host name and set `dbfilter` (for example `^%d$`),
  or open the device address on a host name that leads to one database. Check: `http://your-address/iclock/ping` must answer `OK`.
- **HTTPS:** many devices only speak plain HTTP. If so, let your web server pass `/iclock/` without a redirect to HTTPS, and only that path.
  Turn on *Encrypted Connection Only* for devices that can.
- **Behind a web server:** set `proxy_mode = True`, or every device seems to come from the same address. Example for nginx:

```nginx
location /iclock/ {
    client_max_body_size 4m;
    limit_req zone=devices burst=30;   # limit_req_zone $binary_remote_addr zone=devices:1m rate=5r/s;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_pass http://127.0.0.1:8069;
}
```

- **Odoo Online** doesn't take apps like this one. Odoo.sh and your own server do.

## Security: what remains

Devices don't sign in. They only state their serial number, which is printed on the case. **Whoever knows it and reaches your
Odoo can send false punches.** The app limits this, but can't remove it:

- Only registered devices are heard. New ones are listed only for 15 minutes after you press *Listen for New Devices*, and wait for your yes.
- Set *Allowed Addresses* to your office address, and *Encrypted Connection Only* where possible. A VPN is better still.
- 4 MB and 50,000 punches per message, 240 calls a minute per device, 20 for strangers, and a daily limit per device. The limits per minute count
  per Odoo worker; the web server above is the stronger one.
- Nothing can be read from Odoo there. Employee names are never sent to a device, and no command changes a device.

The way over port 4370 is not encrypted either: use it inside your own network only.

## Limits

- Not supported: devices with a communication key on port 4370 (set it to 0), records of other sizes than 40 bytes, UDP, access control
  panels that send `rtlog`, and adding employees to devices.
- With "Attendance approval outside tolerance" in Odoo 20, only refused attendances are safe from later punches. With manual approval, approved ones are too.
- A message in a form the app can't read is refused, so that the device keeps its punches. The device then shows a problem in Odoo.
- Two punches of one person in the same second on one device with the same key count once.
- A lone punch can't say what it was. With "First and last", a forgotten morning punch and a night shift look alike; the longest shift decides.
- When clocks go back one hour, punches within that hour are taken as the first of the two.
- No connection to BioTime or its database, except through a file.

## Roles

- **User**: sees devices and punches, matches user numbers, sets punches aside. Changing attendances also needs Odoo's own *Attendances* right.
- **Manager**: also sets up devices, rules and imports, and pairs days again.

## Development

The source is in Odoo 19 form. `python3 scripts/make_series.py <17|18|19|20> <folder>` writes the module for one version.
Version differences are in `models/compat.py`. Keep `security/ir.access.csv` (Odoo 20) in step with `ir.model.access.csv` and
`ir_rule_data.xml`. Try it without a device:

```
python3 scidecs_biometric_attendance/tests/simulator.py push http://localhost:8069 SIM0001
python3 scidecs_biometric_attendance/tests/simulator.py local 4370
```

Protocol facts came from [zk-protocol](https://github.com/adrobinoga/zk-protocol) and from the descriptions in
[s0x90/zkteco-adms](https://github.com/s0x90/zkteco-adms) and [tanemrahman/zkteco-adms](https://github.com/tanemrahman/zkteco-adms).
No code was taken from them or from any maker's software. ZKTeco and BioTime are names of their owners; this app is not connected with them.

## Usage reporting and update alerts

The app sends nothing until an administrator allows it. After an install or upgrade from Apps, an administrator is asked once:
*Allow* or *No thanks*. Leaving the page counts as no. The answer can be changed in *ZKT Odoo Attendance > Updates & Alerts*.

If allowed, the app sends Scidecs a short report once a day and shows new versions and critical fixes on that screen. The report contains
an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts for this app and an alert contact if you entered one.
Never employee names, user numbers, punches, device serial numbers or addresses. Scidecs may look up public information about your company to understand who uses its apps.
Privacy policy: https://www.scidecs.com/privacy

Each administrator gets one to-do per new version, removed after the upgrade.
