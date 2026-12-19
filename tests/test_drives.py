import argparse

import dejennings
import pytest
from conftest import BASIC, d64, prg, zipped
from vagrant_moses.drive import Disk, MfmDisk
from vagrant_moses.images import disks

import jennings_handler as jh
from jennings_handler import drives
from jennings_handler.cli import main
from jennings_handler.load import disk_kind

ONE = prg(0x0801, BASIC)
D64 = d64([("ONE", ONE)])
D71 = D64 + bytes(len(D64))
#: A blank D81: every sector zero.
D81 = bytes(819200)


def parsed(*argv):
    ap = argparse.ArgumentParser()
    drives.options(ap)
    return ap.parse_args(list(argv))


def test_model_of_each_disk_kind():
    assert [drives.model_of(k) for k in disks.KINDS] == [
        "1541",
        "1571",
        "1541",
        "1571",
        "1541",
        "1541",
        "1541",
        "1541",
        "1581",
    ]


def test_spec_empty_drives():
    assert drives.spec("8:1541") == (8, "1541", None)
    assert drives.spec("11:1581:") == (11, "1581", None)


def test_spec_reads_the_disk_image(write):
    unit, model, disk = drives.spec("9:1571:" + write("d.d71", D71))
    assert (unit, model, isinstance(disk, Disk)) == (9, "1571", True)
    assert isinstance(drives.spec("10:1581:" + write("e.d81", D81))[2], MfmDisk)


@pytest.mark.parametrize(
    "text,why",
    [
        ("8", "not UNIT:MODEL"),
        ("x:1541", "not a drive unit"),
        ("7:1541", "8 to 11"),
        ("12:1541", "8 to 11"),
        ("8:1540", "no drive model"),
        ("8:1541:/nonexistent/x.d64", "x.d64"),
    ],
)
def test_bad_specs(text, why):
    with pytest.raises(argparse.ArgumentTypeError, match=why):
        drives.spec(text)


def test_spec_of_a_file_that_is_no_disk_image(write):
    with pytest.raises(argparse.ArgumentTypeError, match="unrecognised"):
        drives.spec("8:1541:" + write("x.prg", ONE))


def test_options_gather_drives_in_order():
    got = parsed("--drive", "9:1541", "--drive", "8:1581")
    assert (got.drives, got.no_drive) == ([(9, "1541", None), (8, "1581", None)], False)
    assert parsed("--no-drive").no_drive and not parsed().drives


def test_a_bad_option_is_an_argparse_error(capsys):
    with pytest.raises(SystemExit):
        parsed("--drive", "12:1541")
    assert "8 to 11" in capsys.readouterr().err


def kept(img):
    """The disk ``img`` keeps and its drive model, None for each it does not."""
    return getattr(img, "disk", None), getattr(img, "disk_model", None)


def test_chosen_puts_the_image_disk_in_drive_8():
    img = jh.load_bytes(D64, name="d.d64")
    disk, nine = kept(img)[0], (9, "1571", None)
    assert drives.chosen(img) == [(8, "1541", disk)]
    assert drives.chosen(img, [nine]) == [(8, "1541", disk), nine]
    assert drives.chosen(img, [nine], no_drive=True) == [nine]
    assert drives.chosen(img, [(8, "1571", None)]) == [(8, "1571", None)]
    assert drives.chosen(jh.load_bytes(ONE), [nine]) == [nine]


def test_a_file_from_a_disk_image_keeps_the_disk():
    disk, model = kept(jh.load_bytes(D64, name="d.d64"))
    assert isinstance(disk, Disk) and model == "1541"
    assert kept(jh.load_bytes(D71, name="d.d71"))[1] == "1571"
    img = jh.load_bytes(zipped([("in/d.d64", D64)]), name="a.zip")
    assert (kept(img)[1], img.header["file"]) == ("1541", "a.zip/in/d.d64/ONE")
    assert kept(jh.load_bytes(ONE)) == (None, None)
    assert kept(jh.load_bytes(ONE, kind="prg")) == (None, None)


@pytest.mark.parametrize("kind,model", [("g64", "1541"), ("g71", "1571")])
def test_files_read_from_a_gcr_image(kind, model):
    sectors = D71 if model == "1571" else D64
    data = disks.load(sectors).to_image(kind)
    assert disk_kind(data) == kind
    img = jh.load_bytes(data, name="d." + kind)
    assert img.header["file"] == "d.%s/ONE" % kind
    assert drives.chosen(img)[0][:2] == (8, model)
    assert img.entries == jh.load_bytes(ONE).entries
    assert jh.members("d." + kind, data) == [("d.%s/ONE" % kind, ONE)]


def test_an_empty_or_unreadable_disk_image_is_a_load_error():
    with pytest.raises(dejennings.LoadError, match="holds no file"):
        jh.load_bytes(b"GCR-1541" + bytes(100), name="e.g64")
    with pytest.raises(dejennings.LoadError, match="t.g64: G64 entry 0 lies outside"):
        jh.load_bytes(disks.load(D64).to_image("g64")[:2000], name="t.g64")
    assert disk_kind(ONE) is None


def test_drive_options_need_run(capsys, write):
    path = write("d.d64", D64)
    for opt in (["--drive", "9:1541"], ["--no-drive"]):
        assert main(["dis", path, *opt]) == 1
        assert "%s needs --run" % opt[0] in capsys.readouterr().err
