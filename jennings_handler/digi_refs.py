"""Regenerate SID sample playback evidence from HVSC files."""

import argparse
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.request import urlopen

from pypsid import SidFile
from tqdm import tqdm

from . import cli, digi, options, run
from .load import load_run

PLAYERS = {
    "mahoney_8bit": "MUSICIANS/M/Mahoney/Smold.sid",
    "d418_4bit": "MUSICIANS/M/MC/Nemesis_the_Warlock.sid",
    "galway": "MUSICIANS/A/Alfatech/Galway-tune.sid",
    "frodigi": "MUSICIANS/K/Khugiani_Naveed/FRODIGI.sid",
    "oversample": "DEMOS/0-9/3_Oversample.sid",
}


def fetch(player, root, force=False):
    """Fetch a named public fixture into a local cache."""
    rel = PLAYERS[player]
    dest = root / rel
    if force or not dest.exists():
        mirror = os.getenv("HVSC_MIRROR", "https://hvsc.brona.dk/HVSC/C64Music")
        if not mirror.startswith("https://"):
            raise ValueError("HVSC_MIRROR requires HTTPS")
        with urlopen(f"{mirror.rstrip('/')}/{rel}", timeout=60) as stream:
            data = stream.read()
        SidFile.parse(data)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return dest


def trace_sid(path, frames=600):
    """List every write count and the final register state per observed call."""
    img = load_run(path)
    groups = run.sid_writes(img, frames, song=img.header["start"])
    state = bytearray(25)
    lines = ["# call writes $D400-$D418"]
    counts = {}
    for i, group in enumerate(groups):
        for _, reg, value in group:
            if reg < len(state):
                state[reg] = value
            counts[reg] = counts.get(reg, 0) + 1
        lines.append(f"{i} {len(group)} {state.hex()}")
    lines.append(f"# total SID writes: {sum(counts.values())}  ($D418 writes: {counts.get(24,0)})")
    lines.extend(f"#   ${0xD400+k:04X}: {v}" for k, v in sorted(counts.items()))
    return "\n".join(lines) + "\n"


def translate(tune, entries, dest):
    from deity_informant import cgen  # pylint: disable=import-outside-toplevel

    image = bytearray(65536)
    start = tune.load_address
    stop = start + len(tune.image)
    image[start:stop] = tune.image
    code, header, info = cgen.translate(
        image,
        list(entries.items()),
        [(0xD000, 0xE000)],
        translation=cgen.Translation(loaded=(start, stop)),
        output=cgen.Output(header="decompile.h"),
    )
    (dest / "decompile.c").write_text(code, encoding="utf8")
    (dest / "decompile.h").write_text(header, encoding="utf8")
    return len(info["traps"])


def generate(source, dest, frames, emit_c):
    """Create fresh artifacts without redistributing the source tune."""
    img = load_run(source)
    dest.mkdir(parents=True, exist_ok=False)
    entries = dict(img.entries)
    meta = {"sha256": hashlib.sha256(img.sid).hexdigest(), "header": img.header}
    (dest / "symbols.json").write_text(json.dumps(entries, indent=2), encoding="utf8")
    with (dest / "disasm.asm").open("w", encoding="utf8") as stream, redirect_stdout(stream):
        if cli.main(["dis", str(source)]):
            raise ValueError(f"cannot disassemble {source}")
    (dest / "siddump.txt").write_text(trace_sid(source, frames), encoding="ascii")
    report = digi.analyze(
        SimpleNamespace(
            image=source,
            song=None,
            frames=frames,
            writes=dest / "writes.csv",
            trace=dest / "trace.csv.zst",
            samples=dest / "samples.csv",
            wav=dest / "playback.wav",
            svg=dest / "density.svg",
        )
    )
    (dest / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    if emit_c:
        meta["traps"] = translate(SidFile.parse(img.sid), entries, dest)
    (dest / "meta.txt").write_text(json.dumps(meta, indent=2), encoding="utf8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hvsc", type=Path, default=os.getenv("HVSC_ROOT"))
    parser.add_argument("--output", type=Path, default=Path("build/digi"))
    parser.add_argument("--player", choices=PLAYERS)
    options.frames_option(parser, 600)
    parser.add_argument("--c", action="store_true", help="also translate entry points to C")
    args = parser.parse_args(argv)
    players = [args.player] if args.player else PLAYERS
    for name in tqdm(players, unit="tune"):
        source = (
            args.hvsc / PLAYERS[name]
            if args.hvsc
            else fetch(name, Path(os.getenv("SIDCACHE", "build/sidcache")))
        )
        dest = args.output / name
        generate(source, dest, args.frames, args.c)
        (dest / "SOURCE.txt").write_text(PLAYERS[name] + "\n", encoding="utf8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
