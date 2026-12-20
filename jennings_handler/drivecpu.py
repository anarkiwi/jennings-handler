"""A disk drive's CPU under debug: the names of its model's address space, and one instruction
run by vagrant-moses' native drive step."""

from __future__ import annotations

from functools import lru_cache

from dejennings.space import space as address_space

__all__ = ["cpu_name", "drive_names", "drive_step", "drop_all", "entered", "tag", "unstep"]

#: The 6502's NMI and IRQ vectors, where an interrupt the drive takes enters.
VECTORS = ((0xFFFA, "nmi"), (0xFFFE, "irq"))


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
    """Pass over every CPU's waiting hits and the breakpoint owed behind them (a drive's
    waiting step or run to a cycle with them)."""
    for u in (None, *units):
        m.drop_hits(u)


def unstep(m, unit):
    """Drop drive ``unit``'s waiting step or run to a cycle when nothing else waits there:
    ``drop_hits`` drops both, so a waiting hit keeps the step."""
    if m.pending_step(unit) is not None and not m.pending_hits(unit):
        if m.pending_break(unit) is None:
            m.drop_hits(unit)


def entered(m, unit, pc):
    """``irq`` or ``nmi``: the vector of drive ``unit`` that an interrupt step landed on at
    ``pc``, else ``interrupt``."""
    for at, name in VECTORS:
        lo, hi = m.drive_read(unit, at, 2)
        if lo | hi << 8 == pc:
            return name
    return "interrupt"


def drive_step(m, unit, end, units):
    """Run ``m`` until drive ``unit`` starts its next instruction (vagrant-moses
    ``drive_step``), passing over the stops of the C64 and the other ``units``.

    The step's stop (``step``, ``interrupt`` on entering a handler, or the unit's own hit
    there); None when the C64 reaches cycle ``end`` or jams first.
    """
    t0 = m.drive_cpu(unit)[6]
    drop_all(m, units)
    others = [u for u in (None, *units) if u != unit]
    while not m.jammed:
        hit = m.drive_step(unit, limit=end)
        if hit is None:
            break
        if hit.unit == unit and m.pending_step(unit) is None and m.drive_cpu(unit)[6] > t0:
            drop_all(m, units)
            return hit
        for u in others:
            m.drop_hits(u)
    m.drop_hits(unit)
    return None
