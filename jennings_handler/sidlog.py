"""SID bus writes grouped by freerun's paced calls, PC traps or VIC interrupt entries."""

from heapq import merge

from awhbitahl import freerun, peripherals
from awhbitahl.components import MAX_CYCLES
from vagrant_moses import kernal, memmap
from vagrant_moses.machine import Machine, NativeSid


def devices(img):
    """Numeric bases and playback models in header order, as in InterruptHost."""
    if "sids" not in img.header:
        return ((memmap.SID_BASE, "6581"),)
    codes = img.header["models"]
    models = {1: "6581", 2: "8580"}
    primary = models.get(codes[0], "6581")
    return tuple(
        (int(base[1:], 16), models.get(code, primary))
        for base, code in zip(img.header["sids"], codes, strict=True)
    )


def make_chips(configuration, log_pc):
    return {base: NativeSid(model, rows=False, source=log_pc) for base, model in configuration}


def boot(ntsc, configuration, log_pc=False, media=None):
    roms = freerun.real_roms()
    chips = make_chips(configuration, log_pc)
    media = media or {}
    machine = freerun.start(
        Machine(ntsc=ntsc, roms=roms, sids=chips),
        roms,
        cartridge=media.get("cartridge"),
        tape=media.get("tape"),
        tape_play=media.get("tape_play", ()),
    )
    return machine, chips


def _boot(img, ntsc, log_pc, media=None):
    machine, chips = boot(ntsc, devices(img), log_pc, media)
    if media and media.get("cartridge") is not None:
        return machine
    for chip in chips.values():
        chip.drain_writes()
    for lo, hi in img.merged():
        machine.ram[lo:hi] = img.mem[lo:hi].tobytes()
    return machine


def drain_writes(machine):
    """Merge per-chip writes in cycle order with register offsets relative to SID_BASE."""
    return merge(*(_writes_for_chip(base, chip) for base, chip in machine.sids.items()))


def _writes_for_chip(base, chip):
    for cycle, reg, value, *pc in chip.drain_writes():
        yield (cycle, base - memmap.SID_BASE + reg, value, *pc)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def record(
    img,
    start,
    frames,
    song,
    play,
    frame_pc,
    inputs,
    drives,
    progress,
    detail,
    media=None,
    absolute=False,
    capture=None,
):
    """Return init and play frames. The SID clock counts PHI1 cycles; with ``detail`` each
    write carries the instruction PC and most recent data-load address
    (-1 when unavailable). A ``start`` of None runs on from the reset with ``media``'s
    cartridge attached, or from ``READY`` with its tape (``freerun``'s ``cartridge``, ``tape``
    and ``tape_play``), its first frame from there."""
    ntsc = img.header.get("clock") == "NTSC"
    period = freerun.frame_cycles(ntsc)
    machine = _boot(img, ntsc, detail, media)
    peripherals.prepare(machine, inputs, drives)
    first = None if start is None else freerun.Call(start)
    repeat = None
    if play is not None:
        if img.kind == "psid":
            freerun.mask(machine)
        first = freerun.Call(start, song - 1, img.ports[start], True)
        repeat = freerun.Call(play, 0, img.ports[play], True)
    cia = play is not None and song in getattr(img, "cia_songs", ())
    marks = []
    host = freerun.FrameHost(
        machine,
        first=first,
        segments=img.merged(),
        repeat=repeat,
        every=kernal.jiffy if cia else period,
        site=frame_pc if play is None else None,
        mark=lambda _, cycle: marks.append(cycle),
    )
    begin = machine.cycle
    budget = (
        (frames + 1) * period if play is None else MAX_CYCLES + frames * (65536 if cia else period)
    )
    host.run_frames(frames, budget=budget, desc="sidtrace" if progress else None, accesses=capture)
    if play is None and frame_pc is None:
        marks = [c for c, event in machine.events if c >= begin and event == "video_irq_entry"]
    if len(marks) < frames:
        raise ValueError(f"reached {len(marks)} of {frames} frames; check --frame-pc")
    if capture is not None:
        capture.calls = [host.init, *marks] if repeat else []
        capture.hosted = host.hosted
    writes = drain_writes(machine)
    return group(writes, [host.init, *marks], frames, absolute)


def group(writes, boundaries, frames, absolute=False):
    groups = [[] for _ in range(frames + 1)]
    index = 0
    for cycle, *fields in writes:
        while index + 1 < len(boundaries) and cycle >= boundaries[index + 1]:
            index += 1
        if index > frames:
            break
        groups[index].append((cycle if absolute else cycle - boundaries[index], *fields))
    return groups
