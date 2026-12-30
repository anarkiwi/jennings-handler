"""Questions over an existing song certificate and optional synthesis result."""

from functools import lru_cache
import time

from deity_informant_evidence import facts

from .reducecost import Caps, measure

__all__ = ["Caps", "open_orbit", "count", "fact", "query", "check"]


def open_orbit(raw, caps):
    """Whether some distinct initialized state has no repeat, with its total cost."""
    got = measure(raw, caps)
    calls = got.cost[0]
    return not got.closed, f"{calls} calls over {len(got.states)} states", calls


def count(song, field):
    """Largest numeric value or collection size of a certificate field."""
    found = [rec[field] for rec in song.certificates if field in rec]
    if not found:
        raise ValueError(f"no certificate holds {field}")
    return max(v if isinstance(v, (int, float)) else len(v or ()) for v in found)


def fact(got, kind, pc, addr=None):
    """Multiplicity of an execution or access in observed or certified facts."""
    if kind == "handler" and addr is None and hasattr(got, "entries"):
        return int(pc in got.entries)
    if kind == "executed" and addr is None:
        return int(pc in (got.starts if hasattr(got, "starts") else got.executed))
    if kind not in ("load", "store"):
        raise ValueError("invalid fact")
    at = got.accesses.get((pc, kind == "store"), ())
    return len(at) if addr is None else int(addr in at)


def _refused(problem, needle):
    if isinstance(problem, facts.Unproven):
        return needle in str(problem), f"refused: {problem}", None
    return False, "certified", None


def query(stack, q):
    """Return (yes, description, cost) for a parsed question over a cached analysis.

    A stack supplies facts (or an Unproven), certified song facts, and a lazy
    synthesis result. Addresses are integers in Python literal syntax.
    """
    if q.name == "refused":
        return _refused(stack.facts, q.arg(0, ""))
    if q.name == "form":
        routes = sorted(set(stack.song.proven.values()))
        return q.arg(0) in routes, "routes " + " ".join(routes), None
    if q.name == "count":
        n = count(stack.song, q.arg(0))
        return n >= q.least, f"{q.arg(0)} {n}", n
    if q.name == "side":
        edge = tuple(int(a, 0) for a in q.arg(0).split("-"))
        for side in stack.synthetic.sides:
            if edge == (side.branch, side.target):
                return side.outcome == q.value, f"{side.outcome}: {side.why[:80]}", None
        raise ValueError(f"no side {q.arg(0)}")
    if q.name == "fact":
        args = (q.arg(0), int(q.arg(1), 0), int(q.arg(2), 0) if q.arg(2) else None)
        held = bool(fact(stack.song, *args))
        line = f"song {held}"
        if q.origin == "song":
            return held, line, None
        extra = bool(fact(stack.synthetic.facts, *args))
        yes = extra and not held if q.origin == "synthetic" else held or extra
        return yes, f"{line} synthetic {extra}", None
    raise ValueError(f"unknown question {q.name}")


def check(entries, make_stack, answer, scope_of, label=""):
    """Check named (path, question, informational, scope) rows for absence.

    make_stack(path, scope) lifts each distinct tune and scope once. The answer
    callback returns an exit status, description and optional cost.
    """
    load = lru_cache(maxsize=None)(make_stack)
    clean = True
    words = ("present", "absent", "unasked")
    for name, path, question, informational, scope in entries:
        start = time.monotonic()
        try:
            stack = load(path, scope)
            status, line, _ = answer(stack, question)
            line += f"; scope {scope_of(stack)}"
        except OSError as exc:
            status, line = 2, f"unasked {question}: {exc}"
        clean &= informational or status == 1
        name += " [informational]" if informational else ""
        found = line.split(": ", 1)[-1]
        taken = time.monotonic() - start
        print(f"{label}{name}: {words[status]} ({taken:.1f}s) {question}: {found}", flush=True)
    return clean
