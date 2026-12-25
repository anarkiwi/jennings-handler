"""``jennings-handler tracks``: the track map of a GCR disk image (D64, D71, G64, NIB, P64, or
a flux dump: SCP, KryoFlux) or a 1581 MFM one (D81, IMD), one row per track from vagrant-moses
``images.diskmap.disk_map``: its kind against clean DOS, sectors and errors, density or mode,
syncs, and the regions that differ from a DOS-formatted track."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import json
import sys

import numpy as np
from vagrant_moses.images import disks, gcr, mfmcap
from vagrant_moses.images import image as captures
from vagrant_moses.images.diskmap import KIND_CLASS, Cls, Kind, Stability, disk_map
from vagrant_moses.images.g64 import SIDE1
from vagrant_moses.images.sector import SectorError

from .options import CommandError
from .load import KRYOFLUX, disk_images

__all__ = ["COMMAND", "STANDARD", "disk_image", "map_lines", "parser", "rows", "tracks"]

#: The kind of a track that does not differ from clean DOS.
STANDARD = "standard"
#: The kind of a halftrack or track past DOS's that holds nothing.
EMPTY = "empty"
#: Whole tracks DOS formats on one side.
DOS_TRACKS = 42
#: A 1581 track map's sector errors and layout anomalies (``images.diskmap`` MFM rows).
MFM_ERRORS = ("bad_id", "bad_data", "rnf")
MFM_LAYOUT = ("missing", "extra", "deleted", "odd_size", "odd_gap", "interleave")
#: The ``SectorError`` codes, OK left out.
ERRORS = {e.value: e for e in SectorError if e != SectorError.OK}


def disk_image(kind, source, name, progress=False):
    """The vagrant-moses disk image ``disk_map`` maps (``images.image.DiskImage``, captures by
    track key, or an ``images.mfmcap.MfmDisk`` for a D81 or IMD) of a disk image of ``kind``
    (:func:`jennings_handler.load.disk_images`).

    Raises:
      CommandError: a disk image the library cannot read.
    """
    try:
        if kind == KRYOFLUX:
            return captures.from_kryoflux(disks.parse(source, kind)[1], progress=progress)
        return captures.loads(source, name, progress=progress)
    except ValueError as e:
        raise CommandError("%s: %s" % (name, e)) from e


def _expected(key):
    """DOS's sector count of the whole track ``key`` on side 0 or 1, else None."""
    half = key & ~SIDE1
    track = half // 2
    if half % 2 or not 1 <= track <= DOS_TRACKS:
        return None
    return gcr.sectors_per_track(track)


def _errors(counts):
    """``{DOS error: count}`` of a survey row's per-``SectorError`` counts, OK left out."""
    return {ERRORS[c].dos_code: int(n) for c, n in enumerate(counts) if n and c in ERRORS}


def _kind(regs, errors):
    """The kind of a track from its regions and sector errors."""
    kinds = set(regs["kind"].tolist())
    cls = KIND_CLASS[regs["kind"]]
    if Kind.EMPTY in kinds:
        return EMPTY
    if Kind.KILLER in kinds:
        return "killer"
    if kinds & {Kind.UNFORMATTED, Kind.NO_SYNC}:
        return "unformatted"
    if (cls >= Cls.WEAK).any() or (regs["stability"] == Stability.UNSTABLE).any():
        return "weak"
    if (cls > Cls.STANDARD).any() or errors:
        return "non-standard"
    return STANDARD


def _region(r):
    return {
        "kind": Kind(r["kind"]).name,
        "class": Cls(r["cls"]).name.lower(),
        "rev": int(r["rev"]),
        "start": int(r["start_bit"]),
        "end": int(r["end_bit"]),
        "detail": int(r["detail"]),
        "stability": Stability(r["stability"]).name.lower(),
    }


def _odd(dmap, key):
    """The regions of track ``key``, those of them that differ from clean DOS, and their
    ``{class: count}``."""
    regs = dmap.regions[dmap.regions["track"] == key]
    odd = regs[KIND_CLASS[regs["kind"]] > Cls.STANDARD]
    counts = np.bincount(odd["cls"], minlength=len(Cls))
    return regs, odd, {Cls(c).name.lower(): int(n) for c, n in enumerate(counts) if n}


def rows(dmap):
    """One dict per track of the ``DiskMap`` ``dmap``: its name (``.5`` a halftrack), side,
    kind (:data:`STANDARD`, killer, unformatted, weak, non-standard or :data:`EMPTY`), bits,
    zones, sectors, ``{DOS error: count}``, syncs, ``{class: count}`` of its anomalies and
    the regions that differ from clean DOS; a 1581 disk's by :func:`mfm_rows`."""
    if "cylinder" in dmap.tracks.dtype.names:
        return mfm_rows(dmap)
    out = []
    for key, t in zip(dmap.keys.tolist(), dmap.tracks):
        regs, odd, anomalies = _odd(dmap, key)
        errors = _errors(t["errors"])
        out.append(
            {
                "track": captures.track_name(key),
                "side": int(bool(key & SIDE1)),
                "kind": _kind(regs, errors),
                "bits": int(t["rev_len"]),
                "zone": int(t["zone"]),
                "std_zone": int(t["std_zone"]),
                "sectors": int(t["n_sect"]),
                "expected": _expected(key),
                "errors": errors,
                "syncs": int(t["n_sync"]),
                "sync_max": int(t["sync_max"]),
                "anomalies": anomalies,
                "regions": [_region(r) for r in odd],
            }
        )
    return out


def _mfm_kind(t, regs):
    if t["standard"]:
        return STANDARD
    if Kind.UNFORMATTED in set(regs["kind"].tolist()):
        return "unformatted"
    if t["weak"] or (regs["stability"] == Stability.UNSTABLE).any():
        return "weak"
    return "non-standard"


def mfm_rows(dmap):
    """One dict per cylinder and head of a 1581 disk's ``DiskMap``: the cylinder as its name
    and the physical head as its side (both from 0), kind (as :func:`rows`), bits, IMD mode,
    readable sectors of those expected, ``{error: count}`` of bad IDs, bad data and records
    not found, the layout's anomalies and the regions that differ from clean DOS."""
    out = []
    for key, t in zip(dmap.keys.tolist(), dmap.tracks):
        regs, odd, anomalies = _odd(dmap, key)
        errors = {k: int(t[k]) for k in MFM_ERRORS if t[k]}
        out.append(
            {
                "track": str(int(t["cylinder"])),
                "side": int(t["head"]),
                "kind": _mfm_kind(t, regs),
                "bits": int(t["rev_len"]),
                "mode": int(t["mode"]),
                "sectors": int(t["ok"]),
                "expected": int(t["expected"]),
                "errors": errors,
                "layout": {k: int(t[k]) for k in MFM_LAYOUT if t[k]},
                "anomalies": anomalies,
                "regions": [_region(r) for r in odd],
            }
        )
    return out


def _records(data):
    return [dict(zip(data.dtype.names, values)) for values in data.tolist()]


def _details(image, dmap):
    got = rows(dmap)
    for row, count in zip(got, dmap.revs):
        row["revolutions"] = int(count)
        if count < 2:
            continue
        if "mode" in row:
            key = int(row["track"]), row["side"]
            agreement, weak = mfmcap.compare_revolutions(image.tracks[key])
            row["disagreements"] = _records(agreement[~agreement["stable"]])
            row["weak_bytes"] = _records(weak)
            if row["disagreements"]:
                row["kind"] = "weak"
        else:
            for region in row["regions"]:
                if region["kind"] == "DISAGREE":
                    region["byte_start"] = region["start"] // 8
                    region["byte_end"] = (region["end"] + 7) // 8
    return got


def _differences(row):
    for rec in row.get("disagreements", ()):
        yield (
            "       C{c} H{h} R{r} copy {copy}: {variants} variants, {ok}/{reads} OK".format(**rec)
        )
    for weak in row.get("weak_bytes", ()):
        yield "       C{c} H{h} R{r} copy {copy} rev {rev} payload bytes [{start},{end})".format(
            **weak
        )
    for region in row["regions"]:
        if "byte_start" in region:
            yield "       rev {rev} reference bytes [{byte_start},{byte_end})".format(**region)


def _name(row):
    return ("%s/%d" % (row["track"], row["side"])) if row["side"] else row["track"]


def _spans(got, kind):
    """``FIRST-LAST`` names of each run of consecutive rows of ``kind``, comma-separated; empty
    rows do not break a run of another kind."""
    got = [r for r in got if kind == EMPTY or r["kind"] != EMPTY]
    out = []
    for k, row in enumerate(got):
        if row["kind"] != kind:
            continue
        if out and got[k - 1]["kind"] == kind:
            out[-1] = (out[-1][0], _name(row))
        else:
            out.append((_name(row), _name(row)))
    return ", ".join(a if a == b else "%s-%s" % (a, b) for a, b in out)


def _regions(row):
    """One line per region kind of a track: its first span, count and stabilities."""
    seen = {}
    for r in row["regions"]:
        seen.setdefault(r["kind"], []).append(r)
    out = []
    for kind, regs in seen.items():
        first = regs[0]
        whole = first["start"] == 0 and first["end"] >= row["bits"]
        where = "whole track" if whole else "bits %d-%d" % (first["start"], first["end"])
        more = " (%d regions)" % len(regs) if len(regs) > 1 else ""
        how = "/".join(sorted({r["stability"] for r in regs}))
        out.append("       %-14s %s%s, %s" % (kind, where, more, how))
    return out


ROW = "%-6s %-12s %-5s %-8s %-5s %-14s %s"
MFM_ROW = "%-6s %-12s %-5s %-8s %-20s %s"


def map_lines(name, got, every=False):
    """Text lines of the track map ``got`` (:func:`rows`) of the disk image ``name``: the
    standard and empty tracks summarised, then a row and its regions per other track (per
    track with ``every``)."""
    head_line = "%s: %d tracks" % (name, len(got))
    for kind in (STANDARD, EMPTY):
        count = sum(r["kind"] == kind for r in got)
        if count or kind == STANDARD:
            head_line += ", %d %s" % (count, kind) + (" (%s)" % _spans(got, kind) if count else "")
    shown = [r for r in got if every or r["kind"] not in (STANDARD, EMPTY)]
    if not shown:
        return [head_line]
    mfm = "mode" in shown[0]
    head = ("MODE", "SECTORS", "ERRORS") if mfm else ("ZONE", "SECTORS", "SYNCS", "ERRORS")
    out = [head_line, (MFM_ROW if mfm else ROW) % ("TRACK", "KIND", *head, "ANOMALIES")]
    for r in shown:
        sectors = "%d/%s" % (r["sectors"], "-" if r["expected"] is None else r["expected"])
        odd = ", ".join("%s %d" % a for a in r["anomalies"].items()) or "-"
        if mfm:
            errors = " ".join("%s:%d" % e for e in r["errors"].items()) or "-"
            out.append(MFM_ROW % (_name(r), r["kind"], r["mode"], sectors, errors, odd))
        else:
            zone = str(r["zone"]) + ("" if r["zone"] == r["std_zone"] else "!")
            errors = " ".join("%d:%d" % e for e in sorted(r["errors"].items())) or "-"
            out.append(ROW % (_name(r), r["kind"], zone, sectors, r["syncs"], errors, odd))
        out += _regions(r)
        out.extend(_differences(r))
    return out


def parser(prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="The track map of a GCR disk image (D64, D71, G64, NIB, NBZ, P64, SCP, a "
        "KryoFlux stream set) or a 1581 MFM one (D81, IMD): each track's kind against clean "
        "DOS, sectors, errors, density or mode, syncs and the regions that differ; standard "
        "tracks summarised. A 1581 disk's tracks are cylinder/head, both from 0.",
    )
    ap.add_argument(
        "image",
        metavar="IMAGE",
        help="a disk image, a KryoFlux stream directory or stream file, or a container "
        "holding one",
    )
    ap.add_argument(
        "--file", metavar="NAME", help="the disk image in a container (name or pattern)"
    )
    ap.add_argument(
        "--compare", metavar="IMAGE", help="include another image as additional revolutions"
    )
    ap.add_argument("--all", action="store_true", help="a row for every track")
    ap.add_argument("--json", action="store_true", help="every track as JSON")
    return ap


def _load(path, member, progress):
    source_path = Path(path)
    if member is None and (source_path.suffix.lower() == ".npz" or source_path.is_dir()):
        records = mfmcap.load_captures(source_path)
        if records:
            return source_path.name, "capture", mfmcap.MfmDisk.from_captures(records)
    name, kind, source = disk_images(path, member)
    return name, kind, disk_image(kind, source, name, progress)


def tracks(args):
    """The lines ``tracks`` prints for ``args``."""
    progress = sys.stderr.isatty()
    name, kind, image = _load(args.image, args.file, progress)
    report = {"image": name, "format": kind}
    extra = None
    if args.compare:
        label, _, other = _load(args.compare, None, progress)
        if isinstance(image, mfmcap.MfmDisk) != isinstance(other, mfmcap.MfmDisk):
            raise CommandError("cannot compare MFM and GCR images")
        missing = sorted(image.tracks.keys() - other.tracks.keys())
        added = sorted(other.tracks.keys() - image.tracks.keys())
        report.update(comparison=label, missing=missing, extra=added)
        if isinstance(image, mfmcap.MfmDisk):
            image = replace(
                image, tracks={k: v + other.tracks.get(k, []) for k, v in image.tracks.items()}
            )
        else:
            extra = [other]
    got = _details(image, disk_map(image, captures=extra, progress=progress))
    if args.json:
        return [json.dumps(dict(report, tracks=got), indent=1)]
    lines = map_lines(name, got, args.all)
    if args.compare:
        lines.append(f"Compared with {label}, missing keys {missing}, extra keys {added}")
    return lines


#: ``tracks`` as a query command (:data:`jennings_handler.query.COMMANDS`).
COMMAND = ("the track map of a disk image: tracks that differ from clean DOS", parser, tracks)
