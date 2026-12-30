"""Reopen an unpacked stage and verify the physical memory at its cut."""

import json

import pytest
from asm import assemble
from deity_informant_evidence.trace import Facts
from conftest import run_cli, prg
from jennings import acme
from test_media import magic_desk
from vagrant_moses import roms

from jennings_handler import extract, load_bytes, run
from jennings_handler.extract import _executed, _ranges

needs_roms = pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")


@needs_roms
def test_relocated_stage(write, tmp_path):
    payload = ["INX", "JMP $C001"] + ["NOP"] * 12
    code = assemble(
        {
            0x1000: ["LDX #$0F", "LDA $1100,X", "STA $C000,X", "DEX", "BPL $1002", "JMP $C000"],
            0x1100: payload,
        }
    )
    root = tmp_path / "stages"
    path = write("copy.bin", code)
    args = ["dis", path, "--base", "1000", "--entry", "1000", "--frames", "1", "--run"]
    status, _, err = run_cli(*args, "--stages", "--extract", str(root))
    assert status == 0, err
    manifest = json.loads((root / "manifest.json").read_text())
    first, second = manifest["stages"]
    assert not manifest["resumable"]
    assert first["entry"] == 0x1000 and second["entry"] == 0xC000
    assert first["end"] == second["cycle"] > 0
    assert first["executed_ram"] == [[0x1000, 0x100E]]
    assert first["changed_code"] == []
    assert second["executed_ram"] == [[0xC000, 0xC004]]
    entry = second["entry_code"]
    assert (root / entry["file"]).read_bytes() == prg(0xC000, code[0x100:0x104])
    source = (root / entry["source"]).read_text()
    assert "inx" in source
    assert acme.assemble(source)[0] == code[0x100:0x104]
    assert len(manifest["post_unpack_entries"]) == 1
    candidate = manifest["post_unpack_entries"][0]
    assert (candidate["stage"], candidate["entry"]) == (1, 0xC000)
    assert candidate["store_pcs"] == [0x1005]
    assert candidate["copy_sources"] == [0x1100]
    assert [0xC000, 0x1100, 16, False] in first["copies"]
    assert any(lo <= 0xC000 < hi for lo, hi in second["changed"])
    facts = Facts.loads((root / second["facts"]).read_text())
    assert {0xC000, 0xC001} <= set(facts.starts)
    ram = root / second["ram"]
    assert ram.read_bytes()[0xC000:0xC010] == code[0x100:]
    status, out, err = run_cli("dis", str(ram), "--base", "0000", "--entry", "C000")
    assert status == 0 and "C000  E8" in out, err


@needs_roms
def test_cartridge_preserves_underlying_ram(tmp_path):
    source = magic_desk()
    img = load_bytes(source, name="desk.crt")
    stages = run.stages(img, 20)
    root = tmp_path / "export"
    extract.write(root, img, stages)
    manifest = json.loads((root / "manifest.json").read_text())
    assert (root / manifest["cartridge"]).read_bytes() == source
    first = manifest["stages"][0]
    assert first["cartridge"]["bank"] == 0
    assert (root / first["ram"]).read_bytes() == stages[0].state.ram.tobytes()
    facts = Facts.loads((root / first["facts"]).read_text())
    assert not any(lo <= 0x8009 < hi for lo, hi in first["executed_ram"])
    assert {mapping >> 7 for mapping in facts.banks[0x8009]} == {0, 1}


def test_existing_directory(tmp_path):
    with pytest.raises(run.RunError, match="--extract"):
        extract.write(tmp_path, load_bytes(b"\xea", base=0x1000), [])


@needs_roms
def test_self_modification(write, tmp_path):
    code = assemble(
        {0x1000: ["LDA #$E8", "STA $2000", "STA $100B", "JMP $100B", "NOP", "JMP $100C"]}
    )
    root = tmp_path / "cuts"
    args = ["dis", write("smc.bin", code), "--base", "1000", "--entry", "1000"]
    status, _, err = run_cli(*args, "--extract", str(root))
    assert status == 1 and "--extract needs" in err and not root.exists()
    status, _, err = run_cli(*args, "--run", "--stages", "--frames", "1", "--extract", str(root))
    assert status == 0, err
    first, second = json.loads((root / "manifest.json").read_text())["stages"]
    assert (root / first["ram"]).read_bytes()[0x100B] == 0xEA
    assert (root / second["ram"]).read_bytes()[0x100B] == 0xE8
    assert [0x100B, 0x100C] in second["changed"]
    assert [0x2000, 0x2001] in second["changed"]
    assert second["changed_code"] == [[0x100B, 0x100C]]


def test_bank_boundaries():
    facts = Facts(
        fetches={0x9FFF: [0x4C], 0xFFFF: [0x4C], 0xA100: [0xEA, 0x4C], 0xA200: [0xEA, 0x4C]},
        banks={0x9FFF: [7], 0xFFFF: [0], 0xA100: [7, 0], 0xA200: [7, 0]},
        bank_fetches={(0xA100, 7): [0xEA], (0xA100, 0): [0x4C]},
    )
    assert _ranges(_executed(facts)) == [
        [0x9FFF, 0xA000],
        [0xA100, 0xA103],
        [0xA200, 0xA201],
        [0xFFFF, 65536],
    ]
