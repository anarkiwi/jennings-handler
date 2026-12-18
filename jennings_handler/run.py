"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts of
the program running free on a C64 with ROMs and interrupts (``awhbitahl.freerun``) as an
``Oracle``, and darc-cyty's presentation extents of play's certified facts as ``Extent``\\ s."""

from __future__ import annotations

import sys

import dejennings
from awhbitahl import facts as certified
from awhbitahl import freerun, provenance
from darc_cyty import extents as layout
from vagrant_moses import memmap
from vagrant_moses.regnames import lookup
from vagrant_moses.roms import RomFetchError

from jennings_handler.listing import facts_oracle

__all__ = ["RunError", "entry", "extents", "observe", "oracle", "songs"]

#: The volatile ranges the runs and proofs take: the C64's I/O window.
VOLATILE = tuple(tuple(v) for v in memmap.VOLATILE)
#: The entries a program that is not a ``.sid`` runs from, in order of preference.
ENTRIES = ("entry", "sys", "pc")
#: The registers and port a snapshot resumes with.
REGS = ("a", "x", "y", "sp", "p", "port_dir", "port_data")


class RunError(dejennings.LoadError):
    """A program that cannot be run as asked."""


def songs(img, want=()):
    """The song numbers (from 1) to run: ``want``, else every song of the header."""
    n = img.header.get("songs", 1)
    got = sorted(set(want)) or list(range(1, n + 1))
    bad = [s for s in got if not 1 <= s <= n]
    if bad:
        raise RunError("no song %s: the file has %d" % (", ".join(map(str, bad)), n))
    return got


def entry(img):
    """The address a program that is not a ``.sid`` runs from: an ``--entry``, its ``SYS``
    target, or its snapshot's PC."""
    for why in ENTRIES:
        for a, w in img.entries.items():
            if w == why:
                return a
    raise RunError("--run needs a .sid, an --entry, a PRG with a SYS line or a VICE snapshot")


def _at(img, why):
    return next((a for a, w in img.entries.items() if w == why), None)


def observe(img, frames, want=(), progress=False):
    """awhbitahl's observed facts (``trace.Facts``) of ``img`` running free for ``frames``
    frames: a ``.sid``'s init per song then play once a frame under the driver's banking, a
    snapshot from its RAM and registers, else from :func:`entry` as ``SYS`` enters it."""
    ntsc = img.header.get("clock") == "NTSC"
    init, play = _at(img, "init"), _at(img, "play")
    try:
        if img.kind in ("psid", "rsid") and init is not None:
            calls = ((init, img.ports[init]), (play, img.ports.get(play)))
            return freerun.play(
                img.mem,
                img.merged(),
                calls,
                songs(img, want),
                frames,
                ntsc=ntsc,
                quiet=img.kind == "psid",
                progress=progress,
            )
        pc = entry(img)
        if img.entries[pc] == "pc":
            regs = {k: img.header[k] for k in REGS if k in img.header} | {"pc": pc}
            return freerun.resume(img.mem, regs, frames, ntsc=ntsc, progress=progress)
        return freerun.run(img.mem, pc, frames, img.merged(), ntsc=ntsc, progress=progress)
    except (RomFetchError, RuntimeError) as e:
        raise RunError("--run: %s" % e) from e


def oracle(facts):
    """The dejennings ``Oracle`` of observed ``facts`` (awhbitahl ``facts_oracle``)."""
    return facts_oracle(facts)


def extents(img, want=()):
    """``dejennings.Extent``\\ s of darc-cyty's presentation extents of play's certified facts
    from each song's start state, or ``[]`` with the reason on stderr when there is no play or
    awhbitahl cannot certify it."""
    init, play = _at(img, "init"), _at(img, "play")
    if img.kind not in ("psid", "rsid") or init is None or play is None:
        return []
    mem = img.mem.tobytes()
    try:
        states = provenance.starts(mem, init, VOLATILE, accs=[s - 1 for s in songs(img, want)])
        images = [bytes(s.memory) for s in states]
        got = certified.certify(images, play, VOLATILE, values=True)
    except (certified.Unproven, RuntimeError) as e:
        print("no extents: play is not certified: %s" % e, file=sys.stderr)
        return []
    lay = layout.layout(got, images, [play], VOLATILE, lookup)
    return [dejennings.Extent(**e) for e in lay.extents()]
