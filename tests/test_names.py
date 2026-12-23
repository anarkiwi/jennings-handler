"""C64 system symbols follow the selected CPU and its mapped storage."""

from asm import assemble
from test_session import stub

from jennings_handler.cli import main
from jennings_handler.debug import Debugger
from jennings_handler.live import listing


def test_routine_mapping():
    session = stub(
        {0x1000: ["LDA #$34", "STA $01", "JSR $A474", "JMP $EA87", "JSR $FF9F", "STA $A474"]}
    )
    debugger = Debugger(session)
    names = debugger.notes
    rows = list(listing(names, 0x1004, 4))
    assert "JSR BASIC_READY" in rows[0]
    assert "JMP KERNAL_SCNKEY" in rows[1]
    assert "JSR SCNKEY" in rows[2]
    assert "STA $A474" in rows[3]
    session.step(2)
    assert "JSR $A474" in next(listing(names, 0x1004, 1))
    debugger.run("break BASIC_READY")
    assert session.breaks[None, 0xA474].mapping == "rom"
    session.back()
    assert "BASIC_READY:" in next(listing(names, 0xA474, 1))


def test_vector_precedence():
    names = Debugger(stub({0x1000: ["STA $0314", "STX $0315"]})).notes
    rows = list(listing(names, 0x1000, 2))
    assert "STA CINV" in rows[0] and "STX CINV_HI" in rows[1]
    assert names.expand("@CINV") == "0x314"
    names.label(0x0314, "irq")
    names.label(0x0800, "CINV_HI")
    rows = list(listing(names, 0x1000, 2))
    assert "STA irq" in rows[0] and "STX $0315" in rows[1]
    assert names.expand("@CINV_HI") == "0x800"
    assert sorted(names.visible()) == [("CINV_HI", 0x800), ("irq", 0x314)]
    names.session.cpu = 8
    assert names.lookup("CINV") is None


def test_vector_source(write, capsys):
    path = write("vectors.bin", assemble({0x1000: ["STA $0300", "STX $0301", "RTS"]}))
    args = ["dis", path, "--base", "1000", "--entry", "1000", "--ram-vectors"]
    assert main([*args, "--source", "--check"]) == 0
    source = capsys.readouterr().out
    assert "sta IERROR" in source and "stx IERROR_HI" in source
    assert main([*args, "-D", "handler=0300"]) == 0
    out = capsys.readouterr().out
    assert "STA handler" in out and "STX IERROR_HI" in out
    assert main(["xref", path, "IERROR_HI", *args[2:]]) == 0
    xrefs = capsys.readouterr().out
    assert "0301  1003" in xrefs and "0300  1000" not in xrefs
    assert main([*args, "--space", "1541"]) == 1
    assert "--ram-vectors needs a C64 RAM image" in capsys.readouterr().err
