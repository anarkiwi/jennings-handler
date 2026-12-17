"""Load a seeded sample of HVSC's ``.sid`` files with jennings-handler and check each one's
round trips: pypsid rewrites the file byte for byte, and dejennings' ACME source of its
recursive descent and of its linear sweep reassembles to the loaded bytes.

``hvsc_sample.py [--hvsc ROOT] [-n N] [--seed S] [-j J] [--out DIR]``; one JSON line per tune
goes to ``DIR/seedS-nN.jsonl`` and a count of each outcome to stdout."""

import os

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

# pylint: disable=wrong-import-position
import argparse
import json
import multiprocessing
import random
import time
from collections import Counter
from pathlib import Path

import dejennings
from pypsid import SidFile, SidFormatError
from tqdm import tqdm

import jennings_handler


def check(path):
    """The record of one tune."""
    rec = {"path": str(path)}
    data = Path(path).read_bytes()
    try:
        rec["sid"] = "ok" if SidFile.parse(data).to_bytes() == data else "differs"
    except SidFormatError as e:
        rec["sid"] = str(e)
    try:
        img = jennings_handler.load(path)
    except dejennings.LoadError as e:
        rec["load"] = str(e)
        return rec
    rec["load"] = "ok"
    for how, fn in (("descend", dejennings.descend), ("linear", dejennings.linear)):
        t = time.perf_counter()
        try:
            lst = fn(img)
            dejennings.roundtrip(lst)
            rec[how] = "ok"
            rec[how + "_insns"] = len(lst.insns)
        except Exception as e:  # pylint: disable=broad-exception-caught
            rec[how] = "%s: %s" % (type(e).__name__, e)
        rec[how + "_s"] = round(time.perf_counter() - t, 3)
    return rec


def sample(root, n, seed):
    """``n`` ``.sid`` paths under ``root``, drawn by ``seed``."""
    paths = sorted(Path(root).rglob("*.sid"))
    return sorted(random.Random(seed).sample(paths, min(n, len(paths))))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hvsc", default="/scratch/datasets/hvsc/C64Music")
    ap.add_argument("-n", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--out", default="out/hvsc")
    args = ap.parse_args(argv)
    paths = sample(args.hvsc, args.n, args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with (
        open(out / ("seed%d-n%d.jsonl" % (args.seed, args.n)), "w", encoding="utf-8") as f,
        multiprocessing.Pool(args.j, maxtasksperchild=20) as pool,
    ):
        for rec in tqdm(pool.imap_unordered(check, paths), total=len(paths), unit="tune"):
            f.write(json.dumps(rec) + "\n")
            f.flush()
            for k in ("sid", "load", "descend", "linear"):
                if k in rec:
                    counts[k, rec[k] == "ok"] += 1
    for k in ("sid", "load", "descend", "linear"):
        print("%-8s %d ok, %d failed" % (k, counts[k, True], counts[k, False]))
    return 0 if not any(bad for (_, ok), bad in counts.items() if not ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
