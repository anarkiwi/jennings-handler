"""The copy-protection acceptance programs: ACME sources in ``fixtures/c64prot`` assembled by
jennings' ACME, their encrypted blocks encrypted, and the exomizer ``sfx basic`` wrap."""

import os
import shutil
import subprocess
from pathlib import Path

from jennings.acme import Acme

FIXTURES = Path(__file__).parent / "fixtures" / "c64prot"
#: The XOR key of ``t1_xor``'s payload: its decrypt stage's ``EOR`` operand.
T1_KEY = 0x5A
#: The stack pointer ``t3_tricks``' ``decr`` reads with ``TSX``: ``$FF`` less ``JSR``'s return.
T3_KEY = 0xFD


def assemble(name):
    """``(prg bytes, {symbol: value})`` of ``name.a`` after the BASIC ``SYS`` stub."""
    sources = [(p.name, p.read_text("latin-1")) for p in (FIXTURES / "stub.a", FIXTURES / name)]
    acme = Acme(sources).run()
    start, data = acme.image()
    return start.to_bytes(2, "little") + data, acme.symbols()


def encrypt(prg, lo, n, key):
    """``prg`` with the ``n`` bytes it loads at ``lo`` XORed with ``key``."""
    out = bytearray(prg)
    at = lo - int.from_bytes(prg[:2], "little") + 2
    out[at : at + n] = bytes(b ^ key for b in out[at : at + n])
    return bytes(out)


def t1_xor():
    """The XOR decrypt stage with its ``$C000`` payload encrypted, and its symbols."""
    prg, sym = assemble("t1_xor.a")
    return encrypt(prg, sym["packed"], sym["plen"], T1_KEY), sym


def t2_iec():
    return assemble("t2_iec.a")


def t3_tricks():
    """The tricks program with its ``enc`` block encrypted by the stack key, and its symbols."""
    prg, sym = assemble("t3_tricks.a")
    return encrypt(prg, sym["enc"], sym["enclen"], T3_KEY), sym


def t4_raster():
    return assemble("t4_raster.a")


def drive_mw():
    """The program that uploads drive code with ``M-W`` and runs it with ``M-E``, and its
    symbols."""
    return assemble("drive_mw.a")


def exomizer():
    """The exomizer binary: ``$EXOMIZER``, else ``exomizer`` on the path, else ``None``."""
    return os.environ.get("EXOMIZER") or shutil.which("exomizer")


def sfx(prg, tmp_path):
    """``prg`` crunched by ``exomizer sfx basic``."""
    src, out = tmp_path / "in.prg", tmp_path / "sfx.prg"
    src.write_bytes(prg)
    subprocess.run([exomizer(), "sfx", "basic", "-q", str(src), "-o", str(out)], check=True)
    return out.read_bytes()
