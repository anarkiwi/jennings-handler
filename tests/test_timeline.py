"""Persistent timeline selection over instruction and transfer evidence."""

import json
import pickle
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import run_cli
from test_run import needs_roms
from test_scanout import _scene as scene
from test_temporal import _program
from vagrant_moses import raster, smc, video
from vagrant_moses.machine import ACCESS_DTYPE, HISTORY_DTYPE

from jennings_handler import timeline


def _record(folder, data):
    with (folder / "run.pkl").open("wb") as stream:
        pickle.dump((None, data), stream)


@pytest.fixture(name="saved")
def _saved(tmp_path, monkeypatch):
    monkeypatch.setattr(timeline, "_BATCH", 1)
    history = np.array(
        [
            (0, 0x1234, 7, [0xEE, 0, 4]),
            (8, 0x1234, 7, [0xEE, 0, 4]),
            (16, 0x1234, 7, [0x8D, 32, 208]),
        ],
        HISTORY_DTYPE,
    )
    events = np.array(
        [
            (3, 0, 0x1234, 0xEE, 0x400, 7, 4, 0, False, False),
            (4, 0, 0x1234, 0xEE, 0x400, 7, 4, 0, True, True),
            (5, 0, 0x1234, 0xEE, 0x400, 7, 5, 0, True, False),
            (13, 8, 0x1234, 0xEE, 0x400, 7, 6, 0, True, False),
            (19, 16, 0x1234, 0x8D, 0xD020, 7, 6, 1, True, False),
        ],
        ACCESS_DTYPE,
    )
    trace = SimpleNamespace(
        events=events,
        calls=[],
        history=history,
        changed=np.array([5, 13]),
        zero=0,
        roles={"screen text": np.array([0, 1, 2, 3])},
        timing=SimpleNamespace(cycles_per_frame=16, cycles_per_line=4),
    )
    _record(tmp_path, SimpleNamespace(transfers=trace))
    return str(tmp_path)


def test_queries(saved, capsys, monkeypatch):
    def rows(*args):
        assert timeline.main([saved, *args, "--json"], "timeline") == 0
        return json.loads(capsys.readouterr().out)

    read, dummy, store, other = rows("--address", "400")
    assert read["roles"] == ["screen text"] and not read["write"]
    assert dummy["dummy"] and "origin" not in dummy
    assert store["origin"] == ["origin:0400", "--cycle", "5"]
    assert [store, other] == rows("--changed", "0400:05ff")
    monkeypatch.setattr(timeline.snapshot, "restore", lambda _: pytest.fail("reloaded"))
    assert rows("--frames", "0:0", "--writes", "--nth", "2") == [store]
    assert rows("--pc", "1234", "--reads", "--first") == [read]
    assert rows("--mapping", "7", "--cycles", "6:14", "--generation", "1") == [other]
    assert not rows("--address", "400", "--device", "vic")
    (last,) = rows("--last")
    assert last["bytes"] == "8d20d0" and last["generation"] == 2
    assert timeline.main([saved, "--device", "vic"], "timeline") == 0
    assert "$D020=$06" in capsys.readouterr().out


def test_stale(saved, tmp_path, capsys):
    _, data = timeline.snapshot.restore(saved)
    del data.transfers.changed
    _record(tmp_path, data)
    assert timeline.main([saved, "--changed", "400"], "timeline") == 2
    assert "recapture" in capsys.readouterr().err
    _record(tmp_path, SimpleNamespace())
    assert timeline.main([saved], "timeline") == 2
    assert "lacks --access-log" in capsys.readouterr().err


@needs_roms
def test_store_link(write, tmp_path):
    path = str(tmp_path / "saved")
    program = _program(write, " lda #1\n sta $4000\n lda #2\n sta $4000\n sta $4000")
    code, _, err = run_cli("dis", *program, "--run", "--access-log", "--save", path)
    assert code == 0, err
    status, out, err = run_cli("timeline", path, "--changed", "4000", "--last", "--json")
    assert status == 0, err
    (row,) = json.loads(out)
    assert row["bytes"] == "8d0040" and row["pc"] == 0x1008
    status, out, err = run_cli("why", path, *row["origin"], "--json")
    assert status == 0, err
    assert json.loads(out)["store"]["cycle"] == row["cycle"]
    output = tmp_path / "linked.html"
    status, _, err = run_cli(
        "timeline",
        path,
        "--kind",
        "all",
        "--origin",
        str(row["cycle"]),
        "--pixel",
        "0,0",
        "--against",
        path,
        "--last",
        "--html",
        str(output),
    )
    assert status == 0, err
    text = output.read_text(encoding="utf8")
    context = json.loads(text.split('id="context">')[1].split("</script>")[0])
    assert context["origins"][0]["store"]["pc"] == 0x1008
    assert context["pixels"][0]["frame"] >= 0
    assert context["zero"][0] == context["zero"][1]
    assert context["screen"]["frame"] == context["pixels"][0]["frame"]
    assert int(context["screen"]["pixels"][:2], 16) == context["pixels"][0]["colour"]
    assert len(json.loads(text.split('id="other">')[1].split("</script>")[0])) == 1
    _, saved = timeline.snapshot.restore(path)
    assert isinstance(saved.transfers.events, np.memmap)
    (tmp_path / "saved" / "access.bin").write_bytes(b"truncated")
    assert "incomplete access log" in run_cli("timeline", path)[2]


def test_workspace(saved, tmp_path):
    output = tmp_path / "timeline.html"
    assert timeline.main([saved, "--writes", "--html", str(output)], "timeline") == 0
    raw = output.read_text(encoding="utf8").split('id="data">')[1].split("</script>")[0]
    rows = json.loads(raw)
    assert [r["cycle"] for r in rows] == [4, 5, 13, 19]
    assert rows[-1]["origin"] == ["origin:d020", "--cycle", "19"]


@needs_roms
def test_drive_and_host_fetches(write, tmp_path):
    folder = str(tmp_path / "withdrive")
    program = _program(write, " lda #3\n sta $4000")
    code, _, err = run_cli(
        "dis", *program, "--drive", "8:1541", "--run", "--access-log", "--save", folder
    )
    assert code == 0, err
    for unit in (0, 8):
        code, out, err = run_cli(
            "timeline", folder, "--kind", "fetch", "--unit", str(unit), "--last", "--json"
        )
        assert code == 0, err
        (row,) = json.loads(out)
        assert row["unit"] == unit and row["instruction"]
        assert (row["cycle"] == row["local"]) == (unit == 0)


def test_simultaneous_dma_and_fetch(saved, capsys):

    _, data = timeline.snapshot.restore(saved)
    data.transfers.external = np.array(
        [(8, 0x400, 0, 9, 5, 0, smc.WRITERS.index("reu_dma"), 0)], smc.WRITE_FIELDS
    )
    _record(timeline.Path(saved), data)
    assert timeline.main([saved, "--kind", "all", "--cycles", "8", "--json"], "timeline") == 0
    dma, fetch = json.loads(capsys.readouterr().out)
    assert dma["kind"] == "dma" and dma["changed"] and "origin" not in dma
    assert fetch["instruction"] == "INC $0400" and fetch["generation"] == 1


def test_screen_sources():
    machine, _, labels = scene(False)
    trace = raster.capture(machine)
    frame = video.render(trace)
    evidence = SimpleNamespace(
        last=None, partial=trace, start=trace.start, end=trace.start + trace.timing.cycles_per_frame
    )
    context = timeline.screen(evidence)
    pixels = bytes.fromhex(context["pixels"])
    for x, y, site in ((16, 10, "first"), (56, 100, "second")):
        pixel = frame.pixel(x, y)
        offset = 320 * y + x
        assert pixels[offset] == pixel["colour"]
        for role, source in pixel["sources"].items():
            runs = context["sources"][role]
            row = next(r for r in reversed(runs) if r[0] <= offset)
            assert row[1:4] == [source["device"], source["address"], source["value"]]
            if role == "pointer":
                assert row[4:] == [source["writer"]["cycle"], "cpu", labels[site]]
    evidence.end = trace.start
    hidden = timeline.screen(evidence)
    assert not hidden["sources"] and bytes.fromhex(hidden["pixels"]) == bytes([255]) * 64000


def test_workspace_clocks_and_sound(saved, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    _, data = timeline.snapshot.restore(saved)
    data.transfers.zero = 8
    _record(other, data)
    output = tmp_path / "both.html"
    assert timeline.main([saved, "--against", str(other), "--html", str(output)], "timeline") == 0
    raw = output.read_text(encoding="utf8")
    context = json.loads(raw.split('id="context">')[1].split("</script>")[0])
    assert context["zero"] == [0, 8] and context["screen"] is None
    assert context["sid"]["0"] == "SID_V_FREQ_LO"
    _record(other, SimpleNamespace())
    assert (
        timeline.main(
            [saved, "--against", str(other), "--html", str(tmp_path / "missing.html")], "timeline"
        )
        == 2
    )
