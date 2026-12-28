import argparse

import pytest
from vagrant_moses import freerun
from vagrant_moses import inputs as vm

from jennings_handler import inputs


def parsed(*argv):
    ap = argparse.ArgumentParser()
    inputs.options(ap)
    return ap.parse_args(list(argv)).inputs


def test_keys_type_petscii_held_and_spaced_in_frames():
    got = inputs.keys("10:ab")
    hold, step = inputs.KEY_HOLD, inputs.KEY_HOLD + inputs.KEY_GAP
    a, b = vm.PETSCII_KEYS[ord("A")][:2], vm.PETSCII_KEYS[ord("B")][:2]
    assert got == [
        (10, "key", *a, True),
        (10 + hold, "key", *a, False),
        (10 + step, "key", *b, True),
        (10 + step + hold, "key", *b, False),
    ]


@pytest.mark.parametrize("text", ["0:\\r", "0:{return}", "0:{RETURN}"])
def test_keys_type_return(text):
    ret = vm.PETSCII_KEYS[0x0D][:2]
    assert inputs.keys(text)[0] == (0, "key", *ret, True)


def test_keys_shift_for_a_shifted_code():
    rows = {(r, c) for _, _, r, c, _ in inputs.keys("0:!")}
    assert vm.KEY_SHIFT in rows and len(rows) == 2


def test_joy_holds_the_named_directions_and_an_empty_list_releases():
    assert inputs.joy("4:2:up, FIRE") == [(4, "joy", 2, vm.JOY_UP | vm.JOY_FIRE)]
    assert inputs.joy("9:1:") == [(9, "joy", 1, 0)]


def test_restore_presses_then_releases_a_frame_later():
    assert inputs.restore("7") == [(7, "restore", True), (8, "restore", False)]


def test_options_gather_every_input_in_one_list():
    assert not parsed()
    got = parsed("--restore", "3", "--joy", "1:2:fire", "--keys", "2:A")
    assert [e[:2] for e in got] == [
        (3, "restore"),
        (4, "restore"),
        (1, "joy"),
        (2, "key"),
        (2 + inputs.KEY_HOLD, "key"),
    ]


@pytest.mark.parametrize(
    "argv, why",
    [
        (["--keys", "5"], "not FRAME:TEXT"),
        (["--keys", "5:"], "not FRAME:TEXT"),
        (["--keys", "x:A"], "not a frame"),
        (["--keys=-1:A"], "at least 0"),
        (["--restore", "-1"], "at least 0"),
        (["--keys", "0:\u00e9"], "not ASCII"),
        (["--keys", "0:~"], "no key types"),
        (["--joy", "1:2"], "not FRAME:PORT:DIRS"),
        (["--joy", "1:two:up"], "not a joystick port"),
        (["--joy", "1:3:up"], "port must be 1 or 2"),
        (["--joy", "1:2:up,sideways"], "no direction sideways"),
        (["--restore", "soon"], "not a frame"),
    ],
)
def test_malformed_options_are_argument_errors(capsys, argv, why):
    with pytest.raises(SystemExit) as e:
        parsed(*argv)
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "argument %s: " % argv[0].split("=")[0] in err and why in err


@pytest.mark.parametrize("ntsc", [False, True])
def test_cycles_place_frames_by_the_clock_from_a_start(ntsc):
    per = freerun.frame_cycles(ntsc)
    events = [(0, "restore", True), (3, "joy", 2, vm.JOY_FIRE)]
    assert inputs.cycles(events, ntsc) == [(0, "restore", True), (3 * per, "joy", 2, 0x10)]
    assert inputs.cycles(events, ntsc, 100)[1] == (100 + 3 * per, "joy", 2, 0x10)


def test_freeze_is_a_frame_awhbitahl_counts_in_frames():
    got = inputs.freeze("7")
    assert got == [(7, "freeze")]
    with pytest.raises(argparse.ArgumentTypeError, match="at least 0"):
        inputs.freeze("-1")
    events = got + inputs.restore("2")
    per = freerun.frame_cycles(False)
    assert inputs.scheduled(events, False) == [
        (7, "freeze"),
        (2 * per, "restore", True),
        (3 * per, "restore", False),
    ]
    assert inputs.cycles(got, False) == [(7 * per, "freeze")]
