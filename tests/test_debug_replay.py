"""Replay checkpoints across debugger launches."""

import json

import c64prot
import pytest
import test_drive_debug as drive
from asm import assemble
from conftest import d64, run_cli
from test_media import border_tap, session, needs_roms
from test_session import LOOP, stub
from vagrant_moses import smc

from jennings_handler import debug_replay
from jennings_handler.session import Session, SessionError


def test_debug_resume(tmp_path, write):
    path = tmp_path / "replay.json"
    args = [
        "debug",
        write("program.bin", assemble(LOOP)),
        "--base",
        "1000",
        "--entry",
        "1000",
        "--stub",
    ]
    status, out, err = run_cli(*args, "--do", f"step 6; checkpoint {path}")
    assert status == 0, err
    assert "saved cycle" in out
    status, out, err = run_cli(*args, "--resume", str(path), "--do", "regs; back")
    assert status == 0, err
    assert "1200" in out and "1103" in out
    assert "exists" in run_cli(*args, "--do", f"checkpoint {path}")[2]
    assert "checkpoint FILE" in run_cli(*args, "--do", "checkpoint")[2]


def test_corruption(tmp_path):
    path = tmp_path / "record.json"
    s = stub()
    s.step(14)
    debug_replay.save(s, path)
    saved = json.loads(path.read_text(encoding="utf8"))
    for key, replace, error in (
        ("cycle", -1, "cycle"),
        ("initial", "ff", "launch state"),
        ("digest", "00", "diverged"),
    ):
        data = saved | {"stop": saved["stop"] | {key: replace}}
        path.write_text(json.dumps(data), encoding="utf8")
        with pytest.raises(SessionError, match=error):
            debug_replay.resume(stub(), path)
    for malformed in ("{", '{"version": 0}'):
        path.write_text(malformed, encoding="utf8")
        with pytest.raises(SessionError):
            debug_replay.resume(stub(), path)


@drive.needs_roms
@pytest.mark.parametrize("suffix", ["json", "jhs"])
def test_drive_checkpoint(tmp_path, suffix):
    disk = tmp_path / "mw.d64"
    disk.write_bytes(d64([("MW", c64prot.drive_mw()[0])]))
    path = tmp_path / f"drive.{suffix}"
    s, _ = drive.at_code(str(disk))
    debug_replay.edit(s, "x", 7)
    debug_replay.edit(s, drive.MARK, "34")
    s.step()
    debug_replay.save(s, path)
    fresh = drive.session(str(disk))
    debug_replay.resume(fresh, path)
    assert fresh.m.digest() == s.m.digest()
    assert fresh.regs()["x"] == 7 and fresh.peek(drive.MARK) == 0x34


@needs_roms
@pytest.mark.parametrize("suffix", ["json", "jhs"])
def test_tape_controls(tmp_path, suffix):
    tape = border_tap()
    s = session(tape, "t.tap")
    s.step(5)
    s.tape_key("play")
    s.tape_seek(42)
    s.step(30)
    s.tape_key("rewind")
    path = tmp_path / f"tape.{suffix}"
    debug_replay.save(s, path)
    fresh = session(tape, "t.tap")
    debug_replay.resume(fresh, path)
    assert fresh.tape_state() == s.tape_state()
    assert fresh.m.digest() == s.m.digest()


def test_native_checkpoint(tmp_path, monkeypatch):
    paused = stub(interval=8)
    paused.step(20)
    paused.break_at(0x1002, "x==9")
    paused.watch(0x400, cond="value==6")
    path = tmp_path / "paused.jhs"
    debug_replay.save(paused, path)
    fresh = stub()
    with monkeypatch.context() as patch:
        patch.setattr(fresh, "seek", lambda *_: pytest.fail("restoration replayed"))
        debug_replay.resume(fresh, path)
    assert fresh.regs() == paused.regs()
    assert fresh.recent(None) == paused.recent(None)
    assert fresh.breaks[None, 0x1002].cond.text == "x==9"
    assert fresh.watches[0].cond.text == "value==6"
    assert len(fresh.cps.saved) == len(paused.cps.saved) > 1
    for _ in range(5):
        assert fresh.back() == paused.back()
        assert fresh.m.digest() == paused.m.digest()
    path.write_bytes(path.read_bytes()[:200])
    with pytest.raises(SessionError):
        debug_replay.resume(stub(), path)


@pytest.mark.parametrize("suffix", ["json", "jhs"])
def test_resume_needs_a_cloneable_machine(tmp_path, suffix):
    saved = stub()
    saved.step(3)
    path = tmp_path / f"saved.{suffix}"
    debug_replay.save(saved, path)
    m = stub().m
    smc.Recorder(m, bytes(m.ram)).begin()
    with pytest.raises(SessionError, match="cloneable"):
        debug_replay.resume(Session(m), path)
