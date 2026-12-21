"""Exercise debugger stops without bundling the demo."""

import json
import os
from pathlib import Path

import pytest
from conftest import BASIC, prg
from PIL import Image
from tools import mind_demo, mind_trace

from jennings_handler.load import load_bytes
from jennings_handler.session import Session


def test_watch_and_execute():
    # LDA #7, STA $D5, LDA $D5, JAM.
    image = load_bytes(prg(0x801, BASIC[:12] + bytes.fromhex("A9 07 85 D5 A5 D5 02")), kind="prg")
    session = Session.from_image(image, stub=True)
    store = mind_trace.access(session, 0xD5, "value != old")
    read = mind_trace.access(session, 0xD5, "wpc == $811", "r")
    assert store["pc"] == 0x80F and read["pc"] == 0x811
    assert store["value"] == read["value"] == 7
    assert store["cycle"] < read["cycle"]
    with pytest.raises(RuntimeError, match="Expected execution"):
        mind_trace.until(session, 0x818)


@pytest.mark.skipif(not os.getenv("MIND_PRG"), reason="set MIND_PRG to the original PRG")
def test_original_prg(tmp_path):
    source = os.environ["MIND_PRG"]
    path = mind_demo.acquire(tmp_path) if source == "fetch" else Path(source)
    trace = json.loads(json.dumps(mind_trace.collect(path)))
    assert trace["roundtrip"] and trace["size"] == 256 and trace["loaded"] == 254
    assert trace["entry"] == 0x08B1
    assert trace["static"] == 0 and trace["observed"] == 84 and trace["overlaps"] == 1
    move = trace["relocation"]
    assert (move["source"], move["target"], move["length"]) == (0x803, 3, 253)
    assert 0x100 <= move["stack"] < 0x200
    assert trace["seed"]["shifted"] == 0x20
    vic, sid = trace["chips"]
    assert vic["value"] == sid["value"] == 0x98
    assert sid["cycle"] - vic["cycle"] == 374
    first, second, third = trace["opcodes"]
    assert [first["text"], second["text"], third["text"]] == ["LDY #$C3", "BIT $C3", "AND #$C3"]
    assert first["cycle"] < trace["read"]["cycle"] < second["cycle"] < third["cycle"]
    assert trace["read"]["value"] == first["opcode"]

    trace["pixel"] = mind_demo.pixel(path, tmp_path / "frame.png")
    glyph = trace["pixel"]["sources"]["charset"]
    assert glyph["writer"]["cycle"] < glyph["cycle"]
    output = tmp_path / "walkthrough.png"
    mind_demo.animate(trace, output)
    with Image.open(output) as image:
        assert image.is_animated and image.info["loop"] == 0
        first = image.copy()
        image.seek(image.n_frames - 1)
        assert image.tobytes() != first.tobytes()
