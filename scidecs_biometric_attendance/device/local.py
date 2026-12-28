# -*- coding: utf-8 -*-
"""Read the punches of a device in the local network, over TCP port 4370.

Written from a public description of the protocol (see README), which was made with one device. It reads only: nothing
on the device is changed or deleted. Devices with a communication key and devices that store punches in another record
size are refused with a clear message.
"""
import re
import socket
import struct
import time as clock
from datetime import datetime

START = b"\x50\x50\x82\x7d"
CONNECT, EXIT, ENABLE, DISABLE = 1000, 1001, 1002, 1003
PREPARE, DATA, FREE, READ, READY, GET_TIME, OPTION = 1500, 1501, 1502, 1503, 1504, 201, 11
OK, NOT_ALLOWED = 2000, 2005
PUNCHES = b"\x01\x0d" + b"\x00" * 9
RECORD = 40
MAX_DATA = 40 * 1024 * 1024
MAX_PACKET = 2 * 1024 * 1024


class DeviceError(Exception):
    """A message for the user."""


def checksum(payload):
    if len(payload) % 2:
        payload += b"\x00"
    total = sum(word for (word,) in struct.iter_unpack("<H", payload))
    while total > 0xFFFF:
        total = (total & 0xFFFF) + (total >> 16)
    return total ^ 0xFFFF


def packet(command, session, number, data=b""):
    body = struct.pack("<HH", session, number) + data
    head = struct.pack("<H", command)
    payload = head + struct.pack("<H", checksum(head + body)) + body
    return START + struct.pack("<I", len(payload)) + payload


def encode_time(t):
    return ((t.year % 100) * 12 * 31 + (t.month - 1) * 31 + t.day - 1) * 86400 + (t.hour * 60 + t.minute) * 60 + t.second


def decode_time(value):
    days, seconds = divmod(value, 86400)
    months, day = divmod(days, 31)
    year, month = divmod(months, 12)
    try:
        return datetime(2000 + year, month + 1, day + 1, seconds // 3600, seconds // 60 % 60, seconds % 60)
    except ValueError:
        return None


class Reader:
    def __init__(self, host, port=4370, timeout=10, limit=120):
        self.host, self.port, self.timeout = host, port, timeout
        self.session, self.number, self.until = 0, 0, clock.monotonic() + limit
        self.socket = None

    def __enter__(self):
        try:
            self.socket = socket.create_connection((self.host, self.port), self.timeout)
        except (OSError, UnicodeError) as err:
            raise DeviceError("No answer from %s, port %s. Is the device on, and can Odoo reach that address?" % (self.host, self.port)) from err
        try:
            code, data = self.ask(CONNECT)
            if code == NOT_ALLOWED:
                raise DeviceError("The device asks for a communication key, which this app can't send. Set the key to 0 on the device, or let the device send to Odoo.")
            if code != OK:
                raise DeviceError("The device refused the connection (answer %s)." % code)
        except BaseException:
            self.socket.close()
            raise
        return self

    def __exit__(self, *_exc):
        try:
            self.send(EXIT)
        except (OSError, DeviceError):
            pass
        self.socket.close()

    def send(self, command, data=b""):
        self.socket.sendall(packet(command, self.session, self.number, data))

    def take(self, size):
        parts = []
        while size:
            if clock.monotonic() > self.until:
                raise DeviceError("The device took too long to answer.")
            try:
                part = self.socket.recv(min(size, 65536))
            except OSError as err:
                raise DeviceError("The connection to the device broke off.") from err
            if not part:
                raise DeviceError("The device closed the connection.")
            parts.append(part)
            size -= len(part)
        return b"".join(parts)

    def receive(self):
        while True:
            head = self.take(8)
            size = struct.unpack("<I", head[4:])[0]
            if head[:4] != START or not 8 <= size <= MAX_PACKET:
                raise DeviceError("This doesn't look like an attendance device. Check the address and the port.")
            payload = self.take(size)
            code, check, session, _number = struct.unpack("<4H", payload[:8])
            if check != checksum(payload[:2] + payload[4:]):
                raise DeviceError("The answer of the device was damaged. Try again.")
            if code == 500:  # something that happens at the device right now
                continue
            return code, session, payload[8:]

    def ask(self, command, data=b""):
        try:
            self.send(command, data)
        except OSError as err:
            raise DeviceError("The connection to the device broke off.") from err
        code, session, answer = self.receive()
        if command == CONNECT:
            self.session = session
        self.number = (self.number + 1) & 0xFFFF
        return code, answer

    def option(self, name):
        code, data = self.ask(OPTION, name.encode() + b"\x00")
        text = data.split(b"\x00")[0].decode("ascii", "replace")
        return text.split("=", 1)[1].strip() if code == OK and "=" in text else ""

    def time(self):
        code, data = self.ask(GET_TIME)
        return decode_time(struct.unpack("<I", data[:4])[0]) if code == OK and len(data) >= 4 else None

    def dataset(self):
        code, data = self.ask(READ, PUNCHES)
        if code == DATA:
            return data
        if code != OK or len(data) < 5:
            raise DeviceError("The device doesn't hand out its punches this way (answer %s). Let it send to Odoo, or import its file." % code)
        size = struct.unpack("<I", data[1:5])[0]
        if size > MAX_DATA:
            raise DeviceError("The device announced more data than this app accepts.")
        if not size:
            return b""
        try:
            self.send(READY, struct.pack("<II", 0, size))
        except OSError as err:
            raise DeviceError("The connection to the device broke off.") from err
        parts, got = [], 0
        while got < size:
            code, _session, part = self.receive()
            if code == PREPARE:
                continue
            if code != DATA:
                raise DeviceError("The device stopped in the middle of its punches (answer %s)." % code)
            parts.append(part)
            got += len(part)
        self.receive()  # the closing OK
        self.number = (self.number + 1) & 0xFFFF
        self.ask(FREE)
        return b"".join(parts)

    def punches(self):
        """The device is locked while it is read, as the description asks, and always released afterwards."""
        code, _data = self.ask(DISABLE)
        if code != OK:
            raise DeviceError("The device is busy (answer %s). Try again later." % code)
        try:
            data = self.dataset()
        finally:
            self.ask(ENABLE)
        return records(data)


def records(data):
    """(punches, damaged records)"""
    if len(data) < 4:
        return [], []
    size = struct.unpack("<I", data[:4])[0]
    if not size:
        return [], []
    other = "The device stores its punches in a form this app doesn't know. Let it send to Odoo, or import its file."
    if size % RECORD or len(data) < size + 4:
        raise DeviceError(other)
    rows, bad = [], []
    for at in range(4, size + 4, RECORD):
        row = data[at:at + RECORD]
        code = row[2:26].split(b"\x00")[0]
        time = decode_time(struct.unpack("<I", row[27:31])[0])
        if not time or not re.match(rb"^[\x21-\x7e]{1,24}$", code):
            bad.append("Damaged record: " + row.hex())
            continue
        rows.append({"code": code.decode(), "time": time, "status": str(row[31]), "verify": str(row[26]), "work_code": ""})
    if len(bad) * 20 > len(rows) + len(bad):  # more than a stray one: another record form that only looks like this one
        raise DeviceError(other)
    return rows, bad
