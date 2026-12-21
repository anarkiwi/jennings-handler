"""Display a raw image, including the initial frame and its setup stores."""

import json

from asm import assemble
from test_run import needs_roms

from jennings_handler import load, run
from jennings_handler.cli import main


def test_display(capsys, write, tmp_path):
    binary = assemble(
        {
            0x1000: [
                "SEI",
                "LDA #$1B",
                "STA $D011",
                "LDA #$08",
                "STA $D016",
                "LDA #$18",
                "STA $D018",
                "LDA #$01",
                "STA $0400",
                "LDA #$80",
                "STA $2008",
                "LDA #$05",
                "STA $D800",
                "JMP $101F",
            ]
        }
    )
    path = write("display.bin", binary)
    png = tmp_path / "out.png"
    argv = ["display", path, "--stub", "--base", "1000", "--entry", "1000", "--pixel", "0", "0"]
    assert main([*argv, "--json", "--png", str(png)]) == 0
    data = json.loads(capsys.readouterr().out)
    pixel = data["pixels"][0]
    assert pixel["colour"] == 5
    assert pixel["sources"]["charset"]["writer"]["pc"] == 0x1017
    assert pixel["sources"]["screen"]["value"] == 1
    assert data["changes"][0]["addr"] == 0xD011
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert main(argv) == 0
    assert "charset ram $2008 = $80 from $1017" in capsys.readouterr().out
    assert main([*argv, "--frames", "0"]) == 1
    assert "positive" in capsys.readouterr().err


@needs_roms
def test_display_and_why_share_launch_and_pixel_history(capsys, write):
    program = assemble(
        {
            0x1000: [
                "SEI",
                "LDA #$1B",
                "STA $D011",
                "LDA #$08",
                "STA $D016",
                "LDA #$18",
                "STA $D018",
                "LDA #$00",
                "STA $0400",
                "LDA #$FF",
                "STA $2000",
                "LDA $DC00",
                "STA $D800",
                "JMP $1020",
            ]
        }
    )
    path = write("joystick.prg", b"\x00\x10" + program)
    options = [path, "--entry", "1000", "--joy", "0:2:left", "--json"]
    for n in ("1", "3"):
        args = [*options, "--frames", n]
        assert main(["display", *args, "--pixel", "0", "0"]) == 0
        display = json.loads(capsys.readouterr().out)
        assert main(["why", *args, "pixel:0,0"]) == 0
        why = json.loads(capsys.readouterr().out)["pixel"]
        assert dict(display["pixels"][0], frame=display["frame"]) == why
        assert why["colour"] == 11
        assert why["sources"]["charset"]["writer"]["pc"] == 0x1017
        assert display["changes"][0]["cycle"] < display["cycle"]


@needs_roms
def test_replay_across_commands(write, tmp_path, capsys):
    program = bytes.fromhex("78 a9 0f 8d 18 d4 8d 21 d0 4c 09 10")
    path = write("sync.prg", b"\x00\x10" + program)
    args = [path, "--entry", "1000", "--frames", "2"]
    dest = str(tmp_path / "snapshot")
    assert main(["dis", *args, "--run", "--pixel", "0", "0", "--save", dest]) == 0
    listing = capsys.readouterr().out
    assert "STA SID_MODE_VOL" in listing and "STA VIC_BGCOL0" in listing
    assert main(["display", *args, "--pixel", "0", "0", "--json"]) == 0
    frame = json.loads(capsys.readouterr().out)
    assert main(["why", dest, "pixel:0,0", "--json"]) == 0
    pixel = json.loads(capsys.readouterr().out)["pixel"]
    assert pixel == dict(frame["pixels"][0], frame=frame["frame"])
    assert pixel["colour"] == 15
    img = load(path)
    img.entry(0x1000, "entry")
    writes = []
    run.stages(img, 2, bus=lambda _, rows: writes.extend(rows[rows["target"] != 0]))
    assert len(writes) == 2
    sid, vic = writes[0], writes[1]
    (change,) = frame["changes"]
    assert all(vic[key] == change[key] for key in ("cycle", "addr", "pc", "value"))
    init, _ = run.sid_writes(img, 1, frame_pc=0x1009, absolute=True, detail=True, include_init=True)
    ((clock, reg, value, pc, _),) = init
    # The SID clock is the PHI1 following the PHI2 bus transfer.
    assert (clock, 0xD400 + reg, value, pc) == (
        sid["cycle"] + 1,
        sid["addr"],
        sid["value"],
        sid["pc"],
    )
