"""The options commands share."""

import pytest

from jennings_handler.cli import main


@pytest.mark.parametrize(
    "command",
    [
        ("dis", "x.prg", "--run"),
        ("where", "x.prg", "01"),
        ("who-writes", "x.prg", "1000"),
        ("why", "x.prg", "pc:1000"),
        ("debug", "x.prg"),
        ("display", "x.prg"),
        ("compare", "x.prg", "y.prg"),
        ("unpack", "x.prg"),
        ("ask", "x.sid", "reads:d41b"),
        ("digi", "x.sid"),
        ("sidtrace", "x.sid"),
    ],
)
@pytest.mark.parametrize("frames", ["0", "-3", "many"])
def test_every_command_refuses_a_frame_count_below_one(capsys, command, frames):
    with pytest.raises(SystemExit) as stop:
        main([*command, "--frames", frames])
    assert stop.value.code == 2
    assert "argument --frames: " in capsys.readouterr().err
