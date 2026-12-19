import importlib.util
from pathlib import Path

import numpy as np
import pytest
from awhbitahl.coverage import CoverageMPU, call
from awhbitahl.coverage.elf import load_elf
from conftest import PLAYER, PLAYER_LOAD, TABLE

from jennings_handler import sites

SEQUENCER = Path(__file__).parent / "fixtures" / "sequencer" / "sequencer.bin.elf"
PLAY = PLAYER_LOAD + 3


def key(pc, store, addr):
    return pc << 17 | store << 16 | addr


def player():
    """The 64K image init leaves: :data:`conftest.PLAYER` loaded, its index at $FB zero."""
    mem = bytearray(0x10000)
    mem[PLAYER_LOAD : PLAYER_LOAD + len(PLAYER)] = PLAYER
    return bytes(mem)


def sequencer():
    mem, syms = load_elf(SEQUENCER)
    mpu = CoverageMPU(memory=np.asarray(mem).tolist())
    call(mpu, syms["init"], a=0)
    return bytes(mpu.memory[:0x10000]), syms["play"]


@pytest.mark.parametrize("calls", [1, 3, 8, 64])
def test_accesses_are_those_the_calls_make(calls):
    """LDX $FB, LDA $1020,X over the indexes the calls reach, STA $D400, STX $FB."""
    want = [key(0x100B, 0, 0xFB)]
    want += [key(0x100D, 0, TABLE + i) for i in range(min(calls, 8))]
    want += [key(0x1010, 1, 0xD400), key(0x101A, 1, 0xFB)]
    assert sites.accesses(player(), PLAY, calls).tolist() == want


@pytest.mark.skipif(
    importlib.util.find_spec("awhbitahl.segments") is None, reason="awhbitahl has no segments"
)
@pytest.mark.parametrize("calls", [1, 8, 4096])
def test_accesses_match_segments_cut(calls):
    from awhbitahl import segments  # pylint: disable=import-outside-toplevel

    for state, pc in ((player(), PLAY), sequencer()):
        cut = np.unique(segments.cut(state, pc, calls, ()).accesses)
        assert np.array_equal(sites.accesses(state, pc, calls), cut)


def test_sites_lists_each_access_and_its_instructions(tmp_path, capsys):
    state, play = sequencer()
    path = tmp_path / "state.bin"
    path.write_bytes(state)
    argv = [str(path), "--pc", "%X" % play, "E2", "D400", "--calls", "8"]
    assert sites.main(argv) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "$00E2:" and "$D400:" in out
    stores = [i for i, line in enumerate(out) if line.startswith(" store at $")]
    assert stores and all(out[i + 1].startswith("  ") for i in stores)
    assert any("$E2" in line for line in out[1:])
