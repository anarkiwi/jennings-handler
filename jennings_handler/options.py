"""The argument types and option groups the app's commands share: addresses and counts, the
options that pick and load an image, and those that configure the machine a session opens."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import drives as drive_options
from .load import load, load_run
from .media import CRT, TAP

__all__ = [
    "CommandError",
    "addr",
    "argtype",
    "bounded",
    "count",
    "file_option",
    "frames_option",
    "image",
    "image_options",
    "load_image",
    "machine",
    "machine_options",
    "positive",
]


class CommandError(ValueError):
    """A command that cannot be parsed or carried out."""


def addr(text):
    """The 16-bit address ``text`` names in hex, ``$`` or ``0x`` allowed."""
    try:
        v = int(text.lower().lstrip("$").removeprefix("0x"), 16)
    except ValueError as e:
        raise CommandError("bad address %r" % text) from e
    if not 0 <= v <= 0xFFFF:
        raise CommandError("address out of range: %r" % text)
    return v


def count(text):
    """The count ``text`` names (decimal, ``0x`` hex), at least 1."""
    try:
        v = int(text, 0)
    except ValueError as e:
        raise CommandError("bad count %r" % text) from e
    if v < 1:
        raise CommandError("a count must be at least 1: %r" % text)
    return v


def argtype(parse):
    """``parse`` as an argparse type: its :class:`CommandError` an argument error."""

    def checked(text):
        try:
            return parse(text)
        except CommandError as e:
            raise argparse.ArgumentTypeError(str(e)) from e

    return checked


#: :func:`count` as an argparse type.
positive = argtype(count)


def frames_option(ap, default, help=None):  # pylint: disable=redefined-builtin
    """Add ``--frames N`` to ``ap``: a count of video frames, at least 1."""
    return ap.add_argument("--frames", type=positive, default=default, metavar="N", help=help)


def bounded(what, text, low=0, high=0xFFFF):
    """The decimal ``text`` names, ``low`` to ``high``.

    Raises:
      CommandError: ``text`` is no such number, named ``what``.
    """
    try:
        v = int(text, 10)
    except ValueError as e:
        raise CommandError("bad %s %r" % (what, text)) from e
    if not low <= v <= high:
        raise CommandError("%s out of range: %r" % (what, text))
    return v


def file_option(group):
    """``--file NAME``: the file picked from a container."""
    group.add_argument(
        "--file", metavar="NAME", help="the file in a disk, tape or archive (name or pattern)"
    )


def image_options(ap, what="any input the app loads"):
    """IMAGE (``what``) and the options that load it: ``--file``, ``--base``, ``--kind`` and
    ``--entry``."""
    ap.add_argument("image", metavar="IMAGE", help=what)
    file_option(ap)
    ap.add_argument("--base", metavar="ADDR", help="raw load address")
    ap.add_argument("--kind", choices=("prg", "vsf", "dump", "raw"))
    ap.add_argument("--entry", metavar="ADDR", help="enter here instead")


def load_image(path, file=None, base=None, kind=None, entry=None, *, replay=False):
    """The image at ``path`` with ``entry`` (hex text) as its entry; with ``replay`` as a run
    takes it (:func:`jennings_handler.load.load_run`), else as a session does, a TAP whole."""
    base = None if base is None else addr(base)
    if replay:
        img = load_run(path, base, kind, file)
    else:
        img = load(path, base, kind, file, tapes=False)
    if entry is not None:
        if img.kind in (CRT, TAP):
            raise CommandError("--entry: a cartridge runs from its reset, a tape from READY")
        img.entry(addr(entry), "entry")
    return img


def image(args, *, replay=False):
    """:func:`load_image` of parsed :func:`image_options`."""
    return load_image(args.image, args.file, args.base, args.kind, args.entry, replay=replay)


def machine_options(ap):
    """``--reu``, ``--song`` and ``--stub``: the machine a session opens on."""
    ap.add_argument("--reu", type=Path, help="attach a raw REU image")
    ap.add_argument("--song", type=int, metavar="N", help="a .sid's song, from 1")
    ap.add_argument(
        "--stub",
        action="store_true",
        help="vagrant-moses' ROM-less KERNAL stub instead of the real ROMs: no boot",
    )


def machine(args, img):
    """The keywords :func:`jennings_handler.debug.open_session` takes from parsed
    :func:`machine_options`, input and drive options for ``img``."""
    return {
        "stub": args.stub,
        "song": args.song,
        "reu": args.reu.read_bytes() if args.reu else None,
        "inputs": args.inputs,
        "drives": drive_options.selected(args, img),
    }
