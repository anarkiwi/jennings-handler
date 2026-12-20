"""``tracks``: the track map of synthetic GCR disks and their flux dumps, each with or without
one track that differs from clean DOS."""

import json

import numpy as np
import pytest
from conftest import BASIC, d64, d81, imd_image, prg, run_cli, scp_image, zipped
from vagrant_moses.images import (
    D71,
    G64Track,
    Nib,
    NibEntry,
    write_nib,
    mfmcap,
    gcr,
    p64,
    read_d64,
    write_d64,
    write_d71,
    write_g64,
    write_p64,
)
from vagrant_moses.images import image as captures
from vagrant_moses.images import imd
from vagrant_moses.images.convert import d64_to_g64
from vagrant_moses.images.nib import NIB_TRACK
from vagrant_moses.images.sector import SectorError

from jennings_handler.tracks import STANDARD

ONE = prg(0x0801, BASIC)
#: A disk of random sectors, so that no two tracks hold the same cells.
CLEAN = d64([("ONE", ONE)], fill=1)
KILLER = 20


def g64(disk, sync=None):
    """A G64 of the D64 ``disk``, the track ``sync`` all sync unless it is None."""
    image = d64_to_g64(read_d64(disk), progress=False)
    if sync is not None:
        image.tracks[2 * sync].data[:] = 0xFF
    return write_g64(image)


def killer(disk):
    return g64(disk, KILLER)


def halftrack(disk, data):
    """A G64 of the D64 ``disk`` with ``data`` as the halftrack after :data:`KILLER`."""
    image = d64_to_g64(read_d64(disk), progress=False)
    image.tracks[2 * KILLER + 1] = G64Track(np.asarray(data, np.uint8), 2)
    return write_g64(image)


def cli(*argv):
    return run_cli("tracks", *argv)


def tracks(path, *opts):
    code, out, err = cli(path, "--json", *opts)
    assert code == 0, err
    return json.loads(out)


def odd(got):
    """``{track: kind}`` of the tracks that are not standard."""
    return {r["track"]: r["kind"] for r in got["tracks"] if r["kind"] != STANDARD}


D81 = d81([("ONE", ONE)])


@pytest.mark.parametrize(
    "name,data,count,span",
    [
        ("c.d64", CLEAN, 35, "1-35"),
        ("c.g64", g64(CLEAN), 35, "1-35"),
        ("c.scp", scp_image(CLEAN), 35, "1-35"),
        ("c.d81", D81, 160, "0-79/1"),
        ("c.imd", imd_image(D81), 160, "0-79/1"),
    ],
)
def test_a_clean_disk_has_every_track_standard(write, name, data, count, span):
    got = tracks(write(name, data))
    assert len(got["tracks"]) == count and not odd(got)
    assert all(r["sectors"] == r["expected"] and not r["errors"] for r in got["tracks"])
    code, out, _ = cli(write(name, data))
    assert (code, out) == (0, "%s: %d tracks, %d standard (%s)\n" % (name, count, count, span))


def test_a_clean_stream_set_has_every_track_standard(streams):
    got = tracks(str(streams(CLEAN)))
    assert (got["image"], got["format"]) == ("dump/track", "kryoflux") and not odd(got)


@pytest.mark.parametrize("make", [killer, lambda d: scp_image(killer(d))], ids=["g64", "scp"])
def test_the_killer_track_alone_is_flagged(write, make):
    got = tracks(write("k.img", make(CLEAN)))
    assert odd(got) == {str(KILLER): "killer"}
    row = got["tracks"][KILLER - 1]
    assert (row["sectors"], row["expected"], row["syncs"]) == (0, 19, 1)
    assert [r["kind"] for r in row["regions"]] == ["KILLER"]
    assert row["anomalies"] == {"sync": 1}


def test_the_text_map_summarises_standard_tracks(write):
    code, out, _ = cli(write("k.g64", killer(CLEAN)))
    lines = out.splitlines()
    assert code == 0 and lines[0] == "k.g64: 35 tracks, 34 standard (1-19, 21-35)"
    assert lines[1].split() == ["TRACK", "KIND", "ZONE", "SECTORS", "SYNCS", "ERRORS", "ANOMALIES"]
    assert lines[2].split() == ["20", "killer", "2", "0/19", "1", "-", "sync", "1"]
    assert lines[3].split() == ["KILLER", "whole", "track,", "unconfirmed"]
    assert len(lines) == 4
    code, out, _ = cli(write("k.g64", killer(CLEAN)), "--all")
    assert len(out.splitlines()) == 2 + 35 + 1


def test_sector_errors_name_their_track_and_dos_code(write):
    image = read_d64(CLEAN)
    image.errors = np.full(len(image.data), SectorError.OK, np.uint8)
    image.errors[:21] = SectorError.NO_SYNC
    image.errors[400] = SectorError.DATA_CHECKSUM
    got = tracks(write("e.d64", write_d64(image)))
    assert odd(got) == {"1": "unformatted", "20": "non-standard"}
    row = got["tracks"][19]
    assert row["errors"] == {"23": 1} and row["anomalies"] == {"data": 1}
    out = cli(write("e.d64", write_d64(image)))[1]
    assert "1      unformatted" in out and " 23:1 " in out
    assert "33 standard (2-19, 21-35)" in out


def test_a_two_sided_disk_names_its_second_side(write):
    image = D71(np.random.default_rng(2).integers(0, 256, (1366, 256), np.uint8))
    got = tracks(write("d.d71", write_d71(image)))
    assert len(got["tracks"]) == 70 and not odd(got)
    assert [r["side"] for r in got["tracks"][34:36]] == [0, 1]
    image.errors = np.full(1366, SectorError.OK, np.uint8)
    image.errors[683] = SectorError.DATA_CHECKSUM
    code, out, _ = cli(write("d.d71", write_d71(image)))
    assert code == 0 and "\n1/1    non-standard" in out


def test_a_container_picks_its_disk_image(write):
    path = write("two.zip", zipped([("a.g64", killer(CLEAN)), ("b.d64", CLEAN)]))
    code, _, err = cli(path)
    assert code == 1 and "holds 2 disk images" in err
    assert odd(tracks(path, "--file", "a.g64")) == {str(KILLER): "killer"}
    assert not odd(tracks(path, "--file", "b.*"))


@pytest.mark.parametrize(
    "name,data,why",
    [
        ("i.imd", b"IMD 1.18\r\n", "i.imd: "),
        ("t.g64", b"GCR-1541", "t.g64: truncated"),
        ("x.prg", ONE, "x.prg holds no disk image"),
    ],
)
def test_disks_without_a_track_map_are_errors(write, name, data, why):
    code, out, err = cli(write(name, data))
    assert (code, out) == (1, "") and why in err


def test_weak_pulses_read_differently_each_revolution(write):
    image = d64_to_g64(read_d64(CLEAN), progress=False)
    pulses = captures.to_p64(captures.from_g64(image))
    bits = gcr.to_bits(image.tracks[2 * KILLER].data)
    pulses.tracks[2 * KILLER] = p64.track_from_bits(bits, weak=[(20000, 800)])
    got = tracks(write("w.p64", write_p64(pulses)))
    assert odd(got) == {str(KILLER): "weak"}
    assert "weak" in got["tracks"][KILLER - 1]["anomalies"]


WEAK = {2 * KILLER: [(20000, 800)]}


@pytest.mark.parametrize("dump", ["scp", "kryoflux"])
def test_weak_cells_over_several_revolutions_of_a_flux_dump(write, streams, dump):
    """Three jittered revolutions (vagrant-moses ``synthesize_flux``): the weak span of the
    killer track's cells reads differently each turn; without it every track is standard."""

    def made(weak):
        kw = {"revolutions": 3, "jitter": 0.05, "seed": 7, "weak": weak}
        if dump == "scp":
            return write("w.scp", scp_image(CLEAN, **kw))
        prefix = "weak" if weak else "clean"
        return str(streams(CLEAN, prefix, **kw) / ("%s00.0.raw" % prefix))

    assert not odd(tracks(made({})))
    got = tracks(made(WEAK))
    assert odd(got) == {str(KILLER): "weak"}
    row = got["tracks"][KILLER - 1]
    assert "weak" in row["anomalies"] and {r["stability"] for r in row["regions"]} >= {"unstable"}


def test_a_halftrack_of_its_neighbour_is_empty(write):
    data = d64_to_g64(read_d64(CLEAN), progress=False).tracks[2 * KILLER].data
    got = tracks(write("h.g64", halftrack(CLEAN, data)))
    assert odd(got) == {"20.5": "empty"}
    code, out, _ = cli(write("h.g64", halftrack(CLEAN, data)))
    assert (code, out) == (0, "h.g64: 36 tracks, 35 standard (1-35), 1 empty (20.5)\n")


def test_a_halftrack_without_syncs_is_unformatted(write):
    got = tracks(write("u.g64", halftrack(CLEAN, np.full(7000, 0x55))))
    assert odd(got) == {"20.5": "unformatted"}
    row = got["tracks"][KILLER]
    assert (row["track"], row["expected"], row["syncs"]) == ("20.5", None, 0)
    out = cli(write("u.g64", halftrack(CLEAN, np.full(7000, 0x55))))[1]
    assert "\n20.5   unformatted  2     0/-  " in out and "(1-20, 21-35)" in out


def damaged_imd():
    """An IMD of :data:`D81` whose cylinder 5 head 0 has a sector with a data error and whose
    cylinder 10 head 0 lacks its last sector."""
    image = imd.read_imd(imd_image(D81))
    image.tracks[10].error[3] = True
    short = image.tracks[20]
    for field in ("r", "c", "h", "sizes", "deleted", "error"):
        setattr(short, field, getattr(short, field)[:-1])
    short.data = short.data[:-1]
    return imd.write_imd(image)


def test_a_1581_disks_bad_data_and_missing_sector_are_flagged(write):
    got = tracks(write("d.imd", damaged_imd()))
    assert odd(got) == {"5": "non-standard", "10": "non-standard"}
    bad, short = got["tracks"][10], got["tracks"][20]
    assert (bad["sectors"], bad["errors"], bad["regions"][0]["kind"]) == (
        9,
        {"bad_data": 1},
        "DATA_CHECKSUM",
    )
    assert (short["sectors"], short["errors"], short["layout"]) == (9, {"rnf": 1}, {"missing": 1})
    lines = cli(write("d.imd", damaged_imd()))[1].splitlines()
    assert lines[0] == "d.imd: 160 tracks, 158 standard (0-4/1, 5/1-9/1, 10/1-79/1)"
    assert lines[1].split() == ["TRACK", "KIND", "MODE", "SECTORS", "ERRORS", "ANOMALIES"]
    assert lines[2].split()[:5] == ["5", "non-standard", "5", "9/10", "bad_data:1"]
    assert lines[4].split() == ["10", "non-standard", "5", "9/10", "rnf:1", "header", "1"]
    assert lines[5].split() == ["ID_MISSING", "whole", "track,", "unconfirmed"]


def test_paired_d81_reports_payload_offsets(write):
    path = write("clean.d81", D81)
    changed = bytearray(D81)
    changed[3:6] = bytes(b ^ 1 for b in changed[3:6])
    other = write("changed.d81", changed)
    got = tracks(path, "--compare", other)
    rows = [row for row in got["tracks"] if row["disagreements"]]
    assert len(rows) == 1 and rows[0]["revolutions"] == 2
    assert rows[0]["disagreements"][0]["variants"] == 2
    (weak,) = rows[0]["weak_bytes"]
    assert (weak["start"], weak["end"], weak["rev"]) == (3, 6, 1)
    assert "payload bytes [3,6)" in cli(path, "--compare", other)[1]
    assert cli(path, "--compare", write("other.d64", CLEAN))[0] == 1


def test_paired_gcr_and_corpus_resume(write, tmp_path):
    image = d64_to_g64(read_d64(CLEAN), progress=False)
    data = image.tracks[2].data
    nib = write_nib(Nib([NibEntry(2, 3, np.resize(data, NIB_TRACK))]))
    path = write("disk.nib", nib)
    other = write("disk.g64", write_g64(image))
    got = tracks(path, "--compare", other)
    assert got["tracks"][0]["revolutions"] == 2
    assert got["missing"] == [] and len(got["extra"]) == 34
    image.tracks[2].data[100:112] ^= 1
    assert "reference bytes" in cli(path, "--compare", write("changed.g64", write_g64(image)))[1]
    out = tmp_path / "survey"
    args = ["survey", "--workers", "1", "--out", str(out)]
    assert run_cli(*args)[0] == 1
    code, text, err = run_cli(*args, str(tmp_path))
    assert code == 0, err
    assert json.loads(text)["surveyed"] == 3
    saved = json.loads((out / "summary.json").read_text(encoding="utf8"))
    (pair,) = saved["image_pairs"]
    assert pair["tracks"] == 1 and pair["mean_agreement"] == pytest.approx(1)
    assert json.loads(run_cli(*args, str(tmp_path))[1])["surveyed"] == 0
    assert json.loads(run_cli(*args)[1])["pairs"] == saved["pairs"]
    assert run_cli(*args, "--limit", "-1")[0] == 1
    assert run_cli(*args, str(tmp_path / "absent"))[0] == 1


def test_mfm_capture_archive(tmp_path):
    one = captures.loads(D81, "disk.d81").captures[0]
    path = tmp_path / "captures.npz"
    mfmcap.save_captures(path, [one, one])
    got = tracks(str(path))
    assert got["format"] == "capture"
    (row,) = got["tracks"]
    assert row["revolutions"] == 2 and row["weak_bytes"] == []
