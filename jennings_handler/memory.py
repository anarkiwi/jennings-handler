"""Semantic memory evidence from a certified deity-informant-memory layout."""

from collections import defaultdict

from vagrant_moses import memmap
from vagrant_moses.regnames import lookup, SID_VOICE_FIELDS

from . import run
from .result import address_ranges, answer


def _registers(addresses, bank):
    if bank is not None and memmap.region(memmap.IO_BASE, bank) != memmap.IO:
        return []
    return [
        {"address": a, **reg._asdict()}
        for a in addresses
        if memmap.IO_BASE <= a <= memmap.IO_LAST and (reg := lookup(a))
    ]


def _sinks(layout, span):
    result = defaultdict(set)
    for address, claims in getattr(layout, "claims", {}).items():
        if address in span:
            for claim in claims:
                result[claim["site"]].update(claim["why"].items())
    return result


def _voice_indices(layout):
    """SID stores indexed by the same reaching definitions as candidate RAM fields."""
    program = layout.context
    voices = {}
    for (pc, store, _), pairs in program.bases.items():
        if not store or len(pairs) < 2 or len({b for b, _ in pairs}) != 1:
            continue
        forms = program.insn.get(pc, ())
        if len(forms) != 1 or forms[0]["mode"] not in ("absx", "absy"):
            continue
        regs = {i: lookup((base + i) & 65535) for base, i in pairs}
        if (
            all(r and r.name in SID_VOICE_FIELDS for r in regs.values())
            and len({r.index for r in regs.values()}) > 1
        ):
            voices[pc] = regs
    return voices


def _shared_indices(layout, row, voices):
    site = layout.site.get((row["pc"], row["store"]))
    if not site or len(layout.context.insn[row["pc"]]) != 1:
        return
    for sink in row["sinks"]:
        pc = sink["pc"]
        regs = voices.get(pc)
        if sink["tag"] not in SID_VOICE_FIELDS or not regs or regs.keys() != site["ix"]:
            continue
        defs = layout.context.index_defs(pc)
        if defs and defs == layout.context.index_defs(row["pc"]):
            sink["shared_index"] = [
                {"address": a, "voice": regs[a - site["base"]].index}
                for a in row["addresses"]
                if a - site["base"] in regs
            ]


def sites(layout, span=range(65536), target=None):
    """Certified data access sites selected by address and optional instruction PC."""
    facts = layout.context.f
    flat = facts.banks is None
    sinks = _sinks(layout, span) if flat else {}
    voices = _voice_indices(layout) if flat else {}
    accesses = facts.accesses if flat else facts.bank_accesses
    for key, touched in sorted(accesses.items()):
        pc, store = key[:2]
        if target is not None and pc != target:
            continue
        bank = None if flat else key[2]
        addresses = sorted(a for a in touched if a in span)
        if not addresses:
            continue
        row = {
            "pc": pc,
            "store": store,
            "addresses": addresses,
            "registers": _registers(addresses, bank),
            "sinks": [{"tag": tag, "pc": site} for tag, site in sorted(sinks.get(key, ()))],
        }
        if not flat:
            row["bank"] = bank
        elif extent := layout.extent(pc, store):
            row["extent"] = dict(zip(("start", "end", "stride", "reach", "base"), extent))
        if voices:
            _shared_indices(layout, row, voices)
        yield row


def _patches(program, span):
    for pc, forms in sorted(program.insn.items()):
        offsets = {off for form in forms for off in form["operands"]}
        if pc in program.stored:
            offsets.add(0)
        for offset in sorted(offsets):
            address = (pc + offset) & 65535
            if address in span:
                yield {"pc": pc, "address": address, "offset": offset}


def evidence(layout, span=range(65536)):
    """Return JSON-ready site and table evidence for certified play accesses in span."""
    if span.step != 1:
        raise ValueError("memory selection requires a contiguous range")
    rows = list(sites(layout, span))
    selected = {(s["pc"], s["store"]) for s in rows}
    splits, pointers = [], []
    if layout.context.f.banks is None:
        for lo, hi, count in layout.splits():
            if any(base < span.stop and base + count > span.start for base in (lo, hi)):
                splits.append({"low": lo, "high": hi, "entries": count})
        pointers = [p for p in layout.pointers() if (p["pc"], p["store"]) in selected]
    scratch = layout.context.f.scratch
    return {
        "sites": rows,
        "splits": splits,
        "pointers": pointers,
        "scratch": None if scratch is None else sorted(a for a in scratch if a in span),
        "patches": list(_patches(layout.context, span)) if layout.context.f.banks is None else [],
    }


def _lines(report):
    for row in report["sites"]:
        direction = "store" if row["store"] else "load"
        bank = f' bank {row["bank"]}' if "bank" in row else ""
        yield f'{direction} ${row["pc"]:04X}{bank} ' + ", ".join(address_ranges(row["addresses"]))
        if ext := row.get("extent"):
            yield f'  base ${ext["base"]:04X} stride {ext["stride"]} end ${ext["end"]:04X}'
        for sink in row["sinks"]:
            yield f'  feeds {sink["tag"]} at ${sink["pc"]:04X}'
            for field in sink.get("shared_index", ()):
                yield f'    ${field["address"]:04X} shares index with voice {field["voice"]}'
        for reg in row["registers"]:
            index = "" if reg["index"] is None else f'({reg["index"]})'
            yield f'  ${reg["address"]:04X} {reg["name"]}{index}'
    if report.get("scratch"):
        yield "scratch " + ", ".join(address_ranges(report["scratch"]))
    for patch in report.get("patches", ()):
        role = "opcode" if not patch["offset"] else f'operand +{patch["offset"]}'
        yield f'written ${patch["address"]:04X} is {role} of ${patch["pc"]:04X}'
    for pair in report.get("splits", ()):
        yield f'split ${pair["low"]:04X}/${pair["high"]:04X} ({pair["entries"]} entries)'
    for ptr in report.get("pointers", ()):
        yield f'indirect ${ptr["pc"]:04X} targets ' + ", ".join(address_ranges(ptr["targets"]))


def explain(query, layout, counts, span):
    report = evidence(layout, span)
    return answer(
        query, list(_lines(report)), run.scope(counts), origin="song", what="memory", **report
    )


def _slot(number, addresses, bases):
    at = sorted(addresses)
    start, end = at[0], at[-1] + 1
    return {
        "slot": number,
        "addresses": at,
        "bases": [{"base": base, "index": index} for base, index in sorted(bases)],
        "start": start,
        "end": end,
        "gap_bytes": end - start - len(at),
        "gaps": [[a + 1, b] for a, b in zip(at, at[1:]) if b > a + 1],
    }


def _slots(facts, pc):
    addresses, bases = defaultdict(set), defaultdict(set)
    if facts.banks is None:
        for key, values in (facts.slots or {}).items():
            if key[0] == pc:
                _, store, i = key
                addresses[store, None, i].update(values)
                bases[store, None, i].update((facts.bases or {}).get(key, ()))
    else:
        for key in facts.bank_values or {}:
            if key[0] == pc:
                _, store, bank, i, address = key
                addresses[store, bank, i].add(address)
                bases[store, bank, i].update((facts.bank_bases or {}).get(key, ()))
    grouped = defaultdict(list)
    for key, at in sorted(addresses.items()):
        store, bank, i = key
        grouped[store, bank].append(_slot(i, at, bases[key]))
    return grouped


def access(query, layout, counts, pc):
    """Explain data accesses without merging distinct pointer slots into one interval."""
    rows = list(sites(layout, target=pc))
    slots = _slots(layout.context.f, pc)
    lines = []
    for row in rows:
        lines.extend(_lines({"sites": [row]}))
        parts = slots[row["store"], row.get("bank")]
        if {a for part in parts for a in part["addresses"]} != set(row["addresses"]):
            parts = [_slot(None, row["addresses"], ())]
        row["slots"] = parts
        for part in parts:
            label = "combined" if part["slot"] is None else f'slot {part["slot"]}'
            lines.append(
                f'  {label} hull {part["end"]-part["start"]} bytes, '
                f'accessed {len(part["addresses"])}, gaps {part["gap_bytes"]}'
            )
            by_base = defaultdict(list)
            for pair in part["bases"]:
                by_base[pair["base"]].append(pair["index"])
            for base, values in by_base.items():
                lines.append(f"    ${base:04X} index " + ", ".join(map(str, values)))
    return answer(query, lines, run.scope(counts), origin="song", what="access", pc=pc, sites=rows)
