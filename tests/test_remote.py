import struct
from unittest.mock import Mock

import pytest
import numpy as np
from vagrant_moses import tape
from conftest import run_cli
from test_serve import Served
from test_session import stub
from vice_driver.history import HISTORY_DTYPE
from vice_driver.binmon import BinMon
from jennings_handler import debug, remote


def test_monitor(tmp_path):
    machine = stub()
    served = Served(lambda ready: machine.serve(port=0, history=64, ready=ready))
    host, port = served.address.result(timeout=10)
    path = tmp_path / "trace.npy"
    try:
        code, out, err = run_cli(
            "debug",
            "--connect",
            f"{host}:{port}",
            "--do",
            f"regs; step; until 1006; mem 400 400; history 3; history 3 {path}",
        )
        assert code == 0, (out, err)
        assert "PC=$1000" in out and "PC=$1006" in out and "\n01\n" in out
        trace = np.load(path, allow_pickle=False)
        assert trace.dtype == HISTORY_DTYPE and trace["pc"].tolist() == [0x1000, 0x1002, 0x1003]
    finally:
        with served.client() as client:
            client.quit()
        served.join()


def test_bad_endpoint():
    assert run_cli("debug", "--connect", "bad", "--do", "regs")[0] == 1


def test_tape(tmp_path):
    image = tmp_path / "music.tap"
    body = b"\x01\x08abc"
    image.write_bytes(tape.write_tap(tape.kernal_tape(body, b"DEMO")))
    folder = tmp_path / "out"
    code, out, err = run_cli("tape", "analyse", str(image))
    assert code == 0 and "DEMO" in out and "waves=" in out, err
    assert run_cli("tape", "extract", str(image), "--out", str(folder))[0] == 0
    assert (folder / "0001.prg").read_bytes() == body
    assert run_cli("tape", "extract", str(image), "--out", str(folder))[0] == 2


def test_reu(tmp_path):
    code = tmp_path / "start.prg"
    code.write_bytes(b"\x00\x10\xea\x60")
    image = tmp_path / "data.reu"
    dest = tmp_path / "saved.reu"
    ram = bytearray(128 << 10)
    ram[65536:65539] = b"\xa9\x42\x60"
    image.write_bytes(ram)
    args = ("debug", str(code), "--entry", "1000", "--stub", "--reu", str(image), "--do")
    status, out, err = run_cli(*args, f"reu; reu mem 1 0 2; reu dis 1 0 2; reu save {dest}")
    assert status == 0 and "a9 42 60" in out and "LDA" in out.upper(), (out, err)
    assert dest.read_bytes() == ram
    assert run_cli(*args, "reu mem 2 0 2")[0] == 1
    image.write_bytes(b"bad")
    assert run_cli(*args, "reu")[0] == 1


def test_diff(tmp_path):
    left, right = tmp_path / "left.npy", tmp_path / "right.npy"
    rows = np.zeros(3, dtype=HISTORY_DTYPE)
    np.save(left, rows)
    rows["clock"] += 42
    np.save(right, rows)
    args = ("history-diff", str(left), str(right))
    assert run_cli(*args)[0] == 0
    assert run_cli(*args, "--clock")[0] == 1
    rows["op"][1, 0] = 0xEA
    np.save(right, rows)
    assert "instruction 1:" in run_cli(*args)[1]
    np.save(right, rows[:1])
    assert "lengths" in run_cli(*args)[1]
    np.save(right, np.arange(2))
    assert run_cli(*args)[0] == 2


def test_capture(tmp_path, capsys):
    client = Mock(spec=BinMon)
    session = remote.Remote(client, 5)
    client.screen_get.return_value = (
        bytes([0, 25, 40, 0])
        + bytes(16)
        + struct.pack("<I", 4048)
        + bytes([1]) * 1000
        + bytes(3048)
    )
    session.run("screen")
    assert "A" * 40 in capsys.readouterr().out
    client.display_get.return_value = struct.pack("<I6HBI", 13, 1, 1, 0, 0, 1, 1, 8, 1) + b"\x00"
    client.palette_get.return_value = b"\x01\x00\x03\xff\x00\x00"
    dest = tmp_path / "frame.png"
    session.run(f"display {dest}")
    assert dest.read_bytes().startswith(b"\x89PNG")
    session.run("tap SHIFT A")
    client.keymatrix_tap.assert_called_once_with([(1, 7), (1, 2)])
    session.run(r"keys 'RUN\r'")
    client.keyboard_feed.assert_called_once_with("RUN\r")
    session.run("save game.vsf")
    client.save_snapshot.assert_called_once_with("game.vsf")
    session.run("load game.vsf")
    client.load_snapshot.assert_called_once_with("game.vsf")
    session.run("cpu 8")
    client.mem_get.return_value = b"\x01"
    session.run("mem 0 0")
    client.mem_get.assert_called_with(0, 0, memspace=1, bank=0)
    for bad in ("step", "mem 1 0", "cpu 7", "tap xyz", "history 9999999"):
        with pytest.raises(debug.CommandError):
            session.run(bad)


def test_freeload(tmp_path):
    image = tmp_path / "demo.tap"
    record = b"@" * 64 + b"Z" + bytes.fromhex("00 20 03 20 a9 41 60 88")
    bits = np.unpackbits(np.frombuffer(record, np.uint8))
    image.write_bytes(tape.write_tap(np.where(bits, 0x41, 0x24) * 8))
    folder = tmp_path / "extracted"
    code, out, err = run_cli("tape", "extract", str(image), "--out", str(folder))
    assert code == 0 and "Freeload" in out, err
    assert (folder / "0001.prg").read_bytes() == bytes.fromhex("00 20 a9 41 60")
