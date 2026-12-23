"""Extract verified payloads and optionally retain an observed replay of every stage."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import dejennings
import pydexomizer

from .debug import _addr as addr
from . import tscrunch, boozers, debug, extract, identify, run


def _raw(args):
    raw = Path(args.image).read_bytes()
    doy = args.format == "doynamite"
    if args.format != "b2":
        if args.base is None:
            raise ValueError("this format needs --base for its output address")
        start = addr(args.base)
    else:
        start = int.from_bytes(raw[2:4], "little")
        raw = raw[4:]
    data = (
        tscrunch.decode(raw, start)
        if args.format == "tscrunch"
        else boozers.decode(raw, start, doy)
    )
    return (
        {
            "family": {"tscrunch": "TSCrunch", "b2": "ByteBoozer 2", "doynamite": "Doynamite"}[
                args.format
            ],
            "variant": "stream",
            "evidence": "explicit format and complete decode",
            "output_start": start,
            "output_length": len(data),
        },
        data,
    )


def unpack(args):
    if args.frames < 1 or not 0 <= args.proto < 64:
        raise ValueError("expected positive --frames and --proto in 0..63")
    if args.format:
        if args.all_stages:
            raise ValueError("raw streams have no executable stages")
        rows = [_raw(args)]
    else:
        img = debug.session_image(args, replay=args.all_stages)
        rows = list(identify.recover(img, args.proto))
    if not rows and not args.all_stages:
        raise ValueError("unknown packing format")
    stages = None
    if args.all_stages:
        stages = run.stages(img, args.frames, sys.stderr.isatty())
    root = args.output
    root.mkdir(parents=True)
    report = {
        "source": args.image,
        "sha256": hashlib.sha256(Path(args.image).read_bytes()).hexdigest(),
        "payloads": [],
    }
    if stages is not None:
        extract.write(root / "stages", img, stages)
        report["stages"] = "stages/manifest.json"
    for i, (hit, data) in enumerate(rows):
        path = root / f"payload{i}.prg"
        path.write_bytes(hit["output_start"].to_bytes(2, "little") + data)
        report["payloads"].append(
            dict(hit, file=path.name, sha256=hashlib.sha256(data).hexdigest())
        )
    (root / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    return report


def main(argv, prog):
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    debug.image_options(ap)
    ap.add_argument("--format", choices=("b2", "doynamite", "tscrunch"))
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--frames", type=int, default=1)
    ap.add_argument("--all-stages", action="store_true")
    ap.add_argument(
        "--proto", type=int, default=pydexomizer.PROTO_DEFAULT, help="Exomizer mem -P value"
    )
    args = ap.parse_intermixed_args(argv)
    try:
        report = unpack(args)
    except (dejennings.LoadError, debug.CommandError, OSError, ValueError, RuntimeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report) if args.json else args.output / "manifest.json")
    return 0
