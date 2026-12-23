"""Timed sampling, trace and audio export over native SID playback."""

import csv
from io import BytesIO
import json
import os
from pathlib import Path
import wave
from xml.etree import ElementTree

import pytest
from pysidtracker.oracle import read_sidtrace
import zstandard

from conftest import run_cli, sid
from jennings_handler import digistream, digi_refs


def test_multisid_export(write, tmp_path):
    path = write(
        "two.sid",
        sid(
            flags=0x64,
            version=3,
            second_sid=0x42,
            play=0x1001,
            image=bytes.fromhex("60 a9 1a 8d 02 d4 8d 02 d4 8d 02 d4 8d 20 d4 60"),
        ),
    )
    writes, trace, audio = (tmp_path / f"out.{ext}" for ext in ("csv", "csv.zst", "wav"))
    args = (
        "digi",
        path,
        "--frames",
        "4",
        "--trace",
        str(trace),
        "--writes",
        str(writes),
        "--wav",
        str(audio),
    )
    status, out, err = run_cli(*args)
    assert status == 0, err
    report = json.loads(out)
    assert report["models"] == ["8580", "6581"]
    pw = next(row for row in report["registers"] if row["address"] == 0xD402)
    assert pw["role"] == "pulse" and pw["peak_per_frame"] == 3
    assert pw["frames_with_repeats"] == 4
    assert pw["common_periods"][0] == [4, 8]
    assert pw["mean_hz"] > 100
    with writes.open(encoding="ascii") as stream:
        rows = list(csv.DictReader(stream))
    cycles = [int(row["cycle"]) for row in rows]
    assert cycles == sorted(cycles)
    assert sum(row["value"] == "26" for row in rows) == 16
    assert [(r.chip, r.reg) for r in read_sidtrace(trace) if r.value == 26] == [(0, 2), (1, 0)]
    with wave.open(str(audio)) as wav:
        assert wav.getnchannels() == 2
        assert wav.getframerate() == 44100
        assert wav.getnframes() > 0
    assert run_cli(*args)[0] == 2


def test_report_only(write):
    path = write("pulse.sid", sid())
    status, out, err = run_cli("digi", path, "--frames", "3")
    assert status == 0, err
    assert json.loads(out)["registers"]
    assert run_cli("digi", path, "--frames", "0")[0] == 2
    assert run_cli("digi", path, "--song", "2")[0] == 2
    assert run_cli("digi", write("bad.sid", b"Bad"))[0] == 2


@pytest.mark.skipif(not os.getenv("HVSC_ROOT"), reason="local HVSC reference")
def test_digi_oracle(tmp_path):
    path = Path(os.environ["HVSC_ROOT"]) / "DEMOS/0-9/3_Oversample.sid"
    reference = path.with_suffix(".1.csv.zst")
    if not reference.exists():
        pytest.skip("needs the sidtrace recording")
    trace = tmp_path / "capture.csv"
    status, out, err = run_cli("digi", str(path), "--frames", "600", "--trace", str(trace))
    assert status == 0, err
    vol = next(r for r in json.loads(out)["registers"] if r["register"] == 24)
    assert vol["writes"] > 600 and vol["role"] == "volume"
    with zstandard.open(reference, "rt") as ref, trace.open(encoding="ascii") as actual:
        expected = csv.reader(ref)
        for row in csv.reader(actual):
            assert row == next(expected)
        assert int(next(expected)[0]) >= json.loads(out)["end"]


def test_codes_keep_state():
    s = digistream.Samples()
    assert list(s.decode([(1, 4, 0x49), (2, 2, 0xFE)])) == [(2, "test-pulse", 1, 254)]
    assert list(s.decode([(3, 3, 0xF1), (4, 24, 0x8E)])) == [
        (3, "test-pulse", 1, 510),
        (4, "volume", None, 14),
    ]
    writes = [(base + reg, v) for base in (0, 7, 14) for reg, v in [(4, 73), (5, 15), (6, 255)]]
    writes.extend([(21, 255), (22, 255), (23, 3), (24, 0x82)])
    assert list(s.decode((i, r, v) for i, (r, v) in enumerate(writes))) == [
        (12, "mahoney-preset", None, 130)
    ]


def test_reference_recovery(write, tmp_path):
    path = Path(write("demo.sid", sid(play=0x1001, image=bytes.fromhex("60 a9 ac 8d 18 d4 60"))))
    out = tmp_path / "player"
    digi_refs.generate(path, out, 4, False)
    assert (out / "disasm.asm").stat().st_size > 0
    assert json.loads((out / "symbols.json").read_text())["4096"] == "init"
    assert "total SID writes" in (out / "siddump.txt").read_text()
    assert "$D418" in "".join(ElementTree.parse(out / "density.svg").getroot().itertext())
    with (out / "samples.csv").open(encoding="ascii") as stream:
        codes = list(csv.DictReader(stream))
    assert [(r["kind"], r["code"]) for r in codes] == [("volume", "15")] + [("volume", "12")] * 4
    assert json.loads((out / "report.json").read_text())["frames"] == 4


def test_reference_cache(tmp_path, monkeypatch):
    player = "galway"
    monkeypatch.delenv("HVSC_ROOT", raising=False)
    monkeypatch.setenv("SIDCACHE", str(tmp_path))
    monkeypatch.setenv("HVSC_MIRROR", "http://example.invalid")
    with pytest.raises(ValueError, match="HTTPS"):
        digi_refs.fetch(player, tmp_path)
    monkeypatch.setenv("HVSC_MIRROR", "https://example.invalid")
    data = sid()
    monkeypatch.setattr(digi_refs, "urlopen", lambda url, timeout: BytesIO(data))
    assert digi_refs.fetch(player, tmp_path).read_bytes() == data
    output = tmp_path / "out"
    assert digi_refs.main(["--output", str(output), "--player", player, "--frames", "2"]) == 0
    assert (output / player / "SOURCE.txt").read_text().strip() == digi_refs.PLAYERS[player]


def test_translation(tmp_path):
    pytest.importorskip("deity_informant")
    tune = digi_refs.SidFile.parse(sid(image=b"\x60", play=0))
    assert digi_refs.translate(tune, {0x1000: "init"}, tmp_path) == 0
    assert "init" in (tmp_path / "decompile.c").read_text()
