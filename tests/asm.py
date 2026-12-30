"""Test helpers: programs assembled into an MPU, run to an address, and coverage.py data."""

import coverage
from deity_informant_6502.vm import PcodeMPU
from jennings.assembler import Assembler


def build_mpu(statements, org, mpu_class, **mem):
    """A ``mpu_class(pc=org)`` with ``statements`` assembled at ``org`` and ``m<hex addr>=value``
    bytes poked."""
    mpu = mpu_class(pc=org)
    asm, pc = Assembler(mpu), org
    for st in statements:
        code = asm.assemble(st, pc)
        assert code is not None, st
        mpu.memory[pc : pc + len(code)] = code
        pc += len(code)
    for addr, val in mem.items():
        mpu.memory[int(addr[1:], 16)] = val
    return mpu


def run_to(mpu, end, limit=1000):
    """Step ``mpu`` until its PC is ``end``."""
    for _ in range(limit):
        if mpu.pc == end:
            return mpu
        mpu.step()
    raise AssertionError("did not reach %04X" % end)


def load_coverage(directory, data_file):
    """A loaded ``coverage.Coverage`` of ``data_file``, configured by an rc file written in
    ``directory`` that enables deity_informant_evidence's plugin and branch coverage."""
    rc = directory / "rc"
    rc.write_text("[run]\nplugins = deity_informant_evidence.coverage.plugin\nbranch = True\n")
    c = coverage.Coverage(data_file=str(data_file), config_file=str(rc))
    c.load()
    return c


def assemble(blocks):
    """The bytes from the lowest to the highest address of ``blocks`` ``{org: statements}``,
    each block assembled at its ``org`` and the gaps zero."""
    asm, placed = Assembler(PcodeMPU()), {}
    for org, statements in blocks.items():
        pc = org
        for st in statements:
            code = asm.assemble(st, pc)
            assert code is not None, st
            placed.update((pc + k, b) for k, b in enumerate(code))
            pc += len(code)
    lo, hi = min(placed), max(placed) + 1
    return bytes(placed.get(a, 0) for a in range(lo, hi))
