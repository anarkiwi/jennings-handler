"""Drive stops in a debugger session's history: checkpoints taken where a drive stopped and
replayed there by vagrant-moses ``run_until_drive``, each drive's instruction history
(``drive_history``), and a drive's reverse steps over both."""

from __future__ import annotations

import bisect
from typing import Callable

from tqdm import tqdm
from vagrant_moses.machine import Machine

from .drivecpu import reg
from .expansion import SessionError

__all__ = ["DriveStops", "HISTORY", "STEP_BUDGET"]

#: The cycles one instruction may take, stalls included.
STEP_BUDGET = 1 << 16
#: Instruction starts each CPU's history keeps for reverse steps.
HISTORY = 4096


class DriveStops:
    """A session's drive stops in its checkpoints, each CPU's instruction history and its
    drives' reverse steps, over what the session gives."""

    m: Machine
    units: dict
    interval: int
    progress: bool
    _reverse: Callable
    _replay: Callable
    _disarm: Callable

    def __init__(self):
        self._dstops, self._hist, self._hm = [], {}, None

    def _set_history(self, before=None, drives=()):
        """Take ``drives`` as the drive stops, as :attr:`drive_stops` gives them, and arm each
        CPU's instruction history on the live machine after ``before`` (:meth:`_record`)."""
        self._dstops = list(map(tuple, drives))
        self._record(before or {})

    @property
    def drive_stops(self):
        return tuple(self._dstops)

    def _run_to(self, m, limit):
        """Run ``m`` to the first C64 instruction boundary at or after ``limit`` (passing over
        stops), standing it at the drive stop a checkpoint was taken at when it lands there.
        """
        k = bisect.bisect_right(self._dstops, (m.cycle, 1 << 30, 0))
        if k < len(self._dstops) and m.cycle < limit <= self._dstops[k][0]:
            _, unit, cycle = self._dstops[k]
            ahead = reg(m, unit, "cycle") <= cycle
            if ahead and m.run_until_drive(unit, cycle, limit) != "reached":
                m.drop_hits(unit)
        if m.cycle < limit:
            _boundary(m, limit)

    def _record(self, before):
        """Arm each CPU's instruction history on the live machine, keeping the starts of
        ``before`` (native instruction records by CPU) that ran before where the CPU stands now."""
        m = self.m
        self._hist[None] = [r for r in before.get(None, ()) if r.cycle < m.cycle - 1]
        m.history_arm(HISTORY)
        for unit in self.units:
            now = reg(m, unit, "cycle")
            self._hist[unit] = [r for r in before.get(unit, ()) if r.cycle < now]
            m.drive_history_arm(unit, HISTORY)
        self._hm = m

    def _history(self, unit):
        """``[(cycle, pc)]`` of the instruction starts CPU ``unit`` ran before where it
        stands, oldest first, as far back as the live history and the replays before it go."""
        return [(r.cycle, r.pc) for r in self.recent(unit)]

    def recent(self, unit):
        """Native instruction records including fetch bytes, oldest first, after rewind."""
        m = self.m
        if self._hm is not m or not (
            m.history_armed if unit is None else m.drive_history_armed(unit)
        ):
            return []
        rows = m.history() if unit is None else m.drive_history(unit)
        if len(rows) >= HISTORY:
            return rows
        return (self._hist.get(unit, []) + rows)[-HISTORY:]

    def drive_stop(self, cycle, unit, clock):
        """Restore the drive boundary to seek to when resuming a checkpoint."""
        if unit not in self.units or clock < 0:
            raise SessionError("invalid drive stop")
        self._dstops = [d for d in self._dstops if d[0] < cycle]
        self._dstops.append((cycle, unit, clock))

    def stopped_drive(self):
        """``(unit, its cycle)`` of the drive whose stop the machine stands at, else None."""
        hit = self.m.last_stop
        if hit is None or hit.unit is None:
            return None
        return hit.unit, reg(self.m, hit.unit, "cycle")

    def checkpoint(self):
        """Take a checkpoint where the machine stands; at a drive's stop, a replay stands
        there again by vagrant-moses ``run_until_drive`` (:meth:`_run_to`)."""
        cycle, drive = self.m.cycle, self.stopped_drive()
        self._dstops = [d for d in self._dstops if d[0] < cycle]
        if drive is not None:
            self._dstops.append((cycle, *drive))
        self._reverse("checkpoints").checkpoint()

    def _back_cycle(self, cps, n):
        """The Nth previous C64 decode boundary, from the live ring or native replay."""
        rows = self._history(None)
        end = self.m.cycle
        check = None
        for cp in reversed(cps.saved):
            if cp.cycle < end:
                if check is None and len(rows) >= n and rows[-n][0] >= cp.cycle - 1:
                    return _boundary_cycle(cp, rows[-n][0])
                clone = cp.state.clone()
                clone.history_arm(min(n, end - cp.cycle))
                self._run_to(clone, end)
                if check is not None and clone.digest() != check:
                    raise SessionError("replay diverged from the run at cycle %d" % end)
                starts = clone.history()
                if len(starts) >= n:
                    return _boundary_cycle(cp, starts[-n].cycle)
                n -= len(starts)
            end, check = cp.cycle, cp.digest
        return None

    def _dback(self, cps, unit, n):
        """Stand drive ``unit`` ``n`` of its instructions back; False when fewer ran since the
        earliest checkpoint."""
        rows = self._history(unit)
        if len(rows) < n:
            rows = self._dscan(cps, unit, n)
        return len(rows) >= n and self._dseek(cps, unit, rows[-n][0])

    def _dscan(self, cps, unit, n):
        """``[(cycle, pc)]`` of the instruction starts of drive ``unit`` from the latest
        checkpoint at least ``n`` of them back to where it stands, from vagrant-moses' drive
        history on a clone run there (``run_until_drive``); fewer from the oldest."""
        here, now = self.m.cycle, reg(self.m, unit, "cycle")
        rows = []
        for cp in reversed(cps.saved):
            if cp.cycle <= here and reg(cp.state, unit, "cycle") < now:
                rows = self._dreplay(cp.state.clone(), unit, now, here)
                if len(rows) >= n:
                    break
        return rows

    def _dreplay(self, m, unit, now, here):
        """The drive history of clone ``m`` run until drive ``unit`` stands at its cycle
        ``now``, where the live machine's C64 stands at ``here``."""
        m.drive_history_arm(unit, (now - reg(m, unit, "cycle")) // 2 + 1)
        end = here + STEP_BUDGET
        pbar = tqdm(total=here - m.cycle, disable=not self.progress, desc="drive %d" % unit)
        try:
            while True:
                before = m.cycle
                got = m.run_until_drive(unit, now, min(end, before + self.interval))
                pbar.update(m.cycle - before)
                if got == "reached":
                    return [(r.cycle, r.pc) for r in m.drive_history(unit)]
                if m.cycle >= end or m.cycle == before:
                    raise SessionError("replay of drive %d stopped short of the run" % unit)
        finally:
            pbar.close()

    def _dseek(self, cps, unit, cycle):
        """Stop drive ``unit`` at its instruction start on its cycle ``cycle`` as a step there
        stops it: replayed from the latest checkpoint it stands before, then run to it
        (``run_until_drive``); False when no checkpoint is that early."""
        here = self.m.cycle
        found = [c for c in cps.saved if c.cycle <= here and reg(c.state, unit, "cycle") < cycle]
        if not found:
            return False
        self._replay(found[-1].cycle)
        self._disarm()
        if self.m.run_until_drive(unit, cycle) != "reached":
            raise SessionError("replay of drive %d missed its cycle %d" % (unit, cycle))
        return True


def _boundary_cycle(cp, fetch):
    """After an opcode fetch the machine clock points one cycle past it."""
    if cp.state.reset_pending and fetch == cp.cycle:
        return cp.cycle
    return fetch + 1


def _boundary(m, limit):
    """``Machine.run`` to the first instruction boundary at or after ``limit``, passing over
    watch hits and breakpoints."""
    m.run(limit, boundary=True)
    while m.cycle < limit and m.last_stop is not None and not m.jammed:
        m.run(limit, boundary=True)
