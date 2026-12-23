"""Find the first common mapped fetch without a lookahead limit."""

from contextlib import closing
import sqlite3

import numpy as np
from cloudchaymber.flow.graph import LEN


def _keys(rows):
    raw = rows["bytes"]
    size = LEN[raw[:, 0]]
    key = rows["mapping"].astype(np.uint64)
    key = (key << 16) | rows["pc"]
    for i in range(3):
        key = (key << 8) | np.where(size > i, raw[:, i], 0)
    return key


def _positions(rows, start, block):
    for offset in range(start, len(rows), block):
        keys, indices = np.unique(_keys(rows[offset : offset + block]), return_index=True)
        yield from zip(keys.tolist(), (indices + offset).tolist())


def find(left, right, block):
    """Minimize the larger skip, then total skips, then the left skip."""
    if left.size == 0 or right.size == 0:
        return None
    x, y = _keys(left[:2]), _keys(right[:2])
    for i, j in ((0, 0), (0, 1), (1, 0), (1, 1)):
        if i < x.size and j < y.size and x[i] == y[j]:
            return i, j
    _, a, b = np.intersect1d(_keys(left[:block]), _keys(right[:block]), return_indices=True)
    if len(a):
        i = np.lexsort((a, a + b, np.maximum(a, b)))[0]
        return int(a[i]), int(b[i])
    if max(len(left), len(right)) <= block:
        return None
    with closing(sqlite3.connect("")) as db:
        for name, rows in (("a", left), ("b", right)):
            db.execute(f"CREATE TABLE {name}(code INTEGER PRIMARY KEY, pos INTEGER)")
            db.executemany(f"INSERT OR IGNORE INTO {name} VALUES(?,?)", _positions(rows, 0, block))
        return db.execute(
            "SELECT a.pos,b.pos FROM a JOIN b USING(code) "
            "ORDER BY max(a.pos,b.pos),a.pos+b.pos,a.pos LIMIT 1"
        ).fetchone()


def anchor(left, right, block):
    """Cycle pair at the first mapped fetch shared after a divergence."""
    for start in range(0, min(len(left), len(right)), block):
        end = min(start + block, len(left), len(right))
        delta = _keys(left[start:end]) != _keys(right[start:end])
        if delta.any():
            at = start + int(delta.argmax())
            skips = find(left[at:], right[at:], block)
            if skips is not None:
                return [int(rows["cycle"][at + n]) for rows, n in zip((left, right), skips)]
            break
    return None
