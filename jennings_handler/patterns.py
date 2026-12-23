"""Observed CPU operations, address sequences and device activity."""

from functools import cache

import numpy as np
from awhbitahl.copies import MEMORY
from cloudchaymber.flow.graph import branch_target
from cloudchaymber.flow.semantics import deps, roles
from vagrant_moses import regnames
from vagrant_moses.machine import ACCESS_CHIPS

from .history import normalize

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


def _expressions(history, positions, spans, events):
    """Give one-step expressions per executed operation and immediate operand."""
    table = roles()
    classes = ("load", "step", "arith", "logic", "shift", "compare", "move")
    eligible = np.array([r.value in classes for r in table])
    ops = history["bytes"][positions, 0]
    definitions = {
        name: positions[np.array([name in r.writes for r in table])[ops]]
        for name in (*_REGS, "C", "D")
    }
    indices = positions[eligible[ops]]
    rows = history[indices]
    raw = rows["bytes"]
    normalize(raw)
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
        pos = indices[ids[0]]
        start = spans[spans[:, 0].searchsorted(pos, "right") - 1, 0]
        args = []
        inputs = []
        reads = events["start"].searchsorted(row["cycle"])
        for src in sorted(deps_by_output[dest], key=str):
            if isinstance(src, str):
                args.append(src)
                sites = definitions.get(src)
                if sites is not None:
                    prev = sites.searchsorted(pos) - 1
                    if prev >= 0 and sites[prev] >= start:
                        definition = history[sites[prev]]
                        inputs.append(
                            {
                                "register": src,
                                **_site(definition),
                                "operation": table[definition["bytes"][0]].mn,
                            }
                        )
            elif src[0] == "O":
                args.append(f"${int(row['bytes'][src[1]]):02X}")
            else:
                args.append(f"read[{src[1]}]")
                k = reads + src[1]
                if (
                    k < len(events)
                    and events["start"][k] == row["cycle"]
                    and not events["write"][k]
                ):
                    transfer = events[k]
                    inputs.append(
                        {
                            "read": src[1],
                            "address": int(transfer["addr"]),
                            "chip": ACCESS_CHIPS[transfer["chip"]],
                            "value": int(transfer["value"]),
                            "cycle": int(transfer["cycle"]),
                        }
                    )
        expr = f"{dest} = {role.mn}({', '.join(args)})"
        yield {
            **_site(row),
            "expression": expr,
            "count": len(ids),
            "evidence": "observed",
            "inputs": inputs,
        }


def summarize(history, events, spans, positions):
    patterns = list(_devices(events))
    if events.size:
        patterns.extend(_memory(history, events))
        for reg in _REGS:
            patterns.extend(_blocks(history, events, spans, positions, reg))
    for item in patterns:
        item["evidence"] = "verified" if item["kind"] in ("copy", "fill", "counter") else "observed"
    patterns.extend(_scales(history, positions, spans))
    return (
        patterns,
        list(_expressions(history, positions, spans, events)),
        list(_conditions(history, positions, spans)),
    )


def _scales(history, positions, spans):
    """Exact unsigned byte identities for contiguous shifts without carry input."""
    table = roles()
    mask = np.array([r.mode == "acc" and r.mn in ("ASL", "LSR") for r in table])
    shifts = positions[mask[history["bytes"][positions, 0]]]
    if not shifts.size:
        return
    segment = spans[:, 0].searchsorted(shifts, "right")
    ops = history["bytes"][shifts, 0]
    split = (np.diff(shifts) != 1) | (np.diff(ops) != 0) | (np.diff(segment) != 0)
    groups = {}
    for run in np.split(shifts, np.flatnonzero(split) + 1):
        row = history[run[0]]
        if len(run) >= 8:
            continue
        left = table[row["bytes"][0]].mn == "ASL"
        key = int(row["pc"]), int(row["mapping"]), left, len(run)
        factor = 1 << len(run)
        item = groups.setdefault(
            key,
            {
                **_site(row),
                "kind": "multiply" if left else "divide",
                "factor": factor,
                "expression": f"A = (A * {factor}) & $ff" if left else f"A = A // {factor}",
                "evidence": "verified",
                "count": 0,
                "end_cycle": int(history["cycle"][run[-1]]),
            },
        )
        item["count"] += 1
    yield from groups.values()


def _conditions(history, positions, spans):
    table = roles()
    ops = history["bytes"][:, 0]
    branch = np.array([r.ctrl[0] == "br" for r in table])
    ix = positions[branch[ops[positions]]]
    if not ix.size:
        return
    segments = spans[:, 0].searchsorted(ix, "right") - 1
    source = np.full(len(ix), -1)
    for flag in ("N", "Z", "C", "V"):
        uses = np.array([flag in r.reads for r in table])[ops[ix]]
        writes = np.array([flag in r.writes for r in table])
        definitions = positions[writes[ops[positions]]]
        if definitions.size:
            prev = definitions.searchsorted(ix) - 1
            at = definitions[prev]
            valid = uses & (prev >= 0) & (at >= spans[segments, 0])
            source[valid] = at[valid]
    rows = history[ix]
    raw = history["bytes"][source]
    normalize(raw)
    raw[source < 0] = 0
    successors = np.where(
        ix + 1 < spans[segments, 1],
        history["pc"][np.minimum(ix + 1, len(history) - 1)].astype(int),
        -1,
    )
    for ids in _groups(
        rows["pc"],
        rows["mapping"],
        *rows["bytes"][:, :2].T,
        np.where(source < 0, -1, history["pc"][source].astype(int)),
        history["mapping"][source],
        *raw.T,
    ):
        i = ids[0]
        row = rows[i]
        op, delta = row["bytes"][:2]
        role = table[op]
        pc = int(row["pc"])
        target = branch_target(pc, int(delta))
        fall = (pc + 2) & 65535
        taken = int(np.count_nonzero(successors[ids] == target)) if target != fall else 0
        skipped = int(np.count_nonzero(successors[ids] == fall)) if target != fall else 0
        (flag,) = role.reads
        bit = role.ctrl[2]
        item = {
            **_site(row),
            "evidence": "observed",
            "branch": role.mn,
            "target": target,
            "taken": taken,
            "fallthrough": skipped,
            "unknown": len(ids) - taken - skipped,
            "predicate": f"{flag} == {bit}",
        }
        if source[i] >= 0:
            definition = history[source[i]]
            producer = table[raw[i, 0]]
            item["producer"] = {**_site(definition), "operation": producer.mn}
            if producer.value == "compare" and producer.mode == "imm" and flag in ("C", "Z"):
                relation = {"C": ("<", ">="), "Z": ("!=", "==")}[flag][bit]
                item["predicate"] = (
                    f"{producer.arg}@{int(definition['cycle'])} {relation} ${raw[i,1]:02X}"
                )
        yield item
