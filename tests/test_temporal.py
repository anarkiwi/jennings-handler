"""Per-cycle memory selections and dynamic definitions."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import run_cli, sid
from jennings import acme
from test_run import needs_roms
from test_sidtrace import interrupt_sid
from vagrant_moses import smc
from vagrant_moses.machine import ACCESS_DTYPE, HISTORY_DTYPE, Machine

from jennings_handler import accessfile, temporal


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
    frame = result["interrupts"][0]
    assert frame["vector"] == (0xFFFA if source == "nmi" else 0xFFFE)
    assert frame["kind"] == ("NMI" if source == "nmi" else "IRQ")
    assert frame["return_pc"] == frame["pc"]
    assert len(frame["stack"]) == 3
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


def test_late_pointer_read(tmp_path):
    machine = Machine()
    history = np.empty(0, HISTORY_DTYPE)
    recorder = temporal.Recorder()
    empty = np.empty(0, smc.WRITE_FIELDS)
    writes = np.zeros(6, smc.WRITE_FIELDS)
    writes["cycle"] = [1, 2, 3, 4, 5, 6]
    writes["addr"] = [0xDD02, 0xDD00, 0xD011, 0xD018, 0xD015, 0x47F8]
    writes["target"] = [5, 5, 1, 1, 1, 0]
    writes["value"] = [3, 2, 16, 0x14, 1, 0x80]
    events = np.zeros(4, ACCESS_DTYPE)
    events["cycle"] = [9, 7, 8, 30000]
    events["addr"] = [0x4400, 0x80, 0x81, 0x6000]
    events["dummy"][0] = True

    def submit(consumer):
        consumer(machine, history, np.empty(0, ACCESS_DTYPE), empty)
        consumer(machine, history, events[:1], writes)
        consumer(machine, history, events[1:], empty)

    submit(recorder)
    trace = recorder.data()
    assert trace.events["addr"].tolist() == [0x80, 0x81, 0x4400, 0x6000]
    assert trace.roles["screen text"].tolist() == [2]
    assert trace.roles["sprite 0 data"].tolist() == [3]
    args = SimpleNamespace(access_log=True, save=tmp_path, analysis=SimpleNamespace())
    with accessfile.capture(args, None) as disk:
        submit(disk)
    restored = accessfile.restore(tmp_path, args.analysis.transfer_file)
    np.testing.assert_array_equal(trace.events, restored.events)
    for key, indices in trace.roles.items():
        np.testing.assert_array_equal(restored.roles.get(key, []), indices)


@needs_roms
def test_hosted_origins(write):
    code, _ = acme.assemble("""*=$1000
    lda #7
    sta $1101
    rts
    ldx #1
    inc $1100,x
    lda $1100,x
    beq done
    sta $d400
done rts
""")
    path = write("table.sid", sid(image=code, play=0x1006))
    args = [path, "origin:d400", "--frames", "3"]
    result = _why(*args, "--frame", "2", "--addressed", "--control")
    assert result["store"]["value"] == 9
    code = [n["instruction"] for n in result["definitions"]]
    assert "LDA #$07" in code and "LDX #$01" in code and any(x.startswith("BEQ") for x in code)
    assert code.count("INC $1100,X") == 2
    exact = _why(*args, "--cycle", str(result["store"]["cycle"]))
    assert exact["store"] == result["store"]
    assert "outside" in run_cli("why", *args, "--frame", "5")[2]


@needs_roms
def test_raster_selection(write):
    args = _program(write, " lda $d012\n sta $0400")
    store = _why(*args, "origin:0400")["store"]
    report = _why(*args, "origin:0400", "--frame", str(store["frame"]))
    assert report["definitions"][1]["inputs"][0]["boundary"] == "vic"
    assert "require origin" in run_cli("why", *args, "access:0400", "--cycle", "5")[2]


@needs_roms
def test_patched_operand_chain(write):
    args = _program(
        write,
        """
        lda $d012
        sta first+1
first   lda #0
        sta patched+1
patched  lda #0
        sta $0400
""",
    )
    report = _why(*args, "origin:0400")
    definitions = report["definitions"]
    node = definitions[1]
    for _ in range(2):
        operand = node["inputs"][0]
        assert operand["operand"]["address"] == node["pc"] + 1
        assert operand["operand"]["value"] == report["store"]["value"]
        store = definitions[operand["definition"]]
        assert operand["writer"]["pc"] == store["pc"]
        node = definitions[store["inputs"][0]["definition"]]
    assert node["inputs"][0]["register"]["name"] == "VIC_RASTER"


@pytest.mark.parametrize("kind", ["reu_dma", "host"])
def test_external_operand(kind):
    machine = Machine()
    machine.reset(0x1000)
    machine.ram[0x1000:0x100E] = bytes.fromhex("a9 44 8d 07 10 ea a9 00 8d 00 04 4c 0b 10")
    machine.history_arm(30)
    machine.access_arm(30)
    machine.run(machine.cycle + 25)
    rec = temporal.Recorder()
    writes = np.zeros(1, smc.WRITE_FIELDS)
    events, lost = machine.access_array()
    assert not lost
    writes["cycle"] = events[0]["cycle"] + 1
    writes["value"] = 0x44
    writes["addr"] = 0x1007
    writes["kind"] = smc.WRITERS.index(kind)
    rec(machine, machine.history_array(), events, writes)
    trace = rec.data()
    direct = temporal.explain("origin:1007", trace, 0x1007, "program")
    assert direct["store"]["writer"] == kind and direct["store"]["value"] == 0x44
    report = temporal.origin(trace, 1)[1]
    operand = report["definitions"][1]["inputs"][0]
    assert operand["definition"] is None and operand["boundary"] == kind
    assert operand["writer"]["cycle"] == int(writes["cycle"][0])
    trace.external["value"] = 0x55
    report = temporal.origin(trace, 1)[1]
    assert report["definitions"][1]["inputs"][0]["boundary"] == "unobserved RAM change"


@needs_roms
def test_patched_opcode_chain(write):
    args = _program(
        write,
        """
        lda #$a9
        sta patch
patch   ldx #7
        sta $0400
""",
    )
    result = _why(*args, "origin:0400")
    assert result["store"]["value"] == 7
    graph = result["definitions"]
    (opcode,) = [s for s in graph[1]["inputs"] if s["source"] == ["opcode", 0]]
    assert opcode["writer"]["address"] == graph[1]["pc"]
    assert graph[opcode["definition"]]["pc"] == opcode["writer"]["pc"]


@needs_roms
def test_bank_and_input_evidence(write, tmp_path):
    program = _program(write, " lda #$35\n sta $01\n lda $dc00\n sta $0400")
    folder = str(tmp_path / "saved")
    args = [*program, "--joy", "0:2:fire"]
    live = _why(*args, "origin:0400")
    assert live["bank_change"]["from"] == 7
    assert live["bank_change"]["to"] == 5
    assert live["bank_change"]["writes"][0]["addr"] == 1
    (read,) = live["definitions"][1]["inputs"]
    assert read["scheduled_inputs"][0][1:] == ["joy", 2, 16]
    assert run_cli("dis", *args, "--run", "--access-log", "--save", folder)[0] == 0
    saved = _why(folder, "origin:0400")
    assert (
        saved["definitions"] == live["definitions"] and saved["bank_change"] == live["bank_change"]
    )
