"""``--workers``: how many threads certify play's start states at once, and the certification
that takes them (awhbitahl's ``runfacts.certify`` ``workers``, docs/usage.md#workers)."""

from __future__ import annotations

import argparse
import dataclasses
import os

from awhbitahl import facts, runfacts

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
    got = runfacts.certify(images, play, volatile, calls=calls, workers=workers)
    return dataclasses.replace(got, assumed=tuple(facts.ASSUMED))
