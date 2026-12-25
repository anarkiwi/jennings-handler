"""Extract verified payloads and optionally retain an observed replay of every stage."""

import argparse
import hashlib
import json
import sys
from bisect import bisect_left
from collections import deque
from pathlib import Path

import dejennings
import pydexomizer

from .debug import _addr as addr
from .load import read_file
from . import (
    tscrunch,
    boozers,
    debug,
    drives,
    encoding,
    extract,
    identify,
    inputs,
    payload,
    run,
    sfx,
)


def _payload(family, variant, start, data, **fields):
    if not data or start + len(data) > 65536:
        raise ValueError("empty or overflowing payload")
    return (
        {
            "family": family,
            "variant": variant,
            "evidence": "explicit format and complete decode",
            "output_start": start,
            "output_length": len(data),
            **fields,
        },
        data,
    )


def _levels(raw, forward, proto, table):
    """The first successful prefix ends at the segment's end marker."""
    offset = 0

    def decode(size):
        segment = raw[offset : offset + size]
        if table is not None and size > 2:
            segment = segment[:2] + encoding.restore(table, segment[2:], proto)
        return pydexomizer.decrunch_level(segment, forward, proto)

    def complete(size):
        try:
            decode(size)
        except pydexomizer.DecodeError:
            return False
        return True

    while offset < len(raw):
        remaining = len(raw) - offset
        low, high = 0, min(256, remaining)
        while high < remaining and not complete(high):
            low, high = high, min(high * 2, remaining)
        size = bisect_left(range(high), True, lo=low, key=complete)
        result = decode(size)
        yield _payload(
            "Exomizer",
            "level",
            result.start,
            result.data,
            offset=offset,
            forward=forward,
            proto=proto,
        )
        offset += size


def _base(args):
    if args.base is None:
        raise ValueError("this format needs --base for its output address")
    return addr(args.base)


def _exomizer(args, raw, table):
    is_raw = args.format == "exomizer-raw"
    backward = args.direction == "backward" if is_raw else args.direction != "forward"
    if args.format == "exomizer-level":
        yield from _levels(raw, not backward, args.proto, table)
        return
    if not is_raw and table is None:
        raw = raw[2:]
    if backward != args.reverse:
        raw = raw[::-1]
        if table is not None:
            table = table[::-1]
    if is_raw:
        address = _base(args)
    else:
        address = int.from_bytes(raw[:2], "big")
        raw = raw[2:]
    if table is not None:
        raw = encoding.restore(table, raw, args.proto)
    data = pydexomizer.decrunch_raw(raw, proto=args.proto)
    try:
        pydexomizer.decrunch_raw(raw[:-1], proto=args.proto)
    except pydexomizer.DecodeError:
        if backward:
            data = data[::-1]
            if not is_raw:
                address = (address - len(data)) & 65535
        yield _payload(
            "Exomizer",
            "raw" if is_raw else "mem",
            address,
            data,
            forward=not backward,
            proto=args.proto,
            reverse=args.reverse,
        )
        return
    raise ValueError("extra bytes outside raw stream")


def _raw(args, raw, table):
    if args.format in ("exomizer-raw", "exomizer-level", "exomizer-mem"):
        yield from _exomizer(args, raw, table)
        return
    if args.format == "exomizer-sfx":
        yield from sfx.recover(raw, addr(args.entry) if args.entry else None)
        return
    if args.format == "tscrunch-inplace":
        start, data = tscrunch.inplace(raw)
        yield _payload("TSCrunch", "inplace", start, data)
        return
    if args.format in ("b2", "b2-clipped"):
        clipped = args.format == "b2-clipped"
        stream = raw if clipped else raw[2:]
        start = int.from_bytes(stream[:2], "little")
        yield _payload(
            "ByteBoozer 2",
            "clipped" if clipped else "stream",
            start,
            boozers.decode(stream[2:], start),
        )
        return
    start = _base(args)
    if args.format == "tscrunch":
        yield _payload("TSCrunch", "stream", start, tscrunch.decode(raw, start))
    else:
        data = boozers.decode(
            raw, start, True, per_page=args.per_page, offset_lengths=args.offset_lengths
        )
        yield _payload("Doynamite", "stream", start, data)


def _recursive(rows, proto):
    queue = deque((None, 0, row) for row in rows)
    seen = set()
    index = 0
    while queue:
        parent, depth, (hit, data) = queue.popleft()
        start = hit["output_start"]
        key = (start, hashlib.sha256(data).digest())
        if key in seen:
            continue
        seen.add(key)
        yield dict(hit, parent=parent, depth=depth), data
        if start + len(data) > 65536:
            index += 1
            continue
        image = dejennings.load_bytes(start.to_bytes(2, "little") + data, kind="prg")
        queue.extend((index, depth + 1, row) for row in identify.recover(image, proto))
        index += 1


def _window(args, stream):
    start = _base(args)
    root = args.output
    root.mkdir(parents=True)
    path = root / "payload0.bin"
    digest = hashlib.sha256()
    try:
        with path.open("wb") as output:
            for block in boozers.blocks(
                stream, start, True, window=args.window, offset_lengths=args.offset_lengths
            ):
                output.write(block)
                digest.update(block)
    except (ValueError, OSError):
        path.unlink(missing_ok=True)
        root.rmdir()
        raise
    return {
        "file": path.name,
        "family": "Doynamite",
        "variant": "window",
        "window": args.window,
        "output_start": start,
        "output_length": path.stat().st_size,
        "sha256": digest.hexdigest(),
        "evidence": "explicit format and complete decode",
    }


def _validate(args):
    if (args.inputs or args.drives or args.no_drive) and not (args.observed or args.all_stages):
        raise ValueError("inputs and drives require --observed or --all-stages")
    if args.encoding and args.format not in ("exomizer-level", "exomizer-raw", "exomizer-mem"):
        raise ValueError("--encoding requires Exomizer level, raw or mem")
    if args.offset_tables:
        args.offset_lengths = encoding.offset_lengths(
            args.offset_tables.read_text(encoding="ascii")
        )
    if args.frames < 1 or not 0 <= args.proto < 64:
        raise ValueError("expected positive --frames and --proto in 0..63")
    if (
        args.window is not None or args.per_page or args.offset_lengths is not None
    ) and args.format != "doynamite":
        raise ValueError("window, page and offset options require --format doynamite")
    if (
        args.reverse
        and args.format != "exomizer-raw"
        or args.direction
        and args.format not in ("exomizer-level", "exomizer-raw", "exomizer-mem")
    ):
        raise ValueError("direction requires Exomizer level, mem or raw and reverse requires raw")
    if args.format:
        if args.all_stages or args.observed:
            raise ValueError("raw streams have no executable stages")
        if args.window is not None and args.recursive:
            raise ValueError("windowed binary output cannot be recursively unpacked")


def unpack(args):
    _validate(args)
    raw = Path(args.image).read_bytes()
    table = args.encoding.read_bytes() if args.encoding else None
    report = {"source": args.image, "sha256": hashlib.sha256(raw).hexdigest()}
    stages = None
    if args.format:
        if args.file is not None:
            report["file"], raw = read_file(args.image, args.file)
        rows = [] if args.window is not None else list(_raw(args, raw, table))
    else:
        replay = args.all_stages or args.observed
        img = debug.session_image(args, replay=replay)
        rows = list(identify.recover(img, args.proto))
        if replay:
            writes = payload.Written() if args.observed or not rows else None
            devices = drives.chosen(img, args.drives, args.no_drive)
            stages = run.stages(
                img, args.frames, sys.stderr.isatty(), args.inputs, devices, bus=writes
            )
            if writes:
                rows.extend(writes.recover(stages))
    if not rows and not args.all_stages and args.window is None:
        raise ValueError("unknown packing format")
    root = args.output
    if args.window is None:
        root.mkdir(parents=True)
    report["payloads"] = [_window(args, raw)] if args.window is not None else []
    if args.encoding:
        report["encoding_sha256"] = hashlib.sha256(table).hexdigest()
    if args.offset_lengths:
        report["offset_lengths"] = args.offset_lengths
    if args.all_stages:
        extract.write(root / "stages", img, stages)
        report["stages"] = "stages/manifest.json"
    if args.recursive:
        rows = _recursive(rows, args.proto)
    for i, (hit, data) in enumerate(rows):
        path = root / f"payload{i}.prg"
        report["payloads"].append(payload.write(path, hit, data))
    (root / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    return report


def main(argv, prog):
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    debug.image_options(ap)
    inputs.options(ap)
    drives.options(ap)
    ap.add_argument(
        "--format",
        choices=(
            "b2",
            "b2-clipped",
            "doynamite",
            "tscrunch",
            "tscrunch-inplace",
            "exomizer-raw",
            "exomizer-mem",
            "exomizer-level",
            "exomizer-sfx",
        ),
    )
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--direction", choices=("forward", "backward"))
    ap.add_argument("--reverse", action="store_true", help="undo Exomizer raw -r")
    ap.add_argument("--per-page", action="store_true")
    ap.add_argument("--encoding", type=Path, help="binary Exomizer -E table")
    offsets = ap.add_mutually_exclusive_group()
    offsets.add_argument("--offset-lengths")
    offsets.add_argument("--offset-tables", type=Path, help="Doynamite --emit-offset-tables file")
    ap.add_argument("--window", type=lambda n: int(n, 0))
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--frames", type=int, default=1)
    ap.add_argument("--all-stages", action="store_true")
    ap.add_argument(
        "--observed", action="store_true", help="recover executed RAM runs from the replay"
    )
    ap.add_argument(
        "--proto", type=int, default=pydexomizer.PROTO_DEFAULT, help="Exomizer -P value"
    )
    args = ap.parse_intermixed_args(argv)
    try:
        report = unpack(args)
    except (dejennings.LoadError, debug.CommandError, OSError, ValueError, RuntimeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report) if args.json else args.output / "manifest.json")
    return 0
