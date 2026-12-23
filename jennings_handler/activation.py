"""Recover dynamic 6502 activations and register interfaces from fetched code."""

from collections import Counter
from dataclasses import dataclass, field

import numpy as np
from cloudchaymber.flow.semantics import roles
from tqdm import tqdm

from .history import _groups as generations
from .history import _storage as storage


@dataclass(slots=True)
class Call:  # pylint: disable=too-many-instance-attributes
    start: int
    entry: int
    mapping: int
    kind: str
    parent: int
    depth: int
    spans: list = field(default_factory=list)
    stop: int = 0
    returned: bool = False
    generation: int = 0
    body: int = 1
    sites: list = field(default_factory=list)
    raw: str = ""
    trigger: object = None

    @property
    def key(self):
        return self.entry, self.mapping, self.generation, self.body

    def identity(self):
        return {
            "entry": self.entry,
            "mapping": self.mapping,
            "generation": self.generation,
            "body": self.body,
        }


def _variants(history, calls):
    """Number all fetch generations of the entry PCs, including non-call fetches."""
    sites = np.zeros(65536, bool)
    sites[[c.entry for c in calls]] = True
    fetched = np.flatnonzero(sites[history["pc"]])
    versions = Counter()
    for first, _, _, raw in generations(history[fetched], None):
        start = int(fetched[first])
        pc = int(history["pc"][start])
        versions[pc] += 1
        yield start, pc, versions[pc], raw.hex()


def _assign(history, calls):
    latest = {}
    changes = sorted(_variants(history, calls), reverse=True)
    for call in calls:
        while changes and changes[-1][0] <= call.start:
            _, pc, number, raw = changes.pop()
            latest[pc] = number, raw
        call.generation, call.raw = latest[call.entry]


def _cuts(trace):
    rows, events = trace.history, trace.events
    pc, cycles, ops = rows["pc"], rows["cycle"], rows["bytes"][:, 0]
    entries = {0, *cycles.searchsorted(trace.calls).tolist()}
    irq = events[events["op"] == 256]
    interrupts = dict(zip(cycles.searchsorted(irq["start"]).tolist(), irq))
    jumps = np.flatnonzero(np.isin(ops[:-1], [0x4C, 0x6C]) & (pc[1:] != pc[:-1])) + 1
    targets = np.flatnonzero(ops[:-1] == 0x20) + 1
    targets = np.setdiff1d(targets, list(entries | interrupts.keys()))

    def mapped(indices):
        return (rows["mapping"][indices].astype(np.uint32) << 16) | pc[indices]

    tails = set(jumps[np.isin(mapped(jumps), mapped(targets), kind="sort")].tolist())
    split = np.isin(ops, [0, 0x20, 0x40, 0x60, 0x6C])
    points = sorted(
        entries | interrupts.keys() | tails | set((np.flatnonzero(split) + 1).tolist()) | {len(pc)}
    )
    return points, entries, interrupts, tails


def collect(trace):
    """Split at stack transitions, host entry and jumps to known subroutine entries."""
    rows = trace.history
    pc, ops = rows["pc"], rows["bytes"][:, 0]
    points, entries, interrupts, tails = _cuts(trace)
    calls, stack = [], []
    depth = Counter()

    def close(at, returned):
        while stack:
            last = calls[stack.pop()]
            last.stop = at
            last.returned = returned
            depth[last.entry, last.mapping] -= 1
            if last.kind not in ("tail", "indirect"):
                break

    for start, stop in tqdm(
        zip(points, points[1:]), total=len(points) - 1, desc="Routine spans", disable=None
    ):
        op = int(ops[start - 1])
        kind = None
        if start in entries:
            while stack:
                close(start, False)
            kind = "entry"
        elif start in interrupts or op == 0:
            kind = "interrupt"
        elif op == 0x20:
            kind = "jsr"
        elif op in (0x40, 0x60):
            frame = calls[stack[-1]]
            while frame.kind in ("tail", "indirect"):
                frame = calls[frame.parent]
            match = frame.kind != "jsr" or (
                op == 0x60 and int(pc[start]) == (int(pc[frame.start - 1]) + 3) & 65535
            )
            close(start, match)
            if not stack:
                kind = "entry"
        elif pc[start] != calls[stack[-1]].entry and (
            start in tails
            or (
                op == 0x6C
                and (
                    calls[stack[-1]].start == start - 1
                    or calls[stack[-1]].kind in ("interrupt", "jsr")
                )
            )
        ):
            kind = "indirect" if op == 0x6C else "tail"
        if kind:
            key = int(pc[start]), int(rows["mapping"][start])
            depth[key] += 1
            parent = stack[-1] if stack else -1
            stack.append(len(calls))
            calls.append(Call(start, *key, kind, parent, depth[key], trigger=interrupts.get(start)))
        calls[stack[-1]].spans.append((start, stop))
        if ops[stop - 1] in (0x40, 0x60) and (stop == len(pc) or stop in entries):
            close(stop, True)
    while stack:
        close(len(pc), False)
    _assign(rows, calls)
    _bodies(rows, calls)
    return calls


REGISTERS = ("A", "X", "Y", "SP", "N", "V", "D", "I", "Z", "C")


def signatures(history, calls):
    """First use, definitions and caller consumption for each invocation."""
    table = roles()
    ops = history["bytes"][:, 0]
    starts = np.array([c.start for c in calls], dtype=np.int64)
    stops = np.array([c.stop for c in calls], dtype=np.int64)
    continuation = {start: stop for c in calls for start, stop in c.spans[1:]}
    end = np.array([continuation.get(c.stop, 0) if c.returned else 0 for c in calls])
    evidence = {}
    for name in REGISTERS:

        def uses(attr, reg=name):
            mask = np.array([reg in getattr(r, attr) for r in table])
            return np.append(np.flatnonzero(mask[ops]), len(ops))

        reads, writes = uses("reads"), uses("writes")
        read = reads[reads.searchsorted(starts)]
        write = writes[writes.searchsorted(starts)]
        consumer = reads[reads.searchsorted(stops)]
        output = (
            (write < stops) & (consumer < end) & (consumer <= writes[writes.searchsorted(stops)])
        )
        evidence[name] = (
            np.where((read < stops) & (read <= write), read, -1),
            np.where(write < stops, write, -1),
            np.where(output, consumer, -1),
        )
    return evidence


def signature(history, evidence, indices):
    result = {}
    for col, kind in enumerate(("inputs", "clobbers", "outputs")):
        rows = []
        for name, fields in evidence.items():
            sites = fields[col][indices]
            seen = sites[sites >= 0]
            if seen.size:
                first = history[seen.min()]
                rows.append(
                    {
                        "register": name,
                        "calls": len(seen),
                        "pc": int(first["pc"]),
                        "cycle": int(first["cycle"]),
                    }
                )
        result[kind] = rows
    return result


def identity(call):
    return {
        **call.identity(),
        "storage": storage(call.entry, call.mapping),
        "bytes": call.raw,
        "body_sites": call.sites,
    }


def _bodies(history, calls):
    """Partition entry generations by fetched versions at mutable direct sites."""
    if not calls:
        return
    pc = history["pc"]
    op, low, high = history["bytes"].T
    size = np.array([r.len for r in roles()])[op]
    code = history["mapping"].astype(np.uint64) << 24
    code |= op
    code |= (low.astype(np.uint64) << 8) * (size >= 2)
    code |= (high.astype(np.uint64) << 16) * (size == 3)
    first = np.zeros(65536, np.uint64)
    first[pc] = code
    varying = np.zeros_like(first, bool)
    varying[pc[code != first[pc]]] = True
    where = np.flatnonzero(varying[pc])
    if not where.size:
        return
    starts, owners = np.array(sorted((a, i) for i, c in enumerate(calls) for a, _ in c.spans)).T
    fetched = {}
    versions = {}
    for pos, owner in zip(where.tolist(), owners[starts.searchsorted(where, "right") - 1].tolist()):
        site, value = int(pc[pos]), int(code[pos])
        group = calls[owner].key
        versions.setdefault((group, site), set()).add(value)
        fetched.setdefault(owner, {}).setdefault((site, value), pos)
    groups = {}
    for owner, call in enumerate(calls):
        key = call.key
        sites = fetched.get(owner, {})
        fingerprint = tuple(sorted(k for k in sites if len(versions[key, k[0]]) > 1))
        known = groups.setdefault(key, {})
        call.body = known.setdefault(fingerprint, len(known) + 1)
        for site, value in fingerprint:
            i = sites[site, value]
            call.sites.append(
                {
                    "pc": site,
                    "mapping": value >> 24,
                    "cycle": int(history["cycle"][i]),
                    "bytes": history["bytes"][i, : size[i]].tobytes().hex(),
                }
            )
