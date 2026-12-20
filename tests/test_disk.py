import json

import pytest
from conftest import BASIC, prg
from test_cli import run_main
from vagrant_moses import media


@pytest.mark.parametrize("ext", ["d64", "d71", "d81"])
def test_directory(tmp_path, capsys, write, ext):
    target = tmp_path / ("disk." + ext)
    data = [prg(0x801, BASIC), prg(0xC000, bytes(510))]
    files = [write(f"demo{i}.prg", body) for i, body in enumerate(data)]
    code, _, err = run_main(capsys, "disk", "create", str(target), *files, "--label", "TEST")
    assert code == 0, err
    image = target.read_bytes()
    assert [f.data for f in media.read_disk(image)] == data
    assert run_main(capsys, "disk", "create", str(target), *files)[0] == 1
    assert target.read_bytes() == image
    code, out, err = run_main(capsys, "disk", "list", str(target), "--json")
    assert code == 0, err
    header = json.loads(out)
    assert header["name"] == "TEST" and header["disk_id"] == "01"
    assert [e["blocks"] for e in header["entries"]] == [1, 3]
    assert header["entries"][1]["closed"] and header["blocks_free"] > 0
    out = run_main(capsys, "disk", "list", str(target))[1]
    assert '"DEMO1" PRG' in out and "BLOCKS FREE." in out


def test_create(tmp_path, capsys, write):
    src = write("loop.prg", prg(0x801, BASIC))
    p = tmp_path / "loop.p00"
    assert run_main(capsys, "disk", "create", str(p), src)[0] == 0
    item = media.read_p00(p.read_bytes())
    assert item.name == "LOOP" and item.data == prg(0x801, BASIC)
    for ext, files in [
        ("p00", [src, src]),
        ("d64", [src, src]),
        ("x", [src]),
        ("d81", [write("bad.prg", b"x")]),
    ]:
        path = tmp_path / ("fail." + ext)
        assert run_main(capsys, "disk", "create", str(path), *files)[0] == 1
        assert not path.exists()
