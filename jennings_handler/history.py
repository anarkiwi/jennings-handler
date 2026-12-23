"""Executed instruction generations and the RAM writes that supplied their bytes."""

from collections import defaultdict

import dejennings
import numpy as np
from cloudchaymber.flow.graph import LEN
from vagrant_moses import cartridge, smc

from . import links, run


def normalize(raw):
    """Clear trailing bytes in a private fetch buffer and return opcode lengths."""
    sizes = LEN[raw[:, 0]]
    raw[sizes < 3, 2] = 0
    raw[sizes < 2, 1] = 0
    return sizes


def _groups(rows, target):
    """Stable per-PC runs of identical mapped instruction bytes within one batch."""
    pcs = rows["pc"]
    if target is None:
        order = np.argsort(pcs, kind="stable")
    else:
        near = np.flatnonzero((pcs - ((target - 2) & 65535)) <= 4)
        order = near[np.argsort(pcs[near], kind="stable")]
    if not order.size:
        return
    sites = pcs[order]
    maps = rows["mapping"][order]
    raw = rows["bytes"][order]
    sizes = normalize(raw)
    changes = (sites[1:] != sites[:-1]) | (maps[1:] != maps[:-1])
    changes |= (raw[1:] != raw[:-1]).any(axis=1)
    start = 0
    for stop in np.append(np.flatnonzero(changes), len(order) - 1):
        yield int(order[start]), int(order[stop]), int(stop - start + 1), raw[
            start, : sizes[start]
        ].tobytes()
        start = stop + 1


def _storage(address, mapping):
    device, bank = cartridge.chip_at(address, mapping & 7, mapping)
    return device if bank is None else f"{device}{bank}"


class Recorder:
    """Fold stage replay batches without retaining a trace of every instruction."""

    def __init__(self, target=None):
        self.target = target
        self.sites = defaultdict(list)
        self.latest = np.zeros(65536, dtype=smc.WRITE_FIELDS)
        self.pending = None

    def __call__(self, _machine, rows, writes):
        changed = writes[(writes["target"] == 0) & (writes["old"] != writes["value"])]
        changed = changed[np.argsort(changed["addr"], kind="stable")]
        if self.pending is not None and len(rows):
            self.pending["next"] = int(rows["pc"][0])
            self.pending = None
        for first, last, count, raw in _groups(rows, self.target):
            pc = int(rows["pc"][first])
            mapping = int(rows["mapping"][first])
            groups = self.sites[pc]
            if not groups or (raw, mapping) != (groups[-1]["bytes"], groups[-1]["mapping"]):
                cycle = int(rows["cycle"][first])
                writers = self._writers(changed, pc, raw, mapping, cycle)
                group = {
                    "first": cycle,
                    "count": 0,
                    "mapping": mapping,
                    "bytes": raw,
                    "writers": writers,
                }
                groups.append(group)
                if first + 1 < len(rows):
                    group["next"] = int(rows["pc"][first + 1])
                else:
                    self.pending = group
            groups[-1]["last"] = int(rows["cycle"][last])
            groups[-1]["count"] += count
        if len(changed):
            final = np.r_[changed["addr"][1:] != changed["addr"][:-1], True]
            self.latest[changed["addr"][final]] = changed[final]

    def _writers(self, changed, pc, raw, mapping, cycle):
        """Last value-changing transfer before the generation's first fetch, per RAM byte."""
        result = []
        for offset, value in enumerate(raw):
            addr = (pc + offset) & 65535
            if _storage(addr, mapping) != "ram":
                continue
            key = np.uint16(addr)
            start = changed["addr"].searchsorted(key)
            stop = changed["addr"].searchsorted(key, side="right")
            records = changed[start:stop]
            index = records["cycle"].searchsorted(cycle)
            write = records[index - 1] if index else self.latest[addr]
            if write["kind"] and write["cycle"] < cycle and write["value"] == value:
                result.append(
                    {
                        "address": addr,
                        "kind": smc.WRITERS[write["kind"]],
                        "pc": int(write["pc"]),
                        "cycle": int(write["cycle"]),
                        "value": value,
                    }
                )
        return result


def _describe(pc, groups):
    ram = np.zeros(65536, np.uint8)
    previous = b""
    for record in groups:
        raw = record["bytes"]
        for i, value in enumerate(raw):
            ram[(pc + i) & 65535] = value
        _, text = dejennings.insn_text(ram, pc, upper=True)
        changed = [(pc + i) & 65535 for i, (a, b) in enumerate(zip(previous, raw)) if a != b]
        yield dict(
            record,
            bytes=list(raw),
            instruction=text,
            changed=changed,
            storage=_storage(pc, record["mapping"]),
        )
        previous = raw


def _lines(pc, generations, readers, overlaps):
    yield f"${pc:04X}  {len(generations)} executed generations"
    for n, item in enumerate(generations):
        raw = bytes(item["bytes"]).hex(" ").upper()
        suffix = f"  next ${item['next']:04X}" if "next" in item else ""
        yield (
            f"{n}  {raw:8}  {item['instruction']}  {item['storage']} map ${item['mapping']:02X}"
            f"  cycles {item['first']}-{item['last']}  count {item['count']}{suffix}"
        )
        for write in item["writers"]:
            yield (
                f"  ${write['address']:04X} = ${write['value']:02X} by {write['kind']}"
                f" ${write['pc']:04X} at cycle {write['cycle']}"
            )
    for site in readers:
        yield f"read as data by ${site:04X}"
    for site in overlaps:
        yield f"overlaps instruction at ${site:04X}"


def explain(query, pc, sites, observed, frames):
    if not sites.get(pc):
        raise run.RunError(f"no executed instruction at ${pc:04X}")
    generations = list(_describe(pc, sites[pc]))
    readers = sorted(
        q for (q, store), addresses in observed.accesses.items() if not store and pc in addresses
    )
    overlaps = []
    for delta in (-2, -1, 1, 2):
        other = (pc + delta) & 65535
        start = other if delta < 0 else pc
        if other in sites and any(len(g["bytes"]) > abs(delta) for g in sites[start]):
            overlaps.append(other)
    return links.answer(
        query,
        list(_lines(pc, generations, readers, overlaps)),
        f"observed {frames} frames",
        "observed",
        "history",
        pc=pc,
        generations=generations,
        readers=readers,
        overlaps=overlaps,
    )
