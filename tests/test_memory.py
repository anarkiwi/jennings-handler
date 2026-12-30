"""Certified SID memory layout and register consumers through live and saved queries."""

import json
from unittest.mock import patch

from conftest import run_cli, sid
from jennings import acme

from jennings_handler import load, memory, run


def _memory(path, query="memory"):
    code, out, err = run_cli("why", path, query, "--frames", "1", "--json")
    assert code == 0, err
    return json.loads(out)


def test_frequency_table(write, tmp_path):
    path = write("player.sid", sid())
    report = _memory(path, "memory:1020-1027")
    (site,) = report["sites"]
    assert (site["pc"], site["store"]) == (0x100D, False)
    assert site["addresses"] == list(range(0x1020, 0x1028))
    assert site["extent"] == {
        "base": 0x1020,
        "start": 0x1020,
        "end": 0x1028,
        "stride": 1,
        "reach": 0x1028,
    }
    assert {"tag": "SID_V_FREQ_LO", "pc": 0x1010} in site["sinks"]
    saved = str(tmp_path / "saved")
    code, _, err = run_cli("dis", path, "--run", "--save", saved, "--frames", "1")
    assert code == 0, err
    assert _memory(saved, "memory:1020-1027") == report


def test_mirrored_voice_registers(write):
    body, labels = acme.assemble("""
* = $1000
        rts
play    ldx #14
voice   lda #$42
send    sta $d420,x
        txa
        sec
        sbc #7
        tax
        bpl voice
        rts
""")
    path = write("voices.sid", sid(play=labels["play"], image=body))
    report = _memory(path)
    (store,) = [site for site in report["sites"] if site["pc"] == labels["send"]]
    assert store["store"] and store["addresses"] == [0xD420, 0xD427, 0xD42E]
    assert store["registers"] == [
        {
            "address": 0xD420 + 7 * voice,
            "name": "SID_V_FREQ_LO",
            "index": voice,
            "canonical": 0xD400 + 7 * voice,
        }
        for voice in range(3)
    ]


def test_split_pointer_table(write):
    body, labels = acme.assemble("""
* = $1000
        rts
play    ldx #1
next    lda lows,x
        sta $fb
        lda highs,x
        sta $fc
        ldy #1
fetch   lda ($fb),y
        sta $d401
        dex
        bpl next
        rts
lows    !byte <first, <second
highs   !byte >first, >second
first   !byte 0, 11
second  !byte 0, 22
""")
    path = write("patterns.sid", sid(play=labels["play"], image=body))
    report = _memory(path)
    assert report["splits"] == [{"low": labels["lows"], "high": labels["highs"], "entries": 2}]
    assert report["pointers"] == [
        {
            "pc": labels["fetch"],
            "store": False,
            "pointer": [0xFB, 0xFC],
            "targets": [labels["first"], labels["second"]],
            "index": [1, 1],
        }
    ]


def test_voice_indices(write):
    for reverse in (False, True):
        body, labels = acme.assemble(f"""
* = $1000
        rts
play    ldx #14
loop    inc $2000,x
        {"stx $fb : lda #14 : sec : sbc $fb : tay" if reverse else ""}
read    lda $2000,x
send    sta $d400,{"y" if reverse else "x"}
        txa
        sec
        sbc #7
        tax
        bpl loop
        rts
""")
        path = write("state.sid", sid(play=labels["play"], image=body))
        code, out, err = run_cli(
            "why", path, "memory:2000-200e", "--json", "--frames", "1", "--calls", "3"
        )
        assert not code, err
        site = next(s for s in json.loads(out)["sites"] if s["pc"] == labels["read"])
        (sink,) = site["sinks"]
        if reverse:
            assert "shared_index" not in sink
        else:
            assert sink["shared_index"] == [
                {"address": 0x2000 + 7 * i, "voice": i} for i in range(3)
            ]


def test_patch_and_scratch(write):
    body = bytes.fromhex("60 a9 42 85 fb a5 fb 8d 0b 10 a9 00 8d 00 d4 60")
    path = write("patch.sid", sid(play=0x1001, image=body))
    report = _memory(path)
    assert report["scratch"] == [0xFB]
    assert report["patches"] == [{"pc": 0x100A, "address": 0x100B, "offset": 1}]
    assert "operand +1" in run_cli("why", path, "memory:100b", "--frames", "1")[1]
    assert run_cli("why", path, "memory:1234", "--frames", "1")[0] == 2


def test_banked_registers(write):
    body = bytes.fromhex("60 a930 8501 8d00d4 a937 8501 8d00d4 60")
    path = write("bank.sid", sid(play=0x1001, image=body))
    ram, io = _memory(path, "memory:d400")["sites"]
    assert ram["bank"] == 0 and not ram["registers"]
    assert io["bank"] == 7 and io["registers"][0]["name"] == "SID_V_FREQ_LO"


def test_memory_requires_player(write):
    path = write("one.prg", b"\x00\x10\x60")
    code, _, err = run_cli("why", path, "memory")
    assert code and "memory needs a SID with play" in err


def test_layout_without_synthetic_branch_search(write):
    path = write("alt.sid", sid(play=0x1001, image=bytes.fromhex("60 ad1010 f003 8d00d4 60")))
    with patch(
        "deity_informant_evidence.synth.synth",
        side_effect=AssertionError("unexpected branch search"),
    ):
        report = _memory(path)
    assert all(not row["store"] for row in report["sites"])
    assert report["sites"][0]["addresses"] == [0x1010]


def test_bounded_layout_api(write):
    path = write("short.sid", sid())
    report = memory.evidence(run.certified_layout(load(path), [(1, 2)]), range(0x1020, 0x1028))
    (site,) = report["sites"]
    assert site["addresses"] == [0x1020, 0x1021]
    assert site["sinks"] == [{"tag": "SID_V_FREQ_LO", "pc": 0x1010}]
