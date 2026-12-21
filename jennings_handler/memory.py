"""Semantic memory evidence from a certified darc-cyty layout."""

from collections import defaultdict

from vagrant_moses import memmap
from vagrant_moses.regnames import lookup, SID_VOICE_FIELDS

from . import links, run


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
    program = layout.P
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
    if not site or len(layout.P.insn[row["pc"]]) != 1:
        return
    for sink in row["sinks"]:
        pc = sink["pc"]
        regs = voices.get(pc)
        if sink["tag"] not in SID_VOICE_FIELDS or not regs or regs.keys() != site["ix"]:
            continue
        defs = layout.P.index_defs(pc)
        if defs and defs == layout.P.index_defs(row["pc"]):
            sink["shared_index"] = [
                {"address": a, "voice": regs[a - site["base"]].index}
                for a in row["addresses"]
                if a - site["base"] in regs
            ]


def _sites(layout, span):
    facts = layout.P.f
    flat = facts.banks is None
    sinks = _sinks(layout, span) if flat else {}
    voices = _voice_indices(layout) if flat else {}
    accesses = facts.accesses if flat else facts.bank_accesses
    for key, touched in sorted(accesses.items()):
        pc, store = key[:2]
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
    sites = list(_sites(layout, span))
    selected = {(s["pc"], s["store"]) for s in sites}
    splits, pointers = [], []
    if layout.P.f.banks is None:
        for lo, hi, count in layout.splits():
            if any(base < span.stop and base + count > span.start for base in (lo, hi)):
                splits.append({"low": lo, "high": hi, "entries": count})
        pointers = [p for p in layout.pointers() if (p["pc"], p["store"]) in selected]
    scratch = layout.P.f.scratch
    return {
        "sites": sites,
        "splits": splits,
        "pointers": pointers,
        "scratch": None if scratch is None else sorted(a for a in scratch if a in span),
        "patches": list(_patches(layout.P, span)) if layout.P.f.banks is None else [],
    }


def _lines(report):
    for row in report["sites"]:
        direction = "store" if row["store"] else "load"
        bank = f' bank {row["bank"]}' if "bank" in row else ""
        yield f'{direction} ${row["pc"]:04X}{bank} ' + ", ".join(
            links.address_ranges(row["addresses"], 1)
        )
        if ext := row.get("extent"):
            yield f'  base ${ext["base"]:04X} stride {ext["stride"]} end ${ext["end"]:04X}'
        for sink in row["sinks"]:
            yield f'  feeds {sink["tag"]} at ${sink["pc"]:04X}'
            for field in sink.get("shared_index", ()):
                yield f'    ${field["address"]:04X} shares index with voice {field["voice"]}'
        for reg in row["registers"]:
            index = "" if reg["index"] is None else f'({reg["index"]})'
            yield f'  ${reg["address"]:04X} {reg["name"]}{index}'
    if report["scratch"]:
        yield "scratch " + ", ".join(links.address_ranges(report["scratch"], 1))
    for patch in report["patches"]:
        role = "opcode" if not patch["offset"] else f'operand +{patch["offset"]}'
        yield f'written ${patch["address"]:04X} is {role} of ${patch["pc"]:04X}'
    for pair in report["splits"]:
        yield f'split ${pair["low"]:04X}/${pair["high"]:04X} ({pair["entries"]} entries)'
    for ptr in report["pointers"]:
        yield f'indirect ${ptr["pc"]:04X} targets ' + ", ".join(
            links.address_ranges(ptr["targets"], 1)
        )


def explain(query, layout, counts, span):
    report = evidence(layout, span)
    return links.answer(query, list(_lines(report)), run.scope(counts), "song", "memory", **report)
