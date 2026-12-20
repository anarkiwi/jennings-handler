"""SID bus writes grouped by freerun's paced calls, PC traps or VIC interrupt entries."""

from heapq import merge

from awhbitahl import freerun, peripherals
from awhbitahl.components import MAX_CYCLES
from vagrant_moses import kernal, memmap
from vagrant_moses.machine import Machine, NativeSid


class _Frames(freerun._Host):  # pylint: disable=protected-access
    marks = None
    init = None

    def _enter(self, mc, call):
        if call is self.repeat:
            self.marks.append(mc.cycle)
        else:
            self.init = mc.cycle
            mc.clear_last_load()
        super()._enter(mc, call)

    def _site(self, mc, pc):
        self.marks.append(mc.cycle)


def devices(img):
    """SID bases and models in header order."""
    return tuple(zip(img.header.get("sids", ["$D400"]), img.header.get("models", [0])))


def make_chips(configuration, log_pc):
    return {
        int(base[1:], 16): NativeSid("8580" if model == 2 else "6581", rows=False, source=log_pc)
        for base, model in configuration
    }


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
        return machine, chips
    for chip in chips.values():
        chip.drain_writes()
    for lo, hi in img.merged():
        machine.ram[lo:hi] = img.mem[lo:hi].tobytes()
    return machine, chips


def _free(machine, chips, frames, frame_pc, progress, absolute):
    """:func:`record` of a run that makes no call, from where ``machine`` is."""
    host = _Frames(machine, None, None, [], None, freerun.frame_cycles(machine.ntsc), None)
    host.marks = []
    host.arm([] if frame_pc is None else [frame_pc])
    begin = host.init = machine.cycle
    host.go(begin + (frames + 1) * host.every, desc="sidtrace" if progress else None)
    return _framed(machine, chips, host, begin, frames, frame_pc is None, absolute)


def _framed(machine, chips, host, begin, frames, by_irq, absolute):
    """The writes of ``chips`` grouped by frame from ``host``'s marks, or ``by_irq`` from the
    VIC's interrupt entries."""
    marks = host.marks
    if by_irq:
        marks = [c for c, event in machine.events if c >= begin and event == "video_irq_entry"]
    if len(marks) < frames:
        raise ValueError(f"reached {len(marks)} of {frames} frames; check --frame-pc")
    writes = merge(*(writes_for_chip(base, chip) for base, chip in chips.items()))
    return group(writes, [host.init, *marks], frames, absolute)


def writes_for_chip(base, chip):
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
):
    """Return init and play frames. The SID clock counts PHI1 cycles; with ``detail`` each
    write carries the instruction PC and most recent data-load address
    (-1 when unavailable). A ``start`` of None runs on from the reset with ``media``'s
    cartridge attached, or from ``READY`` with its tape (``freerun``'s ``cartridge``, ``tape``
    and ``tape_play``), its first frame from there."""
    ntsc = img.header.get("clock") == "NTSC"
    period = freerun.frame_cycles(ntsc)
    machine, chips = _boot(img, ntsc, detail, media)
    peripherals.prepare(machine, inputs, drives)
    if start is None:
        return _free(machine, chips, frames, frame_pc, progress, absolute)
    first = freerun.Call(start)
    repeat = None
    if play is not None:
        if img.kind == "psid":
            freerun.mask(machine)
        first = freerun.Call(start, song - 1, img.ports[start], True)
        repeat = freerun.Call(play, 0, img.ports[play], True)
    idle = freerun._idle(machine, img.merged())  # pylint: disable=protected-access
    freerun._loop(machine, idle)  # pylint: disable=protected-access
    cia = play is not None and song in getattr(img, "cia_songs", ())
    every = kernal.jiffy if cia else period
    host = _Frames(machine, {"pc": idle}, idle, [first], repeat, every, None)
    host.marks = []
    host.arm([frame_pc] if play is None and frame_pc is not None else ())
    begin = machine.cycle
    plays = frames if play is not None else None
    budget = (
        (frames + 1) * period if plays is None else MAX_CYCLES + frames * (65536 if cia else period)
    )
    host.go(begin + budget, desc="sidtrace" if progress else None, plays=plays)
    if plays is not None and host.played < plays:
        raise ValueError(f"completed {host.played} of {plays} play calls")
    return _framed(machine, chips, host, begin, frames, play is None and frame_pc is None, absolute)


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
