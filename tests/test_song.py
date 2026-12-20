"""Native init and port-selected play through the public commands."""

from conftest import run_cli, sid
from jennings_handler import ask, proof, reduce, sid_image, run, snapshot


def test_raster_init(tmp_path, write):
    body = bytes.fromhex("85fb a9fc cd12d0 d0fb ad1bd4 85fc 60 a5fb 8d00d4 60")
    raw = sid(image=body, play=0x100F, songs=2)
    path = write("raster.sid", raw)
    states, play = proof.starts(sid_image(raw), [2, 1])
    assert play == 0x100F
    assert [s.memory[0xFB] for s in states] == [0, 1]
    for state in states:
        assert {0xFB, 0xFC} <= set(state.stored)
        assert (0xD012, 0xFC, False) in state.io
        assert (0xD41B, state.memory[0xFC], False) in state.io
    status, out, err = run_cli("why", path, "pc:100F", "--frames", "2")
    assert status == 0 and "executed $100F" in out, err
    assert ask.main([path, "fact:load:100F:FB"], "ask") == 0
    dest = str(tmp_path / "raster")
    status, _, err = run_cli("dis", path, "--run", "--synth", "--save", dest, "--frames", "2")
    assert status == 0, err
    assert "song state" in run_cli("why", dest, "pc:100F")[1]
    assert (
        reduce.main(
            [path, str(tmp_path / "out.sid"), "--test", "true", "--passes", "trim"], "reduce"
        )
        == 0
    )


def test_port_selected_play(tmp_path, write):
    body = bytes.fromhex("60 a935 8501 ad00a0 aa bd0020 a937 8501 ad00a0 aa bd0021 60")
    raw = sid(image=body, play=0x1001, songs=2)
    path = write("port.sid", raw)
    img = sid_image(raw)
    states, play = proof.starts(img, ())
    assert all(s.memory[1] == img.ports[play] for s in states)
    dest = str(tmp_path / "saved")
    status, _, err = run_cli("dis", path, "--run", "--save", dest, "--frames", "2")
    assert status == 0, err
    _, data = snapshot.restore(dest)
    got = data.got
    assert got.banks[0x1005] == {5} and got.banks[0x1010] == {7}
    assert got.accesses[0x1009, False] == {0x2000 + states[0].memory[0xA000]}
    assert got.accesses[0x1014, False] == {0x2194}
    status, out, err = run_cli("why", dest, "pc:1014")
    assert status == 0 and "song state 1 (banked exact)" in out, err
    assert run_cli("why", dest, "cell:FB")[0] == 2
    assert "banked play" in run_cli("why", dest, "sides")[2]
    assert "banked play" in run_cli("dis", path, "--run", "--synth", "--frames", "1")[2]
    assert ask.main([path, "fact:load:1014:2194", "--calls", "1,2"], "ask") == 0
    assert ask.main([path, "fact:load:1014@synthetic", "--frames", "2"], "ask") == 2
    assert not run.extents(img)
    assert proof.repeat(states, play, 1) == {1: None, 2: None}


def test_under_kernal(write):
    raw = sid(load=0xE000, init=0xE000, play=0xE001, image=bytes.fromhex("60 ad05e0 60 5a"))
    img = sid_image(raw)
    states, play = proof.starts(img, ())
    assert states[0].memory[1] & 7 == 5
    got = proof.analyze(img, run.observe(img, 1))
    assert got.got.banks[play] == {5}
    assert play in got.joined.starts and not got.notes
    assert got.lay.kind(0xE005) == "data"
    path = write("kernal.sid", raw)
    assert "banked exact" in run_cli("why", path, "pc:E001", "--frames", "1")[1]
    assert proof.repeat(states, play, 8) == {1: 1}
