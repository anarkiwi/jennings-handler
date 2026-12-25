"""``jennings-handler where`` and ``who-writes``: queries over the run ``--run`` makes of any
input the app loads that is not a ``.sid``: where a value lives in RAM at the run's cuts, and
who last wrote each byte of a range up to a cut (:mod:`jennings_handler.run`); and ``tracks``,
a disk image's track map (:mod:`jennings_handler.tracks`)."""

from __future__ import annotations

import json
from pathlib import Path
import argparse
import sys

import dejennings
from vagrant_moses import memmap

from . import survey, scanout, history, memory, voices, control, media, temporal
from . import routine, variables
from . import drives as drive_options, inputs as input_options, run, tracks, proof, links
from . import workers as pool
from .debug import CommandError, image_options, session_image
from .debug import _addr as addr
from .result import answer, observed_scope

__all__ = ["why", "COMMANDS", "main", "parse_range", "parse_value", "where_lines", "writes_lines"]

#: Addresses a ``where`` line shows before it counts the rest, by default.
SHOWN = 32
CUTS_HELP = "end, unpacked, pc=ADDR, cycle=N or stage=K (a number decimal, 0x or $ hexadecimal)"


def parse_value(words, text=None):
    """The bytes ``words`` (hex bytes in memory order, ``$`` or ``0x`` allowed, two digits a
    byte) or ``text`` (latin-1) name.

    Raises:
      CommandError: neither names a byte, or a word is not hex bytes.
    """
    if text is not None:
        return text.encode("latin-1")
    out = bytearray()
    for w in words:
        digits = w.lower().lstrip("$").removeprefix("0x")
        if not digits or len(digits) % 2:
            raise CommandError("not hex bytes: %r" % w)
        try:
            out += bytes.fromhex(digits)
        except ValueError as e:
            raise CommandError("not hex bytes: %r" % w) from e
    if not out:
        raise CommandError("give a VALUE or --text")
    return bytes(out)


def parse_range(text):
    """``(lo, hi)`` of ``ADDR``, ``LO-HI`` or ``LO:HI`` (hex, inclusive)."""
    lo, sep, hi = text.replace(":", "-").partition("-")
    lo, hi = addr(lo), addr(hi) if sep else None
    if hi is not None and hi < lo:
        raise CommandError("empty range: %r" % text)
    return lo, hi


def _addresses(at, shown):
    more = " and %d more" % (len(at) - shown) if len(at) > shown else ""
    return " ".join("$%04X" % a for a in at[:shown]) + more


def _cut_head(name, state):
    return "%-12s cycle %d pc $%04X" % (name, state.cycle, state.pc)


def where_lines(got, shown=SHOWN):
    """Lines of :func:`jennings_handler.run.where`'s ``[(cut, state, addresses)]``: each cut's
    cycle, pc and addresses, then what is new and gone since the cut before it reached."""
    out, last = [], None
    for name, state, at in got:
        if state is None:
            out.append("%-12s not reached" % name)
            continue
        found = "%d at %s" % (len(at), _addresses(at, shown)) if at else "none"
        out.append("%s: %s" % (_cut_head(name, state), found))
        if last is not None:
            new = sorted(set(at) - set(last))
            gone = sorted(set(last) - set(at))
            if new or gone:
                out.append(
                    "%-12s new %s; gone %s"
                    % ("", _addresses(new, shown) or "none", _addresses(gone, shown) or "none")
                )
        last = at
    return out


def _writer(w):
    op = "" if w["op"] is None else ", op $%02X" % w["op"]
    return "$%04X (%s%s)" % (w["pc"], w["kind"], op)


def writes_lines(got, lo, hi=None, log=False):
    """Lines of a ``freerun.WhoWrites`` of ``lo..hi``: each byte's last writer (or that no
    write changed it) and, with ``log``, every write kept, oldest first."""
    hi = lo if hi is None else hi
    out = []
    for a in range(lo, hi + 1):
        w = got.last.get(a)
        what = "by %s at cycle %d" % (_writer(w), w["cycle"]) if w else "no write changed it"
        out.append("$%04X  %s" % (a, what))
    if log:
        if got.dropped:
            out.append("%d earlier writes dropped" % got.dropped)
        for w in got.log:
            out.append(
                "cycle %d  $%04X  $%02X -> $%02X  by %s"
                % (w["cycle"], w["addr"], w["old"], w["value"], _writer(w))
            )
    return out


def _common(ap, what="any input the app loads but a .sid"):
    image_options(ap, what)
    ap.add_argument(
        "--frames",
        type=int,
        default=run.FRAMES,
        metavar="N",
        help="frames the run takes from the entry (default %(default)s)",
    )
    input_options.options(ap)
    drive_options.options(ap)


def _where_parser(prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Where a value lives in RAM at cuts of the run --run makes, and what is new "
        "and gone from one cut to the next.",
    )
    _common(ap)
    ap.add_argument("value", nargs="*", metavar="VALUE", help="hex bytes in memory order")
    ap.add_argument("--text", help="the value as text instead")
    ap.add_argument(
        "--at",
        action="append",
        metavar="CUT",
        help="a cut to search at, in order: %s (default cycle=0 and end)" % CUTS_HELP,
    )
    ap.add_argument(
        "--max",
        type=int,
        default=SHOWN,
        metavar="N",
        help="addresses shown per line (default %(default)s)",
    )
    return ap


def _writes_parser(prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Who last wrote each byte of a range in the run --run makes, up to a cut.",
    )
    _common(ap)
    ap.add_argument("range", metavar="RANGE", help="ADDR, LO-HI or LO:HI (hex, inclusive)")
    ap.add_argument("--at", default="end", metavar="CUT", help="the cut: %s" % CUTS_HELP)
    ap.add_argument("--log", action="store_true", help="every write kept, oldest first")
    ap.add_argument("--limit", type=int, metavar="N", help="the most writes the log keeps")
    return ap


def _image(args):
    img = session_image(args, replay=True)
    run.runnable(img)
    if args.frames < 1:
        raise CommandError("--frames must be at least 1")
    return img


def _where(args):
    value = parse_value(args.value, args.text)
    if args.max < 1:
        raise CommandError("--max must be at least 1")
    at = args.at or ("cycle=0", "end")
    img = _image(args)
    on = drive_options.chosen(img, args.drives, args.no_drive)
    got = run.where(img, args.frames, value, at, _tty(), args.inputs, on)
    return where_lines(got, args.max)


def _writes(args):
    lo, hi = parse_range(args.range)
    if args.limit is not None and args.limit < 1:
        raise CommandError("--limit must be at least 1")
    img = _image(args)
    on = drive_options.chosen(img, args.drives, args.no_drive)
    got = run.who_writes(img, args.frames, lo, hi, args.at, args.limit, _tty(), args.inputs, on)
    if got is None:
        return ["%s not reached" % args.at]
    return writes_lines(got, lo, hi, args.log)


def _why_parser(prog):
    ap = argparse.ArgumentParser(prog=prog)
    _common(ap, "a program, .sid or saved run")
    ap.description = (
        "Explain a byte, range:LO-HI, memory[:LO-HI], access:ADDR (program) or "
        "access:PC (SID), origin:ADDR, routine:PC, variable:ADDR, voices, "
        "history:PC, unreachable:TARGET, indirect:PC, pixel:X,Y, side, cell or repeat."
    )
    ap.add_argument("query", metavar="QUERY")
    ap.add_argument(
        "--semantics",
        action="store_true",
        help="include routine semantics (default for routine:PC)",
    )
    selection = ap.add_mutually_exclusive_group()
    selection.add_argument("--cycle", type=int, help="exact store cycle")
    selection.add_argument(
        "--frame", type=int, help="last store in raster frame or hosted SID call"
    )
    ap.add_argument("--addressed", action="store_true", help="include address dependencies")
    ap.add_argument("--control", action="store_true", help="include observed branch dependencies")
    ap.add_argument("--song", type=int, action="append", default=[])
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--calls", type=int)
    group.add_argument("--songlengths")
    ap.add_argument("--stride", type=int, metavar="N", help="sample every Nth byte of range:LO-HI")
    direction = ap.add_mutually_exclusive_group()
    direction.add_argument(
        "--reads", dest="store", action="store_const", const=False, help="range loads only"
    )
    direction.add_argument(
        "--writes", dest="store", action="store_const", const=True, help="range stores only"
    )
    ap.add_argument("--expect", choices=("song", "synthetic", "observed", "none"))
    ap.add_argument("--json", action="store_true")
    pool.options(ap)
    return ap


def _describe_parser(prog):
    ap = argparse.ArgumentParser(prog=prog)
    _common(ap, "a program, SID or saved run")
    ap.add_argument("--routine", type=addr, metavar="PC")
    ap.add_argument("--mapping", type=addr)
    ap.add_argument("--generation", type=int)
    ap.add_argument("--body", type=int, help="select a fetched routine body variant")
    ap.add_argument("--song", type=int, action="append", default=[])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--routines", action="store_true")
    ap.add_argument("--variables", action="store_true")
    return ap


def _analysis(args):
    analysis = None
    if Path(args.image).is_dir():
        from .snapshot import restore  # pylint: disable=import-outside-toplevel

        img, analysis = restore(args.image)
    else:
        img = _image(args)
    return img, analysis


def _describe(args):
    img, analysis = _analysis(args)
    trace, scope = temporal.trace_for(
        img,
        args.frames,
        args.inputs,
        drive_options.chosen(img, args.drives, args.no_drive),
        analysis,
        args.song,
        _tty(),
    )
    result = routine.describe(
        trace,
        scope,
        args.routine,
        mapping=args.mapping,
        generation=args.generation,
        body=args.body,
    )
    if args.variables != args.routines:
        if args.variables:
            result.pop("routines", None)
            result.pop("edges", None)
            result["chain"] = [json.dumps(row) for row in result["variables"]]
        else:
            result.pop("variables", None)
    if args.json:
        print(json.dumps(result))
    else:
        print(*result["chain"], sep="\n")
    return 0


def _why(args):
    if args.semantics and not args.query.startswith("routine:"):
        raise CommandError("--semantics needs routine:PC")
    img, analysis = _analysis(args)
    frames, calls = args.frames, args.calls
    if args.songlengths:
        frames, calls = run.documented(img, args.songlengths, args.song, frames)
    result = why(
        img,
        args.query,
        frames,
        args.song,
        calls,
        args.inputs,
        drive_options.chosen(img, args.drives, args.no_drive),
        analysis,
        args.workers,
        selection=temporal.Selection(args.cycle, args.frame, args.addressed, args.control),
        stride=args.stride,
        store=args.store,
    )
    if args.json:
        print(json.dumps(result))
    else:
        print(*result["chain"], f'origin {result["origin"]}', f'scope {result["scope"]}', sep="\n")
    return int(args.expect is not None and args.expect != result["origin"])


def _span(query, stride, store):
    span = None
    if query.startswith("range:"):
        lo, hi = parse_range(query[6:])
        if hi is None:
            raise CommandError("expected range:LO-HI")
        if stride is not None and stride < 1:
            raise CommandError("--stride must be positive")
        span = range(lo, hi + 1, stride or 1)
    elif stride is not None or store is not None:
        raise CommandError("--stride, --reads and --writes require range:LO-HI")
    return span


def _program_why(img, query, frames, inputs, drives, analysis, span, store):
    if span:
        if analysis is None:
            observed = run.observe(img, frames, (), _tty(), inputs, drives)
        else:
            observed, frames = analysis.observed, analysis.frames
        return links.access_range(query, span, store, observed, observed_scope(frames))
    pc = query.startswith("pc:")
    point = query.startswith("pixel:")
    a = None if point else addr(query.removeprefix("pc:"))
    if analysis:
        evidence = getattr(analysis, "raster", None)
        frames = analysis.frames
        observed = analysis.observed
        rows = getattr(analysis, "rows", ())
    else:
        bus = scanout.Scanout()
        observed, rows = run.program_rows(img, frames, inputs, drives, bus=bus)
        evidence = bus.finish()
    if point:
        if evidence is None:
            raise run.RunError("saved run lacks raster evidence")
        x, y = map(int, query[6:].split(","))
        pixel = evidence.pixel(x, y)
        return answer(
            query,
            list(scanout.pixel_lines(pixel)),
            observed_scope(frames),
            origin="observed",
            what="pixel",
            pixel=pixel,
        )
    chain = links.observed_links(observed, a, pc)
    if evidence:
        chain.extend(evidence.lines(a, pc))
    for site, cell, kind in sorted(observed.io_beams):
        if memmap.COLOUR_RAM <= cell <= memmap.COLOUR_LAST and (site if pc else cell) == a:
            chain.append(f"colour RAM ${cell:04X} {kind} at ${site:04X}")
    if not pc:
        chain.extend(_row_lines(rows, a))
        for k, group in enumerate(getattr(analysis, "stage_rows", ())):
            chain.extend(_row_lines(group, a, f"stage{k} "))
        got = (
            analysis.writers
            if analysis
            else run.who_writes(img, frames, a, inputs=inputs, drives=drives)
        )
        chain.extend(writes_lines(got, a))
    return answer(query, chain, observed_scope(frames))


def _execution(img, query, frames, inputs, drives, analysis, want, selection):
    if query.startswith(("origin:", "access:", "routine:", "variable:")):
        kind, _, text = query.partition(":")
        address = addr(text)
        trace, scope = temporal.trace_for(
            img,
            frames,
            inputs,
            drives,
            analysis,
            want,
            _tty(),
            address if kind == "access" else None,
        )
        if kind == "routine":
            return routine.explain(query, trace, address, scope)
        if kind == "variable":
            return variables.explain(query, trace, address, scope)
        return temporal.explain(query, trace, address, scope, selection)

    if query.startswith(("unreachable:", "indirect:")):
        address = addr(query.split(":", 1)[1])
        if not run.program(img) or img.kind in (media.CRT, media.TAP):
            raise run.RunError("control flow needs a C64 RAM program")
        if analysis is None:
            facts = run.observe(img, frames, progress=_tty(), inputs=inputs, drives=drives)
        else:
            if not hasattr(analysis, "initial"):
                raise run.RunError("saved run lacks the initial image")
            img, facts, frames = analysis.initial, analysis.observed, analysis.frames
        return control.explain(img, query, address, facts, frames, _tty())
    if not run.program(img):
        raise run.RunError("history needs a program")
    pc = addr(query[8:])
    if analysis is not None:
        sites = getattr(analysis, "history", None)
        if sites is None:
            raise run.RunError("saved run lacks instruction history")
        return history.explain(query, pc, sites, analysis.observed, analysis.frames)
    recorder = history.Recorder(pc)
    stages = run.stages(img, frames, _tty(), inputs, drives, history=recorder)
    return history.explain(query, pc, recorder.sites, run.joined(stages), frames)


def _interrupt_why(img, query, frames, want, calls, inputs, drives, analysis, span, store):
    if query == "repeat" or query.startswith(("cell:", "side:")):
        raise run.RunError("query needs a SID with play")
    if analysis is None:
        analysis = run.interrupt_analysis(
            img, calls if isinstance(calls, int) else frames, want, _tty(), inputs, drives
        )
    if span:
        return links.access_range(query, span, store, analysis.observed, analysis.scope)
    pc = query.startswith("pc:")
    a = addr(query.removeprefix("pc:"))
    return links.interrupt_links(analysis, query, a, pc)


def _memory_why(query, img, want, calls, workers, analysis):
    if run.program(img) or run.interrupt_driven(img):
        raise run.RunError(f"{query.partition(':')[0]} needs a SID with play")
    kind, _, value = query.partition(":")
    selection = None
    if kind == "access":
        selection = addr(value)
    elif kind == "memory":
        lo, hi = parse_range(value) if query != "memory" else (0, 65535)
        selection = range(lo, (lo if hi is None else hi) + 1)
    if analysis is None:
        counts = run.call_counts(img, want, calls)
        layout = run.certified_layout(img, counts, workers)
    else:
        layout, counts = analysis.lay, analysis.counts
    if kind == "voices":
        return voices.explain(query, layout, counts)
    if kind == "access":
        return memory.access(query, layout, counts, selection)
    return memory.explain(query, layout, counts, selection)


def why(
    img,
    query,
    frames=run.FRAMES,
    want=(),
    calls=None,
    inputs=(),
    drives=(),
    analysis=None,
    workers=pool.DEFAULT,
    *,
    selection=temporal.Selection(),
    stride=None,
    store=None,
):
    """Explain a query from a run or restored analysis, a .sid's play certified in up to
    ``workers`` threads."""
    if selection != temporal.Selection() and not query.startswith("origin:"):
        raise run.RunError("store selection and dependencies require origin:ADDR")
    span = _span(query, stride, store)
    if query.startswith(
        ("history:", "unreachable:", "indirect:", "origin:", "routine:", "variable:")
    ) or (run.program(img) and query.startswith("access:")):
        return _execution(img, query, frames, inputs, drives, analysis, want, selection)
    if query in ("memory", "voices") or query.startswith(("memory:", "access:")):
        return _memory_why(query, img, want, calls, workers, analysis)
    if run.interrupt_driven(img):
        return _interrupt_why(
            img, query, frames, want, calls, inputs, drives, analysis, span, store
        )
    if query == "repeat":
        if run.program(img):
            raise run.RunError("repeat needs a .sid")
        states, play = (
            proof.starts(img, want) if analysis is None else (analysis.states, analysis.play)
        )
        limit = frames if calls is None else calls
        return links.recurrence(states, play, limit)
    if run.program(img):
        return _program_why(img, query, frames, inputs, drives, analysis, span, store)
    if analysis is None:
        observed = run.observe(img, frames, want, _tty(), inputs, drives)
        analysis = proof.analyze(img, observed, want, calls, workers)
    return _certified_why(query, analysis, img, span, store)


def _certified_why(query, analysis, img, span, store):
    if span:
        return links.access_range(
            query, span, store, analysis.observed, run.scope(analysis.counts), analysis
        )
    return links.explain(analysis, query, img)


def _row_lines(rows, a, prefix=""):
    for row in rows:
        if row.start <= a < row.end:
            yield f"{prefix}{row.name} ${row.start:04X}-${row.end - 1:04X}"


def _tty():
    return sys.stderr.isatty()


#: ``{name: (help, parser, run)}`` of the queries.
COMMANDS = {
    "describe": ("summarize observed routines and RAM variables", _describe_parser, _describe),
    "why": ("explain memory, an instruction, a branch or a repeat", _why_parser, _why),
    "where": ("where a value lives in RAM at cuts of the run", _where_parser, _where),
    "who-writes": ("who last wrote each byte of a range in the run", _writes_parser, _writes),
    "tracks": tracks.COMMAND,
    "survey": survey.COMMAND,
}


def main(name, argv, prog):
    """Run the query ``name`` (of :data:`COMMANDS`) with ``argv``."""
    _, make, fn = COMMANDS[name]
    args = make(prog).parse_intermixed_args(argv)
    try:
        if name in ("why", "describe"):
            return fn(args)
        lines = fn(args)
    except (dejennings.LoadError, CommandError, ValueError, RuntimeError, OSError) as e:
        print("%s: error: %s" % (prog, e), file=sys.stderr)
        return 2 if name in ("why", "describe") else 1
    for line in lines:
        print(line)
    return 0
