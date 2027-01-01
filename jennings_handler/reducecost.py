"""Bounded song orbits and the editable image bytes they identify."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
from deity_informant_evidence import banked, native
from deity_informant_analysis.flow.graph import instruction_bytes
from pypsid import SidFile
from retrochipmap.c64 import PAL
from vagrant_moses import c64

from . import run, song, workers
from .load import sid_image

IO = tuple(range(*span) for span in run.VOLATILE)
RAM = (range(IO[0].start), range(IO[0].stop, 65536))
ADDR, STORE = 65535, 65536
TRACE_CALLS = 2048
POWER_ON = np.frombuffer(c64.poweron_ram(), np.uint8).copy()
POWER_ON[:0x3FF] = 0  # PSID driver RAM clear.


@dataclass(frozen=True)
class Caps:
    """Limits on the calls per state and the individual and average play cycles."""

    calls: int
    max_cycles: int = 100_000
    mean_cycles: float = PAL.cycles_per_frame


def _mask(at):
    out = np.zeros(65536, bool)
    out[at] = True
    return out


def _mapped(memory, pc, args):
    got = banked.measure(memory, pc, workers.machine(), args.calls, args.max_cycles)
    if got.cycles > args.mean_cycles * got.calls:
        raise ValueError("banked play exceeds mean cycle limit")
    keys = np.array(
        [
            (p << 17) | (w << 16) | a
            for (p, w, _), addresses in got.accesses.items()
            for a in addresses
        ],
        np.int64,
    )
    code = _mask([addr for addr, _ in got.fetches])
    return (
        got.calls if got.repeat is not None else args.calls + 1,
        keys,
        _mask(list(got.starts)),
        code,
        True,
    )


def footprint(memory, pc, accesses, edges):
    """``(keys, starts, code, mapped)`` of a flat ``orbit`` of ``pc`` on ``memory``: its
    access keys, the masks of the instruction starts and bytes it ran, and whether those need
    the C64's banking (:func:`workers.needs_map`)."""
    edges = np.asarray(edges, np.uint64)
    starts = _mask(edges & ADDR)
    starts[edges >> 16] = True
    starts[pc] = True
    code = instruction_bytes(memory, starts)
    keys = np.asarray(accesses, np.int64)
    loads = keys & STORE == 0
    mapped = workers.needs_map(
        workers.bank_bits(memory), code | _mask(keys[loads] & ADDR), _mask(keys[~loads] & ADDR)
    )
    return keys, starts, code, mapped


def _orbit(memory, pc, args, explore):
    limit = args.calls
    for limit in (*(n for n in (64, TRACE_CALLS) if n < args.calls), args.calls):
        cpu = native.mpu_of(memory)
        status, n, accesses, edges = cpu.orbit(pc, 0, args.max_cycles, limit, keep=RAM, volatile=IO)
        if status != "open" or cpu.processorCycles > args.calls * args.mean_cycles:
            break
    keys, starts, code, mapped = footprint(memory, pc, accesses, edges)
    valid = status in ("open", "closed")
    if not explore and (mapped or not valid):
        return _mapped(memory, pc, args)
    if not valid:
        raise ValueError("flat play failed")
    if cpu.processorCycles > min(n, limit) * args.mean_cycles:
        raise ValueError("play exceeds mean cycle limit")
    return (n if status == "closed" else limit + 1, keys, starts, code, False)


@dataclass
class Measurement:  # pylint: disable=too-many-instance-attributes
    cost: tuple
    used: np.ndarray
    editable: np.ndarray
    starts: np.ndarray
    data: np.ndarray
    loads: np.ndarray
    states: list
    play: int
    closed: bool
    boot: "Boot"

    @cached_property
    def tables(self):
        """Song-data addresses read by each site that accesses only song data."""
        sites = self.loads >> 17
        edits = {}
        for keys in np.split(self.loads, np.flatnonzero(np.diff(sites)) + 1):
            at = keys & ADDR
            if len(at) and self.data[at].all():
                edits[int(keys[0] >> 17)] = at
        return dict(sorted(edits.items(), key=lambda item: (len(item[1]), item[0])))

    def logs(self, max_cycles):
        """Ordered data accesses, grouped by call."""
        for memory, calls, mapped in self.states:
            count = min(TRACE_CALLS, calls)
            if mapped:
                got = banked.measure(
                    memory, self.play, workers.machine(), count, max_cycles, trace_calls=count
                )
                yield from got.logs
            else:
                cpu = native.mpu_of(memory)
                for _ in range(count):
                    _, log = cpu.run_to_rts_accesses(self.play, 0, max_cycles)
                    yield np.asarray(log, np.uint64)


@dataclass
class Boot:
    """Reusable initialized memories for proposals that leave init's footprint intact."""

    header: bytes
    image: bytes
    memories: tuple
    used: np.ndarray
    stored: np.ndarray

    def patch(self, header, sid):
        if self.header != header or len(self.image) != len(sid.image):
            return None
        delta = np.flatnonzero(
            np.frombuffer(self.image, np.uint8) != np.frombuffer(sid.image, np.uint8)
        )
        at = delta + sid.load_address
        if self.used[at].any():
            return None
        values = np.frombuffer(sid.image, np.uint8)[delta]
        memories = []
        for previous in self.memories:
            memory = np.frombuffer(previous, np.uint8).copy()
            memory[at] = values
            memories.append(memory.tobytes())
        return Boot(header, sid.image, tuple(memories), self.used, self.stored)


def _boot(raw, sid, previous):
    header = raw[: -len(sid.image)]
    if previous is not None and (patched := previous.patch(header, sid)):
        return patched
    play, base = sid.header.play_address, sid.load_address
    img = sid_image(raw)
    traces = []
    states = song.starts(
        img,
        sid.header.init_address or base,
        play,
        run.songs(img),
        run.VOLATILE,
        traces=traces,
    )
    init = np.zeros(65536, bool)
    stored = init.copy()
    for trace, _ in traces:
        init |= instruction_bytes(img.mem, _mask(trace.starts))
        for (_, write), at in trace.accesses:
            init[at] = True
            if write:
                stored[at] = True
    memories = tuple(dict.fromkeys(s.memory for s in states))
    return Boot(header, sid.image, memories, init, stored)


def measure(raw, args, *, explore=None):
    """Measure on the C64, or propose flat edits using a previous Boot with explore."""
    sid = SidFile.parse(raw)
    play = sid.header.play_address
    base = sid.load_address
    if not play or base + len(sid.image) > 65536:
        raise ValueError("need SID with play and contiguous image")
    boot = _boot(raw, sid, explore)
    init, stored = boot.used, boot.stored.copy()
    records = []
    logs = []
    code = np.zeros_like(init)
    starts = code.copy()
    total = 0
    closed = True
    span = slice(base, base + len(sid.image))
    if explore:
        external = ~stored
        external[span] = False
        external[:2] = False
        external[0x100:0x200] = False
    for memory in boot.memories:
        if explore:
            data = np.frombuffer(memory, np.uint8)
            memory = np.where(external, POWER_ON, data).tobytes()
        calls, log, ran, executed, mapped = _orbit(memory, play, args, explore)
        starts |= ran
        code |= executed
        total += calls
        closed &= calls <= args.calls
        records.append((memory, min(calls, args.calls), mapped))
        logs.append(log)
    keys = np.unique(np.concatenate(logs))
    writes = keys & STORE != 0
    stored[keys[writes] & ADDR] = True
    touched = code.copy()
    touched[keys & ADDR] = True
    editable = np.zeros_like(init)
    editable[span] = ~stored[span]
    cost = (total, int(touched[span].sum()), sum(sid.image), len(sid.image))
    return Measurement(
        cost,
        (init | touched)[span],
        editable,
        np.flatnonzero(starts),
        editable & ~code,
        keys[~writes],
        records,
        play,
        closed,
        boot,
    )
