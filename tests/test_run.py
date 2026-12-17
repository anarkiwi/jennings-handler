import dejennings
import pytest
from conftest import BASIC, SYS, TABLE, TABLE_END, prg, sid, vsf

import jennings_handler as jh
from jennings_handler import run

PLAY_STARTS = {0x100B, 0x100D, 0x1010, 0x1013, 0x1014, 0x1016, 0x1018, 0x101A, 0x101C}


def test_frame_cycles_from_the_video_timing():
    assert run.frame_cycles("PAL") == 312 * 63
    assert run.frame_cycles("NTSC") == 263 * 65


def test_songs_default_to_every_song_and_are_checked():
    img = jh.sid_image(sid(songs=3))
    assert run.songs(img) == [1, 2, 3]
    assert run.songs(img, [3, 1, 3]) == [1, 3]
    with pytest.raises(run.RunError, match="no song 4"):
        run.songs(img, [4])


def test_sid_run_observes_init_and_play():
    img = jh.sid_image(sid())
    facts = run.observe(img, 9)
    assert {0x1000, 0x1003, 0x1006, 0x1008, 0x100A} | PLAY_STARTS == set(facts.starts)
    assert (0x1016, 0x101A) in facts.edges and (0x1016, 0x1018) in facts.edges
    oracle = run.oracle_json(facts)
    assert oracle["executed"] == sorted(facts.starts)
    assert [0x1000, 0x1006] in oracle["edges"]


def test_sid_without_play_runs_init_only():
    facts = run.observe(jh.sid_image(sid(play=0)), 5)
    assert not PLAY_STARTS & set(facts.starts)
    assert not run.extents(jh.sid_image(sid(play=0)))


def test_extents_are_the_table_play_reads():
    got = run.extents(jh.sid_image(sid(songs=2)))
    assert [(e.start, e.end, e.stride, e.kind) for e in got] == [(TABLE, TABLE_END, 1, "bytes")]


def test_uncertified_play_gives_no_extents(capsys):
    image = bytes([0x60, 0x4C, 0x01, 0x10])
    assert not run.extents(jh.sid_image(sid(init=0x1000, play=0x1001, image=image)))
    assert "not certified" in capsys.readouterr().err


def test_prg_and_snapshot_run_from_their_entry():
    img = jh.load_bytes(prg(0x0801, BASIC))
    assert run.entry(img) == SYS
    assert set(run.observe(img, 1).starts) == {SYS, SYS + 3}
    mem = bytearray(0x10000)
    mem[0xC000:0xC003] = bytes([0x4C, 0x00, 0xC0])
    snap = jh.load_bytes(vsf(mem, 0xC000))
    assert run.observe(snap, 1).starts == [0xC000]
    assert not run.extents(img)


def test_raw_bytes_have_no_entry_to_run():
    with pytest.raises(dejennings.LoadError, match="--run needs"):
        run.entry(jh.load_bytes(b"\x60", base=0x1000))
