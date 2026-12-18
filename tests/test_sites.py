from pathlib import Path

import numpy as np
from awhbitahl.coverage import CoverageMPU, call
from awhbitahl.coverage.elf import load_elf

from jennings_handler import sites

SEQUENCER = Path(__file__).parent / "fixtures" / "sequencer" / "sequencer.bin.elf"


def test_sites_lists_each_access_and_its_instructions(tmp_path, capsys):
    mem, syms = load_elf(SEQUENCER)
    mpu = CoverageMPU(memory=np.asarray(mem).tolist())
    call(mpu, syms["init"], a=0)
    path = tmp_path / "state.bin"
    path.write_bytes(bytes(mpu.memory[:0x10000]))
    argv = [str(path), "--pc", "%X" % syms["play"], "E2", "D400", "--calls", "8"]
    assert sites.main(argv) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "$00E2:" and "$D400:" in out
    stores = [i for i, line in enumerate(out) if line.startswith(" store at $")]
    assert stores and all(out[i + 1].startswith("  ") for i in stores)
    assert any("$E2" in line for line in out[1:])
