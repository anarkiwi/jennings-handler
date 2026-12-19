"""jennings-handler: disassemble, cross-reference, search, summarise and debug any C64 file.

Every dejennings command (dis, xref, find, info, hex, trace) over a PRG, a VICE snapshot, a
dump, PATH@ADDR, a .sid, or a file inside a disk image, tape image, zip, gzip or PC64 file,
and ``debug``, a debugger session (:mod:`jennings_handler.debug`).
"""

from __future__ import annotations

import contextlib
import io
import sys

from dejennings.cli import FrontEnd
from dejennings.cli import main as dejennings_main

from . import debug, run
from .load import load

__all__ = ["Front", "main"]

PROG = "jennings-handler"
#: Frames ``--run`` takes by default: per song for a .sid, else from the entry.
FRAMES = 3000


class Front(FrontEnd):
    """jennings-handler's options, loader and run facts, hooked into dejennings' commands."""

    title = "jennings-handler options (any command)"

    def options(self, group):
        debug.file_option(group)
        group.add_argument(
            "--run",
            action="store_true",
            help="run the program first on a C64 with ROMs and interrupts; its observed facts "
            "are the oracle (a .sid also gets darc-cyty extents of play's certified facts), and "
            "a program that is not a .sid is listed from the run's end state, reported on stderr",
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

    def load(self, args, loader, path, base, kind):
        return load(path, base, kind, args.file)

    def facts(self, args, img):
        if not args.run:
            for dest, flag in (("songlengths", "--songlengths"), ("staged", "--stages")):
                if getattr(args, dest):
                    raise run.RunError("%s needs --run" % flag)
            return None, []
        if args.frames < 1:
            raise run.RunError("--frames must be at least 1")
        progress = sys.stderr.isatty()
        if args.staged:
            if args.facts:
                raise run.RunError("the run gives the facts: drop --facts")
            args.run_stages = run.stages(img, args.frames, progress)
            _end(img, args.frames, progress)
            return None, []
        calls = None
        if args.songlengths and img.kind in ("psid", "rsid"):
            calls = run.documented_calls(img, args.songlengths, args.song)
        observed = run.oracle(run.observe(img, args.frames, args.song, progress))
        state = _end(img, args.frames, progress)
        if state is not None:
            run.settle(img, state)
        return observed, run.extents(img, args.song, calls)

    def stages(self, args, img):
        return getattr(args, "run_stages", [])


def _end(img, frames, progress):
    """The end state of ``img``'s run (None for a .sid), reported on stderr."""
    state = run.end_state(img, frames, progress)
    if state is not None:
        print(run.describe(state), file=sys.stderr)
    return state


DEBUG = "debug", "a debugger session: step, break, watch, reverse, who wrote, profile"


def _help():
    """dejennings' top-level help with ``debug`` among the commands."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            dejennings_main(["--help"], prog=PROG, front=Front())
        except SystemExit:
            pass
    text = buf.getvalue().replace("trace}", "trace,%s}" % DEBUG[0])
    head, sep, tail = text.partition("\noptions:")
    return head.rstrip("\n") + "\n    %-19s %s\n" % DEBUG + sep + tail


def main(argv=None):
    """Run a dejennings command over any input (:func:`jennings_handler.load.load`), or
    ``debug`` (:func:`jennings_handler.debug.main`)."""
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == [DEBUG[0]]:
        return debug.main(argv[1:], prog="%s %s" % (PROG, DEBUG[0]))
    if argv[:1] in (["-h"], ["--help"]):
        print(_help(), end="")
        return 0
    return dejennings_main(argv, prog=PROG, front=Front())
