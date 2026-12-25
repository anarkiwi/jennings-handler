"""Tape directory, REU banks and monitor history comparisons."""

import argparse
import sys
from pathlib import Path

import dejennings
import numpy as np
from dejennings.linear import sweep
from nuvie import reu as nuvie
from tqdm import tqdm
from vagrant_moses import media, tape
from vice_driver.history import HISTORY_DTYPE

from . import buslog


def cassette(args):
    raw = args.image.read_bytes()
    if args.action == "analyse":
        info = tape.parse_tap(raw)
        pulses = tape.full_waves(info)
        print(
            f"TAP v{info.version} platform={info.platform} video={info.video} waves={len(pulses)}"
        )
        widths, counts = np.unique(pulses, return_counts=True)
        for i in counts.argsort()[::-1][:10]:
            print(f"{widths[i]} cycles x {counts[i]}")
    entries = media.read_tap(raw)
    if args.action == "extract":
        args.out.mkdir(parents=True, exist_ok=False)
    for i, item in enumerate(tqdm(entries, unit="block", disable=not sys.stderr.isatty()), 1):
        if item.error:
            print(f"{i}: {item.error}")
            continue
        addr = int.from_bytes(item.data[:2], "little")
        detail = f" ({item.family} pulses [{item.start},{item.end}))" if item.family else ""
        print(f"{i}: ${addr:04X} {len(item.data)-2} {item.name}{detail}")
        if args.action == "extract":
            (args.out / f"{i:04}.prg").write_bytes(item.data)


def reu_spaces(path, selections):
    """Read only requested REU banks, grouping entry points by bank."""
    size = 1 << 16
    spaces = {}
    with open(path, "rb") as source:
        length = source.seek(0, 2)
        if length % size or not 0 < length <= 256 * size:
            raise dejennings.LoadError("expected 1 to 256 complete REU banks")
        for selection in selections:
            number, sep, address = selection.partition(":")
            try:
                bank = int(number, 16)
                entry = int(address, 16) if sep else None
            except ValueError as exc:
                raise dejennings.LoadError(f"invalid REU bank or entry: {selection}") from exc
            if not 0 <= bank < length // size or entry is not None and not 0 <= entry < size:
                raise dejennings.LoadError(f"outside REU dump: {selection}")
            key = f"reu{bank:02X}"
            if key not in spaces:
                image = dejennings.Image(segments=[(0, size)])
                source.seek(bank * size)
                if source.readinto(image.mem) != size:
                    raise dejennings.LoadError("truncated REU bank")
                spaces[key] = image, None
            if entry is not None:
                spaces[key][0].entry(entry, "entry")
    return spaces


def reu_command(d, args):
    chip = d.s.m.reu
    if chip is None:
        raise ValueError("no REU attached")
    ram = memoryview(chip.ram)
    match args:
        case []:
            d.say(f"REU {len(ram)//1024} KiB")
            if (
                len(ram) == nuvie.REU_SIZE
                and ram[nuvie.AUX_OFFSET : nuvie.AUX_OFFSET + nuvie.AUX_SIZE] == nuvie.SIGNATURE
            ):
                movie = nuvie.Nuvie(ram)
                d.say(f"NUVIE {movie.count_frames()} frames, music {movie.control.has_music}")
        case ["dma", frames]:
            buslog.dma(d.s, int(frames), d.say)
        case ["save", path]:
            with open(path, "xb") as dest:
                dest.write(ram)
        case ["mem" | "dis" as op, bank, lo, hi]:
            offset = int(bank, 16) << 16
            start, end = int(lo, 16), int(hi, 16)
            if not (0 <= offset < len(ram) and 0 <= start <= end <= 0xFFFF):
                raise ValueError("outside REU bank")
            data = np.frombuffer(ram, np.uint8, 65536, offset)
            if op == "mem":
                d.say(data[start : end + 1].tobytes().hex(" "))
            else:
                for pc in sweep(data, start, end + 1):
                    d.say(f"{bank}:${pc:04X} {dejennings.insn_text(data,pc)[1]}")
        case _:
            raise ValueError("reu [dma FRAMES | save PATH | mem|dis BANK START END]")


def compare(args):
    left, right = (np.load(p, mmap_mode="r", allow_pickle=False) for p in args.files)
    for rows in (left, right):
        if not isinstance(rows, np.ndarray) or rows.dtype != HISTORY_DTYPE or rows.ndim != 1:
            raise ValueError("expected vice-driver CPU history")
    n = min(len(left), len(right))
    fields = [f for f in HISTORY_DTYPE.names if f != "clock" or args.clock]
    for start in tqdm(range(0, n, 65536), unit="chunk", disable=not sys.stderr.isatty()):
        span = slice(start, min(n, start + 65536))
        different = left[span][fields] != right[span][fields]
        if different.any():
            i = start + int(different.argmax())
            print(f"instruction {i}: {left[i]} != {right[i]}")
            return 1
    if len(left) != len(right):
        print(f"instruction {n}: lengths {len(left)} != {len(right)}")
        return 1
    print(f"{n} instructions match")
    return 0


def _run(fn, args, prog):
    try:
        return fn(args) or 0
    except (ValueError, OSError, EOFError, media.MediaError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2


def history_main(argv, prog):
    """``history-diff``: compare two exported CPU histories, or bus write logs."""
    parser = argparse.ArgumentParser(prog=prog, description=history_main.__doc__)
    parser.add_argument("files", nargs=2, metavar="TRACE")
    parser.add_argument("--clock", action="store_true", help="include absolute cycle numbers")
    parser.add_argument("--bus", action="store_true", help="compare RBT1 bus writes")
    args = parser.parse_args(argv)
    return _run(buslog.compare if args.bus else compare, args, prog)


def tape_main(argv, prog):
    """``tape``: list, analyse or extract a tape image's files."""
    parser = argparse.ArgumentParser(prog=prog, description=tape_main.__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "analyse", "extract"):
        command = sub.add_parser(name)
        command.add_argument("image", type=Path)
        if name == "extract":
            command.add_argument("--out", type=Path, required=True)
    return _run(cassette, parser.parse_args(argv), prog)
