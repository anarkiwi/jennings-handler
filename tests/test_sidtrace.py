import json
import c64prot
import zstandard

from conftest import BASIC, PLAYER, SYS, prg, sid
from test_cli import run_main

from jennings_handler import playcoverage, psid, run, sidtrace
from jennings_handler.load import load_bytes


def test_writes(write, capsys):
    path = write("t.sid", sid())
    args = "sidtrace", path, "--frames", "8"
    status, out, _ = run_main(capsys, *args, "--detail")
    assert status == 0 and "frame 8 cycle" in out and "$D400 $17 pc $1010 read $1027" in out
    frames = run.sid_writes(load_bytes(sid()), 8)
    assert [f[0][1:] for f in frames] == [(0, 16 + i) for i in range(8)]
    assert json.loads(run_main(capsys, *args, "--json")[1]) == [[list(f[0])] for f in frames]
    assert run_main(capsys, *args, path)[:2] == (0, "song 1 OK: 8 frames, 8 writes identical\n")
    other = write("v.sid", sid(image=PLAYER[:35] + b"\xff" + PLAYER[36:]))
    assert run_main(capsys, *args, other)[:2] == (
        1,
        "song 1 MISMATCH frame 4 write 1: $D400 $13 / $D400 $FF\n",
    )


def test_prg_frames(write, capsys):
    path = write("t.sid", sid())
    # SEI, LDX #0, wait for raster zero, LDA table,X, STA $D400, INX, wait for nonzero
    body = bytes.fromhex("78 a2 00 ad 12 d0 d0 fb bd 20 10 8d 00 d4 e8 ad 12 d0 f0 fb 4c 10 08")
    program = write(
        "t.prg", prg(0x801, (BASIC[:12] + body).ljust(0x1020 - 0x801, b"\0") + PLAYER[32:])
    )
    args = "sidtrace", path, program, "--frames", "8", "--frame-pc", f"{SYS+8:x}"
    assert run_main(capsys, *args)[:2] == (0, "song 1 OK: 8 frames, 8 writes identical\n")
    assert (
        "16 frames" in run_main(capsys, "sidtrace", path, path, "--frames", "8", "--times", "2")[1]
    )
    assert run_main(capsys, *args[:-2])[0] == 2


def test_bus_cycles_and_rmw():
    img = load_bytes(sid(image=bytes.fromhex("60 ee00d4 60"), play=0x1001))
    (first,) = run.sid_writes(img, 1, detail=True)
    assert first == [(5, 0, 0, 0x1001, 0xD400), (6, 0, 1, 0x1001, 0xD400)]
    assert run.sid_writes(img, 1) == [[w[:3] for w in first]]


def test_irq_frames():
    data, _ = c64prot.t4_raster()
    img = load_bytes(data.replace(bytes.fromhex("8d21d0"), bytes.fromhex("8d00d4")), kind="prg")
    frames = run.sid_writes(img, 4)
    assert [w[2] for f in frames for w in f] == [0, 6, 14, 3, 1, 3, 14, 6] * 2
    assert all(bool(a) != bool(b) for a, b in zip(frames, frames[1:]))


def test_a_host_write_has_no_pc(capsys):
    sidtrace.show(1, [[(5, 0, 1, -1), (9, 1, 2, 0x1001)]])
    assert capsys.readouterr().out == (
        "song 1 init cycle 5 $D400 $01 pc host\nsong 1 init cycle 9 $D401 $02 pc $1001\n"
    )


def test_capture(write, capsys):
    path = write("t.sid", sid())
    rows = ["cycle,nmi,video,cia,chip,reg,value", "0,,,,0,24,15"]
    for i in range(9):
        rows.extend([f"{i*19656},,,,,,video_irq", f"{i*19656+20},,20,,0,0,{16+i}"])
    capture = write("t.csv.zst", zstandard.compress("\n".join(rows).encode()))
    assert run_main(capsys, "sidtrace", path, "--capture", capture)[0] == 0
    other = write("v.sid", psid.patched(sid(), {0x1023: 255}))
    status, out, _ = run_main(capsys, "sidtrace", other, "--capture", capture)
    assert status == 1 and "frame 3 register $D400: capture $13 render $FF" in out
    assert run_main(capsys, "sidtrace", path, "--capture", write("empty.csv", b""))[0] == 2


def test_reference():
    data = sid()
    seen = []
    rows = psid.trace_psid(data, 2, [0xFB], lambda *w: seen.append(w), detail=True)
    assert seen == [(0, 0xFB, 0), (1, 0xFB, 1), (2, 0xFB, 2)]
    assert rows[1][0][:4] == (0, 0x1020, 0x1010, 16)
    assert psid.psid_parts(data) == (0x1000, 0x1000, 0x1003, PLAYER)
    assert psid.songs("all", data) == [0]
    assert psid.boot_ram(data, "8580")[0x1023] == 19
    mem, _ = psid.machine(0x1000, PLAYER, {0x1023: 3}, psid.header_model(data))
    assert mem[0x1023] == 3


def test_play_coverage():
    data = sid()
    cov = playcoverage.coverage(data, [2, 3], [0, 0], jobs=2, init=True)
    assert (cov.hits[0x1000], cov.hits[0x1003]) == (2, 5)
    assert playcoverage.code_bytes(data, cov)[0x1012]
    assert (0x1016, 0x1018) in playcoverage.one_way(data, cov)
    assert not playcoverage.one_way(data, playcoverage.coverage(data, 8))


def test_no_boot_source():
    img = load_bytes(sid(image=bytes.fromhex("a9 08 8d 18 d4 60 60"), play=0x1006))
    init, play = run.sid_writes(img, 1, detail=True, include_init=True)
    assert init[0][1:] == (24, 8, 0x1002, -1)
    assert not play


def test_cia_slow_timer():
    code = bytes.fromhex("a9 ff 8d 04 dc 8d 05 dc 60 ee 00 11 ad 00 11 8d 00 d4 60")
    img = load_bytes(sid(speed=1, image=code, play=0x1009))
    frames = run.sid_writes(img, 8)
    assert [row[0][2] for row in frames] == list(range(1, 9))
