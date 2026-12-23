"""Cycle-specific CPU data transfers and dynamic value definitions."""

from bisect import bisect_right
from types import SimpleNamespace

import dejennings
import numpy as np
from darc_cyty import display
from jennings.provenance import Values
from vagrant_moses import memmap, raster, smc
from vagrant_moses.machine import ACCESS_CHIPS

from . import links, run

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


def _roles(initial, timing, events, writes):
    """Apply layout changes in transfer order, using one raster time index per period."""
    roles = {}
    if not events.size:
        return roles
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
            roles.setdefault(name, []).append(first + np.flatnonzero(mask))
        locations, newest = np.unique(view.address[::-1], return_index=True)
        memory[locations] = log["value"][::-1][newest]
        position, first = until, end
    return {name: np.concatenate(parts) for name, parts in roles.items()}


class Recorder:
    """Keep selected data transfers or a trace suitable for slicing."""

    def __init__(self, address=None):
        self.address = address
        self.batches = []
        self.calls = []
        self.timing = self.zero = self.initial = None

    def __call__(self, machine, instructions, events, writes):
        if self.initial is None:
            self.timing = memmap.video(machine.ntsc)
            self.zero = machine.cycle_of(0, 0, 0)
            self.initial = b"".join(
                map(bytes, (machine.ram, machine.vic.regs, machine.colour, machine.cia2.regs))
            )
        if self.address is not None:
            events = events[events["addr"] == self.address]
            instructions = instructions[:0].copy()
        physical = raster.physical(writes)
        relevant = (physical >= raster.VIC) | ((physical >= 0) & ((physical & 1023) >= 1016))
        other = writes[(writes["target"] == 0) & (writes["kind"] != smc.WRITERS.index("cpu"))]
        self.batches.append((instructions, events, writes[relevant], other))

    def data(self, entry=None):
        history, transfers, writes, external = zip(*self.batches)
        events = _ordered(transfers)
        rows = np.concatenate(history)
        if entry is not None and len(rows):
            first = np.flatnonzero(rows["pc"] == entry)
            if first.size:
                rows = rows[first[0] :]
        return SimpleNamespace(
            history=rows,
            events=events,
            roles=_roles(self.initial, self.timing, events, _ordered(writes)),
            external=_ordered(external),
            timing=self.timing,
            zero=self.zero,
            calls=self.calls,
        )


def _event(trace, k):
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


def _definitions(trace, k):
    events = trace.events
    cycle = int(events["start"][k])
    call = bisect_right(trace.calls, cycle)
    start = trace.calls[call - 1] if call else 0
    rows = trace.history
    begin = rows["cycle"].searchsorted(start)
    end = rows["cycle"].searchsorted(cycle, "right")
    rows = rows[begin:end]
    offset = int(events["cycle"].searchsorted(start))
    events = events[offset : k + 1]
    values = Values(rows, events, events["chip"] == _RAM, external=trace.external)
    graph = values.origin(k - offset)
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
                item["source"] = ("read", source[1] + offset)
                item["read"] = _event(trace, source[1] + offset)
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


def _origin(trace, k):
    target = _event(trace, k)
    lines = [_describe(target)]
    definitions = list(_definitions(trace, k))
    if not definitions:
        lines.append("store has no matching instruction evidence")
    for node in definitions:
        lines.append(f'#{node["id"]} cycle {node["cycle"]} ${node["pc"]:04X} {node["instruction"]}')
        for item in node["inputs"]:
            source = item["source"]
            if "read" in item:
                text = _describe(item["read"])
            elif isinstance(source, tuple):
                text = f"operand byte {source[1]}" if source[0] == "O" else "unavailable transfer"
            else:
                text = (
                    source if item["definition"] is not None else f"{source} at evidence boundary"
                )
            parent = item["definition"]
            lines.append(f"  {text}" + (f" from #{parent}" if parent is not None else ""))
    return lines, {"store": target, "definitions": definitions}


def explain(query, trace, address, scope):
    events = trace.events
    selected = events["addr"] == address
    kind = query.split(":")[0]
    if kind == "origin":
        stores = np.flatnonzero(
            selected & events["write"] & ~events["dummy"] & (events["op"] < 256)
        )
        if not stores.size:
            raise run.RunError(f"no observed CPU store to ${address:04X}")
        lines, data = _origin(trace, int(stores[-1]))
    else:
        rows = [_event(trace, k) for k in np.flatnonzero(selected).tolist()]
        lines, data = list(map(_describe, rows)), {"accesses": rows}
    return links.answer(query, lines, scope, origin="observed", what=kind, **data)


def query_run(img, query, address, frames, inputs, drives, analysis, want, progress):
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
            raise run.RunError("select one --song for origin")
        song = songs[0]
        frames = frames[song] if isinstance(frames, dict) else frames
        capture = Recorder()
        run.sid_writes(
            img, frames, song, inputs=inputs, drives=drives, progress=progress, capture=capture
        )
        scope = f"song {song}, {frames} frames"
        if capture.calls:
            scope += ", within the writing call"
        return explain(query, capture.data(), address, scope)
    return explain(query, trace, address, f"observed {frames} frames")
