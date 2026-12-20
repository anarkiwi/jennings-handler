"""Compare mapped play prefixes and synthetic witnesses against C64 execution."""

import argparse
from functools import partial
from pathlib import Path

from awhbitahl import facts, synth
from tqdm import tqdm

from jennings_handler import mapped, proof, run, sid_image, workers


def compare(img, song, calls):
    """Require exact agreement over the requested calls and every synthetic entry."""
    states, play = proof.starts(img, [song])
    image = states[0].memory
    got = workers.banked([image], play, calls)
    if got.certificates[0]["calls"] != calls:
        raise facts.Unproven("incorrect play prefix length")
    mapped.replay(img, image, play, got)
    result = synth.synth(
        states,
        play,
        (),
        got,
        machine=workers.machine(),
        verify=partial(mapped.verify, img, play),
        quiet=True,
    )
    banks = sorted(set().union(*got.banks.values()))
    return f"banks {banks}, {len(got.executed)} PCs, {len(result.runs)} witnesses"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tunes", type=Path, nargs="+")
    parser.add_argument("--song", type=int, action="append", default=[])
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument("--songlengths", type=Path)
    duration.add_argument("--calls", type=int)
    args = parser.parse_args()
    if args.calls is not None and args.calls < 1:
        parser.error("--calls must be positive")
    failed = False
    for path in tqdm(args.tunes, unit="tune"):
        img = sid_image(path.read_bytes())
        calls = (
            run.documented_calls(img, args.songlengths, args.song)
            if args.songlengths
            else dict.fromkeys(run.songs(img, args.song), args.calls)
        )
        for song, n in calls.items():
            try:
                if not n:
                    raise ValueError("no documented duration")
                result = compare(img, song, n)
            except (ValueError, RuntimeError) as exc:
                failed = True
                result = f"failed: {exc}"
            tqdm.write(f"{path.name} song {song} ({n} calls): {result}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
