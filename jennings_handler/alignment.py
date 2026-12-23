"""Find the first common mapped fetch without a lookahead limit."""

from contextlib import closing
import sqlite3

import numpy as np

from . import fetch


def _positions(rows, block):
    for offset in range(0, len(rows), block):
        keys, indices = np.unique(fetch.keys(rows[offset : offset + block]), return_index=True)
        yield from zip(keys.tolist(), (indices + offset).tolist())


def find(left, right, block):
    """Minimize the larger skip, then total skips, then the left skip."""
    if left.size == 0 or right.size == 0:
        return None
    x, y = fetch.keys(left[:2]), fetch.keys(right[:2])
    for i, j in ((0, 0), (0, 1), (1, 0), (1, 1)):
        if i < x.size and j < y.size and x[i] == y[j]:
            return i, j
    _, a, b = np.intersect1d(
        fetch.keys(left[:block]), fetch.keys(right[:block]), return_indices=True
    )
    if len(a):
        i = np.lexsort((a, a + b, np.maximum(a, b)))[0]
        return int(a[i]), int(b[i])
    if max(len(left), len(right)) <= block:
        return None
    with closing(sqlite3.connect("")) as db:
        for name, rows in (("a", left), ("b", right)):
            db.execute(f"CREATE TABLE {name}(code INTEGER PRIMARY KEY, pos INTEGER)")
            db.executemany(f"INSERT OR IGNORE INTO {name} VALUES(?,?)", _positions(rows, block))
        return db.execute(
            "SELECT a.pos,b.pos FROM a JOIN b USING(code) "
            "ORDER BY max(a.pos,b.pos),a.pos+b.pos,a.pos LIMIT 1"
        ).fetchone()


def anchor(left, right, block):
    """Cycle pair at the first mapped fetch shared after a divergence."""
    for start in range(0, min(len(left), len(right)), block):
        end = min(start + block, len(left), len(right))
        delta = fetch.keys(left[start:end]) != fetch.keys(right[start:end])
        if delta.any():
            at = start + int(delta.argmax())
            skips = find(left[at:], right[at:], block)
            if skips is not None:
                return [int(rows["cycle"][at + n]) for rows, n in zip((left, right), skips)]
            break
    return None
