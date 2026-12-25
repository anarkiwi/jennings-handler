"""RBT1 write capture and first-divergence reporting."""

import sys

import numpy as np
from tqdm import tqdm
from vagrant_moses import memmap, smc
from vice_driver import bustrace


def _frames(machine, frames, per, take, what):
    """Run ``machine`` ``frames`` frames of ``per`` cycles, yielding the rows ``take()`` gives
    after each; a frame cut short or with rows dropped is an error naming ``what``."""
    for _ in tqdm(range(frames), unit="frame", disable=not sys.stderr.isatty()):
        end = machine.cycle + per
        machine.run(end)
        rows, dropped = take()
        if dropped or machine.cycle < end:
            raise ValueError("incomplete %s capture" % what)
        yield rows


def _writes(machine, frames, per):
    recorder = smc.Recorder(machine, bytes(machine.ram))
    try:
        recorder.begin()
        watch = recorder.bus_watch(0, 65535, per + 1)
        for writes in _frames(machine, frames, per, lambda: recorder.writes(watch), "bus"):
            rows = np.empty(len(writes), dtype=bustrace.ACCESS)
            for field in ("cycle", "pc", "addr", "value"):
                rows[field] = writes[field]
            rows["flags"] = bustrace.WRITE
            yield rows
    finally:
        recorder.disarm()


def capture(session, path, frames):
    """Record the next frames on a fork without altering the session."""
    machine = session.m.clone()
    hz = memmap.video(machine.ntsc).clock_hz
    bustrace.write_trace(path, hz, _writes(machine, frames, session.frame))


def _describe(row):
    return f"cycle {row['cycle']} pc ${row['pc']:04X} ${row['addr']:04X}=${row['value']:02X}"


def compare(args):
    """Compare ordered writes, allowing read traffic and batch boundaries to differ."""
    left, right = map(bustrace.Trace, args.files)
    if args.clock and left.hz != right.hz:
        raise ValueError("clock frequencies differ")
    a, b = left.writes(), right.writes()
    x, y = next(a, None), next(b, None)
    fields = ["addr", "value", "pc"]
    if args.clock:
        fields.append("cycle")
    count = 0
    with tqdm(unit="write", disable=not sys.stderr.isatty()) as progress:
        while x is not None and y is not None:
            size = min(len(x), len(y))
            diff = x[:size][fields] != y[:size][fields]
            if diff.any():
                pos = int(diff.argmax())
                print(f"write {count+pos}: {_describe(x[pos])} != {_describe(y[pos])}")
                return 1
            count += size
            progress.update(size)
            x = x[size:] if size < len(x) else next(a, None)
            y = y[size:] if size < len(y) else next(b, None)
    if x is not None or y is not None:
        print(f"write {count}: {'left' if x is None else 'right'} ended first")
        return 1
    print(f"{count} writes match")
    return 0


def dma(session, frames, say):
    """Report DMA transfers, including reads and both halves of swaps."""
    if frames < 1:
        raise ValueError("expected a positive frame count")
    machine = session.m.clone()
    machine.reu.trace(session.frame + 1)
    for rows in _frames(machine, frames, session.frame, machine.reu.transfers, "DMA"):
        for cycle, op, host, expansion, write, value in rows:
            name = ("to", "from", "swap", "verify")[op]
            arrow = "<-" if write else "->"
            say(f"{cycle} {name} C64 ${host:04X} {arrow} REU ${expansion:06X} byte ${value:02X}")
