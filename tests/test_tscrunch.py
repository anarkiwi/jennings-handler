"""TSCrunch 1.3.2 memory and self-extracting streams."""

import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import prg, run_cli

from jennings_handler import tscrunch

_STREAM = bytes.fromhex("08056162636465f6050478797a787c818511708f110568656c6c6f20")
_SOURCE = b"abcde" * 7 + b"xyz" * 2 + bytes(9) + b"\x11" * 3 + b"xy" + b"\x11" * 8 + b"hello"


def test_memory():
    assert tscrunch.decode(_STREAM, 0x2000) == _SOURCE
    assert tscrunch.decode(bytes.fromhex("0102616288fe7f88feff20"), 0) == b"ababababababa"
    for stop in range(len(_STREAM)):
        with pytest.raises(ValueError):
            tscrunch.decode(_STREAM[:stop], 0)


@pytest.mark.parametrize(
    "data", ["0100", "0101617f20", "01016180ffff20", "010161812020", "012120", "0120", "01820120"]
)
def test_malformed(data):
    with pytest.raises(ValueError):
        tscrunch.decode(bytes.fromhex(data), 0)


def test_loader_fields(monkeypatch):
    header = bytearray(232)
    header[:2] = b"\x01\x08"
    header[30:32] = (len(header) + len(_STREAM) - 1 + 0x6FF).to_bytes(2, "little")
    header[63:65] = (65537 - len(_STREAM)).to_bytes(2, "little")
    header[66:68] = b"\x00\x20"
    header[125:127] = b"\x04\x20"
    header[204] = _STREAM[0]
    monkeypatch.setitem(tscrunch.SIGNATURES, "boot", tscrunch.fingerprint("boot", header))
    packed = bytes(header) + _STREAM[1:]
    ((hit, payload),) = tscrunch.recover(packed, 0x801)
    assert hit["entry"] == 0x2004 and hit["output_start"] == 0x2000
    assert payload == _SOURCE
    assert not list(tscrunch.recover(packed, 0x800))
    for index in (10, 30, 63, -1):
        broken = bytearray(packed)
        broken[index] ^= 1
        assert not list(tscrunch.recover(bytes(broken), 0x801))
    with pytest.raises(ValueError):
        tscrunch.decode(_STREAM, 0xFFF0)


@pytest.mark.parametrize("flags", [["-x", "0x2004"], ["-x2", "0x2004"], ["-x", "0x2004", "-b"]])
def test_reference(tmp_path, flags):
    compiler = shutil.which("tscrunch")
    if compiler is None:
        compiler = Path("build/tscrunch/tscrunch").resolve()
        if not compiler.is_file():
            pytest.skip("optional TSCrunch encoder")
    source = tmp_path / "src.prg"
    target = tmp_path / "target.prg"
    raw = _SOURCE + bytes(range(256)) * 5 + bytes(256) + _SOURCE
    source.write_bytes(prg(0x2000, raw))
    subprocess.run([compiler, *flags, source, target], check=True)
    ((hit, data),) = tscrunch.recover(target.read_bytes(), 0x801)
    assert hit["entry"] == 0x2004 and data == raw


def test_unpack(write, tmp_path):
    packed = write("demo.bin", _STREAM)
    root = tmp_path / "out"
    status, _, err = run_cli(
        "unpack", packed, "--format", "tscrunch", "--base", "2000", "--output", str(root)
    )
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == prg(0x2000, _SOURCE)
