"""Instruction identity and generation runs for mapped replay histories."""

from functools import cache

import dejennings
import numpy as np
from deity_informant_6502 import isa
from deity_informant_analysis.flow.graph import LEN
from deity_informant_analysis.flow.memory import INDEXED
from deity_informant_analysis.flow.semantics import INDIRECT, roles
from vagrant_moses import cartridge
from vagrant_moses.machine import ACCESS_CHIPS

RAM = ACCESS_CHIPS.index("ram")
INTERRUPT = 256
"""Opcode column of the transfers an interrupt entry makes."""


@cache
def addressing():
    """Indirect and directly indexed addressing masks by opcode."""
    table = roles()
    return np.array([r.mode in INDIRECT for r in table]), np.array(
        [r.mode in INDEXED for r in table]
    )


@cache
def touches(attr, name):
    """Opcodes whose ``reads`` or ``writes`` include a register or flag."""
    return np.array([name in getattr(r, attr) for r in roles()])


@cache
def branches():
    return np.array([isa.is_branch(op) for op in range(256)])


def real(events):
    """Transfers an instruction addresses, excluding dummy cycles and interrupt entry."""
    return np.logical_not(events["dummy"]) & (events["op"] < INTERRUPT)


def stores(events):
    return events["write"] & real(events)


def base(raw, ops):
    """Zero page or absolute operand of fetched instruction bytes."""
    return raw[..., 1].astype(int) | (raw[..., 2].astype(int) << 8) * (LEN[ops] == 3)


def text(pc, raw):
    """Disassemble one instruction from its fetched bytes."""
    ram = bytearray(65536)
    for offset, byte in enumerate(raw):
        ram[(pc + offset) & 65535] = byte
    return dejennings.insn_text(ram, pc, upper=True)[1]


def instruction(row):
    """Hex encoding of the executed bytes, excluding fetch lookahead."""
    raw = row["bytes"]
    return raw[: LEN[raw[0]]].tobytes().hex()


def mapped_sites(rows, indices=slice(None)):
    """Pack the 16-bit mapping and PC of each selected site."""
    return (rows["mapping"][indices].astype(np.uint32) << 16) | rows["pc"][indices]


def versions(rows):
    """Pack mapping and little-endian instruction bytes, independent of PC."""
    op, low, high = rows["bytes"].T
    size = LEN[op]
    code = rows["mapping"].astype(np.uint64) << 24
    code |= op
    code |= np.where(size >= 2, low, 0).astype(np.uint64) << 8
    code |= np.where(size == 3, high, 0).astype(np.uint64) << 16
    return code


def keys(rows):
    """Include the PC when matching fetches across histories."""
    return (versions(rows) << 16) | rows["pc"]


def normalize(raw):
    """Clear trailing bytes in a private fetch buffer and return opcode lengths."""
    sizes = LEN[raw[:, 0]]
    raw[sizes < 3, 2] = 0
    raw[sizes < 2, 1] = 0
    return sizes


def generations(rows, target=None):
    """Stable per-PC runs of identical mapped instruction bytes within one batch."""
    pcs = rows["pc"]
    if target is None:
        order = np.argsort(pcs, kind="stable")
    else:
        near = np.flatnonzero((pcs - ((target - 2) & 65535)) <= 4)
        order = near[np.argsort(pcs[near], kind="stable")]
    if not order.size:
        return
    sites = pcs[order]
    maps = rows["mapping"][order]
    raw = rows["bytes"][order]
    sizes = normalize(raw)
    changes = (sites[1:] != sites[:-1]) | (maps[1:] != maps[:-1])
    changes |= (raw[1:] != raw[:-1]).any(axis=1)
    start = 0
    for stop in np.append(np.flatnonzero(changes), len(order) - 1):
        yield int(order[start]), int(order[stop]), int(stop - start + 1), raw[
            start, : sizes[start]
        ].tobytes()
        start = stop + 1


def device(address, mapping):
    """The device a packed ``mapping`` puts at ``address``: ``ram``, a ROM or a cartridge chip."""
    return cartridge.chip_at(address, mapping & 7, mapping)[0]


def storage(address, mapping):
    """:func:`device`, with a cartridge chip's bank."""
    chip, bank = cartridge.chip_at(address, mapping & 7, mapping)
    return chip if bank is None else f"{chip}{bank}"
