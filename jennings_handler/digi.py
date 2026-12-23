"""Measure sub-frame SID activity from a continuous machine run."""

import argparse
from collections import Counter, defaultdict, deque
from contextlib import ExitStack
import csv
from heapq import merge
import json
from pathlib import Path
import sys
import wave

import numpy as np
from pypsid import SidFile, SidFormatError
from tqdm import tqdm
from vagrant_moses import memmap, sidstream

from . import digistream


def _role(reg):
    if reg == 24:
        return "volume"
    if reg < 21:
        return ("frequency", "frequency", "pulse", "pulse", "control", "attack", "sustain")[reg % 7]
    return "filter" if reg < 24 else "other"


class Activity:
    """Accumulate counts and inter-write periods without retaining the trace."""

    def __init__(self):
        self.count = self.peak = self.repeated = 0
        self.first = self.last = None
        self.values = set()
        self.periods = Counter()

    def observe(self, cycles, values):
        self.count += len(values)
        self.peak = max(self.peak, len(values))
        self.repeated += int(len(values) > 1)
        self.values.update(values.tolist())
        if self.first is None:
            self.first = int(cycles[0])
        else:
            self.periods[int(cycles[0]) - self.last] += 1
        self.periods.update(np.diff(cycles).tolist())
        self.last = int(cycles[-1])

    def report(self, video):
        span = self.last - self.first
        return {
            "writes": self.count,
            "distinct": len(self.values),
            "first": self.first,
            "last": self.last,
            "peak_per_frame": self.peak,
            "frames_with_repeats": self.repeated,
            "mean_hz": (self.count - 1) * video.clock_hz / span if span else None,
            "common_periods": self.periods.most_common(5),
        }


def _csv(stack, path, names):
    if path is None:
        return None
    writer = csv.writer(stack.enter_context(path.open("x", newline="", encoding="ascii")))
    writer.writerow(names)
    return writer


class Exports:
    def __init__(self, stack, args, host):
        self.writer = _csv(stack, args.writes, ("cycle", "frame", "chip", "reg", "value"))
        self.codes = _csv(stack, args.samples, ("cycle", "frame", "chip", "kind", "voice", "code"))
        self.audio = None
        if args.wav:
            self.synths = [sidstream.new_sid(m, clock_frequency=host.clock_hz) for m in host.models]
            for synth in self.synths:
                synth.clock(host.start)
            self.audio = stack.enter_context(
                wave.open(stack.enter_context(args.wav.open("xb")), "wb")
            )
            self.audio.setparams((len(host.chips), 2, 44100, 0, "NONE", "NONE"))

    def emit(self, frame, batches, until, samples):
        decoded = merge(
            *(_codes(frame, i, samples[i].decode(rows)) for i, rows in enumerate(batches))
        )
        if self.codes:
            self.codes.writerows(decoded)
        else:
            deque(decoded, maxlen=0)
        if self.writer:
            self.writer.writerows(merge(*(_rows(frame, i, rows) for i, rows in enumerate(batches))))
        if self.audio:
            samples = [sidstream.render(s, w, until) for s, w in zip(self.synths, batches)]
            self.audio.writeframesraw(np.column_stack(samples).astype("<i2", copy=False).tobytes())


def _codes(frame, chip, rows):
    for cycle, kind, voice, code in rows:
        yield cycle, frame, chip, kind, voice, code


class Capture:
    def __init__(self, host, header, args):
        self.host = host
        self.video = memmap.video(host.machine.ntsc)
        self.bases = header.sid_addresses
        self.stats = {}
        self.events = Counter()
        self.samples = [digistream.Samples() for _ in host.chips]
        self.lanes = defaultdict(dict) if args.svg else None

    def observe(self, frame, chip, writes):
        if writes:
            rows = np.asarray(writes, dtype=np.int64)
            for reg in np.unique(rows[:, 1]).tolist():
                selected = rows[rows[:, 1] == reg]
                key = chip, reg
                if self.lanes is not None:
                    self.lanes[key][frame] = len(selected)
                if key not in self.stats:
                    self.stats[key] = Activity()
                self.stats[key].observe(selected[:, 0], selected[:, 2])

    def stream(self, frames, output):
        for frame in tqdm(range(frames), unit="frame", desc="SID", disable=None):
            self.host.run(self.video.cycles_per_frame)
            if self.host.jammed:
                raise ValueError(f"CPU jam at cycle {self.host.cycle}")
            batches = [dev.drain_writes() for dev in self.host.chips]
            for chip, writes in enumerate(batches):
                self.observe(frame, chip, writes)
            output.emit(frame, batches, self.host.cycle, self.samples)
            for row in self.host.drain_raw():
                if row[1] is None:
                    self.events[row[3]] += 1
                yield row

    def report(self):
        registers = []
        for (chip, reg), stats in sorted(self.stats.items()):
            registers.append(
                {
                    "chip": chip,
                    "address": self.bases[chip] + reg,
                    "register": reg,
                    "role": _role(reg),
                    **stats.report(self.video),
                }
            )
        return {
            "clock_hz": self.video.clock_hz,
            "framesize": self.video.cycles_per_frame,
            "start": self.host.start,
            "end": self.host.cycle,
            "events": self.events,
            "candidates": [s.kinds for s in self.samples],
            "models": self.host.models,
            "registers": registers,
        }


def _rows(frame, chip, writes):
    for cycle, reg, value in writes:
        yield cycle, frame, chip, reg, value


def analyze(args):
    from vagrant_moses.sidhost import InterruptHost  # pylint: disable=import-outside-toplevel

    tune = SidFile.parse(args.image.read_bytes())
    header = tune.header
    song = header.start_song if args.song is None else args.song
    if args.frames <= 0 or not 1 <= song <= header.songs:
        raise ValueError("expected positive frames and a valid 1-based song")
    host = InterruptHost(header, tune.image, song - 1)
    with ExitStack() as stack:
        capture = Capture(host, header, args)
        svg = stack.enter_context(args.svg.open("x", encoding="utf8")) if args.svg else None
        raw = capture.stream(args.frames, Exports(stack, args, host))
        if args.trace:
            sidstream.write_trace(args.trace, raw)
        else:
            deque(raw, maxlen=0)
        if svg:
            digistream.plot(svg, args.frames, capture.bases, capture.lanes)
    return {"song": song, "frames": args.frames, **capture.report()}


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--song", type=int)
    parser.add_argument("--writes", type=Path, help="all timed writes, including repeated values")
    parser.add_argument("--trace", type=Path, help="sidtrace CSV or CSV.zst with interrupt events")
    parser.add_argument("--svg", type=Path, help="write density by register and frame")
    parser.add_argument("--samples", type=Path, help="timed volume and pulse-width codes")
    parser.add_argument("--wav", type=Path, help="44.1 kHz PCM with one channel per SID")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(analyze(args), indent=2))
        return 0
    except (ImportError, OSError, RuntimeError, ValueError, SidFormatError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
