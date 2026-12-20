"""Trace the sidplayfp driver's interrupt dispatch on the native C64."""

from heapq import merge
from operator import itemgetter

from awhbitahl import peripherals
from pysidtracker.irqhost import _boot, _resolve_ntsc, host_cadence
from pysidtracker.cadence import TriggerSource
from pysidtracker.errors import SidError
from pysidtracker.image import SidImage
from pysidtracker.roms import poweron_writes
from tqdm import tqdm
from vagrant_moses.machine import Machine

from . import sidlog

__all__ = ["record", "SidError"]


def _dispatch(machine, end, vectors):
    while machine.cycle < end and not machine.jammed:
        machine.run(end)
        hit = machine.last_stop
        if hit is not None:
            if hit.addr >= 0xFFFA or machine[hit.pc] == 0x6C:
                vectors.append((hit.cycle, (machine.mpu.pc, hit.addr)))


def _attribute(writes, events, vectors):
    """Pair nested entries with destinations observed at vector fetches."""
    stack = [(None, -1)]
    for row in merge(events, vectors, writes, key=itemgetter(0)):
        if len(row) > 2:
            yield (*row, *stack[-1])
            continue
        event = row[1]
        if isinstance(event, tuple):
            if len(stack) > 1:
                pc, addr = event
                if stack[-1][1] == -1 or addr < 0xFFFA:
                    stack[-1] = (stack[-1][0], pc)
        elif event == "rti":
            if len(stack) > 1:
                stack.pop()
        elif event.endswith("_entry"):
            stack.append(stack[-1] if event == "brk_entry" else (event[:-6], -1))


def _boundaries(machine, cadence, frames, frame_pc, progress, vectors):
    source = {TriggerSource.CIA_TIMER: "cia_irq", TriggerSource.NMI_TIMER: "nmi"}.get(
        cadence.source, "video_irq"
    )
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
            _dispatch(machine, min(limit, machine.cycle + chunk), vectors)
            if frame_pc is None:
                batch = machine.events
                marks.extend(c for c, event in batch if event == source + "_entry")
                events.extend(batch)
                machine.clear_events()
            meter.update(max(0, min(len(marks) - 1, frames) - meter.n))
    if len(marks) <= frames:
        raise ValueError(
            f"reached {max(len(marks)-1,0)} of {frames} complete frames; check --frame-pc"
        )
    return marks, events if frame_pc is None else machine.events


def record(img, frames, song, frame_pc, inputs, drives, progress, detail):
    image = SidImage.from_bytes(img.sid)
    cadence = host_cadence(image, subtune=song - 1)
    ntsc, tune_ntsc = _resolve_ntsc(image, None)
    chips = sidlog.make_chips(sidlog.devices(img), detail)
    machine = Machine(ntsc=ntsc, sids=chips)
    poweron = poweron_writes() if image.header.is_rsid else None
    start, _ = _boot(machine, image, song - 1, tune_ntsc, poweron)
    peripherals.prepare(machine, inputs, drives)
    vectors = []
    if detail:
        for high in (0x315, 0x319, 0xFFFB, 0xFFFF):
            machine.watchpoint(high, high, "r", dummy=False)
    marks, events = _boundaries(machine, cadence, frames, frame_pc, progress, vectors)
    writes = merge(*(sidlog.writes_for_chip(base, chip) for base, chip in chips.items()))
    if detail:
        writes = _attribute(writes, events, vectors)
    return sidlog.group(writes, [start, *marks], frames)
