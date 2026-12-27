import json
import os
from pathlib import Path
import pytest
from pysidtracker.irqhost import InterruptHost
from pysidtracker.roms import RomFetchError
import c64prot
import zstandard

from conftest import BASIC, PLAYER, SYS, prg, sid
from test_cli import run_main

from vagrant_moses.machine import Machine, NativeSid
from jennings_handler import interrupt, playcoverage, psid, run, sidlog, sidtrace
from jennings_handler.load import load_bytes


@pytest.mark.parametrize("flags,second", [(0x24, "8580"), (0x64, "6581"), (0xE4, "8580")])
def test_secondary_chip_model(flags, second):
    data = sid(version=3, flags=flags, second_sid=0x42)
    assert sidlog.devices(load_bytes(data)) == ((0xD400, "8580"), (0xD420, second))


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


@pytest.mark.parametrize(
    "code,want",
    [
        ("8e00d4a24060", 0x19),  # stx $d400: ldx #$40: rts
        ("8c00d4a04060", 7),  # sty $d400: ldy #$40: rts
        ("a90169008d00d43860", 1),  # lda #1: adc #0: sta $d400: sec: rts
        ("a5018d00d4a935850160", 0x37),  # lda $01: sta $d400: lda #$35: sta $01: rts
    ],
)
def test_every_call_enters_play_as_the_driver_does(code, want):
    """X, Y, the flags and ``$01`` at a call are the driver's, not what the call before left."""
    init = bytes.fromhex("a219a0071860")  # ldx #$19: ldy #7: clc: rts
    data = sid(image=init + bytes.fromhex(code), play=0x1006)
    assert psid.trace_psid(data, 3)[1:] == [[(0, want)]] * 3


def test_init_runs_until_it_returns():
    """The machine play is called on is that of init's end; an init that never returns has none."""
    # ldx #0: ldy #0: lda #4: sta $fb: wait: dex: bne wait: dey: bne wait: dec $fb: bne wait
    code = bytes.fromhex("a200a000a90485fbcad0fd88d0fac6fbd0f6 e602 60 60")
    mpu, mem, play = psid.boot(sid(image=code, play=0x1000 + len(code) - 1))
    assert (mem[0xFB], mpu.y, play) == (0, 0, 0x1000 + len(code) - 1)
    with pytest.raises(psid.SidError, match="init did not return"):
        psid.boot(sid(image=bytes.fromhex("4c001060"), play=0x1003))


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


def interrupt_sid(source):
    nmi = source == "nmi"
    vector = 0x318 if nmi else 0x314
    timer = "a9008d04dd a9208d05dd a9818d0ddd a9118d0edd" if nmi else ""
    init = bytes.fromhex(f"a9308d{vector&255:02x}03 a9108d{(vector+1)&255:02x}03 {timer} 60")
    ack = {"nmi": "ad0ddd 40", "video_irq": "0e19d0 4c81ea", "cia_irq": "ad0ddc 4c81ea"}
    handler = bytes.fromhex("ad1503 ee0011 ad0011 8d00d4 " + ack[source])
    return sid(
        image=init.ljust(48, b"\xea") + handler,
        play=0,
        kind="RSID" if nmi else "PSID",
        speed=int(source == "cia_irq"),
        embed_load=True,
    )


def test_a_song_that_jams_in_the_scope_is_refused():
    """What a jammed song ran is no account of the calls asked for."""
    good = interrupt_sid("video_irq")
    assert interrupt.fetched(load_bytes(good), {1: 3}).calls == {1: 3}
    jam = good.replace(bytes.fromhex("0e19d0"), bytes.fromhex("02eaea"))
    with pytest.raises(ValueError, match=r"song 1 jams at \$103C"):
        interrupt.fetched(load_bytes(jam), {1: 3})


def test_interrupts(write, capsys):
    for source in ("video_irq", "cia_irq", "nmi"):
        img = load_bytes(interrupt_sid(source))
        rows = run.sid_writes(img, 5, detail=True)
        assert [[r[1:] for r in frame] for frame in rows] == [
            [(0, i, 0x1039, 0x1100, source, 0x1030)] for i in range(1, 6)
        ]
    path = write("irq.sid", interrupt_sid("nmi"))
    status, out, _ = run_main(
        capsys, "sidtrace", path, "--frames", "3", "--frame-pc", "1030", "--detail"
    )
    assert status == 0 and "nmi handler $1030" in out


def test_soundmonitor():
    """Gravity Inversion #46, using locally supplied HVSC data."""

    if not os.getenv("HVSC_ROOT"):
        pytest.skip("set HVSC_ROOT to C64Music for the Soundmonitor regression")
    root = Path(os.environ["HVSC_ROOT"])
    path = root / "DEMOS/0-9/3_Oversample.sid"
    img = load_bytes(path.read_bytes())
    calls = run.documented_calls(img, root / "DOCUMENTS/Songlengths.md5")[1]
    rows = run.sid_writes(img, calls, detail=True, include_init=True)
    assert rows[1][0][5:] == ("video_irq", 0x4F35)
    host = InterruptHost(img.sid)
    host.run((calls + 2) * host.frame_cycles)
    writes = host.machine.sids[0xD400].drain_writes()
    entries = [cycle for cycle, _, _, event in host.raw if event == "video_irq_entry"]
    expected = [(reg, value) for cycle, reg, value in writes if cycle < entries[calls]]
    assert [(r[1], r[2]) for frame in rows for r in frame] == expected
    del host, writes, expected
    data = run.interrupt_analysis(img, calls)
    assert data.interrupts[1].handlers["video_irq", 0x4F35] == calls
    assert (0x4F3D, 0xC01F) in data.observed.edges
    for pc in (0x5166, 0x5170):
        assert data.interrupts[1].sites[pc, 0xD418, None, -1] > 0
    assert sum(data.interrupts[1].sites.values()) == sum(map(len, rows))
    capture = path.with_suffix(".1.csv.zst")
    if capture.exists():
        assert psid.against(capture, img.sid, 1) is None


def test_interrupt_evidence(write, capsys, tmp_path):
    path = write("irq.sid", interrupt_sid("video_irq"))
    dest = tmp_path / "saved"
    status, out, err = run_main(capsys, "dis", path, "--run", "--frames", "3", "--save", str(dest))
    assert status == 0 and "IRQ_1030" in out, err
    report = json.loads((dest / "interrupts.json").read_text())["1"]
    assert report["handlers"] == [{"source": "video_irq", "pc": 0x1030, "entries": 3}]
    status, out, _ = run_main(capsys, "why", str(dest), "D400", "--expect", "observed")
    assert status == 0 and "video_irq handler $1030: store $1039 of $D400 (3 writes)" in out
    assert "store $1039 1/1" in run_main(capsys, "why", str(dest), "range:D400-D400")[1]
    assert "entered 3 times" in run_main(capsys, "why", str(dest), "pc:1030")[1]
    assert "before first frame" in run_main(capsys, "why", str(dest), "0314")[1]
    for q in (
        "fact:handler:1030@observed",
        "fact:store:1002:0314@startup",
        "origin:pc:1030=observed",
    ):
        assert run_main(capsys, "ask", path, q, "--calls", "3")[0] == 0
    assert run_main(capsys, "ask", path, "fact:store:1039:D400@startup", "--frames", "3")[0] == 1


def test_sample_and_music():
    init = bytes.fromhex(
        "a9408d1403 a9108d1503 a9608d1803 a9108d1903 a9008d04dd a9208d05dd a9818d0ddd a9118d0edd 60"
    )
    irq = bytes.fromhex("a9018d00d48d01d4 ad0ddc 4c81ea")
    nmi = bytes.fromhex("a9028d18d4 ad0ddd 40")
    code = (init.ljust(64, b"\xea") + irq).ljust(96, b"\xea") + nmi
    img = load_bytes(sid(image=code, kind="RSID", play=0, embed_load=True))
    data = run.interrupt_analysis(img, 4)
    sites = data.interrupts[1].sites
    assert sites[0x1042, 0xD400, "cia_irq", 0x1040] == 4
    assert sites[0x1062, 0xD418, "nmi", 0x1060] == 10
    assert data.observed.entries[0x1060] == "nmi"
    assert data.observed.entries[0x1040] == "irq"


@pytest.mark.parametrize("source", ["video_irq", "cia_irq", "nmi"])
@pytest.mark.parametrize("workers", [1, 3])
def test_fetches_are_the_analysis_s(source, workers):
    """One pass gives the opcodes and cycles of the whole analysis, however many songs run at a
    time; seconds end the run when they are over, whatever calls that is."""
    img = load_bytes(interrupt_sid(source))
    calls = {1: 60}
    data = run.interrupt_analysis(img, calls)
    got = run.interrupt_fetches(img, calls=calls, workers=workers)
    assert got.fetches == {pc: sorted(ops) for pc, ops in data.observed.fetches.items()}
    assert got.cycles == {1: data.interrupts[1].cycles} and got.calls == calls
    clock = interrupt.host_cadence(img.sid).clock_hz
    timed = run.interrupt_fetches(img, seconds={1: got.cycles[1] / clock})
    assert timed.cycles == got.cycles and timed.fetches == got.fetches
    assert timed.calls == {1: 60}
    half = got.cycles[1] // 2
    shorter = run.interrupt_fetches(img, seconds={1: half / clock})
    assert shorter.cycles == {1: half} and 28 <= shorter.calls[1] <= 32


def _listed(machine, begin, end):
    """The fetches of a clone of `machine`, just booted, that its history lists before `end`."""
    machine.history_arm(end - begin)
    machine.run(end)
    rows = machine.history_array()
    got = {}
    for pc, op in {(int(r["pc"]), int(r["bytes"][0])) for r in rows[rows["cycle"] < end]}:
        got.setdefault(pc, []).append(op)
    return {pc: sorted(ops) for pc, ops in got.items()}


@pytest.mark.parametrize("source", ["video_irq", "cia_irq", "nmi"])
def test_fetches_end_where_the_history_does(source):
    """The end cuts a run that went past it, at whichever cycle of an instruction it falls."""
    img = load_bytes(interrupt_sid(source))
    clock = interrupt.host_cadence(img.sid).clock_hz
    machine, begin = interrupt.booted(img, 1, False)
    by_calls = run.interrupt_fetches(img, calls={1: 3})
    assert by_calls.fetches == _listed(machine.clone(), begin, begin + by_calls.cycles[1])
    first = machine.cycle - begin
    for cycles in range(first + 1, first + 40):
        got = run.interrupt_fetches(img, seconds={1: cycles / clock})
        assert got.cycles == {1: cycles}
        assert got.fetches == _listed(machine.clone(), begin, begin + cycles)


def test_fetches_join_the_songs():
    """Songs of different lengths joined as the analysis joins them; a song without an interrupt
    plays by the frame."""
    code = bytes.fromhex("0a aa bd1010 8d00d4 e8 4c0810") + bytes(5) + bytes.fromhex("11 22 33 44")
    img = load_bytes(sid(image=code, kind="RSID", play=0, songs=2, embed_load=True))
    calls = {1: 5, 2: 9}
    data = run.interrupt_analysis(img, calls)
    got = run.interrupt_fetches(img, calls=calls, workers=2, progress=True)
    assert got.fetches == {pc: sorted(ops) for pc, ops in data.observed.fetches.items()}
    assert got.cycles == {s: data.interrupts[s].cycles for s in calls}
    assert list(got.cycles) == [1, 2] and got.calls == calls
    with pytest.raises(run.RunError, match="positive"):
        run.interrupt_fetches(img, calls={1: 0})
    assert not run.interrupt_fetches(img, calls={}).fetches


@pytest.mark.parametrize("tune", [sid(), interrupt_sid("nmi")])
def test_reglog(write, capsys, tmp_path, tune):
    path = write("t.sid", tune)
    log = tmp_path / "t.log"
    args = "sidtrace", path, "--frames", "3"
    assert run_main(capsys, *args, "--export-reglog", str(log))[0] == 0
    rows = [line for line in log.read_text().splitlines() if not line.startswith("#")]
    clocks = [int(line.split()[0]) for line in rows]
    assert len(clocks) >= 3 and clocks == sorted(clocks)
    compare = *args, "--compare-reglog", str(log)
    assert run_main(capsys, *compare)[0] == 0
    log.write_text("\n".join(rows[:-1]))
    status, out, _ = run_main(capsys, *compare)
    assert status == 1 and f"MISMATCH write {len(rows)}" in out
    rows[0] = f"{clocks[0]+1} " + rows[0].split(" ", 1)[1]
    log.write_text("\n".join(rows))
    status, out, _ = run_main(capsys, *compare)
    assert status == 1 and "MISMATCH write 1" in out
    log.write_text("bad register log")
    assert run_main(capsys, *compare)[0] == 2
    assert run_main(capsys, *args, "--export-reglog", str(log))[0] == 2
    assert log.read_text() == "bad register log"


def test_absolute_group_clock():
    writes = [(211, 1, 2), (256, 1, 3), (555, 2, 4), (789, 2, 5)]
    marks = [200, 256, 543, 789]
    assert sidlog.group(writes, marks, 2, absolute=True) == [[w] for w in writes[:3]]
    assert sidlog.group(writes, marks, 2) == [[(11, 1, 2)], [(0, 1, 3)], [(12, 2, 4)]]


def test_translation_checkpoint(tmp_path):
    img = load_bytes(interrupt_sid("video_irq"))
    with pytest.raises(ValueError, match="invalid song"):
        interrupt.verify_translation(img, 0, 10, tmp_path)
    with pytest.raises(FileNotFoundError):
        interrupt.verify_translation(img, 1, 10, tmp_path / "absent")
    left = Machine(sids={0xD400: NativeSid("6581", source=True)})
    left.ram[0x1000:0x1008] = bytes.fromhex("a901 8d00d4 4c0010")
    limit = left.reset(0x1000) + 100
    right = left.clone()
    original = left.clone()
    original.run(limit)
    changed = left.clone()
    changed.ram[0x1001] = 2
    left.run(limit)
    right.run(limit)
    changed.run(limit)
    check = interrupt._checkpoint  # pylint: disable=protected-access
    with pytest.raises(ValueError, match="SID write 1"):
        check(original, changed, 1, limit, 0)
    assert check(left, right, 1, limit, 0) > 0
    right.ram[0x2000] = left.ram[0x2000] ^ 1
    with pytest.raises(ValueError, match="machine state differs"):
        check(left, right, 1, limit, 0)


def test_replay_state(write, capsys):
    path = write("voice.sid", sid())
    code, out, err = run_main(capsys, "sidtrace", path, "--frames", "8", "--replay-state")
    assert code == 0, err
    state = json.loads(out)
    assert state["cycle"] > 0 and state["voices"]["freq"][0] & 255 == 23
    state = sidtrace.replay_state(load_bytes(sid()), [[(10, 21, 3), (12, 22, 10), (14, 23, 0x85)]])
    assert (state["cutoff"], state["resonance"], state["routing"]) == (83, 8, 5)


def test_an_rsid_without_the_booted_kernals_ram_is_refused(monkeypatch):
    """The RAM an RSID starts on is the booted KERNAL's or none: a run on other RAM is another's."""
    monkeypatch.setattr(interrupt, "poweron_writes", lambda: None)
    with pytest.raises(RomFetchError, match="poweron"):
        interrupt.booted(load_bytes(interrupt_sid("nmi")), 1, False)
    assert interrupt.booted(load_bytes(interrupt_sid("cia_irq")), 1, False)[1] > 0
