"""A CPU under debug: its registers and clock, and for a disk drive's the names of its model's
address space and one instruction run by vagrant-moses' native drive step."""

from __future__ import annotations

from functools import lru_cache

from dejennings.space import space as address_space

__all__ = [
    "REGS",
    "cpu_name",
    "drive_names",
    "drive_step",
    "drop_all",
    "entered",
    "reg",
    "registers",
    "tag",
    "unstep",
]

#: The 6502's NMI and IRQ vectors, where an interrupt the drive takes enters.
VECTORS = ((0xFFFA, "nmi"), (0xFFFE, "irq"))


#: A CPU's registers and ``cycle``, its own clock, as a session lists them.
REGS = ("a", "x", "y", "sp", "p", "pc", "cycle")
#: The order of vagrant-moses ``drive_cpu``.
_DRIVE_CPU = ("pc", "a", "x", "y", "sp", "p", "cycle")


def reg(m, unit, name):
    """``name`` (of :data:`REGS`) on ``m``'s C64 (``unit`` None) or on its drive ``unit``."""
    if unit is not None:
        return m.drive_cpu(unit)[_DRIVE_CPU.index(name)]
    return m.cycle if name == "cycle" else getattr(m.mpu, name)


def registers(m, unit):
    """``{name: value}`` of :data:`REGS` on ``m``'s C64 (``unit`` None) or its drive ``unit``."""
    if unit is None:
        return {name: reg(m, None, name) for name in REGS}
    got = dict(zip(_DRIVE_CPU, m.drive_cpu(unit)))
    return {name: got[name] for name in REGS}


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
    """Cancel a drive step without consuming queued watch hits."""
    if m.pending_step(unit) is not None and m.pending_break(unit) is None:
        m.drop_hits(unit, hits=False)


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
    t0 = reg(m, unit, "cycle")
    drop_all(m, units)
    others = [u for u in (None, *units) if u != unit]
    while not m.jammed:
        hit = m.drive_step(unit, limit=end)
        if hit is None:
            break
        if hit.unit == unit and m.pending_step(unit) is None and reg(m, unit, "cycle") > t0:
            drop_all(m, units)
            return hit
        for u in others:
            m.drop_hits(u)
    m.drop_hits(unit)
    return None
