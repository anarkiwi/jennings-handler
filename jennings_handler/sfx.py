"""Written regions from pydexomizer's native C64 SFX replay."""

import numpy as np
from pydexomizer import SfxError
from pydexomizer.sfx import _C64Memory, _entry_point, _run, _settle

_LOW = 0x0400
_STEPS = 8_000_000


def recover(prg, entry=None):
    """Collect disjoint written regions outside the low-memory decruncher."""
    load = int.from_bytes(prg[:2], "little")
    if len(prg) < 3 or load + len(prg) - 2 > 65536:
        raise SfxError("invalid SFX address range")
    machine = _C64Memory()
    machine.ram[load : load + len(prg) - 2] = prg[2:]
    machine.ram[1] = 0x37
    address = _entry_point(machine.ram, load, entry)
    if not _LOW <= address < 65536:
        raise SfxError("invalid SFX loader entry")
    cpu = machine.cpu()
    cpu.pc = address
    cpu.sp = 0xF6
    cpu.p = 0
    _run(cpu, (0, _LOW), _STEPS, "setup")
    while cpu.sp != 0xF6:
        _settle(cpu, _STEPS)
        _run(cpu, (0, _LOW), _STEPS, "setup")
    machine.start_trace()
    _run(cpu, (_LOW, 65536), _STEPS, "decrunch")
    mask = np.frombuffer(machine.written, dtype=bool)
    edges = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    spans = sorted(edges.reshape(-1, 2).tolist(), key=lambda pair: pair[0] - pair[1])
    for start, end in spans:
        if end <= _LOW:
            continue
        yield {
            "family": "Exomizer",
            "variant": "sfx",
            "address": address,
            "entry": cpu.pc,
            "cycles": cpu.processorCycles,
            "output_start": start,
            "output_length": end - start,
            "evidence": "emulated SFX write region",
        }, bytes(machine.ram[start:end])
