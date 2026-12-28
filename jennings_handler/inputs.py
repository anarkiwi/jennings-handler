"""``--keys``, ``--joy``, ``--restore`` and ``--freeze``: the inputs a run or a debugger
session takes, as vagrant-moses input events (``vagrant_moses.inputs``) timed in frames from
the run's start, then placed in cycles by the image's clock (``freerun.frame_cycles``)."""

from __future__ import annotations

import argparse
import re

from vagrant_moses import freerun
from vagrant_moses import inputs as vm

__all__ = [
    "DIRS",
    "KEY_GAP",
    "KEY_HOLD",
    "chord",
    "cycles",
    "freeze",
    "joy",
    "keys",
    "options",
    "restore",
    "scheduled",
]

#: Frames each typed key is held down.
KEY_HOLD = 3
#: Frames between one typed key's release and the next key.
KEY_GAP = 3
#: The joystick directions ``--joy`` names, as vagrant-moses joystick bits.
DIRS = {
    "up": vm.JOY_UP,
    "down": vm.JOY_DOWN,
    "left": vm.JOY_LEFT,
    "right": vm.JOY_RIGHT,
    "fire": vm.JOY_FIRE,
}
_RETURN = re.compile(r"\\r|\{return\}", re.IGNORECASE)


def _frame(text):
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a frame: %r" % text) from None
    if n < 0:
        raise argparse.ArgumentTypeError("a frame is at least 0: %r" % text)
    return n


def _checked(events):
    try:
        return vm.normalise(events)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def keys(text):
    """Events of ``FRAME:TEXT``: ``TEXT`` typed as PETSCII from ``FRAME`` (vagrant-moses
    ``key_events``, each key held :data:`KEY_HOLD` frames, :data:`KEY_GAP` apart), ``\\r`` or
    ``{return}`` a RETURN."""
    at, sep, typed = text.partition(":")
    if not sep or not typed:
        raise argparse.ArgumentTypeError("not FRAME:TEXT: %r" % text)
    try:
        codes = vm.petscii(_RETURN.sub("\r", typed))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    return _checked(vm.key_events(codes, _frame(at), KEY_HOLD, KEY_GAP))


def chord(text):
    """Schedule a named matrix chord in frames."""
    try:
        start, hold, names = text.split(":", 2)
        return _checked(vm.chord_events(names.split("+"), _frame(start), _frame(hold)))
    except (ValueError, KeyError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def joy(text):
    """Events of ``FRAME:PORT:DIRS``: joystick ``PORT`` holds the comma list ``DIRS`` of
    :data:`DIRS` from ``FRAME`` on; an empty list releases it."""
    parts = text.split(":")
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("not FRAME:PORT:DIRS: %r" % text)
    at, port, dirs = parts
    names = [d.strip().lower() for d in dirs.split(",") if d.strip()]
    bad = [d for d in names if d not in DIRS]
    if bad:
        raise argparse.ArgumentTypeError(
            "no direction %s: one of %s" % (", ".join(bad), ", ".join(DIRS))
        )
    try:
        port = int(port)
    except ValueError:
        raise argparse.ArgumentTypeError("not a joystick port: %r" % port) from None
    bits = 0
    for d in names:
        bits |= DIRS[d]
    return _checked([(_frame(at), "joy", port, bits)])


def restore(text):
    """Events of ``FRAME``: RESTORE pressed at ``FRAME`` and released a frame later."""
    at = _frame(text)
    return _checked([(at, "restore", True), (at + 1, "restore", False)])


def freeze(text):
    """Events of ``FRAME``: the cartridge's freeze button pressed at ``FRAME``."""
    return _checked([(_frame(text), "freeze")])


def options(group):
    """``--keys``, ``--joy``, ``--restore`` and ``--freeze`` on ``group``, all into one list
    ``inputs`` of events timed in frames."""
    group.set_defaults(inputs=[])
    for flag, fn, metavar, what in (
        ("--chord", chord, "FRAME:HOLD:KEY+KEY", "hold a named chord for HOLD frames"),
        ("--keys", keys, "FRAME:TEXT", "type TEXT from FRAME (\\r or {return} is RETURN)"),
        (
            "--joy",
            joy,
            "FRAME:PORT:DIRS",
            "joystick PORT holds DIRS (comma list of up, "
            "down, left, right, fire; empty releases) from FRAME",
        ),
        ("--restore", restore, "FRAME", "press RESTORE at FRAME"),
        ("--freeze", freeze, "FRAME", "press the cartridge's freeze button at FRAME"),
    ):
        group.add_argument(
            flag,
            dest="inputs",
            type=fn,
            action="extend",
            metavar=metavar,
            help="%s; frames count from the run's start (repeatable)" % what,
        )


def cycles(events, ntsc, start=0):
    """``events`` timed in frames as machine cycles from ``start``, a frame of the clock
    ``ntsc`` names long."""
    per = freerun.frame_cycles(ntsc)
    return [(start + at * per, kind, *args) for at, kind, *args in events]


def scheduled(events, ntsc):
    """``events`` timed in frames as vagrant-moses' ``freerun`` takes them: a freeze in frames,
    every other event in machine cycles (:func:`cycles`)."""
    return [e if e[1] == "freeze" else cycles([e], ntsc)[0] for e in events]
