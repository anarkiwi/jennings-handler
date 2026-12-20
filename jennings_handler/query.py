"""``jennings-handler where`` and ``who-writes``: queries over the run ``--run`` makes of any
input the app loads that is not a ``.sid``: where a value lives in RAM at the run's cuts, and
who last wrote each byte of a range up to a cut (:mod:`jennings_handler.run`); and ``tracks``,
a disk image's track map (:mod:`jennings_handler.tracks`)."""

from __future__ import annotations

import argparse
import sys

import dejennings

from . import drives, inputs, run, tracks
from .debug import CommandError, image_options
from .debug import _addr as addr
from .load import load

__all__ = ["COMMANDS", "main", "parse_range", "parse_value", "where_lines", "writes_lines"]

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


def _common(ap):
    image_options(ap, "any input the app loads but a .sid")
    ap.add_argument(
        "--frames",
        type=int,
        default=run.FRAMES,
        metavar="N",
        help="frames the run takes from the entry (default %(default)s)",
    )
    inputs.options(ap)
    drives.options(ap)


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
    base = None if args.base is None else addr(args.base)
    img = load(args.image, base, args.kind, args.file)
    if args.entry is not None:
        img.entry(addr(args.entry), "entry")
    if args.frames < 1:
        raise CommandError("--frames must be at least 1")
    return img


def _where(args):
    value = parse_value(args.value, args.text)
    if args.max < 1:
        raise CommandError("--max must be at least 1")
    at = args.at or ("cycle=0", "end")
    img = _image(args)
    on = drives.chosen(img, args.drives, args.no_drive)
    got = run.where(img, args.frames, value, at, _tty(), args.inputs, on)
    return where_lines(got, args.max)


def _writes(args):
    lo, hi = parse_range(args.range)
    if args.limit is not None and args.limit < 1:
        raise CommandError("--limit must be at least 1")
    img = _image(args)
    on = drives.chosen(img, args.drives, args.no_drive)
    got = run.who_writes(img, args.frames, lo, hi, args.at, args.limit, _tty(), args.inputs, on)
    if got is None:
        return ["%s not reached" % args.at]
    return writes_lines(got, lo, hi, args.log)


def _tty():
    return sys.stderr.isatty()


#: ``{name: (help, parser, run)}`` of the queries.
COMMANDS = {
    "where": ("where a value lives in RAM at cuts of the run", _where_parser, _where),
    "who-writes": ("who last wrote each byte of a range in the run", _writes_parser, _writes),
    "tracks": tracks.COMMAND,
}


def main(name, argv, prog):
    """Run the query ``name`` (of :data:`COMMANDS`) with ``argv``."""
    _, make, fn = COMMANDS[name]
    args = make(prog).parse_intermixed_args(argv)
    try:
        lines = fn(args)
    except (dejennings.LoadError, CommandError) as e:
        print("%s: error: %s" % (prog, e), file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0
