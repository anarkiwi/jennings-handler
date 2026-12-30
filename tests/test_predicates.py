"""Predicates on cached analyses and scoped reproduction sets."""

from types import SimpleNamespace as NS

import pytest
from deity_informant_evidence import facts

from conftest import sid
from jennings_handler import predicates


def question(name, *args, **kwargs):
    def arg(index, default=None):
        return args[index] if index < len(args) else default

    return NS(name=name, arg=arg, **kwargs)


def test_queries():
    song = NS(certificates=[{"items": [1, 2]}], proven={1: "exact"}, executed={1}, accesses={})
    side = NS(branch=1, target=2, outcome="taken", why="ok")
    synthetic = NS(facts=NS(executed={1, 2}), sides=[side])
    stack = NS(song=song, facts=song, synthetic=synthetic)

    def ask(*a, **kw):
        return predicates.query(stack, question(*a, **kw))

    assert ask("count", "items", least=2) == (True, "items 2", 2)
    assert ask("form", "exact")[0]
    assert ask("fact", "executed", "1", origin="song")[0]
    assert not ask("fact", "executed", "1", origin="synthetic")[0]
    assert ask("fact", "executed", "2", origin="synthetic")[0]
    assert ask("side", "1-2", value="taken")[0]
    assert not ask("refused")[0]
    stack.facts = facts.Unproven("unknown")
    assert ask("refused", "unknown")[0]
    for args in [("count", "no"), ("side", "1-4"), ("bad",)]:
        with pytest.raises(ValueError):
            ask(*args)
    assert predicates.open_orbit(sid(), predicates.Caps(4)) == (True, "5 calls over 1 states", 5)


def test_check(tmp_path, capsys):
    path = tmp_path / "input.sid"
    path.write_bytes(sid())
    loads = []

    def load(source, scope):
        loads.append(scope)
        return source.read_bytes(), scope

    def check(rows):
        return predicates.check(
            rows, load, lambda stack, q: (int(q), "answer: test", None), lambda stack: stack[1]
        )

    rows = [("a", path, "1", False, "song"), ("b", path, "0", True, "song")]
    assert check(rows)
    assert loads == ["song"]
    assert "b [informational]: present" in capsys.readouterr().out
    assert not check([("c", tmp_path / "missing", "1", False, "song")])
    assert "unasked" in capsys.readouterr().out
