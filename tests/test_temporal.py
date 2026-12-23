"""Per-cycle memory selections and dynamic definitions."""

import json

import numpy as np
import pytest
from conftest import run_cli, sid
from jennings import acme
from test_run import needs_roms
from test_sidtrace import interrupt_sid
from vagrant_moses import smc
from vagrant_moses.machine import ACCESS_DTYPE, HISTORY_DTYPE, Machine

from jennings_handler import temporal


def _program(write, body):
    code, _ = acme.assemble("* = $1000\n sei\n" + body + "\nstop jmp stop\n")
    return [write("test.prg", b"\x00\x10" + code), "--entry", "1000", "--frames", "2"]


def _why(*args):
    status, out, err = run_cli("why", *args, "--json")
    assert status == 0, err
    return json.loads(out)


@needs_roms
def test_layout_switch(write, tmp_path):
    args = _program(
        write,
        """
    lda #3
    sta $dd02
    lda #2
    sta $dd00
    lda #$1b
    sta $d011
    lda #$14
    sta $d018
    sta $4400
    lda #$20
    sta $d018
    lda $4400
    lda #$3b
    sta $d011
    sta $4400
    sta $d800
    lda #$34
    sta $01
    sta $d800
""",
    )
    report = _why(*args, "access:4400")
    rows = report["accesses"]
    assert [e["roles"] for e in rows] == [["screen text"], ["character set"], ["bitmap"]]
    assert [e["write"] for e in rows] == [True, False, True]
    assert rows[1]["value"] == 0x14
    assert all(e["cycle"] == e["start"] + 3 for e in rows)
    colour, ram = _why(*args, "access:d800")["accesses"]
    assert colour["roles"] == ["colour"] and colour["chip"] == "colour"
    assert ram["chip"] == "ram" and not ram["roles"] and colour["mapping"] != ram["mapping"]
    saved = str(tmp_path / "saved")
    status, _, err = run_cli("dis", *args, "--run", "--access-log", "--save", saved)
    assert status == 0, err
    assert _why(saved, "access:4400") == report
    assert _why(saved, "origin:4400") == _why(*args, "origin:4400")
    assert "no observed CPU store" in run_cli("why", saved, "origin:5678")[2]


@needs_roms
def test_value_chain(write):
    args = _program(
        write,
        """
    lda #7
    pha
    lda #4
    pla
    clc
    adc #2
    tax
    stx $d020
""",
    )
    report = _why(*args, "origin:d020")
    assert report["store"]["value"] == 9
    nodes = report["definitions"]
    assert {n["instruction"] for n in nodes} == {
        "LDA #$07",
        "PHA",
        "PLA",
        "CLC",
        "ADC #$02",
        "TAX",
        "STX $D020",
    }
    assert nodes[0]["inputs"] == [{"source": "X", "definition": 1}]
    assert "needs --save" in run_cli("dis", *args, "--run", "--access-log")[2]


@needs_roms
def test_sid_store(write):
    path = write("player.sid", sid())
    result = _why(path, "origin:d400", "--frames", "8")
    assert result["store"]["value"] == 23
    load = result["definitions"][1]
    assert load["instruction"] == "LDA $1020,X"
    assert load["inputs"][0]["read"]["addr"] == 0x1027


@pytest.mark.parametrize("dialect", ["64tass", "ca65", "kickass"])
def test_source(write, dialect):
    args = _program(write, " lda #1\n sta $d020")
    code, out, err = run_cli("dis", *args[:-2], "--source", "--dialect", dialect)
    assert not code, err
    assert "sta" in out.lower() and "d020" in out.lower()


@pytest.mark.parametrize("source", ["cia_irq", "nmi", "video_irq"])
@needs_roms
def test_irq_store(write, source):
    path = write("irq.sid", interrupt_sid(source))
    result = _why(path, "origin:d400", "--frames", "3")
    assert result["store"]["value"] == 3
    assert result["store"]["pc"] == 0x1039
    assert result["definitions"][1]["inputs"][0]["read"]["addr"] == 0x1100


@needs_roms
def test_dummy_store(write):
    args = _program(write, " inc $d020")
    report = _why(*args, "access:d020")
    read, dummy, store = report["accesses"]
    assert not read["write"] and dummy["dummy"] and store["write"]
    assert dummy["cycle"] + 1 == store["cycle"]
    origin = _why(*args, "origin:d020")
    assert origin["store"] == store
    assert origin["definitions"][0]["inputs"][0]["read"] == read


def test_late_pointer_read():
    machine = Machine()
    history = np.empty(0, HISTORY_DTYPE)
    recorder = temporal.Recorder()
    empty = np.empty(0, smc.WRITE_FIELDS)
    recorder(machine, history, np.empty(0, ACCESS_DTYPE), empty)
    writes = np.zeros(6, smc.WRITE_FIELDS)
    writes["cycle"] = [1, 2, 3, 4, 5, 6]
    writes["addr"] = [0xDD02, 0xDD00, 0xD011, 0xD018, 0xD015, 0x47F8]
    writes["target"] = [5, 5, 1, 1, 1, 0]
    writes["value"] = [3, 2, 16, 0x14, 1, 0x80]
    events = np.zeros(4, ACCESS_DTYPE)
    events["cycle"] = [9, 7, 8, 30000]
    events["addr"] = [0x4400, 0x80, 0x81, 0x6000]
    events["dummy"][0] = True
    recorder(machine, history, events[:1], writes)
    recorder(machine, history, events[1:], empty)
    trace = recorder.data()
    assert trace.events["addr"].tolist() == [0x80, 0x81, 0x4400, 0x6000]
    assert trace.roles["screen text"].tolist() == [2]
    assert trace.roles["sprite 0 data"].tolist() == [3]
