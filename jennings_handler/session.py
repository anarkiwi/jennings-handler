"""A debugger session on vagrant-moses' C64 ``Machine``: runs and steps at instruction
boundaries, native breakpoints and watchpoints, who-wrote-this by its SMC ``Recorder``, reverse
execution by jennings' ``Checkpoints`` over ``clone()`` and ``digest()``, and a profile. Drives,
a cartridge and a tape (:mod:`.expansion`) are attached before the first checkpoint; each
drive's CPU is debugged as the C64's, in its model's dejennings ``space``."""

from __future__ import annotations

from typing import NamedTuple, Optional

import numpy as np
from awhbitahl import freerun, peripherals
from dejennings.space import space as address_space
from jennings.replay import Checkpoints, Nondeterministic
from tqdm import tqdm
from vagrant_moses import kernal, smc, vsf
from vagrant_moses import memmap as mm
from vagrant_moses import roms as vroms
from vagrant_moses.machine import Machine
from vagrant_moses.program import R, Program, peekable
from vagrant_moses.roms import RomFetchError

from . import inputs as timed
from . import media, run
from .drivecpu import drive_names, drive_step, drop_all, next_pcs, tag
from .expansion import CART_CHIPS, Expansion, SessionError
from .expr import Expr

__all__ = [
    "Profile",
    "Session",
    "SessionError",
    "Stop",
    "VIEWS",
    "DriveWho",
    "Who",
    "names",
]

#: The memory views: as the CPU sees it under ``$01``, RAM, the ROMs, the I/O chips.
VIEWS = ("cpu", "ram", "rom", "io")
#: The cycles one instruction may take, stalls included.
STEP_BUDGET = 1 << 16
#: Checkpoints kept besides the session's start.
KEEP = 256
#: Rows the ``who`` recorder keeps per take beyond one per cycle.
MARGIN = 256
#: Names a condition reads; ``value``, ``old``, ``addr`` and ``wpc`` are a watched access's.
NAMES = ("a", "x", "y", "sp", "p", "pc", "cycle", "frame", "line", "lc", "port", "bank")
ACCESS_NAMES = ("value", "old", "addr", "wpc")
#: The kinds of watchpoint: reads, writes or both.
KINDS = ("r", "w", "rw")
FUNCTIONS = VIEWS
_JSR = 0x20
_NAMED = {**vroms.BASIC_ROUTINES, **vroms.KERNAL_ROUTINES}
#: Where a write's ``old`` is the RAM byte under the chip, not the byte it replaced.
NO_OLD = ("sid", "io1", "io2")
_NO_OLD = np.isin(smc.TARGETS, NO_OLD)


class Stop(NamedTuple):
    """Why a command stopped (``step``, ``break``, ``watch``, ``done``, ``limit``, ``jam``,
    ``back``, ``start``), the cycle and pc there of the CPU it reports on, and the detail;
    ``unit`` that CPU's drive (None for the C64's), its cycle the drive's own clock; ``bank``
    the cartridge bank a watched access reached or the C64's pc lies in, else None."""

    reason: str
    cycle: int
    pc: int
    detail: str = ""
    unit: Optional[int] = None
    bank: Optional[int] = None


class Who(NamedTuple):
    """The owner of RAM byte ``addr`` since the session's start (``smc.Writer``, None for
    none or an I/O register) and the latest writes to it (``smc.WRITE_FIELDS`` rows),
    ``dropped`` the older ones not kept. ``target`` names where each row landed
    (``smc.TARGETS``); a row's ``old`` is unknown where :func:`known_old` is false."""

    addr: int
    writer: object
    writes: np.ndarray
    dropped: int
    target: np.ndarray


class DriveWho(NamedTuple):
    """The writes to drive ``unit``'s byte ``addr`` since the session's start, the latest
    ``writes`` (vagrant-moses ``Stop`` watch hits: ``pc``, ``value``, ``old``, ``cycle`` in the
    drive's clock, ``chip`` and ``dummy``) and ``dropped`` the older ones not kept."""

    unit: int
    addr: int
    writes: list
    dropped: int


class Profile(NamedTuple):
    """Cycles of a run by routine (``{entry: (cycles, calls)}``, ``None`` the routine the run
    began in) and by raster line of each instruction's decode (``{line: {entry: cycles}}``)."""

    cycles: int
    routines: dict
    lines: dict


class _Break(NamedTuple):
    pc: int
    cond: Optional[Expr]
    unit: Optional[int] = None


class _Watch(NamedTuple):
    lo: int
    hi: int
    cond: Optional[Expr]
    kind: str = "w"
    dummy: bool = False
    unit: Optional[int] = None


def known_old(target):
    """Whether rows landing on ``target`` (``smc.TARGETS`` indices) have their ``old``: all
    but SID and the I/O expansion areas, whose ``old`` is the RAM byte under them."""
    return ~_NO_OLD[np.asarray(target, np.int64)]


def names(addr):
    """The routine name of a ROM entry (vagrant-moses ``roms`` routine names), else None."""
    return _NAMED.get(addr)


def condition(text, access=False):
    """The :class:`~jennings_handler.expr.Expr` of a condition (None for none); with
    ``access``, a watchpoint's, which also reads :data:`ACCESS_NAMES`."""
    if not text:
        return None
    return Expr(text, NAMES + (ACCESS_NAMES if access else ()), FUNCTIONS)


class Session(Expansion):
    """A machine under debug, its C64 and the drives on its serial bus (``drives``).

    Checkpoints are kept every ``interval`` cycles where no CPU owes a stop; ``cpu`` is the
    CPU commands act on (None the C64's, else a drive unit; :meth:`select`).
    """

    # pylint: disable=too-many-instance-attributes,too-many-public-methods

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def __init__(
        self, machine, roms=None, interval=None, keep=KEEP, progress=False, inputs=(), drives=()
    ):
        self.roms = dict(roms or {})
        self.interval = interval or freerun.frame_cycles(machine.ntsc)
        self.keep, self.progress = keep, progress
        self.breaks, self.watches = {}, []
        self.units = {unit: model for unit, model, _ in drives}
        self.cpu = None
        self.cart, self.tape = machine.cart_state() is not None, None
        self._live, self.cps, self.refused = machine, None, None
        try:
            peripherals.attach(machine, drives)
        except (ValueError, RomFetchError, NotImplementedError) as e:
            raise SessionError("drives: %s" % e) from e
        if inputs:
            try:
                machine.schedule_inputs(timed.cycles(inputs, machine.ntsc, machine.cycle))
            except ValueError as e:
                raise SessionError("inputs: %s" % e) from e
        try:
            self.cps = self._checkpoints(machine)
        except RuntimeError as e:
            self.refused = str(e)
        self._armed, self._wids, self._bids = None, None, {}

    def _checkpoints(self, machine):
        """Checkpoints of ``machine`` from where it stands, the first kept."""
        return Checkpoints(
            machine, self.interval, self.keep, self.progress or None, run=_boundary, pin_first=True
        )

    @property
    def m(self):
        """The live machine (a replay replaces it)."""
        return self._live if self.cps is None else self.cps.machine

    # Building

    @classmethod
    def from_image(cls, img, stub=False, song=None, **kw):
        """A session on a dejennings ``Image``, booted with the real ROMs or ``stub``'s.

        Entered as ``--run`` enters it; a VICE snapshot with chip state resumes with it; a
        cartridge or a tape as :meth:`from_media` starts it.
        """
        if img.kind in (media.CRT, media.TAP):
            return cls.from_media(img, stub, **kw)
        ntsc = img.header.get("clock") == "NTSC"
        try:
            roms = vroms.rom_less() if stub else freerun.real_roms()
        except RomFetchError as e:
            raise SessionError("no ROMs: %s (try --stub)" % e) from e
        regs, port = _entry(img, song)
        chips = None if stub or img.entries.get(regs["pc"]) != "pc" else run.chips(img)
        if chips is not None:
            ram = np.asarray(img.mem, np.uint8)[:0x10000].tobytes()
            m = vsf.machine(chips, ram, regs, roms)
            m.run(m.cycle + 1, boundary=True)
            return cls(m, roms, **kw)
        m = Machine(ntsc=ntsc, roms=roms)
        if stub:
            _place(m, img)
            m.reset((regs["pc"] - 1) & 0xFFFF)
            m.run_program(Program(STEP_BUDGET).step(1))
        else:
            kernal.boot(m)
            _place(m, img)
        if img.kind == "psid":
            freerun.mask(m)
        _enter(m, regs, port, push=img.entries.get(regs["pc"]) != "pc")
        return cls(m, roms, **kw)

    # The current CPU

    def select(self, unit):
        """Make the C64's CPU (``unit`` None) or attached drive ``unit``'s the current one."""
        if unit is not None and unit not in self.units:
            have = ", ".join(map(str, sorted(self.units))) or "none"
            raise SessionError("no drive %d attached (drives: %s)" % (unit, have))
        self.cpu = unit

    # State

    @property
    def cycle(self):
        return self.m.cycle

    @property
    def pc(self):
        """The current CPU's pc."""
        return self._pc(self.cpu)

    def _pc(self, unit):
        return self.m.mpu.pc if unit is None else self.m.drive_cpu(unit)[0]

    def _clock(self, unit):
        return self.m.cycle if unit is None else self.m.drive_cpu(unit)[6]

    def regs(self):
        """``{a, x, y, sp, p, pc, cycle}`` of the current CPU, ``cycle`` in its own clock.

        The C64's also has ``port`` and ``port_dir``.
        """
        if self.cpu is not None:
            pc, a, x, y, sp, p, cycle = self.m.drive_cpu(self.cpu)
            return {"a": a, "x": x, "y": y, "sp": sp, "p": p, "pc": pc, "cycle": cycle}
        r = self.m.mpu
        return {
            "a": r.a,
            "x": r.x,
            "y": r.y,
            "sp": r.sp,
            "p": r.p,
            "pc": r.pc,
            "port": self.m.port_data,
            "port_dir": self.m.port_dir,
            "cycle": self.m.cycle,
        }

    def beam(self, cycle=None):
        """``(frame, line, line_cycle)`` of the beam at ``cycle`` (default the decode now)."""
        f, line, lc = self.m.beam(self._decode_cycle() if cycle is None else cycle)
        return int(f), int(line), int(lc)

    def _decode_cycle(self):
        return self.m.cycle - 1

    def peek(self, addr, view="cpu", unit=...):
        """The byte at ``addr`` in ``view`` of CPU ``unit`` (default the current one), or None.

        None where the view has none (no ROM, a chip with no side-effect-free read). A drive's
        ``ram``, ``rom`` and ``io`` are the parts its model's dejennings ``space`` names so.
        """
        # pylint: disable=too-many-return-statements
        addr &= 0xFFFF
        if view not in VIEWS:
            raise SessionError("no view %r: one of %s" % (view, ", ".join(VIEWS)))
        unit = self.cpu if unit is ... else unit
        if unit is not None:
            if view != "cpu" and address_space(self.units[unit]).region(addr, 0) != view:
                return None
            return self.m.drive_read(unit, addr, 1)[0]
        if view == "ram":
            return self.m.ram[addr]
        if view == "rom":
            return self._rom(addr)
        if view == "io":
            return self._io(addr)
        kind = int(mm.region(addr, self.m.bits | 0x30))
        if addr < 2:
            return self.m.port_dir if addr == 0 else self.m.port_data
        if self._cart_page(addr):
            return self.m[addr]
        if kind == mm.RAM:
            return self.m.ram[addr]
        if kind == mm.IO:
            return self._io(addr)
        return self._rom(addr)

    def _rom(self, addr):
        for base, data in self.roms.items():
            if base <= addr < base + len(data):
                return data[addr - base]
        return None

    def _io(self, addr):
        if not mm.IO_BASE <= addr <= mm.IO_LAST or not peekable(addr):
            return None
        out = self.m.run_program(Program(0).ldio(R[0], addr).out(R[0]))
        return out.outputs[0]

    def mem(self, addr, n=16, view="cpu"):
        """``n`` bytes of the current CPU's ``view`` from ``addr`` (None where it has none)."""
        return [self.peek(addr + k, view) for k in range(n)]

    def image(self):
        """The current CPU's view as a uint8 [65536].

        The C64's with I/O read as the RAM under it; a drive's as its CPU reads it.
        """
        if self.cpu is not None:
            return np.frombuffer(self.m.drive_read(self.cpu, 0, 0x10000), np.uint8).copy()
        img = np.frombuffer(bytes(self.m.ram), np.uint8).copy()
        for lo, hi in mm.rom_ranges(self.m.bits | 0x30):
            if lo in self.roms:
                img[lo:hi] = np.frombuffer(bytes(self.roms[lo]), np.uint8)[: hi - lo]
        for lo in range(0, 0x10000, 0x1000):
            if self._cart_page(lo):
                img[lo : lo + 0x1000] = [self.m[a] for a in range(lo, lo + 0x1000)]
        return img

    def labels(self):
        """``{address: name}`` naming the current CPU's operands: a drive's; None for the C64."""
        return None if self.cpu is None else drive_names(self.units[self.cpu])

    def values(self, extra=None, unit=...):
        """The names a condition reads now on CPU ``unit`` (default the current one).

        Its registers and cycle; the beam and ``port`` are the C64's.
        """
        unit = self.cpu if unit is ... else unit
        frame, line, lc = self.beam()
        if unit is None:
            r = self.m.mpu
            v = {"a": r.a, "x": r.x, "y": r.y, "sp": r.sp, "p": r.p, "pc": r.pc}
            v["cycle"] = self.m.cycle
        else:
            pc, a, x, y, sp, p, cycle = self.m.drive_cpu(unit)
            v = {"a": a, "x": x, "y": y, "sp": sp, "p": p, "pc": pc, "cycle": cycle}
        v.update({"frame": frame, "line": line, "lc": lc, "port": self.m.port_data})
        v["bank"] = self.m.cart_state()["bank"] if self.cart else -1
        v.update(extra or {})
        return v

    def evaluate(self, expr, extra=None, unit=...):
        """``expr`` (an :class:`Expr` or text) now on CPU ``unit``; unreadable memory is 0."""
        unit = self.cpu if unit is ... else unit
        if isinstance(expr, str):
            expr = condition(expr, access=bool(extra))
        calls = {view: (lambda a, view=view: self.peek(a, view, unit) or 0) for view in VIEWS}
        return expr(self.values(extra, unit), calls)

    # Breakpoints and watchpoints

    def break_at(self, pc, cond=None):
        """Stop before the current CPU executes ``pc`` when ``cond`` (text) holds."""
        pc &= 0xFFFF
        self.breaks[(self.cpu, pc)] = _Break(pc, condition(cond), self.cpu)

    def delete(self, pc=None):
        """Remove the current CPU's breakpoint at ``pc`` (every CPU's when None)."""
        if pc is None:
            self.breaks.clear()
        elif self.breaks.pop((self.cpu, pc & 0xFFFF), None) is None:
            raise SessionError("no breakpoint %sat $%04X" % (tag(self.cpu), pc))

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def watch(self, lo, hi=None, cond=None, kind="w", dummy=False):
        """Stop after the current CPU reads (``r``), writes (``w``) or either (``rw``) lo..hi.

        When ``cond`` holds over the access's ``value``, ``old``, ``addr`` and ``wpc``; a read,
        or a C64 store to SID or I/O expansion, has no ``old``. Dummies only with ``dummy``.
        """
        hi = lo if hi is None else hi
        if not 0 <= lo <= hi <= 0xFFFF:
            raise SessionError("bad watch range $%04X-$%04X" % (lo, hi))
        if kind not in KINDS:
            raise SessionError("bad watch kind %r: one of %s" % (kind, ", ".join(KINDS)))
        self.watches.append(_Watch(lo, hi, condition(cond, access=True), kind, dummy, self.cpu))
        self._wids = None

    def unwatch(self):
        """Remove every watchpoint, on every CPU."""
        self.watches.clear()
        self._wids = None

    def _arm(self, pcs):
        """Set the watchpoints and a breakpoint on each ``(unit, pc)`` of ``pcs`` on the live
        machine, once per machine and change; setting watchpoints anew drops waiting hits."""
        m = self.m
        if self._armed is not m:
            self._armed, self._wids, self._bids = m, None, {}
        if self._wids is None:
            _clear_watches(m, self.units)
            self._wids = {(w.unit, _set_watch(m, w)): w for w in self.watches}
        for key in set(self._bids) - pcs:
            _clear_break(m, key[0], self._bids.pop(key))
        for key in pcs - set(self._bids):
            self._bids[key] = _set_break(m, *key)

    def _disarm(self):
        """Clear the live machine's breakpoints and watchpoints; the next run sets them."""
        self._arm(set())
        _clear_watches(self.m, self.units)
        self._armed = None

    # Checkpoints

    def _reverse(self, what):
        """The checkpoints, for ``what``; a machine that refuses ``clone()`` has none."""
        if self.cps is None:
            raise SessionError("no %s: the machine refuses clone() (%s)" % (what, self.refused))
        return self.cps

    def _quiet(self):
        """Whether a checkpoint here replays: no CPU owes a stop and no drive stands at one
        behind where a run with no stops leaves it."""
        m = self.m
        hit = m.last_stop
        if hit is not None and hit.unit is not None:
            return False
        units = (None, *self.units)
        return all(not m.pending_hits(u) and m.pending_break(u) is None for u in units)

    def _mark(self):
        due = self.cps is not None and self.m.cycle - self.cps.saved[-1].cycle >= self.interval
        if due and self._quiet():
            self.cps.checkpoint()

    def _stop(self, reason, detail="", unit=..., bank=...):
        unit = self.cpu if unit is ... else unit
        self._mark()
        pc = self._pc(unit)
        if bank is ...:
            bank = self.bank() if unit is None and self._cart_page(pc) else None
        return Stop(reason, self._clock(unit), pc, detail, unit, bank)

    def _drop(self):
        drop_all(self.m, self.units)

    def _step1(self):
        """Execute one C64 instruction, passing over every CPU's hits; False when it jams.

        A drive's stop behind the C64 ends a run before it moves, so the run goes on.
        """
        m = self.m
        start = m.cycle
        while True:
            self._drop()
            m.run(start + 1, boundary=True)
            if m.cycle > start or m.jammed:
                break
        self._drop()
        return not m.jammed

    # Forward

    def step(self, n=1):
        """Execute ``n`` instructions of the current CPU (an interrupt entry is not one)."""
        for _ in range(n):
            if self.cpu is not None:
                if not drive_step(self.m, self.cpu, self.m.cycle + STEP_BUDGET, self._drop):
                    return self._stop("limit")
            elif not self._step1():
                return self._stop("jam")
            self._mark()
        return self._stop("step")

    def next(self, n=1, limit=None):
        """Step over: a ``JSR`` runs until it returns to the next instruction at its stack
        height; any other instruction is stepped. Breakpoints and watchpoints stop it."""
        stop = None
        for _ in range(n):
            if self.peek(self.pc) != _JSR:
                stop = self.step()
                continue
            ret = (self.pc + 3) & 0xFFFF
            extra = {(self.cpu, ret): self._sp_at_or_above(self.regs()["sp"])}
            stop = self._go(limit, extra=extra, done="step")
            if stop.reason != "step":
                return stop
        return stop

    def _sp_at_or_above(self, sp0):
        if self.cpu is None:
            return _at_or_above(self.m, sp0)
        m, unit = self.m, self.cpu
        return lambda: m.drive_cpu(unit)[4] >= sp0

    def finish(self, limit=None):
        """Step out: run until the stack is above its height now, as the current routine's
        ``RTS`` (or ``RTI``) leaves it; one instruction at a time."""
        sp0, unit, m = self.regs()["sp"], self.cpu, self.m
        if unit is None:
            return self._go(limit, until=lambda: m.mpu.sp > sp0, done="step")
        return self._go(limit, until=lambda: m.drive_cpu(unit)[4] > sp0, done="step")

    def run_to(self, addr, limit=None):
        """Run until the current CPU is about to execute ``addr``."""
        return self._go(limit, extra={(self.cpu, addr & 0xFFFF): lambda: True}, done="done")

    def cont(self, limit=None):
        """Run until any CPU's breakpoint or watchpoint, a jam, or ``limit`` cycles pass."""
        return self._go(limit)

    def _go(self, limit=None, extra=None, until=None, done="done"):
        limit = self.interval * 100 if limit is None else limit
        end = self.m.cycle + limit
        self._arm(set(self.breaks) | set(extra or ()))
        starts = {u: self._clock(u) for u in self.units}
        pbar = tqdm(total=limit, disable=not self.progress, unit="cyc", unit_scale=True)
        try:
            while self.m.cycle < end:
                start = self.m.cycle
                chunk = min(end, start + self.interval)
                if until is None:
                    stop = self._chunk(chunk, extra or {}, done, starts)
                elif self.cpu is None:
                    stop = self._steps(chunk, until, done)
                else:
                    stop = self._dsteps(chunk, until, done)
                self._mark()
                pbar.update(self.m.cycle - start)
                if stop is not None:
                    return stop
        finally:
            pbar.close()
            self._arm(set(self.breaks))
        if not self._step1():
            return self._stop("jam")
        return self._stop("limit")

    def _chunk(self, end, extra, done, starts):
        """Run to ``end``: the stop at a hit or breakpoint (or ``extra`` ``(unit, pc)``) whose
        condition holds, or a jam; else None. A run passes over the breakpoint each CPU stands
        at when the command began (a drive's by its cycle in ``starts``)."""
        m = self.m
        while m.cycle < end:
            m.run(end, boundary=True)
            if m.jammed:
                return self._stop("jam")
            hit = m.last_stop
            if hit is None:
                continue
            if hit.reason != "break":
                stop = self._watched(hit)
            elif hit.unit is not None and starts.get(hit.unit) == hit.cycle:
                continue
            elif (hit.unit, hit.pc) in extra and extra[(hit.unit, hit.pc)]():
                return self._stop(done, unit=hit.unit)
            else:
                stop = self._broken(hit.unit)
            if stop is not None:
                return stop
        return None

    def _steps(self, end, until, done):
        """Run to ``end`` a C64 instruction at a time: the stop at a hit or breakpoint whose
        condition holds, once ``until()`` holds or at a jam, else None. ``until`` and the C64's
        breakpoints are checked at a decode once its hits are passed over."""
        m = self.m
        while m.cycle < end:
            before = m.cycle
            m.run(before + 1, boundary=True)
            if m.jammed:
                return self._stop("jam")
            hit = m.last_stop
            stop = self._watched(hit)
            if stop is None and hit is not None and hit.unit is not None:
                stop = self._broken(hit.unit) if hit.reason == "break" else None
            if stop is not None:
                return stop
            if m.cycle == before or not self._settled(hit):
                continue
            if until():
                return self._stop(done)
            stop = self._broken(None)
            if stop is not None:
                return stop
        return None

    def _dsteps(self, end, until, done):
        """:meth:`_steps` for the current drive, an instruction at a time by a breakpoint on
        each address its next instruction may start at (:func:`next_pcs`)."""
        m, unit = self.m, self.cpu
        while m.cycle < end:
            t0 = self._clock(unit)
            ids = [m.drive_breakpoint(unit, a) for a in next_pcs(m, unit)]
            try:
                stop = self._dnext(end, unit, t0)
            finally:
                for i in ids:
                    m.drive_clear_breakpoint(unit, i)
            if stop is not None or self._clock(unit) <= t0:
                return stop
            if until():
                return self._stop(done)
            stop = self._broken(unit)
            if stop is not None:
                return stop
        return None

    def _dnext(self, end, unit, t0):
        """Run until drive ``unit`` starts an instruction after its cycle ``t0`` owing no more
        stops there, or to ``end``: the stop at another CPU's breakpoint or any watch hit whose
        condition holds, or at a jam; else None."""
        m = self.m
        while m.cycle < end:
            m.run(end, boundary=True)
            if m.jammed:
                return self._stop("jam")
            hit = m.last_stop
            if hit is None:
                continue
            stop = self._watched(hit)
            if stop is not None:
                return stop
            if hit.unit == unit:
                if self._clock(unit) > t0 and self._settled(hit, unit):
                    return None
            elif hit.reason == "break":
                stop = self._broken(hit.unit)
                if stop is not None:
                    return stop
        return None

    def _settled(self, hit, unit=None):
        """Whether ``unit``'s decode the run stopped at owes no more stops: no hits wait, nor
        a breakpoint behind the hit ``hit``."""
        if hit is None or (hit.reason == "break" and hit.unit == unit):
            return True
        return not self.m.pending_hits(unit) and self.m.pending_break(unit) is None

    def _broken(self, unit):
        b = self.breaks.get((unit, self._pc(unit)))
        if b is None or (b.cond is not None and not self.evaluate(b.cond, unit=unit)):
            return None
        detail = tag(unit) + "$%04X" % b.pc + (" if %s" % b.cond.text if b.cond else "")
        return self._stop("break", detail, unit=unit)

    def _watched(self, hit):
        """The stop at watch hit ``hit`` (vagrant-moses ``Stop``; None for none or a
        breakpoint) when the condition of a watchpoint it met holds; else None."""
        if hit is None or hit.reason != "watch":
            return None
        known = hit.write and (hit.unit is not None or hit.chip not in NO_OLD)
        got = {"value": hit.value, "addr": hit.addr, "wpc": hit.pc}
        if known:
            got["old"] = hit.old
        for wid in hit.targets:
            w = self._wids[(hit.unit, wid)]
            if w.cond is None:
                return self._found(hit, known)
            if (known or "old" not in w.cond.reads) and self.evaluate(w.cond, got, hit.unit):
                return self._found(hit, known)
        return None

    def _found(self, hit, known):
        if not hit.write:
            what = "$%04X read $%02X" % (hit.addr, hit.value)
        else:
            was = "$%02X" % hit.old if known else "--"
            what = "$%04X = $%02X (was %s)" % (hit.addr, hit.value, was)
        if hit.unit is not None or hit.chip in CART_CHIPS:
            what += " " + hit.chip
        dummy = " (dummy)" if hit.dummy else ""
        detail = "%s%s by $%04X%s" % (tag(hit.unit), what, hit.pc, dummy)
        return self._stop("watch", detail, unit=hit.unit, bank=hit.bank)

    # Backward

    def back(self, n=1):
        """Undo ``n`` instructions of the current CPU; the start when fewer ran since it.

        Replayed from the latest checkpoint before the target, checked by the digests of the
        checkpoints it passes; a drive's target is reached by a drive breakpoint on it.
        """
        cps = self._reverse("reverse execution")
        if self.cpu is not None:
            return self._dback(cps, self.cpu, n)
        try:
            self._replay(cps.step_back, n)
        except ValueError:
            self._replay(cps.seek, cps.start)
            return self._stop("start")
        return self._stop("back")

    def _dback(self, cps, unit, n):
        here, now = self.m.cycle, self._clock(unit)
        for cp in reversed(cps.saved):
            m = cp.state.clone()
            if cp.cycle > here or m.drive_cpu(unit)[6] >= now:
                continue
            marks = self._dmarks(m, unit, now, here)
            if len(marks) >= n:
                self._replay(cps.seek, cp.cycle)
                cycle, pc = marks[-n]
                if cycle != self._clock(unit):
                    self._dreach(unit, cycle, pc, here)
                return self._stop("back")
        self._replay(cps.seek, cps.start)
        return self._stop("start")

    def _dmarks(self, m, unit, now, here):
        """``[(cycle, pc)]`` of each instruction start of drive ``unit`` on clone ``m`` before
        its cycle ``now``, stepping it there (:func:`_drive_step`)."""
        marks, end = [], here + STEP_BUDGET
        pbar = tqdm(total=now, disable=not self.progress, desc="drive %d" % unit, unit="cyc")
        pbar.update(m.drive_cpu(unit)[6])
        try:
            while True:
                pc, *_, cycle = m.drive_cpu(unit)
                if cycle >= now:
                    return marks
                marks.append((cycle, pc))
                if not drive_step(m, unit, end, lambda: drop_all(m, self.units)):
                    raise SessionError("replay of drive %d stopped short of the run" % unit)
                pbar.update(m.drive_cpu(unit)[6] - cycle)
        finally:
            pbar.close()

    def _dreach(self, unit, cycle, pc, here):
        """Run the live machine until drive ``unit`` stops at ``pc`` on its cycle ``cycle``."""
        m, end = self.m, here + STEP_BUDGET
        self._disarm()
        b = m.drive_breakpoint(unit, pc)
        try:
            while m.cycle < end and not m.jammed:
                self._drop()
                m.run(end, boundary=True)
                hit = m.last_stop
                if hit is not None and hit.unit == unit and hit.cycle == cycle:
                    return
        finally:
            m.drive_clear_breakpoint(unit, b)
        raise SessionError("replay of drive %d missed $%04X at cycle %d" % (unit, pc, cycle))

    def seek(self, cycle):
        """Go to the first C64 instruction boundary at or after ``cycle`` (back or forward)."""
        cps = self._reverse("reverse execution")
        if cycle == self.m.cycle:
            return self._stop("step")
        if cycle > self.m.cycle:
            self._disarm()
            cps.run(cycle)
            return self._stop("jam" if self.m.jammed else "step")
        if cycle <= cps.start:
            self._replay(cps.seek, cps.start)
            return self._stop("start")
        self._replay(cps.seek, cycle)
        return self._stop("back")

    def _replay(self, how, arg):
        try:
            how(arg)
        except Nondeterministic as e:
            raise SessionError("replay diverged from the run: %s" % e) from e

    # Who wrote this

    def who(self, addr, keep=16):
        """The last writer of ``addr`` and its latest ``keep`` writes since the start.

        A clone of the start replayed to now under an SMC recorder; on a drive, a
        :class:`DriveWho` replayed under a drive watchpoint on ``addr``.
        """
        addr &= 0xFFFF
        first = self._reverse("who").first()
        if self.cpu is not None:
            return self._dwho(first, addr, keep)
        tap = _recorder(first, [(addr, addr)], self.interval + MARGIN)
        log, n = np.zeros(0, smc.WRITE_FIELDS), 0
        for (got,) in _takes(tap, self.m.cycle, self.interval):
            n += len(got)
            log = _last(np.concatenate([log, got]), keep)
        target = np.asarray(smc.TARGETS)[log["target"].astype(np.int64)]
        return Who(addr, tap[0].writer(addr), log, n - len(log), target)

    def _dwho(self, m, addr, keep):
        unit, here = self.cpu, self.m.cycle
        now = self._clock(unit)
        m.drive_watchpoint(unit, addr, addr, "w", dummy=True)
        writes, n = [], 0
        pbar = tqdm(total=here - m.cycle, disable=not self.progress, unit="cyc", desc="who")
        try:
            while m.cycle < here:
                before = m.cycle
                m.run(here, boundary=True)
                pbar.update(m.cycle - before)
                hit = m.last_stop
                if hit is not None and hit.unit == unit and hit.cycle < now:
                    writes = (writes + [hit])[-keep:]
                    n += 1
        finally:
            pbar.close()
        return DriveWho(unit, addr, writes, n - len(writes))

    # Profile

    def profile(self, cycles):
        """Run ``cycles`` C64 cycles (breakpoints ignored) and attribute each instruction's
        cycles to the routine it ran in (by ``JSR`` target or interrupt entry) and its line."""
        if self.cpu is not None:
            raise SessionError("profile: the C64's CPU only (cpu c64)")
        m, start = self.m, self.m.cycle
        r = m.mpu
        rows = [(start - 1, r.pc, r.sp, 0)]
        ram = m.ram

        def hook(mc):
            sp = mc.mpu.sp
            pushed = ram[0x100 | ((sp + 1) & 0xFF)] | ram[0x100 | ((sp + 2) & 0xFF)] << 8
            rows.append((mc.cycle, mc.mpu.pc, sp, pushed))

        end = start + cycles
        pbar = tqdm(total=cycles, disable=not self.progress, unit="cyc", unit_scale=True)
        m.set_decode_hook(hook)
        try:
            while m.cycle < end and not m.jammed:
                before = m.cycle
                m.run(min(end, before + self.interval), boundary=True)
                self._mark()
                pbar.update(m.cycle - before)
        finally:
            m.set_decode_hook(None)
            pbar.close()
        self._stop("step")
        a = np.array(rows, np.int64)
        cyc = np.append(a[:, 0], m.cycle - 1)
        spent = np.diff(cyc)
        frames, calls = _frames(a[:, 1], a[:, 2], a[:, 3])
        _, line, _ = m.beam(a[:, 0])
        return _tally(spent, frames, calls, line, int(cyc[-1] - cyc[0]))


def _set_watch(m, w):
    if w.unit is None:
        return m.watchpoint(w.lo, w.hi, w.kind, dummy=w.dummy)
    return m.drive_watchpoint(w.unit, w.lo, w.hi, w.kind, dummy=w.dummy)


def _clear_watches(m, units):
    for w in m.watchpoints():
        m.clear_watchpoint(w.id)
    for unit in units:
        for w in m.drive_watchpoints(unit):
            m.drive_clear_watchpoint(unit, w.id)


def _set_break(m, unit, pc):
    return m.breakpoint(pc) if unit is None else m.drive_breakpoint(unit, pc)


def _clear_break(m, unit, bid):
    if unit is None:
        m.clear_breakpoint(bid)
    else:
        m.drive_clear_breakpoint(unit, bid)


def _recorder(m, spans, limit):
    """An SMC recorder on ``m`` (a clone of the start), begun, with a watch of each of
    ``spans`` keeping ``limit`` writes between takes; and the watches' ids."""
    rec = smc.Recorder(m, bytes(m.ram))
    ids = [rec.watch(lo, hi, limit) for lo, hi in spans]
    rec.begin()
    return rec, ids


def _takes(tap, end, step):
    """Run the machine of ``tap`` (a :func:`_recorder`) to cycle ``end``, ``step`` cycles at
    a time, yielding after each step the rows each watch logged."""
    rec, ids = tap
    m = rec.m
    while m.cycle < end:
        m.run(min(end, m.cycle + step))
        yield [rec.writes(i).log for i in ids]


def _boundary(m, limit):
    """``Machine.run`` to the first instruction boundary at or after ``limit``, passing over
    watch hits and breakpoints."""
    m.run(limit, boundary=True)
    while m.cycle < limit and m.last_stop is not None and not m.jammed:
        m.run(limit, boundary=True)


def _last(a, keep):
    return a[max(0, len(a) - keep) :]


def _at_or_above(m, sp):
    return lambda: m.mpu.sp >= sp


def _frames(pc, sp, pushed):
    """The routine entry each instruction ran in: a frame opens at the decode after a
    ``JSR`` (the stack drops 2 holding the return less one) or an interrupt entry (it drops
    3 to 5) and closes once the stack rises above its height; -1 for the first routine. Also
    ``{entry: frames opened}``."""
    n = len(pc)
    out = np.full(n, -1, np.int64)
    entry, height, calls = [-1], [0x1FF], {}
    for i in range(1, n):
        drop = sp[i - 1] - sp[i]
        while len(height) > 1 and sp[i] > height[-1]:
            entry.pop()
            height.pop()
        jsr = drop == 2 and pushed[i] == (pc[i - 1] + 2) & 0xFFFF
        if jsr or 3 <= drop <= 5:
            entry.append(int(pc[i]))
            height.append(sp[i])
            calls[entry[-1]] = calls.get(entry[-1], 0) + 1
        out[i] = entry[-1]
    return out, calls


def _tally(spent, frames, calls, line, total):
    keys, idx = np.unique(frames, return_inverse=True)
    cyc = np.bincount(idx, weights=spent, minlength=len(keys)).astype(np.int64)
    routines = {
        (None if k < 0 else int(k)): (int(c), calls.get(int(k), 0)) for k, c in zip(keys, cyc)
    }
    lines = {}
    for ln, k, c in zip(line.tolist(), frames.tolist(), spent.tolist()):
        row = lines.setdefault(ln, {})
        key = None if k < 0 else k
        row[key] = row.get(key, 0) + c
    return Profile(total, routines, dict(sorted(lines.items())))


def _entry(img, song):
    """``({pc, a, ...}, $01 or None)`` the program is entered with."""
    init = next((a for a, w in img.entries.items() if w == "init"), None)
    if img.kind in ("psid", "rsid") and init is not None:
        want = run.songs(img, [song] if song else [img.header.get("start", 1) or 1])
        return {"pc": init, "a": want[0] - 1}, img.ports.get(init)
    try:
        pc = run.entry(img)
    except run.RunError as e:
        raise SessionError(str(e).replace("--run", "debug")) from e
    if img.entries[pc] == "pc":
        regs = {k: img.header[k] for k in run.REGS if k in img.header}
        return regs | {"pc": pc}, None
    return {"pc": pc}, img.ports.get(pc)


def _place(m, img):
    """``img``'s bytes into RAM: a PRG as BASIC's ``LOAD`` leaves it (vagrant-moses
    ``kernal.load_prg``), anything else segment by segment."""
    mem = np.asarray(img.mem, np.uint8)
    if img.kind == "prg":
        lo, hi = img.merged()[0]
        kernal.load_prg(m, lo.to_bytes(2, "little") + mem[lo:hi].tobytes())
        return
    for lo, hi in img.merged():
        m.ram[lo:hi] = mem[lo:hi].tobytes()


def _enter(m, regs, port, push):
    """Leave the machine's decode for ``regs``; with ``push``, a return to BASIC's idle loop
    is pushed first, as ``SYS`` calls the program."""
    regs = dict(regs)
    for addr, k in ((0, "port_dir"), (1, "port_data")):
        if k in regs:
            m[addr] = regs.pop(k)
    if port is not None:
        m[1] = port
    r = m.mpu
    if push:
        ret = (kernal.READY - 1) & 0xFFFF
        m.ram[0x100 | r.sp] = ret >> 8
        m.ram[0x100 | ((r.sp - 1) & 0xFF)] = ret & 0xFF
        r.sp = (r.sp - 2) & 0xFF
    pc = regs.pop("pc")
    for k, v in regs.items():
        setattr(r, k, v)
    r.pc = pc
