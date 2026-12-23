"""First differences in ordered machine evidence from two program replays."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import dejennings
import numpy as np
from cloudchaymber import isa
from cloudchaymber.flow.graph import LEN
from vagrant_moses import smc, video
from vagrant_moses.machine import ACCESS_CHIPS

from . import alignment, accessfile, debug, drives, history, inputs, run, scanout, temporal

_REGS = np.dtype([(key, "u1") for key in ("a", "x", "y", "sp", "p")] + [("via", "u1")])
_LINES = np.dtype([("frame", "<i8"), ("y", "u1"), ("pixels", "u1", 320)])
_BRANCH = np.array([isa.is_branch(op) for op in range(256)])
_BLOCK = 65536


class _Display(scanout.Scanout):
    def __init__(self, output=None, target=None):
        super().__init__()
        self.output = output
        self.target = target
        self.sources = None

    def _signature(self, lo, hi, addr, log):
        return self.frame

    def _record(self, trace, lo, hi):
        if self.target is not None:
            if trace.frame == self.target["frame"]:
                self.sources = video.render(trace).pixel(self.target["x"], self.target["y"])[
                    "sources"
                ]
            return
        rows = np.empty(hi - lo, _LINES)
        rows["frame"] = trace.frame
        rows["y"] = np.arange(lo - 51, hi - 51)
        rows["pixels"] = video.render(trace).pixels[lo - 51 : hi - 51]
        self.output.write(rows.tobytes())


def _replay(args, img, bus, log=None):
    run.stages(
        img,
        args.frames,
        sys.stderr.isatty(),
        args.inputs,
        drives.chosen(img, args.drives, args.no_drive),
        bus=bus,
        accesses=log,
    )


def _capture(args, root):
    img = debug.session_image(args, replay=True)
    state = SimpleNamespace(
        save=root,
        analysis=SimpleNamespace(),
        access_log=True,
        run_drives=drives.chosen(img, args.drives, args.no_drive),
    )
    with (
        accessfile.capture(state, None) as log,
        (root / "regs").open("wb") as regs,
        (root / "lines").open("wb") as output,
    ):
        display = _Display(output)

        def observe(machine, writes):
            display(machine, writes)
            rows = machine.execution_array(take=False)
            batch = rows[list(_REGS.names)].astype(_REGS, copy=False)
            regs.write(batch.tobytes())

        _replay(args, img, observe, log)
        display.finish()
    trace = accessfile.restore(root, state.analysis.transfer_file)
    registers = accessfile.column(root / "regs", _REGS)
    if len(trace.history) != len(registers):
        raise run.RunError("incomplete register history")
    return SimpleNamespace(
        trace=trace, regs=registers, lines=accessfile.column(root / "lines", _LINES), img=img
    )


def _code(batch):
    rows = batch.copy()
    history.normalize(rows["bytes"])
    return rows


def _first(left, right, *, code=False, timed=True):
    n = min(len(left), len(right))
    for start in range(0, n, _BLOCK):
        stop = min(start + _BLOCK, n)
        a, b = left[start:stop], right[start:stop]
        if code:
            a, b = _code(a), _code(b)
        if not timed:
            fields = [k for k in a.dtype.names if k not in ("cycle", "local")]
            a, b = a[fields], b[fields]
        diff = a != b
        if diff.any():
            return start + int(diff.argmax())
    return n if len(left) != len(right) else None


def _instruction(run_, i):
    if i is None or i >= len(run_.regs):
        return None
    row = run_.trace.history[i]
    reg = run_.regs[i]
    return {
        "cycle": int(row["cycle"]),
        "pc": int(row["pc"]),
        "mapping": int(row["mapping"]),
        "code": bytes(row["bytes"][: LEN[row["bytes"][0]]]).hex(),
        **{k: int(reg[k]) for k in _REGS.names[:-1]},
        "interrupt": {2: "IRQ", 3: "NMI", 4: "BRK"}.get(int(reg["via"])),
    }


def _rejoin(runs, first):
    a, b = (r.trace.history[first:] for r in runs)
    skips = alignment.find(a, b, _BLOCK)
    if skips is None:
        return None
    left, right = (rows[skip:] for rows, skip in zip((a, b), skips))
    n = _first(left, right, code=True, timed=False)
    matched = len(left) if n is None else n
    register_delta = _first(
        *(r.regs[first + skip : first + skip + matched] for r, skip in zip(runs, skips))
    )
    return {
        "skipped": skips,
        "matched": matched,
        "at": [_instruction(r, first + skip) for r, skip in zip(runs, skips)],
        "registers_match": register_delta is None,
        "next": [_instruction(r, first + skip + matched) for r, skip in zip(runs, skips)],
    }


def _alignment(runs):
    a, b = (r.trace.history for r in runs)
    i = _first(a, b, code=True, timed=False)
    if i is None:
        return {"timing_only": True}
    suffix = _first(a[i:][::-1], b[i:][::-1], code=True, timed=False)
    if suffix is None:
        suffix = min(len(a), len(b)) - i
    return {
        "timing_only": False,
        "first": [_instruction(r, i) for r in runs],
        "common_suffix": suffix,
        "rejoin": _rejoin(runs, i),
        "resume": [_instruction(r, len(r.regs) - suffix) for r in runs],
    }


def _pixels(left, right):
    i = _first(left, right)
    if i is None:
        return None
    if i == min(len(left), len(right)):
        return {"lines": [len(left), len(right)]}
    a, b = left[i], right[i]
    if a["frame"] != b["frame"] or a["y"] != b["y"]:
        return {"frames": [int(a["frame"]), int(b["frame"])], "lines": [int(a["y"]), int(b["y"])]}
    x = _first(a["pixels"], b["pixels"])
    return {
        "frame": int(a["frame"]),
        "x": x,
        "y": int(a["y"]),
        "left": int(a["pixels"][x]),
        "right": int(b["pixels"][x]),
    }


def _sources(args, r, pixel):
    display = _Display(target=pixel)
    _replay(args, r.img, display)
    display.finish()
    events = r.trace.events
    for src in display.sources.values():
        w = src["writer"]
        if w and w["kind"] == scanout.CPU:
            k = int(events["cycle"].searchsorted(w["cycle"]))
            if k < len(events) and events[k]["cycle"] == w["cycle"] and events[k]["write"]:
                src["origin"] = _transfer(r.trace, k, True)
    return display.sources


def _batches(trace, kind, *, untimed=False):
    branch = kind == "branch"
    rows = trace.history if branch else trace.events
    n = len(rows) - int(branch)
    for start in range(0, n, _BLOCK):
        block = rows[start : min(n, start + _BLOCK)]
        if kind == "transfer":
            indices = np.arange(start, start + len(block))
            values = block
        elif branch:
            indices = start + np.flatnonzero(_BRANCH[block["bytes"][:, 0]])
            values = np.column_stack(
                (rows["cycle"][indices], rows["pc"][indices], rows["pc"][indices + 1])
            )
        else:
            mask = (
                block["op"] == 256
                if kind == "interrupt"
                else (block["chip"] == ACCESS_CHIPS.index(kind)) & block["write"]
            )
            indices = start + np.flatnonzero(mask)
            values = rows[indices]
        if len(indices):
            if untimed:
                if branch:
                    values = values[:, 1:]
                else:
                    values = values.copy()
                    values["cycle"] = values["start"] = 0
            yield indices, values


def _divergence(left, right):
    """Consume filtered batches independently even when their record counts differ."""
    ia, ib = next(left, ((), ())), next(right, ((), ()))
    while len(ia[0]) and len(ib[0]):
        n = min(len(ia[0]), len(ib[0]))
        delta = ia[1][:n] != ib[1][:n]
        if delta.any():
            k = int(delta.argmax()) // (delta.shape[1] if delta.ndim == 2 else 1)
            return int(ia[0][k]), int(ib[0][k])
        ia = next(left, ((), ())) if n == len(ia[0]) else (ia[0][n:], ia[1][n:])
        ib = next(right, ((), ())) if n == len(ib[0]) else (ib[0][n:], ib[1][n:])
    return tuple(int(ids[0]) if len(ids) else None for ids, _ in (ia, ib))


def _transfer(trace, k, explain):
    row = temporal.event(trace, k)
    if explain and row["write"] and not row["dummy"] and row["op"] < 256:
        return temporal.origin(trace, k, temporal.Selection(addressed=True, control=True))[1]
    return row


def _record(trace, k, key, explain):
    if k is None:
        return None
    if key == "branch":
        row = trace.history[k]
        return {
            "cycle": int(row["cycle"]),
            "pc": int(row["pc"]),
            "next": int(trace.history["pc"][k + 1]),
        }
    return _transfer(trace, k, explain)


def _evidence(node):
    reads = [
        (item["read"]["chip"], item["read"]["addr"], item["read"]["value"])
        for item in node["inputs"]
        if "read" in item
    ]
    return node["pc"], node["mapping"], node["instruction"], reads


def _parents(node):
    """Identify dependencies by register, operand position or read ordinal."""
    ordinal = 0
    for item in node["inputs"]:
        source = item["source"]
        if "read" in item:
            source = ("read", ordinal)
            ordinal += 1
        if item["definition"] is not None:
            yield source, item["definition"]


def _earliest(pair):
    """Compare corresponding dataflow inputs without using run-specific event IDs."""
    graphs = [item.get("definitions", []) if item else [] for item in pair]
    if not all(graphs):
        return None
    stack = [(0, 0)]
    seen = set()
    first = None
    while stack:
        indices = stack.pop()
        if indices in seen:
            continue
        seen.add(indices)
        nodes = [g[i] for g, i in zip(graphs, indices)]
        if _evidence(nodes[0]) != _evidence(nodes[1]):
            if first is None or nodes[0]["cycle"] < first[0]["cycle"]:
                first = nodes
        right = dict(_parents(nodes[1]))
        stack.extend((i, right[key]) for key, i in _parents(nodes[0]) if key in right)
    return first


def _explain(result):
    pairs = {
        k: v["first"]
        for k, v in result.get("behavior", {}).items()
        if k in ("ram", "vic", "sid") and "first" in v
    }
    sources = result.get("pixel", {}).get("sources")
    if sources:
        for name in sorted(sources[0].keys() & sources[1].keys()):
            left, right = (side[name] for side in sources)
            if (left["address"], left["value"]) != (right["address"], right["value"]):
                pairs["pixel." + name] = [left.get("origin"), right.get("origin")]
    evidence = {key: found for key, pair in pairs.items() if (found := _earliest(pair))}
    if evidence:
        result["earliest_definition"] = evidence


def _auxiliary(result, key, arrays, drive=False):
    def record(rows, i):
        if i >= len(rows):
            return None
        row = rows[i]
        event = {k: int(row[k]) for k in rows.dtype.names if k != "bytes"}
        if drive:
            event["code"] = bytes(row["bytes"][: LEN[row["bytes"][0]]]).hex()
        else:
            event["writer"] = smc.WRITERS[row["kind"]]
        return event

    i = _first(*arrays, code=drive)
    if i is None:
        return
    result[key] = [record(rows, i) for rows in arrays]
    j = _first(*arrays, code=drive, timed=False)
    report = {"timing_only": j is None}
    if j is not None:
        report["first"] = [record(rows, j) for rows in arrays]
    result.setdefault("behavior", {})[key] = report


def differences(left, right, explain=False):
    result = {}
    runs = (left, right)
    for key, arrays in (
        ("instruction", [r.trace.history for r in runs]),
        ("registers", [r.regs for r in runs]),
    ):
        i = _first(*arrays, code=key == "instruction")
        if i is not None:
            result[key] = [_instruction(r, i) for r in runs]
    if "instruction" in result:
        result["fetch_alignment"] = _alignment(runs)
    for key in ("transfer", "ram", "vic", "sid", "interrupt", "branch"):
        if key == "transfer":
            i = _first(left.trace.events, right.trace.events)
            indices = [i if i is not None and i < len(r.trace.events) else None for r in runs]
        else:
            indices = _divergence(*(_batches(r.trace, key) for r in runs))
        if any(k is not None for k in indices):
            result[key] = [_record(r.trace, k, key, explain) for r, k in zip(runs, indices)]
            changed = _divergence(*(_batches(r.trace, key, untimed=True) for r in runs))
            report = {"timing_only": changed == (None, None)}
            if not report["timing_only"]:
                report["first"] = (
                    result[key]
                    if changed == indices
                    else [_record(r.trace, k, key, explain) for r, k in zip(runs, changed)]
                )
            result.setdefault("behavior", {})[key] = report
    _auxiliary(result, "external", [r.trace.external for r in runs])
    for unit in sorted(left.trace.drives.keys() | right.trace.drives.keys()):
        _auxiliary(result, f"drive{unit}", [r.trace.drives.get(unit, ()) for r in runs], True)
    pixels = _pixels(left.lines, right.lines)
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
        if args.frames < 1:
            raise ValueError("--frames must be positive")
        with TemporaryDirectory() as temp:
            left = _capture(args, Path(temp) / "a")
            args.image = args.other
            right = _capture(args, Path(temp) / "b")
            result = differences(left, right, args.explain)
            pixel = result.get("pixel", {})
            if args.explain and "x" in pixel:
                pixel["sources"] = [_sources(args, r, pixel) for r in (left, right)]
            if args.explain:
                _explain(result)
    except (dejennings.LoadError, debug.CommandError, ValueError, RuntimeError, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=None if args.json else 2))
    return int(bool(result))
