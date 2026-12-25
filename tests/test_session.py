import numpy as np
import pytest
from asm import assemble
from conftest import BASIC, SYS, prg, sid, vsf, vsf_chips
from profref import reference
from vagrant_moses import kernal, roms, smc

import jennings_handler as jh
from jennings_handler import inputs
from jennings_handler.session import Session, SessionError, known_old, names

needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")

#: X counts into $0400; $1100 bumps the border and calls $1200, which copies $0400 to $0401.
LOOP = {
    0x1000: ["LDX #$00", "INX", "STX $0400", "JSR $1100", "JMP $1002"],
    0x1100: ["INC $D020", "JSR $1200", "RTS"],
    0x1200: ["LDA $0400", "STA $0401", "RTS"],
}
MAIN, BODY, CALL, AFTER = 0x1000, 0x1002, 0x1006, 0x1009
SUB, SUB_CALL, SUB_RTS, LEAF, LEAF_STORE, LEAF_RTS = 0x1100, 0x1103, 0x1106, 0x1200, 0x1203, 0x1206
JAM = {0x1000: ["NOP", ".byte $02"]}


def stub(blocks=None, entry=MAIN, **kw):
    blocks = blocks or LOOP
    img = jh.load_bytes(assemble(blocks), base=min(blocks))
    img.entry(entry, "entry")
    return Session.from_image(img, stub=True, **kw)


def to(s, pc, limit=100):
    for _ in range(limit):
        if s.pc == pc:
            return
        s.step()
    raise AssertionError("did not reach %04X" % pc)


def test_starts_at_the_entry_with_a_return_pushed():
    s = stub()
    assert s.pc == MAIN
    sp = s.regs()["sp"]
    ret = s.peek(0x100 + sp + 1) | s.peek(0x100 + sp + 2) << 8
    assert ret == kernal.READY - 1


def test_step_into_follows_every_instruction():
    s = stub()
    pcs = [s.step().pc for _ in range(6)]
    assert pcs == [BODY, 0x1003, CALL, SUB, SUB_CALL, LEAF]
    assert s.regs()["x"] == 1 and s.peek(0x400) == 1
    before = s.cycle
    s.step(2)
    assert s.pc == LEAF_RTS and s.cycle > before


def test_step_over_runs_a_call_to_its_return():
    s = stub()
    to(s, CALL)
    sp = s.regs()["sp"]
    stop = s.next()
    assert (stop.reason, stop.pc, s.regs()["sp"]) == ("step", AFTER, sp)
    assert s.peek(0x401) == 1
    assert s.next().pc == BODY


def test_step_out_returns_to_the_caller():
    s = stub()
    to(s, LEAF)
    assert s.finish().pc == SUB_RTS
    assert s.finish().pc == AFTER
    assert s.regs()["sp"] == stub().regs()["sp"]


def test_run_to_an_address():
    s = stub()
    stop = s.run_to(LEAF_STORE)
    assert (stop.reason, stop.pc, s.regs()["a"]) == ("done", LEAF_STORE, 1)


def test_breakpoint_with_a_register_condition():
    s = stub()
    s.break_at(SUB, "x == 3")
    stop = s.cont()
    assert (stop.reason, stop.pc, s.regs()["x"]) == ("break", SUB, 3)
    assert stop.detail == "$1100 if x == 3"
    s.delete(SUB)
    s.break_at(LEAF)
    assert (s.cont().pc, s.regs()["x"]) == (LEAF, 3)
    s.delete()
    assert s.cont(5000).reason == "limit"
    with pytest.raises(SessionError, match="no breakpoint"):
        s.delete(LEAF)


def test_conditions_over_memory_and_the_beam():
    s = stub()
    s.break_at(BODY, "cpu($0401) == 4 && ram(0x400) == 4")
    s.cont()
    assert s.peek(0x401) == 4 and s.pc == BODY
    _, line, _ = s.beam()
    s.delete()
    s.break_at(SUB, "line != %d" % line)
    s.cont()
    assert s.beam()[1] != line
    assert s.evaluate("io($D020) & 15") == s.peek(0xD020, "io") & 15


def test_breakpoint_hit_while_stepping_out():
    s = stub()
    to(s, SUB)
    s.break_at(LEAF_STORE)
    stop = s.finish()
    assert (stop.reason, stop.pc) == ("break", LEAF_STORE)


def test_write_watchpoint_stops_after_the_store():
    s = stub()
    s.watch(0x0401, cond="value == 4")
    stop = s.cont()
    assert (stop.reason, stop.pc, s.peek(0x401)) == ("watch", LEAF_RTS, 4)
    assert stop.detail == "$0401 = $04 (was $03) by $1203"


def test_watching_an_io_register_and_a_range():
    s = stub()
    s.watch(0xD020)
    assert (s.cont().pc, s.cont().pc) == (SUB_CALL, SUB_CALL)
    s.unwatch()
    s.watch(0x0400, 0x0401, "addr == $401 && old == 1")
    assert (s.cont().pc, s.peek(0x401)) == (LEAF_RTS, 2)
    with pytest.raises(SessionError, match="bad watch"):
        s.watch(5, 4)


def test_the_first_instruction_is_watched_and_owned():
    s = stub({0x1000: ["INC $0400", "INC $0400", "JMP $1003"]}, interval=30)
    assert s.who(0x400).writer is None
    s.watch(0x400)
    stop = s.cont()
    assert (stop.reason, stop.pc) == ("watch", 0x1003)
    assert s.who(0x400).writer.pc == 0x1000
    s.step(20)
    s.unwatch()
    s.watch(0x400, cond="value == 3")
    s.back(25)
    assert s.cont().pc == 0x1006 and s.peek(0x400) == 3
    s.unwatch()
    s.watch(0x400)
    assert s.cont().reason == "watch" and s.peek(0x400) == 4


def test_read_watchpoint_stops_after_the_load():
    s = stub()
    s.watch(0x0400, kind="r")
    stop = s.cont()
    assert (stop.reason, stop.pc, stop.detail) == ("watch", LEAF_STORE, "$0400 read $01 by $1200")
    s.unwatch()
    s.watch(0x0400, kind="r", cond="value == 3 && old == 0")
    assert s.cont(2000).reason == "limit"
    s.unwatch()
    s.watch(0x0400, 0x0400, "value == 3", "r")
    assert (s.cont().pc, s.regs()["a"]) == (LEAF_STORE, 3)
    with pytest.raises(SessionError, match="bad watch kind"):
        s.watch(0x400, kind="x")


def test_read_and_write_watchpoint_stops_at_both():
    s = stub()
    s.watch(0x0400, kind="rw")
    got = [s.cont() for _ in range(4)]
    assert [(g.pc, g.detail) for g in got] == [
        (CALL, "$0400 = $01 (was $00) by $1003"),
        (LEAF_STORE, "$0400 read $01 by $1200"),
        (CALL, "$0400 = $02 (was $01) by $1003"),
        (LEAF_STORE, "$0400 read $02 by $1200"),
    ]


def test_an_instruction_with_two_hits_stops_twice_at_one_decode():
    s = stub({0x1000: ["INC $0400", "INC $0400", "JMP $1003"]})
    s.watch(0x400, kind="rw")
    first, second = s.cont(), s.cont()
    assert (first.pc, first.cycle) == (second.pc, second.cycle) == (0x1003, first.cycle)
    assert first.detail == "$0400 read $00 by $1000"
    assert second.detail == "$0400 = $01 (was $00) by $1000"
    assert s.cont().detail == "$0400 read $01 by $1003"
    assert s.step().pc == 0x1003 and s.peek(0x400) == 2
    s.unwatch()
    s.watch(0x400, kind="rw", cond="old == 2")
    assert s.cont().detail == "$0400 = $03 (was $02) by $1003"


def test_step_out_passes_over_every_hit_of_an_instruction():
    s = stub({0x1000: ["JSR $1100", "JMP $1000"], 0x1100: ["INC $0400", "RTS"]}, entry=0x1100)
    s.watch(0x400, kind="rw", cond="value == 99")
    stop = s.finish()
    assert (stop.reason, s.peek(0x400)) == ("step", 1)
    assert s.pc == kernal.READY


def test_a_write_condition_on_a_change():
    blocks = {0x1000: ["LDA #$01", "STA $0400", "STA $0400", "LDA #$02", "STA $0400"]}
    blocks[0x100D] = ["JMP $100D"]
    s = stub(blocks)
    s.watch(0x400, cond="value != old")
    assert s.cont().detail == "$0400 = $01 (was $00) by $1002"
    assert s.cont().detail == "$0400 = $02 (was $01) by $100A"
    assert s.cont(2000).reason == "limit"


#: X = 1; a load at $04FF,X crosses a page: a dummy read of $0400, the real read of $0500.
CROSS = {0x1000: ["LDX #$01", "LDA $04FF,X", "JMP $1005"]}


def test_dummy_accesses_are_passed_over_unless_asked_for():
    s = stub(CROSS)
    s.watch(0x400, kind="r")
    assert s.cont(2000).reason == "limit"
    s = stub(CROSS)
    s.watch(0x400, kind="r", dummy=True)
    stop = s.cont()
    assert (stop.pc, stop.detail) == (0x1005, "$0400 read $00 by $1002 (dummy)")


def test_a_watch_whose_condition_fails_lets_a_breakpoint_at_its_stop_through():
    s = stub()
    s.watch(0x401, cond="value == 99")
    s.break_at(LEAF_RTS, "a == 2")
    stop = s.cont()
    assert (stop.reason, stop.pc, s.regs()["a"]) == ("break", LEAF_RTS, 2)
    s.delete()
    s.unwatch()
    s.watch(0x400, kind="r")
    to(s, CALL)
    assert (s.next().pc, s.next().pc) == (LEAF_STORE, LEAF_RTS)
    to(s, SUB)
    stop = s.finish()
    assert (stop.reason, stop.pc) == ("watch", LEAF_STORE)
    assert (s.finish().reason, s.pc) == ("step", SUB_RTS)


def test_watchpoints_survive_back_and_seek():
    s = stub(interval=60)
    s.watch(0x401, cond="value == 3")
    stop = s.cont()
    here = (stop.cycle, stop.detail)
    s.back(20)
    stop = s.cont()
    assert (stop.cycle, stop.detail) == here
    s.seek(0)
    stop = s.cont()
    assert (stop.cycle, stop.detail) == here
    assert s.seek(here[0] + 500).reason == "step" and s.cycle >= here[0] + 500
    stop = s.cont(10**5)
    assert stop.detail == here[1] and stop.cycle > here[0] + 500


def test_breakpoints_survive_back_and_seek():
    s = stub(interval=60)
    s.break_at(LEAF, "x == 3")
    here = s.cont().cycle
    s.back(20)
    assert s.cont().cycle == here
    s.seek(0)
    stop = s.cont()
    assert (stop.reason, stop.cycle, s.regs()["x"]) == ("break", here, 3)


#: Stores to $D020 with I/O mapped, then with RAM there ($01 = $34), then I/O again.
BANKED = {
    0x1000: ["LDA #$05", "STA $D020", "LDA #$34", "STA $01", "LDA #$09", "STA $D020"],
    0x100E: ["LDA #$37", "STA $01", "LDA #$0E", "STA $D020", "JMP $1017"],
}


def test_vic_stores_carry_the_register_before():
    s = stub(BANKED, interval=30)
    s.watch(0xD020, cond="old == 9")
    assert s.cont(2000).reason == "limit" and s.peek(0xD020, "ram") == 9
    got = s.who(0xD020)
    assert got.writer.pc == 0x1014
    assert got.target.tolist() == ["vic", "ram", "vic"]
    assert got.writes["value"].tolist() == [5, 9, 14]
    assert got.writes["pc"].tolist() == [0x1002, 0x100B, 0x1014]
    assert got.writes["old"].tolist() == [0xF0, 0xFF, 0xF5]
    s.seek(0)
    s.unwatch()
    s.watch(0xD020, cond="old == $F5")
    stop = s.cont()
    assert (stop.pc, stop.detail) == (0x1017, "$D020 = $0E (was $F5) by $1014")
    s.seek(0)
    s.unwatch()
    s.watch(0xD020, cond="value == 9 && old == $FF")
    assert s.cont().detail == "$D020 = $09 (was $FF) by $100B"


#: A store to SID's volume with I/O mapped, then one to the RAM under it ($01 = $34).
SID_STORES = {
    0x1000: ["LDA #$0F", "STA $D418", "LDA #$34", "STA $01", "LDA #$07", "STA $D418"],
    0x100E: ["JMP $100E"],
}


def test_sid_stores_have_no_old():
    s = stub(SID_STORES, interval=30)
    s.watch(0xD418)
    stop = s.cont()
    assert (stop.pc, stop.detail) == (0x1005, "$D418 = $0F (was --) by $1002")
    s.seek(0)
    s.unwatch()
    s.watch(0xD418, cond="old == $FF")
    assert s.cont().detail == "$D418 = $07 (was $FF) by $100B"
    got = s.who(0xD418)
    assert got.target.tolist() == ["sid", "ram"] and got.writes["value"].tolist() == [15, 7]
    assert known_old(got.writes["target"]).tolist() == [False, True]
    unknown = ~known_old(np.arange(len(smc.TARGETS)))
    assert np.asarray(smc.TARGETS)[unknown].tolist() == ["sid", "io1", "io2"]


def test_who_wrote_a_byte():
    s = stub()
    s.break_at(LEAF_RTS, "a == 5")
    s.cont()
    got = s.who(0x401)
    assert (got.writer.kind, got.writer.pc) == ("cpu", LEAF_STORE)
    assert got.writes["value"].tolist() == [1, 2, 3, 4, 5]
    assert got.writes["old"].tolist() == [0, 1, 2, 3, 4]
    assert got.writer.cycle == int(got.writes["cycle"][-1]) and got.dropped == 0
    assert s.who(0x402).writer is None and s.who(0x402).writes.size == 0
    assert s.who(0x401, keep=2).dropped == 3


def test_reverse_steps_land_on_the_digest_seen_going_forward():
    s = stub(interval=40)
    seen = [(s.cycle, s.m.digest())]
    for _ in range(40):
        s.step()
        seen.append((s.cycle, s.m.digest()))
    assert len(s.cps.saved) > 4
    stop = s.back()
    assert (stop.reason, (s.cycle, s.m.digest())) == ("back", seen[-2])
    s.back(17)
    assert (s.cycle, s.m.digest()) == seen[-19]
    s.step(5)
    assert (s.cycle, s.m.digest()) == seen[-14]
    s.seek(seen[3][0])
    assert (s.cycle, s.m.digest()) == seen[3]
    s.seek(seen[3][0] + 1)
    assert (s.cycle, s.m.digest()) == seen[4]
    s.seek(seen[30][0] - 1)
    assert (s.cycle, s.m.digest()) == seen[30]
    assert s.back(1000).reason == "start" and s.cycle == seen[0][0]
    assert s.seek(0).reason == "start"
    assert s.seek(s.cycle).cycle == seen[0][0]


def test_reverse_after_a_run_with_watches_and_breaks():
    s = stub(interval=200)
    s.break_at(SUB, "x == 9")
    s.cont()
    here = (s.cycle, s.m.digest())
    s.step(3)
    s.back(3)
    assert (s.cycle, s.m.digest()) == here
    s.cps.checkpoint()
    s.cps.saved[-1] = s.cps.saved[-1]._replace(digest=b"x")
    with pytest.raises(SessionError, match="diverged"):
        s.back()


def test_reverse_past_the_kept_checkpoints_replays_from_the_start():
    s = stub(interval=20, keep=2)
    seen = [(s.cycle, s.m.digest())]
    for _ in range(30):
        s.step()
        seen.append((s.cycle, s.m.digest()))
    assert s.cps.saved[0].cycle == seen[0][0] and s.cps.saved[1].cycle > seen[2][0]
    stop = s.seek(seen[2][0])
    assert (stop.reason, (s.cycle, s.m.digest())) == ("back", seen[2])
    s.step(28)
    stop = s.back(29)
    assert (stop.reason, (s.cycle, s.m.digest())) == ("back", seen[1])
    s.step(29)
    assert s.back(31).reason == "start" and (s.cycle, s.m.digest()) == seen[0]


def test_who_after_a_long_run_reaches_back_to_the_start():
    s = stub(interval=20, keep=1)
    s.break_at(LEAF_RTS, "a == 40")
    s.cont()
    assert s.cps.start == stub().cycle and len(s.cps.saved) == 2
    got = s.who(0x401, keep=64)
    assert got.writes["value"].tolist() == list(range(1, 41)) and got.dropped == 0
    assert (got.writer.kind, got.writer.pc) == ("cpu", LEAF_STORE)


def with_drive(entry=MAIN, **kw):
    m = stub(entry=entry).m
    m.attach_drive(8, "1541", None, rom=bytes(0x4000))
    return Session(m, **kw)


def test_a_machine_with_drives_attached_reverses():
    s = with_drive(interval=40)
    start = (s.cycle, s.m.digest())
    s.break_at(LEAF_RTS)
    assert s.cont(limit=10**6).reason == "break" and s.step(3).reason == "step"
    here = (s.cycle, s.m.digest())
    s.step(5)
    assert s.back(5).reason == "back" and (s.cycle, s.m.digest()) == here
    assert s.seek(0).reason == "start" and (s.cycle, s.m.digest()) == start
    assert s.cont(limit=10**6).reason == "break" and s.peek(0x401) == 1
    s.delete()
    s.watch(0x401, cond="value == 8")
    stop = s.cont(limit=10**6)
    assert (stop.reason, stop.pc, s.peek(0x401)) == ("watch", LEAF_RTS, 8)
    got = s.who(0x401)
    assert got.writes["value"].tolist() == list(range(1, 9))
    assert (got.writer.kind, got.writer.pc) == ("cpu", LEAF_STORE)


def test_a_machine_with_drives_attached_leaves_its_start():
    assert with_drive().step().pc == BODY
    s = with_drive(entry=LEAF)
    s.break_at(LEAF)
    stop = s.finish()
    assert (stop.reason, s.pc) == ("step", kernal.READY)
    assert s.back().pc == LEAF_RTS


def test_a_machine_with_drives_attached_profiles():
    s = with_drive()
    start = s.cycle
    p = s.profile(9000)
    assert p.cycles == (s.cycle - 1) - start >= 9000 and LEAF in p.routines
    assert s.back().reason == "back"


def test_a_machine_that_refuses_clone_runs_forward_only():
    m = stub().m
    smc.Recorder(m, bytes(m.ram)).begin()
    s = Session(m, interval=40)
    s.break_at(LEAF_RTS)
    assert s.cont().reason == "break" and s.step(3).reason == "step"
    for refused in (s.back, lambda: s.seek(0), lambda: s.who(0x401)):
        with pytest.raises(SessionError, match="refuses clone"):
            refused()


def test_a_hit_and_a_breakpoint_at_one_decode_stop_hit_first():
    s = stub()
    s.watch(0x401)
    s.break_at(LEAF_RTS)
    first, second = s.cont(), s.cont()
    assert (first.reason, second.reason) == ("watch", "break")
    assert first.pc == second.pc == LEAF_RTS and first.cycle == second.cycle
    third = s.cont()
    assert (third.reason, third.pc, s.peek(0x401)) == ("watch", LEAF_RTS, 2)
    assert s.step().pc == SUB_RTS and s.cont().reason == "watch"


def test_finish_settles_a_decode_before_its_breakpoint():
    blocks = {0x1000: ["JSR $1100", "JMP $1000"], 0x1100: ["INC $0400", "RTS"]}
    s = stub(blocks, entry=0x1100)
    s.watch(0x400, kind="rw")
    s.break_at(0x1103, "x == 99")
    assert [s.finish().detail for _ in range(2)] == [
        "$0400 read $00 by $1100",
        "$0400 = $01 (was $00) by $1100",
    ]
    assert s.pc == 0x1103 and s.finish().pc == kernal.READY


def test_overlapping_watchpoints_each_take_their_hits():
    s = stub()
    s.watch(0x0400, 0x0401, cond="value == 99")
    s.watch(0x0401, cond="value == 2")
    s.watch(0x0400, kind="r", cond="value == 3")
    stop = s.cont()
    assert (stop.pc, stop.detail) == (LEAF_RTS, "$0401 = $02 (was $01) by $1203")
    assert s.cont().detail == "$0400 read $03 by $1200"


def test_a_step_passes_over_the_hits_it_makes():
    s = stub({0x1000: ["INC $0400", "INC $0400", "JMP $1003"]})
    s.watch(0x400, kind="rw")
    assert s.step().pc == 0x1003
    assert s.cont().detail == "$0400 read $01 by $1003"


def test_bank_views():
    blocks = {0x1000: ["LDA #$35", "STA $01", "NOP", "JMP $1003"]}
    s = stub(blocks)
    s.m.ram[0xE000] = 0x42
    s.m.ram[0xD020] = 0x99
    assert s.peek(0xE000) == s.peek(0xE000, "rom") == roms.kernal_stub()[0]
    assert s.peek(0xE000, "ram") == 0x42
    assert s.peek(0xA000, "rom") == 0 and s.peek(0x1000, "rom") is None
    border = s.peek(0xD020, "io")
    assert s.peek(0xD020) == border and s.peek(0xD020, "ram") == 0x99
    assert s.peek(0xD400) is None and s.peek(0xD400, "io") is None and s.peek(0x2000, "io") is None
    assert s.peek(0, "cpu") == 0x2F and s.peek(1) == 0x37
    s.step(2)
    assert s.peek(1) == 0x35 and s.peek(0xE000) == 0x42 and s.peek(0xA000) == s.peek(0xA000, "ram")
    assert s.image()[0xE000] == 0x42
    assert s.mem(0xD020, 2, "ram") == [0x99, s.m.ram[0xD021]]
    with pytest.raises(SessionError, match="no view"):
        s.peek(0, "vram")


def test_profile_totals_are_the_run_cycles():
    s = stub()
    start, count = s.cycle, s.peek(0x400)
    p = s.profile(9000)
    assert p.cycles == (s.cycle - 1) - start >= 9000
    assert sum(c for c, _ in p.routines.values()) == p.cycles
    assert sum(sum(row.values()) for row in p.lines.values()) == p.cycles
    calls = (s.peek(0x400) - count) & 0xFF
    assert abs(p.routines[SUB][1] - calls) <= 1 and abs(p.routines[LEAF][1] - calls) <= 1
    for entry, per in ((SUB, 6 + 6 + 6), (LEAF, 4 + 4 + 6)):
        cycles, n = p.routines[entry]
        assert abs(cycles - per * n) <= per
    lines = s.m.beam(np.array([start, s.cycle]))[1]
    assert set(p.lines) <= set(range(312)) and lines[0] in p.lines


def same_profile(s, cycles):
    """The native profile of ``s`` and the decode hook's (:mod:`profref`) on a clone: the same
    routines, calls and cycles. Lines differ: the hook places an instruction on its decode's
    line, the native profile each cycle on its own; each routine's total over them agrees."""
    ref = reference(s.m.clone(), cycles, s.interval)
    got = s.profile(cycles)
    assert (got.cycles, got.routines) == (ref.cycles, ref.routines)
    for p in (got, ref):
        per = {}
        for row in p.lines.values():
            for k, c in row.items():
                per[k] = per.get(k, 0) + c
        assert per == {k: c for k, (c, _) in p.routines.items() if c}
    return got, ref


def test_the_native_profile_is_the_decode_hooks():
    got, ref = same_profile(stub(), 9000)
    assert set(got.routines) == {None, SUB, LEAF} and got.lines != ref.lines


@needs_roms
def test_the_native_profile_is_the_decode_hooks_through_interrupts():
    s = Session.from_image(jh.load_bytes(prg(0x0801, BASIC)))
    got, _ = same_profile(s, 100_000)
    assert names(0xFF48) == "PULS" and got.routines[0xFF48][1] > 1


def test_a_jam_stops_every_command():
    assert stub(JAM).step(3).reason == "jam"
    assert stub(JAM).cont().reason == "jam"
    assert stub(JAM).finish().reason == "jam"
    s = stub(JAM)
    assert s.seek(s.cycle + 500).reason == "jam" and s.pc == 0x1001


def test_a_prg_sid_and_snapshot_on_the_stub():
    s = Session.from_image(jh.load_bytes(prg(0x0801, BASIC)), stub=True)
    assert s.pc == SYS and s.peek(0x2D) | s.peek(0x2E) << 8 == 0x0801 + len(BASIC)
    s = Session.from_image(jh.sid_image(sid(songs=3)), stub=True, song=2)
    assert (s.pc, s.regs()["a"], s.peek(1)) == (0x1000, 1, 0x37)
    assert s.peek(0xD01A, "io") & 15 == 0
    mem = bytearray(0x10000)
    mem[0xC000:0xC003] = bytes([0x4C, 0x00, 0xC0])
    s = Session.from_image(jh.load_bytes(vsf(mem, 0xC000, 0x36, (1, 2, 3, 0xF0, 0x21))), stub=True)
    r = s.regs()
    assert (r["pc"], r["a"], r["x"], r["y"], r["sp"], r["port"]) == (0xC000, 1, 2, 3, 0xF0, 0x36)
    with pytest.raises(SessionError, match="debug needs"):
        Session.from_image(jh.load_bytes(b"\x60", base=0x1000), stub=True)


@needs_roms
def test_a_prg_without_a_sys_line_is_placed_as_it_is():
    code = bytes([0xA2, 0xFF, 0x9A, 0x78, 0x20, 0x00, 0x10, 0x00, 0x60])
    img = jh.load_bytes(prg(0x0800, code))
    img.entry(0x0800, "entry")
    s = Session.from_image(img)
    assert s.pc == 0x0800 and bytes(s.peek(0x0800 + i) for i in range(len(code))) == code


def test_rom_names():
    assert names(0xF1CA) == "NBSOUT" and names(0x1000) is None


def test_no_roms_is_a_session_error(monkeypatch):
    def fail():
        raise roms.RomFetchError("offline")

    monkeypatch.setattr("jennings_handler.session.freerun.real_roms", fail)
    with pytest.raises(SessionError, match="offline"):
        Session.from_image(jh.load_bytes(prg(0x0801, BASIC)))


@needs_roms
def test_a_prg_on_a_booted_c64_returns_to_basic():
    s = Session.from_image(jh.load_bytes(prg(0x0801, BASIC)))
    assert s.pc == SYS and s.peek(0xE000) == s.peek(0xE000, "rom") != s.peek(0xE000, "ram")
    border = s.peek(0xD020, "io")
    s.step()
    assert s.peek(0xD020, "io") & 15 == (border + 1) & 15
    assert s.step().pc == kernal.READY
    assert s.who(0xD020).writes["pc"].tolist() == [SYS]


@needs_roms
def test_a_snapshot_on_a_booted_c64():
    mem = bytearray(0x10000)
    mem[0xC000:0xC006] = bytes([0x8D, 0x00, 0x04, 0x4C, 0x03, 0xC0])
    mem[0x0314:0x0316] = (0xEA31).to_bytes(2, "little")
    s = Session.from_image(jh.load_bytes(vsf(mem, 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20))))
    s.step()
    assert s.peek(0x400) == 0x5A
    s.break_at(0xEA31)
    assert s.cont().pc == 0xEA31
    assert s.run_to(0xC003).pc == 0xC003


@needs_roms
def test_a_snapshot_with_chip_state_resumes_with_it():
    mem = bytearray(0x10000)
    mem[0xC000:0xC006] = bytes([0x8D, 0x00, 0x04, 0x4C, 0x03, 0xC0])
    mem[0x0314:0x0316] = (0xEA31).to_bytes(2, "little")
    snap = jh.load_bytes(vsf_chips(mem, 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20), model=3))
    s = Session.from_image(snap)
    assert s.pc == 0xC000 and s.m.ntsc and s.regs()["a"] == 0x5A
    assert s.step().pc == 0xC003 and s.peek(0x400) == 0x5A
    assert s.back().pc == 0xC000 and s.peek(0x400) == 0
    s.break_at(0xEA31)
    assert s.cont(100_000).reason == "limit"


def test_inputs_are_scheduled_in_frames_from_the_sessions_start():
    s, start = stub(inputs=inputs.joy("2:2:fire")), stub().cycle
    assert s.cycle == start
    assert s.m.inputs == [(start + 2 * s.interval, "joy", 2, 0x10)]
    with pytest.raises(SessionError, match="inputs: "):
        stub(inputs=[(0, "mouse", 1)])


@pytest.mark.parametrize(
    "drives,why",
    [
        ([(8, "1540", None)], "drives: a drive is"),
        ([(12, "1541", None)], "drives: "),
        ([(8, "1541", None), (8, "1571", None)], "drives: "),
    ],
)
def test_drives_the_library_refuses_are_session_errors(drives, why, monkeypatch):
    monkeypatch.setattr(roms, "drive_rom", lambda model, **kw: bytes(0x4000 << (model != "1541")))
    with pytest.raises(SessionError, match=why):
        stub(drives=drives)


def test_drives_are_on_the_bus_before_the_first_checkpoint(monkeypatch):
    monkeypatch.setattr(roms, "drive_rom", lambda model, **kw: bytes(0x4000))
    s = stub(drives=[(9, "1541", None)], interval=40)
    assert s.m.drives == [9] and s.cps.saved[0].state.drives == [9]
    start = (s.cycle, s.m.digest())
    s.step(30)
    assert s.seek(0).reason == "start" and (s.cycle, s.m.digest()) == start
    assert s.m.drives == [9]


def test_c64_history_covers_reset_and_disarmed_replay():
    s = stub()
    start = s.m.digest()
    assert s.m.reset_pending and s.m.history_armed
    s.step(3)
    assert [row.pc for row in s.m.history()] == [MAIN, BODY, MAIN + 3]
    assert s.back(2).pc == BODY
    s.step(8)
    s.m.history_disarm()
    assert s.back(9).pc == MAIN and s.m.digest() == start
    assert s.m.history_armed
