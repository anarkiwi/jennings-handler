"""The unpacked and patched Starfall games on the live machine."""

import c64prot
import pytest
from vagrant_moses import roms

from jennings_handler.load import load
from jennings_handler.session import Session
from tools import starfall


@pytest.mark.skipif(not roms.roms_available(), reason="no C64 ROMs")
@pytest.mark.skipif(not c64prot.exomizer(), reason="no exomizer")
def test_starfall(tmp_path):
    labels, frames = starfall.build(tmp_path)
    start = labels["start"]
    body = (tmp_path / "recovered.prg").read_bytes()[2:]
    assert frames[-1][start : start + len(body)].tobytes() == body
    assert frames[0][start : start + len(body)].tobytes() != body
    for program, speed in (("recovered", 1), ("patched", 3)):
        image = load(str(tmp_path / f"{program}.prg"))
        image.entries[start] = "entry"
        session = Session.from_image(image)
        assert session.run_to(labels["writer"], limit=5 * session.interval).reason == "done"
        x = session.peek(0xD000)
        session.step()
        assert session.peek(0xD000) == x + speed
        assert session.run_to(labels["tickread"], limit=session.interval).reason == "done"
        assert session.peek(labels["tickread"]) == 0xAF
        session.step()
        assert session.regs()["a"] == session.regs()["x"] == 1
        assert session.run_to(labels["modify"], limit=8 * session.interval).reason == "done"
        assert session.peek(labels["modify"]) == 0x8F
        operand = labels["note"] + 1
        assert session.peek(operand) == 0
        assert session.step().pc == labels["note"]
        assert session.peek(operand) == 1
        session.step()
        assert session.regs()["x"] == 1
