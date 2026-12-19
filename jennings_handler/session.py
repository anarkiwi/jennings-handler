"""A debugger session on vagrant-moses' C64 ``Machine``: stepping and runs by ``run`` at
instruction boundaries, pc breakpoints and read and write watchpoints by its native
``breakpoint`` and ``watchpoint``, who-wrote-this by its SMC ``Recorder``, reverse execution
by jennings' ``Checkpoints`` (``clone()`` checkpoints replayed and checked by ``digest()``),
and a profile. Disk drives on the serial bus are attached before the first checkpoint, so
every replay has them."""

from __future__ import annotations

from typing import NamedTuple, Optional

import numpy as np
from awhbitahl import freerun, peripherals
from jennings.replay import Checkpoints, Nondeterministic
from tqdm import tqdm
from vagrant_moses import kernal, smc, vsf
from vagrant_moses import memmap as mm
from vagrant_moses import roms as vroms
from vagrant_moses.machine import Machine
from vagrant_moses.program import R, Program, peekable
from vagrant_moses.roms import RomFetchError

from . import inputs as timed
from . import run
from .expr import Expr

__all__ = [
    "Profile",
    "Session",
    "SessionError",
    "Stop",
    "VIEWS",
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
NAMES = ("a", "x", "y", "sp", "p", "pc", "cycle", "frame", "line", "lc", "port")
ACCESS_NAMES = ("value", "old", "addr", "wpc")
#: The kinds of watchpoint: reads, writes or both.
KINDS = ("r", "w", "rw")
FUNCTIONS = VIEWS
_JSR = 0x20
_NAMED = {**vroms.BASIC_ROUTINES, **vroms.KERNAL_ROUTINES}
#: Where a write's ``old`` is the RAM byte under the chip, not the byte it replaced.
NO_OLD = ("sid", "io1", "io2")
_NO_OLD = np.isin(smc.TARGETS, NO_OLD)


class SessionError(RuntimeError):
    """A session that cannot be built or a request it cannot answer."""


class Stop(NamedTuple):
    """Why a command stopped (``step``, ``break``, ``watch``, ``done``, ``limit``, ``jam``,
    ``back``, ``start``), the machine's cycle and pc there, and the detail."""

    reason: str
    cycle: int
    pc: int
    detail: str = ""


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


class Profile(NamedTuple):
    """Cycles of a run by routine (``{entry: (cycles, calls)}``, ``None`` the routine the run
    began in) and by raster line of each instruction's decode (``{line: {entry: cycles}}``)."""

    cycles: int
    routines: dict
    lines: dict


class _Break(NamedTuple):
    pc: int
    cond: Optional[Expr]


class _Watch(NamedTuple):
    lo: int
    hi: int
    cond: Optional[Expr]
    kind: str = "w"
    dummy: bool = False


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


class Session:
    """A machine under debug. ``roms`` (``{base: bytes}``) answers the ROM view; checkpoints
    (jennings ``Checkpoints``) are taken every ``interval`` cycles (default a frame), ``keep``
    of them besides the start. A machine that refuses ``clone()`` (vagrant-moses, with the SMC
    recorder armed) runs forward only: reverse execution and ``who`` raise. ``inputs`` are
    input events timed in frames from the session's start (:mod:`jennings_handler.inputs`),
    scheduled on the machine (``Machine.schedule_inputs``); ``drives`` the ``(unit, model,
    disk)`` put on its serial bus (awhbitahl ``peripherals.attach``, by
    ``Machine.attach_drive``) before the first checkpoint."""

    # pylint: disable=too-many-instance-attributes,too-many-public-methods

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def __init__(
        self, machine, roms=None, interval=None, keep=KEEP, progress=False, inputs=(), drives=()
    ):
        self.roms = dict(roms or {})
        self.interval = interval or freerun.frame_cycles(machine.ntsc)
        self.keep, self.progress = keep, progress
        self.breaks, self.watches = {}, []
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
            self.cps = Checkpoints(
                machine, self.interval, keep, progress or None, run=_boundary, pin_first=True
            )
        except RuntimeError as e:
            self.refused = str(e)
        self._armed, self._wids, self._bids = None, None, {}

    @property
    def m(self):
        """The live machine (a replay replaces it)."""
        return self._live if self.cps is None else self.cps.machine

    # Building

    @classmethod
    def from_image(cls, img, stub=False, song=None, **kw):
        """A session on a dejennings ``Image`` (``jennings_handler.load``): placed in a C64
        booted with the real ROMs (vagrant-moses ``kernal.boot``) and entered as ``--run``
        enters it, or with ``stub`` on vagrant-moses' ROM-less set, reset next to the entry
        and moved onto it (so the start is a moved decode either way). A VICE snapshot with
        chip state (:func:`jennings_handler.run.chips`) resumes with it instead of booting."""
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

    # State

    @property
    def cycle(self):
        return self.m.cycle

    @property
    def pc(self):
        return self.m.mpu.pc

    def regs(self):
        """``{a, x, y, sp, p, pc, port, port_dir, cycle}`` now."""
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

    def peek(self, addr, view="cpu"):
        """The byte at ``addr`` in ``view`` (:data:`VIEWS`) with no side effect, or None
        where the view has none (no ROM there, a chip with no side-effect-free read)."""
        # pylint: disable=too-many-return-statements
        addr &= 0xFFFF
        if view == "ram":
            return self.m.ram[addr]
        if view == "rom":
            return self._rom(addr)
        if view == "io":
            return self._io(addr)
        if view != "cpu":
            raise SessionError("no view %r: one of %s" % (view, ", ".join(VIEWS)))
        kind = int(mm.region(addr, self.m.bits | 0x30))
        if addr < 2:
            return self.m.port_dir if addr == 0 else self.m.port_data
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
        """``n`` bytes of ``view`` from ``addr`` (None where it has none)."""
        return [self.peek(addr + k, view) for k in range(n)]

    def image(self):
        """The CPU's view as a uint8 [65536], I/O read as the RAM under it."""
        img = np.frombuffer(bytes(self.m.ram), np.uint8).copy()
        for lo, hi in mm.rom_ranges(self.m.bits | 0x30):
            if lo in self.roms:
                img[lo:hi] = np.frombuffer(bytes(self.roms[lo]), np.uint8)[: hi - lo]
        return img

    def values(self, extra=None):
        """The names a condition reads, now."""
        r = self.m.mpu
        frame, line, lc = self.beam()
        v = {
            "a": r.a,
            "x": r.x,
            "y": r.y,
            "sp": r.sp,
            "p": r.p,
            "pc": r.pc,
            "cycle": self.m.cycle,
            "frame": frame,
            "line": line,
            "lc": lc,
            "port": self.m.port_data,
        }
        v.update(extra or {})
        return v

    def evaluate(self, expr, extra=None):
        """``expr`` (an :class:`Expr` or text) now; unreadable memory reads as 0."""
        if isinstance(expr, str):
            expr = condition(expr, access=bool(extra))
        calls = {view: (lambda a, view=view: self.peek(a, view) or 0) for view in VIEWS}
        return expr(self.values(extra), calls)

    # Breakpoints and watchpoints

    def break_at(self, pc, cond=None):
        """Stop before executing ``pc`` when ``cond`` (text) holds."""
        self.breaks[pc & 0xFFFF] = _Break(pc & 0xFFFF, condition(cond))

    def delete(self, pc=None):
        """Remove the breakpoint at ``pc`` (every one when None)."""
        if pc is None:
            self.breaks.clear()
        elif self.breaks.pop(pc & 0xFFFF, None) is None:
            raise SessionError("no breakpoint at $%04X" % pc)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def watch(self, lo, hi=None, cond=None, kind="w", dummy=False):
        """Stop after an instruction that reads (``kind`` ``"r"``), writes (``"w"``) or does
        either (``"rw"``) to ``lo..hi`` (inclusive) when ``cond`` holds; ``value``, ``old``,
        ``addr`` and ``wpc`` are the access's (vagrant-moses ``Machine.watchpoint``). A read
        has no ``old``, nor has a store that reaches an I/O chip without a side-effect-free
        read (SID, the I/O expansion areas): a condition reading it does not hold there.
        Dummy accesses (an indexed mode's access at the uncarried address, an I/O
        read-modify-write's write of the old byte) are passed over unless ``dummy``."""
        hi = lo if hi is None else hi
        if not 0 <= lo <= hi <= 0xFFFF:
            raise SessionError("bad watch range $%04X-$%04X" % (lo, hi))
        if kind not in KINDS:
            raise SessionError("bad watch kind %r: one of %s" % (kind, ", ".join(KINDS)))
        self.watches.append(_Watch(lo, hi, condition(cond, access=True), kind, dummy))
        self._wids = None

    def unwatch(self):
        """Remove every watchpoint."""
        self.watches.clear()
        self._wids = None

    def _arm(self, pcs):
        """Set the watchpoints (once per change) and a breakpoint on each of ``pcs`` on the live
        machine, once per machine (a replay's clone carries neither); setting the watchpoints
        anew drops hits not yet stopped at."""
        m = self.m
        if self._armed is not m:
            self._armed, self._wids, self._bids = m, None, {}
        if self._wids is None:
            for w in m.watchpoints():
                m.clear_watchpoint(w.id)
            self._wids = {m.watchpoint(w.lo, w.hi, w.kind, dummy=w.dummy): w for w in self.watches}
        for pc in set(self._bids) - pcs:
            m.clear_breakpoint(self._bids.pop(pc))
        for pc in pcs - set(self._bids):
            self._bids[pc] = m.breakpoint(pc)

    # Checkpoints

    def _reverse(self, what):
        """The checkpoints, for ``what``; a machine that refuses ``clone()`` has none."""
        if self.cps is None:
            raise SessionError("no %s: the machine refuses clone() (%s)" % (what, self.refused))
        return self.cps

    def _mark(self):
        if self.cps is not None and self.m.cycle - self.cps.saved[-1].cycle >= self.interval:
            self.cps.checkpoint()

    def _stop(self, reason, detail=""):
        self._mark()
        return Stop(reason, self.m.cycle, self.m.mpu.pc, detail)

    def _step1(self):
        """Execute one instruction, passing over watch hits and breakpoints; False when the
        CPU jams."""
        m = self.m
        m.drop_hits()
        m.run(m.cycle + 1, boundary=True)
        m.drop_hits()
        return not m.jammed

    # Forward

    def step(self, n=1):
        """Execute ``n`` instructions (an interrupt entry is not one)."""
        for _ in range(n):
            if not self._step1():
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
            stop = self._go(limit, extra={ret: _at_or_above(self.m, self.m.mpu.sp)}, done="step")
            if stop.reason != "step":
                return stop
        return stop

    def finish(self, limit=None):
        """Step out: run until the stack is above its height now, as the current routine's
        ``RTS`` (or ``RTI``) leaves it; one instruction at a time."""
        sp0, m = self.m.mpu.sp, self.m
        return self._go(limit, until=lambda: m.mpu.sp > sp0, done="step")

    def run_to(self, addr, limit=None):
        """Run until about to execute ``addr``."""
        return self._go(limit, extra={addr & 0xFFFF: lambda: True}, done="done")

    def cont(self, limit=None):
        """Run until a breakpoint or watchpoint, the CPU jams, or ``limit`` cycles pass."""
        return self._go(limit)

    def _go(self, limit=None, extra=None, until=None, done="done"):
        limit = self.interval * 100 if limit is None else limit
        end = self.m.cycle + limit
        self._arm(set(self.breaks) | set(extra or ()))
        pbar = tqdm(total=limit, disable=not self.progress, unit="cyc", unit_scale=True)
        try:
            while self.m.cycle < end:
                start = self.m.cycle
                chunk = min(end, start + self.interval)
                if until is None:
                    stop = self._chunk(chunk, extra or {}, done)
                else:
                    stop = self._steps(chunk, until, done)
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

    def _chunk(self, end, extra, done):
        """Run to ``end`` (an instruction boundary at or after it): the stop at a watch hit
        whose condition holds, a breakpoint (or ``extra`` pc) whose condition holds or a jam,
        else None. The machine passes over the breakpoint at the decode a run starts on, so a
        run leaves the breakpoint it stands at."""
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
            elif m.mpu.pc in extra and extra[m.mpu.pc]():
                return self._stop(done)
            else:
                stop = self._broken()
            if stop is not None:
                return stop
        return None

    def _steps(self, end, until, done):
        """Run to ``end`` an instruction at a time: the stop at a watch hit or breakpoint
        whose condition holds, once ``until()`` holds or at a jam, else None. ``until`` and the
        breakpoints are checked at a decode once its hits are passed over."""
        m = self.m
        while m.cycle < end:
            m.run(m.cycle + 1, boundary=True)
            if m.jammed:
                return self._stop("jam")
            hit = m.last_stop
            stop = self._watched(hit)
            if stop is not None:
                return stop
            if not self._settled(hit):
                continue
            if until():
                return self._stop(done)
            stop = self._broken()
            if stop is not None:
                return stop
        return None

    def _settled(self, hit):
        """Whether the decode the run stopped at owes no more stops: no hits wait, nor a
        breakpoint behind the hit ``hit``."""
        if hit is None or hit.reason == "break":
            return True
        return not self.m.pending_hits() and self.m.pending_break() is None

    def _broken(self):
        b = self.breaks.get(self.m.mpu.pc)
        if b is None or (b.cond is not None and not self.evaluate(b.cond)):
            return None
        return self._stop("break", "$%04X" % b.pc + (" if %s" % b.cond.text if b.cond else ""))

    def _watched(self, hit):
        """The stop at watch hit ``hit`` (vagrant-moses ``Stop``; None for none or a
        breakpoint) when the condition of a watchpoint it met holds; else None."""
        if hit is None or hit.reason != "watch":
            return None
        known = hit.write and hit.chip not in NO_OLD
        got = {"value": hit.value, "addr": hit.addr, "wpc": hit.pc}
        if known:
            got["old"] = hit.old
        for wid in hit.targets:
            w = self._wids[wid]
            if w.cond is None:
                return self._found(hit, known)
            if (known or "old" not in w.cond.reads) and self.evaluate(w.cond, got):
                return self._found(hit, known)
        return None

    def _found(self, hit, known):
        if not hit.write:
            what = "$%04X read $%02X" % (hit.addr, hit.value)
        else:
            was = "$%02X" % hit.old if known else "--"
            what = "$%04X = $%02X (was %s)" % (hit.addr, hit.value, was)
        dummy = " (dummy)" if hit.dummy else ""
        return self._stop("watch", "%s by $%04X%s" % (what, hit.pc, dummy))

    # Backward

    def back(self, n=1):
        """Undo ``n`` instructions: replay from the latest checkpoint before the target (the
        session's start, past the kept ones), checked against the digests of the checkpoints
        it passes; the start when fewer than ``n`` ran since it."""
        cps = self._reverse("reverse execution")
        try:
            self._replay(cps.step_back, n)
        except ValueError:
            self._replay(cps.seek, cps.start)
            return self._stop("start")
        return self._stop("back")

    def seek(self, cycle):
        """Go to the first instruction boundary at or after ``cycle`` (back or forward)."""
        cps = self._reverse("reverse execution")
        if cycle == self.m.cycle:
            return self._stop("step")
        if cycle > self.m.cycle:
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
        """The last writer of ``addr`` and its latest ``keep`` writes since the session's
        start: a clone of the start replayed to now under an SMC recorder."""
        addr &= 0xFFFF
        tap = _recorder(self._reverse("who").first(), [(addr, addr)], self.interval + MARGIN)
        log, n = np.zeros(0, smc.WRITE_FIELDS), 0
        for (got,) in _takes(tap, self.m.cycle, self.interval):
            n += len(got)
            log = _last(np.concatenate([log, got]), keep)
        target = np.asarray(smc.TARGETS)[log["target"].astype(np.int64)]
        return Who(addr, tap[0].writer(addr), log, n - len(log), target)

    # Profile

    def profile(self, cycles):
        """Run ``cycles`` cycles (breakpoints ignored) and attribute each instruction's cycles
        to the routine it ran in (by ``JSR`` target or interrupt entry) and its raster line."""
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
