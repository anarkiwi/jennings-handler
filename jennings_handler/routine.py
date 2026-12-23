"""Infer routine activations and effects from instruction fetches and bus transfers."""

from collections import Counter
from dataclasses import dataclass

import networkx as nx
import numpy as np
from cloudchaymber.flow.semantics import roles
from tqdm import tqdm
from vagrant_moses.machine import ACCESS_CHIPS

from . import links, run, voices


@dataclass
class _Call:
    start: int
    entry: int
    site: int | None
    stop: int
    returned: bool = False
    previous: int = -1


def _frames(trace):
    """Split the fetch stream at host entries, calls, interrupts and returns."""
    history, events = trace.history, trace.events
    pc, cycles, ops = history["pc"], history["cycle"], history["bytes"][:, 0]
    entries = {0, *cycles.searchsorted(trace.calls).tolist()}
    interrupts = set(cycles.searchsorted(events["start"][events["op"] == 256]).tolist())
    points = np.flatnonzero(np.isin(ops, [0, 0x20, 0x40, 0x60])) + 1
    boundaries = sorted(entries | interrupts | set(points.tolist()) | {len(pc)})
    stack = []
    for start, stop in tqdm(
        zip(boundaries, boundaries[1:]),
        total=len(boundaries) - 1,
        desc="routine spans",
        disable=None,
    ):
        if start in entries:
            if stack and ops[start - 1] in (0x40, 0x60):
                stack[-1].returned = True
            stack.clear()
        elif start in interrupts or ops[start - 1] in (0, 0x20):
            site = (
                int(pc[start - 1]) if start not in interrupts and ops[start - 1] == 0x20 else None
            )
            stack.append(_Call(start, int(pc[start]), site, stop))
        elif stack:
            last = stack.pop()
            last.returned = bool(
                last.site is None
                or (ops[start - 1] == 0x60 and int(pc[start]) == (last.site + 3) & 65535)
            )
        if not stack:
            stack.append(_Call(start, int(pc[start]), None, stop))
        stack[-1].stop = stop
        yield stack, start, stop
    if stack and ops[-1] in (0x40, 0x60):
        stack[-1].returned = True


def _spans(trace, address):
    pc = trace.history["pc"]
    calls, callees = [], Counter()
    own = np.zeros(len(pc), bool)
    flow = Counter()
    cuts = []
    for stack, start, stop in _frames(trace):
        call = stack[-1]
        if (
            call.start == start
            and len(stack) > 1
            and stack[-2].entry == address
            and call.site is not None
        ):
            callees[call.site, call.entry] += 1
        if call.entry != address:
            continue
        if call.start == start:
            calls.append(call)
        else:
            flow[int(pc[call.previous]), int(pc[start])] += 1
        cuts.append(start)
        own[start:stop] = True
        call.previous = stop - 1
    if not calls:
        raise run.RunError(f"no observed routine entry at ${address:04X}")
    adjacent = own[:-1] & own[1:]
    cuts = np.array(cuts)
    adjacent[cuts[cuts > 0] - 1] = False
    sources = pc[:-1][adjacent].astype(np.uint32)
    edges, counts = np.unique((sources << 16) | pc[1:][adjacent], return_counts=True)
    for key, n in zip(edges.tolist(), counts.tolist()):
        flow[divmod(key, 65536)] += n
    graph = nx.DiGraph()
    graph.add_edge(-1, address)
    graph.add_edges_from(flow)
    loops = [
        {"header": h, "latch": t, "count": flow[t, h]} for t, h in sorted(voices.back_edges(graph))
    ]
    return calls, own, callees, loops


def _registers(ops, starts, stops):
    table = roles()
    inputs, clobbers = [], []
    for reg in ("A", "X", "Y", "SP", "N", "V", "D", "I", "Z", "C"):

        def first(attr, register=reg):
            mask = np.array([register in getattr(r, attr) for r in table])
            occurrences = np.append(np.flatnonzero(mask[ops]), len(ops))
            return occurrences[occurrences.searchsorted(starts)]

        reads, writes = first("reads"), first("writes")
        if np.any((reads < stops) & (reads <= writes)):
            inputs.append(reg)
        if np.any(writes < stops):
            clobbers.append(reg)
    return inputs, clobbers


def _variables(selected):
    """Classify observed RAM uses by bus slot and addressing mode."""
    if not selected.size:
        return []
    ops = selected["op"]
    table = roles()
    modes = np.array([r.mode for r in table])[ops]
    ram = selected["chip"] == ACCESS_CHIPS.index("ram")
    stack = np.array([bool(r.stack) or r.mn in ("JSR", "RTS", "RTI", "BRK") for r in table])[ops]
    data = ram & ~stack
    indirect = np.isin(modes, ("ind", "indx", "indy"))
    slot = np.arange(len(ops))
    start = np.r_[True, selected["start"][1:] != selected["start"][:-1]]
    ordinal = slot - np.maximum.accumulate(np.where(start, slot, 0))
    pointer = indirect & (ordinal < 2)
    indexed = np.isin(modes, ("absx", "absy", "zpx", "zpy"))
    tags = ("direct", "indexed", "pointer low", "pointer high", "indirect target")
    role = np.select((pointer, indirect, indexed), (2 + ordinal, 4, 1), default=0)
    keys = (role[data] << 16) | selected["addr"][data]
    reads = np.bincount(keys[~selected["write"][data]], minlength=len(tags) << 16)
    writes = np.bincount(keys[selected["write"][data]], minlength=len(tags) << 16)
    return [
        {
            "address": key & 65535,
            "use": tags[key >> 16],
            "reads": int(reads[key]),
            "writes": int(writes[key]),
        }
        for key in np.flatnonzero(reads | writes).tolist()
    ]


def _effects(trace, own):
    events = trace.events
    starts = trace.history["cycle"][own].astype(np.int64)
    ix = starts.searchsorted(events["start"]).clip(max=len(starts) - 1)
    selected = events[~events["dummy"] & (events["op"] < 256) & (starts[ix] == events["start"])]
    keys = (
        (selected["chip"].astype(np.uint32) << 17)
        | (selected["write"].astype(np.uint32) << 16)
        | selected["addr"]
    )
    unique, counts = np.unique(keys, return_counts=True)
    return _variables(selected), [
        {
            "chip": ACCESS_CHIPS[key >> 17],
            "write": bool(key & 65536),
            "address": key & 65535,
            "count": count,
        }
        for key, count in zip(unique.tolist(), counts.tolist())
    ]


def explain(query, trace, address, scope):
    calls, own, callees, loops = _spans(trace, address)
    starts = np.array([c.start for c in calls])
    stops = np.array([c.stop for c in calls])
    history = trace.history
    inputs, clobbers = _registers(history["bytes"][:, 0], starts, stops)
    cycles = history["cycle"]
    measured = own.copy()
    measured[-1] = False
    boundaries = cycles.searchsorted(trace.calls)
    measured[boundaries[boundaries > 0] - 1] = False
    elapsed = int(np.diff(cycles)[measured[:-1]].sum())
    returned = sum(c.returned for c in calls)
    callers = Counter(c.site for c in calls if c.site is not None)
    variables, effects = _effects(trace, own)
    report = {
        "entry": address,
        "calls": len(calls),
        "returns": returned,
        "instructions": int(own.sum()),
        "cycles": elapsed,
        "untimed": int((own & ~measured).sum()),
        "inputs": inputs,
        "clobbers": clobbers,
        "loops": loops,
        "callers": [{"pc": pc, "count": n} for pc, n in sorted(callers.items())],
        "callees": [
            {"pc": pc, "entry": entry, "count": n} for (pc, entry), n in sorted(callees.items())
        ],
        "effects": effects,
        "variables": variables,
    }
    lines = [
        f"${address:04X} observed {len(calls)} entries, {returned} returns, "
        f"{own.sum()} direct instructions, {elapsed} measured cycles",
        f"register inputs {', '.join(inputs) or 'none'}, writes {', '.join(clobbers) or 'none'}",
    ]
    lines.extend(f"called from ${pc:04X} x{n}" for pc, n in sorted(callers.items()))
    lines.extend(f"${pc:04X} calls ${entry:04X} x{n}" for (pc, entry), n in sorted(callees.items()))
    lines.extend(f"loop ${r['latch']:04X} to ${r['header']:04X} x{r['count']}" for r in loops)
    lines.extend(
        f"{'write' if r['write'] else 'read'} {r['chip']} ${r['address']:04X} x{r['count']}"
        for r in report["effects"]
    )
    return links.answer(query, lines, scope, origin="observed", what="routine", routine=report)
