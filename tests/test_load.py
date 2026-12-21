import sys

import dejennings
import pytest
from conftest import (
    BASIC,
    PLAYER,
    PLAYER_LOAD,
    SLOTS,
    SYS,
    d64,
    gz,
    p00,
    prg,
    sid,
    t64,
    vsf,
    vsf_chips,
    zipped,
)

import jennings_handler as jh
from jennings_handler.load import RSID_PORT


def test_psid_header_entries_and_ports():
    img = jh.sid_image(sid(songs=3, start_song=2, name="Tune", author="Me", flags=0x08))
    assert img.kind == "psid"
    assert img.entries == {0x1000: "init", 0x1003: "play"}
    assert img.ports == {0x1000: 0x37, 0x1003: 0x37}
    assert img.merged() == [(PLAYER_LOAD, PLAYER_LOAD + len(PLAYER))]
    assert bytes(img.mem[PLAYER_LOAD : PLAYER_LOAD + len(PLAYER)]) == PLAYER
    h = img.header
    assert (h["songs"], h["start"], h["name"], h["author"]) == (3, 2, "Tune", "Me")
    assert (h["clock"], h["sids"]) == ("NTSC", ["$D400"])


@pytest.mark.parametrize(
    "load, port", [(0x1000, 0x37), (0xA000, 0x36), (0xD000, 0x34), (0xE000, 0x35)]
)
def test_psid_ports_follow_the_driver_banks(load, port):
    img = jh.sid_image(sid(load=load, init=load, play=load + 3))
    assert img.ports[load] == port


def test_rsid_runs_with_basic_kernal_and_io():
    img = jh.sid_image(
        sid(load=0xE000, init=0xE000, play=0xE003, kind="RSID", version=2, embed_load=True)
    )
    assert img.kind == "rsid"
    assert set(img.ports.values()) == {RSID_PORT}


def test_rsid_basic_program_starts_at_its_sys_line():
    data = sid(load=0x0801, init=0, play=0, image=BASIC, kind="RSID", version=2, flags=0x02)
    img = jh.sid_image(data)
    assert img.entries == {SYS: "sys"}
    assert [e.name for e in img.extents] == ["BASIC"]


def test_psid_init_zero_is_the_load_address_and_no_play():
    img = jh.sid_image(sid(init=0, play=0))
    assert img.entries == {PLAYER_LOAD: "init", PLAYER_LOAD + 3: "slot"}


def test_bad_sid_is_a_load_error():
    with pytest.raises(dejennings.LoadError):
        jh.sid_image(b"PSID" + bytes(10))


def test_members_of_each_container():
    one, two = prg(0x0801, BASIC), prg(0x1000, b"\x60")
    assert jh.members("d.d64", d64([("ONE", one), ("TWO", two)])) == [
        ("d.d64/ONE", one),
        ("d.d64/TWO", two),
    ]
    assert jh.members("t.t64", t64("TAPE", one)) == [("t.t64/TAPE", one)]
    assert jh.members("p.p00", p00("PF", one)) == [("p.p00/PF", one)]
    assert jh.members("a.zip", zipped([("x.prg", one)])) == [("a.zip/x.prg", one)]
    assert jh.members("x.prg.gz", gz(one)) == [("x.prg", one)]
    assert jh.members("x.prg", one) == [("x.prg", one)]


def test_unreadable_container_is_a_load_error():
    with pytest.raises(dejennings.LoadError, match="zip"):
        jh.members("bad.zip", b"PK\x03\x04" + bytes(40))


def test_files_picked_by_name_path_or_pattern():
    disk = d64([("ONE", prg(0x0801, BASIC)), ("TWO", prg(0x1000, b"\x60")), ("A/B", sid())])
    assert jh.load_bytes(disk, name="d.d64", file="ONE").entries == {SYS: "sys"}
    assert jh.load_bytes(disk, name="d.d64", file="d.d64/TWO").merged() == [(0x1000, 0x1001)]
    assert jh.load_bytes(disk, name="d.d64", file="T*").header["file"] == "d.d64/TWO"
    assert jh.load_bytes(disk, name="d.d64", file="A/B").kind == "psid"
    with pytest.raises(dejennings.LoadError, match="3 files"):
        jh.load_bytes(disk, name="d.d64")
    with pytest.raises(dejennings.LoadError, match="ONE, d.d64/TWO"):
        jh.load_bytes(disk, name="d.d64", file="*O*")
    with pytest.raises(dejennings.LoadError, match="nothing"):
        jh.load_bytes(disk, name="d.d64", file="NONE")


def test_sid_inside_archives():
    assert jh.load_bytes(zipped([("t.sid", sid())]), name="a.zip").kind == "psid"
    img = jh.load_bytes(gz(sid()), name="t.sid.gz")
    assert (img.kind, img.header["file"]) == ("psid", "t.sid")


def test_base_or_kind_reads_the_bytes_as_given():
    data = sid()
    img = jh.load_bytes(data, base=0x2000)
    assert (img.kind, img.merged()) == ("raw", [(0x2000, 0x2000 + len(data))])
    assert jh.load_bytes(prg(0x0801, BASIC), kind="prg").entries == {SYS: "sys"}


def test_load_from_paths(write):
    assert jh.load(write("t.sid", sid())).kind == "psid"
    assert jh.load(write("g.prg", prg(0x0801, BASIC))).entries == {SYS: "sys"}
    assert jh.load(write("s.vsf", vsf(bytes(0x10000), 0x1234))).entries == {0x1234: "pc"}
    assert jh.load(write("raw.bin", b"\xea\x60") + "@c000").merged() == [(0xC000, 0xC002)]
    assert jh.load(write("d.d64", d64([("ONE", prg(0x0801, BASIC))]))).header["file"] == (
        "d.d64/ONE"
    )
    with pytest.raises(dejennings.LoadError, match="not a container"):
        jh.load(write("h.prg", prg(0x0801, BASIC)), file="X")
    with pytest.raises(dejennings.LoadError):
        jh.load(write("dir.d64", b"") + "/missing")


def test_unreadable_path_is_a_load_error(tmp_path):
    with pytest.raises(dejennings.LoadError):
        jh.load(str(tmp_path))


def test_psid_slot_table_entries_keep_init_and_play():
    img = jh.sid_image(sid(image=SLOTS, init=0x1000, play=0x1003))
    assert img.entries == {0x1000: "init", 0x1003: "play", 0x1006: "slot"}
    assert img.ports[0x1006] == 0x37


def test_psid_slots_and_entries_at_their_targets():
    img = jh.sid_image(
        sid(load=0xE000, image=SLOTS.replace(b"\x10", b"\xe0"), init=0xE009, play=0xE00B)
    )
    assert img.entries == {
        0xE000: "slot",
        0xE003: "slot",
        0xE006: "slot",
        0xE009: "init",
        0xE00B: "play",
    }
    assert img.ports[0xE006] == 0x35


def test_rsid_slots_run_with_basic_kernal_and_io():
    data = sid(
        load=0xE000,
        image=SLOTS.replace(b"\x10", b"\xe0"),
        init=0xE000,
        play=0xE003,
        kind="RSID",
        version=2,
        embed_load=True,
    )
    img = jh.sid_image(data)
    assert img.entries[0xE006] == "slot"
    assert set(img.ports.values()) == {RSID_PORT}


def test_no_slots_without_pysidtracker(monkeypatch):
    monkeypatch.setitem(sys.modules, "pysidtracker.slots", None)
    img = jh.sid_image(sid(image=SLOTS, init=0x1000, play=0x1003))
    assert img.entries == {0x1000: "init", 0x1003: "play"}


def test_a_snapshot_keeps_its_bytes_for_its_chip_state(write):
    data = vsf_chips(bytes(0x10000), 0x1234)
    assert getattr(jh.load(write("s.vsf", data)), "vsf") == data
    assert getattr(jh.load_bytes(data), "vsf") == data
    assert not hasattr(jh.load_bytes(prg(0x0801, BASIC)), "vsf")


def test_sid_signature_precedes_disk_probe(monkeypatch):
    def unexpected(_data):
        pytest.fail("disk probe on a SID member")

    monkeypatch.setattr("vagrant_moses.images.disks.sniff", unexpected)
    assert jh.load_bytes(zipped([("t.sid", sid())]), name="set.zip").kind == "psid"
