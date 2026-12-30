"""Print the instructions of an entry's calls that access given addresses, from a RAM dump.

    python -m jennings_handler.sites STATE --pc ENTRY ADDR... [--calls N] [--around BYTES]

Each ``ADDR`` (hex) is listed with the PCs that load or store it over the calls, then each such
instruction is disassembled with the bytes around it.
"""

from __future__ import annotations

import argparse
import sys

import dejennings as dj
import numpy as np
from deity_informant_evidence import runfacts


def _hex(text):
    return int(text, 16)


def accesses(state, pc, calls):
    """The sorted access keys (``pc << 17 | store << 16 | address``) of the first ``calls``
    calls of ``pc`` from ``state``, as deity_informant_evidence's length mode observes them."""
    got = runfacts.certify([bytes(state)], pc, (), calls=calls).accesses
    keys = [q << 17 | int(store) << 16 | a for (q, store), at in got.items() for a in at]
    return np.unique(np.asarray(keys, dtype=np.int64))


def listing(state, start, stop):
    """The linear disassembly lines of ``state`` from ``start`` up to ``stop``."""
    rows = dj.text(dj.linear(bytes(state)[:0x10000], start, min(stop, 0x10000))).splitlines()
    return ["  " + row for row in rows]


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="jennings_handler.sites", description=__doc__.split("\n", maxsplit=1)[0]
    )
    ap.add_argument("state")
    ap.add_argument("addrs", nargs="+", type=_hex, metavar="ADDR")
    ap.add_argument("--pc", type=_hex, required=True, help="the entry, hex")
    ap.add_argument("--calls", type=int, default=4096)
    ap.add_argument("--around", type=int, default=12, help="bytes listed after each site")
    args = ap.parse_args(argv)
    with open(args.state, "rb") as f:
        state = f.read()
    keys = accesses(state, args.pc, args.calls)
    for addr in args.addrs:
        mine = keys[keys & 0xFFFF == addr]
        print("$%04X:" % addr)
        for key in mine.tolist():
            pc, kind = key >> 17, ("load", "store")[key >> 16 & 1]
            print(" %s at $%04X" % (kind, pc))
            print("\n".join(listing(state, pc, pc + args.around)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
