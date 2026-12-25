import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from conftest import (
    BASIC,
    SLOTS,
    SYS,
    TABLE,
    d64,
    prg,
    sid,
    songlengths,
    snapshot_mem,
    vsf,
    vsf_chips,
)
from jennings.acme import Acme
from vagrant_moses import roms

from jennings_handler.cli import Front, main

needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")


def run_main(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_info_of_a_sid(capsys, write):
    code, out, _ = run_main(capsys, "info", write("t.sid", sid(name="Tune")), "--json")
    s = json.loads(out)
    assert code == 0
    assert s["kind"] == "psid" and s["header"]["name"] == "Tune"
    assert s["entries"] == {"$1000": "init", "$1003": "play"}


def test_dis_source_round_trips(capsys, write):
    code, out, _ = run_main(capsys, "dis", write("t.sid", sid()), "--source", "--check")
    assert code == 0
    assert "PLAY\n        jmp L100B\n" in out and "lda D1020,X" in out


def test_run_gives_the_table_as_data(capsys, write):
    path = write("t.sid", sid())
    _, plain, _ = run_main(capsys, "dis", path)
    code, ran, _ = run_main(capsys, "dis", path, "--run", "--frames", "9", "--song", "1")
    assert code == 0
    rows = ["%04X  %02X" % (a, a - TABLE + 0x10) for a in range(TABLE, TABLE + 8)]
    assert all(any(line.startswith(r + " ") for line in ran.splitlines()) for r in rows)
    assert not any(line.startswith(rows[1]) for line in plain.splitlines())


#: Voice blocks of code, each with a counter after its jump that play indexes by the blocks'
#: length, and a pair of low and high bytes pointing at song data.
THREADED = """
* = $1000
        rts
        nop
        nop
play    ldx cnt
        inc c0,x
        ldy cur
        lda lo,y
        sta $fb
        lda hi,y
        sta $fc
        ldy #0
        lda ($fb),y
        sta $d418
        lda cur
        eor #1
        sta cur
        txa
        clc
        adc #c1-c0
        cmp #2*(c1-c0)
        bcc keep
        lda #0
keep    sta cnt
        jmp b0
b0      lda #0
        beq e0
        inc $d020
e0      jmp b1
c0      !byte 0
b1      lda #0
        beq e1
u1      inc $d020
e1      jmp done
c1      !byte 0
done    rts
cnt     !byte 0
cur     !byte 0
lo      !byte <song0, <song1
hi      !byte >song0, >song1
song0   !byte $0f, $ea, $ea, $60
song1   !byte $0a, $ea, $ea, $60
"""


def test_run_lists_code_as_code_and_song_data_as_data(capsys, write):
    """The code between the cells of a table is listed, run or not, and the data its pointers
    name is not disassembled."""
    acme = Acme([("t.a", THREADED)]).run()
    sym = acme.symbols()
    path = write("t.sid", sid(image=acme.image()[1]))
    code, out, err = run_main(capsys, "dis", path, "--run", "--frames", "9")
    assert code == 0 and "play certified" in err
    rows = {line[:4]: line for line in out.splitlines()}
    assert "LDA #$00" in rows["%04X" % sym["b1"]] and "INC" in rows["%04X" % sym["u1"]]
    assert all(".byte" in rows["%04X" % sym[n]] for n in ("c0", "c1", "song0", "song1"))


def test_xref_and_find_over_a_disk_file(capsys, write):
    path = write("d.d64", d64([("ONE", prg(0x0801, BASIC)), ("TWO", prg(0x1000, b"\x60"))]))
    code, out, _ = run_main(capsys, "xref", path, "--file", "ONE", "--io")
    assert code == 0 and "D020" in out and "%04X" % SYS in out
    code, out, _ = run_main(capsys, "find", path, "EE 20 D0", "--file", "ONE")
    assert (code, out.split()) == (0, ["%04X" % SYS])


def test_entry_on_raw_bytes_runs(capsys, write):
    path = write("r.bin", bytes([0xEE, 0x20, 0xD0, 0x60]))
    code, out, _ = run_main(
        capsys, "xref", path, "--base", "1000", "--entry", "1000", "--run", "--frames", "1"
    )
    assert code == 0 and "D020  1000  rmw" in out and "fact" in out


def test_errors(capsys, write):
    path = write("t.sid", sid())
    code, _, err = run_main(capsys, "dis", path, "--run", "--facts", write("f.json", b"{}"))
    assert code == 1 and "drop --facts" in err
    code, _, err = run_main(capsys, "dis", path, "--run", "--song", "2")
    assert code == 1 and "no song 2" in err
    disk = write("d.d64", d64([("ONE", prg(0x0801, BASIC)), ("TWO", prg(0x1000, b"\x60"))]))
    code, _, err = run_main(capsys, "info", disk)
    assert code == 1 and "pick one with --file" in err


def test_top_level_help_lists_debug_and_the_queries(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    commands = out.partition("{")[2].partition("}")[0].split(",")
    assert set(commands) == set(
        "dis xref find info hex trace debug dap unpack timeline compare describe where who-writes "
        "tracks survey why ask reduce diff digi sidtrace serve disk "
        "tape history-diff display".split()
    )
    assert "\n    where  " in out and "\n    who-writes  " in out and "\n    tracks  " in out


def test_help_lists_both_option_sets(capsys):
    with pytest.raises(SystemExit):
        main(["dis", "--help"])
    out = capsys.readouterr().out
    assert "--run" in out and "--linear" in out and "jennings-handler options" in out


def test_console_script_entry(write):
    got = subprocess.run(
        [sys.executable, "-m", "jennings_handler", "info", write("t.sid", sid())],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "psid" in got.stdout


def test_info_and_dis_show_slots(capsys, write):
    path = write("t.sid", sid(image=SLOTS, init=0x1000, play=0x1003))
    code, out, _ = run_main(capsys, "info", path, "--json")
    assert code == 0
    assert json.loads(out)["entries"] == {"$1000": "init", "$1003": "play", "$1006": "slot"}
    code, out, _ = run_main(capsys, "dis", path, "--source", "--check")
    assert code == 0
    assert "SLOT_1006\n        jmp L100D\n" in out and "L100D\n        nop\n" in out


def table_rows(out, n):
    """Whether each of the table's first ``n`` bytes is a data row of its own in ``out``."""
    lines = out.splitlines()
    rows = ["%04X  %02X  " % (a, a - TABLE + 0x10) for a in range(TABLE, TABLE + n)]
    return all(any(line.startswith(r) for line in lines) for r in rows)


def test_songlengths_certify_a_listed_song_for_its_documented_calls(capsys, write):
    data = sid(songs=2)
    path = write("t.sid", data)
    lengths = write("Songlengths.md5", songlengths((data, ["0:00.100"])))
    run = "dis", path, "--run", "--frames", "9", "--song", "1"
    code, forever, err = run_main(capsys, *run)
    assert code == 0 and "play certified song 1 forever" in err
    assert table_rows(forever, 8)
    code, listed, err = run_main(capsys, *run, "--songlengths", lengths)
    assert code == 0 and "play certified song 1 for 6 calls" in err
    assert table_rows(listed, 6) and not table_rows(listed, 7)


def test_songlengths_leave_unlisted_songs_forever(capsys, write):
    data = sid(songs=2)
    path = write("t.sid", data)
    lengths = write("Songlengths.md5", songlengths((data, ["0:00.100"])))
    code, out, err = run_main(
        capsys, "dis", path, "--run", "--frames", "9", "--songlengths", lengths
    )
    assert code == 0 and "play certified song 1 for 6 calls, song 2 forever" in err
    assert "song 1 ran 6 frames, song 2 ran 9 frames" in err
    assert table_rows(out, 8)
    other = write("Other.md5", songlengths((sid(songs=2, name="Other"), ["0:00.100"])))
    code, _, err = run_main(capsys, "dis", path, "--run", "--frames", "9", "--songlengths", other)
    assert code == 0 and "play certified song 1 forever, song 2 forever" in err


def test_songlengths_errors(capsys, write, monkeypatch):
    path = write("t.sid", sid())
    lengths = write("Songlengths.md5", songlengths((sid(), ["0:01"])))
    code, _, err = run_main(capsys, "dis", path, "--songlengths", lengths)
    assert code == 1 and "--songlengths needs --run" in err
    missing = path + ".md5"
    code, _, err = run_main(capsys, "dis", path, "--run", "--songlengths", missing)
    assert code == 1 and "--songlengths:" in err and missing in err
    monkeypatch.setitem(sys.modules, "pysidtracker.songlength", None)
    code, _, err = run_main(capsys, "dis", path, "--run", "--songlengths", lengths)
    assert code == 1 and "jennings-handler[sid]" in err


def test_songlengths_pass_over_a_program_that_is_not_a_sid(capsys, write):
    path = write("r.bin", bytes([0xEE, 0x20, 0xD0, 0x60]))
    lengths = write("Songlengths.md5", songlengths((sid(), ["0:01"])))
    code, out, _ = run_main(
        capsys,
        "xref",
        path,
        "--base",
        "1000",
        "--entry",
        "1000",
        "--run",
        "--frames",
        "1",
        "--songlengths",
        lengths,
    )
    assert code == 0 and "D020  1000  rmw" in out


#: At $1000: LDA #$E8, STA $1008, JMP $1008; $1008 is BRK until the store makes it INX, then
#: JMP $1009 loops.
SMC = bytes([0xA9, 0xE8, 0x8D, 0x08, 0x10, 0x4C, 0x08, 0x10, 0x00, 0x4C, 0x09, 0x10])
RAW = "--base", "1000", "--entry", "1000", "--run", "--frames", "1"


def row(out, addr):
    return next((line for line in out.splitlines() if line.startswith("%04X " % addr)), "")


@needs_roms
def test_run_lists_the_end_state_and_reports_it(capsys, write):
    path = write("smc.bin", SMC)
    code, out, err = run_main(capsys, "dis", path, *RAW)
    assert code == 0 and "INX" in row(out, 0x1008)
    assert "run ended at $1009, cycle " in err
    code, out, _ = run_main(capsys, "dis", path, "--base", "1000", "--entry", "1000")
    assert code == 0 and "INX" not in row(out, 0x1008)


@needs_roms
def test_stages_list_each_generation(capsys, write):
    code, out, err = run_main(capsys, "dis", write("smc.bin", SMC), *RAW, "--stages")
    assert code == 0 and "run ended at $1009" in err
    stage0, stage1 = out.split("; ==== stage1 (c64) ====")
    assert stage0.startswith("; ==== stage0 (c64) ====")
    assert "INX" not in row(stage0, 0x1008) and "STAGE: INX" in row(stage1, 0x1008)


def test_stages_errors(capsys, write):
    path = write("t.sid", sid())
    code, _, err = run_main(capsys, "dis", path, "--stages")
    assert code == 1 and "--stages needs --run" in err
    code, _, err = run_main(capsys, "dis", path, "--run", "--stages")
    assert code == 1 and "--stages needs a program that is not a .sid" in err
    facts = write("f.json", b"{}")
    code, _, err = run_main(capsys, "dis", path, "--run", "--stages", "--facts", facts)
    assert code == 1 and "drop --facts" in err


@needs_roms
def test_where_shows_each_cut_and_what_changed(capsys, write):
    path = write("smc.bin", SMC)
    argv = "where", path, "--base", "1000", "--entry", "1000", "--frames", "1"
    code, out, _ = run_main(capsys, *argv, "E8", "$4C0910")
    first, end, diff = out.splitlines()
    assert code == 0 and first.startswith("cycle=0      cycle ") and first.endswith(": none")
    assert end.startswith("end          cycle ") and "pc $1009: 1 at $1008" in end
    assert diff.split() == ["new", "$1008;", "gone", "none"]
    code, out, _ = run_main(capsys, *argv, "--text", "\xa9\xe8", "--at", "end")
    assert code == 0 and out.rstrip().endswith(": 1 at $1000")
    code, out, _ = run_main(capsys, *argv, "08", "10", "--at", "end", "--max", "1")
    assert code == 0 and out.rstrip().endswith(": 2 at $1003 and 1 more")
    code, out, _ = run_main(capsys, *argv, "4C", "--at", "pc=2000")
    assert code == 0 and out == "pc=2000      not reached\n"


@needs_roms
def test_who_writes_shows_each_bytes_last_writer_and_the_log(capsys, write):
    path = write("smc.bin", SMC)
    argv = "who-writes", path, "--base", "1000", "--entry", "1000", "--frames", "1"
    code, out, _ = run_main(capsys, *argv, "1007:1008", "--log")
    lines = out.splitlines()
    assert code == 0 and lines[0] == "$1007  no write changed it"
    assert lines[1].startswith("$1008  by $1002 (cpu, op $8D) at cycle ")
    assert lines[2].startswith("cycle ") and lines[2].endswith(
        "$1008  $00 -> $E8  by $1002 (cpu, op $8D)"
    )
    code, out, _ = run_main(capsys, *argv, "1008", "--at", "pc=2000")
    assert code == 0 and out == "pc=2000 not reached\n"


@pytest.mark.parametrize(
    "argv, why",
    [
        (("where",), "give a VALUE or --text"),
        (("where", "ABC"), "not hex bytes: 'ABC'"),
        (("where", "ZZ"), "not hex bytes: 'ZZ'"),
        (("where", "01", "--at", "soon"), "not a cut"),
        (("where", "01", "--max", "0"), "--max must be at least 1"),
        (("who-writes", "2000-1000"), "empty range"),
        (("who-writes", "1000", "--limit", "0"), "--limit must be at least 1"),
        (("who-writes", "10000"), "address out of range"),
    ],
)
def test_query_errors(capsys, write, argv, why):
    path = write("smc.bin", SMC)
    name, *rest = argv
    code, _, err = run_main(capsys, name, path, "--base", "1000", "--entry", "1000", *rest)
    assert code == 1 and err.startswith("jennings-handler %s: error: " % name) and why in err


def test_queries_refuse_a_sid(capsys, write):
    code, _, err = run_main(capsys, "who-writes", write("t.sid", sid()), "1000")
    assert code == 1 and "who-writes needs a program that is not a .sid" in err


@needs_roms
def test_run_notes_interrupt_beams_and_reports_a_snapshot_without_chip_state(capsys, write):
    path = write("s.vsf", vsf(snapshot_mem(), 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20)))
    code, out, err = run_main(capsys, "info", path, "--run", "--frames", "2")
    assert code == 0 and "no x64sc chip state: resumed on a booted C64" in err
    assert "entry     $FF48  irq  ; line " in out and "$FF48" not in err
    path = write("c.vsf", vsf_chips(snapshot_mem(), 0xC000, 0x37, (0x5A, 0, 0, 0xF6, 0x20)))
    code, out, err = run_main(capsys, "info", path, "--run", "--frames", "2")
    assert code == 0 and "chip state" not in err and "$FF48" not in out


def test_run_copies_report_what_the_run_dropped(capsys):
    facts = SimpleNamespace(copies=[[0x0400, 0x0866, 9, False]], copies_dropped=0)
    front = Front()
    assert not front.copies(None, None)
    front.run.facts = facts
    assert [(c.src, c.dst, c.n) for c in front.copies(None, None)] == [(0x0866, 0x0400, 9)]
    assert not capsys.readouterr().err
    facts.copies_dropped = 3
    assert len(front.copies(None, None)) == 1
    assert capsys.readouterr().err == "the run dropped 3 copies\n"
