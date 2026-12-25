"""Live disassembly follows recorded execution and the machine's current mapping."""

import argparse
import io
import json

import pytest
from asm import assemble
from test_debug import debugs
from test_media import crossing, session
from test_session import LOOP, needs_roms, stub

from jennings_handler import debug
from jennings_handler.cli import main
from jennings_handler.live import listing, ram_annotations, ram_notes
from jennings_handler.session import Session, SessionError


@pytest.fixture(name="loop")
def fixture_loop(write):
    return write("loop.bin", assemble(LOOP))


def test_fetched_operands_survive_self_modification_and_rewind():
    s = stub({0x1000: ["LDA #$15", "INC $1001", "JMP $1000"]})
    d = debug.Debugger(s, out=io.StringIO())
    d.run("label 1000 loop")
    d.run("comment loop patched operand")
    d.run("live 3")
    d.run("step 3")
    digest = s.m.digest()
    text = d.out.getvalue()
    assert "< 1000  A9 15     LDA #$15  ; cycle" in text
    assert "> 1000  A9 16     LDA #$16  loop:  ; patched operand" in text
    assert "JMP loop" in text
    d.run("back 2")
    rows = list(listing(d.notes, 0x1000, 3, live=True))
    assert len(rows) == 4 and rows[0].startswith("< 1000  A9 15")
    assert "A9 15" in rows[1] and "patched operand" in rows[1]
    d.run("step 2")
    assert s.m.digest() == digest
    d.run("live off")
    assert not d.window


def test_breakpoints_symbols_and_export(capsys, write, loop, tmp_path):
    acme = write("demo.sym", b"counter = $0400\nsub = $1100\n")
    vice = write("demo.lbl", b"al C:1200 .copy\nal 001203 .store\n")
    outpath = tmp_path / "out.lbl"
    table = tmp_path / "out.sym"
    path = tmp_path / "annotations.json"
    code, out, err = debugs(
        capsys,
        loop,
        "break sub if cpu(@counter) == 1; breaks; run; delete sub; until copy",
        "label 0401 result; watch counter-result w if addr == @result; run",
        "print @store; mem result 1; who result; comment copy write result",
        f"save {path}; export {outpath}; export {table} acme",
        extra=("--symbols", acme, "--symbols", vice, "--live", "2"),
    )
    assert code == 0, err
    assert "break $1100 [ram]" in out and "sub:  [ram break]" in out
    assert "done\n" in out and "LDA counter  copy:" in out
    assert "watch $0401 = $01" in out and "who $0401: cpu at $1203" in out
    assert "4611 $1203" in out and "cpu 0401  01  result" in out
    assert "al C:1200 .copy" in outpath.read_text() and "store = $1203" in table.read_text()
    code, out, err = debugs(capsys, loop, "dis copy 2; symbols", extra=("--annotations", str(path)))
    assert code == 0, err
    assert "LDA counter  copy:  ; write result" in out and "result = $0401" in out
    code, out, err = debugs(capsys, loop, f"symbols {outpath}; break copy; run; load {path}; regs")
    assert code == 0, err
    assert "break $1200" in out and "write result" in out


def test_live_observes_mapping_and_unreadable_bytes_without_io_side_effects():
    s = stub({0x1000: ["LDA #$34", "STA $01", "NOP"]})
    d = debug.Debugger(s, out=io.StringIO())
    s.m.ram[0xD400] = 0xEA
    s.m.ram[0xE000] = 0xE8
    d.run("label e000 kernal")
    d.run("comment e000 ROM entry")
    digest = s.m.digest()
    assert "<unreadable>" in next(listing(d.notes, 0xD400, 1))
    assert "kernal:" in next(listing(d.notes, 0xE000, 1))
    assert s.m.digest() == digest
    s.step(2)
    assert "E000  E8        INX" in next(listing(d.notes, 0xE000, 1))
    assert "kernal" not in next(listing(d.notes, 0xE000, 1))
    assert "NOP" in next(listing(d.notes, 0xD400, 1))
    d.run("label e000 under")
    s.back()
    assert "kernal:  ; ROM entry" in next(listing(d.notes, 0xE000, 1))
    assert s.mapping(0) == "port"


@needs_roms
def test_cartridge_label_guards_against_the_same_pc_in_another_bank():
    s = session(crossing(), "cross.crt")
    s.run_to(0x8009)
    d = debug.Debugger(s, out=io.StringIO())
    d.run("label 800b switch")
    d.run("region 8020-8021 bytes")
    d.run("break switch")
    d.run("run")
    assert s.pc == 0x800B and s.bank() == 0
    d.run("step")
    assert s.bank() == 1 and "switch:" not in next(listing(d.notes, 0x800B, 1))
    assert not list(d.notes.extents())
    d.run("label 800b transfer")
    d.run("run")
    assert s.pc == 0x800B and s.bank() == 0
    d.run("until transfer")
    assert s.pc == 0x800B and s.bank() == 1
    s.back(2)
    assert s.bank() == 0 and "switch:" in next(listing(d.notes, 0x800B, 1))
    assert next(d.notes.extents()).start == 0x8020


def test_storage_validation_and_editing(tmp_path):
    d = debug.Debugger(stub(), out=io.StringIO())
    d.run("label 1000 entry")
    d.run("comment entry some text")
    path = tmp_path / "bad.json"
    for row in (
        [None, "invalid", 123, "bar"],
        [None, "ram", 65536, "bar"],
        [None, "ram", 3, "bad label"],
    ):
        path.write_text(json.dumps({"schema": 1, "labels": [row], "comments": []}))
        with pytest.raises(debug.CommandError):
            d.run(f"load {path}")
        assert d.addr("entry") == 0x1000
    d.run("comment entry")
    d.run("label entry")
    assert not d.notes.comments and not d.notes.symbols
    for cmd in (
        "print @missing",
        "load",
        "save",
        "label",
        "comment",
        "export foo other",
        "live 2 3",
        f"symbols {path}",
    ):
        with pytest.raises(debug.CommandError):
            d.run(cmd)


def test_opcode_patch_changes_instruction_boundaries_and_seek_forgets_it():
    s = stub({0x1000: ["LDA #$42", "LDA #$EA", "STA $1000", "JMP $1000"]})
    d = debug.Debugger(s, out=io.StringIO())
    d.run("step 4")
    rows = list(listing(d.notes, s.pc, 4, live=True))
    assert rows[0].startswith("< 1000  A9 42     LDA #$42")
    assert rows[4].startswith("> 1000  EA        NOP") and rows[5].startswith("  1001")
    d.run("seek 0")
    rows = list(listing(d.notes, s.pc, 4, live=True))
    assert len(rows) == 4 and rows[0].startswith("> 1000  A9 42") and rows[1].startswith("  1002")


def test_typed_regions_survive_reload_and_export_to_dejennings(tmp_path):
    d = debug.Debugger(stub(), out=io.StringIO())
    saved, exported = tmp_path / "project.json", tmp_path / "extents.json"
    d.run("label 1100 target")
    d.run("region 1007-1008 code calls")
    d.run("region 1000-1005 bytes start")
    d.run("region 100a-100b words data")
    d.run(f"save {saved}")
    d.run("unregion 1008")
    assert not d.notes.at(d.notes.key(0x1007))
    d.run(f"load {saved}")
    d.run("region")
    d.run("live 2")
    d.run("dis 1006 4")
    d.run("dis 100b 1")
    d.run(f"export {exported} extents")
    out = d.out.getvalue()
    assert "$1007-$1008 code calls" in out
    assert "> 1000  A2 00     LDX #$00  start:" in out
    assert "1002  E8        .byte $E8" in out
    assert "1006  20        .byte $20" in out
    assert "1007  00 11     .word $1100  ; code -> target" in out
    assert "100A  02 10     .word $1002" in out
    assert "100B  10        .byte $10" in out
    assert json.loads(exported.read_text())[1] == {
        "start": 0x1007,
        "end": 0x1009,
        "kind": "code",
        "name": "calls",
        "stride": 2,
        "high": None,
    }


def test_region_guards_and_pointer_wrap():
    s = stub()
    s.m.ram[0x3000:0x3002] = b"\xff\xff"
    d = debug.Debugger(s, out=io.StringIO())
    d.run("region 3000-3001 rts")
    assert "rts -> $0000" in next(listing(d.notes, 0x3000, 1))
    for cmd in (
        "region 3001-3003 bytes",
        "region 2fff-3000 vector",
        "region 8000-8002 words",
        "region 9fff-c001 bytes",
        "region 3000 unknown",
        "unregion",
        "unregion 1000",
    ):
        with pytest.raises(debug.CommandError):
            d.run(cmd)


def test_static_listing_uses_the_exported_regions(capsys, write, tmp_path):
    path = write("table.bin", bytes.fromhex("60 3412 7856"))
    target = str(tmp_path / "data.json")
    code, _, err = debugs(capsys, path, f"region 1001-1004 words table; export {target} extents")
    assert code == 0, err
    assert main(["dis", path, "--base", "1000", "--entry", "1000", "--extents", target]) == 0
    out = capsys.readouterr().out
    assert "table:" in out and ".word $1234" in out and ".word $5678" in out


def test_assembler_symbols(tmp_path):
    d = debug.Debugger(stub(), out=io.StringIO())
    symbols = tmp_path / "player.dbg"
    symbols.write_text('version\tmajor=2,minor=0\nsym\tid=0,name="player",val=0x1000,type=lab\n')
    d.run(f"symbols {symbols}")
    symbols.write_text(
        '<C64debugger version="1.0"><Labels>Default,$1003,play</Labels></C64debugger>'
    )
    d.run(f"symbols {symbols}")
    target = tmp_path / "demo.asm"
    d.run(f"export {target} kickass")
    assert target.read_text() == ".label play = $1003\n.label player = $1000\n"
    other = debug.Debugger(stub(), out=io.StringIO())
    other.run(f"symbols {target}")
    assert other.addr("play") == 0x1003 and other.addr("player") == 0x1000
    d.run("label 1005 local.test")
    with pytest.raises(debug.CommandError, match="flat label"):
        d.run(f"export {target} kickass")
    symbols.write_text('version\tmajor=2,minor=0\nsym\tid=1,name="broken",val=?,type=lab\n')
    with pytest.raises(debug.CommandError, match="invalid debug"):
        d.run(f"symbols {symbols}")


def test_project_listing(write, tmp_path, capsys):
    path = write("demo.prg", bytes.fromhex("0010 ad0410 60 3412"))
    project = tmp_path / "notes.json"
    d = debug.Debugger(stub(), out=io.StringIO())
    d.run("label 1000 begin")
    d.run("comment begin read <table>")
    d.run("region 1004-1005 words table")
    d.run("comment 1003 finish")
    d.run("label 1004 table.alias")
    d.run("label e000 rom_only")
    d.run(f"save {project}")
    args = ["dis", path, "--annotations", str(project), "--entry", "begin"]
    assert main([*args, "--html"]) == 0
    page = capsys.readouterr().out
    assert 'LDA <a href="#s0-1004">table</a>' in page
    assert "read &lt;table&gt;" in page and "finish" in page and "table.alias" in page
    assert "rom_only" not in page
    assert main([*args, "--source", "--check"]) == 0
    source = capsys.readouterr().out
    assert ".word $1234" in page and "lda table" in source
    project.write_text("{}")
    assert main(args) == 1
    assert "invalid annotations" in capsys.readouterr().err


def test_console_on_a_running_machine(tmp_path, capsys):
    s = stub()
    s.step(2)
    path = tmp_path / "notes.json"
    ram_notes({0x1000: "main"}, {0x1000: "frame loop"}, [(0x3000, 0x3004, "words")]).save(path)
    parser = argparse.ArgumentParser()
    debug.console_options(parser)
    cycle = s.cycle
    args = parser.parse_args(["--annotations", str(path), "--do", "dis main 1; region; step; back"])
    assert debug.console(Session(s.m), args) == 0
    out = capsys.readouterr().out
    assert "main:  ; frame loop" in out and "3000" in out
    assert f"cycle {cycle}" in out.splitlines()[-1]
    names, comments, regions = ram_annotations(path)
    assert (names[0x1000], comments[0x1000]) == ("main", ["frame loop"])
    assert [(r.start, r.end, r.kind) for r in regions] == [(0x3000, 0x3004, "words")]


def test_console_takes_notes_unless_a_file_is_named(tmp_path, capsys):
    s = stub()
    notes = ram_notes({0x1000: "main"}, {0x1000: "loop"}, [(0x3000, 0x3004, "words")])
    path = tmp_path / "named.json"
    ram_notes({0x1000: "saved"}).save(path)
    parser = argparse.ArgumentParser()
    debug.console_options(parser)
    edit = ["--do", "label 1000 renamed; unregion 3000; region; dis 1000 1"]
    assert debug.console(Session(s.m), parser.parse_args(edit), notes=notes) == 0
    out = capsys.readouterr().out
    assert "renamed:  ; loop" in out and "$3000" not in out
    assert [name for _, name in notes.symbols] == ["main"]
    assert [r.start for spans in notes.regions.values() for r in spans] == [0x3000]
    args = parser.parse_args(["--annotations", str(path), "--do", "dis 1000 1; region"])
    assert debug.console(Session(s.m), args, notes=notes) == 0
    out = capsys.readouterr().out
    assert "saved:" in out and "loop" not in out and "$3000" not in out


@pytest.mark.parametrize(
    "notes",
    [
        ({0x1000: "2bad"},),
        ({0x1000: "same", 0x1001: "same"},),
        ({}, {0x1000: "two\nlines"}),
        ({}, {}, [(0x3000, 0x3003, "words")]),
    ],
)
def test_invalid_ram_notes(notes):
    with pytest.raises(SessionError):
        ram_notes(*notes)
