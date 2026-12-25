"""Compare active windows and trace a changing display through the program replay."""

import json
import os

import numpy as np
import pytest
from jennings import acme
from vagrant_moses import raster, video
from vagrant_moses.machine import Machine
from vice_driver.display import parse_display_response
from vice_driver.vice import Vice

from test_cli import run_main

from jennings_handler import scanout

PROGRAM = """
*=$c000
    sei
    lda #$35
    sta $01
    lda #3
    sta $dd02
    sta $dd00
    lda #$18
    sta $d018
    lda #$1d
    sta $d011
    lda #$0b
    sta $d016
    lda #6
    sta $d021
    lda #1
    sta $d015
    sta $d800
    lda #5
    sta $d027
    lda #40
    sta $d000
    lda #60
    sta $d001
    lda #$c0
first sta $07f8
    lda #$ff
pattern sta $3000
    lda #$80
glyph sta $2000
wait bit $d011
    bpl wait
low bit $d011
    bmi low
    lda #110
again cmp $d012
    bne again
    lda #$c1
second sta $07f8
    lda #150
    sta $d001
    lda #80
    sta $d000
    lda #2
    sta $d027
last bit $d011
    bpl last
stop jmp stop
"""


def _scene(ntsc):
    code, labels = acme.assemble(PROGRAM)
    memory = {
        0xC000: bytes(code),
        0x400: bytes(1000),
        0x2000: bytes([0x44]) * 8,
        0x3000: bytes([0xAA]) * 64 + bytes([0xF0]) * 64,
    }
    m = Machine(ntsc=ntsc, backend="native")
    for a, data in memory.items():
        m.ram[a : a + len(data)] = data
    m.reset(0xC000)
    return m, memory, labels


@pytest.mark.parametrize("ntsc", [False, True])
def test_sprite_reuse(ntsc):
    m, _, labels = _scene(ntsc)
    frame = video.render(raster.capture(m))
    assert frame.pixels[2, 3] == 1
    for x, y, addr, label in [(16, 10, 0x3000, "first"), (56, 100, 0x3040, "second")]:
        src = frame.pixel(x, y)["sources"]
        assert src["sprite"]["address"] == addr
        assert src["pointer"]["writer"]["pc"] == labels[label]


def test_screen_sources():
    machine, _, labels = _scene(False)
    trace = raster.capture(machine)
    frame = video.render(trace)
    evidence = scanout.Evidence(
        partial=trace, start=trace.start, end=trace.start + trace.timing.cycles_per_frame
    )
    context = evidence.screen()
    pixels = bytes.fromhex(context["pixels"])
    for x, y, site in ((16, 10, "first"), (56, 100, "second")):
        pixel = frame.pixel(x, y)
        offset = scanout.WIDTH * y + x
        assert pixels[offset] == pixel["colour"]
        for role, source in pixel["sources"].items():
            runs = context["sources"][role]
            row = next(r for r in reversed(runs) if r[0] <= offset)
            assert row[1:4] == [source["device"], source["address"], source["value"]]
            if role == "pointer":
                assert row[4:] == [source["writer"]["cycle"], "cpu", labels[site]]
    evidence.end = trace.start
    hidden = evidence.screen()
    assert not hidden["sources"] and bytes.fromhex(hidden["pixels"]) == bytes([255]) * 64000
    assert scanout.Evidence().screen() is None


@pytest.mark.skipif(
    not os.getenv("VICE_SCANOUT"), reason="set VICE_SCANOUT to the headless x64sc Docker image"
)
@pytest.mark.parametrize("ntsc", [False, True])
def test_vice_scroll_and_multiplex(ntsc):
    m, memory, labels = _scene(ntsc)
    memory[0xD800] = bytes(1000)
    opts = ("-ntsc" if ntsc else "-pal", "-VICIIborders", "3")
    with Vice(
        image=os.environ["VICE_SCANOUT"],
        extra=opts,
        warp=False,
        publish_address=os.getenv("VICE_PUBLISH_ADDRESS"),
        entrypoint="x64sc",
    ) as v:
        assert v.run_until(0, 0xE5CD, 5)
        for a, data in memory.items():
            v.mon.mem_set(a, data, side_effects=True)
        v.set_registers(0, pc=0xC000)
        assert v.run_until(0, labels["stop"], 5)
        snap = parse_display_response(v.mon.display_get())
    x, y = snap.x_offset, snap.y_offset
    bitmap = np.frombuffer(snap.bitmap, np.uint8).reshape(snap.debug_height, -1)
    assert snap.debug_height == (263 if ntsc else 312)
    np.testing.assert_array_equal(
        video.render(raster.capture(m)).pixels, bitmap[y : y + 200, x : x + 320]
    )


SPLIT = """
*=$c000
    sei
    lda #$18
    sta $d018
    lda #8
    sta $d016
    lda #0
    tax
fill sta $0400,x
    sta $0500,x
    sta $0600,x
    sta $0700,x
    inx
    bne fill
    lda #$80
pattern sta $2000
loop bit $d011
    bpl loop
    lda #$3b
    sta $d011
low bit $d011
    bmi low
    lda #121
split cmp $d012
    bne split
    lda #$1b
    sta $d011
    jmp loop
"""


def test_raster_roles(capsys, write, tmp_path):
    code, labels = acme.assemble(SPLIT)
    path = write("split.prg", b"\x00\xc0" + bytes(code))
    options = [path, "--entry", "c000", "--frames", "4"]
    saved = str(tmp_path / "saved")
    status, out, err = run_main(
        capsys, "dis", *options, "--run", "--pixel", "0", "0", "--save", saved
    )
    assert status == 0, err
    assert "VIC charset ram $2000" in out and "VIC bitmap ram $2000" in out
    assert "pixel (0,0) bitmap $2000" in out
    status, page, err = run_main(capsys, "dis", *options, "--run", "--pixel", "0", "0", "--html")
    assert status == 0, err
    site = f"s0-{labels['pattern']:04X}"
    assert f'written by <a href="#{site}">' in page and f'id="{site}" class="run"' in page
    status, out, err = run_main(capsys, "info", *options, "--run", "--pixel", "0", "0", "--json")
    assert status == 0, err
    record = json.loads(out)["header"]["raster"]
    src = record["pixels"][0]["sources"]["bitmap"]
    assert src["writer"]["pc"] == labels["pattern"]
    assert src["cycle"] > src["writer"]["cycle"]
    assert any(r["role"] == "bitmap" and r["last_line"] == 120 for r in record["regions"])
    for query in ("2000", f"pc:{labels['pattern']:04X}"):
        status, out, err = run_main(capsys, "why", saved, query)
        assert status == 0, err
        assert "VIC charset ram $2000" in out and "VIC bitmap ram $2000" in out
    status, out, err = run_main(capsys, "why", saved, "pixel:0,0", "--json")
    assert status == 0 and json.loads(out)["pixel"] == record["pixels"][0], err
    status, out, err = run_main(capsys, "why", *options, "pixel:0,0")
    assert status == 0 and f"written by ${labels['pattern']:04X}" in out, err
    status, out, err = run_main(capsys, "info", *options, "--run")
    assert status == 0 and "VIC bitmap ram $2000" in out, err


def test_pixel_bounds_and_no_scan(write, capsys):
    path = write("jam.prg", bytes.fromhex("00 c0 02"))
    args = [path, "--entry", "c000", "--frames", "1"]
    for coords in [("0", "0"), ("320", "0")]:
        status, _, err = run_main(capsys, "info", *args, "--run", "--pixel", *coords)
        assert status == 1 and "outside" in err
    status, _, err = run_main(capsys, "info", *args, "--pixel", "1", "1")
    assert status == 1 and "--pixel needs --run" in err


def test_replay_inactive_data_and_cached_layout(write, capsys):
    code, labels = acme.assemble("""
*=$c000
    sei
    lda #$18
    sta $d018
    lda #$1b
    sta $d011
    lda #$80
unused sta $27ff
shown sta $0400
end jmp end
""")
    path = write("steady.prg", b"\x00\xc0" + bytes(code))
    args = [path, "--entry", "c000", "--frames", "5"]
    status, out, err = run_main(capsys, "info", *args, "--run", "--json")
    assert status == 0, err
    record = json.loads(out)
    assert any(r["last_frame"] > r["frame"] for r in record["header"]["raster"]["regions"])
    assert "VIC screen text ram $0400" in record["notes"][f"${labels['shown']:04X}"]
    assert not any("VIC charset" in s for s in record["notes"].get(f"${labels['unused']:04X}", []))


def test_invalid_display_mode_has_no_text_or_bitmap_roles(write, capsys):
    path = write("black.prg", bytes.fromhex("00 c0 78 a9 7b 8d 11 d0 4c 06 c0"))
    status, out, err = run_main(
        capsys, "info", path, "--entry", "c000", "--run", "--frames", "3", "--json"
    )
    assert status == 0, err
    record = json.loads(out)
    assert not record["header"]["raster"]["regions"]
