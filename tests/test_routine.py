"""Observed call sites, branch loops and physical effects."""

import json
from types import SimpleNamespace

import pytest
from conftest import sid, run_cli
from test_run import needs_roms
from test_sidtrace import interrupt_sid
from test_temporal import _why
from jennings import acme
from vagrant_moses.machine import Machine

from jennings_handler import routine, run


def test_direct_calls():
    trace, _ = _run("""
      lda #2
      jsr outer
      jsr outer
done  jmp done
outer tax
loop  jsr inner
      dex
      bne loop
      stx $0400
      rts
inner sta $d020
      rts
""")
    out = routine.explain("routine:100b", trace, 0x100B, "test")
    assert out["origin"] == "observed"
    report = out["routine"]
    assert report["calls"] == report["returns"] == 2
    assert report["callers"] == [{"pc": 0x1002, "count": 1}, {"pc": 0x1005, "count": 1}]
    assert report["callees"] == [{"pc": 0x100C, "entry": 0x1016, "count": 4}]
    assert report["loops"] == [{"header": 0x100C, "latch": 0x1010, "count": 2}]
    assert report["inputs"] == ["A"]
    assert set(report["clobbers"]) == {"X", "N", "Z"}
    assert report["instructions"] == 18
    assert report["cycles"] == 2 * (2 + 2 * (6 + 2) + 3 + 2 + 4 + 6)
    assert report["untimed"] == 0
    assert {"chip": "ram", "write": True, "address": 0x400, "count": 2} in report["effects"]
    assert all(row["chip"] == "ram" for row in report["effects"])
    inner = routine.explain("routine:1016", trace, 0x1016, "test")["routine"]
    assert {"chip": "vic", "write": True, "address": 0xD020, "count": 4} in inner["effects"]
    with pytest.raises(run.RunError, match="no observed routine entry"):
        routine.explain("routine:100c", trace, 0x100C, "test")


@needs_roms
def test_hosted_entries(write):
    path = write("music.sid", sid())
    out = _why(path, "routine:1003", "--frames", "3")
    assert out["is"] == "routine"
    report = out["routine"]
    assert report["calls"] == report["returns"] == 3
    assert not report["loops"]
    assert {"chip": "sid", "address": 0xD400, "count": 3, "write": True} in report["effects"]


@needs_roms
def test_pointer_and_table(write):
    code, _ = acme.assemble("""*=$1000
      rts
      lda #0
      sta $fa
      lda #$20
      sta $fb
      ldy #1
      lda ($fa),y
      sta $3000,y
      rts
""")
    path = write("table.sid", sid(image=code, play=0x1001))
    variables = _why(path, "routine:1001", "--frames", "2")["routine"]["variables"]
    uses = {(v["address"], v["use"]): (v["reads"], v["writes"]) for v in variables}
    assert uses[0xFA, "pointer low"] == (2, 0)
    assert uses[0xFB, "pointer high"] == (2, 0)
    assert uses[0x2001, "indirect target"] == (2, 0)
    assert uses[0x3001, "indexed"] == (0, 2)
    ptr = next(r for r in variables if r["use"] == "pointer high")["evidence"]["read"]
    assert ptr["pointer"] == [0xFA, 0xFB] and ptr["target"] == 0x2001 and ptr["base"] == 0x2000
    indexed = next(r for r in variables if r["use"] == "indexed")["evidence"]["write"]
    assert (indexed["index"], indexed["base"], indexed["offset"]) == ("Y", 0x3000, 1)


def _run(source):
    code, labels = acme.assemble("*=$1000\n" + source)
    m = Machine()
    m.reset(0x1000)
    m.ram[0x1000 : 0x1000 + len(code)] = code
    m.history_arm(400)
    m.access_arm(400)
    m.run(m.cycle + 300)
    events, lost = m.access_array()
    assert not lost
    return SimpleNamespace(history=m.history_array(), events=events, calls=[]), labels


def test_recursive_dispatch_and_tail():
    trace, labels = _run("""
        ldx #3
        jsr trampoline
        sta $400
        ldx #1
        jsr tail
        jmp *
trampoline jmp (vector)
vector !word rec
rec     dex
        beq zero
        jsr rec
zero    lda #1
        rts
tail    jmp rec
""")
    out = routine.describe(trace, "test")
    reports = {r["entry"]: r for r in out["routines"]}
    trampoline = reports[labels["trampoline"]]
    assert trampoline["outputs"] == ["A"]
    assert trampoline["signature"]["outputs"][0]["pc"] == 0x1005
    assert trampoline["inputs"] == ["X"]
    assert reports[labels["rec"]]["depth"] == 3
    assert reports[labels["tail"]]["edges"][0]["kind"] == "tail"
    assert trampoline["edges"][0]["kind"] == "indirect"
    assert trampoline["edges"][0]["to"]["entry"] == labels["rec"]
    assert trampoline["returns"] == 1


def test_variants():
    trace, labels = _run("""
        jsr load
        lda #4
        sta load+1
        jsr load
        lda #$34
        sta $01
        jsr load
        jmp *
load    lda #3
        rts
""")
    pc = labels["load"]
    selected = routine.describe(trace, "test", pc, generation=2)["routines"]
    assert [(r["mapping"], r["bytes"]) for r in selected] == [(7, "a904")]
    item = routine.describe(trace, "test", pc, mapping=4)["routines"][0]
    assert item["generation"] == 3
    assert item["calls"] == 1
    with pytest.raises(run.RunError, match="matching selection"):
        routine.describe(trace, "test", pc, mapping=5)


@needs_roms
def test_describe_cli(write):
    path = write("song.sid", sid())
    status, text, err = run_cli(
        "describe", path, "--frames", "3", "--routine", "1003", "--body", "1", "--json"
    )
    assert not status, err
    report = json.loads(text)
    assert report["routines"][0]["calls"] == 3
    assert {r["address"] for r in report["variables"]} == {0xFB, 0x1020, 0x1021, 0x1022}
    data = _why(path, "variable:fb", "--frames", "3")
    assert data["values"] == [0, 1, 2, 3]
    assert data["variables"][0]["evidence"]["read"]["pc"] == 0x100B
    assert run_cli("why", path, "variable:d400", "--frames", "2")[0] == 2


@needs_roms
def test_interrupt_entry(write):
    path = write("irq.sid", interrupt_sid("cia_irq"))
    status, out, err = run_cli("describe", path, "--frames", "3", "--json")
    assert not status, err
    graph = json.loads(out)
    edge = next(e for e in graph["edges"] if e["kind"] == "interrupt")
    assert edge["to"]["entry"] == 0xFF48
    assert edge["count"] == 3
    assert not edge["inferred"]


def test_semantic_evidence():
    trace, labels = _run("""
        ldx #0
copy    lda source,x
        sta $400,x
        inx
        cpx #4
        bne copy
        lda #$bb
fill    sta $040f,x
        dex
        bne fill
        inc $fd
        lda $d012
        and #7
        sta $d000
        sta $d400
        jmp *
source  !byte 42, 5, 1, 3
""")
    report = routine.describe(trace, "test")["routines"][0]
    patterns = {p["kind"]: p for p in report["patterns"]}
    copy = patterns["copy"]
    assert (copy["source"], copy["destination"], copy["length"]) == (labels["source"], 0x400, 4)
    fill = patterns["fill"]
    assert (fill["destination"], fill["step"], fill["length"], fill["value"]) == (
        0x413,
        -1,
        4,
        0xBB,
    )
    assert patterns["raster"]["register"] == "VIC_RASTER"
    assert patterns["sprite"]["register"] == "VIC_SP0X"
    assert patterns["sid"]["address"] == 0xD400
    assert patterns["counter"]["address"] == 0xFD
    assert patterns["counter"]["step"] == 1
    assert any(
        p["kind"] == "array" and p["base"] == labels["source"] and p["offsets"] == [0, 1, 2, 3]
        for p in report["patterns"]
    )
    loop = next(
        p for p in report["patterns"] if p["kind"] == "loop" and p["header"] == labels["copy"]
    )
    assert loop["count"] == 3 and loop["exits"][0]["count"] == 1
    assert any("AND(" in item["expression"] for item in report["expressions"])


@pytest.mark.parametrize(
    "program,excluded",
    [
        pytest.param(
            """
       ldx #2
loop   lda source,x
       eor #0
       sta $400,x
       dex
       bpl loop
       jmp *
source !byte 1,2,3
""",
            {"copy", "fill"},
            id="transformed-bytes",
        ),
        pytest.param(
            """
        rol
        ror
        asl $fb
        lsr $fc
        jmp *
""",
            {"multiply", "divide"},
            id="carry-and-memory-shifts",
        ),
    ],
)
def test_excluded_patterns(program, excluded):
    trace, _ = _run(program)
    report = routine.describe(trace, "test")["routines"][0]
    assert excluded.isdisjoint(p["kind"] for p in report["patterns"])


def test_inner_patch_and_unchanged_paths():
    trace, labels = _run("""
        jsr sub
        lda #3
        sta patch+1
        jsr sub
        lda #1
        sta patch+1
        jsr sub
        jmp *
sub     nop
patch   lda #1
        rts
""")
    entries = routine.describe(trace, "test", labels["sub"])["routines"]
    assert [(e["generation"], e["body"], e["calls"]) for e in entries] == [(1, 1, 2), (1, 2, 1)]
    selected = routine.describe(trace, "test", labels["sub"], body=2)["routines"]
    assert selected == entries[1:]
    chosen = selected[0]
    (witness,) = chosen["body_sites"]
    assert (witness["pc"], witness["bytes"]) == (labels["patch"], "a903")
    trace, labels = _run("""
        ldx #2
        jsr sub
        jsr sub
        jmp *
sub     dex
        beq skip
        lda #7
skip    rts
""")
    result = routine.describe(trace, "test", labels["sub"])["routines"][0]
    assert result["calls"] == 2 and not result["body_sites"]


def test_ram_signature():
    trace, labels = _run("""
        jsr sub
read    lda $fb
        sta $fc
        lda $fc
        jmp *
sub     lda $fa
        sta $fb
        sta $fc
        lda $fb
        inc $fd
        sta $d020
        rts
""")

    def memory():
        return routine.describe(trace, "test", labels["sub"])["routines"][0]["signature"]["memory"]

    signature = memory()
    assert [s["address"] for s in signature["inputs"]] == [0xFA, 0xFD]
    assert [s["address"] for s in signature["clobbers"]] == [0xFB, 0xFC, 0xFD]
    (consumer,) = signature["outputs"]
    assert (consumer["address"], consumer["pc"]) == (0xFB, labels["read"])
    trace.external = trace.events[trace.events["pc"] == labels["read"]].copy()
    trace.external["cycle"] -= 1
    assert not memory()["outputs"]


def test_verified_shift_sequences_and_conditions():
    trace, labels = _run("""
        ldx #0
again   lda $fa
mul     asl
        asl
div     lsr
        inx
        cpx #3
        bne again
        cpx #0
        lda #1
        beq next
next    jmp *
""")
    report = routine.describe(trace, "test")["routines"][0]
    verified = {p["kind"]: p for p in report["patterns"] if p["evidence"] == "verified"}
    assert verified["multiply"]["factor"] == 4 and verified["multiply"]["count"] == 3
    assert verified["divide"]["factor"] == 2
    expr = {e["pc"]: e for e in report["expressions"]}
    assert expr[labels["again"]]["inputs"][0]["address"] == 0xFA
    assert expr[labels["mul"]]["inputs"][0]["pc"] == labels["again"]
    conditions = {c["branch"]: c for c in report["conditions"]}
    branch = conditions["BNE"]
    assert branch["predicate"].endswith(" != $03")
    assert (branch["target"], branch["taken"], branch["fallthrough"]) == (labels["again"], 2, 1)
    ambiguous = conditions["BEQ"]
    assert ambiguous["producer"]["operation"] == "LDA"
    assert ambiguous["unknown"] == 1 and ambiguous["predicate"] == "Z == 1"
