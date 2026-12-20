"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts of
the program running free on a C64 with ROMs and interrupts (``awhbitahl.freerun``) as an
``Oracle`` with its interrupt entries named and their beams as notes, the run's stages and end
state (``freerun.stages``, ``freerun.states``), each drive that ran code outside its DOS ROM as
an address space of its own (``RunState.drives``, ``Facts.drives``), where a value lives at the
run's cuts (``freerun.where``), who writes a range (``freerun.who_writes``), a VICE snapshot
resumed with its chip state, and darc-cyty's presentation extents of play's certified facts as
``Extent``\\ s. Every run takes input events and disk drives on its serial bus
(:mod:`jennings_handler.inputs`, :mod:`jennings_handler.drives`)."""

from __future__ import annotations

import functools
from collections.abc import Mapping
import sys

import dejennings
import numpy as np
from awhbitahl import facts as certified
from awhbitahl import freerun, provenance
from darc_cyty import extents as layout
from dejennings.space import space
from vagrant_moses import memmap, vsf
from vagrant_moses.regnames import lookup
from vagrant_moses.roms import RomFetchError

from jennings_handler import inputs as timed
from jennings_handler import sidlog
from jennings_handler.listing import facts_oracle

__all__ = [
    "RunError",
    "beams",
    "chips",
    "copies",
    "describe",
    "documented_calls",
    "drive_spaces",
    "end_state",
    "entry",
    "extents",
    "name_entries",
    "observe",
    "joined",
    "oracle",
    "program",
    "runnable",
    "scope",
    "settle",
    "songs",
    "sid_writes",
    "stages",
    "where",
    "who_writes",
]

#: The volatile ranges the runs and proofs take: the C64's I/O window.
VOLATILE = tuple(tuple(v) for v in memmap.VOLATILE)
#: The entries a program that is not a ``.sid`` runs from, in order of preference.
ENTRIES = ("entry", "sys", "pc")
#: The registers and port a snapshot resumes with.
REGS = ("a", "x", "y", "sp", "p", "port_dir", "port_data")
#: Frames a run takes by default: per song for a .sid, else from the entry.
FRAMES = 3000
#: The issue logging that awhbitahl's ``freerun`` cannot run a cartridge or a tape.
MEDIA_ISSUE = "anarkiwi/awhbitahl#56"
#: The beam positions :func:`beams` shows per handler before it counts the rest.
BEAMS = 8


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


def runnable(img):
    """Raise :class:`RunError` for an image a run cannot take: a cartridge or a tape, which
    awhbitahl's ``freerun`` has no parameter for yet (:data:`MEDIA_ISSUE`)."""
    what = {"crt": "a cartridge", "tap": "a tape"}.get(img.kind)
    if what is not None:
        raise RunError(
            "a run cannot take %s yet: awhbitahl's freerun has no cartridge or tape (%s); "
            "use debug" % (what, MEDIA_ISSUE)
        )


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


def chips(img):
    """The VICE snapshot bytes ``img`` was loaded from when they hold x64sc's chip state (a
    ``VIC-II`` module vagrant-moses ``vsf.chips`` reads), as ``freerun`` takes ``chips=``;
    else None, and a snapshot is resumed on a booted C64."""
    data = getattr(img, "vsf", None)
    if data is None:
        return None
    try:
        return data if vsf.chips(data).vic is not None else None
    except ValueError:
        return None


def _sid(img):
    return img.kind in ("psid", "rsid") and _at(img, "init") is not None


def program(img):
    """Whether ``img`` runs as a program from an entry (:func:`entry`), not as a ``.sid``'s
    init and play."""
    return not _sid(img)


def joined(stages_):
    """The observed facts of a run's ``stages_`` (``freerun.Stage``) joined: every stage's
    facts, interrupt entries and their beams included (``trace.Facts.union``)."""
    return functools.reduce(lambda a, b: a.union(b), (s.facts for s in stages_))


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def observe(img, frames, want=(), progress=False, inputs=(), drives=(), end=False):
    """awhbitahl's observed facts (``trace.Facts``) of ``img`` running free for ``frames``
    frames (an integer or a song-to-count mapping): a ``.sid``'s init per song then play
    once a frame under the driver's banking, a
    snapshot from its RAM and registers, else from :func:`entry` as ``SYS`` enters it.
    ``inputs`` are input events timed in frames (:mod:`jennings_handler.inputs`) from the
    run's start, for a ``.sid`` from each song's; ``drives`` the ``(unit, model, disk)`` on the
    serial bus (:func:`jennings_handler.drives.chosen`), for a ``.sid`` per song. With ``end``
    the same pass gives ``(facts, end)`` too, ``end`` the ``freerun.RunState`` where it stopped,
    for a ``.sid`` ``{song: RunState}``."""
    if not _sid(img):
        fn = _resume if isinstance(_start(img)[0], dict) else freerun.run
        return _replayed(fn, img, frames, progress, inputs=inputs, drives=drives, end=end)
    if isinstance(frames, Mapping):
        return _per_song(img, frames, want, progress, inputs, drives, end)
    init, play = _at(img, "init"), _at(img, "play")
    calls = ((init, img.ports[init]), (play, img.ports.get(play)))
    ntsc = img.header.get("clock") == "NTSC"
    try:
        return freerun.play(
            img.mem,
            img.merged(),
            calls,
            songs(img, want),
            frames,
            ntsc=ntsc,
            quiet=img.kind == "psid",
            progress=progress,
            inputs=timed.cycles(inputs, ntsc),
            drives=list(drives),
            end=end,
        )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError("--run: %s" % e) from e


def _per_song(img, frames, want, progress, inputs, drives, end):
    groups = {}
    for song in songs(img, want):
        if song not in frames:
            raise RunError(f"missing frame count for song {song}")
        groups.setdefault(frames[song], []).append(song)
    merged, ends = None, {}
    for count, group in groups.items():
        result = observe(img, count, group, progress, inputs, drives, end)
        if end:
            result, states = result
            ends.update(states)
        merged = result if merged is None else merged.union(result)
    return (merged, ends) if end else merged


def _resume(mem, regs, frames, segments=(), **kw):
    """``freerun.resume`` of a snapshot's whole RAM ``mem``, which has no ``segments``."""
    del segments
    return freerun.resume(mem, regs, frames, **kw)


def _replayed(fn, img, frames, progress, *args, inputs=(), drives=(), **kw):
    """``fn(image, entry, frames, *args, segments=, ntsc=, progress=, inputs=, drives=, **kw)``
    (``freerun.run``, ``states``, ``stages``, ``who_writes``) of a program that is not a
    ``.sid``, from :func:`_start`, with ``inputs`` timed in frames from its start and
    ``drives`` on the serial bus; a snapshot with chip state (:func:`chips`) resumes with it."""
    start, mem, segments = _start(img)
    ntsc = img.header.get("clock") == "NTSC"
    if isinstance(start, dict) and chips(img) is not None:
        kw["chips"] = chips(img)
    try:
        return fn(
            mem,
            start,
            frames,
            *args,
            segments=segments,
            ntsc=ntsc,
            progress=progress,
            inputs=timed.cycles(inputs, ntsc),
            drives=list(drives),
            **kw,
        )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError("--run: %s" % e) from e


def end_state(img, frames, progress=False, inputs=(), drives=()):
    """The ``freerun.RunState`` at the end of ``img``'s run of ``frames`` frames (where the CPU
    jammed, if it did) with ``inputs`` and ``drives``, None for a ``.sid``."""
    if _sid(img):
        return None
    return _replayed(freerun.states, img, frames, progress, inputs=inputs, drives=drives)[0]


def stages(img, frames, progress=False, inputs=(), drives=(), end=False):
    """The ``freerun.Stage`` list of ``img``'s run of ``frames`` frames, cut at each first
    execution of a byte the run wrote, with ``inputs`` and ``drives``, as
    ``dejennings.listings`` takes it; with ``end``, ``(stages, state)``, ``state`` the run's
    end state (:func:`end_state`) from the same replay.

    Raises:
      RunError: ``img`` is a ``.sid``, or the run cannot be made.
    """
    _not_sid(img, "--stages")
    return _replayed(freerun.stages, img, frames, progress, inputs=inputs, drives=drives, end=end)


def _not_sid(img, what):
    if _sid(img):
        raise RunError("%s needs a program that is not a .sid" % what)


def _cuts(at):
    """The ``freerun.Cut``\\ s ``at`` names (``freerun.cut`` text).

    Raises:
      RunError: one names no cut.
    """
    try:
        return [freerun.cut(c) for c in at]
    except ValueError as e:
        raise RunError(str(e)) from e


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def where(img, frames, value, at=("cycle=0", "end"), progress=False, inputs=(), drives=()):
    """``[(cut, RunState or None, [address, ...] or None)]``: where ``value`` (a byte string)
    lives in RAM at each cut of ``at`` (``freerun.cut`` text) of ``img``'s run of ``frames``
    frames with ``inputs`` and ``drives`` (``freerun.states`` then ``freerun.where``), None
    where the run never reaches it.

    Raises:
      RunError: ``img`` is a ``.sid``, ``value`` is empty, a cut is not one, or the run
        cannot be made.
    """
    _not_sid(img, "where")
    if not value:
        raise RunError("where needs a value")
    cuts = _cuts(at)
    got = _replayed(freerun.states, img, frames, progress, at=cuts, inputs=inputs, drives=drives)
    return list(zip(at, got, freerun.where(got, bytes(value))))


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
def who_writes(
    img, frames, lo, hi=None, at="end", limit=None, progress=False, inputs=(), drives=()
):
    """``freerun.WhoWrites`` of ``lo..hi`` (inclusive) in ``img``'s run of ``frames`` frames
    up to the cut ``at`` (``freerun.cut`` text), None if the run never reaches it; ``limit``
    the most writes its log keeps (default ``freerun``'s), with ``inputs`` and ``drives``.

    Raises:
      RunError: ``img`` is a ``.sid``, ``at`` is not a cut, or the run cannot be made.
    """
    _not_sid(img, "who-writes")
    kw = {} if limit is None else {"limit": limit}
    cut = _cuts([at])[0]
    return _replayed(
        freerun.who_writes,
        img,
        frames,
        progress,
        lo,
        hi,
        at=cut,
        inputs=inputs,
        drives=drives,
        **kw,
    )


def name_entries(img, facts):
    """``img`` with each interrupt entry of observed ``facts`` (``{pc: "irq" or "nmi"}``, from
    the run's entry events) an entry of that name, where ``img`` has none there."""
    for pc, kind in sorted(facts.entries.items()):
        img.entry(pc, kind)
    return img


def _positions(at):
    shown = ", ".join("line %d cycle %d" % (ln, cy) for ln, cy in at[:BEAMS])
    return shown + (" and %d more" % (len(at) - BEAMS) if len(at) > BEAMS else "")


def beams(facts):
    """``{pc: [text]}``: notes on rows (``FrontEnd.notes``) of the raster line and line cycle
    of beam positions in ``facts`` (the first :data:`BEAMS`, then how many more):
    per interrupt handler, each the CPU began entering it at (``entry_beams``), then per I/O
    access site on the instruction's row, each its access was made at (``io_beams``), as
    ``write $D020 at line 48 cycle 12``."""
    out = {}
    for pc, at in sorted(facts.entry_beams.items()):
        out[pc] = [_positions(at)]
    for (pc, addr, kind), at in sorted(facts.io_beams.items()):
        out.setdefault(pc, []).append("%s $%04X at %s" % (kind, addr, _positions(at)))
    return out


def copies(facts):
    """The ``dejennings.Copy``\\ s of observed ``facts``' copied runs (``Facts.copies``): one per
    run and source, whether it was stored under I/O or not, as dejennings places a copy by its
    addresses alone; a destination copied from several sources keeps each, and dejennings
    places none of those that overlap."""
    return list(dict.fromkeys(dejennings.Copy(src, dst, n) for dst, src, n, _ in facts.copies))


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


def _beyond_dos(facts, model):
    """Whether a drive of ``model`` started an instruction outside its DOS ROM in ``facts``."""
    starts = np.fromiter(facts.starts, np.int64)
    rom = np.zeros(starts.size, bool)
    for lo, hi in space(model).rom:
        rom |= (starts >= lo) & (starts < hi)
    return bool((~rom).any())


def drive_spaces(facts, ends, drives=()):
    """``{key: (Image, Oracle)}`` as ``FrontEnd.spaces`` gives them: per drive of ``drives``
    (``(unit, model, disk)``) whose CPU executed code outside its DOS ROM in ``facts``
    (``Facts.drives``), its RAM in ``ends`` (``RunState.drives``) placed from address 0 in the
    model's dejennings address space, with the drive's facts as the oracle. ``ends`` is the
    run's end ``freerun.RunState``, None for none, or a ``.sid``'s ``{song: RunState}``; the
    key is ``driveUNIT``, with ``.songN`` after it when there are several songs."""
    if ends is None:
        ends = {}
    elif not isinstance(ends, dict):
        ends = {None: ends}
    models = {unit: model for unit, model, _ in drives}
    out = {}
    for song, state in sorted(ends.items(), key=lambda kv: kv[0] or 0):
        tag = "" if len(ends) == 1 else ".song%d" % song
        for unit, drive in sorted(state.drives.items()):
            ran, model = facts.drives.get(unit), models.get(unit)
            if ran is None or model is None or not _beyond_dos(ran, model):
                continue
            img = dejennings.Image(space=model).place(0, drive.ram.tobytes())
            out["drive%d%s" % (unit, tag)] = (img, facts_oracle(ran))
    return out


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


def sid_writes(
    img,
    frames,
    song=1,
    frame_pc=None,
    inputs=(),
    drives=(),
    detail=False,
    progress=False,
    include_init=False,
):
    """Per-frame (cycle, SID register offset, value) writes, optionally with PC and init."""
    if frames < 1:
        raise RunError("--frames must be at least 1")
    play = None
    if program(img):
        start = entry(img)
    else:
        songs(img, [song])
        start, play = _at(img, "init"), _at(img, "play")
        if play is None:
            raise RunError("sidtrace needs a play entry")
    try:
        rows = sidlog.record(
            img,
            start,
            frames,
            song,
            play,
            frame_pc,
            timed.cycles(inputs, img.header.get("clock") == "NTSC"),
            drives,
            progress,
            detail,
        )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError(str(e)) from e
    return rows if include_init else rows[1:]
