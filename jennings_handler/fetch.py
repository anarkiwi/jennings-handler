"""Instruction identity and generation runs for mapped replay histories."""

from functools import cache

import numpy as np
from cloudchaymber.flow.graph import LEN
from cloudchaymber.flow.memory import INDEXED
from cloudchaymber.flow.semantics import INDIRECT, roles
from vagrant_moses import cartridge


@cache
def addressing():
    """Indirect and directly indexed addressing masks by opcode."""
    table = roles()
    return np.array([r.mode in INDIRECT for r in table]), np.array(
        [r.mode in INDEXED for r in table]
    )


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


def storage(address, mapping):
    device, bank = cartridge.chip_at(address, mapping & 7, mapping)
    return device if bank is None else f"{device}{bank}"
