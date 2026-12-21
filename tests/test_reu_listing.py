import pytest
from conftest import prg

from jennings_handler.cli import main


def test_reu_bank_entries(write, capsys):
    code = bytes.fromhex("a9 01 60")
    image = write("game.prg", prg(0x1000, code))
    dump = bytearray(2 << 16)
    dump[0x11000:0x11003] = bytes.fromhex("a9 02 60")
    dump[0x11004:0x11007] = bytes.fromhex("a9 03 60")
    path = write("banks.reu", dump)
    args = ["dis", image, "1000-1007", "--entry", "1000", "--reu", path]
    assert main(args + ["--reu-bank", "01:1000", "--reu-bank", "1:1004"]) == 0
    primary, bank = capsys.readouterr().out.split("; ==== reu01 (c64) ====\n")
    assert "LDA #$01" in primary
    assert "LDA #$02" in bank and "LDA #$03" in bank


@pytest.mark.parametrize("selection", ["2", "-1", "1:10000", "invalid", "1:"])
def test_reu_invalid_selection(write, capsys, selection):
    image = write("game.prg", prg(0x1000, b"\x60"))
    path = write("banks.reu", bytes(2 << 16))
    assert main(["info", image, "--reu", path, "--reu-bank", selection]) != 0
    assert "REU" in capsys.readouterr().err


def test_reu_partial_bank(write, capsys):
    image = write("game.prg", prg(0x1000, b"\x60"))
    path = write("banks.reu", bytes(65537))
    assert main(["info", image, "--reu", path, "--reu-bank", "0"]) != 0
    assert "complete REU banks" in capsys.readouterr().err


def test_reu_xref(write, capsys):
    image = write("game.prg", prg(0x1000, b"\x60"))
    path = write("banks.reu", bytes.fromhex("8d 20 d0 60") + bytes(65532))
    assert main(["xref", image, "--reu", path, "--reu-bank", "0:0", "--io"]) == 0
    primary, bank = capsys.readouterr().out.split("; ==== reu00 (c64) ====\n")
    assert "D020" not in primary and "D020  0000" in bank


def test_reu_requires_bank(write, capsys):
    image = write("game.prg", prg(0x1000, b"\x60"))
    assert main(["dis", image, "--reu", "banks.reu"]) != 0
    assert "--reu-bank" in capsys.readouterr().err
