"""Anything a C64 analyst is handed, as a dejennings ``Image`` with its entries: a ``.sid``
through pypsid, disk and tape images, archives and PC64 files through vagrant-moses
``media`` (one file picked by name), and everything else through dejennings' own loader
(PRG with its BASIC ``SYS`` line, VICE snapshot, dump, ``PATH@ADDR``). A VICE snapshot keeps
its bytes as ``vsf``, for its chip state on resume; a file from a disk image keeps the disk
(vagrant-moses ``images.disks``) as ``disk``, and the drive model it is made for as
``disk_model``, for the drive a run puts it in."""

from __future__ import annotations

import fnmatch
from pathlib import Path

import dejennings
from pypsid import PSID_MAGIC, RSID_MAGIC, SidFile, SidFormatError
from vagrant_moses.c64 import psid_iomap
from vagrant_moses.images import disks
from vagrant_moses.media import DISK_EXTS, GEOMETRY_BY_SIZE, iter_prgs

from .drives import model_of

__all__ = ["RSID_PORT", "disk_kind", "load", "load_bytes", "members", "sid_image"]

#: The ``$01`` an RSID's code runs under (BASIC, KERNAL and I/O banked in).
RSID_PORT = 0x37
#: The disk image kinds vagrant-moses ``media`` reads files from.
SECTOR_KINDS = ("d64", "d71", "d81")


def sid_image(data):
    """The dejennings ``Image`` of the PSID/RSID ``data``: its data at the load address, the
    header's fields, the file's bytes as ``sid``, and entries init (the load address when 0)
    and play (when not 0), each with the ``$01`` the driver banks in. An RSID with the C64
    BASIC flag (pypsid ``is_basic``) is a BASIC program entered at its ``SYS`` line. With the
    ``sid`` extra, the player's ``JMP`` slot table at the load address adds entries of kind ``slot``
    (pysidtracker ``slots.add_slots``).

    Raises:
      dejennings.LoadError: ``data`` is not a SID file pypsid reads.
    """
    try:
        sid = SidFile.parse(bytes(data))
    except SidFormatError as e:
        raise dejennings.LoadError(str(e)) from e
    head, at = sid.header, sid.load_address
    rsid, basic = head.is_rsid, head.is_basic
    if basic:
        img = dejennings.load_bytes(at.to_bytes(2, "little") + sid.image, kind="prg")
    else:
        img = dejennings.Image().place(at, sid.image)
    img.kind = "rsid" if rsid else "psid"
    img.sid = bytes(data)
    img.header = {
        "load": at,
        "init": head.init_address,
        "play": head.play_address,
        "songs": head.songs,
        "start": head.start_song,
        "version": head.version,
        "name": head.name,
        "author": head.author,
        "released": head.released,
        "clock": "NTSC" if head.is_ntsc else "PAL",
        "sids": ["$%04X" % a for a in head.sid_addresses],
        "models": list(head.sid_model_codes),
    }
    if not basic:
        init = head.init_address or at
        img.entry(init, "init", RSID_PORT if rsid else psid_iomap(init))
    if head.play_address:
        play = head.play_address
        img.entry(play, "play", RSID_PORT if rsid else psid_iomap(play))
    _add_slots(img)
    return img


def _add_slots(img):
    try:
        from pysidtracker.slots import (  # pylint: disable=import-outside-toplevel
            add_slots,
        )
    except ImportError:
        return
    add_slots(img)


def disk_kind(data):
    """The vagrant-moses ``images.disks`` kind of the disk image ``data``, None when it is not
    one."""
    try:
        return disks.sniff(bytes(data))
    except ValueError:
        return None


def _sectors(kind, data):
    """A disk image of ``kind`` as the sector image ``media`` reads files from: a GCR image
    decoded (``images.disks.from_disk``) to a D71 for a G71, else a D64."""
    if kind in SECTOR_KINDS:
        return data
    return disks.from_disk(disks.load(data, kind), "d71" if kind == "g71" else "d64")


def _found(name, data, on_error):
    """``[(path, bytes, disk)]`` of the files inside ``data``, ``disk`` the ``(kind, bytes)``
    of the disk image a file was read from, else None."""
    out = []
    for path, inner in iter_prgs(name, data, on_error, disks=False):
        kind = disk_kind(inner)
        if kind is not None:
            try:
                sectors = _sectors(kind, inner)
            except ValueError as e:
                on_error(path, e)
                continue
            out += [(p, d, (kind, inner)) for p, d in iter_prgs(path, sectors, on_error)]
        elif len(inner) in GEOMETRY_BY_SIZE or path.lower().endswith(DISK_EXTS):
            out += [(p, d, None) for p, d in iter_prgs(path, inner, on_error)]
        else:
            out.append((path, inner, None))
    return out


def _members(name, data):
    errors = []
    found = _found(name, bytes(data), lambda path, e: errors.append((path, e)))
    if errors and not found:
        raise dejennings.LoadError("; ".join("%s: %s" % (p, e) for p, e in errors))
    return found


def members(name, data):
    """``[(path, bytes)]`` of the files inside ``data`` (vagrant-moses ``media``: zip, gzip,
    disk and tape images, PC64, and the GCR disk images ``images.disks`` reads), or
    ``[(name, data)]`` when it holds none.

    Raises:
      dejennings.LoadError: no file can be read from the container.
    """
    return [(p, d) for p, d, _ in _members(name, data)]


def _pick(found, name, want):
    if not found:
        raise dejennings.LoadError("%s holds no file" % name)
    if len(found) == 1 and want is None:
        return found[0]
    if want is None:
        raise dejennings.LoadError(
            "%s holds %d files; pick one with --file NAME:\n  %s"
            % (name, len(found), "\n  ".join(m[0] for m in found))
        )

    def inner(path):
        return path[len(name) + 1 :] if path.startswith(name + "/") else path

    exact = [m for m in found if want in (m[0], inner(m[0]), m[0].rsplit("/", 1)[-1])]
    hits = exact or [m for m in found if fnmatch.fnmatchcase(inner(m[0]), want)]
    if len(hits) != 1:
        raise dejennings.LoadError(
            "%s: %s matches %s"
            % (name, want, "nothing" if not hits else ", ".join(m[0] for m in hits))
        )
    return hits[0]


def _keep(img, data, disk=None):
    """``img`` with a VICE snapshot's bytes ``data`` as ``vsf``, and the disk image ``disk``
    (``(kind, bytes)``) it was read from as ``disk`` (``images.disks.load``) with its drive
    model as ``disk_model``."""
    if img.kind == "vsf":
        img.vsf = bytes(data)
    if disk is not None:
        kind, raw = disk
        img.disk, img.disk_model = disks.load(raw, kind), model_of(kind)
    return img


def load_bytes(data, base=None, kind=None, name="IMAGE", file=None):
    """The ``Image`` of ``data``: a PSID/RSID by :func:`sid_image`, else dejennings'
    ``load_bytes``; a container's file named ``file`` (its path inside the container, its
    name, or a shell pattern of its name), which may be left out when it holds one."""
    opened = base is None and kind is None
    found = _members(name, data) if opened else [(name, bytes(data), None)]
    path, data, disk = _pick(found, name, file)
    if data[:4] in (PSID_MAGIC, RSID_MAGIC) and opened:
        img = sid_image(data)
    else:
        img = dejennings.load_bytes(data, base, kind)
    _keep(img, data, disk)
    if path != name:
        img.header["file"] = path
    return img


def load(path, base=None, kind=None, file=None):
    """:func:`load_bytes` of the file at ``path``; ``PATH@ADDR`` and ``.prg``/``.vsf``
    suffixes as dejennings reads them."""
    p = Path(path)
    if not p.exists() or (base is None and kind is None and p.suffix.lower() in (".prg", ".vsf")):
        img = dejennings.load(path, base, kind)
        if file is not None:
            raise dejennings.LoadError("%s is not a container: --file %s" % (path, file))
        return _keep(img, p.read_bytes()) if img.kind == "vsf" else img
    try:
        data = p.read_bytes()
    except OSError as e:
        raise dejennings.LoadError(str(e)) from e
    return load_bytes(data, base, kind, p.name, file)
