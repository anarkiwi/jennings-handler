"""RBT1 exports from a fork and comparisons with interleaved read traffic."""

import argparse

import numpy as np
import pytest
from nuvie.reu import Nuvie
from conftest import run_cli
from test_session import stub
from vice_driver.bustrace import Trace, write_trace, ACCESS
from vagrant_moses import memmap, tape

from jennings_handler import debug, inputs


def test_fork(tmp_path):
    session = stub()
    path = tmp_path / "game.bus"
    cycle = session.cycle
    debug.Debugger(session).run(f"bus {path} 1")
    assert session.cycle == cycle
    trace = Trace(path)
    assert trace.hz == memmap.PAL.clock_hz
    rows = next(trace.writes())
    stores = rows[rows["addr"] == 0x0400]
    assert stores[0]["pc"] == 0x1003 and stores[:3]["value"].tolist() == [1, 2, 3]
    assert np.all(np.diff(stores["cycle"]) > 0)


def test_bus_diff(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    writes = np.array([(10, 0x400, 1, 1, 0x1003), (11, 0x401, 2, 1, 0x1203)], dtype=ACCESS)
    write_trace(a, 0, [writes])
    other = np.zeros(65537, dtype=ACCESS)
    other[0] = writes[0]
    other["cycle"][:] = 10
    other[-1] = writes[1]
    other[-1]["cycle"] = 12
    write_trace(b, 0, [other])
    args = ("history-diff", "--bus", str(a), str(b))
    assert run_cli(*args)[0] == 0
    assert "write 1:" in run_cli(*args, "--clock")[1]
    b.unlink()
    write_trace(b, 0, [writes[:1]])
    assert "right ended first" in run_cli(*args)[1]


def test_command_chord():
    assert inputs.chord("20:2:SHIFT+A") == [
        (20, "key", 1, 7, True),
        (20, "key", 1, 2, True),
        (22, "key", 1, 7, False),
        (22, "key", 1, 2, False),
    ]
    with pytest.raises(argparse.ArgumentTypeError):
        inputs.chord("1:2:NotAKey")


def test_turbo(tmp_path):
    sync = b"\x02" * 10 + bytes(range(9, 0, -1))
    raw = (
        sync + bytes.fromhex("02 00 10 02 10 00") + b"MUSIC".ljust(16) + sync + b"\x00\xea\x60\x8a"
    )
    image = tmp_path / "turbo.tap"
    image.write_bytes(
        tape.write_tap(np.where(np.unpackbits(np.frombuffer(raw, np.uint8)), 320, 200))
    )
    code, out, err = run_cli("tape", "analyse", str(image))
    assert code == 0 and "Turbo Tape 250" in out, (out, err)


def test_screen_wait(capsys):
    d = debug.Debugger(stub(), frames=1)
    d.run("screen info")
    d.run("wait ram(0x0400)==1")
    assert d.s.peek(0x400) == 1
    assert "charset" in capsys.readouterr().out
    d.run("screen hex")
    d.run("screen")
    with pytest.raises(debug.CommandError):
        d.run("wait screen IMPOSSIBLE STRING")


def test_dma_log(tmp_path):
    program = tmp_path / "reu.prg"
    program.write_bytes(
        bytes.fromhex("00 10 a9 00 8d 08 df 8d 06 df a9 01 8d 07 df a9 91 8d 01 df 4c 12 10")
    )
    image = tmp_path / "input.reu"
    image.write_bytes(b"\xab" + bytes(131071))
    code, out, err = run_cli(
        "debug", str(program), "--stub", "--entry", "1000", "--reu", str(image), "--do", "reu dma 1"
    )
    assert code == 0 and "REU $000000 byte $AB" in out, (out, err)


def test_nuvie(tmp_path):
    program = tmp_path / "loop.prg"
    program.write_bytes(bytes.fromhex("00 10 4c 00 10"))
    path = tmp_path / "movie.reu"
    Nuvie().write(path)
    code, out, err = run_cli(
        "debug", str(program), "--stub", "--entry", "1000", "--reu", str(path), "--do", "reu"
    )
    assert code == 0 and "NUVIE 0 frames, music False" in out, (out, err)
