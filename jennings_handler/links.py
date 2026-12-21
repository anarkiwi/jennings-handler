"""Links between the memory model, certified facts and their origins."""

from collections import defaultdict
from itertools import groupby
from awhbitahl import coverage, synth, explain as slicing, synthdomain
from awhbitahl.factsources import Sources
from darc_cyty import cells
from darc_cyty.because import because

from vagrant_moses import memmap

from . import mapped, proof, run, triage
from .debug import _addr as addr


def answer(query, chain, scope, origin="none", what=None, **extra):
    if not chain:
        raise run.RunError(f"no answer for {query}")
    return {"query": query, "is": what, "chain": chain, "scope": scope, "origin": origin, **extra}


def recurrence(states, play, limit):
    limits = (
        limit if isinstance(limit, dict) else dict.fromkeys([s.label + 1 for s in states], limit)
    )
    repeats = {}
    lines = []
    for state in states:
        song = state.label + 1
        n = limits.get(song)
        if n is None:
            n = run.FRAMES
        repeats.update(proof.repeat([state], play, n))
        desc = (
            f"state repeats after {repeats[song]} calls"
            if repeats[song]
            else f"open within {n} calls"
        )
        lines.append(f"song {song}: {desc}")
    return answer("repeat", lines, "whole state", "song", repeats=repeats)


def _access(pc, store, a):
    return f"{'store' if store else 'load'} ${pc:04X} of ${a:04X}"


def observed_links(obs, a, pc):
    out = [f"executed ${a:04X}"] if pc and a in obs.starts else []
    for (q, store), at in sorted(obs.accesses.items()):
        out.extend(_access(q, store, v) + ": observed" for v in at if (q if pc else v) == a)
    return out


def _reasons(src, kind, key, origins):
    parts = []
    for o in src.record(kind, key)["origins"]:
        origins.add(o["origin"])
        if o["origin"] == "song":
            route = ", ".join(f'{r["route"]} {r["exact"]}' for r in o["entries"])
            parts.append(f'song state {o["state"]} ({route})')
        else:
            parts.append(f'synthetic run {o["run"]} from {o["source"]}')
    return ", ".join(parts)


def _slice(data, pc):
    for state, rec in zip(data.states, data.got.certificates):
        if pc != data.play and not any(q == pc for q, _ in rec["own"]["edges"]):
            continue
        mpu = slicing.TraceMPU()
        mpu.memory[:] = state.memory
        for _ in range(rec["calls"]):
            mpu.trace.clear()
            coverage.call(mpu, data.play)
            i = next((i for i, r in enumerate(mpu.trace) if r[0] == pc), None)
            if i is None:
                continue
            inputs, _, pcs, _ = slicing.slice_of(mpu.trace, i)
            values = [
                f"${a:02X}=${v:02X}"
                for a, v in inputs.items()
                if isinstance(a, int) and v is not None
            ]
            values.extend(
                f"#${state.memory[p+1]:02X}"
                for p in sorted(pcs)
                if p in data.lay.P.insn and data.lay.P.insn[p][0]["mode"] == "imm"
            )
            return ["condition: " + " ".join(values)] if values else []
    return []


def _side(data, key, src, origins):
    pc, target = key
    outcome = data.sides.get(key)
    if key in data.got.edges:
        outcome = "taken"
        reason = _reasons(src, "edge", key, origins)
    elif outcome:
        reason = src.side(*key)["why"]
        if outcome == "closed":
            origins.add("synthetic")
    else:
        raise run.RunError(f"no side ${pc:04X}-${target:04X}")
    return f"side ${pc:04X}-${target:04X}: {outcome} {reason}", outcome


def _ranges(values):
    out = []
    for _, pairs in groupby(enumerate(sorted(values)), lambda p: p[1] - p[0]):
        chunk = [v for _, v in pairs]
        out.append(str(chunk[0]) if len(chunk) == 1 else f"{chunk[0]}-{chunk[-1]}")
    return ",".join(out) or "none"


def _cell(data, query, text):
    a, sep, p = text.partition("@")
    a = addr(a)
    dom = synthdomain.domain(
        data.states, data.got, run.VOLATILE, data.play, **cells.synth_bounds(data.lay)
    )
    vals = set(data.got.cells.get(a, ()))
    if sep:
        pc = addr(p)
        vals = set()

        class Sample(coverage.CoverageMPU):
            def step(self):
                if self.pc == pc:
                    vals.add(self.memory[a])
                return super().step()

        for state, (_, count), rec in zip(data.states, data.counts, data.got.certificates):
            mpu = Sample()
            mpu.memory[:] = state.memory
            for _ in range(count or rec["calls"]):
                coverage.call(mpu, data.play)
    pool = {v for v in range(256) if dom.holds(a, v)}
    if not vals and (sep or not pool):
        raise run.RunError(f"no cell {text}")
    return answer(
        query,
        [f"cell ${a:02X}: {_ranges(vals)}", f"domain {dom.kind(a)}: {_ranges(pool)}"],
        run.scope(data.counts),
        "song" if vals else "synthetic",
    )


def _dispatch(data, a, pc):
    for d in data.lay.dispatch():
        if not (d["pc"] == a if pc else any(lo <= a < hi for _, _, lo, hi in d["loads"])):
            continue
        yield f'dispatch ${d["pc"]:04X}: operands ' + " ".join(f"${v:04X}" for v in d["operands"])
        for op, (q, base, lo, hi) in zip(d["operands"], d["loads"]):
            bound = data.lay.index.get((q, False))
            indexes = set(bound.values if bound else d["entries"])
            extra = set(d["entries"]) - indexes
            line = f"load ${q:04X} table ${lo:04X}-${hi-1:04X} feeds ${op:04X}"
            line += f" index range {_ranges(indexes)}"
            if extra:
                line += f" outside {_ranges(extra)}"
            if not pc and lo <= a < hi:
                line += f" entry {(a-base)&65535}"
            yield line
            for (site, store), at in data.got.accesses.items():
                if store and op in at:
                    yield _access(site, store, op)
        yield "targets " + " ".join(f"${t:04X}" for t in d["targets"])


def _byte(data, a, end):
    if data.got.banks is not None:
        rows = [r for r in data.lay.mapped if a in range(r["start"], r["end"], r["stride"])]
        if end and not rows:
            raise run.RunError(f"no mapped extent at ${a:04X}")
        return {"mapped": rows}, [
            f'bank {r["bank"]} {r["space"]} {_access(r["pc"], r["store"], a)} '
            f'base ${r["base"]:04X} stride {r["stride"]} observed end ${r["end"]:04X}'
            for r in rows
        ]
    rec = because(data.lay, cells.cells(data.lay), a)
    line = f'${a:04X} {rec["class"]} {rec["kind"]} {rec["why"]}'
    if rec["object"]:
        lo, hi = rec["object"]
        line += f" object ${lo:04X}-${hi-1:04X}"
    elif end:
        raise run.RunError(f"no object at ${a:04X}")
    out = [line]
    if end:
        out.append(f'end ${hi:04X} {rec["end"].get("kind")}')
        for k in rec["end"]["by"]:
            out.append(k["role"] + " " + _access(k["pc"], k["store"], max(k["addrs"])))
    for key in ("entry", "mirror"):
        if rec[key]:
            out.append(f"{key} {rec[key]}")
    return rec, out


def explain(data, query, img=None):
    kind, _, text = query.rpartition(":")
    if kind == "cell" and data.got.cells is None:
        return _mapped_cell(data, query, text, img)
    if kind == "cell":
        return _cell(data, query, text)
    src = Sources(data.synthetic or data.got)
    origins = set()
    scope = run.scope(data.counts)
    if kind == "side":
        return _single_side(data, query, text, src, origins, scope)
    if text == "sides" and not kind:
        if data.synthetic is None:
            raise run.RunError("banked play has no synthetic side analysis")
        lines = [_side(data, k, src, origins)[0] for k in sorted(data.sides)]
        return answer(query, lines or ["no one-way sides"], scope, triage.strongest(origins))
    if kind not in ("pc", "end", ""):
        raise run.RunError(f"unknown query {query}")
    a = addr(text)
    pc = kind == "pc"
    what, out = (None, []) if pc else _byte(data, a, kind == "end")
    if pc and (a,) in src.have["executed"]:
        out.append(f"executed ${a:04X}: " + _reasons(src, "executed", (a,), origins))
        for key in sorted(src.have["edge"]):
            if key[0] == a:
                out.append(
                    f"edge ${a:04X} to ${key[1]:04X}: " + _reasons(src, "edge", key, origins)
                )
        keys = {k for k in data.sides if k[0] == a}
        if keys or data.lay.P.insn.get(a, [{}])[0].get("mode") == "rel":
            keys.update(k for k in data.got.edges if k[0] == a)
            out.extend(_side(data, k, src, origins)[0] for k in sorted(keys))
    out.extend(_accesses(src, a, pc, origins))
    out.extend(_dispatch(data, a, pc))
    return answer(query, out, scope, triage.strongest(origins), what)


def _single_side(data, query, text, src, origins, scope):
    key = tuple(map(addr, text.split("-", 1)))
    if len(key) != 2:
        raise run.RunError("need BRANCH-TARGET")
    line, outcome = _side(data, key, src, origins)
    lines = [line]
    if data.synthetic is not None and data.got.banks is None:
        lines.extend(_slice(data, key[0]))
    report = None
    if outcome != "taken":
        report = synth.explain(data.synthetic, *key)
        lines.extend(_evidence(report))
        report = report._asdict()
    return answer(query, lines, scope, triage.strongest(origins), outcome=outcome, proof=report)


def _evidence(rec):
    """Lines of a side's ``synthexplain.Explanation`` (``synth.explain``): how it ends and what
    decides it, the bytes it needs, each operand its condition reads with its stores, and a
    closing run's stores at code no certified call runs and its loads past the song set's."""
    out = [f"{rec.kind}: {rec.why}"] if rec.kind != rec.outcome or not rec.why else []
    if rec.decides:
        out.append(f"decided by {rec.decides}")
    for pc, flag, value in rec.conditions:
        source = flag if isinstance(flag, str) else f"${flag:04X}"
        out.append(f"condition ${pc:04X} {source}={value}")
    if rec.needs:
        out.append("needs " + " ".join(f"${a:04X}" for a in rec.needs))
    for operand in rec.operands:
        out.append(
            f'load ${operand["pc"]:04X} of ${operand["addr"]:04X} '
            f'{operand["domain"]} {operand["kind"]}'
        )
        out.extend(f'store ${w["pc"]:04X} {w["origin"]}' for w in operand["stores"])
    out.extend(f"admitted store ${pc:04X} of ${a:04X}" for pc, a in rec.admitted)
    out.extend(f"overread ${pc:04X} of ${a:04X} from ${b:04X}" for pc, b, a in rec.overreads)
    return out


def _accesses(src, a, pc, origins):
    out = []
    if pc:
        for key in sorted(src.have["bank_pc"]):
            if key[0] == a:
                out.append(
                    f"bank {key[1]} executed ${a:04X}: " + _reasons(src, "bank_pc", key, origins)
                )
    for key in sorted(src.have["access"]):
        if key[0 if pc else 2] == a:
            out.append(_access(*key) + ": " + _reasons(src, "access", key, origins))
    for key in sorted(src.have["bank_jump"]):
        q, bank, ptr, target = key
        high = (ptr & 0xFF00) | ((ptr + 1) & 255)
        if a in ((q,) if pc else (ptr, high)):
            out.append(
                f"bank {bank} dispatch ${q:04X} via {_region(ptr,bank)} "
                f"(${ptr:04X}) to ${target:04X}: " + _reasons(src, "bank_jump", key, origins)
            )
    for key in sorted(src.have["bank_access"]):
        q, store, bank, addr_ = key
        if (q if pc else addr_) == a:
            out.append(
                f"bank {bank} {_access(q, store, addr_)}: "
                + _reasons(src, "bank_access", key, origins)
            )
    return out


def interrupt_links(data, query, a, pc):
    chain = observed_links(data.observed, a, pc)
    for song, info in data.interrupts.items():
        prefix = f"song {song}"
        for line in observed_links(info.startup, a, pc):
            chain.append(f"{prefix} before first frame: {line}")
        for (source, handler), count in info.handlers.items():
            if pc and handler == a:
                chain.append(f"{prefix} {source} handler ${handler:04X} entered {count} times")
        for (site, cell, source, handler), count in info.sites.items():
            if (site if pc else cell) == a:
                who = f"{source} handler ${handler:04X}" if source else "outside handler"
                chain.append(f"{prefix} {who}: {_access(site,True,cell)} ({count} writes)")
    return answer(query, chain, data.scope, "observed")


def _region(a, bank, store=False):
    if a < 2:
        return "port"
    kind = memmap.region(a, bank)
    return "ram" if store and kind != memmap.IO else memmap.REGIONS[kind]


def _mapped_cell(data, query, text, img):
    a, sep, p = text.partition("@")
    a = addr(a)
    groups = defaultdict(set)
    origins = set()
    if sep:
        pc = addr(p)
        for bank, song, v in mapped.samples(img, data, pc, a):
            groups[bank, _region(a, bank), f"before ${pc:04X}, song {song}"].add(v)
            origins.add("song")
    else:
        src = Sources(data.synthetic or data.got)
        for key in src.have["bank_value"]:
            q, store, bank, i, at, v = key
            if at == a:
                by = _reasons(src, "bank_value", key, origins)
                how = f"{'store' if store else 'load'} ${q:04X} slot {i}, {by}"
                groups[bank, _region(a, bank, store), how].add(v)
    if not groups:
        raise run.RunError(f"no cell {text}")
    lines = [
        f"cell ${a:02X} bank {bank} {region} {how}: {_ranges(values)}"
        for (bank, region, how), values in sorted(groups.items())
    ]
    return answer(query, lines, run.scope(data.counts), triage.strongest(origins))


def address_ranges(addresses, stride):
    for _, rows in groupby(enumerate(addresses), lambda p: p[1] - p[0] * stride):
        chunk = [a for _, a in rows]
        start, end = chunk[0], chunk[-1]
        yield f"${start:04X}" if start == end else f"${start:04X}-${end:04X}"


def access_range(query, span, store, observed, scope, analysis=None):
    """Group observed and proven accesses, preserving excluded synthetic stores."""
    src = Sources(analysis.synthetic or analysis.got) if analysis else None
    dispatch = list(analysis.lay.dispatch()) if analysis else ()
    evidence = triage.Evidence({"dispatch": dispatch}, src)
    evidence.index_accesses(observed.accesses, span, store)
    if src:
        evidence.index_accesses(src.facts.accesses, span, store)
        if analysis.synthetic:
            evidence.index_accesses(analysis.synthetic.facts.accesses, span, store)
    groups, chain, origins = [], [], set()
    for group in evidence.access_range(span.start, span.stop, span.step):
        by = defaultdict(list)
        excluded = []
        observed_at = set(observed.accesses.get((group["pc"], group["store"]), ())) if src else None
        for kind, key in group.pop("keys"):
            a = key[2]
            if src:
                row = evidence.record(kind, key)
                if row["left_out"]:
                    excluded.append(a)
                for contributor in row["origins"]:
                    by[contributor["origin"]].append(a)
            if observed_at is None or a in observed_at:
                by["observed"].append(a)
        group["origins"] = {k: sorted(set(v)) for k, v in by.items()}
        group["left_out"] = excluded
        origins.update(by)
        groups.append(group)
        direction = "store" if group["store"] else "load"
        addresses = group["addresses"]
        chain.append(
            f'{direction} ${group["pc"]:04X} {len(addresses)}/{len(span)} '
            + ", ".join(address_ranges(addresses, span.step))
            + f" ({', '.join(sorted(by))})"
        )
        if excluded:
            chain.append(
                "  unproven stores excluded from join: "
                + ", ".join(address_ranges(excluded, span.step))
            )
        for table in group["dispatch"]:
            chain.append(
                f'  ${table["addr"]:04X} entry {table["entry"]} feeds ${table["operand"]:04X}'
                f' at dispatch ${table["pc"]:04X}'
            )
    origin = triage.strongest(origins) if origins - {"observed"} else "observed"
    if chain and span.step > 1:
        chain.insert(0, f"stride {span.step} from ${span.start:04X}")
    return answer(
        query, chain, scope, origin, "range", stride=span.step, selected=len(span), groups=groups
    )
