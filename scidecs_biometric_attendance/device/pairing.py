# -*- coding: utf-8 -*-
"""Turn a row of punches into check-ins and check-outs. No Odoo in here: the same punches always give the same result.

There is no border between days. A session starts with a punch and lasts at most ``longest`` hours, so a night shift
needs no special setting.
"""
from collections import namedtuple
from datetime import timedelta

Punch = namedtuple("Punch", "time id direction")  # direction: "in", "out" or None
# end: None while the attendance is still open in Odoo
Block = namedtuple("Block", "start end id")

FIRST_LAST, EVERY, DIRECTION = "first_last", "every", "direction"


class Session:
    __slots__ = ("start", "end", "in_id", "out_id", "problem", "extra", "repeats")

    def __init__(self, start, in_id=None):
        self.start, self.in_id = start, in_id
        self.end = self.out_id = self.problem = None
        self.extra, self.repeats = [], []

    @property
    def key(self):
        return self.in_id or self.out_id

    def close(self, punch):
        if self.out_id:
            self.extra.append(self.out_id)
        self.end, self.out_id = punch.time, punch.id


class Result:
    def __init__(self):
        self.sessions = []
        self.covered = {}   # punch id -> id of the attendance it falls into
        self.closes = {}    # id of an attendance left open in Odoo -> punch that ends it
        self.earlier = []   # double taps that belong to the session before the first punch


def pair(punches, mode, repeat, longest, now, blocks=(), last=None, missing_hours=0):
    """punches: Punch, any order. repeat, longest: timedelta. blocks: attendances that must stay as they are.
    last: time of the last counted punch before the first one, to recognise a double tap."""
    result, current, last_direction = Result(), None, None
    fixed = sorted((b for b in blocks if b.end), key=lambda b: b.start)
    left_open = sorted((b for b in blocks if not b.end), key=lambda b: b.start)

    def finish(session):
        if session and not session.end:
            session.problem = "missing_out"

    for punch in sorted(punches, key=lambda p: (p.time, p.id)):
        time, direction = punch.time, punch.direction if mode == DIRECTION else None
        if last and time - last <= repeat and direction == last_direction:
            if current:
                current.repeats.append(punch.id)
                continue
            if not result.sessions:
                result.earlier.append(punch.id)
                continue
        inside = next((b for b in fixed if b.start <= time <= b.end), None)
        if inside:
            finish(current)
            current, last, last_direction = None, None, None
            result.covered[punch.id] = inside.id
            continue
        if current and (time > current.start + longest or any(current.start < b.start < time for b in fixed)):
            finish(current)
            current = None
        if not current and left_open and direction != "in":
            block = next((b for b in left_open if b.start < time <= b.start + longest), None)
            if block and time - block.start <= repeat:
                result.covered[punch.id] = block.id  # checked in with Odoo and at the device
                continue
            if block:
                if block.id in result.closes:
                    result.covered[result.closes[block.id]] = block.id
                result.closes[block.id] = punch.id
                if mode != FIRST_LAST:
                    left_open.remove(block)
                    fixed.append(Block(block.start, time, block.id))
                last, last_direction = time, direction
                continue
        last, last_direction = time, direction
        starts = not current or (mode != FIRST_LAST and bool(current.end))
        if direction == "in":
            starts = True
        elif direction == "out" and starts:
            # An exit without an entry
            finish(current)
            current = Session(time)
            current.end, current.out_id, current.problem = time, punch.id, "missing_in"
            result.sessions.append(current)
            continue
        if starts:
            finish(current)
            current = Session(time, punch.id)
            result.sessions.append(current)
        else:
            current.close(punch)
    if current and not current.end and now > current.start + longest:
        current.problem = "missing_out"

    # Without a check-out no hours are made up, unless the rule gives a fixed number
    starts = sorted([s.start for s in result.sessions] + [b.start for b in fixed + left_open])
    for session in result.sessions:
        if session.problem == "missing_out":
            end = session.start + min(timedelta(hours=missing_hours or 0), longest)
            session.end = min([end] + [s for s in starts if s > session.start])
    return result
