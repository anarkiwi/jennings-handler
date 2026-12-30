"""Reusable play records independent of snapshot filenames and listings."""

import json

import pytest

from deity_informant_evidence.factsources import Sources
from conftest import PLAYER, sid

from jennings_handler import load_bytes, proof, run, triage


def test_compare_saved_analysis_without_live_objects():
    body = PLAYER[:11] + bytes.fromhex("a5fb c909 f001 ea") + PLAYER[11:29]
    code = body.replace(bytes.fromhex("bd2010"), bytes.fromhex("bd3010")).ljust(48, b"\0")
    img = load_bytes(sid(image=code + PLAYER[32:]))
    data = proof.analyze(img, run.observe(img, 2))
    plain = triage.summary(data.got)
    rich = triage.summary(data.got, data.synthetic, scope=data.counts)
    saved = json.loads(json.dumps(rich))
    assert not triage.elements_diff(plain["song"], saved["song"])
    assert triage.listed(None) is None
    sides = triage.synth_diff(plain, saved)["sides"]
    assert any(s["side"] == [0x100F, 0x1012] and not s["from"] for s in sides)
    access = (0x1014, False, 0x1030)
    origins = triage.Evidence(saved, Sources(data.synthetic))
    assert origins.record("access", access)["origins"][0]["state"] == "0"
    assert triage.Evidence(plain).record("access", access)["origin"] == "song"
    model = triage.memory(data.lay, [0x1030])
    before = json.loads(json.dumps(model))
    before["because"]["4144"]["class"] = "changed"
    assert triage.memory_diff(before, model)["cells"][0]["addr"] == 0x1030


def test_omitted_stores_and_dispatch():
    summary = {
        "song": {"executed": [[0x1000], [0x1002]]},
        "synthetic": {"access": [[0x1010, 1, 0x1001]]},
        "joined": {"executed": [[0x1000], [0x1002]]},
        "dispatch": [
            {
                "pc": 0x1000,
                "operands": [0x1001],
                "loads": [[0x100D, 0x2000, 0x2000, 0x2004]],
                "entries": [1],
            }
        ],
    }
    evidence = triage.Evidence(summary)
    (key,) = evidence.accesses(0x1001)
    row = evidence.record(*key)
    assert row["origin"] == "synthetic" and row["left_out"] == "unproven store"
    assert list(evidence.operands(0x1000)) == [(0x1001, [key[1]])]
    assert next(evidence.tables(0x2001))["used"]
    assert not next(evidence.tables(0x2003))["used"]
    assert not list(evidence.tables(0x2004))
    assert evidence.record("executed", (0x1050,))["origin"] == "none"
    by = [{"role": "fetch", "pc": 1}, {"role": "end", "pc": 2, "store": 0, "addrs": [5, 7]}]
    assert triage.by_keys(by, top=True) == [("executed", (1,)), ("access", (2, False, 7))]


def test_memory_changes_are_keyed_by_instruction_and_reach():
    overrun = {"pc": 16, "store": False, "reach": 67, "extent": 65}
    layout = {"objects": [{"start": 64, "end": 65, "overruns": [overrun]}]}
    cells = {"mirrors": [{"pc": 33, "load": 37, "bytes": [13, 16]}]}
    diff = triage.memory_diff({}, {"layout": layout, "cells": cells})
    assert diff["objects"] == [{"start": 64, "from": None, "to": [65, None]}]
    assert diff["overruns"] == [{"site": [16, 0, 67], "from": None, "to": 65}]
    assert diff["mirrors"] == [{"store": [33, 37], "from": None, "to": [13, 16]}]


def test_strided_access_range():
    evidence = triage.Evidence(
        {
            "song": {
                "access": [[4, 0, 18], [4, 1, 16], [2, 0, 16], [4, 0, 16], [4, 0, 17], [4, 0, 20]]
            },
            "synthetic": {"access": [[4, 0, 16], [4, 1, 18]]},
            "dispatch": [{"pc": 32, "operands": [33], "loads": [[4, 16, 16, 20]], "entries": [0]}],
        }
    )
    other, load, store = evidence.access_range(16, 20, step=2)
    assert other["pc"] == 2 and other["addresses"] == [16] and not other["dispatch"]
    assert load["addresses"] == [16, 18] and not load["store"]
    assert [(r["addr"], r["used"]) for r in load["dispatch"]] == [(16, True), (18, False)]
    assert store["store"] and not store["dispatch"]
    assert evidence.record(*store["keys"][1])["left_out"] == "unproven store"
    assert evidence.access_range(16, 16) == []
    assert evidence.access_range(0, 65536)[1]["addresses"] == [16, 17, 18, 20]
    with pytest.raises(ValueError, match="positive"):
        evidence.access_range(0, 10, 0)
