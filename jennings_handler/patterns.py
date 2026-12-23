"""Observed CPU operations, address sequences and device activity."""

from functools import cache

import numpy as np
from awhbitahl.copies import MEMORY
from cloudchaymber.flow.semantics import deps, roles
from vagrant_moses import regnames
from vagrant_moses.machine import ACCESS_CHIPS

_RAM = ACCESS_CHIPS.index("ram")
_REGS = ("A", "X", "Y")


def _groups(*columns):
    if columns[0].size:
        order = np.lexsort(columns)
        changes = np.zeros(len(order) - 1, bool)
        for col in columns:
            values = col[order]
            changes |= values[:-1] != values[1:]
        yield from np.split(order, np.flatnonzero(changes) + 1)


def _site(row):
    return {key: int(row[key]) for key in ("pc", "cycle", "mapping")}


def _devices(events):
    selected = events[
        np.isin(events["chip"], [ACCESS_CHIPS.index(chip) for chip in ("sid", "vic")])
    ]
    for ids in _groups(*(selected[k] for k in ("pc", "mapping", "addr", "chip", "write"))):
        row = selected[ids[0]]
        reg = regnames.lookup(int(row["addr"]))
        chip = ACCESS_CHIPS[row["chip"]]
        if not reg or not reg.name.startswith(chip.upper() + "_"):
            continue
        kind = chip
        if reg.name == "VIC_RASTER":
            kind = "raster"
        elif reg.name.startswith("VIC_SP") or reg.name in ("VIC_MSIGX", "VIC_YXPAND", "VIC_XXPAND"):
            kind = "sprite"
        yield {
            **_site(row),
            "kind": kind,
            "register": reg.name,
            "index": reg.index,
            "address": int(row["addr"]),
            "write": bool(row["write"]),
            "count": len(ids),
            "value": int(row["value"]),
        }


def _memory(history, events):
    table = roles()
    indexed = np.array([r.mode in ("absx", "absy", "zpx", "zpy") for r in table])
    indirect = np.array([r.mode in ("ind", "indx", "indy") for r in table])
    step = np.array([r.mstep for r in table])
    ops = events["op"]
    ram = events["chip"] == _RAM
    positions = np.flatnonzero(ram & events["write"] & (step[ops] != 0))
    for ids in _groups(*(events[k][positions] for k in ("pc", "mapping", "addr", "op"))):
        indices = positions[ids]
        row = events[indices[0]]
        delta = int(step[row["op"]])
        prior = events[indices - 1]
        matched = (
            (prior["start"] == events["start"][indices])
            & (prior["addr"] == row["addr"])
            & (~prior["write"])
            & (prior["chip"] == _RAM)
        )
        if matched.all() and np.all(
            (prior["value"].astype(int) + delta) & 255 == events["value"][indices]
        ):
            yield {
                **_site(row),
                "kind": "counter",
                "address": int(row["addr"]),
                "step": delta,
                "count": len(ids),
                "before": int(prior[0]["value"]),
                "after": int(row["value"]),
            }
    ptr = np.flatnonzero(indirect[ops] & np.r_[True, events["start"][1:] != events["start"][:-1]])
    ptr = ptr[ptr + 1 < len(events)]
    ptr = ptr[events["start"][ptr] == events["start"][ptr + 1]]
    for ids in _groups(
        *(events[k][ptr] for k in ("pc", "mapping", "addr")), events["addr"][ptr + 1]
    ):
        i = ptr[ids[0]]
        low, high = events[i], events[i + 1]
        yield {
            **_site(low),
            "kind": "pointer",
            "low": int(low["addr"]),
            "high": int(high["addr"]),
            "count": len(ids),
            "base": int(low["value"]) | (int(high["value"]) << 8),
        }
    rows = events[ram & indexed[ops]]
    fetch = history["cycle"].searchsorted(rows["start"])
    raw = history["bytes"][fetch]
    base = (
        raw[:, 1].astype(int)
        + (raw[:, 2].astype(int) << 8) * np.array([r.len == 3 for r in table])[rows["op"]]
    )
    for ids in _groups(*(rows[k] for k in ("pc", "mapping", "op", "write")), base):
        row = rows[ids[0]]
        first = int(base[ids[0]])
        offsets = np.unique((rows["addr"][ids].astype(int) - first) & 255)
        if len(offsets) > 1:
            yield {
                **_site(row),
                "kind": "array",
                "base": first,
                "index": table[row["op"]].mode[-1].upper(),
                "offsets": offsets.tolist(),
                "stride": int(np.gcd.reduce(np.diff(offsets))),
                "write": bool(row["write"]),
                "count": len(ids),
            }


@cache
def _register_masks(reg):
    table = roles()
    return (
        np.array([reg in r.writes for r in table]),
        np.array([r.stored == reg and not r.stack for r in table]),
        np.array([r.value == "load" and r.arg == reg for r in table]),
        np.array([r.mode == "imm" for r in table]),
    )


def _blocks(history, events, spans, positions, reg):
    """Require a reaching register load within the uninterrupted span for every destination."""
    writes, stores, loads, literal = _register_masks(reg)
    defs = positions[writes[history["bytes"][positions, 0]]]
    rows = events[events["write"] & (events["chip"] == _RAM) & stores[events["op"]]]
    if not defs.size or not rows.size:
        return
    ix = history["cycle"].searchsorted(rows["start"])
    segment = spans[:, 0].searchsorted(ix, "right") - 1
    prev = defs.searchsorted(ix) - 1
    at = defs[prev]
    op = history["bytes"][at, 0]
    valid = (prev >= 0) & (at >= spans[segment, 0]) & loads[op]
    source = events["start"].searchsorted(history["cycle"][at], "right") - 1
    reads = events[source]
    matched = (
        (reads["start"] == history["cycle"][at])
        & (~reads["write"])
        & (reads["value"] == rows["value"])
    )
    memory = np.array([chip in MEMORY for chip in ACCESS_CHIPS])
    copy = matched & memory[reads["chip"]] & (~literal[op]) & (reads["addr"] != rows["addr"])
    fill = literal[op] & (history["bytes"][at, 1] == rows["value"])
    dst = np.diff(rows["addr"].astype(int))
    same = (np.diff(segment) == 0) & (np.diff(rows["pc"]) == 0) & (np.diff(history["pc"][at]) == 0)
    same &= (np.diff(rows["mapping"]) == 0) & (np.diff(history["mapping"][at]) == 0)
    for kind, mask, equal in (
        ("copy", copy, (np.diff(reads["addr"].astype(int)) == dst) & (np.diff(reads["chip"]) == 0)),
        ("fill", fill, np.diff(rows["value"]) == 0),
    ):
        pairs = same & equal & mask[:-1] & mask[1:] & valid[:-1] & valid[1:]
        for step in (1, -1):
            edges = np.flatnonzero(pairs & (dst == step))
            if edges.size:
                for run in np.split(edges, np.flatnonzero(np.diff(edges) != 1) + 1):
                    i = run[0]
                    evidence = (
                        {"source": int(reads[i]["addr"]), "chip": ACCESS_CHIPS[reads[i]["chip"]]}
                        if kind == "copy"
                        else {"value": int(rows[i]["value"])}
                    )
                    yield {
                        **_site(rows[i]),
                        "kind": kind,
                        "destination": int(rows[i]["addr"]),
                        "load": int(history["pc"][at[i]]),
                        "step": step,
                        "length": len(run) + 1,
                        **evidence,
                    }


def _expressions(history, positions):
    """Give one-step expressions per executed operation and immediate operand."""
    table = roles()
    classes = ("step", "arith", "logic", "shift", "compare", "move")
    eligible = np.array([r.value in classes for r in table])
    rows = history[positions[eligible[history["bytes"][positions, 0]]]]
    raw = rows["bytes"]
    sizes = np.array([r.len for r in table])[raw[:, 0]]
    raw[sizes < 2, 1] = 0
    raw[sizes < 3, 2] = 0
    for ids in _groups(rows["pc"], rows["mapping"], raw[:, 0], raw[:, 1], raw[:, 2]):
        row = rows[ids[0]]
        op = int(row["bytes"][0])
        role = table[op]
        deps_by_output, _ = deps(op)
        dest = next((r for r in _REGS if r in deps_by_output), None)
        if role.value == "compare":
            dest = "Z"
        if dest is None:
            continue
        args = []
        for src in sorted(deps_by_output[dest], key=str):
            if isinstance(src, str):
                args.append(src)
            elif src[0] == "O":
                args.append(f"${int(row['bytes'][src[1]]):02X}")
            else:
                args.append(f"read[{src[1]}]")
        expr = f"{dest} = {role.mn}({', '.join(args)})"
        yield {**_site(row), "expression": expr, "count": len(ids)}


def summarize(history, events, spans, positions):
    patterns = list(_devices(events))
    if events.size:
        patterns.extend(_memory(history, events))
        for reg in _REGS:
            patterns.extend(_blocks(history, events, spans, positions, reg))
    return patterns, list(_expressions(history, positions))
