"""Identify observed RAM uses from instruction operands and physical data transfers."""

from functools import cache

import numpy as np
from cloudchaymber.flow.semantics import role as opcode_role, roles
from vagrant_moses.machine import ACCESS_CHIPS

from . import links, run

_TAGS = ("direct", "indexed", "pointer low", "pointer high", "indirect target")


@cache
def _opcodes():
    table = roles()
    return (
        np.array([not (r.stack or r.mn in ("JSR", "RTS", "RTI", "BRK")) for r in table]),
        np.array([r.mode in ("ind", "indx", "indy") for r in table]),
        np.array([r.mode in ("absx", "absy", "zpx", "zpy") for r in table]),
        np.array([r.mn in ("INC", "DEC") for r in table]),
    )


def _uses(events):
    direct, indirect, indexed, _ = _opcodes()
    ops = events["op"]
    ram = (events["chip"] == ACCESS_CHIPS.index("ram")) & direct[ops]
    positions = np.arange(len(events))
    start = np.r_[True, events["start"][1:] != events["start"][:-1]]
    ordinal = positions - np.maximum.accumulate(np.where(start, positions, 0))
    role = np.select(
        (indirect[ops] & (ordinal < 2), indirect[ops], indexed[ops]), (2 + ordinal, 4, 1), default=0
    )
    return ram, role


def _witness(history, events, i, use):
    row = events[i]
    entry = {key: int(row[key]) for key in ("cycle", "pc", "mapping", "value")}
    if use == "indexed":
        idx = history["cycle"].searchsorted(row["start"])
        mode = opcode_role(int(row["op"])).mode
        if idx < len(history) and history[idx]["cycle"] == row["start"]:
            raw = history[idx]["bytes"]
            base = int(raw[1]) | (int(raw[2]) << 8 if mode.startswith("abs") else 0)
            offset = (int(row["addr"]) - base) & 255
            entry.update(index=mode[-1].upper(), base=base, offset=offset)
    elif use in ("pointer low", "pointer high", "indirect target"):
        start = int(events["start"].searchsorted(row["start"]))
        if start + 1 < len(events) and events[start + 1]["start"] == row["start"]:
            lo, hi = events[start : start + 2]
            entry.update(
                pointer=[int(lo["addr"]), int(hi["addr"])],
                base=int(lo["value"]) | (int(hi["value"]) << 8),
            )
            if start + 2 < len(events) and events[start + 2]["start"] == row["start"]:
                entry["target"] = int(events[start + 2]["addr"])
    return entry


def classify(history, events, address=None):
    """Group data RAM by observed use with first read and write witnesses."""
    if not events.size:
        return [], events
    ram, role = _uses(events)
    if address is not None:
        ram &= events["addr"] == address
    indices = np.flatnonzero(ram)
    selected = events[indices]
    keys = (role[indices] << 16) | selected["addr"]
    unique, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    write = selected["write"]
    writes = np.bincount(inverse[write], minlength=len(unique))
    readers = np.full(len(unique), len(events))
    writers = readers.copy()
    np.minimum.at(readers, inverse[~write], indices[~write])
    np.minimum.at(writers, inverse[write], indices[write])
    increment = np.zeros(len(unique), bool)
    increment[inverse[_opcodes()[3][selected["op"]]]] = True
    result = []
    for i, key in enumerate(unique.tolist()):
        use = _TAGS[key >> 16]
        evidence = {
            label: _witness(history, events, k, use)
            for label, k in (("read", readers[i]), ("write", writers[i]))
            if k < len(events)
        }
        item = {
            "address": key & 65535,
            "use": use,
            "reads": int(counts[i] - writes[i]),
            "writes": int(writes[i]),
            "evidence": evidence,
        }
        if increment[i]:
            item["operation"] = "increment or decrement"
        result.append(item)
    return result, selected


def explain(query, trace, address, scope):
    events = trace.events
    starts = events["start"][events["addr"] == address]
    selected = events[
        ~events["dummy"] & (events["op"] < 256) & np.isin(events["start"], starts, kind="sort")
    ]
    records, rows = classify(trace.history, selected, address)
    if not records:
        raise run.RunError(f"no observed RAM variable at ${address:04X}")
    keys = (rows["mapping"].astype(np.uint32) << 16) | rows["pc"]
    sites = [
        {"mapping": int(k) >> 16, "pc": int(k) & 65535, "count": int(n)}
        for k, n in zip(*np.unique(keys, return_counts=True))
    ]
    lines = [
        f"${address:04X} {r['use']}, {r['reads']} reads, {r['writes']} writes" for r in records
    ]
    lines.extend(
        f"  ${site['pc']:04X} map ${site['mapping']:02X} x{site['count']}" for site in sites
    )
    return links.answer(
        query,
        lines,
        scope,
        origin="observed",
        what="variable",
        address=address,
        variables=records,
        sites=sites,
        values=np.unique(rows["value"]).tolist(),
    )


def _writers(events, external):
    """Index the previous physical store at each RAM access, including bus masters."""
    addresses = events["addr"]
    writes = events["write"]
    ids = np.arange(len(events))
    if external is not None and len(external):
        insert = events["cycle"].searchsorted(external["cycle"], "right")
        addresses = np.insert(addresses, insert, external["addr"])
        writes = np.insert(writes, insert, True)
        ids = np.insert(ids, insert, -1)
    order = addresses.argsort(kind="stable")
    ranked = np.arange(len(order))
    last = np.maximum.accumulate(np.where(writes[order], ranked, -1))
    prior = np.roll(last, 1)
    prior[:1] = -1
    last_store = order[prior]
    valid = (prior >= 0) & (addresses[last_store] == addresses[order])
    result = np.empty_like(order)
    result[order] = np.where(valid, ids[last_store], -1)
    return result[ids >= 0]


def interfaces(trace, calls):
    """Direct RAM data reads before definition, writes and resumed caller reads."""
    rows = trace.events
    events = rows[rows["chip"] == ACCESS_CHIPS.index("ram")]
    start, owner = np.array(sorted((a, i) for i, c in enumerate(calls) for a, _ in c.spans)).T
    pos = trace.history["cycle"].searchsorted(events["start"])
    spans = start.searchsorted(pos, "right") - 1
    invocation = owner[spans]
    previous = _writers(events, getattr(trace, "external", None))
    valid = ~events["dummy"] & (events["op"] < 256) & _opcodes()[0][events["op"] % 256]
    read = valid & ~events["write"]
    entry = np.array([c.start for c in calls])
    inputs = read & ((previous < 0) | (pos[previous] < entry[invocation]))
    written = valid & events["write"]
    producer = invocation[previous]
    returned = np.array([c.stop if c.returned else -1 for c in calls])
    outputs = read & (previous >= 0) & written[previous] & (returned[producer] == start[spans])
    outputs &= (start[spans] != entry[invocation]) & (events["value"][previous] == events["value"])
    result = {}
    for kind, mask, owners in (
        ("inputs", inputs, invocation),
        ("clobbers", written, invocation),
        ("outputs", outputs, producer),
    ):
        ix = np.flatnonzero(mask)
        unique, first = np.unique((owners[ix] << 16) | events["addr"][ix], return_index=True)
        result[kind] = unique >> 16, events[ix[first]]
    return result


def interface(evidence, indices):
    """Group witnesses by address with at most one observation per invocation."""
    result = {}
    for kind, (owners, events) in evidence.items():
        lo = owners.searchsorted(indices)
        hi = owners.searchsorted(indices, "right")
        lengths = hi - lo
        offsets = np.cumsum(lengths)
        seen = events[np.arange(offsets[-1]) + np.repeat(hi - offsets, lengths)]
        addresses, first, counts = np.unique(seen["addr"], return_index=True, return_counts=True)
        result[kind] = [
            {
                "address": int(address),
                "calls": int(count),
                **{key: int(row[key]) for key in ("pc", "cycle", "value")},
            }
            for address, row, count in zip(addresses, seen[first], counts)
        ]
    return result
