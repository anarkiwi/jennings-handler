"""Play certification, bounded synthesis and whole-state recurrence."""

from dataclasses import dataclass
from functools import partial
import numpy as np
from awhbitahl import facts, native, provenance, synth, trace, synthdomain
from cloudchaymber import frontier
from cloudchaymber.flow.graph import instruction_bytes
from darc_cyty import cells, extents
from vagrant_moses.regnames import lookup
from . import mapped, run, song
from . import workers as pool


@dataclass
class Analysis:  # pylint: disable=too-many-instance-attributes
    observed: trace.Facts
    states: list
    got: facts.Facts
    lay: extents.Layout
    synthetic: synth.Synthesized | None
    sides: dict
    counts: list
    play: int

    @property
    def joined(self):
        both = self.got if self.synthetic is None else synth.join(self.got, self.synthetic)
        return self.observed.union(
            trace.Facts(
                starts=both.executed,
                edges=both.edges,
                fetches=both.fetches or {},
                accesses=both.accesses,
                banks=both.banks or {},
                bank_fetches=both.bank_fetches or {},
                bank_accesses=both.bank_accesses or {},
            )
        )

    @property
    def notes(self):
        """``{pc: [text]}``: each one-way side's outcome on its branch's row, with how synth's
        search ended it where that differs (its ``Evidence`` record's ``kind``)."""
        if self.synthetic is None:
            return {}
        records = self.synthetic.evidence.records or {}
        out = {}
        for (pc, target), outcome in sorted(self.sides.items()):
            rec = records.get((pc, target))
            kind = f" ({rec.kind})" if rec is not None and rec.kind != outcome else ""
            out.setdefault(pc, []).append(f"side ${target:04X} {outcome}{kind}")
        return out


def starts(img, want):
    entries = {why: pc for pc, why in img.entries.items()}
    if run.program(img) or "play" not in entries:
        raise run.RunError("need a .sid with a play address")
    states = song.starts(img, entries["init"], entries["play"], run.songs(img, want), run.VOLATILE)
    return states, entries["play"]


def analyze(img, observed, want=(), calls=None, workers=pool.DEFAULT):
    states, play = starts(img, want)
    counts = [(s, (calls or {}).get(s)) for s in run.songs(img, want)]
    images = [bytes(s.memory) for s in states]
    got = pool.certify(images, play, run.VOLATILE, [n for _, n in counts], workers)
    targets = {}
    if got.banks is None:
        lay = extents.layout(got, images, [play], run.VOLATILE, lookup)
        bounds = cells.synth_bounds(lay)
        syn = synth.synth(states, play, run.VOLATILE, got, quiet=True, **bounds)
        if any(pool.mapped([r.state], r.facts) for r in syn.runs):
            got = pool.banked(images, play, [n for _, n in counts])
        else:
            targets = synthdomain.dispatched(bounds["dispatch"])[0]
    if got.banks is not None:
        lay = extents.layout(got, images, [play], run.VOLATILE, lookup, machine=pool.machine())
        syn = synth.synth(
            states,
            play,
            (),
            got,
            machine=pool.machine(),
            verify=partial(mapped.verify, img, play),
            quiet=True,
        )
    missing = frontier.frontier(
        images[0],
        set(observed.starts) & got.executed,
        set(map(tuple, observed.edges)),
        observed.fetches,
        targets,
    )
    sides = {f[:2]: "taken" for f in missing if f[:2] in got.edges}
    sides.update({s[:2]: ("open" if s.outcome == "unread" else s.outcome) for s in syn.sides})
    return Analysis(observed, states, got, lay, syn, sides, counts, play)


def repeat(states, play, limit):
    if limit < 1:
        raise run.RunError("need a positive call limit")
    repeats = {}
    for state in states:
        status, n, accesses, edges = native.mpu_of(state.memory).orbit(
            play,
            0,
            provenance.MAX_CYCLES,
            limit,
            keep=(range(run.VOLATILE[0][0]), range(run.VOLATILE[0][1], 65536)),
            volatile=tuple(range(*r) for r in run.VOLATILE),
        )
        masks = np.zeros((2, 65536), bool)
        packed = np.asarray(accesses, np.uint64)
        masks[(packed >> 16) & 1, packed & 65535] = True
        starts_mask = np.zeros(65536, bool)
        starts_mask[play] = True
        starts_mask[np.asarray(edges, np.uint64) & 65535] = True
        code = instruction_bytes(state.memory, starts_mask)
        bits = (state.memory[1] | ~state.memory[0]) & 7
        if status not in ("open", "closed") or pool.needs_map(bits, masks[0] | code, masks[1]):
            repeats[state.label + 1] = pool.bank_repeat(state.memory, play, limit)
            continue
        repeats[state.label + 1] = n if status == "closed" else None
    return repeats
