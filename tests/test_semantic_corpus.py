"""Semantic outcomes against labeled images and unexpected claims."""

import json

from fixturecache import Cache, Entry

from conftest import sid
from test_run import needs_roms
from tools import check_semantics


@needs_roms
def test_check_semantics(write, tmp_path, capsys):
    path = write("song.sid", sid())
    manifest = tmp_path / "cases.json"
    present = {"kind": "sid", "address": 0xD400, "entry": 0x1003}
    absent = {"kind": "raster"}
    case = {"path": path, "frames": 2, "expect": [present], "reject": [absent]}
    manifest.write_text(json.dumps([case]), encoding="utf8")
    assert check_semantics.main([str(manifest)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["instructions"] > 0
    assert result["roundtrip_seconds"] > 0
    wrong = {**case, "expect": [absent], "reject": [present]}
    manifest.write_text(json.dumps([wrong, {**case, "sha256": "bad"}]), encoding="utf8")
    assert check_semantics.main([str(manifest)]) == 1
    claims, digest = map(json.loads, capsys.readouterr().out.splitlines())
    assert claims["missing"] == [absent] and claims["unexpected"] == [present]
    assert digest["error"] == "input digest mismatch"


@needs_roms
def test_cached_song(tmp_path, capsys):
    song = tmp_path / "source.sid"
    song.write_bytes(sid())
    cache = tmp_path / "cache"
    entry = Entry.from_file(song)
    Cache(cache).put_file(song, entry.sha256)
    case = {
        "path": "missing.sid",
        "sources": ["https://example.org/song.sid"],
        "sha256": entry.sha256,
        "frames": 2,
        "expect": [{"kind": "sid"}],
    }
    manifest = tmp_path / "corpus.json"
    manifest.write_text(json.dumps([case]), encoding="utf8")
    assert check_semantics.main([str(manifest), "--cache", str(cache)]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == entry.sha256
