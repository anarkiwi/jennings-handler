"""jennings-handler: disassemble, cross-reference, search and summarise any C64 file.

Every dejennings command (dis, xref, find, info, hex, trace) over a PRG, a VICE snapshot, a
dump, PATH@ADDR, a .sid, or a file inside a disk image, tape image, zip, gzip or PC64 file.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


from dejennings.cli import main as dejennings_main

from . import run
from .load import load

__all__ = ["main", "parser"]

PROG = "jennings-handler"
#: Play calls (a .sid) or frames (a PRG or snapshot) ``--run`` takes by default.
FRAMES = 3000


def parser():
    """The options jennings-handler adds to dejennings' commands."""
    ap = argparse.ArgumentParser(prog=PROG, add_help=False, allow_abbrev=False)
    g = ap.add_argument_group("jennings-handler options (any command)")
    g.add_argument(
        "--file", metavar="NAME", help="the file in a disk, tape or archive (name or pattern)"
    )
    g.add_argument(
        "--run",
        action="store_true",
        help="run the program first; its observed facts are the oracle (a .sid also gets "
        "darc-cyty extents of play's certified facts)",
    )
    g.add_argument(
        "--frames",
        type=int,
        default=FRAMES,
        metavar="N",
        help="with --run: play calls per song (.sid), else frames of cycles (default %(default)s)",
    )
    g.add_argument(
        "--song",
        type=int,
        action="append",
        default=[],
        metavar="N",
        help="with --run: the songs to run, from 1 (default every song)",
    )
    return ap


def _facts_given(rest):
    return any(a == "--facts" or a.startswith("--facts=") for a in rest)


def main(argv=None):
    """Run a dejennings command over any input (:func:`jennings_handler.load.load`)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    own, rest = parser().parse_known_args(argv)
    if "-h" in rest or "--help" in rest:
        parser().print_help()
        print()
    if own.run and _facts_given(rest):
        print("%s: error: --run gives the facts: drop --facts" % PROG, file=sys.stderr)
        return 1
    if own.frames < 1:
        print("%s: error: --frames must be at least 1" % PROG, file=sys.stderr)
        return 1
    progress = sys.stderr.isatty()
    with tempfile.TemporaryDirectory(prefix="jennings-handler-") as tmp:
        facts = Path(tmp) / "facts.json"

        def loader(path, base, kind):
            img = load(path, base, kind, own.file)
            if own.run:
                observed = run.observe(img, own.frames, own.song, progress)
                facts.write_text(json.dumps(run.oracle_json(observed)), encoding="utf-8")
                img.extents.extend(run.extents(img, own.song))
            return img

        if own.run:
            rest += ["--facts", str(facts)]
        return dejennings_main(rest, loader=loader, prog=PROG)
