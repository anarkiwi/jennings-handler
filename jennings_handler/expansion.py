"""The expansion port and the datasette of a debugger session: a cartridge attached and reset
(vagrant-moses ``Machine.attach_cartridge``), a tape inserted on a booted C64
(``insert_tape``), their state, and the freeze button and tape keys, which a replay cannot
repeat, so the session's reverse history starts anew after each."""

from __future__ import annotations

from awhbitahl import freerun
from vagrant_moses import kernal
from vagrant_moses import memmap as mm
from vagrant_moses.machine import Machine
from vagrant_moses.roms import RomFetchError

from . import media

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
    bytes (None for none). The session gives ``m``, ``_drop`` and ``_checkpoints``."""

    cart = False
    tape = None
    cps = None
    m = None

    def _drop(self):
        raise NotImplementedError

    def _checkpoints(self, machine):
        raise NotImplementedError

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
        m = Machine(ntsc=img.header.get("clock") == "NTSC", roms=roms)
        try:
            if img.kind == media.CRT:
                m.attach_cartridge(img.crt)
                m.reset(m[mm.CPU_RESET_VECTOR] | m[mm.CPU_RESET_VECTOR + 1] << 8)
                m.run(m.cycle + 1, boundary=True)
            else:
                kernal.boot(m)
                m.insert_tape(img.tap)
        except (ValueError, NotImplementedError) as e:
            raise SessionError("%s: %s" % (what, e)) from e
        s = cls(m, roms, **kw)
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
        """Press the cartridge's freeze button (:meth:`_host`)."""
        self.cart_state()
        self._host(lambda m: m.cartridge_freeze())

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
        """Press ``play`` or ``stop``, or ``rewind`` (:data:`TAPE_KEYS`; :meth:`_host`)."""
        self.tape_state()
        if key not in TAPE_KEYS:
            raise SessionError("no tape key %r: one of %s" % (key, ", ".join(TAPE_KEYS)))
        tape = self.tape

        def rewind(m):
            m.eject_tape()
            m.insert_tape(tape)

        acts = {"play": lambda m: m.tape_play(), "stop": lambda m: m.tape_stop(), "rewind": rewind}
        self._host(acts[key])

    def _host(self, act):
        """Do ``act(machine)`` to the live machine where it stands; a replay cannot repeat
        it, so the reverse history and ``who`` start anew from here."""
        self._drop()
        try:
            act(self.m)
        except ValueError as e:
            raise SessionError(str(e)) from e
        if self.cps is not None:
            self.cps = self._checkpoints(self.m)
