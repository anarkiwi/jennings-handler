"""SID bus writes grouped by freerun's paced calls, PC traps or VIC interrupt entries."""

from heapq import merge

from awhbitahl import freerun, peripherals
from awhbitahl._run_host import buttons
from vagrant_moses import c64, kernal, memmap
from vagrant_moses.machine import Machine, NativeSid
from vagrant_moses.program import Program


class _Frames(freerun._Host):  # pylint: disable=protected-access
    marks = None
    init = None

    def _enter(self, mc, call):
        if call is self.repeat:
            self.marks.append(mc.cycle)
        else:
            self.init = mc.cycle
        super()._enter(mc, call)

    def _site(self, mc, pc):
        self.marks.append(mc.cycle)


def _boot(img, ntsc, log_pc, media=None):
    roms = freerun.real_roms()
    models = img.header.get("models", [0])
    bases = img.header.get("sids", ["$D400"])
    chips = {
        int(base[1:], 16): NativeSid("8580" if model == 2 else "6581", rows=False, pc=log_pc)
        for base, model in zip(bases, models)
    }
    machine = Machine(ntsc=ntsc, roms=roms, sids=chips)
    if (media or {}).get("cartridge") is not None:
        return (
            freerun._cartridge_reset(  # pylint: disable=protected-access
                machine, media["cartridge"]
            ),
            chips,
        )
    machine.reset(
        c64.read_vector(roms[memmap.KERNAL_BASE], memmap.CPU_RESET_VECTOR - memmap.KERNAL_BASE)
    )
    result = machine.run_program(Program(freerun.BOOT_CYCLES).run_to([kernal.READY]))
    if result.status != "halt":
        raise RuntimeError(f"KERNAL boot failed: {result}")
    for chip in chips.values():
        chip.drain_writes()
    for lo, hi in img.merged():
        machine.ram[lo:hi] = img.mem[lo:hi].tobytes()
    return machine, chips


def _free(machine, chips, frames, frame_pc, progress, media):
    """:func:`record` of a run that makes no call, from where ``machine`` is."""
    host = _Frames(machine, None, None, [], None, freerun.frame_cycles(machine.ntsc), None)
    host.buttons = buttons(machine, media.get("tape"), media.get("tape_play", ()))
    host.marks = []
    host.arm([] if frame_pc is None else [frame_pc])
    begin = host.init = machine.cycle
    host.go(begin + (frames + 1) * host.every, desc="sidtrace" if progress else None)
    return _framed(machine, chips, host, begin, frames, frame_pc is None)


def _framed(machine, chips, host, begin, frames, by_irq):
    """The writes of ``chips`` grouped by frame from ``host``'s marks, or ``by_irq`` from the
    VIC's interrupt entries."""
    marks = host.marks
    if by_irq:
        marks = [c for c, event in machine.events if c >= begin and event == "video_irq_entry"]
    if len(marks) < frames:
        raise ValueError(f"reached {len(marks)} of {frames} frames; check --frame-pc")
    writes = merge(*(_writes(base, chip) for base, chip in chips.items()))
    return _group(writes, [host.init, *marks], frames)


def _writes(base, chip):
    for cycle, reg, value, *pc in chip.drain_writes():
        yield (cycle, base - memmap.SID_BASE + reg, value, *pc)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def record(img, start, frames, song, play, frame_pc, inputs, drives, progress, detail, media=None):
    """Return init and play frames. The SID clock counts PHI1 cycles; with ``detail`` each
    write carries the pc of the instruction that made it (vagrant-moses ``NativeSid(pc=True)``,
    -1 for a host or DMA write). A ``start`` of None runs on from the reset with ``media``'s
    cartridge attached, or from ``READY`` with its tape (``freerun``'s ``cartridge``, ``tape``
    and ``tape_play``), its first frame from there."""
    ntsc = img.header.get("clock") == "NTSC"
    period = freerun.frame_cycles(ntsc)
    machine, chips = _boot(img, ntsc, detail, media)
    peripherals.prepare(machine, inputs, drives)
    if start is None:
        return _free(machine, chips, frames, frame_pc, progress, media or {})
    first = freerun.Call(start)
    repeat = None
    if play is not None:
        if img.kind == "psid":
            freerun.mask(machine)
        first = freerun.Call(start, song - 1, img.ports[start], True)
        repeat = freerun.Call(play, 0, img.ports[play], True)
    idle = freerun._idle(machine, img.merged())  # pylint: disable=protected-access
    freerun._loop(machine, idle)  # pylint: disable=protected-access
    host = _Frames(machine, {"pc": idle}, idle, [first], repeat, period, None)
    host.marks = []
    host.arm([frame_pc] if play is None and frame_pc is not None else ())
    begin = machine.cycle
    host.go(begin + (frames + 1) * period, desc="sidtrace" if progress else None)
    return _framed(machine, chips, host, begin, frames, play is None and frame_pc is None)


def _group(writes, boundaries, frames):
    groups = [[] for _ in range(frames + 1)]
    index = 0
    for cycle, *fields in writes:
        while index + 1 < len(boundaries) and cycle >= boundaries[index + 1]:
            index += 1
        if index > frames:
            break
        groups[index].append((cycle - boundaries[index], *fields))
    return groups
