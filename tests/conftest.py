"""Synthetic C64 files for the tests: programs assembled by hand, the containers vagrant-moses
``media`` and dejennings read, built from their format descriptions, and flux and capture dumps
of those disks, written by vagrant-moses ``images``."""

import contextlib
import gzip
import hashlib
import io
import struct
import zipfile

import numpy as np
import pytest
from pypsid import write_psid
from vagrant_moses import vsf as vice
from vagrant_moses.images import d81 as d81_format
from vagrant_moses.images import disks, imd, kryoflux, mfmcap, scp, synthesize_flux

from jennings_handler.cli import main

#: A player at $1000: JMP slots to init and play; init clears the index at $FB; play writes
#: the table at $1020 indexed by it to $D400 and steps it through eight entries.
PLAYER = bytes(
    [0x4C, 0x06, 0x10, 0x4C, 0x0B, 0x10]  # JMP $1006, JMP $100B
    + [0xA2, 0x00, 0x86, 0xFB, 0x60]  # $1006: LDX #0, STX $FB, RTS
    + [0xA6, 0xFB, 0xBD, 0x20, 0x10, 0x8D, 0x00, 0xD4]  # $100B: LDX $FB, LDA $1020,X, STA $D400
    + [0xE8, 0xE0, 0x08, 0xD0, 0x02, 0xA2, 0x00, 0x86, 0xFB, 0x60]  # INX, CPX #8, BNE, LDX #0..
    + [0x00, 0x00, 0x00]  # $101D
    + list(range(0x10, 0x20))  # $1020: the table and eight bytes past it
)
PLAYER_LOAD, TABLE, TABLE_END = 0x1000, 0x1020, 0x1028

#: :data:`PLAYER` with init ``TAX, STX $FB, NOP, RTS``: song N starts play at table entry N - 1.
VARIED = PLAYER[:6] + bytes([0xAA, 0x86, 0xFB, 0xEA, 0x60]) + PLAYER[11:]

#: A player whose load address holds three ``JMP`` slots (init, play, stop), each to a
#: two-byte routine from ``$1009``.
SLOTS = bytes(
    [0x4C, 0x09, 0x10, 0x4C, 0x0B, 0x10, 0x4C, 0x0D, 0x10]
    + [0xE8, 0x60, 0xC8, 0x60, 0xEA, 0x60]  # INX RTS, INY RTS, NOP RTS
)

#: A BASIC line ``10 SYS2061`` at $0801, then at $080D: INC $D020, RTS.
BASIC = bytes(
    [0x0B, 0x08, 0x0A, 0x00, 0x9E, 0x32, 0x30, 0x36, 0x31, 0x00, 0x00, 0x00]
    + [0xEE, 0x20, 0xD0, 0x60]
)
SYS = 0x080D


def prg(load, body):
    return load.to_bytes(2, "little") + body


def sid(**kw):
    args = {"load": PLAYER_LOAD, "init": 0x1000, "play": 0x1003, "image": PLAYER, "name": "T"}
    args.update(kw)
    return write_psid(**args)


def songlengths(*entries):
    """An HVSC ``Songlengths.md5`` listing each ``(sid bytes, [m:ss.mmm per song])`` under the
    lower-case hex MD5 of the whole file."""
    lines = ["[Database]"]
    for k, (data, times) in enumerate(entries):
        lines += ["; /T%d.sid" % k, "%s=%s" % (hashlib.md5(data).hexdigest(), " ".join(times))]
    return ("\n".join(lines) + "\n").encode("latin-1")


#: Sectors per track of a 35-track 1541 disk, and of a 1581 disk.
D64_SECTORS = (21,) * 17 + (19,) * 7 + (18,) * 6 + (17,) * 5
D81_SECTORS = (40,) * 80


def _disk(files, sectors, directory, fill):
    """A disk image of ``sectors`` per track holding ``files`` ``[(name, bytes)]`` as closed
    PRGs, each in one sector of the track before the directory track from sector 0, the
    directory at ``directory`` (track, sector); every other sector holds random bytes of the
    seed ``fill``, or zeros when it is None."""
    size = sum(sectors) * 256
    rng = np.random.default_rng(fill)
    disk = bytearray(size if fill is None else rng.integers(0, 256, size, np.uint8).tobytes())

    def at(track, sector):
        return (sum(sectors[: track - 1]) + sector) * 256

    track = directory[0]
    disk[at(track, 0) : at(track + 1, 0)] = bytes(at(track + 1, 0) - at(track, 0))
    disk[at(track, 0) : at(track, 0) + 2] = bytes(directory)
    slots = at(*directory)
    disk[slots : slots + 2] = bytes([0, 0xFF])
    for k, (name, data) in enumerate(files):
        assert len(data) <= 254 and k < 8
        slot = slots + 2 + 32 * k
        disk[slot : slot + 3] = bytes([0x82, track - 1, k])
        disk[slot + 3 : slot + 19] = name.encode("latin-1").ljust(16, b"\xa0")
        block = at(track - 1, k)
        disk[block : block + 2] = bytes([0, len(data) + 1])
        disk[block + 2 : block + 2 + len(data)] = data
    return bytes(disk)


def d64(files, fill=None):
    """A 35-track disk image holding ``files`` ``[(name, bytes)]`` as closed PRGs, each in one
    sector of track 17 from sector 0; the other sectors random of the seed ``fill`` (track 18
    and None zeros)."""
    return _disk(files, D64_SECTORS, (18, 1), fill)


def d81(files):
    """A D81 holding ``files`` as closed PRGs, each in one sector of track 39 from sector 0,
    the directory at track 40 sector 3."""
    return _disk(files, D81_SECTORS, (40, 3), None)


def flux(disk, revolutions=1, **kw):
    """vagrant-moses' synthetic indexed flux (``images.synthesize_flux``) of the GCR disk image
    ``disk``: ``revolutions`` turns of each track, ``kw`` its jitter, seed and defects."""
    return synthesize_flux(disks.load(disk), revolutions=revolutions, **kw)


def scp_image(disk, revolutions=1, **kw):
    """An SCP flux image of the GCR disk image ``disk`` (:func:`flux`)."""
    return scp.write_scp(flux(disk, revolutions, **kw))


def kryoflux_streams(disk, prefix="track", revolutions=1, **kw):
    """``{name: bytes}`` of a KryoFlux stream file per track of the GCR disk ``disk``
    (:func:`flux`)."""
    tracks = flux(disk, revolutions, **kw).tracks
    return {
        "%s%02d.%d.raw" % (prefix, *divmod(n, 2)): kryoflux.write_stream(t)
        for n, t in tracks.items()
    }


def imd_image(disk):
    """An IMD of the D81 ``disk``: its MFM tracks decoded (vagrant-moses ``images.mfmcap``)."""
    tracks = d81_format.to_tracks(disks.parse(disk, "d81")[1])
    return imd.write_imd(imd.from_decodes(mfmcap.MfmDisk.from_media("d81", tracks).decodes()))


def t64(name, data):
    """A tape image holding the PRG ``data`` as its one file."""
    head = bytearray(0x40)
    head[:3] = b"C64"
    head[0x22] = 1
    entry = bytearray(32)
    entry[0] = 1
    entry[2:4] = data[:2]
    end = (int.from_bytes(data[:2], "little") + len(data) - 2) & 0xFFFF
    entry[4:6] = end.to_bytes(2, "little")
    entry[8:12] = (0x60).to_bytes(4, "little")
    entry[16:32] = name.encode("latin-1").ljust(16, b" ")
    return bytes(head + entry) + data[2:]


def p00(name, data):
    return b"C64File\0" + name.encode("latin-1").ljust(16, b"\0") + b"\0\0" + data


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files:
            z.writestr(name, data)
    return buf.getvalue()


def gz(data):
    return gzip.compress(data)


def vsf(mem, pc, port=0x37, regs=(0, 0, 0, 0xF6, 0x24)):
    """A VICE snapshot with a ``C64MEM`` module holding ``mem`` and a ``MAINCPU`` module whose
    PC is ``pc`` and whose A, X, Y, SP and P are ``regs``."""

    def module(name, body):
        return name.ljust(16, b"\0") + bytes([1, 0]) + (22 + len(body)).to_bytes(4, "little") + body

    a, x, y, sp, p = regs
    cpu = bytes(4) + bytes([a, x, y, sp]) + pc.to_bytes(2, "little") + bytes([p])
    ram = bytes([port, 0x2F, 0, 0]) + bytes(mem)
    head = b"VICE Snapshot File\x1a" + bytes([1, 1]) + b"C64".ljust(16, b"\0")
    return head + module(b"MAINCPU", cpu) + module(b"C64MEM", ram)


#: The VIC-II registers an x64sc snapshot's chips hold: the screen on, no raster interrupt.
VIC_REGS = bytes(0x11) + bytes([0x1B]) + bytes(4) + bytes([0xC8, 0, 0x15]) + bytes(0x40 - 0x19)

#: The rest of an x64sc ``VIC-II`` 1.3 module up to its sprites, colour RAM last.
VIC_TAIL = "<40s40sBi520sIBBBBiiiiiiBBiiiQBiIBBBBBBBBB1024s"


def _vic(model):
    """x64sc's ``VIC-II`` 1.3 module body: ``model`` (0-2 PAL, 3-4 NTSC), the beam at line 0."""
    head = struct.pack("<B64sIIIBBIB", model, VIC_REGS, 0, 0, 0, 0, 0, 0, 0)
    tail = [b"", b"", 0, 0, b"", 0, 1] + [0] * 18 + [0x81] + [0] * 8 + [b"\x0e" * 1024]
    sprites = struct.pack("<IBBBBi", 0, 0, 0, 0, 0, 0) * 8
    return head + struct.pack(VIC_TAIL, *tail) + sprites


def snapshot_mem():
    """All of RAM with ``STA $0400, JMP $C003`` at ``$C000`` and the KERNAL's IRQ vector."""
    mem = bytearray(0x10000)
    mem[0xC000:0xC006] = bytes([0x8D, 0x00, 0x04, 0x4C, 0x03, 0xC0])
    mem[0x0314:0x0316] = (0xEA31).to_bytes(2, "little")
    return mem


def vsf_chips(mem, pc, port=0x37, regs=(0, 0, 0, 0xF6, 0x24), model=0):
    """An x64sc (``C64SC``) snapshot of :func:`vsf`'s ``MAINCPU`` and ``C64MEM`` with chip
    state: a ``VIC-II`` of ``model`` and two ``CIA`` s with every timer stopped and every
    interrupt masked."""

    def module(name, major, minor, body):
        head = name.ljust(16, b"\0") + bytes([major, minor])
        return head + (22 + len(body)).to_bytes(4, "little") + body

    a, x, y, sp, p = regs
    cpu = bytes(4) + bytes([a, x, y, sp]) + pc.to_bytes(2, "little") + bytes([p])
    ram = bytes([port, 0x2F, 0, 0]) + bytes(mem)
    head = vice.MAGIC + bytes([2, 0]) + b"C64SC".ljust(16, b"\0")
    head += vice.VERSION_MAGIC + bytes([3, 10, 0, 0, 0, 0, 0, 0])
    return (
        head
        + module(b"MAINCPU", 1, 0, cpu)
        + module(b"C64MEM", 1, 0, ram)
        + module(b"VIC-II", 1, 3, _vic(model))
        + module(b"CIA1", 2, 5, bytes(77))
        + module(b"CIA2", 2, 5, bytes(77))
    )


@pytest.fixture
def write(tmp_path):
    def make(name, data):
        path = tmp_path / name
        path.write_bytes(data)
        return str(path)

    return make


def run_cli(*argv):
    """``(exit code, stdout, stderr)`` of the app's command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def streams(tmp_path):
    """Write a disk's KryoFlux stream set (:func:`kryoflux_streams`, its keywords) into the
    directory ``dump``, returning its path."""

    def make(disk, prefix="track", **kw):
        folder = tmp_path / "dump"
        folder.mkdir(exist_ok=True)
        for name, data in kryoflux_streams(disk, prefix, **kw).items():
            (folder / name).write_bytes(data)
        return folder

    return make
