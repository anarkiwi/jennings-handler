"""Time both reducers against a shared corpus and compare replayed results."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

from tqdm import tqdm


def _run(argv, log, timeout):
    with log.open("w", encoding="utf8") as stream:
        subprocess.run(argv, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=timeout)


def trial(name, cmd, source, args):
    directory = args.output / name
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / source.name
    report = dest.with_suffix(".json")
    start = time.perf_counter()
    _run(
        [*cmd, str(source), str(dest), "--calls", str(args.calls), "--test", "true"],
        dest.with_suffix(".log"),
        args.timeout,
    )
    elapsed = time.perf_counter() - start
    replay = directory / ("replay-" + source.name)
    _run(
        [*cmd, str(source), str(replay), "--replay", str(report)],
        dest.with_suffix(".replay.log"),
        args.timeout,
    )
    if dest.read_bytes() != replay.read_bytes():
        raise ValueError(f"{dest}: replay mismatch")
    cost = json.loads(report.read_text(encoding="utf8"))["after"]
    if isinstance(cost, dict):
        cost = [cost[k] for k in ("metric", "calls", "touched", "weight", "size")]
    result = {
        "cost": cost,
        "seconds": elapsed,
        "calls": args.calls,
        "input": sha256(source.read_bytes()).hexdigest(),
    }
    dest.with_suffix(".timing.json").write_text(json.dumps(result), encoding="utf8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("tunes", nargs="+", type=Path)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--calls", type=int, default=2000)
    parser.add_argument("--only", choices=("reference", "app"))
    args = parser.parse_args()
    if len({source.stem for source in args.tunes}) != len(args.tunes):
        parser.error("use distinct tune names")
    commands = {
        "reference": [args.python, str(args.reference)],
        "app": [sys.executable, "-m", "jennings_handler", "reduce"],
    }
    failed = False
    for source in tqdm(args.tunes, unit="tune"):
        results = {}
        for name, cmd in commands.items():
            if args.only in (None, name):
                results[name] = trial(name, cmd, source, args)
            else:
                path = (args.output / name / source.name).with_suffix(".timing.json")
                if path.exists():
                    cached = json.loads(path.read_text(encoding="utf8"))
                    if (args.calls, sha256(source.read_bytes()).hexdigest()) != (
                        cached["calls"],
                        cached["input"],
                    ):
                        raise ValueError(f"{source}: stale comparison data")
                    results[name] = cached
        print(source.name, json.dumps(results), flush=True)
        if len(results) == 2:
            failed |= results["app"]["cost"] > results["reference"]["cost"]
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
