"""Compare paced C64 SID writes against the PSID reference on local fixtures."""

import argparse
import sys
from itertools import zip_longest
from pathlib import Path
from time import perf_counter

from tqdm import tqdm
from pysidtracker.registers import is_sid_reg
from vagrant_moses.memmap import SID_BASE

from jennings_handler import psid, run
from jennings_handler.load import load_bytes


def compare(img, song, frames):
    """Compare all calls, including init, independent of the clocks of the two machines."""
    start = perf_counter()
    ref = psid.trace_psid(img.sid, frames, song=song - 1, detail=True)
    split = perf_counter()
    rows = run.sid_writes(img, frames, song, detail=True, include_init=True)
    end = perf_counter()
    for frame, (left, right) in enumerate(zip(ref, rows, strict=True)):
        expected = ((r, v, pc, -1 if addr is None else addr) for r, addr, pc, v, _ in left)
        actual = (row[1:] for row in right if is_sid_reg(SID_BASE + row[1]))
        for index, (a, b) in enumerate(zip_longest(expected, actual), 1):
            if a != b:
                return f"frame {frame} write {index}: reference {a} paced {b}", False
    return (
        f"{sum(map(len, ref))} writes, reference {split-start:.3f}s paced {end-split:.3f}s",
        True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tunes", nargs="+", type=Path)
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument("--songlengths", type=Path)
    duration.add_argument("--frames", type=int)
    parser.add_argument("--song", type=int, action="append", default=[])
    args = parser.parse_args()
    failed = False
    for path in tqdm(args.tunes, unit="tune"):
        img = load_bytes(path.read_bytes())
        calls = (
            run.documented_calls(img, args.songlengths, args.song)
            if args.songlengths
            else dict.fromkeys(run.songs(img, args.song), args.frames)
        )
        for song, count in calls.items():
            if not count:
                raise ValueError(f"{path.name} song {song} has no documented length")
            result, matched = compare(img, song, count)
            tqdm.write(f"{path.name} song {song} ({count} calls): {result}")
            failed |= not matched
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
