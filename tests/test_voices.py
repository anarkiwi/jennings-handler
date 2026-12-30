"""Certified operand slots and SID voice relationships."""

import json
import pytest
from conftest import run_cli, sid
from jennings import acme

from jennings_handler import load, run, voices


def _player(write, source):
    body, labels = acme.assemble("* = $1000\n rts\nplay\n" + source)
    return write("voices.sid", sid(play=labels["play"], image=body)), labels


def _report(path, query):
    code, out, err = run_cli("why", path, query, "--calls", "3", "--json")
    assert not code, err
    return json.loads(out)


def test_shared_routine(write, tmp_path):
    path, lab = _player(
        write,
        """
        ldx #0
one     jsr voice
        ldx #7
two     jsr voice
        ldx #14
three   jsr voice
        lda #0
        sta $d400
        rts
voice   lda $2000,x
send    sta $d420,x
        rts
""",
    )
    report = _report(path, "voices")
    assert not report["loops"]
    assert report["exclusive"] == [0xD407, 0xD40E]
    (family,) = report["families"]
    assert family["kind"] == "indexed" and family["field"] == "SID_V_FREQ_LO"
    assert [s["voice"] for s in family["stores"]] == [0, 1, 2]
    assert family["sources"][0]["pc"] == lab["voice"]
    assert report["routines"] == [
        {
            "entry": lab["voice"],
            "callers": [lab[k] for k in ("one", "two", "three")],
            "stores": [lab["send"]],
        }
    ]
    query = f'access:{lab["voice"]:04x}'
    (site,) = _report(path, query)["sites"]
    (slot,) = site["slots"]
    assert slot["gap_bytes"] == 12 and slot["gaps"] == [[0x2001, 0x2007], [0x2008, 0x200E]]
    assert slot["bases"] == [{"base": 0x2000, "index": i} for i in (0, 7, 14)]
    assert "hull 15 bytes" in run_cli("why", path, query)[1]
    saved = str(tmp_path / "saved")
    code, _, err = run_cli("dis", path, "--run", "--save", saved, "--frames", "1")
    assert not code, err
    assert _report(saved, query)["sites"] == [site]
    assert _report(saved, "voices")["families"] == [family]


def test_copies(write):
    source = ""
    for n in range(3):
        source += f"""
        lda ${0x2000+n:04x}
        clc
        adc #1
        sta ${0x2000+n:04x}
        sta ${0xd400+n*7:04x}
        lda ${0x2100+n:04x}
        adc #0
        sta ${0x2100+n:04x}
        sta ${0xd401+n*7:04x}
        jmp next{n}
next{n}
"""
    path, _ = _player(write, source + " rts\n")
    lay = run.certified_layout(load(path), [(1, 3)])
    report = voices.evidence(lay.context.f, lay.context.mem)
    assert {f["field"] for f in report["families"] if f["kind"] == "copies"} == {
        "SID_V_FREQ_LO",
        "SID_V_FREQ_HI",
    }
    assert report["exclusive"] == [0xD400, 0xD401, 0xD407, 0xD408, 0xD40E, 0xD40F]


def test_patched_store(write):
    path, lab = _player(
        write,
        """
        ldy #14
loop    sty send+1
send    sta $d400
        tya
        sec
        sbc #7
        tay
        bpl loop
        rts
""",
    )
    (family,) = _report(path, "voices")["families"]
    assert family["kind"] == "patched"
    assert {s["pc"] for s in family["stores"]} == {lab["send"]}


def test_pointer_slots(write):
    path, lab = _player(
        write,
        """
        lda #0
        sta $fb
        lda #$20
        sta $fc
        ldy #3
read    lda ($fb),y
        rts
""",
    )
    (site,) = _report(path, f'access:{lab["read"]:04x}')["sites"]
    assert [(s["slot"], s["addresses"]) for s in site["slots"]] == [
        (0, [251]),
        (1, [252]),
        (2, [0x2003]),
    ]
    assert not any(s["gap_bytes"] for s in site["slots"])


def test_banked_access(write):
    path, lab = _player(
        write,
        """
        lda #$30
        sta $01
        ldx #7
send    sta $d400,x
        lda #$37
        sta $01
        rts
""",
    )
    (site,) = _report(path, f'access:{lab["send"]:04x}')["sites"]
    assert site["bank"] == 0 and site["registers"] == []
    assert site["slots"][0]["bases"] == [{"base": 0xD400, "index": 7}]
    assert run_cli("why", path, "voices")[0] == 2


@pytest.mark.parametrize("query", ["voices", "access:2222", "access:"])
def test_no_family(write, query):
    path, _ = _player(
        write,
        """
        lda #0
        sta $d400
        sta $d407
        sta $d40e
        rts
""",
    )
    assert run_cli("why", path, query)[0] == 2


def test_mapped_voice_stores(write):
    path, lab = _player(
        write,
        """
        lda #$35
        sta $01
        ldx #14
send    sta $d400,x
        txa
        sec
        sbc #7
        tax
        bpl send
        rts
""",
    )
    (family,) = _report(path, "voices")["families"]
    assert [s["voice"] for s in family["stores"]] == [0, 1, 2]
    assert {(s["pc"], s["bank"]) for s in family["stores"]} == {(lab["send"], 5)}


def test_loop_calling_voice(write):
    path, lab = _player(
        write,
        """
        ldx #0
again   jsr voice
        txa
        clc
        adc #7
        tax
        cpx #21
more    bne again
        rts
voice   sta $d404,x
        rts
""",
    )
    report = _report(path, "voices")
    assert report["loops"] == [
        {"header": lab["again"], "latch": lab["more"], "calls": [lab["again"]], "stores": []}
    ]
    assert report["routines"][0]["stores"] == [lab["voice"]]
