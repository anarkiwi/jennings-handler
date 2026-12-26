"""Trace the sidplayfp driver's interrupt dispatch on the native C64."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from heapq import merge
from itertools import takewhile, zip_longest
from math import ceil
from operator import itemgetter
from pathlib import Path

import numpy as np
from awhbitahl import freerun, peripherals, trace
from pysidtracker.irqhost import boot, resolve_ntsc, host_cadence
from pysidtracker.cadence import TriggerSource
from pysidtracker.errors import SidError
from pysidtracker.image import SidImage
from pysidtracker.roms import RomFetchError, poweron_writes
from tqdm import tqdm
from vagrant_moses.machine import Machine
from vagrant_moses import memmap

from . import sidlog
from .records import InterruptFetches, InterruptRun, InterruptSong

__all__ = ["record", "analyze", "fetched", "verify_translation", "SidError"]

#: The video frames whose instructions are kept at a time.
SPAN = 50


def _dispatch(machine, end, vectors):
    while machine.cycle < end and not machine.jammed:
        machine.run(end)
        hit = machine.last_stop
        if hit is not None:
            if hit.addr >= 0xFFFA or machine[hit.pc] == 0x6C:
                vectors.append((hit.cycle, (machine.mpu.pc, hit.addr)))


def _attribute(writes, events, vectors, entries=None):
    """Pair nested entries with destinations observed at vector fetches."""
    stack = [(None, -1, 0)]
    for row in merge(events, vectors, writes, key=itemgetter(0)):
        if len(row) > 2:
            yield (*row, *stack[-1][:2])
            continue
        event = row[1]
        if isinstance(event, tuple):
            if len(stack) > 1:
                pc, addr = event
                if stack[-1][1] == -1 or addr < 0xFFFA:
                    source, _, cycle = stack[-1]
                    stack[-1] = (source, pc, cycle)
                    if entries is not None:
                        entries[cycle] = (source, pc)
        elif event == "rti":
            if len(stack) > 1:
                stack.pop()
        elif event.endswith("_entry"):
            stack.append(stack[-1] if event == "brk_entry" else (event[:-6], -1, row[0]))


def _entry(cadence):
    """The event of an interrupt of the cadence's source."""
    source = {TriggerSource.CIA_TIMER: "cia_irq", TriggerSource.NMI_TIMER: "nmi"}
    return source.get(cadence.source, "video_irq") + "_entry"


def _boundaries(machine, cadence, frames, frame_pc, progress, advance):
    """``(the cycles of the calls, the events)`` of the machine run by ``advance(end)`` through
    ``frames`` complete calls of the cadence's source or of ``frame_pc``."""
    entry = _entry(cadence)
    marks = []
    if frame_pc is not None:
        machine.set_trap(lambda mc: marks.append(mc.cycle) or False, {frame_pc})
    elif not cadence.source:
        raise ValueError("no interrupt drives SID writes; supply --frame-pc")
    period = cadence.cycles_per_call
    limit = machine.cycle + 4 * (cadence.clock_hz + (frames + 1) * period)
    events = []
    with tqdm(total=frames, disable=not progress, desc="sidtrace") as meter:
        while len(marks) <= frames and machine.cycle < limit and not machine.jammed:
            chunk = min(cadence.clock_hz, (frames + 1 - len(marks)) * period)
            advance(min(limit, machine.cycle + chunk))
            if frame_pc is None:
                batch = machine.events
                marks.extend(c for c, event in batch if event == entry)
                events.extend(batch)
                machine.clear_events()
            meter.update(max(0, min(len(marks) - 1, frames) - meter.n))
    if len(marks) <= frames:
        raise ValueError(
            f"reached {max(len(marks)-1,0)} of {frames} complete frames; check --frame-pc"
        )
    return marks, events if frame_pc is None else machine.events


def booted(img, song, detail):
    """(machine, reset cycle) of `song` under sidplayfp's driver, an RSID on the RAM a booted
    KERNAL leaves; RomFetchError where that is unavailable, as the run would be another's."""
    image = SidImage.from_bytes(img.sid)
    ntsc, tune_ntsc = resolve_ntsc(image, None)
    chips = sidlog.make_chips(sidlog.devices(img), detail)
    machine = Machine(ntsc=ntsc, sids=chips)
    poweron = poweron_writes() if image.header.is_rsid else None
    if image.header.is_rsid and poweron is None:
        raise RomFetchError("poweron: unavailable (offline, not cached)")
    start, _ = boot(machine, image, song - 1, tune_ntsc, poweron)
    return machine, start


def _prepare(img, song, inputs, drives, detail):
    cadence = host_cadence(img.sid, subtune=song - 1)
    machine, start = booted(img, song, detail)
    peripherals.prepare(machine, inputs, drives)
    return machine, start, cadence


def _watch(machine, detail):
    if detail:
        for high in (0x315, 0x319, 0xFFFB, 0xFFFF):
            machine.watchpoint(high, high, "r", dummy=False)


def record(
    img, frames, song, frame_pc, inputs, drives, progress, detail, absolute=False, capture=None
):
    machine, start, cadence = _prepare(img, song, inputs, drives, detail)
    replay = machine.clone() if capture is not None else None
    _watch(machine, detail)
    vectors = []
    advance = partial(_dispatch, machine, vectors=vectors)
    marks, events = _boundaries(machine, cadence, frames, frame_pc, progress, advance)
    writes = sidlog.drain_writes(machine)
    if replay is not None:
        host = freerun.FrameHost(replay)
        host.run_frames(
            frames,
            budget=marks[frames] - replay.cycle,
            accesses=capture,
            desc="origin" if progress else None,
        )
        writes = list(writes)
        if list(sidlog.drain_writes(replay)) != [w for w in writes if w[0] < marks[frames]]:
            raise ValueError("SID writes differ during access replay")
    if detail:
        writes = _attribute(writes, events, vectors)
    return sidlog.group(writes, [start, *marks], frames, absolute)


def _scan(machine, cadence, count, progress):
    vectors = []
    _watch(machine, True)
    if cadence.source is None:
        end = machine.cycle + count * cadence.cycles_per_call
        _dispatch(machine, end, vectors)
        events = machine.events
        first = next((c for c, name in events if name.endswith("_entry")), end)
    else:
        advance = partial(_dispatch, machine, vectors=vectors)
        marks, events = _boundaries(machine, cadence, count, None, progress, advance)
        first, end = marks[0], marks[count]
    return first, end, events, vectors


def _evidence(machine, scout, events, vectors, end, facts):
    """Retain entry counts and write sites after verifying the traced CPU against the bus."""
    entries = {}

    def before(row):
        return row[0] < end

    writes = takewhile(before, sidlog.drain_writes(scout))
    rows = _attribute(writes, takewhile(before, events), takewhile(before, vectors), entries)
    sites = Counter()
    for row, actual in zip_longest(rows, sidlog.drain_writes(machine)):
        if row is None or row[:5] != actual:
            raise ValueError("SID bus diverged during observation replay")
        _, reg, _, pc, _, source, handler = row
        sites[pc, memmap.SID_BASE + reg, source, handler] += 1
    points = defaultdict(set)
    for cycle, (source, pc) in entries.items():
        if pc in facts.fetches:
            facts.entries[pc] = "nmi" if source == "nmi" else "irq"
            points[pc].add(machine.beam(cycle)[1:])
    for pc, at in points.items():
        facts.entry_beams[pc] = [list(point) for point in sorted(at)]
    return Counter(entries.values()), sites


def analyze(img, counts, inputs, drives, progress):
    """Trace through the last complete call and retain each song's startup access facts."""
    observed = trace.Facts()
    ends, interrupts = {}, {}
    for song, count in counts.items():
        if count < 1:
            raise ValueError("positive frame count required")
        machine, start, cadence = _prepare(img, song, inputs, drives, True)
        scout = machine.clone()
        first, end, events, vectors = _scan(scout, cadence, count, progress)
        base = memmap.KERNAL_BASE
        roms = {base: bytes(machine.pages[base >> 12][base:])}
        startup = freerun.observe(machine.clone(), roms, first - start)
        facts, ends[song] = freerun.observe(
            machine, roms, end - start, progress=progress, end=drives
        )
        handlers, sites = _evidence(machine, scout, events, vectors, end, facts)
        interrupts[song] = InterruptSong(startup, handlers, sites, end - start)
        observed = observed.union(facts)
    scope = ", ".join(f"song {s} for {n} frames" for s, n in counts.items())
    return InterruptRun(observed, interrupts, scope), ends


class _Fetched:
    """The opcodes the instructions of ``machine`` fetch at each PC, as a set of flags. The
    instructions of the last :meth:`run` are held back until :meth:`close` says where they end."""

    def __init__(self, machine):
        self.machine, self.step = machine, SPAN * memmap.video(machine.ntsc).cycles_per_frame
        self.seen, self.held = np.zeros(1 << 24, bool), []
        machine.history_arm(self.step + 2)

    def run(self, end):
        self._fold(self.held)
        self.held = []
        while self.machine.cycle < end and not self.machine.jammed:
            self.machine.run(min(end, self.machine.cycle + self.step))
            self.held.append(self.machine.history_array(take=True))

    def _fold(self, batches):
        for rows in batches:
            self.seen[rows["pc"].astype(np.int64) << 8 | rows["bytes"][:, 0]] = True

    def close(self, end):
        self._fold([rows[rows["cycle"] < end] for rows in self.held])
        self.machine.history_disarm()
        return self.seen


def _fetched(img, song, calls, seconds, progress):
    """``(opcode flags, cycles, calls)`` of `song` run for `calls`, or where None `seconds`,
    its calls then those that begin in them."""
    machine, start, cadence = _prepare(img, song, (), (), False)
    period = cadence.cycles_per_call
    if (calls if seconds is None else seconds) <= 0:
        raise ValueError("positive length required")
    fetches = _Fetched(machine)
    if seconds is not None or cadence.source is None:
        length = calls * period if seconds is None else round(seconds * cadence.clock_hz)
        end = start + length
        fetches.run(end)
        if cadence.source is None:
            calls = ceil(length / period)
        else:
            calls = sum(name == _entry(cadence) and at < end for at, name in machine.events)
    else:
        marks, _ = _boundaries(machine, cadence, calls, None, progress, fetches.run)
        end = marks[calls]
    if machine.jammed:
        at, ran = machine.mpu.pc, machine.cycle - start
        raise ValueError(f"song {song} jams at ${at:04X} after {ran} of {end - start} cycles")
    return fetches.close(end), end - start, calls


def fetched(img, calls=None, seconds=None, workers=1, progress=False):
    """The :class:`.records.InterruptFetches` of the songs of `calls` (``{song: number}``), or of
    `seconds`, `workers` of them run at a time, the longest first."""
    asked = calls if seconds is None else seconds
    songs = sorted(asked, key=lambda s: -asked[s])
    alone = progress and len(songs) == 1

    def one(song):
        spans = (d and d[song] for d in (calls, seconds))
        return _fetched(img, song, *spans, alone)

    seen, cycles, counts = np.zeros(1 << 24, bool), {}, {}
    with ThreadPoolExecutor(workers) as pool:
        got = tqdm(pool.map(one, songs), "songs", len(songs), disable=not progress or alone)
        for song, (ran, cycles[song], counts[song]) in zip(songs, got):
            seen |= ran
    fetches = defaultdict(list)
    for site in np.flatnonzero(seen).tolist():
        fetches[site >> 8].append(site & 0xFF)
    order = sorted(songs)
    return InterruptFetches(
        dict(fetches), {s: cycles[s] for s in order}, {s: counts[s] for s in order}
    )


def verify_translation(img, song, cycles, library, progress=False):
    """Compare a trusted native translation against the original CPU on independent clocks.

    Use the cycle count from the song's interrupt analysis without external inputs.
    Each checkpoint compares ordered SID bus transactions, device events and machine state.
    """
    if cycles < 1 or not 1 <= song <= img.header["songs"]:
        raise ValueError("invalid song or cycle budget")
    reference, start = booted(img, song, True)
    compiled = reference.clone()
    library = Path(library).resolve(strict=True)
    second = memmap.video(reference.ntsc).clock_hz
    total = 0
    with tqdm(
        total=cycles, desc="verify", unit="cycle", unit_scale=True, disable=not progress
    ) as meter:
        for offset in range(0, cycles, second):
            span = min(second, cycles - offset)
            limit = start + offset + span
            reference.run(limit)
            compiled.run(limit, translation=library)
            total = _checkpoint(reference, compiled, song, limit, total)
            meter.update(span)
    return total


def _checkpoint(reference, compiled, song, limit, total):
    for left, right in zip_longest(sidlog.drain_writes(reference), sidlog.drain_writes(compiled)):
        if left != right:
            raise ValueError(f"song {song} SID write {total+1}: {left} != {right}")
        total += 1
    if reference.events != compiled.events:
        raise ValueError(f"song {song} interrupt events diverged by cycle {limit}")
    reference.clear_events()
    compiled.clear_events()
    if (
        reference.cycle != limit
        or compiled.cycle != limit
        or reference.canonical_state() != compiled.canonical_state()
    ):
        raise ValueError(f"song {song} machine state differs or stopped at cycle {limit}")
    return total
