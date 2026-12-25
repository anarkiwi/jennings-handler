"""Anything a C64 analyst is handed, as a dejennings ``Image`` with its entries: a ``.sid``
by pypsid; a ``.crt``, or a ``.tap`` taken whole (:mod:`jennings_handler.media`); disk (GCR,
flux, capture and KryoFlux sets included) and tape images, a TAP's KERNAL files, archives and
PC64 files by vagrant-moses ``media``; else dejennings' loader. A snapshot keeps ``vsf``; a
disk's file keeps ``disk`` (decoded once for its listing and its drive) and ``disk_model``."""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping
from pathlib import Path

import dejennings
from pypsid import PSID_MAGIC, RSID_MAGIC, SidFile, SidFormatError
from vagrant_moses.c64 import psid_iomap
from vagrant_moses.cartridge import SIGNATURE as CRT_MAGIC
from vagrant_moses.images import disks, kryoflux
from vagrant_moses.tape import SIGNATURE as TAP_MAGIC
from vagrant_moses.media import DISK_EXTS, GCR_EXTS, GEOMETRY_BY_SIZE, MFM_EXTS, iter_prgs

from . import media

__all__ = [
    "RSID_PORT",
    "SID_KINDS",
    "disk_images",
    "disk_kind",
    "load",
    "load_bytes",
    "load_run",
    "is_ntsc",
    "members",
    "read_file",
    "read_input",
    "sid_image",
]

#: The ``$01`` an RSID's code runs under (BASIC, KERNAL and I/O banked in).
RSID_PORT = 0x37
#: The extensions of the disk images vagrant-moses ``media`` reads files from.
EXTS = DISK_EXTS + GCR_EXTS + MFM_EXTS
#: The kind of a KryoFlux stream set.
KRYOFLUX = "kryoflux"
#: The kinds of a ``.sid``'s image.
SID_KINDS = ("psid", "rsid")


def is_ntsc(img):
    """Whether ``img`` runs on an NTSC machine: a ``.sid``'s or a snapshot's clock, else PAL."""
    return img.header.get("clock") == "NTSC"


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
    img.cia_songs = frozenset(
        song for song in range(1, head.songs + 1) if not rsid and head.cia_speed(song - 1)
    )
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


def _disks(name, data, on_error, tapes=True):
    """``(disks, leaves)`` of ``data`` (bytes, or a ``{path: bytes}`` map of KryoFlux stream
    files): ``[(path, kind, source)]`` of the disk images inside it (``kind`` None for one
    known only by its extension; ``source`` its bytes, or a stream set's ``{path: bytes}``),
    and ``[(path, bytes)]`` of the other files, a TAP's KERNAL files with ``tapes``, else the
    TAP whole, and a CRT whole."""
    if isinstance(data, Mapping):
        found = list(data.items())
    else:
        found = list(iter_prgs(name, bytes(data), on_error, disks=False, tapes=tapes))
    streams = {p: d for p, d in found if kryoflux.stream_name(p) is not None}
    images, leaves = [], []
    for path, inner in found:
        if path in streams:
            continue
        if inner[:4] in (PSID_MAGIC, RSID_MAGIC):
            leaves.append((path, inner))
            continue
        kind = disk_kind(inner)
        if kind is not None or len(inner) in GEOMETRY_BY_SIZE or path.lower().endswith(EXTS):
            images.append((path, kind, inner))
        else:
            leaves.append((path, inner))
    for prefix, names in kryoflux.stream_sets(streams).items():
        images.append((prefix, KRYOFLUX, {n: streams[n] for n in names.values()}))
    return images, leaves


def _disk_files(path, kind, raw, on_error):
    """``[(path, bytes, disk)]`` of the files on the disk image ``raw`` (:func:`_disks`),
    listed from its ``images.disks.load`` decode, ``disk`` that ``(kind, Disk)``; a disk known
    only by its extension is listed from its bytes, with no ``Disk``."""
    if kind is None:
        return [(p, d, None) for p, d in iter_prgs(path, raw, on_error)]
    try:
        disk = disks.load(raw, kind)
    except ValueError as e:
        on_error(path, e)
        return []
    return [(p, d, (kind, disk)) for p, d in iter_prgs(path, disk, on_error)]


def _found(name, data, on_error, tapes=True):
    """``[(path, bytes, disk)]`` of the files inside ``data`` (:func:`_disks`), ``disk`` the
    ``(kind, Disk)`` of a file's disk image, else None."""
    images, leaves = _disks(name, data, on_error, tapes)
    out = [(p, d, None) for p, d in leaves]
    for path, kind, raw in images:
        out += _disk_files(path, kind, raw, on_error)
    return out


def _known_disks(name, data, on_error):
    """The disk images inside ``data`` (:func:`_disks`) of a kind ``images.disks`` sniffs."""
    return [m for m in _disks(name, data, on_error)[0] if m[1] is not None]


def _gather(name, data, find):
    """``find(name, data, on_error)``, raising the errors it reports when it finds nothing.

    Raises:
      dejennings.LoadError: nothing found, and something unreadable.
    """
    errors = []
    found = find(name, data, lambda path, e: errors.append((path, e)))
    if errors and not found:
        raise dejennings.LoadError("; ".join("%s: %s" % (p, e) for p, e in errors))
    return found


def _members(name, data, tapes=True):
    return _gather(name, data, lambda n, d, on_error: _found(n, d, on_error, tapes))


def members(name, data, tapes=True):
    """``[(path, bytes)]`` of the files inside ``data`` (vagrant-moses ``media``: zip, gzip,
    disk images, a TAP's KERNAL files (the TAP whole without ``tapes``), PC64, and the GCR,
    flux and MFM disk images ``images.disks`` reads; a ``{path: bytes}`` map of KryoFlux
    stream files), or ``[(name, data)]`` when it holds none.

    Raises:
      dejennings.LoadError: no file can be read from the container.
    """
    return [(p, d) for p, d, _ in _members(name, data, tapes)]


def _pick(found, name, want, what="file"):
    if not found:
        raise dejennings.LoadError("%s holds no %s" % (name, what))
    if len(found) == 1 and want is None:
        return found[0]
    if want is None:
        raise dejennings.LoadError(
            "%s holds %d %ss; pick one with --file NAME:\n  %s"
            % (name, len(found), what, "\n  ".join(m[0] for m in found))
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
    """``img`` with a VICE snapshot's bytes ``data`` as ``vsf``, and the ``(kind, Disk)``
    ``disk`` (:func:`_disk_files`) it was read from as ``disk``, with its drive model as
    ``disk_model``."""
    if img.kind == "vsf":
        img.vsf = bytes(data)
    if disk is not None:
        kind, img.disk = disk
        img.disk_model = disks.DRIVE_MODELS[kind]
    return img


def load_bytes(data, base=None, kind=None, name="IMAGE", file=None, tapes=True):
    """The ``Image`` of ``data``: a PSID/RSID by :func:`sid_image`, a CRT, or a TAP image
    without ``tapes``, by :mod:`jennings_handler.media`, else dejennings' ``load_bytes``; a
    container's file named ``file`` (its path inside it, its name, or a shell pattern of its
    name), which may be left out when it holds one; a TAP's KERNAL files with ``tapes``.

    ``data`` may be a ``{path: bytes}`` map of KryoFlux stream files.
    """
    opened = base is None and kind is None
    if isinstance(data, Mapping) and not opened:
        raise dejennings.LoadError("%s is a KryoFlux stream set, not a program" % name)
    found = _members(name, data, tapes) if opened else [(name, bytes(data), None)]
    path, data, disk = _pick(found, name, file)
    if data[:4] in (PSID_MAGIC, RSID_MAGIC) and opened:
        img = sid_image(data)
    elif data.startswith(CRT_MAGIC) and opened:
        img = media.cart_image(data)
    elif data.startswith(TAP_MAGIC) and opened:
        img = media.tape_image(data)
    else:
        img = dejennings.load_bytes(data, base, kind)
    _keep(img, data, disk)
    if path != name:
        img.header["file"] = path
    return img


def _stream_set(p):
    """``{path: bytes}`` of the KryoFlux stream files in the directory ``p``, or of those
    sharing the stream file ``p``'s name prefix in its directory, else None."""
    if p.is_dir():
        folder, prefix = p, None
    elif p.is_file() and kryoflux.stream_name(p.name) is not None:
        folder, prefix = p.parent, kryoflux.stream_name(p.name)[0]
    else:
        return None
    try:
        files = [f for f in sorted(folder.iterdir()) if f.is_file()]
        names = kryoflux.stream_sets(f.name for f in files)
        keep = {n for k, v in names.items() if prefix in (None, k) for n in v.values()}
        return {"%s/%s" % (folder.name, f.name): f.read_bytes() for f in files if f.name in keep}
    except OSError as e:
        raise dejennings.LoadError(str(e)) from e


def read_input(path):
    """``(name, data)`` of the input at ``path``: its file name and bytes, or for a directory
    or a KryoFlux stream file, the directory's name and the ``{path: bytes}`` of its stream set
    (:func:`load_bytes` reads either)."""
    p = Path(path)
    streams = _stream_set(p)
    if streams is not None:
        return p.parent.name if p.is_file() else p.name, streams
    try:
        return p.name, p.read_bytes()
    except OSError as e:
        raise dejennings.LoadError(str(e)) from e


def read_file(path, file):
    """``(path, bytes)`` of the file ``file`` in the container at ``path``, named as
    :func:`load_bytes` names it, a TAP's KERNAL files included.

    Raises:
      dejennings.LoadError: ``path`` holds no file, or ``file`` names none or several.
    """
    name, data = read_input(path)
    return _pick(_members(name, data), name, file)[:2]


def disk_images(path, file=None):
    """``(path, kind, source)`` of the disk image the input at ``path`` is or holds: a
    container's named ``file`` (as :func:`load_bytes` names files), which may be left out
    when it holds one; ``source`` its bytes, or a KryoFlux stream set's ``{path: bytes}``.

    Raises:
      dejennings.LoadError: no disk image, or ``file`` names none or several.
    """
    name, data = read_input(path)
    images = _gather(name, data, _known_disks)
    return _pick(images, name, file, "disk image")


def load(path, base=None, kind=None, file=None, tapes=True):
    """:func:`load_bytes` of the file at ``path``; ``PATH@ADDR`` and ``.prg``/``.vsf``
    suffixes as dejennings reads them; a directory or a KryoFlux stream file as its stream
    set (:func:`read_input`)."""
    p = Path(path)
    if not p.exists() or (base is None and kind is None and p.suffix.lower() in (".prg", ".vsf")):
        img = dejennings.load(path, base, kind)
        if file is not None:
            raise dejennings.LoadError("%s is not a container: --file %s" % (path, file))
        return _keep(img, p.read_bytes()) if img.kind == "vsf" else img
    name, data = read_input(p)
    return load_bytes(data, base, kind, name, file, tapes)


def load_run(path, base=None, kind=None, file=None):
    """The image a run takes of the input at ``path`` (:func:`load`): a TAP whole, as ``debug``
    puts it in the datasette; with ``file`` naming no whole TAP or other file, the KERNAL file
    of a TAP it names, which runs as a PRG."""
    try:
        return load(path, base, kind, file, tapes=False)
    except dejennings.LoadError:
        if file is None:
            raise
        return load(path, base, kind, file)
