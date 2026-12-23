"""Observed call graph, per-generation signatures and routine effects."""

from collections import Counter, defaultdict

import networkx as nx
import numpy as np
from tqdm import tqdm
from vagrant_moses.machine import ACCESS_CHIPS

from . import activation, links, patterns, run, variables, voices


def _segments(starts, stops):
    """Concatenate disjoint integer ranges without materializing each one."""
    lengths = stops - starts
    offsets = np.cumsum(lengths)
    return np.arange(offsets[-1]) + np.repeat(stops - offsets, lengths)


def _loops(rows, calls, spans):
    flow = Counter()
    for c in calls:
        for (_, end), (start, _) in zip(c.spans, c.spans[1:]):
            flow[int(rows["pc"][end - 1]), int(rows["pc"][start])] += 1
    source = _segments(spans[:, 0], spans[:, 1] - 1)
    edges = (rows["pc"][source].astype(np.uint32) << 16) | rows["pc"][source + 1]
    unique, counts = np.unique(edges, return_counts=True)
    for key, n in zip(unique.tolist(), counts.tolist()):
        flow[divmod(key, 65536)] += n
    graph = nx.DiGraph()
    graph.add_edge(-1, calls[0].entry)
    graph.add_edges_from(flow)
    edges = []
    loops = []
    for tail, head in sorted(voices.back_edges(graph)):
        body = voices.loop_body(graph, tail, head)
        exits = [
            {"pc": pc, "next": q, "count": flow[pc, q]}
            for pc in sorted(body)
            for q in graph[pc]
            if q not in body
        ]
        edge = {"header": head, "latch": tail, "count": flow[tail, head]}
        edges.append(edge)
        loops.append(
            {"kind": "loop", "evidence": "observed", **edge, "body": sorted(body), "exits": exits}
        )
    return edges, loops


def _effects(trace, spans):
    events = trace.events
    cycles = trace.history["cycle"]
    limits = events["cycle"].searchsorted(cycles[spans.clip(max=len(cycles) - 1)])
    limits[spans == len(cycles)] = len(events)
    rows = events[_segments(limits[:, 0], limits[:, 1])]
    rows = rows[~rows["dummy"] & (rows["op"] < 256)]
    keys = (
        (rows["chip"].astype(np.uint32) << 17)
        | (rows["write"].astype(np.uint32) << 16)
        | rows["addr"]
    )
    unique, counts = np.unique(keys, return_counts=True)
    return rows, [
        {
            "chip": ACCESS_CHIPS[key >> 17],
            "write": bool(key & 65536),
            "address": key & 65535,
            "count": count,
        }
        for key, count in zip(unique.tolist(), counts.tolist())
    ]


def _edges(history, calls):
    grouped = {}
    for call in calls:
        if call.parent < 0:
            continue
        parent = calls[call.parent]
        site = history[call.start - 1] if call.trigger is None else call.trigger
        key = parent.key, call.key, call.kind, int(site["pc"]), int(site["mapping"])
        if key not in grouped:
            grouped[key] = {
                "from": parent.identity(),
                "to": call.identity(),
                "kind": call.kind,
                "pc": key[3],
                "mapping": key[4],
                "count": 0,
                "cycle": int(site["cycle"] if call.trigger is None else site["start"]),
                "inferred": call.kind in ("tail", "indirect"),
            }
        grouped[key]["count"] += 1
    return grouped


def _profile(trace, calls):
    spans = np.array(sorted(span for c in calls for span in c.spans))
    cycles = trace.history["cycle"]
    starts, stops = spans.T
    missing = np.isin(stops, np.append(cycles.searchsorted(trace.calls), len(cycles)))
    duration = cycles[stops - missing] - cycles[starts]
    rows, effects = _effects(trace, spans)
    positions = _segments(starts, stops)
    loops, summaries = _loops(trace.history, calls, spans)
    evidence, expressions, conditions = patterns.summarize(trace.history, rows, spans, positions)
    return {
        "patterns": summaries + evidence,
        "expressions": expressions,
        "conditions": conditions,
        "variables": variables.classify(trace.history, rows)[0],
        "effects": effects,
        "instructions": len(positions),
        "cycles": int(duration.sum()),
        "untimed": int(missing.sum()),
        "loops": loops,
    }


def _summary(trace, calls, indices, evidence, edges):
    selected = [calls[i] for i in indices]
    first = selected[0]
    signature = activation.signature(trace.history, evidence[0], indices)
    report = _profile(trace, selected)
    callers = Counter(int(trace.history["pc"][c.start - 1]) for c in selected if c.kind == "jsr")
    callees = Counter()
    for edge in edges:
        if edge["kind"] == "jsr":
            callees[edge["pc"], edge["to"]["entry"]] += edge["count"]
    return {
        **report,
        "entry": first.entry,
        "calls": len(selected),
        "returns": sum(c.returned for c in selected),
        "depth": max(c.depth for c in selected),
        "first": int(trace.history["cycle"][first.start]),
        "signature": {**signature, "memory": variables.interface(evidence[1], indices)},
        **{k: [r["register"] for r in v] for k, v in signature.items()},
        "callers": [{"pc": pc, "count": n} for pc, n in sorted(callers.items())],
        "callees": [
            {"pc": pc, "entry": entry, "count": n} for (pc, entry), n in sorted(callees.items())
        ],
        "edges": edges,
    }


def _lines(report):
    yield (
        f"${report['entry']:04X} observed {report['calls']} entries, {report['returns']} returns, "
        f"{report['instructions']} direct instructions, {report['cycles']} measured cycles"
    )
    for name in ("inputs", "outputs", "clobbers"):
        yield f"register {name} {', '.join(report[name]) or 'none'}"
        for row in report["signature"]["memory"][name]:
            yield f"RAM {name} ${row['address']:04X} in {row['calls']} calls"
    for r in report["callers"]:
        yield f"called from ${r['pc']:04X} x{r['count']}"
    for edge in report["edges"]:
        yield f"${edge['pc']:04X} {edge['kind']} to ${edge['to']['entry']:04X} x{edge['count']}"
    for r in report["loops"]:
        yield f"loop ${r['latch']:04X} to ${r['header']:04X} x{r['count']}"
    for item in report["patterns"]:
        if item["kind"] != "loop":
            yield f"${item['pc']:04X} {item['kind']} at cycle {item['cycle']}"
    for item in report["conditions"]:
        yield (
            f"${item['pc']:04X} {item['predicate']} taken {item['taken']} "
            f"fallthrough {item['fallthrough']}"
        )
    for item in report["expressions"]:
        yield f"${item['pc']:04X} {item['expression']}"
    for r in report["effects"]:
        yield f"{'write' if r['write'] else 'read'} {r['chip']} ${r['address']:04X} x{r['count']}"


def _analyse(trace, address, mapping, generation, body=None):
    calls = activation.collect(trace)
    groups = defaultdict(list)
    for i, c in enumerate(calls):
        if all(a is None or a == b for a, b in zip((address, mapping, generation, body), c.key)):
            groups[c.key].append(i)
    if not groups:
        target = "" if address is None else f" at ${address:04X}"
        raise run.RunError(f"no observed routine entry{target} matching selection")
    edges = defaultdict(list)
    for (key, *_), edge in _edges(trace.history, calls).items():
        edges[key].append(edge)
    evidence = activation.signatures(trace.history, calls), variables.interfaces(trace, calls)
    return groups, calls, evidence, edges


def describe(trace, scope, address=None, *, mapping=None, generation=None, body=None):
    groups, calls, evidence, edges = _analyse(trace, address, mapping, generation, body)
    reports, lines, data = [], [], []
    for key, indices in tqdm(sorted(groups.items()), desc="Describe routines", disable=None):
        identity = activation.identity(calls[indices[0]])
        report = _summary(trace, calls, indices, evidence, edges[key])
        reports.append({**identity, **report})
        lines.append(
            f"mapping ${key[1]:02X} generation {key[2]} body {key[3]} {identity['storage']}"
        )
        lines.extend(_lines(report))
        data.extend({**calls[indices[0]].identity(), **item} for item in report["variables"])
    return links.answer(
        "describe",
        lines,
        scope,
        origin="observed",
        what="routines",
        routines=reports,
        edges=[e for k in groups for e in edges[k]],
        variables=data,
    )


def explain(query, trace, address, scope):
    groups, calls, evidence, edges = _analyse(trace, address, None, None)
    indices = sorted(i for group in groups.values() for i in group)
    report = _summary(trace, calls, indices, evidence, [e for k in groups for e in edges[k]])
    report["variants"] = [
        {**activation.identity(calls[ids[0]]), "calls": len(ids)} for ids in groups.values()
    ]
    return links.answer(
        query, list(_lines(report)), scope, origin="observed", what="routine", routine=report
    )
