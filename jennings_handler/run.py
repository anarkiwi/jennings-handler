"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts of
the program running free on a C64 with ROMs and interrupts (``awhbitahl.freerun``) as an
``Oracle``, and darc-cyty's presentation extents of play's certified facts as ``Extent``\\ s."""

from __future__ import annotations

import sys

import dejennings
from awhbitahl import facts as certified
from awhbitahl import freerun, provenance, runfacts
from darc_cyty import extents as layout
from vagrant_moses import memmap
from vagrant_moses.regnames import lookup
from vagrant_moses.roms import RomFetchError

from jennings_handler.listing import facts_oracle

__all__ = ["RunError", "entry", "extents", "observe", "oracle", "scope", "songs"]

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


def scope(counts):
    """What play's certification holds per song of ``counts`` ``[(song, calls)]``: that many
    play calls, or every call (``forever``) where ``calls`` is None."""
    return ", ".join(
        "song %d %s" % (song, "forever" if n is None else "for %d calls" % n) for song, n in counts
    )


def _certify(images, play, counts):
    """``(facts, images)``: play's certified facts from ``images``, each in length mode for its
    count in ``counts`` or forever where that is None, and the images in the facts' state order."""
    length = [k for k, n in enumerate(counts) if n is not None]
    forever = [k for k, n in enumerate(counts) if n is None]
    parts = []
    if length:
        ns = [counts[k] for k in length]
        parts.append(runfacts.certify([images[k] for k in length], play, VOLATILE, calls=ns))
    if forever:
        mine = [images[k] for k in forever]
        parts.append(certified.certify(mine, play, VOLATILE, values=True))
    facts = parts[0] if len(parts) == 1 else certified.joined(parts)
    return facts, [images[k] for k in length + forever]


def extents(img, want=(), calls=None):
    """``dejennings.Extent``\\ s of darc-cyty's presentation extents of play's certified facts
    from each song's start state, or ``[]`` with the reason on stderr when there is no play or
    awhbitahl cannot certify it. ``calls`` maps a song to its play-call count, certified in
    length mode; a song without one is certified forever. The scope held goes to stderr."""
    init, play = _at(img, "init"), _at(img, "play")
    if img.kind not in ("psid", "rsid") or init is None or play is None:
        return []
    mem = img.mem.tobytes()
    wanted = songs(img, want)
    counts = [(s, (calls or {}).get(s)) for s in wanted]
    try:
        states = provenance.starts(mem, init, VOLATILE, accs=[s - 1 for s in wanted])
        images = [bytes(s.memory) for s in states]
        got, images = _certify(images, play, [n for _, n in counts])
    except (certified.Unproven, RuntimeError) as e:
        print("no extents: play is not certified (%s): %s" % (scope(counts), e), file=sys.stderr)
        return []
    print("extents: play certified %s" % scope(counts), file=sys.stderr)
    lay = layout.layout(got, images, [play], VOLATILE, lookup)
    return [dejennings.Extent(**e) for e in lay.extents()]
