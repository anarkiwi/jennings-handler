"""End-to-end access evidence from a generated program and its snapshots."""

import pytest
from conftest import BASIC, prg
from jennings import acme
from test_cli import run_main

PROGRAM = """
* = $080d
    sei
    ldx #2
    ldy #0
next lda pointers,x
    sta $fb
    lda pointers+1,x
    sta $fc
    lda ($fb),y
    eor #1
    sta $0400,x
    sta $d800,x
    dex
    dex
    bpl next
    lda #1
    sta $d015
    lda #$80
    sta $07f8
    sta $2000
end jmp end
pointers !word $3000,$3100
"""


@pytest.mark.parametrize("options", [(), ("--stages",)])
def test_pointer_rows(write, capsys, tmp_path, options):
    body, labels = acme.assemble(PROGRAM)
    path = write("pointers.prg", prg(0x801, BASIC[:12] + body))
    dest = str(tmp_path / "saved")
    args = "dis", path, "--run", "--frames", "1", *options
    status, out, err = run_main(capsys, *args, "--save", dest)
    assert status == 0, err
    assert ".word $3000" in out and "pointer word for ($FB),Y" in out
    assert "colour RAM" in out
    for addr, reason in [
        (labels["pointers"] + 3, "pointer word for ($FB),Y"),
        (0x400, "screen matrix"),
        (0xD800, "colour RAM"),
        (0x2000, "sprite 0 data via $07F8"),
    ]:
        status, out, err = run_main(capsys, "why", dest, f"{addr:04X}")
        if options and addr == 0x2000:
            assert "sprite 0 data" not in out
        else:
            assert status == 0 and reason in out, (err, out)
    status, _, err = run_main(capsys, *args, "--source", "--check")
    assert status == 0, err
