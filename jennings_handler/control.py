"""Static branch and indirect jump evidence alongside observed transfers."""

from collections import defaultdict

import dejennings
from deity_informant_analysis.flow.graph import store_bytes
from deity_informant_analysis.frontier import unreachable_static
from deity_informant_analysis.vsa import TOP8, bits, is_single
from deity_informant_analysis.vsa.resolve import replay
from dejennings.model import flow_edges
from dejennings.space import space
from dejennings.values import chain

from . import run
from .result import answer


def _branches(lst, target, oracle):
    edges = flow_edges(lst.insns, lst.resolved, sides=False)
    proofs = unreachable_static(
        lst.mem,
        lst.insns,
        set(lst.entries) | oracle.entries,
        edges=edges | oracle.edges,
        written=oracle.written(),
        volatile=space().volatile,
    )
    rows, lines = [], []
    for pc, dest in sorted(lst.edges()):
        if dest != target or lst.insns[pc].mode != "rel":
            continue
        reason = proofs.get((pc, dest))
        seen = (pc, dest) in oracle.edges
        status = "observed" if seen else "unreachable" if reason else "unobserved"
        rows.append({"branch": pc, "target": dest, "status": status, "reason": reason})
        line = f"${pc:04X} {lst.insns[pc].mn} to ${dest:04X} {status}"
        lines.append(f"{line} ({reason})" if reason and not seen else line)
    if not rows:
        lines.append(f"no decoded conditional branch to ${target:04X}")
    return lines, {"sides": rows}


def _indirect(img, lst, pc, oracle):
    insn = lst.insns.get(pc)
    if not insn or insn.mode != "ind":
        raise run.RunError(f"no decoded indirect JMP at ${pc:04X}")
    preds = defaultdict(list)
    for src, dst in lst.edges():
        if dst not in lst.entries and dst not in oracle.entries:
            preds[dst].append(src)
    path = chain(pc, preds)
    for index, start in enumerate(reversed(path)):
        if lst.insns[start].mn == "JSR":
            path = path[-index:]
            break
    const = img.loaded() & ~space().io & ~oracle.written()
    const &= ~store_bytes(lst.mem, lst.starts())
    _, view = replay(lst.mem, const, path)
    lo = insn.ref
    hi = (lo & 0xFF00) | ((lo + 1) & 0xFF)
    cells = []
    lines = ["replay " + " -> ".join(f"${a:04X}" for a in path)]
    for addr in (lo, hi):
        mask = view.byte(addr)
        values = None if mask == TOP8 else bits(mask).tolist()
        source = "unknown" if values is None else "store" if addr in view.ov else "image"
        cells.append({"address": addr, "values": values, "source": source})
        text = "unknown" if values is None else ", ".join(f"${v:02X}" for v in values)
        lines.append(f"pointer ${addr:04X} {text}" + (f" from {source}" if values else ""))
    word = view.word(lo, hi)
    candidate = word.bit_length() - 1 if is_single(word) else None
    resolved = list(lst.resolved.get(pc, ()))
    observed = sorted(dst for src, dst in oracle.edges if src == pc)
    if candidate is not None:
        lines.append(f"replay target ${candidate:04X}")
    for label, targets in (("resolved", resolved), ("observed", observed)):
        lines.extend(f"{label} target ${a:04X}" for a in targets)
    if not resolved:
        lines.append("unresolved by static descent")
    return lines, {
        "path": path,
        "pointer": cells,
        "candidate": candidate,
        "resolved": resolved,
        "observed": observed,
    }


def explain(img, query, address, facts, frames, progress):
    """Keep proof scope local to the initial image and each individual branch edge."""
    lst = dejennings.descend(img, prune=False, progress=progress)
    oracle = run.oracle(facts)
    kind = query.split(":")[0]
    if kind == "indirect":
        lines, data = _indirect(img, lst, address, oracle)
    else:
        lines, data = _branches(lst, address, oracle)
    seen = address in oracle.executed
    lines.append(f"${address:04X} " + ("executed" if seen else "not observed"))
    return answer(
        query,
        lines,
        f"initial image and {frames} observed frames",
        origin="observed" if seen else "none",
        what=kind,
        executed=seen,
        **data,
    )
