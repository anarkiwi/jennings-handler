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
from types import SimpleNamespace

import dejennings
from dejennings.cli import FrontEnd
from dejennings.cli import main as dejennings_main

from . import ask, reduce, debug, proof, sidtrace, snapshot, drives, inputs, media, query, run
from .load import load

__all__ = ["Front", "main"]

PROG = "jennings-handler"
#: The issue logging that vagrant-moses lists no files on a TAP image.
TAP_LISTING_ISSUE = "anarkiwi/vagrant-moses#102"
#: Frames ``--run`` takes by default: per song for a .sid, else from the entry.
FRAMES = run.FRAMES


class Front(FrontEnd):
    """jennings-handler's options, loader, run facts, their notes and the run's drive spaces,
    hooked into dejennings."""

    title = "jennings-handler options (any command)"

    def options(self, group):
        debug.file_option(group)
        group.add_argument(
            "--run",
            action="store_true",
            help="run the program first on a C64 with ROMs and interrupts; its observed facts "
            "are the oracle (a .sid also gets darc-cyty extents of play's certified facts), and "
            "a program that is not a .sid is listed from the run's end state, reported on stderr; "
            "a drive that ran code outside its DOS ROM is listed in its own address space",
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
            help="with --run: frames per song (.sid), else frames from the entry "
            "(default %(default)s)",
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
        group.add_argument("--save", metavar="DIR", help="save a run snapshot")
        group.add_argument("--synth", action="store_true", help="include synthetic play facts")
        inputs.options(group)
        drives.options(group)

    def load(self, args, loader, path, base, kind):
        img = load(path, base, kind, args.file)
        if args.run:
            run.runnable(img)
        if img.kind == media.TAP:
            raise dejennings.LoadError(
                "%s is a tape: no file listing yet (%s); debug it with %s debug %s"
                % (path, TAP_LISTING_ISSUE, PROG, path)
            )
        if img.kind == media.CRT and args.command == "info" and not args.json:
            print("\n".join(media.cart_lines(img)))
        return img

    def facts(self, args, img):
        if not args.run:
            needs = (
                ("save", "--save"),
                ("synth", "--synth"),
                ("songlengths", "--songlengths"),
                ("staged", "--stages"),
                ("inputs", "--keys, --joy or --restore"),
                ("drives", "--drive"),
                ("no_drive", "--no-drive"),
            )
            for dest, flag in needs:
                if getattr(args, dest):
                    raise run.RunError("%s needs --run" % flag)
            return None, []
        if args.frames < 1:
            raise run.RunError("--frames must be at least 1")
        progress = sys.stderr.isatty()
        args.run_drives = drives.chosen(img, args.drives, args.no_drive)
        _resumed(img)
        _prepare(args, img)
        if args.staged:
            if args.facts:
                raise run.RunError("the run gives the facts: drop --facts")
            args.run_stages, state = _staged(img, args, progress)
            args.run_facts = run.joined(args.run_stages)
            _spaces(args, state)
            if args.save:
                args.analysis.observed = args.run_facts
            return None, []
        calls = None
        if args.songlengths and img.kind in ("psid", "rsid"):
            calls = run.documented_calls(img, args.songlengths, args.song)
        if run.program(img):
            staged, state = _staged(img, args, progress)
            facts, observed = run.joined(staged), dejennings.end_facts(staged)
            args.run_facts = facts
            run.settle(img, state)
            _spaces(args, state)
        else:
            frames = (
                {s: n if n is not None else args.frames for s, n in calls.items()}
                if calls
                else args.frames
            )
            facts, ends = run.observe(
                img, frames, args.song, progress, args.inputs, args.run_drives, end=True
            )
            if calls:
                print(
                    ", ".join(f"song {s} ran {n} frames" for s, n in frames.items()),
                    file=sys.stderr,
                )
            observed = run.oracle(facts)
            args.run_facts = facts
            _spaces(args, ends)
        run.name_entries(img, facts)
        if args.synth or args.save:
            return _analysis(args, img, facts, observed, calls)
        return observed, run.extents(img, args.song, calls)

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
        return getattr(args, "run_spaces", None) or media.cart_spaces(img)

    def notes(self, args, img):
        facts = getattr(args, "run_facts", None)
        notes = {} if facts is None else run.beams(facts)
        if getattr(args, "synth", False):
            for pc, lines in args.analysis.notes.items():
                notes.setdefault(pc, []).extend(lines)
        return notes


def _prepare(args, img):
    if args.synth and run.program(img):
        raise run.RunError("--synth needs a .sid")
    if args.save and run.program(img):
        writers = run.who_writes(
            img, args.frames, 0, 65535, limit=1, inputs=args.inputs, drives=args.run_drives
        )
        args.analysis = SimpleNamespace(writers=writers, frames=args.frames)


def _analysis(args, img, facts, observed, calls):
    if run.program(img):
        args.analysis.observed = facts
        return observed, []
    try:
        args.analysis = proof.analyze(img, facts, args.song, calls)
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


def _staged(img, args, progress):
    """``(stages, state)`` of ``img``'s run from one replay, the end state reported on
    stderr."""
    got = run.stages(img, args.frames, progress, args.inputs, args.run_drives, end=True)
    staged, state = got[0], got[1]
    print(run.describe(state), file=sys.stderr)
    return staged, state


def _spaces(args, ends):
    """Keep the address spaces of the run's drives that ran code outside their DOS ROM, from
    ``ends``, the run's end state (a ``.sid``'s per song)."""
    args.run_spaces = run.drive_spaces(args.run_facts, ends, args.run_drives)


COMMANDS = {
    "debug": (debug, "a debugger session: step, break, watch, reverse, who wrote, profile"),
    "diff": (snapshot, "compare two saved runs"),
    "sidtrace": (sidtrace, "trace or compare SID writes per frame"),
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
