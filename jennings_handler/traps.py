"""Native debugger traps for the C64 and attached drives."""


def set_watch(m, w):
    if w.unit is None:
        return m.watchpoint(w.lo, w.hi, w.kind, dummy=w.dummy)
    return m.drive_watchpoint(w.unit, w.lo, w.hi, w.kind, dummy=w.dummy)


def clear_watches(m, units):
    for w in m.watchpoints():
        m.clear_watchpoint(w.id)
    for unit in units:
        for w in m.drive_watchpoints(unit):
            m.drive_clear_watchpoint(unit, w.id)


def set_break(m, unit, pc):
    return m.breakpoint(pc) if unit is None else m.drive_breakpoint(unit, pc)


def clear_break(m, unit, bid):
    if unit is None:
        m.clear_breakpoint(bid)
    else:
        m.drive_clear_breakpoint(unit, bid)
