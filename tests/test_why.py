"""Queries over the certified player and its observed execution."""

import json
from conftest import BASIC, PLAYER, prg, run_cli, sid
import pytest


def _why(path, query, *args):
    return run_cli("why", path, query, "--frames", "1", *args)


@pytest.mark.parametrize(
    ("query", "args", "expected"),
    [
        ("repeat", (), "song 1: state repeats after 8 calls"),
        ("repeat", ("--calls", "7"), "open within 7 calls"),
        ("sides", ("--frames", "1"), "$1016-$1018: taken"),
        ("side:$1016-$1018", ("--frames", "1"), "taken song state 0"),
        ("cell:$FB", (), "$FB: 0-7"),
        ("cell:FB@100D", (), "$FB: 0-7"),
        ("end:1020", (), "end $1028"),
    ],
)
def test_play_queries(write, query, args, expected):
    code, out, err = run_cli("why", write("t.sid", sid()), query, "--frames", "12", *args)
    assert code == 0, err
    assert expected in out


def test_access_and_origin(write):
    path = write("t.sid", sid())
    code, out, _ = _why(path, "1023", "--json")
    assert code == 0
    obj = json.loads(out)
    assert obj["origin"] == "song" and obj["is"]["object"] == [0x1020, 0x1028]
    assert "load $100D of $1023: song state 0" in obj["chain"][1]
    assert _why(path, "1030", "--expect", "song")[0] == 1
    assert _why(path, "pc:1030")[0] == 2
    assert _why(path, "end:1030")[0] == 2


def test_unreachable(write):
    body = PLAYER[:11] + bytes.fromhex("a5fb c909 f001 ea") + PLAYER[11:29]
    path = write(
        "guard.sid",
        sid(
            image=body.replace(bytes.fromhex("bd2010"), bytes.fromhex("bd3010")).ljust(48, b"\0")
            + PLAYER[32:]
        ),
    )
    code, out, err = _why(path, "side:100F-1012")
    assert code == 0, err
    assert "unreachable" in out and "$FB" in out and "#$09" in out
    assert "decided by the branch BEQ at $100F: Z=1 at $100F" in out
    assert "load $1003 of $00FB bounded stored\nstore $1021 song" in out
    proof = json.loads(_why(path, "side:100F-1012", "--json")[1])["proof"]
    assert proof["kind"] == "unreachable" and proof["conditions"] == [[0x100F, "Z", 1]]


#: Init stores the song's index to $1020; play branches on a table entry, and only the arm it
#: never takes reads $1020, which the two songs' inits leave unalike.
UNREAD = bytes.fromhex(
    "8d2010 60 ae2110 bd2210 f006 ad2010 8d00c0 e8 e002 d002 a200 8e2110 60"
).ljust(0x20, b"\0") + bytes([7, 0, 0, 0])


def test_an_unread_side_names_the_byte_it_needs(write):
    path = write("unread.sid", sid(songs=2, play=0x1004, image=UNREAD))
    code, out, err = run_cli("why", path, "side:100A-100C", "--frames", "2")
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "side $100A-$100C: open needs $1020"
    assert "decided by the branch BEQ at $100A: Z=0 at $100A" in lines
    assert "needs $1020" in lines and "load $1007 of $1022 unbounded song data" in lines
    code, listing, err = run_cli("dis", path, "--run", "--frames", "2", "--synth")
    assert code == 0, err
    assert "BEQ L1012  ; side $100C open (unread)" in listing


def test_dispatch(write):
    body = bytes.fromhex("60 ae2010 bd2210 8d1110 bd2410 8d1210 201410 60 60 60")
    path = write(
        "patched.sid", sid(play=0x1001, image=body.ljust(34, b"\0") + bytes.fromhex("14151010"))
    )
    code, out, err = _why(path, "pc:1010")
    assert code == 0, err
    assert "dispatch $1010: operands $1011 $1012" in out
    assert "targets $1014" in out and "index range 0" in out
    assert "store $1007 of $1011" in out
    assert "entry 0" in _why(path, "1022")[1]


def test_synthetic(write):
    path = write("alt.sid", sid(play=0x1001, image=bytes.fromhex("60 ad1010 f003 8d00d4 60")))
    code, out, err = _why(path, "side:1004-1006", "--expect", "synthetic")
    assert code == 0, err
    assert "closed" in out
    code, listing, err = run_cli("dis", path, "--run", "--frames", "1", "--synth")
    assert code == 0, err
    assert "side $1006 closed" in listing and "1006  8D 00 D4" in listing
    assert "synthetic run 0" in _why(path, "pc:1006")[1]


def test_program(write):
    path = write("t.prg", prg(0x801, BASIC))
    assert "executed $080D" in _why(path, "pc:80d", "--frames", "1")[1]
    assert "store $080D" in _why(path, "d020", "--frames", "1")[1]
