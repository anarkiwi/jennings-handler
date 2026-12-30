"""Cycle-specific CPU data transfers and dynamic value definitions."""

from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from deity_informant.memory_adapter import display
from vagrant_moses import memmap, raster, smc
from vagrant_moses.machine import ACCESS_CHIPS

from . import context, fetch, origins, run
from .records import ProgramRun, observed_scope
from .result import answer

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
            batch["chip"] == fetch.RAM,
            batch["chip"] == _COLOUR,
            lambda device, offset: view.value(_BASE[device] + offset, batch["cycle"]),
        )
        for name, mask in masks.items():
            if mask.any():
                yield name, first + np.flatnonzero(mask)
        locations, newest = np.unique(view.address[::-1], return_index=True)
        memory[locations] = log["value"][::-1][newest]
        position, first = until, end


@dataclass
class Trace:  # pylint: disable=too-many-instance-attributes
    """Fetched instructions and CPU data transfers of one replay, in cycle order."""

    history: np.ndarray
    events: np.ndarray
    roles: dict = field(default_factory=dict)
    external: np.ndarray = field(default_factory=lambda: np.empty(0, smc.WRITE_FIELDS))
    timing: memmap.Video | None = None
    zero: int = 0
    calls: list = field(default_factory=list)
    scheduled: tuple = ()
    changed: np.ndarray | None = None
    drives: dict = field(default_factory=dict)

    def beam(self, cycles):
        """Frame, raster line and cycle within the line of machine cycles."""
        frame, at = np.divmod(
            np.asarray(cycles, np.int64) - self.zero, self.timing.cycles_per_frame
        )
        return frame, *np.divmod(at, self.timing.cycles_per_line)


def transfers(data, label="saved run"):
    """The trace of a restored run."""
    if not isinstance(data, ProgramRun) or data.transfers is None:
        raise run.RunError(f"{label} lacks --access-log")
    return data.transfers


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
        history, accesses, writes, external, changes = zip(*self.batches)
        if self.hosted:
            host = np.zeros(len(self.hosted), smc.WRITE_FIELDS)
            host["cycle"], host["addr"], host["value"] = zip(*self.hosted)
            host["kind"] = smc.WRITERS.index("host")
            external = (*external, host[host["addr"] > 1])
        events = _ordered(accesses)
        rows = np.concatenate(history)
        if entry is not None and len(rows):
            first = np.flatnonzero(rows["pc"] == entry)
            if first.size:
                rows = rows[first[0] :]
        roles = {}
        for name, indices in role_batches(self.initial, self.timing, events, _ordered(writes)):
            roles.setdefault(name, []).append(indices)
        return Trace(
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
    frame, line, column = map(int, trace.beam(row["cycle"]))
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


def describe(row):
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
        return lo + np.flatnonzero((rows["addr"] == address) & fetch.stores(rows))


def _definitions(trace, k, selection):
    events = trace.events[: k + 1]
    rows = trace.history
    rows = rows[: rows["cycle"].searchsorted(events["start"][k], "right")]
    graph, metadata = origins.Sources(rows, events, trace.external, trace.calls).graph(k, selection)
    ids = {key: i for i, key in enumerate(graph)}
    for (i, output), sources in graph.items():
        row = rows[i]
        pc = int(row["pc"])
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
            "instruction": fetch.text(pc, row["bytes"]),
            "output": output,
            "inputs": inputs,
        }


def origin(trace, k, selection=Selection()):
    target = event(trace, k)
    lines = [describe(target)]
    definitions = list(_definitions(trace, k, selection))
    if not definitions:
        lines.append("store has no matching instruction evidence")
    for node in definitions:
        lines.append(f'#{node["id"]} cycle {node["cycle"]} ${node["pc"]:04X} {node["instruction"]}')
        for item in node["inputs"]:
            source = item["source"]
            if "read" in item:
                text = describe(item["read"])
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
    context.schedule(trace, definitions)
    evidence = context.evidence(trace, k)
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
    """Answer ``origin:`` with the latest store's definitions, otherwise list the accesses."""
    kind = query.split(":")[0]
    if kind == "origin":
        lines, data = _latest(trace, address, selection)
    else:
        rows = [event(trace, k) for k in np.flatnonzero(trace.events["addr"] == address).tolist()]
        lines, data = list(map(describe, rows)), {"accesses": rows}
    return answer(query, lines, scope, origin="observed", what=kind, **data)


def trace_for(img, frames, inputs, drives, analysis, want, progress, address=None):
    """Trace and scope of a saved run, a program replay or one hosted song.

    A program replay keeps only the transfers at ``address`` when one is given."""
    if analysis is not None:
        return transfers(analysis), analysis.scope
    if run.program(img):
        recorder = Recorder(address)
        run.stages(img, frames, progress, inputs, drives, accesses=recorder)
        return recorder.data(run.entry(img)), observed_scope(frames)
    songs = run.songs(img, want)
    if len(songs) != 1:
        raise run.RunError("select one --song for this query")
    song = songs[0]
    frames = frames[song] if isinstance(frames, dict) else frames
    capture = Recorder()
    run.sid_writes(
        img, frames, song, inputs=inputs, drives=drives, progress=progress, capture=capture
    )
    return capture.data(), f"song {song}, {frames} frames"
