"""``--workers``: how many threads certify play's start states at once, and the certification
that takes them (awhbitahl's ``facts.certify`` ``workers``, docs/usage.md#workers)."""

from __future__ import annotations

import argparse
import os
from collections import defaultdict
from dataclasses import replace
from functools import lru_cache

import numpy as np
from awhbitahl import facts, bankmap, freerun, runfacts
from vagrant_moses import memmap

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
    """``awhbitahl.facts.certify(images, play, volatile, values=True, calls=calls)``, its
    start states certified in up to ``workers`` threads.

    Raises:
      awhbitahl.facts.Unproven: no proof makes the facts of some state exact.
    """
    try:
        got = facts.certify(images, play, volatile, values=True, calls=calls, workers=workers)
    except facts.Unproven:
        pass
    else:
        if not _mapped(images, got):
            return got
    counts = [calls] * len(images) if calls is None or isinstance(calls, int) else calls
    return facts.joined(_banked(image, play, n) for image, n in zip(images, counts, strict=True))


@lru_cache(maxsize=1)
def _machine():
    rom = bytearray(65536)
    for base, data in freerun.real_roms().items():
        rom[base : base + len(data)] = data
    pages = np.arange(0, 65536, 256)
    source = np.ones(len(memmap.REGIONS), np.uint8)
    source[memmap.RAM], source[memmap.IO] = 0, 2
    configs = [source[memmap.region(pages, bits)] for bits in range(8)]
    return bankmap.from_pages(configs=configs, rom=rom)


def _banked(image, play, calls):
    got = runfacts.certify([image], play, (), calls=calls, machine=_machine())
    fetches = defaultdict(set)
    for (addr, _), values in got.bank_fetches.items():
        fetches[addr].update(values)
    fetched = {a: frozenset(vs) for a, vs in fetches.items()}
    own = {"edges": sorted(got.edges), "fetches": fetched, "cells": {}, "dead": [], "live": []}
    record = dict(got.certificates[0], form="banked", own=own)
    return replace(got, certificates=(record,), fetches=fetched)


def _mapped(images, got):
    """Whether a flat certificate depends on the port, ROM or RAM behind I/O."""
    for image in images:
        loaded, stored, code = facts.footprint(got, image)
        bits = (image[1] | ~image[0]) & 7
        if needs_map(bits, loaded | code, stored):
            return True
    return False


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
        got = runfacts.certify([image], play, (), limit=limit, machine=_machine())
    except facts.Unproven as exc:
        if str(exc).endswith("banked orbit exceeds call limit"):
            return None
        raise
    return got.certificates[0]["calls"]
