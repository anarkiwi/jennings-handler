import json
import shutil
import subprocess

import c64prot
import pytest
from conftest import prg, run_cli
from test_identify import needs_exomizer
from test_run import needs_roms
from test_temporal import _program


def test_pu(write, tmp_path):
    packed = bytes.fromhex("f3097075ff0801010801088000ffff016c6865b1bffffbefff73ef3fff")
    path = write("hello.prg", packed)
    root = tmp_path / "out"
    args = ["unpack", path, "--output", str(root), "--json"]
    status, out, err = run_cli(*args)
    assert status == 0, err
    hit = json.loads(out)["payloads"][0]
    assert (root / hit["file"]).read_bytes() == prg(0x801, b"hello" * 100)
    assert run_cli(*args)[0] == 2
    assert "unknown" in run_cli("unpack", write("bad.prg", packed[:-1]), "--output", str(root))[2]


@needs_exomizer
def test_protocol(tmp_path):
    src, dest, root = tmp_path / "in.prg", tmp_path / "mem.prg", tmp_path / "out"
    src.write_bytes(prg(0x2000, bytes(range(128)) * 4))
    subprocess.run([c64prot.exomizer(), "mem", "-q", "-P7", src, "-o", dest], check=True)
    status, _, err = run_cli("unpack", str(dest), "--output", str(root), "--proto", "7")
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == src.read_bytes()


@needs_roms
def test_unrecognized_stages(write, tmp_path):
    args = _program(write, " nop")
    root = tmp_path / "out"
    status, out, err = run_cli("unpack", *args, "--all-stages", "--output", str(root), "--json")
    assert status == 0, err
    report = json.loads(out)
    assert not report["payloads"]
    assert (root / report["stages"]).exists()


def test_explicit_streams(write, tmp_path):
    for name, packed in (
        ("doynamite", "8c6f6c6c65685d1521755587800080"),
        ("b2", "e80901085b68656c6c6fffe2ff7f97fffc"),
    ):
        data = bytes.fromhex(packed)
        root = tmp_path / name
        args = ["--output", str(root), "--format", name, "--base", "0801"]
        status, _, err = run_cli("unpack", write(name + ".bin", data), *args)
        assert status == 0, err
        assert (root / "payload0.prg").read_bytes() == prg(0x801, b"hello" * 100)
        for bad in (data[:-1], data + b"x", b"abcd"):
            assert run_cli("unpack", write("broken", bad), *args)[0] == 2


@pytest.mark.parametrize(
    ("tool", "options"),
    [
        ("b2", []),
        ("pucrunch", []),
        ("pucrunch", ["-ffast"]),
        ("pucrunch", ["-fshort"]),
        ("pucrunch", ["-fdelta"]),
        ("pucrunch", ["-fbasic"]),
        ("pucrunch", ["-c0", "-m5", "-p3"]),
    ],
)
def test_reference_encoder(tool, options, tmp_path):
    binary = shutil.which(tool)
    if not binary:
        pytest.skip(f"needs {tool}")
    src = tmp_path / "input.prg"
    dest = tmp_path / "input.prg.b2"
    payload = bytes(range(256)) * 4 + b"ABBA" * 300 + bytes(513)
    src.write_bytes(prg(0x2000, payload))
    flags = ["-c", "2000", src] if tool == "b2" else [*options, "-x8192", src, dest]
    subprocess.run([binary, *flags], check=True)
    root = tmp_path / "recovered"
    status, _, err = run_cli("unpack", str(dest), "--kind", "prg", "--output", str(root))
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == src.read_bytes()
    for invalid in (dest.read_bytes()[:-1], dest.read_bytes() + b"x"):
        bad = tmp_path / "bad.prg"
        bad.write_bytes(invalid)
        assert "unknown" in run_cli("unpack", str(bad), "--output", str(root))[2]
