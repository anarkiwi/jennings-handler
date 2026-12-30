"""``--workers``: how many threads certify play's start states at once, and the certification
that takes them (``runfacts.certify`` ``workers``, docs/usage.md#workers).
"""

from __future__ import annotations

import argparse
import os
from functools import lru_cache

import numpy as np
from deity_informant_evidence import facts, bankmap, runfacts
from vagrant_moses import freerun, memmap

__all__ = ["DEFAULT", "certify", "count", "options"]

#: The workers a certification takes without ``--workers``.
DEFAULT = 1


def count(text):
    """The worker count ``text`` names: a positive integer, or ``auto`` for the CPUs this
    process may run on.

    Raises:
      argparse.ArgumentTypeError: ``text`` is neither.
    """
    if text == "auto":
        return len(os.sched_getaffinity(0))
    try:
        n = int(text)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError("expected a positive integer or auto, got %r" % text)
    return n


def options(group):
    """Add ``--workers`` to an argparse group or parser."""
    group.add_argument(
        "--workers",
        type=count,
        default=DEFAULT,
        metavar="N",
        help="certify play's songs in up to N threads at once, each holding its own proof "
        "state; auto: one per CPU this process may use (default %(default)s)",
    )


def certify(images, play, volatile, calls, workers=DEFAULT):
    """``deity_informant_evidence.runfacts.certify(images, play, volatile, calls=calls)``, its
    start states certified in up to ``workers`` threads.

    Raises:
      deity_informant_evidence.facts.Unproven: no proof makes the facts of some state exact.
    """
    try:
        got = runfacts.certify(images, play, volatile, calls=calls, workers=workers)
    except facts.Unproven:
        pass
    else:
        if not mapped(images, got):
            return got
    return banked(images, play, calls)


def banked(images, play, calls):
    """Certify all entries against the same page map used for synthesis."""
    return runfacts.certify(images, play, (), calls=calls, machine=machine())


@lru_cache(maxsize=1)
def machine():
    rom = bytearray(65536)
    for base, data in freerun.real_roms().items():
        rom[base : base + len(data)] = data
    pages = np.arange(0, 65536, 256)
    source = np.ones(len(memmap.REGIONS), np.uint8)
    source[memmap.RAM], source[memmap.IO] = 0, 2
    configs = [source[memmap.region(pages, bits)] for bits in range(8)]
    return bankmap.from_pages(configs=configs, rom=rom)


def mapped(images, got):
    """Whether a flat proof needs an indirect vector, port or banked memory view."""
    fetched = got.fetches or {}
    for image in images:
        loaded, stored, code = facts.footprint(got, image)
        if any(0x6C in fetched.get(q, (image[q],)) for q in got.executed):
            return True
        if needs_map(bank_bits(image), loaded | code, stored):
            return True
    return False


def bank_bits(memory):
    """The banking lines ``memory``'s CPU port selects: ``$01`` with its inputs pulled high."""
    return (memory[1] | ~memory[0]) & 7


def needs_map(bits, reads, stores):
    """Whether address masks for reads (including fetches) and stores need banking."""
    if reads[:2].any() or stores[:2].any():
        return True
    if reads[0xA000:0xC000].any() or reads[0xE000:].any():
        return True
    return (bits & 3 == 0 or bits & 4 == 0) and (
        reads[0xD000:0xE000].any() or stores[0xD000:0xE000].any()
    )


def bank_repeat(image, play, limit):
    """Call count to the first banked repeat, or None within the limit."""
    try:
        got = runfacts.certify([image], play, (), limit=limit, machine=machine())
    except facts.Unproven as exc:
        if str(exc).endswith("banked orbit exceeds call limit"):
            return None
        raise
    return got.certificates[0]["calls"]
