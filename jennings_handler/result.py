"""The record every query returns and the formatting its lines share."""

from itertools import groupby

from . import run


def answer(query, chain, scope, *, origin="none", what=None, **extra):
    if not chain:
        raise run.RunError(f"no answer for {query}")
    return {"query": query, "is": what, "chain": chain, "scope": scope, "origin": origin, **extra}


def observed_scope(frames):
    return f"observed {frames} frames"


def address_ranges(addresses, stride=1):
    """Format ordered addresses as runs of one stride."""
    for _, rows in groupby(enumerate(addresses), lambda p: p[1] - p[0] * stride):
        chunk = [a for _, a in rows]
        start, end = chunk[0], chunk[-1]
        yield f"${start:04X}" if start == end else f"${start:04X}-${end:04X}"
