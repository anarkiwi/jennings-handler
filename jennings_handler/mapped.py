"""Differential playback of port-selected certificates on the C64."""

from awhbitahl import facts, freerun, native
from cloudchaymber.isa import pointer_bytes
from jennings.devices.mpu6502 import HOME
from vagrant_moses import memmap, smc

from . import run, sidlog, song


def _compare(name, expected, observed):
    if expected != observed:
        detail = ""
        if isinstance(expected, (set, frozenset)):
            detail = (
                f" (certificate only {min(expected-observed,default=None)}, "
                f"machine only {min(observed-expected,default=None)})"
            )
        raise facts.Unproven(f"mapped replay disagrees on {name}{detail}")


def _sets(rows):
    return {key: set(vs) for key, vs in rows}


def _indirect(m, jumps):
    q = m.mpu.pc
    if m[q] != 0x6C:
        return
    bank = (m.port_data | ~m.port_dir) & 7
    lo, hi = pointer_bytes(m, q)
    if memmap.region(lo, bank) == memmap.IO:
        raise facts.Unproven(f"indirect jump through mapped I/O at ${lo:04X}")
    jumps.add((q, bank, lo, m[lo] | m[hi] << 8))


def _play(img, image, pc, count, regs=None, sample=None, watch=()):
    m = song.ready(img.header["clock"] == "NTSC", sidlog.devices(img)).clone()
    freerun.mask(m)
    m.ram[:] = image
    m[0], m[1] = image[:2]
    initial = native.mpu_of()
    cpu = m.mpu
    cpu.sp = initial.sp
    cpu.x, cpu.y, cpu.p = regs or (initial.x, initial.y, initial.p)
    rec = smc.Recorder(m, image)
    tracer = smc.Tracer(rec, smc.trace_table(), HOME, run.VOLATILE[0])
    tracer.track_operands(sample)
    # pylint: disable=protected-access
    host = freerun._Host(m, None, HOME, [], rec=rec, tracer=tracer)
    call = freerun.Call(pc)
    played = 0
    jumps = set()

    def enter(machine):
        nonlocal played
        if machine.mpu.pc != HOME:
            _indirect(machine, jumps)
            return False
        if machine.mpu.sp != initial.sp:
            machine.stop = True
            return False
        if played:
            tracer.snap()
            tracer.phase(tracer.NONE)
        if played == count:
            machine.stop = True
            return False
        if played:
            rec.next_call()
        else:
            rec.begin()
        host._enter(machine, call)
        host.phased.clear()
        host.hosted.clear()
        rec.deadline = machine.cycle + facts.MAX_CYCLES
        played += 1
        return True

    cpu.pc = HOME
    m.set_trap(enter, {HOME, *watch})
    m.run(m.cycle + count * facts.MAX_CYCLES)
    m.set_trap(None, set())
    _compare("completed calls", count, played)
    if m.jammed or cpu.pc != HOME or cpu.sp != initial.sp:
        raise facts.Unproven("mapped C64 replay failed to return")
    return tracer.facts(), tracer.operands(), jumps


def replay(img, image, pc, got, *, witness=None):
    """Check every instruction and mapped operand over the full prefix."""
    if HOME in got.executed:
        raise facts.Unproven("mapped replay executes the return sentinel")
    count = 1 if witness else got.certificates[0]["calls"]
    watch = {q for q in got.executed if 0x6C in got.fetches.get(q, ())}
    actual, bus, jumps = _play(
        img, image, pc, count, witness.regs if witness else None, watch=watch
    )
    _compare("starts", got.executed, set(actual.starts))
    _compare("edges", got.edges, set(actual.edges))
    _compare("instruction banks", got.banks, _sets(actual.banks))
    rows = facts.elements(got)
    _compare("fetches by bank", rows["bank_fetch"], bus.fetches)
    data = {(q, w, b, a) for q, w, b, _, a, _ in bus.values}
    _compare("data by bank", rows["bank_access"], data)
    _compare("operand values", rows["bank_value"], bus.values)
    _compare("indexed operands", rows["bank_base"], bus.bases)
    _compare("indirect jumps", rows["bank_jump"], jumps)
    outputs = {(b, a) for _, w, b, a in data if w and memmap.region(a, b) == memmap.IO}
    _compare("output stores", got.outputs, outputs)


def samples(img, data, pc, addr):
    """Certified song values visible at the start of a given instruction."""
    if HOME in data.got.executed:
        raise facts.Unproven("mapped replay executes the return sentinel")
    for state, cert in zip(data.states, data.got.certificates, strict=True):
        _, bus, _ = _play(img, state.memory, data.play, cert["calls"], sample=(pc, addr))
        for name, rows in (
            ("bank_fetch", bus.fetches),
            ("bank_value", bus.values),
            ("bank_base", bus.bases),
        ):
            if name not in cert["own"]:
                raise run.RunError("saved play lacks mapped operand evidence")
            _compare(name, set(cert["own"][name]), rows)
        for bank, v in sorted(bus.sampled):
            if v is None:
                raise run.RunError(f"mapped I/O at ${addr:04X} in bank {bank} cannot be sampled")
            yield bank, state.label + 1, v


def verify(img, pc, witness):
    replay(img, witness.state, pc, witness.facts, witness=witness)
