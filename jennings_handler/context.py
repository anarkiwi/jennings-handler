"""Execution context for a write, including active interrupt frames and banking."""

import numpy as np
from vagrant_moses.machine import ACCESS_CHIPS


def _frames(history, events):
    vectors = events[
        ((events["op"] == 256) | (events["op"] == 0))
        & ~events["write"]
        & np.isin(events["addr"], [0xFFFA, 0xFFFE])
    ]
    returns = history["cycle"][history["bytes"][:, 0] == 0x40]
    end = len(returns)
    closed = 0
    for vector in reversed(vectors):
        start = int(vector["start"])
        pos = returns.searchsorted(start)
        closed += end - pos
        end = pos
        if closed:
            closed -= 1
            continue
        lo = events["cycle"].searchsorted(start)
        frame = events[lo : lo + 5]
        if len(frame) != 5 or not (frame["start"] == start).all():
            continue
        if not (frame["write"][:3].all() and not frame["write"][3:].any()):
            continue
        kind = "BRK" if not vector["op"] else "NMI" if vector["addr"] == 0xFFFA else "IRQ"
        yield {
            "kind": kind,
            "cycle": start,
            "pc": int(vector["pc"]),
            "vector": int(vector["addr"]),
            "handler": int.from_bytes(frame["value"][3:].tobytes(), "little"),
            "return_pc": int.from_bytes(frame["value"][:2].tobytes(), "big"),
            "status": int(frame["value"][2]),
            "stack": frame["addr"][:3].tolist(),
        }


def _bank(history, events):
    maps = history["mapping"]
    changed = np.flatnonzero(maps[1:] != maps[:-1])
    if changed.size == 0:
        return None
    at = changed[-1]
    start, stop = history["cycle"][at : at + 2]
    a, b = events["cycle"].searchsorted([start, stop])
    rows = events[a:b]
    writes = rows[
        rows["write"]
        & ~rows["dummy"]
        & np.isin(rows["chip"], [ACCESS_CHIPS.index(c) for c in ("port", "io1", "io2")])
    ]
    return {
        "from": int(maps[at]),
        "to": int(maps[at + 1]),
        "cycle": int(stop),
        "writes": [{k: int(row[k]) for k in ("cycle", "addr", "pc", "value")} for row in writes],
    }


def _inputs(trace, definitions):
    changes = getattr(trace, "scheduled", ())
    if not changes:
        return
    for node in definitions:
        for item in node["inputs"]:
            read = item.get("read")
            if not read or read["chip"] != "cia1" or read["addr"] & 15 > 1:
                continue
            latest = {}
            for cycle, kind, *args in changes:
                if cycle > read["cycle"]:
                    break
                if kind in ("joy", "key"):
                    latest[kind, *args[:-1]] = (cycle, kind, *args)
            if latest:
                item["scheduled_inputs"] = list(latest.values())


def evidence(trace, k, definitions):
    cycle = trace.events["start"][k]
    history = trace.history
    events = trace.events
    start = max((c for c in trace.calls if c <= cycle), default=0)
    a, b = history["cycle"].searchsorted([start, cycle])
    rows = history[a:b]
    end = b + int(b < len(history) and history["cycle"][b] == cycle)
    lo, hi = events["cycle"].searchsorted([start, cycle])
    _inputs(trace, definitions)
    return {
        "interrupts": list(_frames(rows, events[lo:hi])),
        "bank_change": _bank(history[a:end], events[lo:hi]),
    }
