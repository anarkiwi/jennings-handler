"""``--drive`` and ``--no-drive``: the disk drives on the serial bus of a run or a debugger
session, as awhbitahl ``freerun`` takes ``drives=`` (``(unit, model, disk)``, the disk a
vagrant-moses ``Disk`` or ``MfmDisk``, None an empty drive). A program loaded from a disk image
has that disk in drive 8 (:func:`chosen`)."""

from __future__ import annotations

import argparse

from awhbitahl.peripherals import MODELS
from vagrant_moses.images import disks

__all__ = ["DEFAULT_UNIT", "MODELS", "UNITS", "chosen", "model_of", "options", "spec"]

#: The units a drive may take.
UNITS = range(8, 12)
#: The unit a disk image's own drive takes.
DEFAULT_UNIT = 8
#: The drive model of a vagrant-moses ``images.disks`` kind other than a 1541's.
_MODEL_OF = {"d71": "1571", "g71": "1571", "d81": "1581"}


def model_of(kind):
    """The drive model a disk image of ``kind`` (a vagrant-moses ``images.disks.KINDS``
    name) is made for: a D71 or G71 a 1571, a D81 a 1581, any other a 1541."""
    return _MODEL_OF.get(kind, "1541")


def spec(text):
    """``(unit, model, disk)`` of ``UNIT:MODEL[:IMAGE]``: the disk image at ``IMAGE`` read by
    vagrant-moses ``images.disks.load``, None for an empty drive."""
    parts = text.split(":", 2)
    if len(parts) < 2:
        raise argparse.ArgumentTypeError("not UNIT:MODEL[:IMAGE]: %r" % text)
    unit, model = parts[0], parts[1]
    try:
        unit = int(unit)
    except ValueError:
        raise argparse.ArgumentTypeError("not a drive unit: %r" % unit) from None
    if unit not in UNITS:
        raise argparse.ArgumentTypeError("a drive unit is 8 to 11: %d" % unit)
    if model not in MODELS:
        raise argparse.ArgumentTypeError(
            "no drive model %r: one of %s" % (model, ", ".join(MODELS))
        )
    if len(parts) == 2 or not parts[2]:
        return unit, model, None
    try:
        disk = disks.load(parts[2])
    except (OSError, ValueError) as e:
        raise argparse.ArgumentTypeError("%s: %s" % (parts[2], e)) from e
    return unit, model, disk


def chosen(img, drives=(), no_drive=False):
    """The drives of a run of ``img``: the disk image it was loaded from (``img.disk``) in a
    drive of its model as unit :data:`DEFAULT_UNIT`, unless ``no_drive`` or ``drives`` puts
    another there, then ``drives`` (:func:`spec`), in order."""
    drives = list(drives)
    disk = getattr(img, "disk", None)
    if disk is None or no_drive or any(d[0] == DEFAULT_UNIT for d in drives):
        return drives
    return [(DEFAULT_UNIT, img.disk_model, disk)] + drives


def options(group):
    """``--drive`` (into the list ``drives``) and ``--no-drive`` on ``group``."""
    group.add_argument(
        "--drive",
        dest="drives",
        type=spec,
        action="append",
        default=[],
        metavar="UNIT:MODEL[:IMAGE]",
        help="a drive on the serial bus: UNIT 8 to 11, MODEL one of %s, the disk image IMAGE "
        "in it, else empty; a program from a disk image has that disk in drive 8 unless this "
        "puts another there (repeatable)" % ", ".join(MODELS),
    )
    group.add_argument(
        "--no-drive",
        action="store_true",
        help="no drive 8 with the disk image the program was loaded from",
    )
