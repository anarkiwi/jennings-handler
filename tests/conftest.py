"""Synthetic C64 files for the tests: programs assembled by hand, and the containers vagrant-moses
``media`` and dejennings read, built from their format descriptions."""

import gzip
import hashlib
import io
import zipfile

import pytest
from pypsid import write_psid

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


def d64(files):
    """A 35-track disk image holding ``files`` ``[(name, bytes)]`` as closed PRGs, each in one
    sector of track 17 from sector 0."""
    sectors = [21] * 17 + [19] * 7 + [18] * 6 + [17] * 5
    disk = bytearray(sum(sectors) * 256)

    def at(track, sector):
        return (sum(sectors[: track - 1]) + sector) * 256

    disk[at(18, 0) : at(18, 0) + 2] = bytes([18, 1])
    directory = at(18, 1)
    disk[directory : directory + 2] = bytes([0, 0xFF])
    for k, (name, data) in enumerate(files):
        assert len(data) <= 254
        slot = directory + 2 + 32 * k
        disk[slot : slot + 3] = bytes([0x82, 17, k])
        disk[slot + 3 : slot + 19] = name.encode("latin-1").ljust(16, b"\xa0")
        block = at(17, k)
        disk[block : block + 2] = bytes([0, len(data) + 1])
        disk[block + 2 : block + 2 + len(data)] = data
    return bytes(disk)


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


@pytest.fixture
def write(tmp_path):
    def make(name, data):
        path = tmp_path / name
        path.write_bytes(data)
        return str(path)

    return make
