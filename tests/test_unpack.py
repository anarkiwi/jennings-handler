import hashlib
import json
import shutil
import subprocess

import c64prot
import dejennings
import pytest
from conftest import prg, run_cli
from test_identify import needs_exomizer
from test_run import needs_roms
from test_temporal import _program
from vagrant_moses import media

from jennings_handler.identify import recover
from jennings_handler.pu_headers import SIGNATURES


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
    hit = json.loads((root / "manifest.json").read_text())["payloads"][0]
    if "-fbasic" not in options:
        assert hit["entry"] == 0x2000
        assert "brk" in (root / hit["source"]).read_text()
    for invalid in (dest.read_bytes()[:-1], dest.read_bytes() + b"x"):
        bad = tmp_path / "bad.prg"
        bad.write_bytes(invalid)
        assert "unknown" in run_cli("unpack", str(bad), "--output", str(root))[2]


def _code(value, gamma):
    """``value`` as Pucrunch's limited Elias gamma code."""
    n = value.bit_length() - 1
    return "1" * n + "0" * (n < gamma) + format(value, "b")[1:]


def test_pucrunch_wide_rank_table(tmp_path):
    """A loader whose rank table takes 31 bytes: a run's byte is ranked past the usual 15, or
    given by a code and its low three bits."""
    binary = shutil.which("pucrunch")
    if not binary:
        pytest.skip("needs pucrunch")
    src, dest = tmp_path / "input.prg", tmp_path / "packed.prg"
    src.write_bytes(prg(0x2000, bytes(range(256)) * 4))
    subprocess.run([binary, "-ffast", "-x8192", src, dest], check=True)
    n, fields = next((n, f) for name, n, _, _, f, _ in SIGNATURES if name == "C64F")
    size, end, source, esc, _, bits, width, _, ranks, low = fields
    stub = bytearray(dest.read_bytes()[:n])
    table = bytes(range(100, 131))
    stub[ranks], stub[low] = 32, 3
    word = [int.from_bytes(stub[k : k + 2], "little") for k in (size, end)]
    at = (n + len(table) + word[1] - word[0] + 0x801 - 2) & 0xFFFF
    stub[source : source + 2] = at.to_bytes(2, "little")
    gamma, escape = stub[width] - 1, format(stub[esc], "b").zfill(stub[bits])[-stub[bits] :]
    runs = [(4, _code(20, gamma)), (2, _code(32 + (203 >> 3), gamma) + format(203 & 7, "03b"))]
    stream = "".join(escape + _code(1, gamma) + "11" + _code(n, gamma) + key for n, key in runs)
    stream += escape + _code(2, gamma) + _code((2 << gamma) - 1, gamma)
    stream += "0" * (-len(stream) % 8)
    packed = bytes(stub) + table + int(stream, 2).to_bytes(len(stream) // 8, "big")
    ((hit, data),) = recover(dejennings.load_bytes(packed, kind="prg"))
    assert (hit["variant"], hit["output_start"], hit["entry"]) == ("C64F", 0x2000, 0x2000)
    assert data == bytes([table[19]] * 5 + [203] * 3)
    stub[low] = 4
    assert not list(recover(dejennings.load_bytes(bytes(stub) + packed[n:], kind="prg")))


def test_format_takes_a_containers_file(tmp_path):
    packed = bytes.fromhex("e80901085b68656c6c6fffe2ff7f97fffc")
    disk, root = tmp_path / "disk.d64", tmp_path / "out"
    image = media.format("d64", "TEST", "01")
    media.write_file(image, "OTHER", b"abcd")
    media.write_file(image, "ART", packed)
    disk.write_bytes(image)
    args = ["unpack", str(disk), "--format", "b2", "--output", str(root), "--file"]
    assert "matches nothing" in run_cli(*args, "NONE")[2]
    status, _, err = run_cli(*args, "ART")
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == prg(0x801, b"hello" * 100)
    report = json.loads((root / "manifest.json").read_text())
    assert report["file"] == "disk.d64/ART"
    assert report["sha256"] == hashlib.sha256(disk.read_bytes()).hexdigest()


def test_window(write, tmp_path):
    stream = bytes.fromhex("916261aa8b0d555cb859581aaa32554856e06aa8c9485558700010")
    root = tmp_path / "out"
    args = [
        "--format",
        "doynamite",
        "--base",
        "0",
        "--window",
        "512",
        "--offset-lengths",
        "2/5/7/11:3/6/9/12",
        "--output",
        str(root),
    ]
    for bad in [stream[:-1], stream + b"x"]:
        assert run_cli("unpack", write("bad.lz", bad), *args)[0] == 2
        assert not root.exists()
    status, _, err = run_cli("unpack", write("asset.lz", stream), *args)
    assert status == 0, err
    assert (root / "payload0.bin").read_bytes() == (b"ab" * 255 + b"XY") * 3


def test_per_page(write, tmp_path):
    stream = bytes.fromhex(
        "8c6f6c6c65681c4520eaab0755583aaac1d5560eaaba012f2e2d2c2b2a29282726252423"
        "2221201f1e1d1c1b1a191817161514131211100f0e0d0c0b0a0908070605040302010016"
        "22ac58aaac58aaac380008"
    )
    root = tmp_path / "out"
    args = [
        "unpack",
        write("asset.lz", stream),
        "--format",
        "doynamite",
        "--base",
        "20ff",
        "--output",
        str(root),
        "--offset-lengths",
        "2/5/7/11:3/6/9/12",
    ]
    assert run_cli(*args)[0] == 2
    status, _, err = run_cli(*args, "--per-page")
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == prg(
        0x20FF, b"hello" * 300 + bytes(range(48)) * 14
    )


@pytest.mark.parametrize(
    "flags",
    [
        ["--window", "32"],
        ["--offset-lengths", "2/2/4/5:3/6/9/12"],
        ["--window", "512", "--recursive"],
        ["--reverse"],
        ["--direction", "forward"],
    ],
)
def test_bad_options(write, tmp_path, flags):
    assert (
        run_cli(
            "unpack",
            write("asset.lz", b"x"),
            "--format",
            "doynamite",
            "--base",
            "0",
            "--output",
            str(tmp_path / "out"),
            *flags,
        )[0]
        == 2
    )


@needs_exomizer
@pytest.mark.parametrize("forward", [False, True])
def test_level(tmp_path, forward):
    sources = [tmp_path / "a.prg", tmp_path / "b.prg"]
    sources[0].write_bytes(prg(0x2000, b"hello" * 100))
    sources[1].write_bytes(prg(0x4000, bytes(range(256)) * 4))
    dest, root = tmp_path / "level", tmp_path / "out"
    subprocess.run(
        [c64prot.exomizer(), "level", "-q", *(["-f"] if forward else []), *sources, "-o", dest],
        check=True,
    )
    args = ["unpack", str(dest), "--format", "exomizer-level", "--output", str(root)]
    if forward:
        args.extend(["--direction", "forward"])
    status, _, err = run_cli(*args)
    assert status == 0, err
    assert {path.read_bytes() for path in root.glob("*.prg")} == {
        src.read_bytes() for src in sources
    }
    dest.write_bytes(dest.read_bytes()[:-1])
    assert run_cli(*args, "--output", str(tmp_path / "bad"))[0] == 2


@needs_exomizer
@pytest.mark.parametrize(
    "flags,opts", [([], []), (["-b"], ["--direction", "backward"]), (["-r"], ["--reverse"])]
)
def test_raw(tmp_path, flags, opts):
    src, dest, root = tmp_path / "src.bin", tmp_path / "out.bin", tmp_path / "out"
    src.write_bytes(bytes(range(128)) * 4)
    subprocess.run([c64prot.exomizer(), "raw", "-q", "-P7", *flags, src, "-o", dest], check=True)
    args = [
        "unpack",
        str(dest),
        "--format",
        "exomizer-raw",
        "--base",
        "2000",
        "--output",
        str(root),
        "--proto",
        "7",
        *opts,
    ]
    status, _, err = run_cli(*args)
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == prg(0x2000, src.read_bytes())
    dest.write_bytes(b"x" + dest.read_bytes() + b"x")
    assert run_cli(*args, "--output", str(tmp_path / "bad"))[0] == 2


@needs_exomizer
def test_exo_sfx(tmp_path):
    src, dest, root = tmp_path / "src.prg", tmp_path / "out.prg", tmp_path / "out"
    src.write_bytes(prg(0x2000, bytes(range(128)) * 4))
    subprocess.run([c64prot.exomizer(), "sfx", "8192", "-q", src, "-o", dest], check=True)
    status, _, err = run_cli("unpack", str(dest), "--format", "exomizer-sfx", "--output", str(root))
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == src.read_bytes()


def test_clipped_b2(write, tmp_path):
    packed = bytes.fromhex("00205a6162636465ff85b868656c6c6f213be7000102030405060708090a0b0c0dffe0")
    root = tmp_path / "out"
    args = ["--format", "b2-clipped", "--output", str(root)]
    assert run_cli("unpack", write("bad.b2", packed[:-1]), *args)[0] == 2
    status, _, err = run_cli("unpack", write("clipped.b2", packed), *args)
    assert status == 0, err
    assert (root / "payload0.prg").read_bytes() == prg(
        0x2000, b"abcde" * 20 + b"hello!!!" + bytes(range(14))
    )


@pytest.mark.parametrize(
    "flags,variant", [(["-b"], "b2-clipped"), (["-r", "4000"], "b2"), (["-e", "2010"], None)]
)
def test_b2_options(tmp_path, flags, variant):
    compiler = shutil.which("b2")
    if not compiler:
        pytest.skip("needs b2")
    src = tmp_path / "payload.prg"
    src.write_bytes(prg(0x2000, bytes(range(256)) * 4))
    subprocess.run([compiler, *flags, src], check=True)
    root = tmp_path / "out"
    mode = ["--format", variant] if variant else ["--kind", "prg"]
    status, out, err = run_cli("unpack", str(src) + ".b2", *mode, "--output", str(root), "--json")
    assert status == 0, err
    if not variant:
        assert json.loads(out)["payloads"][0]["entry"] == 0x2010
    assert (root / "payload0.prg").read_bytes() == src.read_bytes()
