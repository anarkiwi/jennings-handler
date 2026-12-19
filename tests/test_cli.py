import json
import subprocess
import sys

import pytest
from conftest import BASIC, SLOTS, SYS, TABLE, d64, prg, sid, songlengths
from vagrant_moses import roms

from jennings_handler.cli import main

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
    code, _, err = run_main(capsys, "dis", path, "--run", "--frames", "0")
    assert code == 1 and "at least 1" in err
    code, _, err = run_main(capsys, "dis", path, "--run", "--song", "2")
    assert code == 1 and "no song 2" in err
    disk = write("d.d64", d64([("ONE", prg(0x0801, BASIC)), ("TWO", prg(0x1000, b"\x60"))]))
    code, _, err = run_main(capsys, "info", disk)
    assert code == 1 and "pick one with --file" in err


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
