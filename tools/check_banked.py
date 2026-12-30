"""Compare mapped play prefixes and synthetic witnesses against C64 execution."""

import argparse
import hashlib
import json
from functools import partial
from pathlib import Path

from deity_informant_evidence import facts, synth
from tqdm import tqdm

from jennings_handler import mapped, proof, run, sid_image, workers


def compare(img, song, calls, *, witnesses=None):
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
    if witnesses is not None:
        witnesses.extend(
            sorted(
                f"{r.side[0]:04X}-{r.side[1]:04X} {hashlib.sha256(r.state).hexdigest()}"
                for r in result.runs
            )
        )
    banks = sorted(set().union(*got.banks.values()))
    return f"banks {banks}, {len(got.executed)} PCs, {len(result.runs)} witnesses"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tunes", type=Path, nargs="+")
    parser.add_argument("--song", type=int, action="append", default=[])
    duration = parser.add_mutually_exclusive_group(required=True)
    duration.add_argument("--songlengths", type=Path)
    duration.add_argument("--calls", type=int)
    parser.add_argument(
        "--save-witnesses", type=Path, help="write verified sides and entry digests"
    )
    parser.add_argument(
        "--require-witnesses", type=Path, help="fail if any saved witness is missing"
    )
    args = parser.parse_args(argv)
    if args.calls is not None and args.calls < 1:
        parser.error("--calls must be positive")
    prior = (
        json.loads(args.require_witnesses.read_text(encoding="utf8"))
        if args.require_witnesses
        else {}
    )
    observed = {}
    failed = False
    for path in tqdm(args.tunes, unit="tune"):
        raw = path.read_bytes()
        img = sid_image(raw)
        digest = hashlib.sha256(raw).hexdigest()
        calls = (
            run.documented_calls(img, args.songlengths, args.song)
            if args.songlengths
            else dict.fromkeys(run.songs(img, args.song), args.calls)
        )
        for song, n in calls.items():
            try:
                if not n:
                    raise ValueError("no documented duration")
                key = f"{digest}:{song}:{n}"
                observed[key] = []
                result = compare(img, song, n, witnesses=observed[key])
                missing = set(prior.pop(key, ())) - set(observed[key])
                if missing:
                    raise facts.Unproven(f"missing witnesses {sorted(missing)}")
            except (ValueError, RuntimeError) as exc:
                failed = True
                result = f"failed: {exc}"
            tqdm.write(f"{path.name} song {song} ({n} calls): {result}")
    if prior:
        tqdm.write(f"missing cases {sorted(prior)}")
        failed = True
    if args.save_witnesses and not failed:
        args.save_witnesses.write_text(
            json.dumps(observed, sort_keys=True, indent=2) + "\n", encoding="utf8"
        )
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
