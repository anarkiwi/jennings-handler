"""Predicates, candidate costs and reproducible SID reduction."""

import json
import sys
from pathlib import Path
from pypsid import SidFile

from conftest import BASIC, PLAYER, VARIED, prg, sid
from jennings_handler import ask, reduce


def test_answers(write, capsys):
    tune = write("t.sid", sid())
    for question, status in [
        ("fact:load:0x100D:0x1023", 0),
        ("fact:load:100D:1030", 1),
        ("refused", 1),
        ("open:7", 0),
        ("open:8", 1),
        ("bogus", 2),
        ("fact:executed:100D@song", 0),
        ("form:certificate", 0),
        ("origin:1023=song", 0),
        ("side:1016-1018=taken", 0),
        ("fact:load:100D@synthetic", 1),
    ]:
        assert ask.main([tune, question, "--frames", "1"], "ask") == status, question
        assert "; scope " in capsys.readouterr().out
    assert ask.main([tune, "count:calls>=6", "--calls", "6", "--cost"], "ask") == 0
    assert "reduce-cost: 6" in capsys.readouterr().out
    assert ask.main([write("no.sid", sid(play=0)), "refused"], "ask") == 2
    assert (
        ask.main(
            [write("basic.prg", prg(0x801, BASIC)), "fact:executed:080D@observed", "--frames", "1"],
            "ask",
        )
        == 0
    )


def test_stacks(write, capsys):
    tune = write("t.sid", sid())
    args = [tune, "fact:load:100D:1027"]
    assert ask.main([*args, "--stack", sys.executable], "ask") == 0
    for status in (0, 1, 2):
        assert ask.main([*args, "--unlike", f"sh -c 'exit {status}'"], "ask") == [1, 0, 2][status]
    rows = [
        {"name": name, "image": "t.sid", "question": q}
        for name, q in zip(("a", "b"), (args[1], "refused"))
    ]
    suite = write("set.json", json.dumps(rows).encode())
    capsys.readouterr()
    assert ask.main(["--set", suite], "ask") == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and "present" in lines[0] and "absent" in lines[1]
    assert ask.main(["--set", suite, "--stack", "clean=false"], "ask") == 0


def test_reduction(write, tmp_path):
    src = write("a.sid", sid(songs=3, image=VARIED + bytes(64)))
    out = tmp_path / "out.sid"
    cmd = f"{sys.executable} -m jennings_handler ask {{}} fact:load:100D:1027 --cost"
    assert reduce.main([src, str(out), "--test", cmd, "--metric"], "reduce") == 0
    data = SidFile.parse(out.read_bytes())
    assert data.image == VARIED[:40] and data.header.songs == 1
    path = out.with_suffix(".json")
    report = json.loads(path.read_text(encoding="utf8"))
    assert {"trim", "one_song"} <= {c["pass"] for c in report["changes"]}
    copy = tmp_path / "copy.sid"
    assert reduce.main([src, str(copy), "--replay", str(path)], "reduce") == 0
    assert copy.read_bytes() == out.read_bytes()
    assert reduce.main([str(out), str(copy), "--replay", str(path)], "reduce") == 2
    assert reduce.main([src, str(out), "--test", "false"], "reduce") == 0
    assert out.read_bytes() == Path(src).read_bytes()
    report = json.loads(path.read_text(encoding="utf8"))
    assert report["after"] == report["before"]


def test_data_passes(tmp_path, write):
    src = write("song.sid", sid(image=PLAYER[:32] + bytes([1, 2, 3, 0, 4, 5, 6, 255])))
    out = tmp_path / "out.sid"
    assert reduce.main([src, str(out), "--test", "true", "--passes", "sequences"], "reduce") == 0
    assert SidFile.parse(out.read_bytes()).image[32:] == bytes(7) + b"\xff"
    assert reduce.main([src, str(out), "--test", "true", "--mean-cycles", "1"], "reduce") == 2


def test_isolate_song(write, tmp_path):
    src = write("multi.sid", sid(songs=2, image=VARIED))
    out = tmp_path / "only.sid"
    predicate = write(
        "predicate.py",
        b"""import sys
data=open(sys.argv[1],'rb').read()
sys.exit(0 if data[15]==2 or data[-5:-3]==bytes([0xA9,1]) else 1)
""",
    )
    args = [src, str(out), "--test", f"{sys.executable} {predicate}", "--passes", "one_song"]
    assert reduce.main(args, "reduce") == 0
    tune = SidFile.parse(out.read_bytes())
    assert tune.header.songs == 1
    assert tune.header.init_address == 0x1030
    assert tune.image[-5:] == bytes([0xA9, 1, 0x4C, 0, 0x10])
    report = json.loads(out.with_suffix(".json").read_text(encoding="utf8"))
    assert reduce.replay(Path(src).read_bytes(), report) == out.read_bytes()
