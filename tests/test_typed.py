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


DISPLAY = """
*=$080d
    sei
    lda #$18
    sta $d018
    lda #{ctrl}
    sta $d011
    lda #0
    sta $d016
    ldx #2
copy lda message,x
    sta {dest},x
    dex
    bpl copy
    lda #1
    sta $2000
    sta $07e7
    sta $07e8
    sta $27ff
    sta $2800
    sta $3f3f
    sta $3f40
end jmp end
message !byte 1,2,3
"""


@pytest.mark.parametrize(
    "ctrl,dest", [(0x10, "$0400"), (0x30, "$0400"), (0x10, "$d800"), (0, "$0400")]
)
def test_video_roles_require_visible_data_bytes(write, capsys, tmp_path, ctrl, dest):
    body, sym = acme.assemble(DISPLAY.format(ctrl=ctrl, dest=dest))
    path = write("display.prg", prg(0x801, BASIC[:12] + body))
    args = "dis", path, "--run", "--frames", "1"
    saved = str(tmp_path / "saved")
    status, out, err = run_main(capsys, *args, "--save", saved)
    assert status == 0, err
    assert ("screen matrix" in out) == (ctrl in (0x10, 0x30) and dest == "$0400"), out
    for addr, role, present in [
        (sym["message"], "screen text source", ctrl == 0x10 and dest == "$0400"),
        (0x07E7, "screen text", ctrl == 0x10),
        (0x07E8, "screen text", False),
        (0x2000, "character set", ctrl == 0x10),
        (0x27FF, "character set", ctrl == 0x10),
        (0x2800, "character set", False),
        (0x3F3F, "bitmap at", ctrl == 0x30),
        (0x3F40, "bitmap at", False),
    ]:
        status, why, err = run_main(capsys, "why", saved, f"{addr:04x}")
        assert status == 0, err
        assert (role in why) == present, (addr, why)
    status, _, err = run_main(capsys, *args, "--source", "--check")
    assert status == 0, err


INLINE = """
*=$080d
start jsr take
payload !byte $ea,$ea,$ea,0
resume inc $d020
end jmp end
take pla
    sta $fb
    pla
    sta $fc
    ldy #0
scan inc $fb
    bne fetch
    inc $fc
fetch lda ($fb),y
    bne scan
    lda $fc
    pha
    lda $fb
    pha
    rts
"""


@pytest.mark.parametrize("options", [(), ("--run", "--frames", "1")])
@pytest.mark.parametrize("nested", [False, True])
def test_inline_scan_preserves_code_boundaries_in_the_listing(write, capsys, options, nested):
    code = (
        INLINE.replace("fetch lda ($fb),y", "fetch jsr read") + "read lda ($fb),y\n     rts\n"
        if nested
        else INLINE
    )
    body, sym = acme.assemble(code)
    path = write("scan.prg", prg(0x801, BASIC[:12] + body))
    args = "dis", path, *options
    status, out, err = run_main(capsys, *args)
    assert status == 0, err
    rows = {line[:4]: line for line in out.splitlines()}
    assert ".byte" in rows[f"{sym['payload']:04X}"]
    assert "INC" in rows[f"{sym['resume']:04X}"]
    status, _, err = run_main(capsys, *args, "--source", "--check")
    assert status == 0, err
