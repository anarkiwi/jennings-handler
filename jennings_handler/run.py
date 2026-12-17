"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts
of init and play calls (a ``.sid``) or of a call of the entry (a PRG or snapshot) as an
``Oracle``, and darc-cyty's memory layout of play's certified facts as ``Extent``\\ s."""

from __future__ import annotations

import sys

import dejennings
from awhbitahl import facts as certified
from awhbitahl import provenance, trace
from darc_cyty import extents as layout
from vagrant_moses import memmap
from vagrant_moses.regnames import lookup

__all__ = ["RunError", "entry", "extents", "frame_cycles", "observe", "oracle_json", "songs"]

#: The volatile ranges the runs and proofs take: the C64's I/O window.
VOLATILE = tuple(tuple(v) for v in memmap.VOLATILE)


class RunError(dejennings.LoadError):
    """A program that cannot be run as asked."""


def frame_cycles(clock="PAL"):
    """CPU cycles in one video frame of ``clock``."""
    v = memmap.NTSC if clock == "NTSC" else memmap.PAL
    return v.lines * v.cycles_per_line


def songs(img, want=()):
    """The song numbers (from 1) to run: ``want``, else every song of the header."""
    n = img.header.get("songs", 1)
    got = sorted(set(want)) or list(range(1, n + 1))
    bad = [s for s in got if not 1 <= s <= n]
    if bad:
        raise RunError("no song %s: the file has %d" % (", ".join(map(str, bad)), n))
    return got


def entry(img):
    """The address a run of a program that is not a ``.sid`` starts at: its ``SYS`` target, or
    its snapshot's PC."""
    for why in ("sys", "pc"):
        for a, w in img.entries.items():
            if w == why:
                return a
    raise RunError("--run needs a .sid, a PRG with a SYS line or a VICE snapshot")


def observe(img, frames, want=(), progress=False):
    """awhbitahl's observed facts (``trace.Facts``) of ``img``: for a ``.sid``, init for each
    song then ``frames`` play calls; else one call of :func:`entry` for ``frames`` frames'
    cycles."""
    mem = img.mem.tobytes()
    if img.kind in ("psid", "rsid"):
        init = img.header["init"] or img.header["load"]
        play = img.header["play"]
        run = songs(img, want)

        def driver(s):
            for song in run:
                s.call(init, song - 1)
                for _ in range(frames if play else 0):
                    s.call(play)

        total = len(run) * (1 + (frames if play else 0))
        return trace.collect(mem, driver, progress=progress, total=total)
    pc = entry(img)
    budget = frames * frame_cycles(img.header.get("clock", "PAL"))
    return trace.collect(mem, lambda s: s.call(pc), max_cycles=budget, progress=progress, total=1)


def oracle_json(facts):
    """The JSON dejennings' ``--facts`` reads (``cli.oracle_from_json``) of observed
    ``facts``: their executed starts and transfers."""
    return {"executed": list(facts.starts), "edges": [list(e) for e in facts.edges]}


def extents(img, want=()):
    """``dejennings.Extent``\\ s of the objects darc-cyty's layout finds in play's certified
    facts from each song's start state, or ``[]`` with the reason on stderr when there is no
    play or awhbitahl cannot certify it."""
    play = img.header.get("play")
    if img.kind not in ("psid", "rsid") or not play:
        return []
    mem = img.mem.tobytes()
    init = img.header["init"] or img.header["load"]
    try:
        states = provenance.starts(mem, init, VOLATILE, accs=[s - 1 for s in songs(img, want)])
        images = [bytes(s.memory) for s in states]
        got = certified.certify(images, play, VOLATILE, values=True)
    except (certified.Unproven, RuntimeError) as e:
        print("no extents: play is not certified: %s" % e, file=sys.stderr)
        return []
    objects = layout.layout(got, images, [play], VOLATILE, lookup, {}).json()["objects"]
    out = []
    for o in objects:
        strides = {t["stride"] for t in o["tables"]}
        stride = strides.pop() if len(strides) == 1 else 1
        out.append(dejennings.Extent(o["start"], o["end"], stride))
    return out
