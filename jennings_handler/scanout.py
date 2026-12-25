"""Time-indexed VIC-II evidence from the program's own stage replay."""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby
from dataclasses import dataclass, field, replace

import numpy as np
from awhbitahl import freerun
from vagrant_moses import memmap, raster, smc, video

from .result import address_ranges

_ROLES = ("screen", "charset", "bitmap", "sprite", "pointer", "colour", "palette")
CPU = smc.WRITERS.index("cpu")
HEIGHT, WIDTH = video.LINE.shape
TOP = int(video.LINE[0, 0])
BOTTOM = TOP + HEIGHT
_DEVICES = ("ram", "vic", "colour", "cia2", "chargen")
_PHYSICAL = np.array([raster.RAM, raster.VIC, raster.COLOUR, raster.CIA, raster.ROM])
_BUS = np.array([0, memmap.VIC_BASE, memmap.COLOUR_RAM, memmap.CIA2_BASE, 0x1000])


def _bus(addresses):
    """Index into ``_DEVICES`` and device address of raster memory addresses."""
    region = _PHYSICAL.searchsorted(addresses, "right") - 1
    return region, addresses + (_BUS - _PHYSICAL)[region]


def _clock(trace, x, y):
    """Cycle at which the active window pixel is drawn."""
    return trace.start + (y + TOP) * trace.timing.cycles_per_line + 16 + x // 8


def _range(lo, hi):
    return f"${lo:04X}" if lo == hi else f"${lo:04X}-${hi:04X}"


def describe(region):
    """Describe a rectangle of the active window using one VIC layout."""
    a = region["base"]
    f = region["frame"]
    last = region["last_frame"]
    frames = str(f) if last == f else f"{f}-{last}"
    role = region.get("mode", region["role"])
    return (
        f"VIC {role} {region['device']} {_range(a,a+region['size']-1)} "
        f"frame {frames} lines {region['first_line']}-{region['last_line']} "
        f"x={region['x']}..{region['x']+region['width']-1}"
    )


@dataclass
class Evidence:
    """Distinct scanout layouts, fetch witnesses and the last active frame."""

    regions: list = field(default_factory=list)
    uses: dict = field(default_factory=dict)
    last: raster.Raster | None = None
    partial: raster.Raster | None = None
    start: int = 0
    end: int = 0

    def pixel(self, x, y):
        """Latest observed active window and the stores supplying its selected pixel."""
        if not (0 <= x < WIDTH and 0 <= y < HEIGHT):
            raise ValueError(f"pixel outside {WIDTH}x{HEIGHT} window")
        for r in (self.last, self.partial):
            if r is not None and self.start <= _clock(r, x, y) < self.end:
                return dict(video.render(r).pixel(x, y), frame=r.frame)
        raise ValueError("pixel outside the observed raster")

    def screen(self):
        """Encode observed scanout and source runs for offline pixel inspection."""
        trace = self.last or self.partial
        if trace is None:
            return None
        frame = video.render(trace)
        clock = _clock(trace, video.X, video.Y)
        visible = (clock >= self.start) & (clock < self.end)
        sources = {}
        for name, (addresses, cycles) in frame.sources.items():
            runs = _source_runs(trace, addresses, cycles, visible)
            if runs:
                sources[name] = runs
        return {
            "frame": int(trace.frame),
            "palette": video.PALETTE.tolist(),
            "pixels": np.where(visible, frame.pixels, 255).astype(np.uint8).tobytes().hex(),
            "sources": sources,
        }

    def classify(self, rows):
        """Split only byte rows, retaining all compatible pointer and snapshot facts."""
        roles = defaultdict(set)
        for name, device, a, _ in self.uses:
            if device == "ram":
                roles[a].add(name)
        for row in rows:
            if row.stride != 1 or row.kind != "bytes":
                yield row
                continue
            start = row.start
            for names, group in groupby(range(row.start, row.end), roles.get):
                end = start + sum(1 for _ in group)
                label = row.name
                if names:
                    label += " (VIC " + ", ".join(sorted(names)) + ")"
                yield replace(row, start=start, end=end, name=label)
                start = end

    def notes(self):
        """Writer-site notes, keeping separate interpretations of the same storage."""
        groups = defaultdict(set)
        for role, device, a, pc in self.uses:
            if isinstance(pc, int):
                groups[pc, role, device].add(a)
        out = defaultdict(list)
        for (pc, role, device), addresses in sorted(groups.items()):
            out[pc].append(f"VIC {role} {device} " + ", ".join(address_ranges(sorted(addresses))))
        return out

    def lines(self, a, pc):
        """One displayed pixel per interpretation and writer."""
        if pc:
            return self.notes().get(a, [])
        lines = []
        for (role, device, addr, site), (frame, x, y) in self.uses.items():
            if addr == a:
                writer = f"written by ${site:04X}" if isinstance(site, int) else site
                lines.append(
                    f"VIC {role} {device} ${a:04X} {writer}, frame {frame} pixel ({x},{y})"
                )
        return lines


def _source_runs(trace, addresses, cycles, visible):
    """Pixel intervals with one physical address and reaching writer."""
    addr = np.where(visible, addresses, -1).ravel()
    if not np.any(addr >= 0):
        return []
    values, writers = trace.read(np.maximum(addr, 0), cycles.ravel())
    writers[addr < 0] = -1
    starts = np.flatnonzero(np.r_[True, (np.diff(addr) != 0) | (np.diff(writers) != 0)])
    regions, offsets = _bus(addr[starts])
    rows = []
    for i, region, offset in zip(starts.tolist(), regions.tolist(), offsets.tolist()):
        if addr[i] < 0:
            rows.append([i])
            continue
        row = [i, _DEVICES[region], offset, int(values[i])]
        if writers[i] >= 0:
            writer = trace.log[writers[i]]
            row.extend((int(writer["cycle"]), smc.WRITERS[writer["kind"]], int(writer["pc"])))
        rows.append(row)
    return rows


def pixel_lines(pixel):
    """Text provenance, one line per contributing fetch."""
    yield (f"frame {pixel['frame']} pixel ({pixel['x']},{pixel['y']}) colour {pixel['colour']}")
    for role, src in pixel["sources"].items():
        w = src["writer"]
        writer = "initial"
        if w:
            label = f"${w['pc']:04X}" if w["kind"] == CPU else smc.WRITERS[w["kind"]]
            writer = f"written by {label} at cycle {w['cycle']}"
        yield (
            f"VIC {role} {src['device']} ${src['address']:04X} = ${src['value']:02X} "
            f"fetched at cycle {src['cycle']}, {writer}"
        )


def _fetches(frame, uses, watched):
    """Collect each distinct physical source and writer once per role."""
    r = frame.raster
    for name in _ROLES:
        if name not in frame.sources:
            continue
        addr, t = frame.sources[name]
        valid = (addr >= 0) & (addr < raster.ROM)
        at = np.flatnonzero(valid)
        cells = addr.ravel()[at]
        watched[cells] = True
        device, a = _bus(cells)
        _, index = r.read(cells, t.ravel()[at])
        roles = (
            frame.sources["bitmap"][0].ravel()[at] >= 0
            if name == "screen"
            else np.zeros_like(cells, bool)
        )
        _, which = np.unique((cells * 2 + roles) * (len(r.log) + 1) + index + 1, return_index=True)
        for k in which:
            i = index[k]
            pc = "initial"
            if i >= 0:
                w = r.log[i]
                pc = int(w["pc"]) if w["kind"] == CPU else smc.WRITERS[w["kind"]]
            y, x = divmod(int(at[k]), WIDTH)
            role = ("bitmap colours" if roles[k] else "screen text") if name == "screen" else name
            uses.setdefault((role, _DEVICES[device[k]], int(a[k]), pc), (r.frame, x, y))


def _active_graphics(frame):
    """Exclude the black output of invalid ECM combinations."""
    trace = frame.raster
    c1 = trace.value(raster.VIC + 17, frame.sources["mode"][1])
    c2 = trace.value(raster.VIC + 22, frame.sources["scroll"][1])
    invalid = (c1 & 64 != 0) & ((c1 & 32 != 0) | (c2 & 16 != 0))
    if invalid.any():
        for name in ("screen", "colour", "charset", "bitmap"):
            frame.sources[name][0][invalid] = -1
        for name in ("screen", "charset", "bitmap"):
            frame.regions[name][0][invalid] = -1


def _dependencies():
    watched = np.zeros(raster.SIZE, dtype=bool)
    watched[raster.CIA : raster.CIA + 3 : 2] = True
    watched[raster.VIC : raster.VIC + 30] = True
    watched[raster.VIC + 18 : raster.VIC + 21] = False
    watched[raster.VIC + 25 : raster.VIC + 27] = False
    watched[: raster.VIC].reshape(-1, 1024)[:, 1016:] = True
    return watched


class Scanout:
    """Stream a mapped bus watch into frame-sized samples with bounded history."""

    # pylint: disable=too-many-instance-attributes

    def __init__(self):
        self.data = Evidence()
        self.parts = []
        self.memory = None
        self.timing, self.origin, self.frame = None, 0, 0
        self.watched = _dependencies()
        self.previous = None
        self.layout = []
        self.seen = np.zeros(raster.SIZE, dtype=bool)
        self.latest = np.zeros(raster.SIZE, dtype=smc.WRITE_FIELDS)

    def __call__(self, m, writes):
        if self.memory is None:
            self.data.start = m.cycle
            self.timing = memmap.video(m.ntsc)
            self.frame = m.beam(m.cycle)[0]
            self.origin = m.cycle_of(self.frame, 0, 0)
            self.memory = b"".join(
                map(bytes, (m.ram, m.vic.regs, m.colour, m.cia2.regs, freerun.real_roms()[0xD000]))
            )
        self.data.end = m.cycle
        self.parts.append(writes)
        until = self.origin + self.timing.cycles_per_frame
        if m.cycle >= until:
            log = np.concatenate(self.parts)
            before = log["cycle"] < until
            self._scan(log[before], until)
            self.parts = [log[~before]]
            self.origin = until
            self.frame += 1

    def finish(self):
        """Include a final partial raster through the last observed scanline."""
        if self.parts:
            log = np.concatenate(self.parts)
            self._scan(log[log["cycle"] < self.data.end], self.data.end)
            self.parts.clear()
        return self.data

    def _scan(self, log, end):
        addr = raster.physical(log)
        log = log[addr >= 0]
        addr = addr[addr >= 0]
        cpl = self.timing.cycles_per_line
        lo = max(TOP, (self.data.start - self.origin + cpl - 1) // cpl)
        hi = min(BOTTOM, (end - self.origin) // cpl)
        if lo < hi:
            trace = raster.Raster(
                self.frame,
                self.origin,
                self.timing,
                self.memory,
                np.concatenate([self.latest[self.seen], log]),
            )
            if lo == TOP and hi == BOTTOM:
                self.data.last = trace
                self.data.partial = None
            elif self.data.last is None:
                self.data.partial = trace
                if lo > TOP:
                    self.data.last = trace
            if self.previous != self._signature(lo, hi, addr, log):
                self._record(trace, lo, hi)
                self.previous = self._signature(lo, hi, addr, log)
            else:
                for region in self.layout:
                    region["last_frame"] = self.frame
        locations, newest = np.unique(addr[::-1], return_index=True)
        self.latest[locations] = log[::-1][newest]
        self.seen[locations] = True

    def _signature(self, lo, hi, addr, log):
        """Only display dependencies can change role or writer witnesses."""
        events = log[self.watched[addr]]
        events["cycle"] -= self.origin
        setup = self.latest[self.watched & self.seen]
        setup["cycle"] = 0
        return lo, hi, setup.tobytes(), events.tobytes()

    def _record(self, trace, lo, hi):
        frame = video.render(trace)
        _active_graphics(frame)
        for addr, _ in frame.sources.values():
            addr[: lo - TOP] = -1
            addr[hi - TOP :] = -1
        self.watched = _dependencies()
        _fetches(frame, self.data.uses, self.watched)
        screen, size = frame.regions.pop("screen")
        bitmap = frame.sources["bitmap"][0] >= 0
        frame.regions["screen text"] = (np.where(bitmap, -1, screen), size)
        frame.regions["bitmap colours"] = (np.where(bitmap, screen, -1), size)
        layout = []
        for region in frame.intervals():
            if region["role"] in ("screen text", "bitmap colours"):
                region["mode"] = region["role"]
                region["role"] = "screen"
            if region["role"].startswith("sprite") and region["device"] == "ram":
                start = region["base"]
                self.watched[start : start + region["size"]] = True
            region["first_line"] = max(lo, region["first_line"])
            region["last_line"] = min(hi - 1, region["last_line"])
            if region["first_line"] <= region["last_line"]:
                layout.append(dict(region, frame=self.frame, last_frame=self.frame))
        if len(layout) == len(self.layout) and all(
            dict(old, frame=self.frame, last_frame=self.frame) == new
            for old, new in zip(self.layout, layout)
        ):
            for region in self.layout:
                region["last_frame"] = self.frame
        else:
            self.data.regions.extend(layout)
            self.layout = layout
