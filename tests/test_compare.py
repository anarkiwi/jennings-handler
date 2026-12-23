import json
from pathlib import Path

from conftest import run_cli
from test_run import needs_roms
from test_temporal import _program


@needs_roms
def test_divergence(write, tmp_path):
    def image(value, name):
        source, *_ = _program(write, f" lda #{value}\n sta $d021\n sta $d400\n sta $0400")
        path = tmp_path / name
        path.write_bytes(Path(source).read_bytes())
        return str(path)

    a = image(1, "a.prg")
    b = image(3, "b.prg")
    args = ["--frames", "2", "--entry", "1000", "--json"]
    assert run_cli("compare", a, a, *args)[:2] == (0, "{}\n")
    status, out, err = run_cli("compare", a, b, *args, "--explain")
    assert status == 1, err
    report = json.loads(out)
    assert [row["code"] for row in report["instruction"]] == ["a901", "a903"]
    assert report["registers"][1]["a"] == 3
    assert report["pixel"]["left"] == 1
    for key in ("ram", "vic", "sid"):
        assert report[key][0]["definitions"][1]["instruction"] == "LDA #$01"
    assert run_cli("compare", a, b, "--frames", "0")[0] == 2


@needs_roms
def test_successor_and_missing_store(write):
    left = write("left.prg", bytes.fromhex("00 10 78 a9 00 f0 03 8d 00 04 4c 08 10"))
    right = write("right.prg", bytes.fromhex("00 10 78 a9 01 f0 03 8d 00 04 4c 08 10"))
    status, out, err = run_cli("compare", left, right, "--entry", "1000")
    assert status == 1, err
    result = json.loads(out)
    assert [r["next"] for r in result["branch"]] == [0x1008, 0x1005]
    assert result["ram"][0] is None and result["ram"][1]["addr"] == 0x400
