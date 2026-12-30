from types import SimpleNamespace

import dejennings
import numpy as np
import pytest
from asm import assemble
from deity_informant_evidence import facts as certified
from deity_informant_evidence import provenance, runfacts
from deity_informant_evidence.trace import Facts
from conftest import (
    BASIC,
    SYS,
    TABLE,
    TABLE_END,
    prg,
    run_cli,
    sid,
    snapshot_mem,
    songlengths,
    vsf,
    vsf_chips,
)
from deity_informant.memory_adapter import extents as layout
from vagrant_moses import freerun, roms
from vagrant_moses.regnames import lookup
from vagrant_moses.peripherals import DriveState

import jennings_handler as jh
from jennings_handler import run

PLAY_STARTS = {0x100B, 0x100D, 0x1010, 0x1013, 0x1014, 0x1016, 0x1018, 0x101A, 0x101C}
needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")


def test_songs_default_to_every_song_and_are_checked():
    img = jh.sid_image(sid(songs=3))
    assert run.songs(img) == [1, 2, 3]
    assert run.songs(img, [3, 1, 3]) == [1, 3]
    with pytest.raises(run.RunError, match="no song 4"):
        run.songs(img, [4])


@needs_roms
def test_sid_run_calls_init_then_play_once_a_frame():
    img = jh.sid_image(sid(songs=2))
    facts = run.observe(img, 9)
    assert {0x1000, 0x1003, 0x1006, 0x1008, 0x100A} | PLAY_STARTS == set(facts.starts)
    assert (0x1016, 0x101A) in facts.edges and (0x1016, 0x1018) in facts.edges
    assert facts.accesses[(0x100D, False)] == list(range(TABLE, TABLE + 8))
    assert facts.accesses[(0x1010, True)] == [0xD400]
    assert facts.entry_port[0x1003] == [[0x2F, 0x37]]
    oracle = run.oracle(facts)
    assert oracle.executed == frozenset(facts.starts)
    assert oracle.fetches[0x1000] == frozenset({0x4C})


@needs_roms
def test_sid_without_play_runs_init_only():
    img = jh.sid_image(sid(play=0))
    facts = run.observe(img, 5)
    assert not PLAY_STARTS & set(facts.starts) and 0x1006 in facts.starts
    assert not run.extents(img)


def test_extents_are_the_table_play_reads():
    got = run.extents(jh.sid_image(sid(songs=2)))
    assert [(e.start, e.end, e.stride, e.kind) for e in got] == [(TABLE, TABLE_END, 1, "bytes")]


def spans(got):
    return [(e.start, e.end, e.stride, e.kind) for e in got]


def test_extents_hold_forever_without_call_counts(capsys):
    assert spans(run.extents(jh.sid_image(sid(songs=2)))) == [(TABLE, TABLE_END, 1, "bytes")]
    assert "play certified song 1 forever, song 2 forever" in capsys.readouterr().err


def test_extents_of_a_call_count_are_the_table_those_calls_read(capsys):
    img = jh.sid_image(sid(songs=2))
    assert spans(run.extents(img, calls={1: 3, 2: 3})) == [(TABLE, TABLE + 3, 1, "bytes")]
    assert "play certified song 1 for 3 calls, song 2 for 3 calls" in capsys.readouterr().err
    assert spans(run.extents(img, [2], calls={2: 1})) == [(TABLE, TABLE + 1, 1, "bytes")]
    assert "play certified song 2 for 1 calls\n" in capsys.readouterr().err


def test_extents_of_counted_and_uncounted_songs_join(capsys):
    img = jh.sid_image(sid(songs=2))
    assert spans(run.extents(img, calls={1: 3, 2: 5})) == [(TABLE, TABLE + 5, 1, "bytes")]
    capsys.readouterr()
    assert spans(run.extents(img, calls={1: 3})) == [(TABLE, TABLE_END, 1, "bytes")]
    assert "play certified song 1 for 3 calls, song 2 forever" in capsys.readouterr().err


def test_uncertified_play_gives_no_extents(capsys):
    image = bytes([0x60, 0x4C, 0x01, 0x10])
    img = jh.sid_image(sid(init=0x1000, play=0x1001, image=image))
    assert not run.extents(img)
    assert "no extents: play is not certified (song 1 forever)" in capsys.readouterr().err
    assert not run.extents(img, calls={1: 4})
    assert "no extents: play is not certified (song 1 for 4 calls)" in capsys.readouterr().err


@needs_roms
def test_prg_runs_free_from_its_sys_line():
    img = jh.load_bytes(prg(0x0801, BASIC))
    assert run.entry(img) == SYS
    facts = run.observe(img, 2)
    assert {SYS, SYS + 3} <= set(facts.starts)
    assert facts.accesses[(SYS, True)] == [0xD020]
    assert facts.entries.get(0xFF48) == "irq"
    assert not run.extents(img)


@needs_roms
def test_snapshot_resumes_with_its_registers_and_port():
    mem = bytearray(0x10000)
    mem[0xC000:0xC006] = bytes([0x8D, 0x00, 0x04, 0x4C, 0x03, 0xC0])  # STA $0400, JMP $C003
    mem[0x0314:0x0316] = (0xEA31).to_bytes(2, "little")
    snap = jh.load_bytes(vsf(mem, 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20)))
    facts = run.observe(snap, 2)
    assert {0xC000, 0xC003, 0xEA31} <= set(facts.starts)
    assert facts.writes[0x400] == [0x5A] and facts.banks[0xC000] == [7]
    assert facts.entries == {0xFF48: "irq"}


@needs_roms
def test_entry_given_on_raw_bytes_runs():
    img = jh.load_bytes(bytes([0xEE, 0x20, 0xD0, 0x60]), base=0x1000)
    img.entry(0x1000, "entry")
    assert run.observe(img, 1).accesses[(0x1000, True)] == [0xD020]


def test_raw_bytes_have_no_entry_to_run():
    with pytest.raises(dejennings.LoadError, match="--run needs"):
        run.entry(jh.load_bytes(b"\x60", base=0x1000))


def test_mixed_extents_are_those_of_the_joined_songs(capsys):
    img = jh.sid_image(sid(songs=2))
    init, play = run._at(img, "init"), run._at(img, "play")  # pylint: disable=protected-access
    states = provenance.starts(img.mem.tobytes(), init, run.VOLATILE, accs=[0, 1])
    images = [bytes(s.memory) for s in states]
    parts = [
        runfacts.certify([im], play, run.VOLATILE, calls=[n]) for im, n in zip(images, (3, None))
    ]
    joined = certified.joined(parts, images)
    want = layout.layout(joined, images, [play], run.VOLATILE, lookup).extents()
    got = run.extents(img, calls={1: 3})
    assert [dejennings.Extent(**e) for e in want] == got
    assert spans(got) == [(TABLE, TABLE_END, 1, "bytes")]
    assert "song 1 for 3 calls, song 2 forever" in capsys.readouterr().err


def test_documented_calls_are_each_wanted_songs_listed_length(write):
    data = sid(songs=3)
    img = jh.sid_image(data)
    lengths = write("Songlengths.md5", songlengths((data, ["0:00.100", "0:01.000"])))
    assert run.documented_calls(img, lengths) == {1: 6, 2: 51, 3: None}
    assert run.documented_calls(img, lengths, [2]) == {2: 51}
    unlisted = write("Other.md5", songlengths((sid(songs=3, name="Other"), ["0:01"])))
    assert run.documented_calls(img, unlisted) == {1: None, 2: None, 3: None}


def test_a_sid_has_no_end_state_or_stages():
    img = jh.sid_image(sid())
    assert run.end_state(img, 1) is None
    with pytest.raises(run.RunError, match="--stages needs a program that is not a .sid"):
        run.stages(img, 1)


@needs_roms
def test_snapshot_end_state_and_stages_resume_from_its_registers():
    mem = bytearray(0x10000)
    mem[0xC000:0xC006] = bytes([0x8D, 0x00, 0x04, 0x4C, 0x03, 0xC0])  # STA $0400, JMP $C003
    mem[0x0314:0x0316] = (0xEA31).to_bytes(2, "little")
    snap = jh.load_bytes(vsf(mem, 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20)))
    end = run.end_state(snap, 1)
    assert not end.jammed and end.ram[0x0400] == 0x5A and end.port_data == 0x37
    got = run.stages(snap, 1)
    assert [s.pc for s in got] == [0xC000] and got[0].state.ram[0x0400] == 0
    got = run.stages(snap, 1, end=True)
    state = got[1]
    assert [s.pc for s in got[0]] == [0xC000]
    assert (state.pc, state.cycle, bytes(state.ram)) == (end.pc, end.cycle, bytes(end.ram))


@needs_roms
def test_a_jam_is_the_end_state_and_described_with_its_pc():
    img = jh.load_bytes(bytes([0xA9, 0x07, 0x02]), base=0x1000)
    img.entry(0x1000, "entry")
    end = run.end_state(img, 1)
    assert end.jammed and end.pc == 0x1002 and end.a == 0x07
    text = run.describe(end)
    assert text.startswith("run CPU jammed at $1002, cycle ") and "A=$07" in text
    assert "raster line %d cycle %d" % (end.line, end.line_cycle) in text


@needs_roms
def test_settle_gives_the_image_the_end_state_ram_and_keeps_its_segments():
    img = jh.load_bytes(prg(0x0801, BASIC))
    segments, entries = img.merged(), dict(img.entries)
    end = run.end_state(img, 1)
    assert run.describe(end).startswith("run ended at $")
    assert run.settle(img, end) is img
    assert (img.mem == end.ram).all() and img.merged() == segments and img.entries == entries


#: At $1000: LDA #$E8, STA $1008, JMP $1008; $1008 is BRK until the store makes it INX, then
#: JMP $1009 loops.
SMC = bytes([0xA9, 0xE8, 0x8D, 0x08, 0x10, 0x4C, 0x08, 0x10, 0x00, 0x4C, 0x09, 0x10])
#: The bytes the store completes: INX, JMP $1009.
LOOP = bytes([0xE8, 0x4C, 0x09, 0x10])


def smc():
    img = jh.load_bytes(SMC, base=0x1000)
    img.entry(0x1000, "entry")
    return img


def test_chips_are_a_snapshots_bytes_when_it_holds_x64sc_chip_state():
    data = vsf_chips(snapshot_mem(), 0xC000)
    assert run.chips(jh.load_bytes(data)) == data
    assert run.chips(jh.load_bytes(vsf(snapshot_mem(), 0xC000))) is None
    assert run.chips(jh.load_bytes(prg(0x0801, BASIC))) is None
    bare = jh.load_bytes(data)
    bare.vsf = bare.vsf.replace(b"C64SC", b"C64\0\0")
    assert run.chips(bare) is None


@needs_roms
@pytest.mark.parametrize("model, ntsc", [(0, False), (3, True)])
def test_snapshot_with_chip_state_resumes_with_its_chips(model, ntsc):
    snap = jh.load_bytes(vsf_chips(snapshot_mem(), 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20), model))
    facts = run.observe(snap, 2)
    assert {0xC000, 0xC003} <= set(facts.starts) and facts.writes[0x400] == [0x5A]
    assert not facts.entries
    end = run.end_state(snap, 2)
    assert 0 <= end.cycle - 2 * freerun.frame_cycles(ntsc) < 8 and end.ram[0x400] == 0x5A
    assert [s.pc for s in run.stages(snap, 1)] == [0xC000]


@needs_roms
def test_where_finds_a_value_at_each_cut():
    got = run.where(smc(), 1, LOOP, ("cycle=0", "end", "pc=2000"))
    assert [name for name, _, _ in got] == ["cycle=0", "end", "pc=2000"]
    assert got[0][2] == [] and got[1][2] == [0x1008] and got[1][1].pc == 0x1009
    assert got[2][1] is None and got[2][2] is None


@needs_roms
def test_who_writes_names_the_last_writer_of_each_byte():
    got = run.who_writes(smc(), 1, 0x1007, 0x1008)
    assert list(got.last) == [0x1008]
    w = got.last[0x1008]
    assert (w["kind"], w["pc"], w["op"]) == ("cpu", 0x1002, 0x8D) and w["cycle"] > 0
    assert [(r["addr"], r["old"], r["value"]) for r in got.log] == [(0x1008, 0x00, 0xE8)]
    assert run.who_writes(smc(), 1, 0x1008, at="pc=2000") is None
    assert len(run.who_writes(smc(), 1, 0x1008, limit=1).log) == 1


@needs_roms
def test_states_gives_the_machine_at_each_cut():
    end, never, first = run.states(smc(), 1, ("end", "pc=$2000", "pc=$1002"))
    assert never is None and (first.pc, end.pc) == (0x1002, 0x1009)
    assert 0 < first.cycle < end.cycle and end.ram[0x1008] == LOOP[0] != first.ram[0x1008]
    (last,) = run.states(smc(), 1)
    assert (last.pc, last.cycle) == (end.pc, end.cycle)


def test_queries_need_a_program_that_is_not_a_sid_and_a_cut():
    img = jh.sid_image(sid())
    with pytest.raises(run.RunError, match="states needs a program that is not a .sid"):
        run.states(img, 1)
    with pytest.raises(run.RunError, match="where needs a program that is not a .sid"):
        run.where(img, 1, b"\x01")
    with pytest.raises(run.RunError, match="who-writes needs a program"):
        run.who_writes(img, 1, 0x1000)
    with pytest.raises(run.RunError, match="where needs a value"):
        run.where(smc(), 1, b"")
    with pytest.raises(run.RunError, match="not a cut"):
        run.who_writes(smc(), 1, 0x1000, at="soon")


def test_interrupt_entries_are_named_from_the_facts_where_the_image_has_none():
    img = smc()
    facts = SimpleNamespace(entries={0x1000: "irq", 0x1008: "nmi", 0xFF48: "irq"})
    assert run.name_entries(img, facts) is img
    assert img.entries == {0x1000: "entry", 0x1008: "nmi", 0xFF48: "irq"}


def test_beams_are_one_note_per_handler():
    many = [[line, 3] for line in range(run.BEAMS + 2)]
    facts = SimpleNamespace(
        entries={0x085E: "irq"},
        entry_beams={0x085E: [[48, 7], [49, 8]], 0x08CE: many},
        io_beams={},
    )
    got = run.beams(facts)
    assert got[0x085E] == ["line 48 cycle 7, line 49 cycle 8"]
    (nmi,) = got[0x08CE]
    assert nmi.startswith("line 0 cycle 3, line 1 cycle 3")
    assert nmi.endswith("line %d cycle 3 and 2 more" % (run.BEAMS - 1))
    assert not run.beams(SimpleNamespace(entries={}, entry_beams={}, io_beams={}))


def test_io_beams_are_one_note_per_access_site_after_the_entry_beams():
    many = [[line, 1] for line in range(run.BEAMS + 1)]
    facts = SimpleNamespace(
        entry_beams={0x085E: [[48, 7]]},
        io_beams={
            (0x086E, 0xD019, "write"): [[48, 41]],
            (0x086E, 0xD019, "read"): [[48, 39], [303, 14]],
            (0x085E, 0xD020, "write"): many,
        },
    )
    got = run.beams(facts)
    assert got[0x086E] == [
        "read $D019 at line 48 cycle 39, line 303 cycle 14",
        "write $D019 at line 48 cycle 41",
    ]
    entry, io = got[0x085E]
    assert entry == "line 48 cycle 7"
    assert io.startswith("write $D020 at line 0 cycle 1, ")
    assert io.endswith("line %d cycle 1 and 1 more" % (run.BEAMS - 1))


def test_oracle_names_interrupt_entries_by_kind():
    facts = SimpleNamespace(
        starts=[0x1000], edges=[], fetches={}, accesses={}, entries={0x1000: "nmi"}
    )
    got = run.oracle(facts)
    assert got.entries == {0x1000} and got.entry_kinds == {0x1000: "nmi"}
    assert not run.oracle(SimpleNamespace(**dict(vars(facts), entries=[0x1000]))).entry_kinds


def test_a_sid_with_init_runs_as_a_tune_anything_else_as_a_program():
    assert not run.program(jh.sid_image(sid()))
    assert run.program(smc()) and run.program(jh.load_bytes(prg(0x0801, BASIC)))


@needs_roms
def test_joined_facts_hold_every_stages_starts_and_entries():
    staged = run.stages(smc(), 1)
    got = run.joined(staged)
    assert len(staged) == 2 and {0x1000, 0x1008, 0x1009} <= set(got.starts)
    assert set(got.starts) == set().union(*(s.facts.starts for s in staged))
    assert got.entries == {k: v for s in staged for k, v in s.facts.entries.items()}


def test_copies_are_one_per_run_and_source_whatever_the_bank():
    facts = SimpleNamespace(
        copies=[
            [0x0400, 0x0866, 9, False],
            [0x0400, 0x2000, 2, False],
            [0xD000, 0x086F, 6, False],
            [0xD000, 0x086F, 6, True],
        ]
    )
    assert run.copies(facts) == [
        dejennings.Copy(0x0866, 0x0400, 9),
        dejennings.Copy(0x2000, 0x0400, 2),
        dejennings.Copy(0x086F, 0xD000, 6),
    ]
    assert not run.copies(SimpleNamespace(copies=[]))


def test_copies_leave_out_the_stores_the_kernal_and_basic_roms_made_while_mapped():
    ultimax, sixteen, eight = 64 | 16 | 7, 64 | 8 | 16 | 7, 64 | 8 | 7
    facts = SimpleNamespace(
        copies=[],
        copy_pcs={
            (0x0812, 7): [[0xC000, 0x0900, 16, False]],
            (0xE148, 7): [[0x030C, 0x0900, 1, False]],
            (0xA537, 7): [[0x0022, 0x002B, 1, False]],
            (0xE148, 5): [[0x0310, 0x0900, 2, False]],
            (0xA537, 6): [[0x0320, 0x002B, 3, False]],
            (0xE000, ultimax): [[0x0400, 0x0800, 4, False]],
            (0xA000, sixteen): [[0x0500, 0x0800, 5, False]],
            (0xA000, eight): [[0x0600, 0x0800, 6, False]],
            (0xE000, eight): [[0x0700, 0x0800, 7, False]],
        },
    )
    assert run.copies(facts) == [
        dejennings.Copy(0x0900, 0x0310, 2),
        dejennings.Copy(0x002B, 0x0320, 3),
        dejennings.Copy(0x0800, 0x0400, 4),
        dejennings.Copy(0x0800, 0x0500, 5),
        dejennings.Copy(0x0900, 0xC000, 16),
    ]


def copying_prg():
    """A BASIC ``SYS`` program that copies the 16 bytes at $0900 to $C000, then loops."""
    code = assemble(
        {
            0x080D: ["LDX #$0F", "LDA $0900,X", "STA $C000,X", "DEX", "BPL $080F", "JMP $0818"],
            0x0900: [".byte " + ",".join("$%02X" % (0x40 + k) for k in range(16))],
        }
    )
    return jh.load_bytes(prg(0x0801, BASIC[:12] + code), name="c.prg")


@needs_roms
def test_a_prg_runs_copies_keep_the_programs_copy():
    facts = run.observe(copying_prg(), 5)
    assert facts.copy_pcs[0x0812, 7] == [[0xC000, 0x0900, 16, False]]
    assert run.copies(facts) == [dejennings.Copy(0x0900, 0xC000, 16)]


def drive_state(size, at=0x0500, code=b"\xa9\x5a\x60"):
    """A ``DriveState`` of ``size`` bytes of RAM holding ``code`` at ``at``."""
    ram = np.zeros(size, np.uint8)
    ram[at : at + len(code)] = np.frombuffer(code, np.uint8)
    return DriveState(ram, at, 0, 0, 0, 0xFF, 0x20)


def drive_facts(*starts):
    return Facts(starts=list(starts), drives={})


ON = [(8, "1541", None), (9, "1581", None), (10, "1571", None)]


def test_a_drive_that_ran_code_outside_its_dos_rom_is_its_own_space():
    facts = Facts(
        drives={
            8: drive_facts(0xEBFF, 0x0500, 0x0502),
            9: drive_facts(0x1F00),
            10: drive_facts(0x8000, 0xFFFE),
        }
    )
    end = SimpleNamespace(
        drives={8: drive_state(0x800), 9: drive_state(0x2000, 0x1F00), 10: drive_state(0x800)}
    )
    got = run.drive_spaces(facts, end, ON)
    assert list(got) == ["drive8", "drive9"]
    img, oracle = got["drive8"]
    assert img.space == "1541" and img.merged() == [(0, 0x800)]
    assert img.mem[0x0500:0x0503].tobytes() == b"\xa9\x5a\x60" and not img.mem[0x800:].any()
    assert oracle.executed == {0xEBFF, 0x0500, 0x0502}
    img, oracle = got["drive9"]
    assert img.space == "1581" and img.merged() == [(0, 0x2000)] and img.mem[0x1F00] == 0xA9
    assert oracle.executed == {0x1F00}


def test_drive_spaces_need_an_end_state_and_the_drive_on_the_bus():
    facts = Facts(drives={8: drive_facts(0x0500)})
    end = SimpleNamespace(drives={8: drive_state(0x800)})
    assert not run.drive_spaces(facts, None, ON)
    assert not run.drive_spaces(facts, end, [(9, "1541", None)])
    assert not run.drive_spaces(Facts(), end, ON)


def test_a_sids_drive_spaces_are_per_song_when_there_are_several():
    facts = Facts(drives={8: drive_facts(0x0500)})
    ends = {2: SimpleNamespace(drives={8: drive_state(0x800)})}
    assert list(run.drive_spaces(facts, ends, ON)) == ["drive8"]
    ends[1] = SimpleNamespace(drives={8: drive_state(0x800, code=b"\x60")})
    got = run.drive_spaces(facts, ends, ON)
    assert list(got) == ["drive8.song1", "drive8.song2"]
    assert got["drive8.song1"][0].mem[0x0500] == 0x60 and got["drive8.song2"][0].mem[0x0500] == 0xA9


@needs_roms
def test_the_observing_pass_gives_its_end_state():
    facts, end = run.observe(smc(), 1, end=True)
    assert set(facts.starts) == set(run.observe(smc(), 1).starts)
    assert end.ram[0x1008] == 0xE8 and end.drives == {}
    img = jh.sid_image(sid(songs=2))
    facts, ends = run.observe(img, 9, end=True)
    assert sorted(ends) == [1, 2] and PLAY_STARTS <= set(facts.starts)


def test_per_song_frames_go_to_one_play(monkeypatch):
    seen = []
    monkeypatch.setattr(freerun, "play", lambda *a, **kw: seen.append(a[4]) or Facts())
    img = jh.load_bytes(sid(songs=3))
    run.observe(img, {1: 6, 2: 9, 3: 9})
    run.observe(img, {2: 9}, [2])
    assert seen == [{1: 6, 2: 9, 3: 9}, {2: 9}]
    with pytest.raises(run.RunError, match="missing frame count for song 1, 3"):
        run.observe(img, {2: 9})


@needs_roms
def test_documented_oracle_by_song():
    img = jh.load_bytes(sid(songs=2))
    counts = {1: 6, 2: 9}
    short = run.observe(img, counts, [1])
    assert 0x1018 not in run.oracle(short).executed
    both, ends = run.observe(img, counts, end=True)
    assert 0x1018 in run.oracle(both).executed
    assert ends[1].cycle < ends[2].cycle
    assert both == short.union(run.observe(img, 9, [2]))


def test_cia_song_numbers_follow_the_last_speed_bit():
    img = jh.sid_image(sid(songs=34, speed=0x80000001))
    assert img.cia_songs == {1, 32, 33, 34}


@needs_roms
@pytest.mark.parametrize(
    "flags,video_frames,cia_calls,observed",
    [(4, 51, 241, 10), (8, 60, 250, 9)],
)
def test_song_clocks_share_duration_but_have_distinct_counts(
    write, flags, video_frames, cia_calls, observed
):
    # Init loads a 4096-cycle timer. Play counts calls in RAM and writes the count to SID.
    image = bytes.fromhex("a9 ff 8d 04 dc a9 0f 8d 05 dc 60 ee 00 11 ad 00 11 8d 00 d4 60")
    data = sid(speed=2, flags=flags, songs=3, image=image, play=0x100B)
    img = jh.sid_image(data)
    lengths = write("Songlengths.md5", songlengths((data, ["0:01", "0:01"])))
    frames, calls = run.documented(img, lengths, fallback=9)
    assert frames == {1: video_frames, 2: video_frames, 3: 9}
    assert calls == {1: video_frames, 2: cia_calls, 3: None}
    _, ends = run.observe(img, 2, [1, 2], end=True)
    assert ends[1].cycle == ends[2].cycle
    assert ends[1].ram[0x1100] == 2
    assert ends[2].ram[0x1100] == observed


@needs_roms
def test_cia_documented_observation_and_certification_scopes(write):
    image = bytes.fromhex("a9 ff 8d 04 dc a9 0f 8d 05 dc 60 ee 00 11 ae 00 11 9d 00 12 8e 00 d4 60")
    data = sid(speed=1, image=image, play=0x100B)
    path = write("cia.sid", data)
    args = "--songlengths", write("Songlengths.md5", songlengths((data, ["0:00.100"])))
    code, _, err = run_cli("dis", path, "--run", *args)
    assert code == 0 and "song 1 ran 6 frames" in err and "song 1 for 25 calls" in err
    code, out, _ = run_cli("ask", path, "fact:store:1011:121D@observed", *args)
    assert code == 0 and "song 1 for 6 frames" in out
    assert run_cli("ask", path, "fact:store:1011:121E@observed", *args)[0] == 1
    code, out, _ = run_cli("why", path, "pc:1011", *args)
    assert code == 0 and "song 1 for 25 calls" in out


def test_an_image_oracle_holds_what_the_image_does_not_show():
    img = dejennings.Image()
    code = {
        0x1000: ["JSR $1010", "BNE $1008", "JMP ($0314)", "RTI"],
        0x1010: ["STA $1013", "NOP", "RTS"],
        0x1018: ["RTS", "LDX $02", "INY"],
    }
    img.place(0x1000, assemble(code))
    edges = [
        (0x1000, 0x1010),  # a call
        (0x1014, 0x1003),  # its return
        (0x1003, 0x1005),  # both sides of a branch
        (0x1003, 0x1008),
        (0x1005, 0x1019),  # an indirect jump
        (0x1005, 0x101B),  # and one to a handler
        (0x1008, 0x1000),  # the end of an interrupt
        (0x1018, 0x1000),  # a dispatch by RTS
        (0x2000, 0x1019),  # from outside the image
    ]
    starts = [0x1000, 0x1003, 0x1005, 0x1008, 0x1010, 0x1013, 0x1014, 0x1018, 0x1019, 0x101B]
    fetches = {a: [img.mem[a].item()] for a in starts} | {0x2000: [0x60]}
    fetches[0x1013] = [0xC8, 0xEA]
    fetches[0x1019] = [0xEA]
    facts = Facts(
        starts=[*starts, 0x2000],
        edges=edges,
        fetches=fetches,
        accesses={(0x1010, True): [0x1013], (0x1019, False): [2]},
        entries={0x101B: "nmi", 0x2000: "irq"},
    )
    got = run.image_oracle(img, facts)
    assert got.executed == set(starts) - {0x1019}
    assert got.edges == {(0x1005, 0x1019), (0x1018, 0x1000)}
    assert got.fetches == {0x1013: {0xC8, 0xEA}}
    assert got.accesses == {(0x1010, True): {0x1013}}
    assert got.entries == {0x101B} and got.entry_kinds == {0x101B: "nmi"}


@needs_roms
def test_an_image_oracle_leaves_out_what_ran_from_rom():
    """RAM under the KERNAL runs, then the KERNAL's screen clear at its address."""
    code = {
        0xC000: ["SEI", "LDA #$35", "STA $01", "JSR $E544", "LDA #$37", "STA $01"],
        0xC00C: ["JSR $E544", "JMP $C00F"],
    }
    img = jh.load_bytes(assemble(code), base=0xC000)
    img.place(0xE544, assemble({0xE544: ["LDA $0288", "RTS"], 0xE549: ["TAY"]}))
    img.entry(0xC000, "entry")
    facts = run.observe(img, 3)
    assert facts.fetches[0xE544] == [0xAD] and facts.fetches[0xE549] == [0xA8]
    got = run.image_oracle(img, facts)
    assert {a for a in got.executed if a >= 0xE000} == {0xE544, 0xE547}
    assert {a for a in got.executed if a < 0xE000} == {a for a in facts.starts if a >> 8 == 0xC0}
    assert not got.edges and not got.fetches
