"""Replay a semantic corpus and emit JSON lines with claim checks and round-trip timings."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import dejennings
from fixturecache import Cache, Entry
from tqdm import tqdm

from jennings_handler import temporal
from jennings_handler.load import load_bytes, load_run


def _matches(expected, patterns):
    if not isinstance(expected, dict) or "kind" not in expected:
        raise ValueError("each expected or forbidden pattern needs a kind")
    return any(all(k in row and row[k] == v for k, v in expected.items()) for row in patterns)


def check(root, case, cache):
    """Verify one manifest entry against independently supplied observations."""
    path = root / case["path"]
    cached = not path.is_file() and "sources" in case
    if cached:
        path = cache.resolve(Entry(case["sha256"], path.name, case["sources"]))
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if case.get("sha256", digest) != digest:
        raise ValueError("input digest mismatch")
    frames = case["frames"]
    if not isinstance(frames, int) or frames < 1:
        raise ValueError("frames must be positive")
    img = load_bytes(content, name=case["path"], tapes=False) if cached else load_run(str(path))
    if "entry" in case:
        img.entry(int(case["entry"], 16), "entry")
    start = perf_counter()
    listing = dejennings.descend(img)
    dejennings.roundtrip(listing)
    assembled = perf_counter()
    report = temporal.query_run(
        img, "describe", (None, None, None), frames, (), (), None, [case.get("song", 1)], False
    )
    elapsed = perf_counter() - assembled
    patterns = [
        {**p, "entry": r["entry"], "generation": r["generation"], "body": r["body"]}
        for r in report["routines"]
        for p in r["patterns"]
    ]
    missing = [p for p in case["expect"] if not _matches(p, patterns)]
    unexpected = [p for p in case.get("reject", []) if _matches(p, patterns)]
    instructions = sum(r["instructions"] for r in report["routines"])
    return {
        "path": case["path"],
        "sha256": digest,
        "frames": frames,
        "instructions": instructions,
        "roundtrip_seconds": assembled - start,
        "analysis_seconds": elapsed,
        "instructions_per_second": instructions / elapsed if elapsed else None,
        "missing": missing,
        "unexpected": unexpected,
        "ok": not (missing or unexpected),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/semantic-cache"))
    parser.add_argument(
        "--fetch", action="store_true", help="download digest-pinned missing inputs"
    )
    args = parser.parse_args(argv)
    path = args.manifest
    cache = Cache(args.cache, offline=not args.fetch)
    cases = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(cases, list) or not cases:
        parser.error("expected a nonempty array of cases")
    failed = False
    for case in tqdm(cases, unit="image"):
        try:
            report = check(path.parent, case, cache)
        except (
            ValueError,
            RuntimeError,
            KeyError,
            TypeError,
            OSError,
            dejennings.LoadError,
            dejennings.RoundTripError,
        ) as exc:
            report = {
                "path": case.get("path") if isinstance(case, dict) else None,
                "ok": False,
                "error": str(exc),
            }
        print(json.dumps(report), flush=True)
        failed |= not report["ok"]
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
