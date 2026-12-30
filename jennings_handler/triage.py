"""Portable records and structural changes from an existing play analysis."""

from deity_informant_evidence import facts, synth
from deity_informant_evidence.factsources import element
from deity_informant_memory import cells
from deity_informant_memory.because import because
from tqdm import tqdm

_FIELDS = "entry form kind closed calls scope claim cost exact".split()


def listed(got, *, numeric=True):
    """Sorted JSON rows grouped by deity_informant_evidence element kind."""
    if got is None:
        return None
    rows = facts.elements(got)
    if not numeric:
        return {kind: sorted(keys) for kind, keys in rows.items()}
    return {kind: [list(map(int, k)) for k in sorted(v)] for kind, v in rows.items()}


def summary(song, synthetic=None, *, scope=None, dispatch=()):
    """Certified facts, synthetic runs and the join, preserving omitted stores and sides."""
    left = synth.unproven(song, synthetic) if synthetic is not None else {}
    return {
        "scope": scope,
        "song": listed(song),
        "synthetic": listed(synthetic.facts) if synthetic is not None else None,
        "joined": listed(synth.join(song, synthetic)) if synthetic is not None else None,
        "certificates": [{k: rec[k] for k in _FIELDS if k in rec} for rec in song.certificates],
        "sides": [[s.branch, s.target, s.outcome, s.why] for s in getattr(synthetic, "sides", ())],
        "left_out": {str(pc): sorted(at) for pc, at in sorted(left.items())},
        "dispatch": list(dispatch),
    }


def memory(layout, addresses, *, progress=False):
    """Layout, cell decisions and byte explanations, keyed as in a JSON snapshot."""
    if layout is None:
        return {}
    model = cells.cells(layout)
    rows = tqdm(addresses, desc="explain", unit="byte", disable=not progress)
    return {
        "layout": layout.json(),
        "cells": model.json(),
        "because": {str(a): because(layout, model, a) for a in rows},
    }


def elements_diff(a, b):
    """Changed element keys from two JSON summaries, independent of row order."""
    out = {}
    for kind in facts.KINDS:
        x, y = (set(map(tuple, (s or {}).get(kind, ()))) for s in (a, b))
        if x != y:
            out[kind] = {
                "added": list(map(list, sorted(y - x))),
                "removed": list(map(list, sorted(x - y))),
            }
    return out


def deltas(a, b):
    for key in sorted(a.keys() | b.keys()):
        old, new = a.get(key), b.get(key)
        if old != new:
            yield key, old, new


def changes(a, b, name):
    """Changes to keyed records, sorted by key."""
    return [
        {name: list(k) if isinstance(k, tuple) else k, "from": old, "to": new}
        for k, old, new in deltas(a, b)
    ]


def synth_diff(a, b):
    """Changes in joined elements and side outcomes between two summaries."""
    joined = elements_diff(*(s.get("joined") or s.get("song") for s in (a, b)))
    sides = changes(
        *({(p, q): outcome for p, q, outcome, _ in s.get("sides", ())} for s in (a, b)),
        "side",
    )
    return {k: v for k, v in (("joined", joined), ("sides", sides)) if v}


def _index(model):
    objects = model.get("layout", {}).get("objects", ())
    return {
        "objects": {o["start"]: [o["end"], (o.get("proof") or {}).get("kind")] for o in objects},
        "overruns": {
            (r["pc"], int(r["store"]), r["reach"]): r["extent"]
            for o in objects
            for r in o.get("overruns", ())
        },
        "cells": {int(a): [r["class"], r["kind"]] for a, r in model.get("because", {}).items()},
        "mirrors": {
            (m["pc"], m["load"]): m["bytes"] for m in model.get("cells", {}).get("mirrors", ())
        },
    }


def memory_diff(a, b):
    """Object, overrun, classification and mirror deltas between two memory records."""
    x, y = _index(a), _index(b)
    names = {"objects": "start", "overruns": "site", "cells": "addr", "mirrors": "store"}
    return {k: changes(x[k], y[k], name) for k, name in names.items() if x[k] != y[k]}


def by_keys(by, top=False):
    """Fact keys supporting a layout decision, restricted to its upper bounds with top."""
    keys = []
    for row in by:
        pc = row["pc"]
        if row["role"] == "fetch":
            keys.append(("executed", (pc,)))
        else:
            addresses = row["addrs"]
            for a in addresses[-1:] if top else addresses:
                keys.append(("access", (pc, bool(row["store"]), a)))
    return keys


def strongest(origins):
    """Strongest contributing origin, with certified evidence taking precedence."""
    kinds = set(origins)
    return next((k for k in ("song", "synthetic") if k in kinds), "none")


class Evidence:
    """Query a JSON summary with optional deity_informant_evidence Sources for per-run evidence."""

    def __init__(self, report, sources=None):
        self.sources = sources
        self.sets = {
            name: {k: set(map(tuple, rows)) for k, rows in (report.get(name) or {}).items()}
            for name in ("song", "synthetic", "joined")
        }
        if report.get("joined") is None:
            self.sets["joined"] = self.sets["song"]
        self.sides = {(p, q): (how, why) for p, q, how, why in report.get("sides", ())}
        self.dispatch = report.get("dispatch", ())
        self.access = {}
        self.executed = set()
        for group in self.sets.values():
            self.executed.update(pc for (pc,) in group.get("executed", ()))
            for pc, store, a in group.get("access", ()):
                self.access.setdefault(a, set()).add((pc, bool(store), a))

    def record(self, kind, key):
        """Origin, contributors and join status of one element, even without a cache."""
        if self.sources is not None:
            row = self.sources.record(kind, key)
            return dict(row, origin=strongest(o["origin"] for o in row["origins"]))
        joined = key in self.sets["joined"].get(kind, ())
        origin = "none"
        if key in self.sets["song"].get(kind, ()):
            origin = "song"
        elif joined or key in self.sets["synthetic"].get(kind, ()):
            origin = "synthetic"
        omitted = kind == "access" and key[1] and origin == "synthetic" and not joined
        return {
            "kind": kind,
            "element": element(kind, key),
            "origin": origin,
            "origins": [],
            "joined": joined,
            "left_out": "unproven store" if omitted else None,
        }

    def index_accesses(self, accesses, span, store=None):
        """Index live (pc, store) -> addresses mappings for range lookups."""
        for (pc, write), addresses in accesses.items():
            if store is not None and write != store:
                continue
            for a in addresses:
                if a in span:
                    self.access.setdefault(a, set()).add((pc, bool(write), a))

    def accesses(self, addr):
        """Every certified, synthetic or joined access to one address."""
        return [("access", key) for key in sorted(self.access.get(addr, ()))]

    def access_range(self, start, stop, step=1):
        """Group accesses in range(start, stop, step) by instruction and direction.

        Keys retain the format of accesses() for record(*key). Dispatch rows
        identify only the table loads performed by the corresponding instruction.
        """
        if step <= 0:
            raise ValueError("step must be positive")
        span = range(start, stop, step)
        addresses = (
            span if len(span) <= len(self.access) else sorted(a for a in self.access if a in span)
        )
        groups = {}
        for addr in addresses:
            for key in self.accesses(addr):
                pc, store, _ = key[1]
                pair = pc, store
                if pair not in groups:
                    groups[pair] = {
                        "pc": pc,
                        "store": store,
                        "addresses": [],
                        "keys": [],
                        "dispatch": [],
                    }
                group = groups[pair]
                group["addresses"].append(addr)
                group["keys"].append(key)
                if not store:
                    group["dispatch"].extend(
                        dict(table, addr=addr) for table in self.tables(addr) if table["load"] == pc
                    )
        return [groups[pair] for pair in sorted(groups)]

    def operands(self, pc, marked=()):
        """Written or explicitly marked operand bytes up to the next executed instruction."""
        for offset in (1, 2):
            addr = (pc + offset) & 0xFFFF
            if addr in self.executed:
                break
            stores = sorted(k for k in self.access.get(addr, ()) if k[1])
            if stores or addr in marked:
                yield addr, stores

    def tables(self, addr):
        """Dispatch table memberships, including entries outside the known index set."""
        for table in self.dispatch:
            for (load, base, lo, hi), op in zip(table["loads"], table["operands"]):
                if lo <= addr < hi:
                    entry = (addr - base) & 0xFFFF
                    yield {
                        "pc": table["pc"],
                        "operand": op,
                        "load": load,
                        "table": [lo, hi - 1],
                        "entry": entry,
                        "used": entry in table["entries"],
                    }
