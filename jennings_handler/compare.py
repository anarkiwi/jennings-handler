"""First differences in ordered machine evidence from two program replays."""

import argparse
import json
import sys
from types import SimpleNamespace

import dejennings
import numpy as np
from cloudchaymber import isa
from cloudchaymber.flow.graph import LEN
from vagrant_moses import video
from vagrant_moses.machine import ACCESS_CHIPS

from . import debug, drives, inputs, run, scanout, temporal


class _Display(scanout.Scanout):
    """Keep only active pixels for completed lines, including repeated layouts."""

    def __init__(self):
        super().__init__()
        self.frames = []

    def _signature(self, lo, hi, addr, log):
        return self.frame

    def _record(self, trace, lo, hi):
        self.frames.append(
            (trace.frame, lo - 51, video.render(trace).pixels[lo - 51 : hi - 51].copy())
        )


def _capture(args):
    img = debug.session_image(args, replay=True)
    if args.frames < 1:
        raise ValueError("--frames must be positive")
    recorder = temporal.Recorder()
    display = _Display()
    state = []
    dtype = [(key, "u1") for key in ("a", "x", "y", "sp", "p")] + [("interrupt", "U4")]

    def observe(machine, writes):
        display(machine, writes)
        state.append(
            np.array(
                [(r.a, r.x, r.y, r.sp, r.p, r.interrupt or "") for r in machine.history()],
                dtype=dtype,
            )
        )

    run.stages(
        img,
        args.frames,
        sys.stderr.isatty(),
        args.inputs,
        drives.chosen(img, args.drives, args.no_drive),
        bus=observe,
        accesses=recorder,
    )
    display.finish()
    trace = recorder.data()
    rows = trace.history
    regs = np.concatenate(state)
    if len(rows) != len(regs):
        raise run.RunError("incomplete register history")

    raw = rows["bytes"]
    sizes = LEN[raw[:, 0]]
    raw[sizes < 3, 2] = 0
    raw[sizes < 2, 1] = 0
    return SimpleNamespace(trace=trace, regs=regs, frames=display.frames)


def _first(left, right):
    n = min(len(left), len(right))
    diff = left[:n] != right[:n]
    if diff.any():
        return int(diff.argmax())
    return n if len(left) != len(right) else None


def _instruction(run_, i):
    row = run_.trace.history[i]
    reg = run_.regs[i]
    return {
        "cycle": int(row["cycle"]),
        "pc": int(row["pc"]),
        "mapping": int(row["mapping"]),
        "code": bytes(row["bytes"][: LEN[row["bytes"][0]]]).hex(),
        **dict(zip(reg.dtype.names, reg.tolist())),
    }


def _pixels(left, right):
    for (frame, y, a), (other, z, b) in zip(left, right):
        if (frame, y, a.shape) != (other, z, b.shape):
            return {"frames": [frame, other], "lines": [y, z]}
        k = _first(a.ravel(), b.ravel())
        if k is not None:
            line, x = divmod(k, a.shape[1])
            return {
                "frame": frame,
                "x": x,
                "y": y + line,
                "left": int(a.flat[k]),
                "right": int(b.flat[k]),
            }
    if len(left) != len(right):
        return {"counts": [len(left), len(right)]}
    return None


def _indices(trace, kind):
    events = trace.events
    if kind == "transfer":
        return np.arange(len(events))
    if kind == "interrupt":
        return np.flatnonzero(events["op"] == 256)
    return np.flatnonzero((events["chip"] == ACCESS_CHIPS.index(kind)) & events["write"])


def _transfer(trace, k, explain):
    row = temporal.event(trace, k)
    if explain and row["write"] and not row["dummy"] and row["op"] < 256:
        return temporal.origin(trace, k)[1]
    return row


def _branches(trace):
    history = trace.history
    ops = history["bytes"][:-1, 0]
    i = np.flatnonzero(np.array([isa.is_branch(op) for op in range(256)])[ops])
    return np.column_stack((history["cycle"][i], history["pc"][i], history["pc"][i + 1]))


def differences(left, right, explain=False):
    result = {}
    runs = (left, right)
    for key, arrays in (
        ("instruction", [r.trace.history for r in runs]),
        ("registers", [r.regs for r in runs]),
    ):
        i = _first(*arrays)
        if i is not None:
            result[key] = [_instruction(r, i) if i < len(r.regs) else None for r in runs]
    for key in ("transfer", "ram", "vic", "sid", "interrupt"):
        indices = [_indices(r.trace, key) for r in runs]
        i = _first(*(r.trace.events[idx] for r, idx in zip(runs, indices)))
        if i is not None:
            result[key] = [
                _transfer(r.trace, int(idx[i]), explain) if i < len(idx) else None
                for r, idx in zip(runs, indices)
            ]
    branches = [_branches(r.trace) for r in runs]
    k = _first(*(b.ravel() for b in branches))
    if k is not None:
        result["branch"] = [
            dict(zip(("cycle", "pc", "next"), b[k // 3].tolist())) if k // 3 < len(b) else None
            for b in branches
        ]
    pixels = _pixels(left.frames, right.frames)
    if pixels:
        result["pixel"] = pixels
    return result


def main(argv, prog):
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    debug.image_options(ap)
    ap.add_argument("other")
    inputs.options(ap)
    drives.options(ap)
    ap.add_argument("--frames", type=int, default=1)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--explain", action="store_true")
    args = ap.parse_intermixed_args(argv)
    try:
        left = _capture(args)
        args.image = args.other
        result = differences(left, _capture(args), args.explain)
    except (dejennings.LoadError, debug.CommandError, ValueError, RuntimeError, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=None if args.json else 2))
    return int(bool(result))
