import gzip
import json
import subprocess

import c64prot
import pytest
from conftest import BASIC, prg, sid

from jennings_handler.cli import main
from jennings_handler.identify import identify
from jennings_handler.load import load_bytes

needs_exomizer = pytest.mark.skipif(not c64prot.exomizer(), reason="needs exomizer")


def test_sid_candidates(write, capsys):
    pytest.importorskip("pysidtracker.sidid")
    tiny = bytes.fromhex("A9 1F 8D 18 D4 A5 02 25 03 D0 3F")
    raster = bytes.fromhex("A9 80 CD 12 D0 D0 FB 98 29 1F C9 10")
    path = write("players.sid.gz", gzip.compress(sid(image=tiny + raster)))
    assert main(["info", path, "--identify", "--json"]) == 0
    hits = json.loads(capsys.readouterr().out)["header"]["identification"]
    assert [(h["family"], h["address"], h["length"]) for h in hits] == [
        ("128bytes_tiny", 0x1000, len(tiny)),
        ("256bytes/Agemixer", 0x1000 + len(tiny), len(raster)),
    ]
    assert [h["evidence"] for h in hits] == ["SIDId signature 1", "SIDId signature 1"]
    assert not identify(load_bytes(sid(image=tiny[:-1])))


def test_unknown(write, capsys):
    path = write("basic.prg", prg(0x801, BASIC))
    assert main(["info", path, "--identify"]) == 0
    assert "unknown" in capsys.readouterr().out.splitlines()[0]
    assert main(["info", path, "--identify", "--run"]) != 0
    assert "static" in capsys.readouterr().err


@needs_exomizer
def test_sfx(tmp_path, capsys, write):
    packed = c64prot.sfx(c64prot.t1_xor()[0], tmp_path)
    path = write("game.prg.gz", gzip.compress(packed))
    assert main(["dis", path, "--identify"]) == 0
    assert "Exomizer sfx at $080D" in capsys.readouterr().out
    assert not identify(load_bytes(packed[:24], kind="prg"))


@needs_exomizer
@pytest.mark.parametrize("forward", [True, False])
def test_mem(tmp_path, forward):
    image = bytes(range(128)) * 4
    src, dest = tmp_path / "in.prg", tmp_path / "mem.prg"
    src.write_bytes(prg(0x2000, image))
    flags = ["-f"] if forward else []
    subprocess.run([c64prot.exomizer(), "mem", "-q", *flags, src, "-o", dest], check=True)
    packed = dest.read_bytes()
    (match,) = identify(load_bytes(packed, kind="prg"))
    padded = packed + b"x" if forward else packed[:2] + b"x" + packed[2:]
    assert not identify(load_bytes(padded, kind="prg"))
    assert match["variant"] == ("mem forward" if forward else "mem backward")
    assert match["output_start"] == 0x2000
    assert match["output_length"] == len(image)


# pucrunch -c0 [-m5] on a $0801 PRG containing b"hello" * 100.
@pytest.mark.parametrize(
    "packed",
    [
        "f3097075ff0801010801088000ffff016c6865b1bffffbefff73ef3fff",
        "e4097075fe0801010801062000ffff016c6865b1bfffbefffbefffbefffbefffbefffbefffbeff73ef3ff0",
    ],
)
def test_pucrunch(packed):
    data = bytes.fromhex(packed)
    (hit,) = identify(load_bytes(data, kind="prg"))
    assert hit["family"] == "Pucrunch"
    assert hit["address"] == int.from_bytes(data[:2], "little")
    assert hit["output_start"] == 0x0801
    for offset in (0, 2, 4, 9, 10, 11, 12, 15, -1):
        damaged = bytearray(data)
        damaged[offset] ^= 0x80
        assert not identify(load_bytes(bytes(damaged), kind="prg"))
    for truncated in (data[:8], data[:-1], data + b"x"):
        assert not identify(load_bytes(truncated, kind="prg"))
