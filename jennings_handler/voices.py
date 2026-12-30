"""SID voice families supported by indexed writes, operand patches or copied code."""

from collections import defaultdict

import networkx as nx
from deity_informant_analysis.flow.graph import copies
from deity_informant_6502.isa import OPCODES
from deity_informant.memory_adapter.extents import Program
from vagrant_moses import memmap
from vagrant_moses.regnames import SID_VOICE_FIELDS, lookup

from . import memory, run
from .loops import back_edges, loop_body
from .result import address_ranges, answer


def _stores(accesses):
    """Group identical fields at a store PC and record all competing voice writes."""
    writers = defaultdict(set)
    sites = {}
    for (pc, store), addresses in sorted(accesses.items()):
        if not store:
            continue
        hits = []
        for addr in sorted(addresses):
            if (
                memmap.SID_BASE <= addr <= memmap.SID_LAST
                and (reg := lookup(addr))
                and reg.name in SID_VOICE_FIELDS
            ):
                hits.append(
                    {"pc": pc, "address": addr, "canonical": reg.canonical, "voice": reg.index}
                )
                writers[reg.canonical].add(pc)
        if (
            hits
            and len(hits) == len(addresses)
            and len({lookup(h["address"]).name for h in hits}) == 1
        ):
            sites[pc] = hits
    return sites, writers


def _groups(program, sites):
    direct = []
    for pc, hits in sites.items():
        forms = program.insn.get(pc, ())
        if len(forms) != 1:
            continue
        form = forms[0]
        if len(hits) == 1:
            if form["mode"] == "abs" and not form["operands"]:
                direct.append((pc, True))
            continue
        if len({h["voice"] for h in hits}) != len(hits):
            continue
        if form["mode"] in ("absx", "absy") and not form["operands"]:
            yield "indexed", hits
        elif form["mode"] == "abs" and form["operands"]:
            yield "patched", hits
    for key, group in copies(program.graph, program.mem, direct).items():
        if key != min(group):
            continue
        hits = [sites[q][0] for q, _ in sorted(group)]
        if (
            len({h["voice"] for h in hits}) == len(hits)
            and len({lookup(h["address"]).name for h in hits}) == 1
        ):
            yield "copies", hits


def _mapped(facts):
    """Indexed SID stores with a single base and opcode in one visible I/O mapping."""
    accesses = defaultdict(dict)
    for (pc, store, bank), addresses in facts.bank_accesses.items():
        if store and memmap.region(memmap.IO_BASE, bank) == memmap.IO:
            accesses[bank][pc, store] = addresses
    indexed = defaultdict(set)
    for (pc, store, bank, _, a), pairs in (facts.bank_bases or {}).items():
        if store:
            indexed[pc, bank].update((a, b) for b, _ in pairs)
    for bank, cells in sorted(accesses.items()):
        sites, _ = _stores(cells)
        for pc, hits in sites.items():
            ops = facts.bank_fetches.get((pc, bank), ())
            if len(ops) != 1 or facts.banks[pc] != {bank}:
                continue
            (opcode,) = ops
            pairs = indexed[pc, bank]
            if (
                len(hits) > 1
                and len({h["voice"] for h in hits}) == len(hits)
                and OPCODES[opcode][1] in ("absx", "absy")
                and {a for a, _ in pairs} == cells[pc, True]
                and len({b for _, b in pairs}) == 1
            ):
                yield "indexed", [dict(h, bank=bank) for h in hits]


def evidence(facts, image, *, layout=None):
    """Group play stores by voice field. Exclusive registers have no unrelated writer."""
    if facts.banks is not None:
        groups = _mapped(facts)
        writers = defaultdict(set)
    else:
        sites, writers = _stores(facts.accesses)
        program = (
            layout.context
            if layout is not None and layout.context.f is facts
            else Program(
                facts,
                [image],
                [c["entry"] for c in facts.certificates if "entry" in c],
                run.VOLATILE,
            )
        )
        groups = _groups(program, sites)
    grouped = defaultdict(set)
    families = []
    for kind, hits in groups:
        for h in hits:
            grouped[h["canonical"]].add(h["pc"])
        families.append(
            {
                "kind": kind,
                "field": lookup(hits[0]["address"]).name,
                "stores": sorted(hits, key=lambda h: h["voice"]),
            }
        )
    exclusive = sorted(a for a, pcs in grouped.items() if pcs == writers[a])
    return {"families": families, "exclusive": exclusive}


def _control(graph, stores):
    """Keep normal subroutine calls separate from each caller's loops."""
    called = graph.called()
    flow = nx.DiGraph(called.succ)
    callers = defaultdict(list)
    for pc, (targets, resume) in called.calls.items():
        flow.add_edge(pc, resume)
        for target in targets:
            callers[target].append(pc)
    flow.add_node(-1)
    flow.add_edges_from((-1, e) for e in set(called.entries) | callers.keys())
    routines, loops = [], []
    calls = set()
    for entry, sites in sorted(callers.items()):
        hits = (nx.descendants(flow, entry) | {entry}) & stores
        if hits:
            calls.update(sites)
            routines.append({"entry": entry, "callers": sorted(sites), "stores": sorted(hits)})
    for tail, head in sorted(back_edges(flow)):
        body = loop_body(flow, tail, head)
        if body & (stores | calls):
            loops.append(
                {
                    "header": head,
                    "latch": tail,
                    "stores": sorted(stores & body),
                    "calls": sorted(calls & body),
                }
            )
    return routines, loops


def explain(query, layout, counts):
    report = evidence(layout.context.f, layout.context.mem, layout=layout)
    sources = defaultdict(list)
    for row in memory.sites(layout):
        if not row["store"]:
            for sink in row["sinks"]:
                if sink["tag"] in SID_VOICE_FIELDS:
                    sources[sink["pc"], sink["tag"]].append(
                        {
                            "pc": row["pc"],
                            "addresses": row["addresses"],
                            "shared_index": sink.get("shared_index", []),
                        }
                    )
    lines = []
    for group in report["families"]:
        lines.append(f'{group["field"]} {group["kind"]}')
        pcs = sorted({h["pc"] for h in group["stores"]})
        for hit in group["stores"]:
            bank = f' bank {hit["bank"]}' if "bank" in hit else ""
            lines.append(
                f'  voice {hit["voice"]} store ${hit["pc"]:04X} to ${hit["address"]:04X}{bank}'
            )
        group["sources"] = []
        for pc in pcs:
            for source in sources[pc, group["field"]]:
                group["sources"].append({"store": pc, **source})
                lines.append(
                    f'  load ${source["pc"]:04X} feeds ${pc:04X} from '
                    + ", ".join(address_ranges(source["addresses"]))
                )
    stores = {s["pc"] for group in report["families"] for s in group["stores"]}
    report["routines"], report["loops"] = (
        _control(layout.context.graph, stores)
        if stores and layout.context.f.banks is None
        else ([], [])
    )
    for loop in report["loops"]:
        lines.append(f'loop ${loop["latch"]:04X} back to ${loop["header"]:04X}')
    for routine in report["routines"]:
        lines.append(
            f'routine ${routine["entry"]:04X} called from '
            + ", ".join(address_ranges(routine["callers"]))
        )
    return answer(query, lines, run.scope(counts), origin="song", what="voices", **report)
