"""The expansion port and the datasette of a debugger session: a cartridge attached and reset
(vagrant-moses ``Machine.attach_cartridge``), a tape inserted on a booted C64
(``insert_tape``), their state, and replayable freeze and tape controls."""

from __future__ import annotations

from collections import Counter
from typing import Optional

from awhbitahl import freerun
from jennings.replay import Checkpoints
from vagrant_moses import kernal
from vagrant_moses.machine import Machine
from vagrant_moses.roms import RomFetchError

from . import media
from .load import is_ntsc

__all__ = ["CART_CHIPS", "Expansion", "SessionError", "TAPE_KEYS"]

#: The chips of a watch hit on the cartridge's windows or an unconnected Ultimax page.
CART_CHIPS = ("roml", "romh", "open")
#: The tape keys: ``rewind`` puts the tape back at its start, its keys released.
TAPE_KEYS = ("play", "stop", "rewind")
_IO_PAGE = 0xD


class SessionError(RuntimeError):
    """A session that cannot be built or a request it cannot answer."""


class Expansion:
    """A session's cartridge and tape: ``cart`` whether one is attached, ``tape`` the TAP's
    bytes (None for none), and the freeze and tape controls a replay repeats. The session gives
    ``m`` and ``cps``."""

    m: Machine
    cps: Optional[Checkpoints]

    def __init__(self, machine):
        self.cart, self.tape = machine.cart_state() is not None, None
        self._set_controls()

    def _set_controls(self, scheduled=(), immediate=True):
        """Take ``scheduled`` as the controls so far, as :attr:`controls` gives them; not
        ``immediate`` where the machine stands as a replay left it."""
        self._controls = list(map(tuple, scheduled))
        self._reversed_at = None if immediate else self.m.cycle

    @classmethod
    def from_media(cls, img, stub=False, **kw):
        """A session on a cartridge image, attached and reset, its first instruction the
        reset vector's; or on a tape image, booted to ``READY`` with the tape inserted."""
        what = "a cartridge" if img.kind == media.CRT else "a tape"
        if stub:
            raise SessionError("--stub: %s needs the real ROMs" % what)
        try:
            roms = freerun.real_roms()
        except RomFetchError as e:
            raise SessionError("no ROMs: %s" % e) from e
        m = Machine(ntsc=is_ntsc(img), roms=roms)
        try:
            if img.kind == media.CRT:
                m.attach_cartridge(img.crt)
                m.reset()
            else:
                kernal.boot(m)
                m.insert_tape(img.tap)
        except (ValueError, NotImplementedError) as e:
            raise SessionError("%s: %s" % (what, e)) from e
        s = cls(m, roms, **kw)  # pylint: disable=too-many-function-args
        s.tape = getattr(img, "tap", None)
        return s

    def _cart_page(self, addr):
        """Whether the C64 reads ``addr`` from the cartridge now: its windows, or an
        unconnected Ultimax page."""
        page = addr >> 12
        return self.cart and page != _IO_PAGE and self.m.pages[page] is None

    def cart_state(self):
        """The cartridge's state (vagrant-moses ``Machine.cart_state``)."""
        if not self.cart:
            raise SessionError("no cartridge: debug a .crt")
        return self.m.cart_state()

    def bank(self):
        """The bank the cartridge's windows show now."""
        return self.cart_state()["bank"]

    def freeze(self):
        """Press the cartridge's freeze button."""
        self.cart_state()
        try:
            self.m.cartridge_freeze()
        except ValueError as e:
            raise SessionError(str(e)) from e
        self._remember(("freeze",))

    def tape_state(self):
        """``{button, position, length, motor}`` of the datasette, in pulses."""
        if self.tape is None:
            raise SessionError("no tape: debug a .tap")
        m = self.m
        return {
            "button": m.tape_button,
            "position": m.tape_position,
            "length": m.tape_length,
            "motor": m.tape_motor,
        }

    def tape_key(self, key):
        """Press play or stop, or rewind to pulse zero with the keys released."""
        self.tape_state()
        if key not in TAPE_KEYS:
            raise SessionError("no tape key %r: one of %s" % (key, ", ".join(TAPE_KEYS)))
        if key == "rewind":
            self.m.tape_stop()
            self.m.tape_seek(0)
            self._remember(("tape", "stop"), ("tape", "seek", 0))
        else:
            (self.m.tape_play if key == "play" else self.m.tape_stop)()
            self._remember(("tape", key))

    def tape_seek(self, pulse):
        """Position the head at a pulse boundary, leaving the keys alone."""
        if not 0 <= pulse <= self.tape_state()["length"]:
            raise SessionError("tape pulse out of range: %d" % pulse)
        self.m.tape_seek(pulse)
        self._remember(("tape", "seek", pulse))

    @property
    def controls(self):
        now = self.m.cycle
        return {"scheduled": self._controls.copy(), "immediate": self._reversed_at != now}

    def schedule_controls(self, controls):
        """Reconstruct scheduled controls and the starting checkpoint digest."""
        events = list(map(tuple, controls["scheduled"]))
        if events:
            self.m.schedule_inputs(events)
            self._controls.extend(events)
            self.cps.checkpoint()

    def apply_controls(self, controls):
        """Direct host changes at the final boundary precede that cycle's inputs."""
        now = self.m.cycle
        if not controls["immediate"]:
            self._reversed_at = now
            return
        current = [event for event in self._controls if event[0] == now]
        if current:
            _unschedule(self.m, current)
        for _, kind, *args in current:
            if kind == "freeze":
                self.m.cartridge_freeze()
            elif args[0] == "seek":
                self.m.tape_seek(args[1])
            elif args[0] == "play":
                self.m.tape_play()
            else:
                self.m.tape_stop()

    def _remember(self, *actions):
        """Schedule host controls on each saved replay base in command order."""
        if self.cps is None:
            return
        events = [(self.m.cycle, *action) for action in actions]
        abandoned = []
        cut = self.m.cycle + int(self._reversed_at != self.m.cycle)
        self._reversed_at = None
        while self._controls and self._controls[-1][0] >= cut:
            abandoned.append(self._controls.pop())
        if abandoned:
            _unschedule(self.m, abandoned)
        self._controls.extend(events)
        for i, cp in enumerate(self.cps.saved):
            if abandoned:
                _unschedule(cp.state, abandoned)
            cp.state.schedule_inputs(events)
            self.cps.saved[i] = cp._replace(digest=cp.state.digest())


def _unschedule(machine, abandoned):
    """Remove later interactive events, preserving scripted events at the same cycle."""
    removed = Counter(abandoned)
    keep = []
    for event in reversed(machine.inputs):
        if removed[event]:
            removed[event] -= 1
        else:
            keep.append(event)
    machine.clear_inputs()
    machine.schedule_inputs(keep[::-1])
