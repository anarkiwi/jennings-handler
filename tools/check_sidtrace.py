"""Compare paced C64 SID writes against the PSID reference on local fixtures."""

import argparse
import sys
from itertools import zip_longest
from pathlib import Path
from time import perf_counter

from tqdm import tqdm

from jennings_handler import psid, run
from jennings_handler.load import load_bytes


def compare(data, frames):
    """Compare all calls, including init, independent of the clocks of the two machines."""
    song = psid.default_song(data)
    start = perf_counter()
    ref = psid.trace_psid(data, frames, song=song, detail=True)
    split = perf_counter()
    rows = run.sid_writes(load_bytes(data), frames, song + 1, detail=True, include_init=True)
    end = perf_counter()
    for frame, (left, right) in enumerate(zip(ref, rows, strict=True)):
        expected = ((r, v, pc, -1 if addr is None else addr) for r, addr, pc, v, _ in left)
        actual = (row[1:] for row in right)
        for index, (a, b) in enumerate(zip_longest(expected, actual), 1):
            if a != b:
                return f"frame {frame} write {index}: reference {a} paced {b}", False
    return (
        f"{sum(map(len, rows))} writes, reference {split-start:.3f}s paced {end-split:.3f}s",
        True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tunes", nargs="+", type=Path)
    parser.add_argument("--frames", type=int, default=300)
    args = parser.parse_args()
    failed = False
    for path in tqdm(args.tunes, unit="tune"):
        result, matched = compare(path.read_bytes(), args.frames)
        tqdm.write(f"{path.name}: {result}")
        failed |= not matched
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
