"""Trace and compare the SID register stream at frame boundaries."""

import argparse
import json
import sys
from itertools import zip_longest

import dejennings

from . import drives, inputs, run
from .debug import _addr as addr
from .load import load_run


def _write(row):
    return "end" if row is None else f"${0xD400+row[1]:04X} ${row[2]:02X}"


def _compare(song, left, right):
    for f, (a, b) in enumerate(zip(left, right)):
        for i, (x, y) in enumerate(zip_longest(a, b), 1):
            mismatch = x is None or y is None or x[1:3] != y[1:3]
            if mismatch:
                print(f"song {song} MISMATCH frame {f} write {i}: {_write(x)} / {_write(y)}")
                return 1
    print(f"song {song} OK: {len(left)-1} frames, {sum(map(len,left))} writes identical")
    return 0


def show(song, rows):
    for frame, writes in enumerate(rows):
        label = f"frame {frame}" if frame else "init"
        for row in writes:
            pc = "" if len(row) < 4 else f" pc ${row[3]:04X}" if row[3] >= 0 else " pc host"
            if len(row) > 4:
                pc += f" read ${row[4]:04X}" if row[4] >= 0 else " read none"
            if len(row) > 5 and row[5]:
                pc += f" {row[5]} handler ${row[6]:04X}"
            print(f"song {song} {label} cycle {row[0]} {_write(row)}{pc}")


def _capture(args):
    try:
        from . import psid  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise ValueError("--capture needs jennings-handler[sid]") from exc
    if len(args.images) != 1 or len(args.song) > 1 or args.times != 1:
        raise ValueError("--capture needs one .sid and one song")
    img = load_run(args.images[0])
    if img.kind not in ("psid", "rsid"):
        raise ValueError("--capture needs a PSID or RSID")
    (song,) = run.songs(img, args.song or [img.header["start"]])
    try:
        diff = psid.against(args.capture, img.sid, song)
    except psid.SidError as exc:
        raise ValueError(str(exc)) from exc
    if diff is None:
        print(f"song {song} OK: capture matches")
        return 0
    frame, reg, expected, actual = diff
    print(
        f"song {song} MISMATCH frame {frame} register ${0xD400+reg:04X}: "
        f"capture ${expected:02X} render ${actual:02X}"
    )
    return 1


def _trace(args):
    images = [load_run(path) for path in args.images]
    for img in images:
        run.runnable(img)
    reference = next((img for img in images if not run.program(img)), images[0])
    if args.songlengths and run.program(reference):
        raise ValueError("--songlengths needs a .sid")
    counts = (
        run.documented_calls(reference, args.songlengths, args.song) if args.songlengths else {}
    )
    status, result = 0, {}
    for song in run.songs(reference, args.song):
        frames = (counts.get(song) or args.frames) * args.times
        traces = [
            run.sid_writes(
                img,
                frames,
                song,
                args.frame_pc,
                args.inputs,
                drives.chosen(img, args.drives, args.no_drive),
                args.detail,
                sys.stderr.isatty(),
                include_init=True,
            )
            for img in images
        ]
        if len(traces) == 2:
            status |= _compare(song, *traces)
        elif args.json:
            result[song] = traces[0][1:] if not traces[0][0] else traces[0]
        else:
            show(song, traces[0])
    if result:
        print(json.dumps(next(iter(result.values())) if len(result) == 1 else result))
    return status


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("images", nargs="+")
    parser.add_argument("--song", type=int, action="append", default=[])
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument("--frames", type=int, default=run.FRAMES)
    duration.add_argument("--songlengths")
    duration.add_argument("--capture", metavar="CSV.zst")
    parser.add_argument("--detail", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--frame-pc", type=addr)
    parser.add_argument(
        "--times", type=int, default=1, help="trace this multiple of the frame count"
    )
    inputs.options(parser)
    drives.options(parser)
    args = parser.parse_intermixed_args(argv)
    try:
        if len(args.images) > 2 or args.times < 1:
            raise ValueError("expected one or two images and positive --times")
        return _capture(args) if args.capture else _trace(args)
    except (OSError, dejennings.LoadError, ValueError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
