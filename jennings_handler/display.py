"""Render and explain one C64 frame from a live session."""

import argparse
import json
import sys

import dejennings
import numpy as np
from tqdm import tqdm
from vagrant_moses.raster import capture
from vagrant_moses.smc import WRITERS
from vagrant_moses.video import render
from vice_driver.display import write_png

from . import debug, drives, inputs, run

# x64sc 3.10 PALETTE_GET, default PAL settings.
PALETTE = np.frombuffer(
    bytes.fromhex(
        "000000 ffffff af3c58 7ef3d6 aa40f5 62d532 2c3dec ffff46 "
        "b7631e 775300 ee7b95 626262 949494 b7ff86 7385ff cdcdcd"
    ),
    np.uint8,
).reshape(16, 3)


def report(args):
    """Run an image and return the selected display frame's evidence."""
    img = debug.session_image(args, replay=not args.stub)
    with tqdm(total=args.frames, unit="frame", disable=None) as meter:

        def progress(n, _):
            meter.update(n - meter.n)

        if args.stub or not run.program(img):
            session = debug.open_session(args, img)
            raster = capture(session.m, args.frames, session.roms.get(0xD000), progress)
        else:
            run.runnable(img)
            devices = drives.chosen(img, args.drives, args.no_drive)
            raster = run.capture_frame(img, args.frames, progress, args.inputs, devices)
    frame = render(raster)
    pixels = [frame.pixel(x, y) for x, y in args.pixel]
    if args.png:
        write_png(args.png, 320, 200, PALETTE[frame.pixels].tobytes())
    return {
        "frame": raster.frame,
        "cycle": raster.start,
        "regions": list(frame.intervals()),
        "changes": list(raster.changes()),
        "pixels": pixels,
    }


def _writer(w):
    if not w:
        return "initial"
    kind = WRITERS[w["kind"]]
    source = f"${w['pc']:04X}" if kind in ("cpu", "cpu_port") else kind
    return f"{source} at cycle {w['cycle']}"


def _print(data):
    print(f"Frame {data['frame']} at cycle {data['cycle']}, {len(data['changes'])} register writes")
    for r in data["regions"]:
        print(
            f"lines {r['first_line']}-{r['last_line']} x={r['x']}..{r['x']+r['width']-1} "
            f"{r['role']} {r['device']} ${r['base']:04X} ({r['size']} bytes)"
        )
    for pixel in data["pixels"]:
        print(f"({pixel['x']},{pixel['y']}) colour {pixel['colour']}")
        for name, src in pixel["sources"].items():
            writer = _writer(src["writer"])
            print(
                f"  {name} {src['device']} ${src['address']:04X} "
                f"= ${src['value']:02X} from {writer}"
            )


def main(argv=None, prog="jennings-handler display"):
    """Render the last of N complete frames and identify pixel sources."""
    ap = argparse.ArgumentParser(prog=prog, description=main.__doc__)
    debug.image_options(ap)
    inputs.options(ap)
    drives.options(ap)
    ap.set_defaults(interval=None)
    ap.add_argument("--song", type=int, help="SID song, from 1")
    ap.add_argument("--stub", action="store_true", help="skip boot, blank character ROM")
    ap.add_argument("--frames", type=int, default=1)
    ap.add_argument("--png", metavar="FILE", help="write the 320x200 active window")
    ap.add_argument("--pixel", nargs=2, type=int, metavar=("X", "Y"), action="append", default=[])
    ap.add_argument("--json", action="store_true", help="include the register timeline")
    args = ap.parse_args(argv)
    try:
        data = report(args)
    except (ValueError, RuntimeError, OSError, dejennings.LoadError) as e:
        print(f"{prog}: error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data))
    else:
        _print(data)
    return 0
