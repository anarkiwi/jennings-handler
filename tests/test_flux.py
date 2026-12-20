"""Flux and capture dumps (SCP, KryoFlux, IMD) picked from and kept as the disk a run puts in
drive 8, built from synthetic D64 and D81 images."""

import argparse
from pathlib import Path

import dejennings
import pytest
from conftest import BASIC, d64, d81, imd_image, kryoflux_streams, prg, scp_image, zipped
from vagrant_moses.drive import Disk, MfmDisk
from vagrant_moses.images import disks
from vagrant_moses.media import MediaError

import jennings_handler as jh
from jennings_handler import drives
from jennings_handler.cli import main
from jennings_handler.load import disk_images, read_input

ONE = prg(0x0801, BASIC)
D64 = d64([("ONE", ONE)])
SCP = scp_image(D64)
STREAMS = kryoflux_streams(D64)
IMD = imd_image(d81([("ONE", ONE)]))


@pytest.fixture(name="dump")
def fixture_dump(streams):
    """The directory holding the KryoFlux stream set of :data:`D64`."""
    return streams(D64)


def picked(img):
    return img.header["file"], type(img.disk), img.disk_model


@pytest.mark.parametrize(
    "name,data,model,media",
    [("d.scp", SCP, "1541", Disk), ("d.imd", IMD, "1581", MfmDisk)],
)
def test_a_file_from_a_dump_keeps_its_disk(name, data, model, media):
    img = jh.load_bytes(data, name=name)
    assert picked(img) == (name + "/ONE", media, model)
    assert img.entries == jh.load_bytes(ONE).entries
    assert drives.chosen(img)[0][:2] == (8, model)


def test_a_stream_set_loads_from_its_directory_a_stream_file_or_a_zip(dump, write):
    assert picked(jh.load(str(dump))) == ("dump/track/ONE", Disk, "1541")
    assert picked(jh.load(str(dump / "track17.0.raw")))[0] == "dump/track/ONE"
    path = write("k.zip", zipped([("in/" + n, d) for n, d in STREAMS.items()]))
    assert picked(jh.load(path)) == ("k.zip/in/track/ONE", Disk, "1541")
    assert jh.members("s", STREAMS) == [("track/ONE", ONE)]


def test_a_zip_with_a_stream_set_and_a_program_picks_by_name(write):
    path = write("k.zip", zipped([*STREAMS.items(), ("x.prg", ONE)]))
    with pytest.raises(dejennings.LoadError, match="holds 2 files"):
        jh.load(path)
    assert picked(jh.load(path, file="ONE"))[0] == "k.zip/track/ONE"
    assert not hasattr(jh.load(path, file="x.prg"), "disk")


def test_a_directory_of_two_sets_lists_both(dump, streams):
    streams(D64, "other")
    with pytest.raises(dejennings.LoadError, match="dump/other/ONE\n  dump/track/ONE"):
        jh.load(str(dump))
    assert picked(jh.load(str(dump / "other00.0.raw")))[0] == "dump/other/ONE"


@pytest.mark.parametrize(
    "name,data,why",
    [
        ("z.scp", b"SCP" + bytes(1000), "holds no file"),
        ("t.scp", SCP[: len(SCP) // 2], "t.scp: unreadable GCR image"),
        ("i.imd", b"IMD 1.18\r\n", "i.imd: not an IMD image"),
        ("track00.0.raw", b"\x0d" * 64, "holds no file"),
    ],
)
def test_malformed_dumps_are_load_errors(name, data, why):
    with pytest.raises(dejennings.LoadError, match=why):
        jh.load_bytes(data, name=name)


def test_a_stream_set_is_no_program(dump, tmp_path):
    with pytest.raises(dejennings.LoadError, match="KryoFlux stream set, not a program"):
        jh.load(str(dump), base=0x0801)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(dejennings.LoadError, match="empty holds no file"):
        jh.load(str(empty))


def test_a_disk_the_library_cannot_make_is_a_load_error(monkeypatch):
    def refuse(data, kind=None):
        raise ValueError("no media for %s" % kind)

    monkeypatch.setattr(disks, "load", refuse)
    with pytest.raises(dejennings.LoadError, match="d.scp: no media for scp"):
        jh.load_bytes(SCP, name="d.scp")


def test_drive_specs_take_dumps(dump, write):
    assert isinstance(drives.spec("8:1541:" + write("d.scp", SCP))[2], Disk)
    assert isinstance(drives.spec("9:1541:%s" % dump)[2], Disk)
    assert isinstance(drives.spec("9:1541:%s" % (dump / "track00.0.raw"))[2], Disk)
    assert isinstance(drives.spec("10:1581:" + write("d.imd", IMD))[2], MfmDisk)


def test_a_drive_spec_of_a_folder_without_streams(tmp_path):
    with pytest.raises(argparse.ArgumentTypeError, match="no KryoFlux stream files"):
        drives.spec("8:1541:%s" % tmp_path)


def test_disk_images_name_the_disk_an_input_holds(dump, write):
    assert disk_images(write("d.scp", SCP))[:2] == ("d.scp", "scp")
    assert disk_images(str(dump))[:2] == ("dump/track", "kryoflux")
    two = write("two.zip", zipped([("a.d64", D64), ("b.imd", IMD)]))
    with pytest.raises(dejennings.LoadError, match="holds 2 disk images"):
        disk_images(two)
    assert disk_images(two, "b.imd")[:2] == ("two.zip/b.imd", "imd")
    with pytest.raises(dejennings.LoadError, match="holds no disk image"):
        disk_images(write("one.prg.zip", zipped([("x.prg", ONE)])))
    with pytest.raises(dejennings.LoadError, match="bad.zip: "):
        disk_images(write("bad.zip", b"PK\x03\x04" + bytes(40)))
    with pytest.raises(dejennings.LoadError, match="No such file"):
        read_input("/nonexistent/x.d64")


def test_run_options_on_a_dump_need_run(capsys, write):
    assert main(["dis", write("d.scp", SCP), "--no-drive"]) == 1
    assert "--no-drive needs --run" in capsys.readouterr().err


def test_a_stream_set_the_library_cannot_decode_is_a_load_error(monkeypatch):
    def unreadable(data, kind=None):
        raise MediaError("unreadable %s image: %d streams" % (kind, len(data)))

    monkeypatch.setattr(disks, "load", unreadable)
    with pytest.raises(dejennings.LoadError, match="^track: unreadable kryoflux image: 35 streams"):
        jh.load_bytes(STREAMS, name="s")


def test_a_dump_is_decoded_once_for_its_files_and_its_drive(monkeypatch):
    calls, load = [], disks.load

    def counted(data, kind=None):
        calls.append(kind)
        return load(data, kind)

    monkeypatch.setattr(disks, "load", counted)
    for name, data, kind in (
        ("d.scp", SCP, "scp"),
        ("s", STREAMS, "kryoflux"),
        ("d.imd", IMD, "imd"),
    ):
        calls.clear()
        img = jh.load_bytes(data, name=name)
        assert calls == [kind] and drives.chosen(img)[0][2] is img.disk


def test_an_unreadable_stream_file_is_a_load_error(dump, monkeypatch):
    def refuse(self):
        raise PermissionError("cannot read %s" % self.name)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    with pytest.raises(dejennings.LoadError, match="cannot read track00.0.raw"):
        jh.load(str(dump))
