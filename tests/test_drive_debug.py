"""Debugging a disk drive's CPU: the current CPU, drive breakpoints and watchpoints, drive
steps, reverse steps and who-wrote, on the drive_mw program (its M-W'd code at $0500)."""

import c64prot
import pytest
from conftest import d64
from vagrant_moses import roms

import jennings_handler as jh
from jennings_handler import debug, drives
from jennings_handler.cli import main
from jennings_handler.drivecpu import cpu_name, drive_names, tag, unstep
from jennings_handler.session import Session, SessionError

needs_roms = pytest.mark.skipif(
    not (roms.roms_available() and roms.roms_available(roms.DRIVE_ROMS)),
    reason="no real C64 or drive DOS ROMs",
)
SYM = c64prot.drive_mw()[1]
CODE, MARK, VALUE = SYM["dcode"], SYM["dmark"], SYM["dmval"]
STORE, RTS = CODE + SYM["dstore"] - SYM["dbody"], CODE + SYM["dlen"] - 1
_JSR = 0x20


def test_cpu_names_and_parsing():
    assert (cpu_name(None), cpu_name(9)) == ("c64", "drive 9")
    assert (tag(None), tag(8)) == ("", "drive 8 ")
    assert debug.unit_of("C64") is None and debug.unit_of("10") == 10
    with pytest.raises(debug.CommandError, match="cpu c64|UNIT"):
        debug.unit_of("drive")
    names = drive_names("1541")
    assert names[0x1800] == "VIA1_PB" and names[0x1C00] == "VIA2_PB" and names[0] == "JOB0"


@pytest.fixture(name="mw")
def fixture_mw(tmp_path):
    path = tmp_path / "mw.d64"
    path.write_bytes(d64([("MW", c64prot.drive_mw()[0])]))
    return str(path)


def session(path):
    img = jh.load(path)
    s = Session.from_image(img, drives=drives.chosen(img))
    s.select(8)
    return s


def at_code(path):
    """A session on drive 8 stopped at its uploaded code, and the stop."""
    s = session(path)
    s.break_at(CODE)
    return s, s.cont()


@needs_roms
def test_a_drive_breakpoint_stops_on_the_drive(mw):
    s, stop = at_code(mw)
    assert (stop.reason, stop.unit, stop.pc, stop.detail) == ("break", 8, CODE, "drive 8 $0500")
    assert stop.cycle == s.regs()["cycle"] and s.m.cycle < stop.cycle
    assert bytes(s.mem(CODE, 3)) == bytes([0xA9, VALUE, 0x8D])
    assert s.peek(MARK) == 0 and s.peek(MARK, "ram") == 0 and s.peek(MARK, "rom") is None
    assert s.peek(0x1C00, "io") is not None and s.peek(0xC000, "rom") is not None
    assert s.labels()[MARK] == "BUF2+$10" and s.image()[STORE] == 0x8D
    s.select(None)
    assert s.pc == s.m.mpu.pc and s.labels() is None and "port" in s.regs()


@needs_roms
def test_drive_steps_registers_and_a_watch(mw):
    s, stop = at_code(mw)
    a0 = s.regs()["a"]
    assert a0 != VALUE
    stop = s.step()
    assert (stop.reason, stop.unit, stop.pc, s.regs()["a"]) == ("step", 8, STORE, VALUE)
    s.watch(MARK)
    stop = s.cont()
    assert (stop.reason, stop.pc) == ("watch", RTS)
    assert stop.detail == "drive 8 $0510 = $5A (was $00) ram by $0502"
    assert s.peek(MARK) == VALUE and s.evaluate("cpu($0510) + a") == 2 * VALUE


@needs_roms
def test_drive_conditions_pass_and_hold(mw):
    s = session(mw)
    s.break_at(CODE, "a == $5A")
    s.watch(MARK, cond="value != $5A && wpc == $0502")
    assert s.cont(s.interval * 4).reason == "limit"
    s, _ = at_code(mw)
    s.delete(CODE)
    with pytest.raises(SessionError, match="no breakpoint drive 8 at"):
        s.delete(CODE)
    s.watch(MARK, cond="old == 0 && value == $5A && wpc == $0502")
    assert s.cont().detail.startswith("drive 8 $0510 = $5A")


@needs_roms
def test_drive_back_returns_to_the_same_machine(mw):
    s, _ = at_code(mw)
    regs, digest = s.regs(), s.m.digest()
    s.step(3)
    assert s.back(3).reason == "back"
    assert s.regs() == regs and s.m.digest() == digest
    s.step()
    assert s.back().pc == CODE and s.m.digest() == digest


@needs_roms
def test_a_session_takes_over_an_attached_drive(mw):
    s, stop = at_code(mw)
    taken = Session(s.m, drives=s.units.items())
    taken.select(8)
    assert taken.pc == stop.pc
    taken.step()
    assert taken.regs()["a"] == VALUE and taken.back().pc == stop.pc


@needs_roms
def test_drive_back_after_the_c64_ran_on(mw):
    s, _ = at_code(mw)
    s.select(None)
    s.cont(s.interval * 3 + 777)
    s.select(8)
    regs = s.regs()
    s.step(2)
    assert s.back(2).reason == "back" and s.regs() == regs
    s.select(None)
    before = s.cycle
    assert s.step(3).cycle > before and s.back(2).reason == "back"


@needs_roms
def test_drive_back_from_the_start_stays_there(mw):
    s = session(mw)
    assert s.back().reason == "start"


@needs_roms
def test_drive_next_until_and_finish(mw):
    s, _ = at_code(mw)
    assert (s.run_to(RTS).reason, s.pc) == ("done", RTS)
    sp = s.regs()["sp"]
    stop = s.finish()
    assert stop.reason == "step" and s.regs()["sp"] == sp + 2 and not CODE <= s.pc <= RTS
    for _ in range(5000):
        if s.peek(s.pc) == _JSR:
            break
        s.step()
    ret, sp = s.pc + 3, s.regs()["sp"]
    stop = s.next()
    assert (stop.reason, stop.pc, s.regs()["sp"]) == ("step", ret, sp)
    assert s.next().reason == "step"


@needs_roms
def test_who_wrote_a_drive_byte(mw):
    s, _ = at_code(mw)
    assert s.who(MARK).writes[-1].pc != STORE
    s.step(2)
    got = s.who(MARK)
    assert (got.unit, got.addr, got.writes[-1].pc, got.writes[-1].value) == (8, MARK, STORE, VALUE)
    assert got.writes[-1].cycle < s.regs()["cycle"]
    assert len(s.who(MARK, keep=1).writes) == 1 and s.who(MARK, keep=1).dropped > 0


@needs_roms
def test_c64_steps_and_reverse_with_drive_stops_armed(mw):
    s, _ = at_code(mw)
    s.watch(0x0100, 0x01FF, kind="rw")
    assert s.cont().unit == 8
    s.select(None)
    for _ in range(3):
        before = s.cycle
        stop = s.step()
        assert stop.unit is None and stop.cycle > before
    s.select(8)
    s.unwatch()
    s.select(None)
    s.cont(s.interval * 2)
    assert s.back().reason == "back" and s.seek(s.cycle + 500).reason == "step"


@needs_roms
def test_select_and_profile_refusals(mw):
    s = session(mw)
    with pytest.raises(SessionError, match=r"no drive 9 attached \(drives: 8\)"):
        s.select(9)
    with pytest.raises(SessionError, match="the C64's CPU only"):
        s.profile(100)
    s.select(None)
    assert s.profile(1000).cycles > 0


def debugs(capsys, path, *cmds):
    code = main(["debug", path, *(a for c in cmds for a in ("--do", c))])
    out, err = capsys.readouterr()
    return code, out, err


@needs_roms
def test_the_drive_mw_session(capsys, mw):
    code, out, err = debugs(
        capsys,
        mw,
        "cpu 8; break 0500; run; step; regs; back; step; watch 0510; breaks",
        "c; who 0510; mem 0510 1; dis 0500 2; cpu c64; step",
    )
    assert code == 0, err
    blocks = [b.rstrip("\n") for b in ("\n" + out).split("\n> ")[1:]]
    names = [b.split("\n", 1)[0] for b in blocks]
    run, step, regs, back = (blocks[names.index(k)] for k in ("run", "step", "regs", "back"))
    stop = "break drive 8 $0500\n  0500  A9 5A     LDA #$5A\n  drive 8 A="
    assert run.startswith("run\n" + stop)
    assert step.startswith("step\nstep\n  0502  8D 10 05  STA BUF2+$10\n")
    assert "  drive 8 A=5A " in regs
    assert back.startswith("back\nback\n  0500  A9 5A ")
    assert back.split("\n")[3] == run.split("\n")[3]
    breaks, cont, who, mem = (
        blocks[names.index(k)] for k in ("breaks", "c", "who 0510", "mem 0510 1")
    )
    assert breaks == "breaks\nbreak drive 8 $0500\nwatch drive 8 $0510 w"
    assert "watch drive 8 $0510 = $5A (was $00) ram by $0502\n  0505  60 " in cont
    assert who.startswith("who 0510\nwho drive 8 $0510: $0502, on drive cycle")
    assert "$00 -> $5A  ram" in who
    assert mem == "mem 0510 1\n8:cpu 0510  5A  BUF2+$10"
    blocks = dict(zip(names, blocks))
    assert blocks["cpu c64"].startswith("cpu c64\ncpu c64 (drives: 8)\n")
    c64 = [line for line in out.split("\n") if line.startswith("  A=")]
    cycles = [int(line.split("cycle ")[1].split()[0]) for line in c64]
    assert len(cycles) == 2 and cycles[1] > cycles[0]


@needs_roms
def test_cpu_errors_and_prompt(capsys, mw):
    code, _, err = debugs(capsys, mw, "cpu 9")
    assert code == 1 and "no drive 9 attached (drives: 8)" in err
    code, _, err = debugs(capsys, mw, "cpu 8 9")
    assert code == 1 and "cpu [c64|UNIT]" in err
    code, out, _ = debugs(capsys, mw, "cpu; cpu 8; profile")
    assert code == 1 and "cpu c64 (drives: 8)" in out
    d = debug.Debugger(session(mw))
    assert d.prompt() == "(jh 8) "
    d.s.select(None)
    assert d.prompt() == "(jh c64) "


def forward(s, n):
    """Step the current drive ``n`` instructions: the ``(digest, registers)`` before each."""
    seen = []
    for _ in range(n):
        seen.append((s.m.digest(), s.regs()))
        s.step()
    return seen


@needs_roms
def test_back_from_a_drive_stop_is_the_forward_runs_previous_instruction(mw):
    s, _ = at_code(mw)
    s.delete()
    seen = forward(s, 40)
    for digest, regs in reversed(seen[-10:]):
        stop = s.back()
        assert (stop.reason, stop.unit, stop.pc) == ("back", 8, regs["pc"])
        assert (s.m.digest(), s.regs()) == (digest, regs)
    assert s.back(5).reason == "back" and s.m.digest() == seen[25][0]
    s.m.drive_history_disarm(8)
    assert s.back().reason == "back" and (s.m.digest(), s.regs()) == seen[24]
    assert s.back(24).reason == "back" and (s.m.digest(), s.regs()) == seen[0]


@needs_roms
def test_a_drive_step_into_a_handler_is_an_interrupt(mw):
    s, _ = at_code(mw)
    s.delete()
    stop = s.step(5000)
    irq = s.peek(0xFFFE) | s.peek(0xFFFF) << 8
    assert (stop.reason, stop.detail, stop.pc, stop.unit) == ("interrupt", "drive 8 irq", irq, 8)
    assert s.step().reason == "step" and s.back().pc == irq


@needs_roms
def test_a_checkpoint_at_a_drive_stop_replays_there(mw):
    s, _ = at_code(mw)
    s.delete()
    saved = len(s.cps.saved)
    for _ in range(20000):
        s.step()
        if len(s.cps.saved) != saved:
            break
    cp = s.cps.saved[-1]
    assert s.m.last_stop.unit == 8 and cp.cycle == s.cycle and cp.digest == s.m.digest()
    s.select(None)
    s.step(3)
    assert s.back(40).reason == "back" and s.cycle < cp.cycle
    assert s.seek(cp.cycle).reason == "step" and s.m.digest() == cp.digest
    s.select(8)
    s.step(5)
    s.back(30)
    s.select(None)
    cycles = [s.cycle] + [s.back().cycle for _ in range(3)]
    assert cycles[0] < cp.cycle and cycles == sorted(cycles, reverse=True)
    assert len(set(cycles)) == 4


@needs_roms
def test_stepping_out_stops_at_any_cpus_stop(mw):
    s, _ = at_code(mw)
    s.watch(MARK)
    stop = s.finish()
    assert (stop.reason, stop.unit, stop.pc) == ("watch", 8, RTS)
    s.unwatch()
    s.select(None)
    s.break_at(s.pc)
    s.select(8)
    stop = s.finish()
    assert (stop.reason, stop.unit) == ("break", None)
    s.delete()
    s.step(40)
    s.break_at(s.pc)
    s.select(None)
    stop = s.finish(s.interval * 4)
    assert (stop.reason, stop.unit) == ("break", 8)


@needs_roms
def test_cancel_drive_goal_keeps_the_owed_rts_read(mw):
    s, _ = at_code(mw)
    s.delete()
    m = s.m
    m.drive_watchpoint(8, 0x100, 0x1FF, "r")
    goal = m.drive_cpu(8)[6] + 24
    assert m.run_until_drive(8, goal) == "stopped"
    hit = m.last_stop
    assert hit.pc == RTS and m.pending_hits(8) == 1 and m.pending_step(8) == goal
    unstep(m, 8)
    assert m.pending_step(8) is None
    m.run(m.cycle + 1)
    assert m.last_stop.pc == RTS and m.last_stop.addr == hit.addr + 1


@needs_roms
def test_drive_live_history_symbols_and_rewind(capsys, mw):
    code, out, err = debugs(
        capsys,
        mw,
        "label 0500 host; cpu 8; label 0500 uploaded; label 0510 mark",
        "break uploaded; run; live 2; step; back; region 0510-0511 words; region; cpu c64; symbols",
    )
    assert code == 0, err
    assert "LDA #$5A  uploaded:  [ram break]" in out
    assert "< 0500  A9 5A     LDA #$5A  ; cycle" in out
    assert "> 0502  8D 10 05  STA mark" in out
    assert "$0510-$0511 words mark" in out
    assert out.rsplit("> symbols\n", 1)[1] == "host = $0500\n"
