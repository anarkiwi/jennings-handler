"""Display a raw image, including the initial frame and its setup stores."""

import json

from asm import assemble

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
