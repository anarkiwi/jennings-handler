"""The routine a tune without a play address plays from: found in its interrupts' call tree and
kept only where calling it alone, from the RAM of its first call and given what the machine read
from its devices, repeats the machine's SID writes."""

from array import array
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from types import SimpleNamespace

import numpy as np
from deity_informant_evidence.components import MAX_CYCLES
from jennings.devices.mpu6502 import MPU
from jennings.memory import ObservableMemory
from vagrant_moses import memmap
from vagrant_moses.machine import ACCESS_CHIPS

from . import activation, fetch, interrupt, sidlog

__all__ = ["CALLS", "Player", "find"]

#: Video frames looked at from the end of init, and those compared at a time.
WINDOW, CHUNK = 250, 100
#: Calls compared by default, and the times the mean from one to the next, at most a video
#: frame, that each may take to come.
CALLS, PATIENCE = 300, 4
#: Instructions and data accesses a window holds at most.
HISTORY = 1 << 23
#: Where the handler's caller goes: the stack page below any the calls reach.
STUB = 0x0110
#: The pages a ROM can cover.
BANKED = (0xA000, 0xB000, 0xE000, 0xF000)
DEVICES = range(0xD000, 0xE000)
#: The access log's chips that are devices, and the registers of a SID that are written.
CHIPS = [ACCESS_CHIPS.index(c) for c in ("vic", "sid", "colour", "cia1", "cia2", "io1", "io2")]
SID = ACCESS_CHIPS.index("sid")
REGISTERS, SPAN = 25, 32
CPU = ("pc", "a", "x", "y", "sp", "p")
#: The songs whose machines at the starts looked from are kept.
OPENINGS = 4
#: What a call lacking a load that may yet come returns.
WAITING = object()
#: The end of an interrupt that has not returned.
OPEN = np.iinfo(np.int64).max
INTERRUPT = np.dtype([("op", "u2"), ("start", "u8"), ("nmi", "?")])


@dataclass(frozen=True)
class Player:  # pylint: disable=too-many-instance-attributes
    """``kind`` is ``subroutine`` (``entry`` returns by RTS) or ``handler`` (``entry`` is a
    caller in ``image`` that enters the handler as the CPU does), else why there is none:
    ``silent``, ``jammed``, ``foreground`` (code outside interrupts writes the SID),
    ``sources`` (an NMI and an IRQ do) or ``differs`` (at call ``first``), as known at the first
    difference: a ``foreground`` write after it is not seen. ``image`` is the
    memory the CPU reads at the first call, ``registers`` its A, X, Y and P then, ``sid`` the
    ``(address, value)`` each SID register was last set to before it, ``writes`` the
    ``(address, value)`` SID writes of each call, ``period`` the mean cycles from one call to
    the next and ``reads`` the device addresses the calls load."""

    kind: str
    entry: int | None = None
    handlers: tuple = ()
    image: bytes | None = None
    registers: tuple = ()
    sid: tuple = ()
    calls: int = 0
    writes: tuple = ()
    period: float = 0
    reads: tuple = ()
    first: int | None = None

    def __bool__(self):
        return self.kind in ("subroutine", "handler")


def _window(machine):
    """The history and activations of :data:`WINDOW` frames, the SID writes in them up to the
    last one the foreground makes, the first of them the volume the driver sets, and those after
    it. The machine's events are those since its boot."""
    begin = machine.cycle
    machine.history_arm(HISTORY)
    machine.run(begin + WINDOW * memmap.video(machine.ntsc).cycles_per_frame)
    history = machine.history_array()
    machine.history_disarm()
    entered = [
        (fetch.INTERRUPT, cycle, name == "nmi_entry")
        for cycle, name in machine.events
        if name.endswith("_entry") and cycle >= begin
    ]
    trace = SimpleNamespace(history=history, events=np.array(entered, INTERRUPT), calls=[])
    writes = [w for w in sidlog.drain_writes(machine) if w[0] >= begin]
    frames = _Frames(machine.clone())([w[0] for w in writes])
    outside = np.flatnonzero(frames == 0)
    cut = int(outside[-1]) + 1 if len(outside) else 0
    return history, activation.collect(trace), writes[:cut], writes[cut:]


def _held(writes):
    """``{address: value}`` of the registers the SID `writes` leave."""
    return {memmap.SID_BASE + at: value for _, at, value in writes}


def _installed(history, start):
    """The PC of the first instruction from `start` on that runs from RAM: what the tune put
    in the vector, past any ROM dispatch."""
    for row in history[start:]:
        pc, mapping = int(row["pc"]), int(row["mapping"])
        if fetch.device(pc, mapping) == "ram":
            return pc
    return None


def _handlers(history, calls, nmi):
    """The handlers installed for the interrupts among `calls` that are NMIs, or are not."""
    starts = [c.start for c in calls if c.trigger is not None and bool(c.trigger["nmi"]) == nmi]
    return tuple(sorted({_installed(history, start) for start in starts} - {None}))


def _within(calls, owner):
    """``(the interrupt holding activation `owner` or None, the outermost subroutine it called
    on the way or None)``."""
    top = None
    while owner >= 0:
        call = calls[owner]
        if call.trigger is not None:
            return call, top
        if call.kind == "jsr":
            top = call.entry
        owner = call.parent
    return None, top


def _writers(history, calls, writes):
    """``{whether an NMI: {its outermost subroutine or None}}`` of the SID writes, those of an
    interrupt entered before the history aside."""
    starts, owners = np.array(sorted((a, i) for i, c in enumerate(calls) for a, _ in c.spans)).T
    at = history["cycle"].searchsorted([w[0] for w in writes], "right") - 1
    found = defaultdict(set)
    for owner in np.unique(owners[starts.searchsorted(at, "right") - 1]).tolist():
        irq, top = _within(calls, owner)
        if irq is not None:
            found[bool(irq.trigger["nmi"])].add(top)
    return found


def _view(machine):
    """The memory the CPU reads, with the RAM under the devices."""
    out = bytearray(machine.ram)
    for base in BANKED:
        out[base : base + 0x1000] = bytes(machine.pages[base >> 12][base : base + 0x1000])
    return out


def _caller(image, vector, status):
    """Put a routine at :data:`STUB` that enters the handler `vector` holds as an interrupt of
    code with flags `status` does, and whose RTI returns to an RTS."""
    back = STUB + 14
    pushes = (b for v in (back >> 8, back & 255, status & 0xEF | 0x20) for b in (0xA9, v, 0x48))
    image[STUB : back + 1] = bytes([*pushes, 0x78, 0x6C, vector & 255, vector >> 8, 0xEA, 0x60])
    return STUB


def _alone(image, registers, entry, sids):
    """``(call, reads)``: ``call`` runs `entry`, from `registers` at first, given a call's ``(pc,
    address, value)`` device loads, and returns its writes to `sids`, or None where it does not
    return or loads what the machine did not. Where the loads given are not yet all, one that
    lacks a load is undone and is :data:`WAITING`. ``reads`` collects the device addresses
    loaded."""
    ram = bytearray(image)
    memory = ObservableMemory(subject=ram)
    mpu = MPU(memory=memory)
    _, mpu.x, mpu.y, mpu.p = registers
    writes, inputs, missing, reads = [], defaultdict(deque), [], set()

    def load(address):
        given = inputs[mpu.pc, address]
        reads.add(address)
        if given:
            return given.popleft()
        missing.append((mpu.pc, address))
        return None

    def call(rows, whole=True):
        inputs.clear()
        writes.clear()
        for pc, address, value in rows:
            inputs[pc, address].append(value)
        held = None if whole else (bytes(ram), [getattr(mpu, r) for r in CPU], set(reads))
        depth = mpu.sp
        mpu.run_to_rts(entry, 0, MAX_CYCLES)
        if missing and held:
            missing.clear()
            ram[:] = held[0]
            for register, value in zip(CPU, held[1]):
                setattr(mpu, register, value)
            reads.intersection_update(held[2])
            return WAITING
        if missing or mpu.sp != depth:
            return None
        return _sounds(writes, sids, (0, len(writes)))[0]

    memory.subscribe_to_read(DEVICES, load)
    memory.subscribe_to_write(DEVICES, lambda address, value: writes.append((address, value)))
    return call, reads


def _sounds(writes, sids, bounds):
    """Those of the ``(address, value)`` device `writes` between consecutive `bounds` that set a
    register of a SID: of the one that fills $D400-$D7FF or those based at `sids`."""
    return [
        [
            (a, v)
            for a, v in writes[start:stop]
            if a % SPAN < REGISTERS and (0xD400 <= a < 0xD800 or a - a % SPAN in sids)
        ]
        for start, stop in zip(bounds, bounds[1:])
    ]


class _Frames:
    """The interrupt running at a cycle, as its number among those of `machine` since its boot; 0
    for none. The machine's events are taken from it as they are read."""

    def __init__(self, machine):
        self.machine = machine
        self.at, self.running, self.stack = array("q", [0]), array("q", [0]), [0]
        self.ends = array("q", [OPEN])

    def __call__(self, cycles):
        events = self.machine.events
        self.machine.clear_events()
        for cycle, name in events:
            if name.endswith("_entry"):
                self.stack.append(len(self.ends))
                self.ends.append(OPEN)
            elif name == "rti" and len(self.stack) > 1:
                self.ends[self.stack.pop()] = cycle
            else:
                continue
            self.at.append(cycle)
            self.running.append(self.stack[-1])
        at, running = (np.frombuffer(a, np.int64) for a in (self.at, self.running))
        return running[at.searchsorted(cycles, "right") - 1]

    def over(self, frames, cycle):
        """Whether each of the interrupts `frames` has returned by `cycle`."""
        return np.frombuffer(self.ends, np.int64)[frames] <= cycle


def _pace(history, calls, nmi, entry):
    """The mean cycles, at most a video frame's, from one to the next of the activations `calls`
    of subroutine `entry`, or where it is None of the NMIs, or of the other interrupts."""

    def counts(call):
        if entry is None:
            return call.trigger is not None and bool(call.trigger["nmi"]) == nmi
        return call.kind == "jsr" and call.entry == entry

    at = history["cycle"][[c.start for c in calls if counts(c)]]
    return (int(at.max()) - int(at.min())) / (len(at) - 1) if len(at) > 1 else np.inf


def _begin(machine, entries, end):
    """Run to the first of `entries`, or `end`: ``(image, registers, SID registers set before
    it, cycle)`` there."""
    stops = [machine.breakpoint(entry) for entry in entries]
    machine.run(end)
    for stop in stops:
        machine.clear_breakpoint(stop)
    cpu = machine.mpu
    held = _held(sidlog.drain_writes(machine))
    return _view(machine), (cpu.a, cpu.x, cpu.y, cpu.p), held, machine.cycle


def _accesses(machine):
    """The device accesses of `machine` since the last, with loads of the RAM under them."""
    log, _ = machine.access_array()
    under = ~log["write"] & np.isin(log["addr"], DEVICES)
    return log[(np.isin(log["chip"], CHIPS) | under) & ~log["dummy"]]


def _played(
    machine, entries, count, sids, handler, pace
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Run the machine through its first `count` calls of `entries` that are followed by another:
    every run of a subroutine, of a `handler` the first in an interrupt. Yields ``(image,
    registers, SID registers set before them, cycle of the first)``, then as it runs ``(calls,
    whole, outside, starts)``: a deque of the ``(device loads, writes to `sids`)`` of the calls
    another follows, for the caller to take from the front, the number of calls whose loads are
    all there, whether code outside interrupts has made any writes, and the cycles the calls
    start at. A load is of the call whose interrupt makes it, a write of the latest call; a
    call's loads are all there once its interrupt has returned or made a later call. The first
    call has as long to come as `count` calls `pace` cycles apart have."""
    frame = memmap.video(machine.ntsc).cycles_per_frame
    begin, end = (
        machine.cycle + int(WINDOW * frame + PATIENCE * count * gap)
        for gap in (min(frame, pace), frame)
    )
    yield _begin(machine, entries, begin)
    starts, marks, rows = [machine.cycle], [], []
    machine.set_trap(lambda mc: marks.append(mc.cycle), set(entries))
    machine.access_arm(HISTORY)
    running = _Frames(machine)
    # The number, start and interrupt of each call that may still load.
    live = np.array([[0], starts, running(starts)])
    given, calls, outside, limit = {}, deque(), False, end if machine.cycle < begin else begin
    while len(starts) <= count and machine.cycle < limit and not machine.jammed:
        machine.run(min(limit, machine.cycle + CHUNK * frame))
        rows.append(_accesses(machine))
        fresh = np.array([marks, running(marks)], np.int64)
        marks.clear()
        if handler:
            _, taken = np.unique(np.append(live[2], fresh[1]), return_index=True)
            taken = np.sort(taken) - live.shape[1]
            fresh = fresh[:, taken[taken >= 0]]
        if not fresh.size:
            continue
        numbers = np.arange(len(starts), len(starts) + fresh.shape[1])
        live = np.hstack([live, [numbers, *fresh]])
        first, begun = len(starts) - 1, [starts[-1], *fresh[0].tolist()]
        starts += begun[1:]
        pace = min(frame, (starts[-1] - starts[0]) / (len(starts) - 1))
        limit = min(end, starts[0] + int(WINDOW * frame + PATIENCE * count * pace))
        rows = np.concatenate(rows)
        cut = rows["cycle"].searchsorted(starts[-1])
        ready, rows = rows[:cut], [rows[cut:]]

        writes = ready[ready["write"]]
        audible = writes["cycle"][writes["chip"] == SID]
        outside = outside or bool((running(audible) == 0).any())
        bounds = writes["cycle"].searchsorted(begun).tolist()
        sounds = _sounds(writes[["addr", "value"]].tolist(), sids, bounds)
        given = {n: given[n] for n in range(first - len(calls), first)}
        for number, made in enumerate(sounds[: max(count - first, 0)], first):
            given[number] = []
            calls.append((given[number], made))

        live = live[:, np.lexsort(live[1:])]
        loads = ready[~ready["write"]]
        within = running(loads["cycle"])
        keys = live[2] * end + live[1]
        slot = keys.searchsorted(within * end + loads["cycle"], "right") - 1
        owned = (slot >= 0) & (live[2][slot] == within)
        loads = loads[owned][["pc", "addr", "value"]].tolist()
        for call, row in zip(live[0][slot[owned]].tolist(), loads):
            if call in given:
                given[call].append(row)

        latest = np.append(live[2][1:] != live[2][:-1], True)
        live = live[:, latest & ~running.over(live[2], starts[-1])]
        yield calls, int(live[0].min()), outside, starts
    yield calls, len(starts), outside, starts


def _attempt(
    machine, held, entry, handlers, vector, pace, count
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """The :class:`Player` of subroutine `entry`, or where it is None of the installed `handlers`
    entered through `vector`, `pace` cycles apart, on a clone of `machine` whose SIDs were
    `held`. The machine stops at the first call that differs."""
    sids = set(machine.sids)
    kind = "handler" if entry is None else "subroutine"
    entries = handlers if entry is None else [entry]
    played = _played(machine.clone(), entries, count, sids, entry is None, pace)
    image, registers, sid, begin = next(played)
    if entry is None:
        entry = _caller(image, vector, registers[3])
    call, reads = _alone(image, registers, entry, sids)
    actual, first, outside, starts = [], None, False, [begin]
    for calls, whole, outside, starts in played:
        while calls and first is None:
            loads, writes = calls[0]
            got = call(loads, len(actual) < whole)
            if got is WAITING:
                break
            if got != writes:
                first = len(actual)
            actual.append(writes)
            calls.popleft()
        if first is not None:
            actual += [writes for _, writes in calls]
            break
    reads = tuple(sorted(reads))
    if first is not None or not any(actual):
        why = "foreground" if outside else "silent" if first is None else "differs"
        first = len(actual) if first is None else first
        return Player(why, None, handlers, calls=len(actual), reads=reads, first=first)
    sid = tuple({**held, **sid}.items())
    period = float(starts[len(actual)] - begin) / len(actual)
    calls = len(actual), tuple(map(tuple, actual)), period
    return Player(kind, entry, handlers, bytes(image), registers, sid, *calls, reads)


@lru_cache(maxsize=OPENINGS)
def _opening(sid, song, devices):
    """What :func:`find` knows of 1-based `song` of the file `sid` on the SIDs `devices`
    whatever the number of calls: the :class:`Player` where there is none to try, else the
    arguments of each :func:`_attempt` but the last. The machines of these are only cloned."""
    machine, _ = interrupt.started(sid, song, devices, False)
    fresh = machine.clone()
    begin = machine.cycle
    history, calls, before, writes = _window(machine)
    begin = before[-1][0] if before else begin
    writers = _writers(history, calls, writes) if writes and calls else {}
    if not writers:
        return Player("jammed" if machine.jammed else "foreground" if len(before) > 1 else "silent")
    if len(writers) > 1:
        return Player("sources")
    ((nmi, tops),) = writers.items()
    handlers = _handlers(history, calls, nmi)
    vector = memmap.CPU_NMI_VECTOR if nmi else memmap.CPU_IRQ_VECTOR
    entries = (*tops, None) if len(tops) == 1 and None not in tops else (None,)
    fresh.run(begin)
    starts = (fresh, _held(before)), (machine, _held(before + writes))
    paces = [(entry, handlers, vector, _pace(history, calls, nmi, entry)) for entry in entries]
    return tuple((*start, *pace) for start, pace in product(starts, paces))


def find(img, song=1, count=CALLS):
    """The :class:`Player` of 1-based `song` of a SID without a play address, compared with the
    machine over `count` calls."""
    opening = _opening(bytes(img.sid), song, sidlog.devices(img))
    if isinstance(opening, Player):
        return opening
    for attempt in opening:
        got = _attempt(*attempt, count)
        if got:
            break
    return got
