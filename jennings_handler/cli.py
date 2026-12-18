"""jennings-handler: disassemble, cross-reference, search and summarise any C64 file.

Every dejennings command (dis, xref, find, info, hex, trace) over a PRG, a VICE snapshot, a
dump, PATH@ADDR, a .sid, or a file inside a disk image, tape image, zip, gzip or PC64 file.
"""

from __future__ import annotations

import sys

from dejennings.cli import FrontEnd
from dejennings.cli import main as dejennings_main

from . import run
from .load import load

__all__ = ["Front", "main"]

PROG = "jennings-handler"
#: Frames ``--run`` takes by default: per song for a .sid, else from the entry.
FRAMES = 3000


class Front(FrontEnd):
    """jennings-handler's options, loader and run facts, hooked into dejennings' commands."""

    title = "jennings-handler options (any command)"

    def options(self, group):
        group.add_argument(
            "--file", metavar="NAME", help="the file in a disk, tape or archive (name or pattern)"
        )
        group.add_argument(
            "--run",
            action="store_true",
            help="run the program first on a C64 with ROMs and interrupts; its observed facts "
            "are the oracle (a .sid also gets darc-cyty extents of play's certified facts)",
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

    def load(self, args, loader, path, base, kind):
        return load(path, base, kind, args.file)

    def facts(self, args, img):
        if not args.run:
            return None, []
        if args.frames < 1:
            raise run.RunError("--frames must be at least 1")
        observed = run.observe(img, args.frames, args.song, sys.stderr.isatty())
        return run.oracle(observed), run.extents(img, args.song)


def main(argv=None):
    """Run a dejennings command over any input (:func:`jennings_handler.load.load`)."""
    return dejennings_main(argv, prog=PROG, front=Front())
