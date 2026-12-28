#!/usr/bin/env python3
"""A pretend attendance device, for tests and for trying the app without one.

    simulator.py push  http://localhost:8069 SIM0001        sends a few punches to Odoo and answers its questions
    simulator.py local 4370                                 waits for Odoo to read it on this computer

It follows the same public descriptions as the app. It proves that the app does what those say, not that every real
device does.
"""
import socketserver
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta


def line(code, moment, status="0", verify="1", work="0"):
    return "\t".join([str(code), moment.strftime("%Y-%m-%d %H:%M:%S"), str(status), str(verify), str(work), "0", "0"])


class PushDevice:
    """Keeps its punches until the server has confirmed them, as a real device does."""

    def __init__(self, serial, call):
        self.serial, self.call = serial, call  # call(method, path, body) -> (status, text)
        self.memory, self.confirmed = [], 0

    def start(self):
        status, text = self.call("GET", "/iclock/cdata?SN=%s&options=all&language=69&pushver=2.4.1" % self.serial, None)
        return status, dict(row.split("=", 1) for row in text.splitlines() if "=" in row)

    def punch(self, code, moment, **more):
        self.memory.append((moment, line(code, moment, **more)))

    def send(self, only=None):
        rows = [r for _m, r in self.memory[self.confirmed:]] if only is None else only
        if not rows:
            return 200, "OK"
        status, text = self.call("POST", "/iclock/cdata?SN=%s&table=ATTLOG&Stamp=%s" % (self.serial, len(self.memory)), "\n".join(rows) + "\n")
        if status == 200 and text.startswith("OK") and only is None:
            self.confirmed = len(self.memory)
        return status, text

    def poll(self):
        """Ask for questions and answer them."""
        status, text = self.call("GET", "/iclock/getrequest?SN=%s" % self.serial, None)
        for row in text.splitlines():
            if not row.startswith("C:"):
                continue
            _c, number, command = row.split(":", 2)
            if command.startswith("DATA QUERY ATTLOG "):
                limits = dict(cell.split("=", 1) for cell in command[18:].split("\t"))
                first, last = (datetime.strptime(limits[k], "%Y-%m-%d %H:%M:%S") for k in ("StartTime", "EndTime"))
                self.send([r for m, r in self.memory if first <= m <= last])
                self.call("POST", "/iclock/devicecmd?SN=%s" % self.serial, "ID=%s&Return=0&CMD=DATA\n" % number)
            else:
                self.call("POST", "/iclock/devicecmd?SN=%s" % self.serial, "ID=%s&Return=-1002&CMD=%s\n" % (number, command.split()[0]))
        return status, text


def coded(t):
    return ((t.year - 2000) * 372 + (t.month - 1) * 31 + t.day - 1) * 86400 + t.hour * 3600 + t.minute * 60 + t.second


def framed(command, session, number, data=b""):
    words = struct.pack("<HHH", command, session, number) + data
    padded = words + b"\0" * (len(words) % 2)
    total = sum(padded[i] + 256 * padded[i + 1] for i in range(0, len(padded), 2))
    total = (total & 0xFFFF) + (total >> 16)
    check = ((total & 0xFFFF) + (total >> 16)) ^ 0xFFFF
    return b"PP\x82}" + struct.pack("<IHHHH", len(words) + 2, command, check, session, number) + data


class LocalDevice(socketserver.ThreadingTCPServer):
    """The other route: Odoo connects to this port and reads."""
    allow_reuse_address, daemon_threads = True, True

    def __init__(self, port=0, punches=(), key=False, small=1000, cut=False, record=40, clock=None):
        self.punches, self.key, self.small, self.cut, self.record, self.clock = list(punches), key, small, cut, record, clock
        self.locked, self.commands = False, []
        super().__init__(("127.0.0.1", port), LocalTalk)

    def data(self):
        rows = b""
        for number, (code, moment, status, verify) in enumerate(self.punches, 1):
            row = struct.pack("<H24sBIB8s", number, str(code).encode(), verify, coded(moment), status, b"\0\0\0\0\xff\0\0\0")
            rows += row if self.record == 40 else row[:self.record]
        return struct.pack("<I", len(rows)) + rows

    def __enter__(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.shutdown()
        self.server_close()


class LocalTalk(socketserver.BaseRequestHandler):
    def read(self, size):
        data = b""
        while len(data) < size:
            part = self.request.recv(size - len(data))
            if not part:
                raise ConnectionError
            data += part
        return data

    def handle(self):
        device, session = self.server, 4711
        try:
            while True:
                size = struct.unpack("<4sI", self.read(8))[1]
                body = self.read(size)
                command, _check, _session, number = struct.unpack("<4H", body[:8])
                device.commands.append(command)
                say = lambda code, data=b"": self.request.sendall(framed(code, session, number, data))
                if command == 1000:
                    say(2005 if device.key else 2000)
                elif command == 1001:
                    say(2000)
                    return
                elif command in (1002, 1003):
                    device.locked = command == 1003
                    say(2000)
                elif command == 201:
                    say(2000, struct.pack("<I", coded(device.clock or datetime.now())))
                elif command == 1503:
                    data = device.data()
                    if len(data) <= device.small:
                        say(1501, data)
                    else:
                        say(2000, b"\0" + struct.pack("<II", len(data), len(data)) + b"\1\2\3\4")
                elif command == 1504:
                    data = device.data()
                    say(1500, struct.pack("<II", len(data), 4096))
                    if device.cut:
                        self.request.sendall(framed(1501, session, number, data)[:300])
                        return
                    # An event in between, as when somebody uses the device at this moment
                    self.request.sendall(framed(500, 1, 0, b"\0" * 12))
                    for at in range(0, len(data), 60000):
                        say(1501, data[at:at + 60000])
                    say(2000)
                elif command == 1502:
                    say(2000)
                else:
                    say(65535)
        except (ConnectionError, OSError):
            pass


def over_http(base):
    def call(method, path, body):
        request = urllib.request.Request(base.rstrip("/") + path, data=body.encode() if body is not None else None, method=method,
                                         headers={"Content-Type": "text/plain"})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()
    return call


def main():
    now = datetime.now().replace(microsecond=0)
    if sys.argv[1:2] == ["push"] and len(sys.argv) == 4:
        device = PushDevice(sys.argv[3], over_http(sys.argv[2]))
        print("start", device.start())
        for days in range(3, 0, -1):
            for code in (1, 2, 3):
                morning = (now - timedelta(days=days)).replace(hour=9, minute=code)
                device.punch(code, morning)
                device.punch(code, morning + timedelta(hours=9))
        print("send", device.send())
        while True:
            print("ask", device.poll())
            time.sleep(10)
    elif sys.argv[1:2] == ["local"] and len(sys.argv) == 3:
        rows = [(c, (now - timedelta(days=d)).replace(hour=h, minute=c), 0, 1) for d in range(3, 0, -1) for h in (9, 18) for c in (1, 2, 3)]
        with LocalDevice(int(sys.argv[2]), rows):
            print("waiting on port", sys.argv[2])
            threading.Event().wait()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
