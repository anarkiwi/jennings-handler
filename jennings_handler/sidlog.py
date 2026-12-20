"""SID bus writes grouped by freerun's paced calls, PC traps or VIC interrupt entries."""

from heapq import merge
from inspect import signature

from awhbitahl import freerun, peripherals
from cloudchaymber.isa import is_rmw
from vagrant_moses import c64, kernal, memmap, smc
from vagrant_moses.machine import Machine, NativeSid
from vagrant_moses.program import Program
from vagrant_moses.sid import sid_at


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


def _boot(img, ntsc, log_pc):
    roms = freerun.real_roms()
    models = img.header.get("models", [0])
    bases = img.header.get("sids", ["$D400"])
    options = {"pc": True} if log_pc else {}
    chips = {
        int(base[1:], 16): NativeSid("8580" if model == 2 else "6581", rows=False, **options)
        for base, model in zip(bases, models)
    }
    machine = Machine(ntsc=ntsc, roms=roms, sids=chips)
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


def _writes(base, chip):
    for cycle, reg, value, *pc in chip.drain_writes():
        yield (cycle, base - memmap.SID_BASE + reg, value, *pc)


def _pcs(rec, watch, chips):
    chunk = rec.writes(watch)
    if chunk.dropped:
        raise RuntimeError("SID write log overflow")
    for row in chunk.log:
        if smc.TARGETS[row["target"]] != "ram" and sid_at(chips, int(row["addr"])) is not None:
            yield int(row["pc"])
            if is_rmw(int(row["op"])):
                yield int(row["pc"])


def record(img, start, frames, song, play, frame_pc, inputs, drives, progress, detail):
    """Return init and play frames. The SID clock counts PHI1 cycles."""
    ntsc = img.header.get("clock") == "NTSC"
    period = freerun.frame_cycles(ntsc)
    log_pc = detail and "pc" in signature(NativeSid).parameters
    machine, chips = _boot(img, ntsc, log_pc)
    peripherals.prepare(machine, inputs, drives)
    first = freerun.Call(start)
    repeat = None
    if play is not None:
        if img.kind == "psid":
            freerun.mask(machine)
        first = freerun.Call(start, song - 1, img.ports[start], True)
        repeat = freerun.Call(play, 0, img.ports[play], True)
    idle = freerun._idle(machine, img.merged())  # pylint: disable=protected-access
    freerun._loop(machine, idle)  # pylint: disable=protected-access
    rec = watch = None
    if detail and not log_pc:
        rec = smc.Recorder(machine, bytes(machine.ram), banked=True)
        rec.begin()
        watch = rec.watch(memmap.SID_BASE, 0xDFFF, period)
    host = _Frames(machine, {"pc": idle}, idle, [first], repeat, period, rec)
    marks = host.marks = []
    host.arm([frame_pc] if play is None and frame_pc is not None else ())
    begin = machine.cycle
    pcs = []
    if rec:
        host.tick, host.step = lambda: pcs.extend(_pcs(rec, watch, chips)), period
    host.go(begin + (frames + 1) * period, desc="sidtrace" if progress else None)
    if rec:
        host.tick()
        rec.disarm()
    if play is None and frame_pc is None:
        marks = [c for c, event in machine.events if c >= begin and event == "video_irq_entry"]
    if len(marks) < frames:
        raise ValueError(f"reached {len(marks)} of {frames} frames; check --frame-pc")
    writes = merge(*(_writes(base, chip) for base, chip in chips.items()))
    if rec:
        writes = ((*row, pc) for row, pc in zip(writes, pcs, strict=True))
    return _group(writes, [host.init, *marks], frames)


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
