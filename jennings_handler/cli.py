"""jennings-handler: disassemble, cross-reference, search, summarise and debug any C64 file.

Every dejennings command (dis, xref, find, info, hex, trace) over a PRG, a VICE snapshot, a
dump, PATH@ADDR, a .sid, a .crt (its banks each an address space), or a file inside a disk
image, tape image, zip, gzip or PC64 file,
``debug``, a debugger session (:mod:`jennings_handler.debug`), ``where`` and
``who-writes``, queries over the run, and ``tracks``, a disk image's track map
(:mod:`jennings_handler.query`).
"""

from __future__ import annotations

import contextlib
import io
import sys
from dataclasses import replace
from types import SimpleNamespace

import dejennings
from dejennings.cli import FrontEnd
from dejennings.cli import main as dejennings_main

from . import display, live, scanout, history
from . import ask, reduce, debug, proof, serve, sidtrace, snapshot, drives, inputs, media, query
from . import digi, disk, identify, run, workers
from . import remote, inspection, extract, accessfile, compare, timeline, dap, unpack
from .load import load, load_run

__all__ = ["Front", "main"]

PROG = "jennings-handler"
#: Frames ``--run`` takes by default: per song for a .sid, else from the entry.
FRAMES = run.FRAMES


class Front(FrontEnd):
    """jennings-handler's options, loader, run facts, their notes and the run's drive spaces,
    hooked into dejennings."""

    title = "jennings-handler options (any command)"

    def options(self, group):
        debug.file_option(group)
        group.add_argument(
            "--extract", metavar="DIR", help="export dis --run --stages images and manifest"
        )
        group.add_argument("--ram-vectors", action="store_true", help="name C64 RAM vectors")
        group.add_argument("--reu", metavar="FILE", help="raw REU dump for static bank listings")
        group.add_argument(
            "--reu-bank",
            metavar="BANK[:ENTRY]",
            action="append",
            help="list a hex REU bank with optional hex entry (repeatable, static dis/info/xref)",
        )
        group.add_argument(
            "--annotations", metavar="FILE", help="apply debugger RAM labels, comments and regions"
        )
        group.add_argument(
            "--identify",
            action="store_true",
            help="show SIDId player or Exomizer evidence in info or static dis",
        )
        group.add_argument(
            "--run",
            action="store_true",
            help="run the program first on a C64 with ROMs and interrupts; its observed facts "
            "are the oracle (a .sid also gets darc-cyty extents of play's certified facts), and "
            "a program that is not a .sid is listed from the run's end state, reported on stderr; "
            "a drive that ran code outside its DOS ROM is listed in its own address space; a .crt "
            "runs from its reset, each bank listed with its own facts, and a .tap from READY in "
            "the datasette, LOAD and RUN typed unless --keys types",
        )
        group.add_argument(
            "--stages",
            dest="staged",
            action="store_true",
            help="with --run on a program that is not a .sid: one listing per stage of the run, "
            "cut at each first execution of a byte it wrote, each from its memory at the cut "
            "and its own facts",
        )
        group.add_argument(
            "--frames",
            type=int,
            default=FRAMES,
            metavar="N",
            help="with --run: frames per song (.sid), else frames from the entry, a cartridge's "
            "reset or a tape's READY (default %(default)s)",
        )
        group.add_argument(
            "--song",
            type=int,
            action="append",
            default=[],
            metavar="N",
            help="with --run: the songs to run, from 1 (default every song)",
        )
        group.add_argument(
            "--songlengths",
            metavar="FILE",
            help="with --run on a .sid: run and certify each song for its documented length "
            "in this HVSC Songlengths.md5 (needs the sid extra); an unlisted song, and every "
            "song without this option, is certified forever",
        )
        group.add_argument(
            "--pixel",
            nargs=2,
            type=int,
            action="append",
            default=[],
            metavar=("X", "Y"),
            help="explain an active-window pixel in dis or info --run",
        )
        group.add_argument(
            "--access-log", action="store_true", help="retain CPU transfers in a saved program run"
        )
        group.add_argument("--save", metavar="DIR", help="save a run snapshot")
        group.add_argument("--synth", action="store_true", help="include synthetic play facts")
        workers.options(group)
        inputs.options(group)
        drives.options(group)

    def load(self, args, loader, path, base, kind):
        img = (load_run if args.run else load)(path, base, kind, args.file)
        if args.run:
            run.runnable(img)
        if args.reu or args.reu_bank:
            if (
                args.run
                or args.command not in ("dis", "info", "xref")
                or not (args.reu and args.reu_bank)
            ):
                raise dejennings.LoadError(
                    "use --reu FILE --reu-bank BANK[:ENTRY] with static dis/info/xref"
                )
            args.reu_spaces = inspection.reu_spaces(args.reu, args.reu_bank)
        if args.identify:
            if args.command not in ("info", "dis") or args.run:
                raise dejennings.LoadError("--identify needs static info or dis")
            hits = img.header["identification"] = identify.identify(img)
            if args.command == "info" and not args.json:
                print("matches   " + (", ".join(map(identify.describe, hits)) or "unknown"))
        if img.kind == media.CRT and args.command == "info" and not args.json:
            print("\n".join(media.cart_lines(img)))
        return img

    def names(self, args, img):
        if args.ram_vectors and (img.space != "c64" or img.kind == media.CRT):
            raise dejennings.LoadError("--ram-vectors needs a C64 RAM image")
        defaults = live.RAM_NAMES if args.ram_vectors else {}
        if not args.annotations:
            return defaults
        if img.space != "c64" or img.kind == media.CRT:
            raise dejennings.LoadError("--annotations needs a C64 RAM image")
        names, args.ram_notes, spans = live.ram_annotations(args.annotations)
        img.extents.extend(spans)
        return defaults | names

    def facts(self, args, img):
        if args.extract is not None and not (args.command == "dis" and args.run and args.staged):
            raise run.RunError("--extract needs dis --run --stages")
        if not args.run:
            _needs_run(args)
            return None, []
        if args.frames < 1:
            raise run.RunError("--frames must be at least 1")
        progress = sys.stderr.isatty()
        args.run_drives = drives.chosen(img, args.drives, args.no_drive)
        _resumed(img)
        _prepare(args, img)
        if args.staged:
            _stage_facts(args, img, progress)
            return None, []
        frames, calls = args.frames, None
        if args.songlengths and img.kind in ("psid", "rsid"):
            frames, calls = run.documented(img, args.songlengths, args.song, args.frames)
        if run.program(img):
            staged, state = _staged(img, args, progress)
            facts = args.run_facts = run.joined(staged)
            run.settle(img, state)
            observed = dejennings.end_facts(_spaces(args, img, state, staged))
            rows = run.observed_extents(observed, img.mem, facts, state)
            if hasattr(args, "raster"):
                rows = list(args.raster.classify(rows))
            if args.save:
                args.analysis.observed = facts
                args.analysis.rows = rows
            run.name_entries(img, facts, observed)
            return observed, rows
        facts, ends = _sid_facts(args, img, frames, progress)
        if calls:
            print(
                ", ".join(f"song {s} ran {n} frames" for s, n in frames.items()),
                file=sys.stderr,
            )
        observed = run.oracle(facts)
        args.run_facts = facts
        _spaces(args, img, ends)
        run.name_entries(img, facts)
        if run.interrupt_driven(img):
            return observed, []
        if args.synth or args.save:
            return _analysis(args, img, facts, observed, calls)
        return observed, run.extents(img, args.song, calls, args.workers)

    def stages(self, args, img):
        return getattr(args, "run_stages", [])

    def copies(self, args, img):
        facts = getattr(args, "run_facts", None)
        if facts is None:
            return []
        if facts.copies_dropped:
            print("the run dropped %d copies" % facts.copies_dropped, file=sys.stderr)
        return run.copies(facts)

    def spaces(self, args, img):
        spaces = getattr(args, "run_spaces", None) or media.cart_spaces(img)
        return spaces | getattr(args, "reu_spaces", {})

    def section_notes(self, args, img):
        if getattr(args, "ram_notes", None) and getattr(args, "roms", False):
            roots = [f"stage{s.index}" for s in args.stages] or [img.space]
            facts = getattr(args, "run_facts", None)
            beams = run.beams(facts) if facts else {}
            return {key + ".rom": beams for key in roots}
        return getattr(args, "bank_notes", {})

    def notes(self, args, img):
        if hasattr(args, "bank_notes"):
            return args.bank_notes[img.space]
        facts = getattr(args, "run_facts", None)
        notes = {} if facts is None else run.beams(facts)
        if hasattr(args, "raster"):
            for site, messages in args.raster.notes().items():
                notes.setdefault(site, []).extend(messages)
            for pixel in args.pixels:
                if getattr(args, "html", False) and img.entries and not args.staged:
                    notes.setdefault(next(iter(img.entries)), []).extend(scanout.pixel_lines(pixel))
                for role, src in pixel["sources"].items():
                    writer = src["writer"]
                    if writer and writer["kind"] == scanout.CPU:
                        notes.setdefault(writer["pc"], []).append(
                            f"pixel ({pixel['x']},{pixel['y']}) {role} ${src['address']:04X} "
                            f"at cycle {src['cycle']}"
                        )
        if getattr(args, "command", None) == "dis":
            for hit in img.header.get("identification", ()):
                notes.setdefault(hit["address"], []).append(identify.describe(hit))
        if getattr(args, "synth", False):
            for pc, lines in args.analysis.notes.items():
                notes.setdefault(pc, []).extend(lines)
        for pc, lines in getattr(args, "ram_notes", {}).items():
            notes.setdefault(pc, []).extend(lines)
        return notes


def _needs_run(args):
    """Refuse each option given that only ``--run`` takes."""
    needs = (
        ("save", "--save"),
        ("access_log", "--access-log"),
        ("pixel", "--pixel"),
        ("synth", "--synth"),
        ("songlengths", "--songlengths"),
        ("staged", "--stages"),
        ("inputs", "--keys, --joy, --restore or --freeze"),
        ("drives", "--drive"),
        ("no_drive", "--no-drive"),
    )
    for dest, flag in needs:
        if getattr(args, dest):
            raise run.RunError("%s needs --run" % flag)
    if args.workers != workers.DEFAULT:
        raise run.RunError("--workers needs --run")


def _prepare(args, img):
    if args.access_log and not (args.save and run.program(img)):
        raise run.RunError("--access-log needs --save on a program")
    if args.pixel and (not run.program(img) or args.command not in ("dis", "info")):
        raise run.RunError("--pixel needs dis or info --run on a program")
    if args.synth and run.program(img):
        raise run.RunError("--synth needs a .sid")
    if args.save and run.program(img):
        writers = run.who_writes(
            img, args.frames, 0, 65535, limit=1, inputs=args.inputs, drives=args.run_drives
        )
        initial = replace(img, mem=img.mem.copy(), entries=dict(img.entries))
        args.analysis = SimpleNamespace(writers=writers, frames=args.frames, initial=initial)


def _sid_facts(args, img, frames, progress):
    options = (img, frames, args.song, progress, args.inputs, args.run_drives)
    if not run.interrupt_driven(img):
        return run.observe(*options, end=True)
    if args.synth:
        raise run.RunError("--synth needs a SID with play")
    args.analysis, ends = run.interrupt_analysis(*options, end=True)
    return args.analysis.observed, ends


def _analysis(args, img, facts, observed, calls):
    try:
        args.analysis = proof.analyze(img, facts, args.song, calls, args.workers)
    except (RuntimeError, ValueError) as exc:
        raise run.RunError(str(exc)) from exc
    print("extents: play certified " + run.scope(args.analysis.counts), file=sys.stderr)
    if args.synth:
        observed = run.oracle(args.analysis.joined)
    return observed, [dejennings.Extent(**e) for e in args.analysis.lay.extents()]


def _resumed(img):
    """Report on stderr a VICE snapshot without chip state to resume with."""
    if img.kind == "vsf" and run.chips(img) is None:
        print(
            "the snapshot has no x64sc chip state: resumed on a booted C64 with its RAM and "
            "registers",
            file=sys.stderr,
        )


def _stage_facts(args, img, progress):
    if args.facts:
        raise run.RunError("the run gives the facts: drop --facts")
    args.run_stages, state = _staged(img, args, progress)
    if args.extract is not None:
        extract.write(args.extract, img, args.run_stages)
    args.run_facts = run.joined(args.run_stages)
    args.run_stages = run.observed_stages(
        _spaces(args, img, state, args.run_stages), args.run_facts, args.run_stages
    )
    if args.save:
        args.analysis.observed = args.run_facts
        args.analysis.stage_rows = [s.extents for s in args.run_stages]


def _staged(img, args, progress):
    """``(stages, state)`` of ``img``'s run from one replay, the end state reported on
    stderr."""
    bus = scanout.Scanout() if args.command in ("dis", "info") or args.save else None
    recorder = history.Recorder() if args.save else None
    with accessfile.capture(args, run.entry(img) if args.access_log else None) as log:
        got = run.stages(
            img,
            args.frames,
            progress,
            args.inputs,
            args.run_drives,
            end=True,
            bus=bus,
            history=recorder,
            accesses=log,
        )
    if bus is not None:
        args.raster = bus.finish()
        try:
            args.pixels = [args.raster.pixel(x, y) for x, y in args.pixel]
        except ValueError as e:
            raise run.RunError(str(e)) from e
        if args.save:
            args.analysis.raster = args.raster
            args.analysis.history = dict(recorder.sites)
        if args.command == "info":
            img.header["raster"] = {"regions": args.raster.regions, "pixels": args.pixels}
            if not args.json:
                for region in args.raster.regions:
                    print(scanout.describe(region))
                for pixel in args.pixels:
                    print(*scanout.pixel_lines(pixel), sep="\n")
        elif args.command == "dis":
            for pixel in args.pixels:
                print(*scanout.pixel_lines(pixel), sep="\n", file=sys.stderr)
    staged, state = got[0], got[1]
    print(run.describe(state), file=sys.stderr)
    return staged, state


def _spaces(args, img, ends, staged=()):
    """Keep the address spaces of a cartridge's banks but 0, each with its own facts, and of
    the run's drives that ran code outside their DOS ROM, from ``ends``, the run's end state
    (a ``.sid``'s per song); the run's ``staged`` as the C64's listing takes them, a
    cartridge's with bank 0 and its facts alone (:func:`run.banked`)."""
    args.run_spaces = {}
    if img.kind == media.CRT:
        args.bank_notes = {}
        views, args.run_spaces = run.banked(img, args.run_facts, args.bank_notes)
        staged = run.cart_stages(img, staged, views)
    args.run_spaces.update(run.drive_spaces(args.run_facts, ends, args.run_drives))
    return staged


COMMANDS = {
    "debug": (debug, "a debugger session: step, break, watch, reverse, who wrote, profile"),
    "dap": (dap, "serve a Debug Adapter Protocol client on stdio"),
    "unpack": (unpack, "recover packed PRGs and observed stages"),
    "timeline": (timeline, "query indexed CPU transfers in a saved run"),
    "compare": (compare, "find first execution differences between two programs"),
    "tape": (inspection, "list, analyse or extract tape files"),
    "history-diff": (inspection, "compare CPU histories exported by debug --connect"),
    "display": (display, "render a VIC-II frame and trace pixels to their source writes"),
    "disk": (disk, "list a directory or create a disk or P00 from PRGs"),
    "serve": (serve, "serve the machine to VICE binary-monitor clients"),
    "diff": (snapshot, "compare two saved runs"),
    "sidtrace": (sidtrace, "trace or compare SID writes per frame"),
    "digi": (digi, "measure SID sample streams and export timed writes, trace CSV and PCM"),
    "ask": (ask, "answer a question by exit status"),
    "reduce": (reduce, "minimize a SID under a test command"),
}


def _help():
    """dejennings' top-level help with ``debug`` and the queries among the commands."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            dejennings_main(["--help"], prog=PROG, front=Front())
        except SystemExit:
            pass
    more = [(name, h) for name, (_, h) in COMMANDS.items()] + [
        (name, h) for name, (h, _, _) in query.COMMANDS.items()
    ]
    text = buf.getvalue().replace("trace}", "trace,%s}" % ",".join(n for n, _ in more))
    head, sep, tail = text.partition("\noptions:")
    rows = "".join("\n    %-19s %s" % m for m in more)
    return head.rstrip("\n") + rows + "\n" + sep + tail


def main(argv=None):
    """Run a dejennings command over any input (:func:`jennings_handler.load.load`),
    ``debug`` (:func:`jennings_handler.debug.main`) or a query
    (:func:`jennings_handler.query.main`)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:2] in (["debug", "--connect"], ["debug", "--vice"]):
        return remote.main(argv[1:], prog=PROG + " debug")
    if argv and argv[0] in COMMANDS:
        return COMMANDS[argv[0]][0].main(argv[1:], prog="%s %s" % (PROG, argv[0]))
    if argv[:1] and argv[0] in query.COMMANDS:
        return query.main(argv[0], argv[1:], prog="%s %s" % (PROG, argv[0]))
    if argv[:1] in (["-h"], ["--help"]):
        print(_help(), end="")
        return 0
    if any(a.split("=")[0] == "--save" for a in argv):
        return snapshot.save_command(argv, PROG, Front())
    return dejennings_main(argv, prog=PROG, front=Front())
