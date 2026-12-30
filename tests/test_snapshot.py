import json
import pickle
from types import SimpleNamespace

from conftest import BASIC, PLAYER, prg, sid
from test_cli import run_main

from jennings_handler import records, snapshot


def test_save_diff_restore(write, capsys, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    variant = PLAYER[:21] + b"\x04" + PLAYER[22:]
    for directory, program in ((a, PLAYER), (b, variant)):
        path = write(directory.name + ".sid", sid(image=program))
        status, out, err = run_main(
            capsys, "dis", path, "--run", "--save", str(directory), "--frames", "9"
        )
        assert status == 0, err
        versions = json.loads((directory / "stamp.json").read_text())["versions"]
        assert {
            "deity-informant-memory",
            "deity-informant-evidence",
            "deity-informant-6502",
            "deity-informant-analysis",
        } <= versions.keys()
        assert (directory / "listing.s").read_text() == out
        assert json.loads((directory / "because.json").read_text())["4131"]["object"][0] == 4128
    assert run_main(capsys, "why", str(a), "1023", "--expect", "song")[0] == 0
    assert run_main(capsys, "diff", str(a), str(a))[0] == 0
    args = "diff", str(a), str(b)
    status, out, _ = run_main(capsys, *args)
    assert status == 1 and out.startswith("first facts")
    assert "load $100D of $1024-$1027 removed" in out and "$1020-$1023" in out
    assert json.loads(run_main(capsys, *args, "--json")[1])["elements"]["access"]["removed"]
    for p in a.glob("*.pkl"):
        p.unlink()
    assert run_main(capsys, *args)[1] == out
    assert run_main(capsys, "diff", str(a), str(tmp_path))[0] == 2


def test_program_snapshot(write, capsys, tmp_path):
    path = write("t.prg", prg(0x801, BASIC))
    directory = str(tmp_path / "prg")
    status, _, err = run_main(capsys, "info", path, "--run", "--frames", "2", "--save", directory)
    assert status == 0, err
    status, out, err = run_main(capsys, "why", directory, "d020")
    assert status == 0 and "$080D" in out, err


def test_a_snapshot_keeps_synths_side_records(write, capsys, tmp_path):
    body = PLAYER[:11] + bytes.fromhex("a5fb c909 f001 ea") + PLAYER[11:29]
    image = body.replace(bytes.fromhex("bd2010"), bytes.fromhex("bd3010")).ljust(48, b"\0")
    path = write("guard.sid", sid(image=image + PLAYER[32:]))
    directory = str(tmp_path / "guard")
    status, _, err = run_main(
        capsys, "dis", path, "--run", "--synth", "--frames", "2", "--save", directory
    )
    assert status == 0, err
    status, out, err = run_main(capsys, "why", directory, "side:100F-1012")
    assert status == 0, err
    assert "decided by the branch BEQ at $100F" in out
    assert run_main(capsys, "diff", directory, directory)[1] == "equal\n"


def test_program_rows(write, capsys, tmp_path):
    """An indexed read visits four bytes and leaves the fifth untouched."""
    body = bytes.fromhex("a2 03 bd 18 08 ca 10 fa 4c 15 08 01 02 03 04 05")
    path = write("indexed.prg", prg(0x801, BASIC[:12] + body))
    for options in ((), ("--stages",)):
        directory = str(tmp_path / ("staged" if options else "end"))
        status, out, err = run_main(
            capsys, "dis", path, "--run", "--frames", "1", "--save", directory, *options
        )
        assert status == 0, err
        assert "observed data" in out, out
        status, out, err = run_main(capsys, "why", directory, "0819")
        assert status == 0, err
        assert ("stage0 " if options else "") + "observed data $0818-$081B" in out
    status, out, err = run_main(capsys, "why", path, "0819", "--frames", "1")
    assert status == 0, err
    assert "observed data $0818-$081B" in out


def test_html_preserves_text_snapshot(write, capsys, tmp_path):
    path = write("t.prg", prg(0x801, BASIC))
    directory = tmp_path / "saved"
    status, page, err = run_main(
        capsys, "dis", path, "--run", "--frames", "2", "--save", str(directory), "--html"
    )
    assert status == 0, err
    assert 'class="run"' in page and "observed rmw" in page
    listing = (directory / "listing.s").read_text()
    assert "080D" in listing and "<article" not in listing


def test_restore_types_a_run_saved_as_a_namespace(tmp_path):
    song = SimpleNamespace(startup=None, handlers={}, sites={}, cycles=5)
    saved = {
        "program": SimpleNamespace(observed=None, frames=3, writers=None, stage_rows=[()]),
        "interrupt": SimpleNamespace(observed=None, interrupts={2: song}, scope="song 2"),
    }
    restored = {}
    for name, data in saved.items():
        (tmp_path / name).mkdir()
        with (tmp_path / name / "run.pkl").open("wb") as stream:
            pickle.dump((None, data), stream)
        restored[name] = snapshot.restore(tmp_path / name)[1]
    program, interrupt = restored["program"], restored["interrupt"]
    assert isinstance(program, records.ProgramRun) and program.scope == "observed 3 frames"
    assert program.stage_rows == [()] and program.initial is None and program.transfers is None
    assert isinstance(interrupt, records.InterruptRun) and interrupt.scope == "song 2"
    assert interrupt.interrupts[2] == records.InterruptSong(None, {}, {}, 5)
