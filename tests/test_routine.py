"""Observed call sites, branch loops and physical effects."""

from types import SimpleNamespace


import pytest
from conftest import sid
from test_run import needs_roms
from test_temporal import _why
from jennings import acme
from vagrant_moses.machine import Machine

from jennings_handler import routine, run


def _trace():
    code, _ = acme.assemble("""*=$1000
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
    m = Machine()
    m.reset(0x1000)
    m.ram[0x1000 : 0x1000 + len(code)] = code
    m.history_arm(200)
    m.access_arm(200)
    m.run(m.cycle + 180)
    events, lost = m.access_array()
    assert not lost
    return SimpleNamespace(history=m.history_array(), events=events, calls=[])


def test_direct_calls():
    trace = _trace()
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
