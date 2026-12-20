"""A disk drive's CPU under debug: the names of its model's address space, where its next
instruction may start, and one instruction run by vagrant-moses' drive breakpoints."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from dejennings.decode import decode
from dejennings.space import space as address_space

__all__ = ["cpu_name", "drive_names", "drive_step", "drop_all", "next_pcs", "tag"]

_JSR, _RTI, _RTS, _JMPI = 0x20, 0x40, 0x60, 0x6C
#: A 6502's NMI, reset and IRQ vectors, where an interrupt or ``BRK`` enters.
_VECTORS = (0xFFFA, 0xFFFC, 0xFFFE)


@lru_cache(maxsize=None)
def drive_names(model):
    """``{address: name}`` of drive ``model``'s registers, job queue and buffers (dejennings
    ``space(model).hardware_name``)."""
    sp = address_space(model)
    found = ((a, sp.hardware_name(a, 0)) for a in range(0x10000))
    return {a: n for a, n in found if n is not None}


def cpu_name(unit):
    """``c64``, or ``drive UNIT``."""
    return "c64" if unit is None else "drive %d" % unit


def tag(unit):
    """The CPU a stop or a listed breakpoint names: ``drive UNIT ``, nothing for the C64."""
    return "" if unit is None else "drive %d " % unit


def drop_all(m, units):
    """Pass over every CPU's waiting hits and the breakpoint owed behind them."""
    for u in (None, *units):
        m.drop_hits(u)


def next_pcs(m, unit):
    """Every address drive ``unit``'s next instruction may start at, sorted.

    The static successors and ``JSR`` callee (dejennings ``decode``), the return ``RTS`` or
    ``RTI`` pulls, a ``JMP (ind)``'s target with and without the page wrap, and the vectors.
    """
    pc, _, _, _, sp, _, _ = m.drive_cpu(unit)
    img = np.zeros(0x10000, np.uint8)
    img[[pc, (pc + 1) & 0xFFFF, (pc + 2) & 0xFFFF]] = np.frombuffer(
        m.drive_read(unit, pc, 3), np.uint8
    )
    insn = decode(img, pc)
    out = {t for _, t in insn.succ}

    def word(lo, hi):
        return m.drive_read(unit, lo & 0xFFFF, 1)[0] | m.drive_read(unit, hi & 0xFFFF, 1)[0] << 8

    stack = [0x100 | ((sp + k) & 0xFF) for k in range(1, 4)]
    if insn.op == _JSR:
        out.add(insn.target)
    elif insn.op == _RTS:
        out.add((word(stack[0], stack[1]) + 1) & 0xFFFF)
    elif insn.op == _RTI:
        out.add(word(stack[1], stack[2]))
    elif insn.op == _JMPI:
        ptr = insn.operand
        out.update((word(ptr, ptr + 1), word(ptr, (ptr & 0xFF00) | ((ptr + 1) & 0xFF))))
    out.update(word(v, v + 1) for v in _VECTORS)
    return sorted(out)


def drive_step(m, unit, end, drop):
    """Run ``m`` until drive ``unit`` starts its next instruction, by a breakpoint on each of
    :func:`next_pcs`, passing over every stop met (``drop()`` its hits): True once there,
    False when the C64 reaches cycle ``end`` or jams first."""
    t0 = m.drive_cpu(unit)[6]
    ids = [m.drive_breakpoint(unit, a) for a in next_pcs(m, unit)]
    try:
        while m.cycle < end and not m.jammed:
            drop()
            m.run(end, boundary=True)
            hit = m.last_stop
            if hit is not None and hit.unit == unit and m.drive_cpu(unit)[6] > t0:
                drop()
                return True
    finally:
        for i in ids:
            m.drive_clear_breakpoint(unit, i)
    return False
