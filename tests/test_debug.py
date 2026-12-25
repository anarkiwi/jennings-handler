import io

import pytest
from asm import assemble
from conftest import BASIC, SYS, prg
from test_session import (
    BANKED,
    LEAF,
    LEAF_RTS,
    LEAF_STORE,
    LOOP,
    SID_STORES,
    SUB,
    SUB_RTS,
    needs_roms,
)

from jennings_handler import debug
from jennings_handler.cli import main


@pytest.fixture(name="loop")
def fixture_loop(write):
    return write("loop.bin", assemble(LOOP))


def debugs(capsys, path, *cmds, extra=()):
    argv = ["debug", path, "--base", "1000", "--entry", "1000", "--stub", *extra]
    for c in cmds:
        argv += ["--do", c]
    code = main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_a_scripted_session(capsys, loop):
    code, out, err = debugs(
        capsys,
        loop,
        "break 1100 if x == 2; run; regs; delete 1100",
        "watch 0401 if value == 3; c; who 0401; unwatch",
        "step 2; back; next; until 1200; finish; breaks",
    )
    assert code == 0, err
    blocks = out.split("> ")
    assert blocks[1].startswith("break 1100 if x == 2\n")
    assert "break $1100 if x == 2\n  1100  EE 20 D0  INC $D020\n  A=01 X=02" in out
    assert "watch $0401 = $03 (was $02) by $1203\n  %04X  60" % LEAF_RTS in out
    assert "who $0401: cpu at $1203 (op $8D)" in out
    assert out.count("\n  cycle ") == 3 and "$02 -> $03  ram    cpu" in out
    assert "> until 1200\ndone\n  %04X" % LEAF in out
    assert "> finish\nstep\n  %04X" % SUB_RTS in out
    assert out.rstrip().endswith("> breaks")


def test_views_disassembly_profile_and_print(capsys, loop):
    code, out, err = debugs(
        capsys,
        loop,
        "step 6; mem 0400 2; m 0400 2 ram; mem e000 3 rom; mem d020 1 io; mem d400 1",
        "dis; d 1100 2; beam; print x + $10; p io($d020) >= 0; profile 300; profile 2f; help",
    )
    assert code == 0, err
    assert "cpu 0400  01 00\n" in out and "ram 0400  01 00\n" in out
    assert "rom E000  " in out and "io D020  " in out and "cpu D400  --\n" in out
    assert "> %04X  AD 00 04  LDA $0400\n" % LEAF in out
    assert "  1100  EE 20 D0  INC $D020\n  1103  20 00 12  JSR $1200\n" in out
    assert "17 $11\n" in out and "\n1 $1\n" in out and "frame " in out
    prof = out.split("> profile 300\n")[1]
    assert prof.startswith("profile 30") and "$%04X" % SUB in prof and "calls" in prof
    assert "lines (the routine" in prof and "(start)" in prof
    assert "watch LO[-HI] [r|w|rw] [if EXPR]" in out


def test_a_script_file_and_errors(capsys, loop, write):
    script = write("s.jh", b"# a comment\nstep 2 ; regs\n\nbreak 1100 # trailing\nrun 50000\n")
    code, out, _ = debugs(capsys, loop, extra=("--script", script))
    assert code == 0 and "> regs\n" in out and "break $1100\n" in out
    for bad, msg in [
        ("frob", "unknown command"),
        ("step 0", "at least 1"),
        ("step x", "bad count"),
        ("break", "break ADDR"),
        ("break zz", "bad address"),
        ("break 10000", "out of range"),
        ("watch", "watch LO"),
        ("watch 0400 x", "watch LO[-HI] [r|w|rw]"),
        ("watch 0400 r w", "watch LO[-HI] [r|w|rw]"),
        ("watch 0400 if q", "unknown name"),
        ("until", "until ADDR"),
        ("seek", "seek CYCLE"),
        ("seek x", "bad cycle"),
        ("mem", "mem ADDR"),
        ("who", "who ADDR"),
        ("print", "print EXPR"),
        ("delete 1234", "no breakpoint"),
    ]:
        code, _, err = debugs(capsys, loop, bad)
        assert code == 1 and msg in err, (bad, err)


def test_read_and_read_write_watches(capsys, loop):
    code, out, err = debugs(
        capsys,
        loop,
        "watch 0400 r; breaks; c; unwatch",
        "watch 0400-0401 RW if value == 2 && addr == $401; w 0400 w; breaks; c; c",
    )
    assert code == 0, err
    assert "> breaks\nwatch $0400 r\n" in out
    assert "watch $0400 read $01 by $1200\n  %04X  8D 01 04" % LEAF_STORE in out
    assert "watch $0400-$0401 rw if value == 2 && addr == $401\nwatch $0400 w\n" in out
    assert "watch $0400 = $02 (was $01) by $1003\n" in out
    assert "watch $0401 = $02 (was $01) by $1203\n" in out


def test_seek_and_back_print_where_they_land(capsys, loop):
    code, out, _ = debugs(capsys, loop, "step 3; seek 339714; back 100; run 1f; seek 339720")
    assert code == 0
    assert "> seek 339714\nback\n" in out and "> back 100\nstart\n" in out
    assert "limit\n" in out and out.rstrip().split("\n")[-1].count("cycle 339720")


def test_a_frame_is_a_video_frame_whatever_the_checkpoint_interval(capsys, loop):
    cmds = "run 2f; profile; regs"
    plain = debugs(capsys, loop, cmds)
    assert plain[0] == 0 and "limit\n" in plain[1]
    assert debugs(capsys, loop, cmds, extra=("--interval", "1000")) == plain


def test_load_errors_and_options(capsys, write, loop):
    assert main(["debug", write("x.bin", b"\x60"), "--base", "1000", "--stub"]) == 1
    assert "debug needs" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["debug", loop, "--stub", "--frames", "0", "--do", "regs"])
    assert "--frames" in capsys.readouterr().err
    path = write("b.prg", prg(0x0801, BASIC))
    code = main(["debug", path, "--stub", "--interval", "100", "--do", "regs"])
    assert code == 0 and "  %04X  EE 20 D0" % SYS in capsys.readouterr().out


def test_interactive_reads_stdin(capsys, loop, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("step\nfrob\nregs; beam\nquit\nstep\n"))
    code = main(["debug", loop, "--base", "1000", "--entry", "1000", "--stub"])
    out, err = capsys.readouterr()
    assert code == 0 and "unknown command" in err and out.count("A=") == 3 and "frame" in out
    monkeypatch.setattr("sys.stdin", io.StringIO("step\n"))
    assert main(["debug", loop, "--base", "1000", "--entry", "1000", "--stub"]) == 0


def test_help_lists_debug(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "{dis,xref,find,info,hex,trace,debug," in out and "    debug " in out
    with pytest.raises(SystemExit):
        main(["debug", "--help"])
    assert "--stub" in capsys.readouterr().out
    assert debug.commands("a; b # c\n\n d") == ["a", "b", "d"]


def test_who_shows_the_value_an_io_store_stored(capsys, write):
    path = write("banked.bin", assemble(BANKED))
    code, out, err = debugs(capsys, path, "step 10; who d020")
    assert code == 0, err
    assert "who $D020: cpu at $1014 (op $8D)" in out
    assert "$1002  $F0 -> $05  vic    cpu" in out and "$100B  $FF -> $09  ram    cpu" in out
    assert "$1014  $F5 -> $0E  vic    cpu" in out
    path = write("sid.bin", assemble(SID_STORES))
    code, out, err = debugs(capsys, path, "step 10; who d418")
    assert code == 0, err
    assert "$1002  -- -> $0F  sid    cpu" in out and "$100B  $FF -> $07  ram    cpu" in out


@needs_roms
def test_a_booted_session(capsys, write):
    path = write("b.prg", prg(0x0801, BASIC))
    code = main(["debug", path, "--do", "watch d020; run; who d020; dis e5cd 1"])
    out = capsys.readouterr().out
    assert code == 0
    assert "watch $D020" in out and "by $%04X" % SYS in out and "E5CD" in out
    assert "who $D020: cpu at $%04X (op $EE)" % SYS in out
