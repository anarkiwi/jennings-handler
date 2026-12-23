"""Cycle-specific CPU data transfers and dynamic value definitions."""

from typing import NamedTuple
from types import SimpleNamespace

import dejennings
import numpy as np
from darc_cyty import display
from vagrant_moses import memmap, raster, smc
from vagrant_moses.machine import ACCESS_CHIPS

from . import context, links, origins, run, routine, variables

_RAM = ACCESS_CHIPS.index("ram")
_COLOUR = ACCESS_CHIPS.index("colour")
_BASE = {"ram": raster.RAM, "vic": raster.VIC, "cia2": raster.CIA}


def _ordered(parts):
    """Mid-instruction drains may split a dummy read from earlier pointer reads."""
    rows = np.concatenate(parts)
    cycles = rows["cycle"]
    if np.any(cycles[1:] < cycles[:-1]):
        return rows[np.argsort(cycles, kind="stable")]
    return rows


def role_batches(initial, timing, events, writes):
    """Apply layout changes in transfer order, using one raster time index per period."""
    memory = np.frombuffer(initial, np.uint8).copy()
    position = first = 0
    while first < len(events):
        start = int(events["cycle"][first])
        stop = start + timing.cycles_per_frame
        end = events["cycle"].searchsorted(stop)
        until = writes["cycle"].searchsorted(stop)
        log = writes[position:until]
        batch = events[first:end]
        view = raster.Raster(0, start, timing, memory, log)
        masks = display.accesses(
            batch["addr"],
            batch["chip"] == _RAM,
            batch["chip"] == _COLOUR,
            lambda device, offset: view.value(_BASE[device] + offset, batch["cycle"]),
        )
        for name, mask in masks.items():
            if mask.any():
                yield name, first + np.flatnonzero(mask)
        locations, newest = np.unique(view.address[::-1], return_index=True)
        memory[locations] = log["value"][::-1][newest]
        position, first = until, end


class Recorder:
    """Keep selected data transfers or a trace suitable for slicing."""

    def __init__(self, address=None):
        self.address = address
        self.batches = []
        self.calls = []
        self.hosted = ()
        self.scheduled = ()
        self.clock = (None, None)
        self.initial = None

    @property
    def timing(self):
        return self.clock[0]

    @property
    def zero(self):
        return self.clock[1]

    def __call__(self, machine, instructions, events, writes):
        if self.initial is None:
            self.scheduled = tuple(getattr(machine, "inputs", ()))
            self.clock = memmap.video(machine.ntsc), machine.cycle_of(0, 0, 0)
            self.initial = b"".join(
                map(bytes, (machine.ram, machine.vic.regs, machine.colour, machine.cia2.regs))
            )
        if self.address is not None:
            events = events[events["addr"] == self.address]
            instructions = instructions[:0].copy()
        physical = raster.physical(writes)
        relevant = (physical >= raster.VIC) | ((physical >= 0) & ((physical & 1023) >= 1016))
        other = writes[(writes["target"] == 0) & (writes["kind"] != smc.WRITERS.index("cpu"))]
        changed = (
            writes["cycle"][(writes["target"] == 0) & (writes["value"] != writes["old"])]
            if self.address is None
            else None
        )
        self.append(instructions, events, writes[relevant], other, changed)

    def append(self, instructions, events, writes, other, changed):
        self.batches.append((instructions, events, writes, other, changed))

    def data(self, entry=None):
        history, transfers, writes, external, changes = zip(*self.batches)
        if self.hosted:
            host = np.zeros(len(self.hosted), smc.WRITE_FIELDS)
            host["cycle"], host["addr"], host["value"] = zip(*self.hosted)
            host["kind"] = smc.WRITERS.index("host")
            external = (*external, host[host["addr"] > 1])
        events = _ordered(transfers)
        rows = np.concatenate(history)
        if entry is not None and len(rows):
            first = np.flatnonzero(rows["pc"] == entry)
            if first.size:
                rows = rows[first[0] :]
        roles = {}
        for name, indices in role_batches(self.initial, self.timing, events, _ordered(writes)):
            roles.setdefault(name, []).append(indices)
        return SimpleNamespace(
            history=rows,
            events=events,
            roles={name: np.concatenate(parts) for name, parts in roles.items()},
            external=_ordered(external),
            timing=self.timing,
            zero=self.zero,
            calls=self.calls,
            scheduled=self.scheduled,
            changed=np.concatenate(changes) if self.address is None else None,
        )


def event(trace, k):
    row = trace.events[k]
    timing = trace.timing
    frame, at = divmod(int(row["cycle"]) - trace.zero, timing.cycles_per_frame)
    line, column = divmod(at, timing.cycles_per_line)
    fields = {
        key: int(row[key]) for key in ("cycle", "start", "pc", "addr", "mapping", "value", "op")
    }
    roles = []
    for name, indices in trace.roles.items():
        pos = indices.searchsorted(k)
        if pos < len(indices) and indices[pos] == k:
            roles.append(name)
    return dict(
        fields,
        frame=frame,
        line=line,
        column=column,
        chip=ACCESS_CHIPS[row["chip"]],
        write=bool(row["write"]),
        dummy=bool(row["dummy"]),
        roles=sorted(roles),
    )


def _describe(row):
    direction = "write" if row["write"] else "read"
    role = ", ".join(row["roles"])
    return (
        f'cycle {row["cycle"]} frame {row["frame"]} line {row["line"]} cycle {row["column"]} '
        f'${row["pc"]:04X} {direction} {row["chip"]} ${row["addr"]:04X}=${row["value"]:02X}'
        + (" dummy" if row["dummy"] else "")
        + (f" ({role})" if role else "")
    )


class Selection(NamedTuple):
    cycle: int | None = None
    frame: int | None = None
    addressed: bool = False
    control: bool = False

    def bounds(self, trace, events):
        cycles = events["cycle"]
        lo, hi = 0, len(events)
        if self.cycle is not None:
            lo = cycles.searchsorted(self.cycle)
            hi = cycles.searchsorted(self.cycle, "right")
        elif self.frame is not None:
            if trace.calls:
                if not 0 <= self.frame < len(trace.calls):
                    raise run.RunError("frame outside hosted SID calls")
                lo = cycles.searchsorted(trace.calls[self.frame])
                if self.frame + 1 < len(trace.calls):
                    hi = cycles.searchsorted(trace.calls[self.frame + 1])
            else:
                period = trace.timing.cycles_per_frame
                start = trace.zero + self.frame * period
                lo, hi = cycles.searchsorted([start, start + period])
        return lo, hi

    def stores(self, trace, address):
        events = trace.events
        lo, hi = self.bounds(trace, events)
        rows = events[lo:hi]
        return lo + np.flatnonzero(
            (rows["addr"] == address) & rows["write"] & ~rows["dummy"] & (rows["op"] < 256)
        )


def _definitions(trace, k, selection):
    events = trace.events[: k + 1]
    rows = trace.history
    rows = rows[: rows["cycle"].searchsorted(events["start"][k], "right")]
    graph, metadata = origins.Sources(rows, events, trace.external, trace.calls).graph(k, selection)
    ids = {key: i for i, key in enumerate(graph)}
    ram = np.zeros(65536, np.uint8)
    for (i, output), sources in graph.items():
        row = rows[i]
        pc = int(row["pc"])
        for byte, value in enumerate(row["bytes"]):
            ram[(pc + byte) & 65535] = value
        _, text = dejennings.insn_text(ram, pc, upper=True)
        inputs = []
        for source, parent in sources.items():
            item = {"source": source, "definition": ids.get(parent)}
            if isinstance(source, tuple) and source[0] == "read":
                item["read"] = event(trace, source[1])
            item.update(metadata.get(((i, output), source), {}))
            inputs.append(item)
        yield {
            "id": ids[i, output],
            "pc": pc,
            "cycle": int(row["cycle"]),
            "mapping": int(row["mapping"]),
            "instruction": text,
            "output": output,
            "inputs": inputs,
        }


def origin(trace, k, selection=Selection()):
    target = event(trace, k)
    lines = [_describe(target)]
    definitions = list(_definitions(trace, k, selection))
    if not definitions:
        lines.append("store has no matching instruction evidence")
    for node in definitions:
        lines.append(f'#{node["id"]} cycle {node["cycle"]} ${node["pc"]:04X} {node["instruction"]}')
        for item in node["inputs"]:
            source = item["source"]
            if "read" in item:
                text = _describe(item["read"])
                if "register" in item:
                    text += " " + item["register"]["name"]
            elif "operand" in item:
                op = item["operand"]
                text = f"operand byte {source[1]} ${op['address']:04X}=${op['value']:02X}"
            elif isinstance(source, tuple):
                text = "unavailable transfer"
            else:
                text = (
                    source if item["definition"] is not None else f"{source} at evidence boundary"
                )
            if "boundary" in item:
                text += " from " + item["boundary"]
            if "writer" in item:
                text += f" written at cycle {item['writer']['cycle']}"
            parent = item["definition"]
            lines.append(f"  {text}" + (f" from #{parent}" if parent is not None else ""))
    evidence = context.evidence(trace, k, definitions)
    for frame in evidence["interrupts"]:
        lines.append(f'{frame["kind"]} handler ${frame["handler"]:04X} at cycle {frame["cycle"]}')
    change = evidence["bank_change"]
    if change:
        lines.append(
            f'mapping ${change["from"]:04X} to ${change["to"]:04X} at cycle {change["cycle"]}'
        )
    return lines, {"store": target, "definitions": definitions, **evidence}


def _latest(trace, address, selection):
    stores = selection.stores(trace, address)
    lo, hi = selection.bounds(trace, trace.external)
    external = trace.external[lo:hi]
    matches = np.flatnonzero(external["addr"] == address)
    if matches.size:
        latest = external[matches[-1]]
        cycle = int(latest["cycle"])
        if not stores.size or cycle > trace.events["cycle"][stores[-1]]:
            source = smc.WRITERS[latest["kind"]]
            store = {
                "cycle": cycle,
                "addr": address,
                "value": int(latest["value"]),
                "chip": "ram",
                "writer": source,
            }
            return [f'cycle {cycle} {source} RAM ${address:04X}=${store["value"]:02X}'], {
                "store": store,
                "definitions": [],
            }
    if not stores.size:
        raise run.RunError(f"no observed CPU store to ${address:04X}")
    return origin(trace, int(stores[-1]), selection)


def explain(query, trace, address, scope, selection=Selection()):
    events = trace.events
    kind = query.split(":")[0]
    if kind == "describe":
        pc, mapping, generation, *body = address
        return routine.describe(
            trace, scope, pc, mapping=mapping, generation=generation, body=body[0] if body else None
        )
    if kind == "variable":
        return variables.explain(query, trace, address, scope)
    if kind == "routine":
        return routine.explain(query, trace, address, scope)
    if kind == "origin":
        lines, data = _latest(trace, address, selection)
    else:
        rows = [event(trace, k) for k in np.flatnonzero(events["addr"] == address).tolist()]
        lines, data = list(map(_describe, rows)), {"accesses": rows}
    return links.answer(query, lines, scope, origin="observed", what=kind, **data)


def query_run(
    img, query, address, frames, inputs, drives, analysis, want, progress, selection=Selection()
):
    if analysis is not None:
        trace = getattr(analysis, "transfers", None)
        if trace is None:
            raise run.RunError("saved run lacks --access-log")
        frames = analysis.frames
    elif run.program(img):
        recorder = Recorder(address if query.startswith("access:") else None)
        run.stages(img, frames, progress, inputs, drives, accesses=recorder)
        trace = recorder.data(run.entry(img))
    else:
        songs = run.songs(img, want)
        if len(songs) != 1:
            raise run.RunError("select one --song for this query")
        song = songs[0]
        frames = frames[song] if isinstance(frames, dict) else frames
        capture = Recorder()
        run.sid_writes(
            img, frames, song, inputs=inputs, drives=drives, progress=progress, capture=capture
        )
        scope = f"song {song}, {frames} frames"

        return explain(query, capture.data(), address, scope, selection)
    return explain(query, trace, address, f"observed {frames} frames", selection)
