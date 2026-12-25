"""Facts from running a loaded program, as dejennings takes them: awhbitahl's observed facts of
the program running free on a C64 with ROMs and interrupts (``awhbitahl.freerun``) as an
``Oracle`` with its interrupt entries named and their beams as notes, the run's stages and end
state (``freerun.stages``, ``freerun.states``), each drive that ran code outside its DOS ROM as
an address space of its own (``RunState.drives``, ``Facts.drives``), where a value lives at the
run's cuts (``freerun.where``), who writes a range (``freerun.who_writes``), a VICE snapshot
resumed with its chip state, and darc-cyty's presentation extents of play's certified facts as
``Extent``\\ s. Every run takes input events and disk drives on its serial bus
(:mod:`jennings_handler.inputs`, :mod:`jennings_handler.drives`); a cartridge runs attached from
its reset, each bank's code with its own facts (:func:`banked`), and a tape runs in the
datasette from ``READY``, loaded and run by typed keys (:data:`TAPE_KEYS`, :data:`TAPE_PLAY`)."""

from __future__ import annotations

import dataclasses
import functools
import hashlib
from collections.abc import Mapping
import sys

import dejennings
import numpy as np
from awhbitahl import facts as certified
from awhbitahl import freerun
from darc_cyty import extents as layout, typed
from dejennings.space import space
from vagrant_moses import cartridge as crt
from vagrant_moses import memmap, vsf
from vagrant_moses.regnames import lookup
from vagrant_moses.roms import RomFetchError

from jennings_handler import inputs as timed
from jennings_handler import fetch, media, sidlog, song as song_init
from jennings_handler import workers as pool
from jennings_handler.listing import facts_oracle
from jennings_handler.load import SID_KINDS, is_ntsc

__all__ = [
    "RunError",
    "TAPE_KEYS",
    "TAPE_PLAY",
    "banked",
    "beams",
    "call_counts",
    "cart_stages",
    "capture_frame",
    "chips",
    "copies",
    "describe",
    "documented",
    "documented_calls",
    "drive_spaces",
    "end_state",
    "entry",
    "extents",
    "image_oracle",
    "interrupt_analysis",
    "interrupt_fetches",
    "interrupt_driven",
    "name_entries",
    "observe",
    "joined",
    "keyed",
    "oracle",
    "program",
    "restrict",
    "run_inputs",
    "runnable",
    "scope",
    "settle",
    "songs",
    "sid_writes",
    "stages",
    "states",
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
#: The keys a tape's run types from its start unless given ``--keys``: ``LOAD``, then ``RUN``,
#: which waits in the keyboard buffer until the load ends.
TAPE_KEYS = "0:LOAD\\rRUN\\r"
#: The frame a tape's run presses PLAY at.
TAPE_PLAY = 100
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
    """Raise :class:`RunError` for an image a run cannot take: a cartridge of a hardware type
    vagrant-moses does not run (``cartridge.HW_TYPES``)."""
    if img.kind == media.CRT and img.header["hw_type"] not in crt.HW_TYPES:
        raise RunError(
            "a run cannot take cartridge type %d: vagrant-moses runs %s"
            % (img.header["hw_type"], ", ".join(crt.HW_TYPES.values()))
        )


def _media(img):
    """``freerun``'s keywords for ``img``'s cartridge or tape: the CRT attached, or the TAP in
    the datasette with PLAY pressed at :data:`TAPE_PLAY`."""
    if img.kind == media.CRT:
        return {"cartridge": img.crt}
    if img.kind == media.TAP:
        return {"tape": img.tap, "tape_play": (TAPE_PLAY,)}
    return {}


def run_inputs(img, inputs):
    """The input events (timed in frames) of ``img``'s run given ``inputs``: a tape's run
    types :data:`TAPE_KEYS` too when ``inputs`` type no key.

    Raises:
      RunError: ``inputs`` press a freeze button and ``img`` is not a cartridge.
    """
    inputs = list(inputs)
    if img.kind != media.CRT and any(e[1] == "freeze" for e in inputs):
        raise RunError("--freeze needs a cartridge")
    if img.kind != media.TAP or any(e[1] == "key" for e in inputs):
        return inputs
    return sorted(timed.keys(TAPE_KEYS) + inputs, key=lambda e: e[0])


def entry(img):
    """The address a program that is not a ``.sid`` runs from: an ``--entry``, its ``SYS``
    target, or its snapshot's PC; None for a cartridge, which runs from its reset, or a tape,
    from ``READY``."""
    if img.kind in (media.CRT, media.TAP):
        return None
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
    :func:`entry` with the image's segments placed; a cartridge or a tape places nothing."""
    pc = entry(img)
    if pc is None:
        return None, b"", ()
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
    return img.kind in SID_KINDS and _at(img, "init") is not None


def program(img):
    """Whether ``img`` runs as a program from an entry (:func:`entry`), not as a ``.sid``'s
    init and play."""
    return not _sid(img)


def joined(stages_):
    """The observed facts of a run's ``stages_`` (``freerun.Stage``) joined: every stage's
    facts, interrupt entries and their beams included (``trace.Facts.union``)."""
    return functools.reduce(lambda a, b: a.union(b), (s.facts for s in stages_))


def interrupt_driven(img):
    return _sid(img) and _at(img, "play") is None


def _interrupt(fn, *args):
    try:
        from . import interrupt  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise RunError("interrupt playback needs jennings-handler[sid]") from exc
    try:
        return getattr(interrupt, fn)(*args)
    except (interrupt.SidError, RomFetchError, RuntimeError, ValueError) as exc:
        raise RunError(str(exc)) from exc


def interrupt_analysis(img, frames, want=(), progress=False, inputs=(), drives=(), end=False):
    counts = {s: frames[s] if isinstance(frames, Mapping) else frames for s in songs(img, want)}
    events = timed.scheduled(run_inputs(img, inputs), is_ntsc(img))
    data, ends = _interrupt("analyze", img, counts, events, drives, progress)
    return (data, ends) if end else data


def interrupt_fetches(img, *, calls=None, seconds=None, workers=1, progress=False):
    """The :class:`.records.InterruptFetches` of ``img``'s songs, each run once for its number of
    ``calls`` or its ``seconds`` (``{song: number}``), ``workers`` songs at a time."""
    return _interrupt("fetched", img, calls, seconds, workers, progress)


def observe(img, frames, want=(), progress=False, inputs=(), drives=(), end=False):
    """awhbitahl's observed facts (``trace.Facts``) of ``img`` running free for ``frames``
    frames (an integer or a song-to-count mapping): a ``.sid``'s init per song then play
    paced by the song's video or CIA clock under the driver's banking, a
    snapshot from its RAM and registers, else from :func:`entry` as ``SYS`` enters it.
    ``inputs`` are input events timed in frames (:mod:`jennings_handler.inputs`) from the
    run's start, for a ``.sid`` from each song's; ``drives`` the ``(unit, model, disk)`` on the
    serial bus (:func:`jennings_handler.drives.chosen`), for a ``.sid`` per song. With ``end``
    the same pass gives ``(facts, end)`` too, ``end`` the ``freerun.RunState`` where it stopped,
    for a ``.sid`` ``{song: RunState}``."""
    if not _sid(img):
        fn = _resume if isinstance(_start(img)[0], dict) else freerun.run
        return _replayed(fn, img, frames, progress, inputs=inputs, drives=drives, end=end)
    wanted = songs(img, want)
    if isinstance(frames, Mapping):
        missing = [s for s in wanted if s not in frames]
        if missing:
            raise RunError("missing frame count for song %s" % ", ".join(map(str, missing)))
    if interrupt_driven(img):
        data, ends = interrupt_analysis(img, frames, wanted, progress, inputs, drives, end=True)
        return (data.observed, ends) if end else data.observed
    init, play = _at(img, "init"), _at(img, "play")
    calls = ((init, img.ports[init]), (play, img.ports.get(play)))
    ntsc = is_ntsc(img)
    try:
        return freerun.play(
            img.mem,
            img.merged(),
            calls,
            wanted,
            frames,
            ntsc=ntsc,
            quiet=img.kind == "psid",
            cia_songs=img.cia_songs,
            progress=progress,
            inputs=timed.scheduled(run_inputs(img, inputs), ntsc),
            drives=list(drives),
            end=end,
        )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError("--run: %s" % e) from e


def _resume(mem, regs, frames, segments=(), **kw):
    """``freerun.resume`` of a snapshot's whole RAM ``mem``, which has no ``segments``."""
    del segments
    return freerun.resume(mem, regs, frames, **kw)


def _replayed(fn, img, frames, progress, *args, inputs=(), drives=(), **kw):
    """``fn(image, entry, frames, *args, segments=, ntsc=, progress=, inputs=, drives=, **kw)``
    (``freerun.run``, ``states``, ``stages``, ``who_writes``) of a program that is not a
    ``.sid``, from :func:`_start`, with ``inputs`` timed in frames from its start and
    ``drives`` on the serial bus; a snapshot with chip state (:func:`chips`) resumes with it, a
    cartridge or a tape with it attached (:func:`_media`, :func:`run_inputs`)."""
    start, mem, segments = _start(img)
    ntsc = is_ntsc(img)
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
            inputs=timed.scheduled(run_inputs(img, inputs), ntsc),
            drives=list(drives),
            **_media(img),
            **kw,
        )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError("--run: %s" % e) from e


def capture_frame(img, frames, progress, inputs, drives):
    """Capture complete rasters with the stage replay's entry, stack and idle loop."""
    return _replayed(freerun.capture_frame, img, frames, progress, inputs=inputs, drives=drives)


def end_state(img, frames, progress=False, inputs=(), drives=()):
    """The ``freerun.RunState`` at the end of ``img``'s run of ``frames`` frames (where the CPU
    jammed, if it did) with ``inputs`` and ``drives``, None for a ``.sid``."""
    if _sid(img):
        return None
    return states(img, frames, progress=progress, inputs=inputs, drives=drives)[0]


def stages(
    img,
    frames,
    progress=False,
    inputs=(),
    drives=(),
    end=False,
    *,
    bus=None,
    history=None,
    accesses=None,
):
    """The ``freerun.Stage`` list of ``img``'s run of ``frames`` frames, cut at each first
    execution of a byte the run wrote, with ``inputs`` and ``drives``, as
    ``dejennings.listings`` takes it; with ``end``, ``(stages, state)``, ``state`` the run's
    end state (:func:`end_state`) from the same replay.

    Raises:
      RunError: ``img`` is a ``.sid``, or the run cannot be made.
    """
    _not_sid(img, "--stages")
    return _replayed(
        freerun.stages,
        img,
        frames,
        progress,
        inputs=inputs,
        drives=drives,
        end=end,
        bus=bus,
        history=history,
        accesses=accesses,
    )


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


def states(img, frames, at=("end",), progress=False, inputs=(), drives=()):
    """The ``freerun.RunState`` at each cut of ``at`` (``freerun.cut`` text) of ``img``'s run
    of ``frames`` frames with ``inputs`` and ``drives``, None for one the run never reaches.

    Raises:
      RunError: ``img`` is a ``.sid``, a cut is not one, or the run cannot be made.
    """
    _not_sid(img, "states")
    kw = {"at": _cuts(at), "inputs": inputs, "drives": drives}
    return _replayed(freerun.states, img, frames, progress, **kw)


def where(img, frames, value, at=("cycle=0", "end"), progress=False, inputs=(), drives=()):
    """``[(cut, RunState or None, [address, ...] or None)]``: where ``value`` (a byte string)
    lives in RAM at each cut of ``at`` in ``img``'s run (:func:`states`, then
    ``freerun.where``), None where the run never reaches it.

    Raises:
      RunError: ``img`` is a ``.sid``, ``value`` is empty, a cut is not one, or the run
        cannot be made.
    """
    _not_sid(img, "where")
    if not value:
        raise RunError("where needs a value")
    got = states(img, frames, at, progress, inputs, drives)
    return list(zip(at, got, freerun.where(got, bytes(value))))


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


def name_entries(img, facts, oracle_=None):
    """``img`` with each interrupt entry of observed ``facts`` (``{pc: "irq" or "nmi"}``, from
    the run's entry events) an entry of that name, where ``img`` has none there."""
    entries = facts.entries if oracle_ is None else oracle_.entry_kinds
    for pc, kind in sorted(entries.items()):
        img.entry(pc, kind)
    return img


def _positions(at):
    shown = ", ".join("line %d cycle %d" % (ln, cy) for ln, cy in at[:BEAMS])
    return shown + (" and %d more" % (len(at) - BEAMS) if len(at) > BEAMS else "")


def beams(facts, views=None):
    """``{pc: [text]}``: notes on rows (``FrontEnd.notes``) of the raster line and line cycle
    of beam positions in ``facts`` (the first :data:`BEAMS`, then how many more):
    per interrupt handler, each the CPU began entering it at (``entry_beams``), then per I/O
    access site on the instruction's row, each its access was made at (``io_beams``), as
    ``write $D020 at line 48 cycle 12``. With ``views``, ``(start, mapping)`` pairs
    (:func:`banked`), only those made at a start under its mapping (``bank_entry_beams``,
    ``bank_io_beams``), every one of a start whose mapping is None."""
    handled, io = facts.entry_beams, facts.io_beams
    if views is not None:
        views = frozenset(views)
        flat = {a for a, v in views if v is None}
        handled = _grouped(
            [(pc, map(tuple, at)) for pc, at in handled.items() if pc in flat]
            + [
                (pc, map(tuple, at))
                for (pc, v), at in facts.bank_entry_beams.items()
                if (pc, v) in views
            ]
        )
        io = _grouped(
            [(k, map(tuple, at)) for k, at in io.items() if k[0] in flat]
            + [
                ((pc, a, kind), map(tuple, at))
                for (pc, a, kind, v), at in facts.bank_io_beams.items()
                if (pc, v) in views
            ]
        )
        handled = {k: sorted(v) for k, v in handled.items()}
        io = {k: sorted(v) for k, v in io.items()}
    out = {}
    for pc, at in sorted(handled.items()):
        out[pc] = [_positions(at)]
    for (pc, addr, kind), at in sorted(io.items()):
        note = "%s $%04X at %s" % (kind, addr, _positions(at))
        if memmap.COLOUR_RAM <= addr <= memmap.COLOUR_LAST:
            note += " (colour RAM)"
        out.setdefault(pc, []).append(note)
    return out


def copies(facts):
    """The ``dejennings.Copy``\\ s of observed ``facts``' copied runs: one per run and source,
    whether it was stored under I/O or not, as dejennings places a copy by its addresses
    alone; a destination copied from several sources keeps each, and dejennings places none
    of those that overlap. Where the run kept each copy's storing instruction
    (``Facts.copy_pcs``), the copies the KERNAL and BASIC ROMs made while mapped, their work
    areas and loaders, are left out; else every run of ``Facts.copies``."""
    sites = getattr(facts, "copy_pcs", None) or {}
    rows = facts.copies
    if sites:
        rows = sorted(
            tuple(row)
            for (pc, mapping), blocks in sites.items()
            if fetch.device(pc, mapping) not in ("kernal", "basic")
            for row in blocks
        )
    return list(dict.fromkeys(dejennings.Copy(src, dst, n) for dst, src, n, _ in rows))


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
    and entries kept: the run's end state as the image; a cartridge's bank 0 over its
    windows."""
    img.mem[:] = state.ram
    if img.kind == media.CRT:
        _bank0(img, img.mem)
    return img


def _bank0(img, mem):
    """``mem`` with the cartridge image ``img``'s bank 0 chips placed at their windows."""
    for _, bank, addr, data in media.windows(img.cart):
        if not bank:
            mem[addr : addr + len(data)] = np.frombuffer(data, np.uint8)
    return mem


def banked(img, facts, notes=None):
    """``(views, spaces)`` of a cartridge run. Fill ``notes`` with beam annotations by section.
    ``views`` holds the ``(start, mapping)`` pairs of
    ``facts`` the C64's listing takes, every start run outside the cartridge's chips
    or from bank 0 under each mapping it ran under (``Facts.banks``; ``mapping`` None for a
    start the run kept none of), and ``spaces`` ``{key: (Image, Oracle)}`` of each bank but 0
    (:func:`media.cart_spaces`), keyed ``romlN`` or ``romhN``, with the facts of the starts
    the run fetched from that bank's chip under the mappings it fetched them under as its
    oracle (:func:`keyed`). A start run under several mappings is in each listing it ran in."""
    banks, on = media.cart_views(img, facts.banks)
    mapped = {a for a, vs in facts.banks.items() if vs}
    views = on.pop(None, set()) | {(a, None) for a in set(facts.starts) - mapped}
    spaces = {
        key: (bank_img, keyed(facts, on.get(key, ()))) for key, (bank_img, _) in banks.items()
    }
    if notes is not None:
        notes.update({key: beams(facts, on.get(key, ())) for key in banks})
        notes[img.space] = beams(facts, views)
    return views, spaces


def _grouped(rows):
    out = {}
    for key, values in rows:
        out.setdefault(key, set()).update(values)
    return {k: frozenset(v) for k, v in out.items()}


def keyed(facts, views):
    """The dejennings ``Oracle`` of observed ``facts`` at ``views``, ``(start, mapping)``
    pairs: those starts executed, their interrupt entries, and the edges, fetches and
    accesses the run made at each start under that mapping (``Facts.bank_edges``,
    ``bank_fetches``, ``bank_accesses``; an edge that changes the mapping is its source
    mapping's); with ``mapping`` None, every one of the start's (:func:`restrict`)."""
    views = frozenset(views)
    flat = frozenset(a for a, v in views if v is None)
    given = restrict(facts_oracle(facts), {a for a, _ in views})
    mapped = {pc for pc, _ in facts.bank_entry_beams}
    local = {pc for pc, v in facts.bank_entry_beams if (pc, v) in views}
    entries = given.entries - (mapped - local - flat)
    given = dataclasses.replace(
        given,
        entries=entries,
        entry_kinds={p: k for p, k in given.entry_kinds.items() if p in entries},
    )
    edges = {(p, q) for p, v, q, _ in map(tuple, facts.bank_edges) if (p, v) in views}
    fetches = _grouped(
        [(a, ops) for a, ops in given.fetches.items() if a in flat]
        + [(p, ops) for (p, v), ops in facts.bank_fetches.items() if (p, v) in views]
    )
    accesses = _grouped(
        [(k, at) for k, at in given.accesses.items() if k[0] in flat]
        + [
            ((p, bool(store)), at)
            for (p, store, v), at in facts.bank_accesses.items()
            if (p, v) in views
        ]
    )
    return dataclasses.replace(
        given,
        edges=frozenset(e for e in given.edges if e[0] in flat) | edges,
        fetches=fetches,
        accesses=accesses,
    )


def restrict(given, pcs):
    """The dejennings ``Oracle`` of ``given``'s facts of the starts ``pcs``: their execution,
    edges from them, fetches, accesses and entries."""
    pcs = frozenset(pcs)
    return dataclasses.replace(
        given,
        executed=given.executed & pcs,
        edges=frozenset(e for e in given.edges if e[0] in pcs),
        fetches={a: v for a, v in given.fetches.items() if a in pcs},
        accesses={k: v for k, v in given.accesses.items() if k[0] in pcs},
        entries=given.entries & pcs,
        entry_kinds={a: k for a, k in given.entry_kinds.items() if a in pcs},
    )


def _shown(insns, start, target):
    """Whether decoding ``insns`` shows ``start`` pass to ``target``: a static successor or
    callee, a return behind an executed call, or an ``RTI``, which resumes whatever it left."""
    insn = insns[start]
    if insn.mn == "RTS":
        call = insns.get((target - 3) & 0xFFFF)
        return call is not None and call.mn == "JSR"
    return insn.mn == "RTI" or target == insn.target or target in (t for _, t in insn.succ)


def image_oracle(img, facts):
    """The dejennings ``Oracle`` that lists ``img`` offline with what a run's ``facts`` add to
    its bytes: the starts in its segments fetched from RAM with the opcode it holds, under the
    mappings that fetched it (:func:`keyed`; a start the run kept no mapping of counts as RAM),
    the interrupt entries among them, their accesses, the opcodes of a start that ran several,
    and the edges decoding ``img`` does not show. An edge to an interrupt entry is left out."""
    loaded, held = img.loaded(), img.mem.tolist()
    rows = [*facts.bank_fetches.items()]
    mapped = {pc for (pc, _), _ in rows}
    rows += [((pc, None), ops) for pc, ops in facts.fetches.items() if pc not in mapped]
    views = {
        (pc, v)
        for (pc, v), ops in rows
        if loaded[pc] and held[pc] in ops and (v is None or fetch.device(pc, v) == "ram")
    }
    given = keyed(facts, views)
    insns = {pc: dejennings.decode(img.mem, pc) for pc in given.executed}
    return dataclasses.replace(
        given,
        edges=frozenset(
            e for e in given.edges if e[1] not in facts.entries and not _shown(insns, *e)
        ),
        fetches={pc: ops for pc, ops in given.fetches.items() if len(ops) > 1},
    )


def cart_stages(img, stages_, views):
    """The dejennings ``Stage``\\ s of a cartridge's run ``stages_`` (``freerun.Stage``) the
    C64's listing takes: each stage's memory with bank 0 over the cartridge's windows
    (:func:`settle`), its facts those of ``views`` (:func:`banked`, :func:`keyed`)."""
    out = []
    for k, st in enumerate(stages_):
        got = dejennings.Stage.of(st, k)
        mem = _bank0(img, np.array(got.mem, np.uint8))
        out.append(dataclasses.replace(got, mem=mem, oracle=keyed(st.facts, views)))
    return out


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


def call_counts(img, want=(), calls=None):
    """``[(song, calls)]`` of the songs to certify (:func:`songs`): ``calls`` play calls for
    every song, a song's own of a ``{song: calls}`` map, or None for forever."""
    each = calls if isinstance(calls, Mapping) else dict.fromkeys(songs(img, want), calls)
    return [(s, each.get(s)) for s in songs(img, want)]


def scope(counts):
    """What play's certification holds per song of ``counts`` ``[(song, calls)]``: that many
    play calls, or every call (``forever``) where ``calls`` is None."""
    return ", ".join(
        "song %d %s" % (song, "forever" if n is None else "for %d calls" % n) for song, n in counts
    )


def documented_calls(img, path, want=()):
    """Each song's play-call bound for certification, None when unlisted."""
    return documented(img, path, want)[1]


def documented(img, path, want=(), fallback=FRAMES):
    """Per-song observation frames and certification calls from HVSC Songlengths.md5."""
    if img.kind not in SID_KINDS:
        raise RunError("--songlengths needs a .sid")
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
    listed = lengths.get(hashlib.md5(img.sid).hexdigest(), ())
    video = memmap.video(is_ntsc(img))
    period = 1000 * video.cycles_per_frame
    frames, calls = {}, {}
    for song in songs(img, want):
        if song > len(listed):
            frames[song], calls[song] = fallback, None
            continue
        ticks = round(listed[song - 1] * 1000) * video.clock_hz
        frames[song] = (ticks + period - 1) // period
        calls[song] = song_calls(img.sid, song, lengths)
        if interrupt_driven(img):
            frames[song] = calls[song]
    return frames, calls


def observed_extents(oracle_, mem, facts, state=None):
    """Presentation rows for one generation of the C64 address space."""
    copied = tuple((dst, dst + n) for dst, _, n, _ in facts.copies)
    rows = typed.rows(oracle_, mem, VOLATILE, state, copied=copied)
    return [dejennings.Extent(**row) for row in rows]


def program_rows(img, frames, inputs, drives, *, bus=None):
    """Whole-run access evidence and the end listing's observed rows for why."""
    got = stages(img, frames, inputs=inputs, drives=drives, end=True, bus=bus)
    staged, state = got[0], got[1]
    facts = joined(staged)
    mem = state.ram
    if img.kind == media.CRT:
        views, _ = banked(img, facts)
        staged = cart_stages(img, staged, views)
        mem = _bank0(img, np.array(mem, np.uint8))
    return facts, observed_extents(dejennings.end_facts(staged), mem, facts, state)


def observed_stages(staged, facts, original):
    """Apply each stage's own access set and instruction forms to its memory."""
    out = []
    for k, item in enumerate(staged):
        stage = item if isinstance(item, dejennings.Stage) else dejennings.Stage.of(item, k)
        rows = observed_extents(stage.oracle, stage.mem, facts, original[k].state)
        out.append(dataclasses.replace(stage, extents=tuple(rows)))
    return out


def certified_layout(img, counts, workers=pool.DEFAULT):
    """Detect the play layout from (song, call limit) pairs, without synthetic runs."""
    init, play = _at(img, "init"), _at(img, "play")
    wanted = [song for song, _ in counts]
    begun = song_init.starts(img, init, play, wanted, VOLATILE)
    images = [bytes(s.memory) for s in begun]
    got = pool.certify(images, play, VOLATILE, [n for _, n in counts], workers)
    return layout.layout(
        got,
        images,
        [play],
        VOLATILE,
        lookup,
        machine=pool.machine() if got.banks is not None else None,
    )


def extents(img, want=(), calls=None, workers=pool.DEFAULT):
    """``dejennings.Extent``\\ s of darc-cyty's presentation extents of play's certified facts
    from each song's start state, or ``[]`` with the reason on stderr when there is no play or
    awhbitahl cannot certify it. ``calls`` maps a song to its play-call count, certified in
    length mode; a song without one is certified forever, all in one ``facts.certify`` whose
    states each keep their own scope, in up to ``workers`` threads. The scope held goes to
    stderr."""
    init, play = _at(img, "init"), _at(img, "play")
    if img.kind not in SID_KINDS or init is None or play is None:
        return []
    counts = call_counts(img, want, calls)
    try:
        lay = certified_layout(img, counts, workers)
    except (certified.Unproven, RuntimeError) as e:
        print("no extents: play is not certified (%s): %s" % (scope(counts), e), file=sys.stderr)
        return []
    print("extents: play certified %s" % scope(counts), file=sys.stderr)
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
    absolute=False,
    capture=None,
):
    """Group writes by frame, with relative cycles or absolute machine clocks."""
    if frames < 1:
        raise RunError("--frames must be at least 1")
    play = None
    if program(img):
        start = entry(img)
    else:
        songs(img, [song])
        start, play = _at(img, "init"), _at(img, "play")
    try:
        events = timed.scheduled(run_inputs(img, inputs), is_ntsc(img))
        if interrupt_driven(img):
            rows = _interrupt(
                "record",
                img,
                frames,
                song,
                frame_pc,
                events,
                drives,
                progress,
                detail,
                absolute,
                capture,
            )
        else:
            rows = sidlog.record(
                img,
                start,
                frames,
                song,
                play,
                frame_pc,
                events,
                drives,
                progress,
                detail,
                _media(img),
                absolute,
                capture,
            )
    except (RomFetchError, RuntimeError, ValueError) as e:
        raise RunError(str(e)) from e
    return rows if include_init else rows[1:]
