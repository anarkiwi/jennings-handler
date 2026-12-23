"""Instruction generation queries."""

import json
import numpy as np
from vagrant_moses import smc
from vagrant_moses.machine import HISTORY_DTYPE
from test_cli import run_main
from test_media import magic_desk
from test_run import needs_roms
from conftest import sid

from jennings_handler import fetch
from jennings_handler.history import Recorder


def test_sid_history(write, capsys):
    code, _, err = run_main(capsys, "why", write("t.sid", sid()), "history:1000")
    assert code and "history needs a program" in err


@needs_roms
def test_history(write, capsys, tmp_path):
    code = bytes.fromhex(
        "78 20 40 10 20 40 10 ad 40 10 20 41 10 "
        "a9 a7 8d 40 10 20 40 10 a9 03 8d 41 10 20 40 10 "
        "a9 a9 8d 40 10 a9 ea 8d 41 10 20 40 10 4c 2a 10"
    )
    path = write("patch.prg", b"\x00\x10" + code.ljust(64, b"\xea") + b"\xa9\xea\x60")
    args = [path, "--entry", "1000", "--frames", "2"]
    query = ["history:1040", "--json"]
    status, out, err = run_main(capsys, "why", *args, *query)
    assert not status, err
    result = json.loads(out)
    groups = result["generations"]
    assert [g["bytes"] for g in groups] == [[169, 234], [167, 234], [167, 3], [169, 234]]
    assert [g["count"] for g in groups] == [2, 1, 1, 1]
    assert groups[0]["next"] == 0x1042
    assert groups[1]["instruction"] == "LAX $EA"
    assert groups[2]["changed"] == [0x1041]
    assert [w["pc"] for w in groups[2]["writers"]] == [0x100F, 0x1017]
    assert result["readers"] == [0x1007]
    assert result["overlaps"] == [0x1041]
    dest = str(tmp_path / "saved")
    status, _, err = run_main(capsys, "dis", *args, "--run", "--save", dest)
    assert not status, err
    assert json.loads(run_main(capsys, "why", dest, *query)[1]) == result
    assert "no executed instruction" in run_main(capsys, "why", dest, "history:1234")[2]


@needs_roms
def test_bank_switch(write, capsys):
    status, out, err = run_main(
        capsys, "why", write("md.crt", magic_desk()), "history:800e", "--frames", "2", "--json"
    )
    assert not status, err
    groups = json.loads(out)["generations"]
    assert [g["storage"] for g in groups[:3]] == ["roml1", "roml0", "roml1"]
    assert all(g["bytes"] == [238, 32, 208] and not g["writers"] for g in groups)


def test_batch_boundary():

    record = Recorder(0xFFFF)
    empty = np.empty(0, HISTORY_DTYPE)
    writes = np.array([(1, 0xFFFF, 0x1111, 0xEA, 0, 0x8D, 1, 0)], smc.WRITE_FIELDS)
    record(None, empty, writes)
    record(None, np.array([(2, 0xFFFF, 0, [0xEA, 1, 2])], HISTORY_DTYPE), writes[:0])
    record(
        None,
        np.array([(4, 0, 0, [0xEA, 0, 0]), (6, 0xFFFF, 0, [0xEA, 3, 4])], HISTORY_DTYPE),
        writes[:0],
    )
    (group,) = record.sites[0xFFFF]
    assert group["count"] == 2 and group["next"] == 0
    assert group["writers"][0]["pc"] == 0x1111


def test_mapped_fetch_identity():
    rows = np.array(
        [
            (1, 0xFFFF, 0xFFFF, [0xA9, 1, 2]),
            (2, 0xFFFF, 0xFFFF, [0xA9, 1, 3]),
            (3, 0xFFFF, 0xFFFF, [0xA9, 2, 3]),
            (4, 0xFFFF, 0x7FFF, [0xA9, 2, 3]),
            (5, 0x7FFF, 0x7FFF, [0xA9, 2, 3]),
            (6, 0x7FFF, 0x7FFF, [0xAD, 2, 3]),
            (7, 0x7FFF, 0x7FFF, [0xAD, 2, 4]),
        ],
        HISTORY_DTYPE,
    )
    rows.flags.writeable = False
    keys = fetch.keys(rows)
    assert keys[0] == keys[1]
    assert len(set(keys[1:])) == 6
    assert fetch.versions(rows)[3] == fetch.versions(rows)[4]
    assert [fetch.instruction(row) for row in rows[-3:]] == ["a902", "ad0203", "ad0204"]
