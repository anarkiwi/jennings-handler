"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts of
the program running free on a C64 with ROMs and interrupts (``awhbitahl.freerun``) as an
``Oracle``, the run's stages and end state (``freerun.stages``, ``freerun.states``), and
darc-cyty's presentation extents of play's certified facts as ``Extent``\\ s."""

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

__all__ = [
    "RunError",
    "describe",
    "documented_calls",
    "end_state",
    "entry",
    "extents",
    "observe",
    "oracle",
    "scope",
    "settle",
    "songs",
    "stages",
]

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


def _start(img):
    """``(entry, image, segments)`` of a program that is not a ``.sid`` as ``freerun.states``
    and ``freerun.stages`` take it: a snapshot's registers over its whole RAM, else
    :func:`entry` with the image's segments placed."""
    pc = entry(img)
    if img.entries[pc] == "pc":
        return {k: img.header[k] for k in REGS if k in img.header} | {"pc": pc}, img.mem, ()
    return pc, img.mem, img.merged()


def _sid(img):
    return img.kind in ("psid", "rsid") and _at(img, "init") is not None


def observe(img, frames, want=(), progress=False):
    """awhbitahl's observed facts (``trace.Facts``) of ``img`` running free for ``frames``
    frames: a ``.sid``'s init per song then play once a frame under the driver's banking, a
    snapshot from its RAM and registers, else from :func:`entry` as ``SYS`` enters it."""
    if not _sid(img):
        fn = _resume if isinstance(_start(img)[0], dict) else freerun.run
        return _replayed(fn, img, frames, progress)
    init, play = _at(img, "init"), _at(img, "play")
    calls = ((init, img.ports[init]), (play, img.ports.get(play)))
    try:
        return freerun.play(
            img.mem,
            img.merged(),
            calls,
            songs(img, want),
            frames,
            ntsc=img.header.get("clock") == "NTSC",
            quiet=img.kind == "psid",
            progress=progress,
        )
    except (RomFetchError, RuntimeError) as e:
        raise RunError("--run: %s" % e) from e


def _resume(mem, regs, frames, segments, **kw):
    """``freerun.resume`` of a snapshot's whole RAM ``mem``, which has no ``segments``."""
    del segments
    return freerun.resume(mem, regs, frames, **kw)


def _replayed(fn, img, frames, progress):
    """``fn(image, entry, frames, segments, ntsc=, progress=)`` (``freerun.run``, ``states``,
    ``stages``) of a program that is not a ``.sid``, from :func:`_start`."""
    start, mem, segments = _start(img)
    ntsc = img.header.get("clock") == "NTSC"
    try:
        return fn(mem, start, frames, segments, ntsc=ntsc, progress=progress)
    except (RomFetchError, RuntimeError) as e:
        raise RunError("--run: %s" % e) from e


def end_state(img, frames, progress=False):
    """The ``freerun.RunState`` at the end of ``img``'s run of ``frames`` frames (where the CPU
    jammed, if it did), None for a ``.sid``."""
    return None if _sid(img) else _replayed(freerun.states, img, frames, progress)[0]


def stages(img, frames, progress=False):
    """The ``freerun.Stage`` list of ``img``'s run of ``frames`` frames, cut at each first
    execution of a byte the run wrote, as ``dejennings.listings`` takes it.

    Raises:
      RunError: ``img`` is a ``.sid``, or the run cannot be made.
    """
    if _sid(img):
        raise RunError("--stages needs a program that is not a .sid")
    return _replayed(freerun.stages, img, frames, progress)


def describe(state):
    """One line of a ``freerun.RunState``: where the run ended (or the CPU jammed), its cycle,
    registers, CPU port and beam."""
    how = "CPU jammed at" if state.jammed else "ended at"
    return (
        "run %s $%04X, cycle %d: A=$%02X X=$%02X Y=$%02X SP=$%02X P=$%02X $00=$%02X $01=$%02X, "
        "raster line %d cycle %d"
        % (
            how,
            state.pc,
            state.cycle,
            state.a,
            state.x,
            state.y,
            state.sp,
            state.p,
            state.port_dir,
            state.port_data,
            state.line,
            state.line_cycle,
        )
    )


def settle(img, state):
    """``img`` with its memory the RAM of ``state`` (a ``freerun.RunState``), its segments
    and entries kept: the run's end state as the image."""
    img.mem[:] = state.ram
    return img


def oracle(facts):
    """The dejennings ``Oracle`` of observed ``facts`` (awhbitahl ``facts_oracle``)."""
    return facts_oracle(facts)


def scope(counts):
    """What play's certification holds per song of ``counts`` ``[(song, calls)]``: that many
    play calls, or every call (``forever``) where ``calls`` is None."""
    return ", ".join(
        "song %d %s" % (song, "forever" if n is None else "for %d calls" % n) for song, n in counts
    )


def documented_calls(img, path, want=()):
    """``{song: play calls}`` of each wanted song (:func:`songs`) of the ``.sid`` ``img`` in
    its documented length in the HVSC ``Songlengths.md5`` at ``path`` (pysidtracker
    ``songlength.song_calls``, the ``sid`` extra), None for a song it does not list.

    Raises:
      RunError: the ``sid`` extra is not installed, or ``path`` cannot be read.
    """
    try:
        from pysidtracker.songlength import (  # pylint: disable=import-outside-toplevel
            read_songlengths,
            song_calls,
        )
    except ImportError as e:
        raise RunError(
            "--songlengths needs pysidtracker: pip install 'jennings-handler[sid]'"
        ) from e
    try:
        lengths = read_songlengths(path)
    except OSError as e:
        raise RunError("--songlengths: %s" % e) from e
    return {s: song_calls(img.sid, s, lengths) for s in songs(img, want)}


def extents(img, want=(), calls=None):
    """``dejennings.Extent``\\ s of darc-cyty's presentation extents of play's certified facts
    from each song's start state, or ``[]`` with the reason on stderr when there is no play or
    awhbitahl cannot certify it. ``calls`` maps a song to its play-call count, certified in
    length mode; a song without one is certified forever, all in one ``facts.certify`` whose
    states each keep their own scope. The scope held goes to stderr."""
    init, play = _at(img, "init"), _at(img, "play")
    if img.kind not in ("psid", "rsid") or init is None or play is None:
        return []
    mem = img.mem.tobytes()
    wanted = songs(img, want)
    counts = [(s, (calls or {}).get(s)) for s in wanted]
    try:
        states = provenance.starts(mem, init, VOLATILE, accs=[s - 1 for s in wanted])
        images = [bytes(s.memory) for s in states]
        ns = [n for _, n in counts]
        got = certified.certify(images, play, VOLATILE, values=True, calls=ns)
    except (certified.Unproven, RuntimeError) as e:
        print("no extents: play is not certified (%s): %s" % (scope(counts), e), file=sys.stderr)
        return []
    print("extents: play certified %s" % scope(counts), file=sys.stderr)
    lay = layout.layout(got, images, [play], VOLATILE, lookup)
    return [dejennings.Extent(**e) for e in lay.extents()]
