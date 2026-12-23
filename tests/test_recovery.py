"""Reference encoding tables and custom loaders."""

import json
import subprocess

import c64prot
import pytest
from conftest import prg, run_cli
from test_identify import needs_exomizer
from jennings import acme
from test_run import needs_roms
from test_temporal import _program

from jennings_handler import encoding


@needs_exomizer
@pytest.mark.parametrize(
    ("mode", "proto", "flags"),
    [
        ("raw", 39, []),
        ("raw", 0, ["-r"]),
        ("raw", 16, ["-b"]),
        ("raw", 8, ["-b", "-r"]),
        ("level", 39, []),
        ("level", 55, ["-f"]),
        ("mem", 39, []),
        ("mem", 47, ["-f"]),
    ],
)
def test_external(mode, proto, flags, tmp_path):
    first = tmp_path / "first.prg"
    second = tmp_path / "second.prg"
    first.write_bytes(prg(0x2100, bytes(range(128)) * 4))
    second.write_bytes(prg(0x3100, b"hello" * 99))
    table = tmp_path / "table"
    subprocess.run(
        [c64prot.exomizer(), mode, "-q", f"-P{proto}", *flags, "-E", first, second, "-o", table],
        check=True,
    )
    if mode == "level":
        combined = tmp_path / "combined"
        parts = [(tmp_path / f"table.0{i}").read_bytes() for i in range(2)]
        combined.write_bytes(b"".join(parts))
        output = tmp_path / "maps"
        status, out, err = run_cli(
            "unpack",
            str(combined),
            "--format",
            "exomizer-level",
            "--encoding",
            str(table),
            "--proto",
            str(proto),
            "--direction",
            "forward" if flags else "backward",
            "--output",
            str(output),
            "--json",
        )
        assert status == 0, err
        assert [hit["offset"] for hit in json.loads(out)["payloads"]] == [0, len(parts[0])]
        assert (output / "payload1.prg").read_bytes() == second.read_bytes()
    for index, source in enumerate([first, second]):
        root = tmp_path / f"out{index}"
        args = [
            "unpack",
            str(table) + f".0{index}",
            "--output",
            str(root),
            "--format",
            "exomizer-" + mode,
            "--encoding",
            str(table),
            "--proto",
            str(proto),
        ]
        expected = source.read_bytes()
        if mode == "raw":
            args.extend(["--base", "4000"])
            expected = prg(0x4000, expected)
        if "-f" in flags:
            args.extend(["--direction", "forward"])
        if "-b" in flags:
            args.extend(["--direction", "backward"])
        if "-r" in flags:
            args.append("--reverse")
        status, _, err = run_cli(*args)
        assert status == 0, err
        assert (root / "payload0.prg").read_bytes() == expected


def test_bad_encoding():
    for table in [bytes(26), bytes(27), bytes(28)]:
        with pytest.raises(ValueError):
            encoding.restore(table, b"abc", 39)


@needs_exomizer
def test_sfx_entry(tmp_path):
    source = tmp_path / "in.prg"
    source.write_bytes(prg(0x2000, b"abc" * 100))
    packed = tmp_path / "sfx.prg"
    subprocess.run([c64prot.exomizer(), "sfx", "8195", "-q", source, "-o", packed], check=True)
    root = tmp_path / "out"
    status, out, err = run_cli("unpack", str(packed), "--output", str(root), "--json")
    assert status == 0, err
    hit = json.loads(out)["payloads"][0]
    assert hit["entry"] == 0x2003
    assert (root / hit["file"]).read_bytes() == source.read_bytes()


@needs_roms
@pytest.mark.parametrize("option", ["--observed", "--all-stages"])
def test_custom(write, tmp_path, option):
    decoded, _ = acme.assemble("*=$3000\n lda #0\n sta $4000\nloop jmp loop\n !byte 0,0")
    packed = ",".join(str(byte ^ 0x42) for byte in decoded)
    args = _program(
        write,
        f"""
    lda #0
    sta $dc02
wait lda $dc00
    and #$10
    bne wait
    ldx #{len(decoded)-1}
loop lda code,x
    eor #$42
    sta $3000,x
    dex
    bpl loop
    jmp $3000
code !byte {packed}
""",
    )
    root = tmp_path / "out"
    status, out, err = run_cli(
        "unpack", *args, option, "--joy", "1:2:fire", "--output", str(root), "--json"
    )
    assert status == 0, err
    report = json.loads(out)
    hit = report["payloads"][0]
    assert run_cli("unpack", *args, "--observed", "--output", str(tmp_path / "without"))[0] == 2
    assert (hit["stage"], hit["entry"], hit["family"]) == (1, 0x3000, "observed")
    assert (root / hit["file"]).read_bytes() == prg(0x3000, decoded)
    text = (root / hit["source"]).read_text()
    assert "sta " in text
    assert acme.Acme([("payload", text)]).run().image() == (0x3000, decoded)


def test_disjoint_sfx(write, tmp_path):
    code, _ = acme.assemble("""*=$1000
 ldx #last-decode-1
copy lda decode,x
 sta $0200,x
 dex
 bpl copy
 jmp $0200
decode lda #$60
 sta $2000
 lda #0
 sta $4000
 sta $4001
 sta $d020
 jmp $2000
last
""")
    path = write("sfx.prg", prg(0x1000, code))
    root = tmp_path / "out"
    status, out, err = run_cli(
        "unpack",
        path,
        "--format",
        "exomizer-sfx",
        "--entry",
        "1000",
        "--output",
        str(root),
        "--json",
    )
    assert status == 0, err
    hits = json.loads(out)["payloads"]
    assert {(root / hit["file"]).read_bytes() for hit in hits} == {
        prg(0x2000, b"\x60"),
        prg(0x4000, b"\0\0"),
    }
    assert all(hit["entry"] == 0x2000 for hit in hits)


def test_doy_tables(write, tmp_path):
    codes = bytes.fromhex("3f 07 bf 17 2f 03 0f 7f fe f6 b6 b6 5a da fa fe 7f 7d 7f")
    labels = {0: "_lz_moff_length", 8: "_lz_moff_adjust_lo", 16: "_lz_moff_adjust_hi = *-2"}
    rows = []
    for index, byte in enumerate(codes):
        if index in labels:
            rows.append(labels[index])
        rows.append(f" .byte %{byte:08b} ; table")
    table = "\n".join(rows)
    lengths = "2/5/7/11:3/6/9/12"
    assert encoding.offset_lengths(table) == lengths
    for bad in (
        "",
        table[:-19],
        table.replace("11111110", "11111111"),
        table.replace(".byte", "byte"),
    ):
        with pytest.raises(ValueError):
            encoding.offset_lengths(bad)
    packed = bytes.fromhex("804f0f0e0d0c0b0a09080706050403020100158f15558f15558f1555870001")
    root = tmp_path / "out"
    status, out, err = run_cli(
        "unpack",
        write("data.lz", packed),
        "--format",
        "doynamite",
        "--base",
        "2000",
        "--offset-tables",
        write("offsets.asm", table.encode()),
        "--output",
        str(root),
        "--json",
    )
    assert status == 0, err
    assert json.loads(out)["offset_lengths"] == lengths
    assert (root / "payload0.prg").read_bytes() == prg(0x2000, bytes(range(16)) * 50)
