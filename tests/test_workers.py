"""``--workers``: certification over threads gives what one worker gives."""

import argparse
import dataclasses
import os
import re

import pytest
from awhbitahl import facts, provenance, runfacts
from conftest import VARIED, run_cli, sid, songlengths

import jennings_handler as jh
from jennings_handler import ask, run, workers
from jennings_handler.cli import main

SONGS = 3


def test_count_is_a_positive_integer_or_auto():
    assert workers.count("2") == 2
    assert workers.count("auto") == len(os.sched_getaffinity(0)) >= 1
    for bad in ("0", "-1", "two", "", "1.5"):
        with pytest.raises(argparse.ArgumentTypeError, match="positive integer or auto"):
            workers.count(bad)


@pytest.mark.parametrize("calls", [[None] * SONGS, [3, None, 5], [2, 2, 7]])
def test_certify_is_awhbitahls_valued_certify(calls):
    img = jh.sid_image(sid(songs=SONGS, image=VARIED))
    init, play = run._at(img, "init"), run._at(img, "play")  # pylint: disable=protected-access
    states = provenance.starts(img.mem.tobytes(), init, run.VOLATILE, accs=range(SONGS))
    images = [bytes(s.memory) for s in states]
    assert len(set(images)) == SONGS
    want = runfacts.certify(images, play, run.VOLATILE, calls=calls)
    want = dataclasses.replace(want, assumed=tuple(facts.ASSUMED))
    assert workers.certify(images, play, run.VOLATILE, calls, 2) == want
    assert want.state_slots is not None and want.assumed == facts.ASSUMED


def settled(got):
    """``run_cli``'s ``got`` without awhbitahl's progress bars, whose rates vary by run."""
    code, out, err = got
    lines = (line.rsplit("\r", 1)[-1] for line in err.split("\n"))
    return code, out, [line for line in lines if not re.search(r"\d+%\|", line)]


@pytest.fixture(name="spied")
def _spied(monkeypatch):
    seen = []
    real = facts.certify

    def spy(*args, **kw):
        seen.append(kw["workers"])
        return real(*args, **kw)

    monkeypatch.setattr(facts, "certify", spy)
    return seen


def test_run_listing_is_the_same_over_two_workers(write, spied):
    data = sid(songs=SONGS, image=VARIED)
    path = write("t.sid", data)
    lengths = write("Songlengths.md5", songlengths((data, ["0:00.100", "0:00.200"])))
    for extra in ((), ("--songlengths", lengths), ("--synth",)):
        argv = ("dis", path, "--run", "--frames", "9", *extra)
        one = settled(run_cli(*argv, "--workers", "1"))
        two = settled(run_cli(*argv, "--workers", "2"))
        assert one[0] == 0, one[2]
        assert one == two
        assert any("play certified song 1" in line for line in one[2])
    assert spied == [1, 2] * 3


def test_why_and_ask_are_the_same_over_two_workers(write, capsys, spied):
    path = write("t.sid", sid(songs=SONGS, image=VARIED))
    why = ("why", path, "1023", "--frames", "9", "--json")
    assert settled(run_cli(*why, "--workers", "2")) == settled(run_cli(*why))
    for question in ("fact:load:100D:1027", "form:certificate", "origin:1023=song"):
        answers = []
        for n in ("1", "2"):
            argv = [path, question, "--frames", "9", "--calls", "4", "--workers", n]
            answers.append((ask.main(argv, "ask"), capsys.readouterr().out))
        assert answers[0] == answers[1] and answers[0][0] in (0, 1), question
    assert spied == [2, 1, 1, 2, 1, 2, 1, 2]


def test_a_save_over_two_workers_restores(write, tmp_path):
    path = write("t.sid", sid(songs=SONGS, image=VARIED))
    saved = {}
    for n in ("1", "2"):
        directory = tmp_path / n
        code, out, err = run_cli(
            "dis", path, "--run", "--frames", "9", "--workers", n, "--save", str(directory)
        )
        assert code == 0, err
        saved[n] = out, settled(run_cli("why", str(directory), "1023", "--json"))
    assert saved["1"] == saved["2"]
    assert saved["2"][1][0] == 0 and '"origin": "song"' in saved["2"][1][1]


@pytest.mark.parametrize("value", ["0", "-2", "many"])
def test_an_invalid_count_is_a_usage_error(write, capsys, value):
    path = write("t.sid", sid())
    commands = (
        lambda: main(["dis", path, "--run", "--workers", value]),
        lambda: main(["why", path, "1023", "--workers", value]),
        lambda: ask.main([path, "refused", "--workers", value], "ask"),
    )
    for command in commands:
        with pytest.raises(SystemExit) as exc:
            command()
        assert exc.value.code == 2
        assert "--workers: expected a positive integer or auto" in capsys.readouterr().err


def test_workers_need_a_run(write):
    code, _, err = run_cli("dis", write("t.sid", sid()), "--workers", "2")
    assert code == 1 and "--workers needs --run" in err
    assert run_cli("dis", write("u.sid", sid()), "--workers", "1")[0] == 0
