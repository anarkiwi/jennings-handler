"""jennings-handler: disassemble, cross-reference, search, summarise and debug any C64 file.

Every dejennings command (dis, xref, find, info, hex, trace) over a PRG, a VICE snapshot, a
dump, PATH@ADDR, a .sid, or a file inside a disk image, tape image, zip, gzip or PC64 file,
``debug``, a debugger session (:mod:`jennings_handler.debug`), and ``where`` and
``who-writes``, queries over the run (:mod:`jennings_handler.query`).
"""

from __future__ import annotations

import contextlib
import io
import sys

import dejennings
from dejennings.cli import FrontEnd
from dejennings.cli import main as dejennings_main

from . import debug, drives, inputs, query, run
from .load import load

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
            help="with --run on a .sid: certify each song's extents for its documented length "
            "in this HVSC Songlengths.md5 (needs the sid extra); an unlisted song, and every "
            "song without this option, is certified forever",
        )
        inputs.options(group)
        drives.options(group)

    def load(self, args, loader, path, base, kind):
        return load(path, base, kind, args.file)

    def facts(self, args, img):
        if not args.run:
            needs = (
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
        if args.staged:
            if args.facts:
                raise run.RunError("the run gives the facts: drop --facts")
            args.run_stages = run.stages(img, args.frames, progress, args.inputs, args.run_drives)
            args.run_facts = run.joined(args.run_stages)
            _spaces(args, _end(img, args, progress))
            return None, []
        calls = None
        if args.songlengths and img.kind in ("psid", "rsid"):
            calls = run.documented_calls(img, args.songlengths, args.song)
        if run.program(img):
            staged = run.stages(img, args.frames, progress, args.inputs, args.run_drives)
            facts, observed = run.joined(staged), dejennings.end_facts(staged)
            args.run_facts = facts
            state = _end(img, args, progress)
            if state is not None:
                run.settle(img, state)
            _spaces(args, state)
        else:
            facts, ends = run.observe(
                img, args.frames, args.song, progress, args.inputs, args.run_drives, end=True
            )
            observed = run.oracle(facts)
            args.run_facts = facts
            _spaces(args, ends)
        run.name_entries(img, facts)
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
        return getattr(args, "run_spaces", {})

    def notes(self, args, img):
        facts = getattr(args, "run_facts", None)
        return {} if facts is None else run.beams(facts)


def _resumed(img):
    """Report on stderr a VICE snapshot without chip state to resume with."""
    if img.kind == "vsf" and run.chips(img) is None:
        print(
            "the snapshot has no x64sc chip state: resumed on a booted C64 with its RAM and "
            "registers",
            file=sys.stderr,
        )


def _end(img, args, progress):
    """The end state of ``img``'s run (None for a .sid), reported on stderr."""
    state = run.end_state(img, args.frames, progress, args.inputs, args.run_drives)
    if state is not None:
        print(run.describe(state), file=sys.stderr)
    return state


def _spaces(args, ends):
    """Keep the address spaces of the run's drives that ran code outside their DOS ROM, from
    ``ends``, the run's end state (a ``.sid``'s per song)."""
    args.run_spaces = run.drive_spaces(args.run_facts, ends, args.run_drives)


DEBUG = "debug", "a debugger session: step, break, watch, reverse, who wrote, profile"


def _help():
    """dejennings' top-level help with ``debug`` and the queries among the commands."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            dejennings_main(["--help"], prog=PROG, front=Front())
        except SystemExit:
            pass
    more = [DEBUG] + [(name, h) for name, (h, _, _) in query.COMMANDS.items()]
    text = buf.getvalue().replace("trace}", "trace,%s}" % ",".join(n for n, _ in more))
    head, sep, tail = text.partition("\noptions:")
    rows = "".join("\n    %-19s %s" % m for m in more)
    return head.rstrip("\n") + rows + "\n" + sep + tail


def main(argv=None):
    """Run a dejennings command over any input (:func:`jennings_handler.load.load`),
    ``debug`` (:func:`jennings_handler.debug.main`) or a query
    (:func:`jennings_handler.query.main`)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == [DEBUG[0]]:
        return debug.main(argv[1:], prog="%s %s" % (PROG, DEBUG[0]))
    if argv[:1] and argv[0] in query.COMMANDS:
        return query.main(argv[0], argv[1:], prog="%s %s" % (PROG, argv[0]))
    if argv[:1] in (["-h"], ["--help"]):
        print(_help(), end="")
        return 0
    return dejennings_main(argv, prog=PROG, front=Front())
