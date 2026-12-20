"""Resumable GCR disk surveys and reports over vagrant-moses corpus tables."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
from vagrant_moses.images import corpus, corpus_stats

from . import workers


def parser(prog):
    ap = argparse.ArgumentParser(prog=prog, description=__doc__)
    ap.add_argument("root", type=Path, nargs="?", help="image tree (omit to report saved parts)")
    ap.add_argument("--out", type=Path, default=Path("survey"), help="survey directory")
    ap.add_argument("--workers", type=workers.count, default="auto")
    ap.add_argument("--limit", type=int, help="maximum new images to measure")
    return ap


def image_pairs(data):
    """Paired track agreement grouped by source image."""
    keys = data.get("image_key", [])
    tracks = data["tracks"]
    paired = np.isfinite(tracks["pair_agree"])
    owners = tracks["image"][paired]
    counts = np.bincount(owners, minlength=len(keys))
    totals = np.bincount(owners, tracks["pair_agree"][paired], minlength=len(keys))
    return [
        {
            "image": str(keys[i]),
            "reference": str(other),
            "tracks": int(counts[i]),
            "mean_agreement": float(totals[i] / counts[i]) if counts[i] else None,
        }
        for i, other in enumerate(data.get("image_pair", []))
        if other
    ]


def survey(args):
    if args.limit is not None and args.limit < 0:
        raise ValueError("limit must be non-negative")
    out = args.out
    count = 0
    if args.root is not None:
        if not args.root.is_dir():
            raise ValueError(f"no corpus directory {args.root}")
        count = corpus.scan(args.root, out, args.workers, args.limit, progress=sys.stderr.isatty())
    if not out.is_dir():
        raise ValueError(f"no survey directory {out}")
    data = corpus.load_survey(out)
    report = corpus_stats.summarise(data)
    report["image_pairs"] = image_pairs(data)
    path = out / "summary.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    result = {
        "surveyed": count,
        "summary": str(path),
        "images": report["images"],
        "pairs": report.get("pairs"),
    }
    return [json.dumps(result)]


COMMAND = ("survey a tree of disk images and compare paired tracks", parser, survey)
