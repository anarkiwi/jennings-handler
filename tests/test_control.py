"""Branch proofs and indirect transfers on loaded programs."""

import json

from asm import assemble
from test_cli import run_main
from test_run import needs_roms

pytestmark = needs_roms


def _program(write, statements):
    return [
        write("flow.prg", b"\x00\x10" + assemble({0x1000: statements})),
        "--entry",
        "1000",
        "--frames",
        "1",
    ]


def test_branch_edges(write, capsys):
    args = _program(write, ["lda #0", "bne $1006", "nop", "nop", "jmp $1006"])
    code, out, err = run_main(capsys, "why", *args, "unreachable:1006", "--json")
    assert not code, err
    result = json.loads(out)
    assert result["executed"]
    assert result["sides"] == [
        {
            "branch": 0x1002,
            "target": 0x1006,
            "status": "unreachable",
            "reason": "Z is 1 before $1002",
        }
    ]
    assert "to $1004 observed" in run_main(capsys, "why", *args, "unreachable:1004")[1]
    assert "no decoded conditional" in run_main(capsys, "why", *args, "unreachable:2000")[1]


def test_indirect(write, capsys, tmp_path):
    args = _program(
        write, ["lda #$0d", "sta $12ff", "lda #$10", "sta $1200", "jmp ($12ff)", "jmp $100d"]
    )
    query = ["indirect:100a", "--json"]
    code, out, err = run_main(capsys, "why", *args, *query)
    assert not code, err
    result = json.loads(out)
    assert result["candidate"] == 0x100D
    assert result["observed"] == result["resolved"] == [0x100D]
    assert [cell["address"] for cell in result["pointer"]] == [0x12FF, 0x1200]
    assert result["path"] == [0x1000, 0x1002, 0x1005, 0x1007, 0x100A]
    dest = str(tmp_path / "save")
    code, _, err = run_main(capsys, "dis", *args, "--run", "--save", dest)
    assert not code, err
    assert json.loads(run_main(capsys, "why", dest, *query)[1]) == result
    assert "no decoded indirect JMP" in run_main(capsys, "why", dest, "indirect:1000")[2]


def test_unknown(write, capsys):
    args = _program(write, ["jmp ($fb)"])
    code, out, err = run_main(capsys, "why", *args, "indirect:1000")
    assert not code, err
    assert "pointer $00FB unknown" in out and "unresolved" in out


def test_unobserved_side(write, capsys):
    args = _program(write, ["lda $d012", "bne $1008", "jmp $1008", "jmp $1008"])
    statuses = set()
    for target in ("1005", "1008"):
        code, out, err = run_main(capsys, "why", *args, "unreachable:" + target, "--json")
        assert not code, err
        (side,) = json.loads(out)["sides"]
        assert side["reason"] is None
        statuses.add(side["status"])
    assert statuses == {"observed", "unobserved"}


def test_linked_pointer(write, capsys):
    path = write("table.prg", b"\x00\x10" + assemble({0x1000: ["jmp ($1003)"]}) + b"\x00\x10")
    code, out, err = run_main(capsys, "dis", path, "--entry", "1000", "--html")
    assert not code, err
    assert 'href="#s0-1003"' in out
    code, out, err = run_main(
        capsys, "why", path, "--entry", "1000", "--frames", "1", "indirect:1000", "--json"
    )
    assert not code, err
    result = json.loads(out)
    assert result["candidate"] == 0x1000
    assert [cell["source"] for cell in result["pointer"]] == ["image", "image"]
