"""Cost fields and edits of bounded reductions."""

import json
from types import SimpleNamespace

import pytest
from pypsid import SidFile

from conftest import PLAYER, VARIED, sid
from jennings_handler import reduce
from jennings_handler.reducecost import measure

CAPS = SimpleNamespace(calls=4, max_cycles=100000, mean_cycles=19656)


def test_cost_distinct_and_play_only():
    same = measure(sid(songs=2), CAPS)
    varied = measure(sid(songs=2, image=VARIED), CAPS)
    assert same.cost == (5, 3 + (0x1018 - 0x100B) + 3 + 4, sum(PLAYER), len(PLAYER))
    assert varied.cost[0] == 10
    assert not same.closed
    assert same.used[6:11].all()


def test_banked_measurement():
    body = bytes.fromhex("60 a935 8501 ad00a0 aa bd0020 a937 8501 ad00a0 aa bd0021 60")
    got = measure(sid(play=0x1001, image=body), CAPS)
    assert got.closed and got.cost[0] == 2
    key = (0x1014 << 17) | 0x2194
    assert key in got.loads
    logs = list(got.logs(CAPS.max_cycles))
    assert len(logs) == 2
    assert logs[0][-1] == key
    with pytest.raises(ValueError, match="mean cycle"):
        measure(
            sid(play=0x1001, image=body), SimpleNamespace(calls=2, max_cycles=10000, mean_cycles=1)
        )


def _reduce(write, tmp_path, body, *options):
    raw = sid(play=0x1001, image=body)
    path = write("test.sid", raw)
    dest = tmp_path / "small.sid"
    assert reduce.main([path, str(dest), "--test", "true", *options], "reduce") == 0
    report = json.loads(dest.with_suffix(".json").read_text())
    assert reduce.replay(raw, report) == dest.read_bytes()
    return SidFile.parse(dest.read_bytes()).image


def test_voices(write, tmp_path):
    body = bytes.fromhex("60 a206 bd1010 ca ca 10f9 60").ljust(16, b"\0") + bytes.fromhex(
        "04 ff 03 ff 02 ff 01"
    )
    got = _reduce(write, tmp_path, body, "--voices", "4", "--passes", "voices")
    assert got[16:] == bytes.fromhex("01 ff 01 ff 01 ff 01")


@pytest.mark.parametrize("load", ["a908", "ad1010"])
def test_reload(write, tmp_path, load):
    body = bytes.fromhex("60 " + load + " 85fb c6fb 60").ljust(16, b"\0") + b"\x08"
    got = _reduce(write, tmp_path, body, "--passes", "counters")
    assert got[2 if load == "a908" else 16] == 1


def test_slice(write, tmp_path):
    body = bytes.fromhex("60 200510 60 a903 85fb 60")
    got = _reduce(write, tmp_path, body, "--passes", "slice")
    assert got[1:4] == b"\xea" * 3
    assert got[4:] == body[4:]


@pytest.mark.parametrize(("table", "first"), [("04 04 04 01", "01"), ("08 08 01 09", "01 09")])
def test_end_markers(write, tmp_path, table, first):
    body = bytes.fromhex("60 a203 bd1010 ca 10fa 60").ljust(16, b"\0") + bytes.fromhex(table)
    got = _reduce(write, tmp_path, body, "--passes", "sequences")
    assert got[16:].startswith(bytes.fromhex(first))


def test_bisect():
    got = []

    def patch(edit):
        got.append(edit[0])
        return got[-1] >= 5

    reduce.Search.bisect(SimpleNamespace(patch=patch), 1, 8, int)
    assert got == [1, 4, 6, 5]


def test_open_proposals(write, tmp_path):
    raw = sid(image=PLAYER + b"\x80")
    initial = measure(raw, CAPS)
    edited = raw[:-1] + b"\x40"
    proposed = measure(edited, CAPS, explore=initial.boot)
    assert proposed.cost == measure(edited, CAPS).cost
    assert proposed.boot.memories == measure(edited, CAPS).boot.memories
    src = write("open.sid", raw)
    dest = tmp_path / "result.sid"
    assert reduce.main([src, str(dest), "--calls", "4", "--test", "true"], "reduce") == 0
    report = json.loads(dest.with_suffix(".json").read_text())
    assert report["after"] == [0, *measure(dest.read_bytes(), CAPS).cost]
    assert report["after"] < report["before"]
    assert reduce.replay(raw, report) == dest.read_bytes()


def test_mean_over_complete_interval():
    # Increment the counter on every call and run a delay loop while it is below 65.
    body = bytes.fromhex("a900 85fb 60 e6fb a5fb c941 b005 a2c8 ca d0fd 60")
    raw = sid(play=0x1005, image=body)
    cap = SimpleNamespace(calls=64, max_cycles=2000, mean_cycles=650)
    with pytest.raises(ValueError, match="mean cycle"):
        measure(raw, cap)
    cap.calls = 128
    assert measure(raw, cap).cost[0] == 129
