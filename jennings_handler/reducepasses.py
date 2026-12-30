"""Candidate edits over measured song data and immutable instruction bytes."""

from collections import defaultdict
from functools import lru_cache

import numpy as np
from deity_informant_6502.isa import OPCODES, length

from .reducecost import ADDR, STORE

CHUNKS = 32
DEC = {op for op, (name, _) in OPCODES.items() if name == "DEC"}
IMMEDIATE = {
    op for op, (name, mode) in OPCODES.items() if name in ("LDA", "LDX", "LDY") and mode == "imm"
}


def inert(search):
    offset = search.base
    at = np.flatnonzero(
        ~search.info.used & (search.mem[offset : offset + len(search.info.used)] != 0)
    )
    search.subset([((a + offset, 0),) for a in at.tolist()], max(1, len(at) // CHUNKS))


def voices(search):
    n = search.args.voices
    if not any(len(at) == n for at in search.info.tables.values()):
        return
    for dst in range(n):
        for src in range(n):
            if src == dst:
                continue
            mem = search.mem
            tables = {
                tuple(at.tolist())
                for at in search.info.tables.values()
                if len(at) == n and np.all(np.diff(at) == at[1] - at[0])
            }
            edits = [
                (at[dst], mem[at[src]]) for at in sorted(tables) if mem[at[dst]] != mem[at[src]]
            ]
            if edits:
                search.patch([edits])


def _segments(search, pc, n):
    at = search.info.tables.get(pc)
    if at is None:
        return
    for group in np.split(at, np.flatnonzero(np.diff(at) != 1) + 1):
        if len(group) <= n:
            continue
        lo, hi = int(group[0]), int(group[-1]) + 1
        view = search.mem[lo:hi]
        marker = tuple(view[-n:].tolist())
        hits = (np.lib.stride_tricks.sliding_window_view(view, n) == marker).all(axis=1)
        start = lo
        for end in (lo + np.flatnonzero(hits)).tolist():
            if end > start:
                yield start, end, marker
            start = end + n


def sequences(search):
    for n in (1, 2):
        for pc in search.info.tables:
            search.subset(
                [tuple(enumerate(marker, start)) for start, _, marker in _segments(search, pc, n)]
            )
            done = set()
            while True:
                segment = next(
                    (
                        (s, e, m)
                        for s, e, m in _segments(search, pc, n)
                        if e not in done and e > s + 1
                    ),
                    None,
                )
                if not segment:
                    break
                start, end, marker = segment
                done.add(end)
                search.bisect(start + 1, end, lambda pos, m=marker: tuple(enumerate(m, pos)))


def terminated(search):
    """Clear payloads up to a zero or FF terminator when the table holds zero."""
    for at in search.info.tables.values():
        data = search.mem[at]
        if not (data == 0).any():
            continue
        ends = np.flatnonzero((data == 0) | (data == 255))
        for lo, hi in zip([0, *list(ends + 1)], ends):
            search.subset([((a, 0),) for a in at[lo:hi].tolist() if search.mem[a]])


def _reloads(search):
    info = search.info
    mem = search.mem
    starts = set(info.starts.tolist())
    if not any(mem[pc] in DEC for pc in starts):
        return {}
    logs = [np.asarray(log, np.int64) for log in info.logs(search.args.max_cycles)]
    keys = np.concatenate(logs)
    pcs, addr, store = keys >> 17, keys & ADDR, keys & STORE != 0
    dec = np.isin(mem[pcs], list(DEC))
    cells = addr[store & dec]
    at = np.flatnonzero(store & ~dec & np.isin(addr, cells))
    prev = np.maximum.accumulate(np.where(store, -1, np.arange(keys.size)))[at]
    boundaries = np.cumsum([0] + [len(log) for log in logs])
    floor = boundaries[np.searchsorted(boundaries, at, side="right") - 1]
    out = defaultdict(set)
    for pc, last, begin in zip(pcs[at].tolist(), prev.tolist(), floor.tolist()):
        if pc - 2 in starts and mem[pc - 2] in IMMEDIATE:
            if info.editable[pc - 1]:
                out[pc].add(pc - 1)
        elif last >= begin and info.data[addr[last]]:
            out[pc].add(int(addr[last]))
    return {pc: sorted(out[pc]) for pc in sorted(out)}


def counters(search):
    @lru_cache(maxsize=1)
    def sources(_generation):
        return _reloads(search)

    for pc in sources(search.generation):
        at = sources(search.generation).get(pc, ())
        low = min((int(search.mem[a]) for a in at), default=0)
        search.subset([((a, low),) for a in at if search.mem[a] > low])
        at = sources(search.generation).get(pc, ())
        if len(at) == 1:
            search.bisect(1, int(search.mem[at[0]]), lambda value, a=at[0]: ((a, value),))


def slice_code(search):
    for call in (True, False):
        edits = []
        for pc in search.info.starts.tolist():
            op = int(search.mem[pc])
            if (OPCODES[op][0] == "JSR") != call or op == 0xEA:
                continue
            end = pc + length(op)
            if end <= 65536 and search.info.editable[pc:end].all():
                edits.append(tuple((i, 0xEA) for i in range(pc, end)))
        search.subset(edits, 1 if call else max(1, len(edits) // CHUNKS))
