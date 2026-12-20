"""Differential playback of port-selected certificates on the C64."""

from collections import defaultdict
from functools import lru_cache

import numpy as np
from awhbitahl import facts, freerun, native
from cloudchaymber.isa import OPCODES, length
from cloudchaymber.opcodes import addresses
from jennings.devices.mpu6502 import HOME
from vagrant_moses import memmap, smc

from . import run, sidlog, song


@lru_cache(maxsize=1)
def _table():
    return np.frombuffer(smc.trace_table(), "<u2").tolist()


class _Mapped:
    """All instruction bytes and operand addresses in their actual CPU mapping."""

    def __init__(self):
        self.fetches = defaultdict(set)
        self.accesses = defaultdict(set)
        self.table = _table()
        self.pointers = defaultdict(set)

    def decode(self, m):
        cpu = m.mpu
        pc = cpu.pc
        bank = (m.port_data | ~m.port_dir) & 7
        op = m[pc]
        for i in range(length(op)):
            a = (pc + i) & 65535
            self.fetches[a, bank].add(m[a])
        at = addresses(m, pc, cpu.x, cpu.y, cpu.sp, cpu.a)
        if at["ptr"]:
            self.accesses[pc, False, bank].update(at["ptr"])
            self.pointers[pc, False].update(at["ptr"])
        for store, mask in ((False, 0x10), (True, 0x20)):
            if at["data"] and self.table[op] & mask:
                self.accesses[pc, store, bank].update(at["data"])


def _compare(name, expected, observed):
    if expected != observed:
        raise facts.Unproven(f"mapped replay disagrees on {name}")


def _sets(rows):
    return {key: set(vs) for key, vs in rows}


def replay(img, image, pc, got, *, witness=None):
    """Check a complete prefix, or every mapped operand of one synthetic call."""
    if HOME in got.executed:
        raise facts.Unproven("mapped replay executes the return sentinel")
    m = song.ready(img.header["clock"] == "NTSC", sidlog.devices(img)).clone()
    freerun.mask(m)
    m.ram[:] = image
    m[0], m[1] = image[:2]
    initial = native.mpu_of()
    cpu = m.mpu
    cpu.sp = initial.sp
    cpu.x, cpu.y, cpu.p = witness.regs if witness else (initial.x, initial.y, initial.p)
    rec = smc.Recorder(m, image)
    tracer = smc.Tracer(rec, smc.trace_table(), HOME, run.VOLATILE[0])
    count = 1 if witness else got.certificates[0]["calls"]
    capture = _Mapped()
    watch = (
        set(got.executed)
        if witness
        else {
            q
            for q, banks in got.banks.items()
            if len(banks) > 1
            or any(OPCODES[op][1] in ("ind", "indx", "indy") for op in got.fetches[q])
        }
    )
    # pylint: disable=protected-access
    host = freerun._Host(m, None, HOME, [], rec=rec, tracer=tracer)
    call = freerun.Call(pc)
    played = 0

    def enter(machine):
        nonlocal played
        if machine.mpu.pc != HOME:
            capture.decode(machine)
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
    m.set_trap(enter, watch | {HOME})
    m.run(m.cycle + count * facts.MAX_CYCLES)
    m.set_trap(None, set())
    _compare("completed calls", count, played)
    if witness:
        _compare("fetches by bank", got.bank_fetches, capture.fetches)
    if m.jammed or cpu.pc != HOME or cpu.sp != initial.sp:
        raise facts.Unproven("mapped C64 replay failed to return")
    _check(got, tracer.facts(), watch, capture)


def _check(got, actual, watch, capture):
    _compare("starts", got.executed, set(actual.starts))
    _compare("edges", got.edges, set(actual.edges))
    _compare("instruction banks", got.banks, _sets(actual.banks))
    data = _sets(actual.accesses)
    for key, at in capture.pointers.items():
        data.setdefault(key, set()).update(at)
    _compare("data", got.accesses, data)
    for (q, w), at in data.items():
        if q not in watch:
            (bank,) = got.banks[q]
            capture.accesses[q, w, bank].update(at)
    _compare("data by bank", got.bank_accesses, capture.accesses)
    outputs = {
        (bank, a)
        for (_, store, bank), addresses_ in capture.accesses.items()
        if store
        for a in addresses_
        if memmap.region(a, bank) == memmap.IO
    }
    _compare("output stores", got.outputs, outputs)
    _compare("opcodes", {q: set(got.fetches[q]) for q in got.executed}, _sets(actual.fetches))


def verify(img, pc, witness):
    replay(img, witness.state, pc, witness.facts, witness=witness)
