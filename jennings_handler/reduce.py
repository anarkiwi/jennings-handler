"""Delta reduction of PSID images with a replayable edit log."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys

from awhbitahl import native, provenance
from cloudchaymber.flow.graph import instruction_bytes
import numpy as np
from pypsid import SidFile
from tqdm import tqdm

from . import run, song as song_init
from .load import sid_image

FIELDS = {"songs": 14, "start_song": 16, "init": 10, "speed": 18}
IO = tuple(range(*span) for span in run.VOLATILE)
RAM = (range(IO[0].start), range(IO[0].stop, 65536))


@dataclass
class Measurement:
    cost: tuple
    used: np.ndarray
    tables: list
    written: np.ndarray


def _orbit(memory, pc, a, limit, args):
    cpu = native.mpu_of(memory)
    status, n, accesses, edges = cpu.orbit(pc, a, args.max_cycles, limit, keep=RAM, volatile=IO)
    calls = min(n, limit)
    if status not in ("open", "closed") or cpu.processorCycles > calls * args.mean_cycles:
        raise ValueError(f"call at ${pc:04X} failed ({status})")
    starts = np.zeros(65536, bool)
    starts[pc] = True
    starts[np.asarray(edges) & 65535] = True
    return calls, np.asarray(accesses), instruction_bytes(memory, starts)


def measure(raw, args):
    sid = SidFile.parse(raw)
    head = sid.header
    base = sid.load_address
    if not head.play_address or base + len(sid.image) > 65536:
        raise ValueError("need SID with play and contiguous image")
    img = sid_image(raw)
    traces = []
    init = head.init_address or base
    states = song_init.starts(
        img,
        init,
        head.play_address,
        run.songs(img),
        run.VOLATILE,
        traces=traces,
        limit=args.max_cycles,
    )
    code = np.zeros(65536, bool)
    logs = []
    total = 0
    for state, (trace, cycles) in zip(states, traces):
        if cycles > args.mean_cycles:
            raise ValueError(f"init at ${init:04X} exceeds mean cycle limit")
        init_log = np.array(
            [(pc << 17) | (store << 16) | a for (pc, store), at in trace.accesses for a in at],
            dtype=np.uint64,
        )
        starts = np.zeros_like(code)
        starts[trace.starts] = True
        init_code = instruction_bytes(img.mem, starts)
        calls, play_log, play_code = _orbit(state.memory, head.play_address, 0, args.calls, args)
        total += calls
        logs.extend((init_log, play_log))
        code |= init_code | play_code
    accesses = np.unique(np.concatenate(logs))
    used = code.copy()
    used[accesses & 65535] = True
    stored = (accesses & 65536) != 0
    written = np.zeros_like(used)
    written[accesses[stored] & 65535] = True
    loads = accesses[~stored]
    addrs = loads & 65535
    loads = loads[(addrs >= base) & (addrs < base + len(sid.image)) & ~code[addrs]]
    tables = np.split((loads & 65535).astype(int) - base, np.flatnonzero(np.diff(loads >> 17)) + 1)
    used = used[base : base + len(sid.image)]
    return Measurement(
        (total, int(used.sum()), sum(sid.image), len(raw)),
        used,
        tables,
        written[base : base + len(sid.image)],
    )


def _header(raw, **fields):
    data = bytearray(raw)
    for field, value in fields.items():
        offset = FIELDS[field]
        size = 4 if field == "speed" else 2
        data[offset : offset + size] = value.to_bytes(size, "big")
    return bytes(data)


def _edit(old, new):
    before, after = map(SidFile.parse, (old, new))
    fields = {}
    for name, offset in FIELDS.items():
        end = offset + (4 if name == "speed" else 2)
        pair = [int.from_bytes(data[offset:end], "big") for data in (old, new)]
        if pair[0] != pair[1]:
            fields[name] = pair
    a, b = map(lambda sid: np.frombuffer(sid.image, np.uint8), (before, after))
    n = min(a.size, b.size)
    changed = np.flatnonzero(a[:n] != b[:n]).tolist()
    changed.extend(range(n, max(a.size, b.size)))
    changes = [
        [
            before.load_address + i,
            before.image[i] if i < a.size else None,
            after.image[i] if i < b.size else None,
        ]
        for i in changed
    ]
    return {"header": fields, "bytes": changes}


def replay(raw, manifest):
    if sha256(raw).hexdigest() != manifest["input_sha256"]:
        raise ValueError("input mismatch")
    for step in manifest["changes"]:
        sid = SidFile.parse(raw)
        body = bytearray(sid.image)
        for addr, old, new in step["bytes"]:
            i = addr - sid.load_address
            if old is None:
                body.append(new)
            elif new is not None:
                body[i] = new
        updated = (
            _header(raw[: -len(sid.image)], **{k: v[1] for k, v in step["header"].items()})
            + body[: step["size"]]
        )
        if _edit(raw, updated) != {"header": step["header"], "bytes": step["bytes"]}:
            raise ValueError("edit mismatch")
        raw = updated
    if sha256(raw).hexdigest() != manifest["sha256"]:
        raise ValueError("output mismatch")
    return raw


def _test(args, path, raw):
    path.write_bytes(raw)
    cmd = shlex.split(args.test)
    if "{}" not in args.test:
        cmd.append("{}")
    try:
        result = subprocess.run(
            [part.replace("{}", str(path)) for part in cmd],
            timeout=args.timeout,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    if result.returncode:
        return None
    if args.metric:
        match = re.search(rb"reduce-cost:\s*(\d+)", result.stdout)
        return int(match[1]) if match else None
    return 0


class Search:  # pylint: disable=too-many-instance-attributes
    def __init__(self, args, path, progress):
        self.args = args
        self.path = path
        self.progress = progress
        self.raw = args.source.read_bytes()
        self.info = measure(self.raw, args)
        self.changes = []
        try:
            self.metric = _test(args, path, self.raw)
        except KeyboardInterrupt:
            self.metric = None
        self.before = self.cost

    @property
    def cost(self):
        return (self.metric, *self.info.cost)

    def accept(self, raw):
        self.progress.update()
        if raw == self.raw:
            return False
        try:
            info = measure(raw, self.args)
        except (ValueError, RuntimeError):
            return False
        if not self.args.metric and info.cost >= self.info.cost:
            return False
        metric = _test(self.args, self.path, raw)
        if metric is None or (metric, *info.cost) >= self.cost:
            return False
        edit = _edit(self.raw, raw)
        self.changes.append(
            dict(edit, **{"pass": self.progress.desc, "size": len(SidFile.parse(raw).image)})
        )
        self.raw, self.info, self.metric = raw, info, metric
        return True

    def zero(self, indices):
        if not indices.size:
            return
        data = bytearray(self.raw)
        body = np.frombuffer(data, np.uint8)[-len(self.info.used) :]
        indices = indices[body[indices] != 0]
        if not indices.size:
            return
        body[indices] = 0
        if not self.accept(bytes(data)) and len(indices) > 1:
            for half in np.array_split(indices, 2):
                self.zero(half)


def _songs(search):
    sid = SidFile.parse(search.raw)
    head = sid.header
    n = head.songs
    low = 1
    while low < n:
        half = (low + n) // 2
        if search.accept(_header(search.raw, songs=half, start_song=min(half, head.start_song))):
            n = half
        else:
            low = half + 1
    for song in range(1, n):
        addr = sid.load_address + len(sid.image)
        if addr + 5 > 65536:
            break
        stub = bytes([0xA9, song, 0x4C]) + (head.init_address or sid.load_address).to_bytes(
            2, "little"
        )
        if search.accept(
            _header(
                search.raw,
                init=addr,
                songs=1,
                start_song=1,
                speed=(head.speed >> min(song, 31)) & 1,
            )
            + stub
        ):
            break


def _tables(search, kind):
    info = search.info
    tables = list(info.tables)
    random.Random(search.args.seed).shuffle(tables)
    for table in tables:
        if kind == "voices" and len(table) == 3:
            search.zero(table)
        if kind == "counters":
            search.zero(table[info.written[table]])
        if kind == "sequences" and len(table) > 1:
            data = np.frombuffer(SidFile.parse(search.raw).image, np.uint8)[table]
            stops = np.flatnonzero((data == 0) | (data == 255))
            for start, end in zip([0, *list(stops + 1)], stops):
                search.zero(table[start:end])


def _trim(search):
    end = int(np.flatnonzero(search.info.used)[-1]) + 1 if search.info.used.any() else 1
    search.accept(search.raw[: len(search.raw) - len(search.info.used) + end])


PASSES = {
    "one_song": _songs,
    "inert": lambda s: s.zero(np.flatnonzero(~s.info.used)),
    "voices": lambda s: _tables(s, "voices"),
    "sequences": lambda s: _tables(s, "sequences"),
    "counters": lambda s: _tables(s, "counters"),
    "trim": _trim,
}


def _reduce(args):
    work = args.output.with_suffix(".work")
    work.mkdir(exist_ok=True)
    passes = args.passes.split(",")
    if not set(passes) <= PASSES.keys():
        raise ValueError("unknown pass")
    with tqdm(unit="candidate") as progress:
        search = Search(args, work / "candidate.sid", progress)
        try:
            if search.metric is not None:
                for name in passes:
                    progress.set_description_str(name)
                    PASSES[name](search)
        except KeyboardInterrupt:
            pass
    report = {
        "input": str(args.source),
        "input_sha256": sha256(args.source.read_bytes()).hexdigest(),
        "test": args.test,
        "metric": args.metric,
        "passes": passes,
        "seed": args.seed,
        "caps": {
            "calls": args.calls,
            "max_cycles": args.max_cycles,
            "mean_cycles": args.mean_cycles,
            "timeout": args.timeout,
        },
        "before": search.before,
        "after": search.cost,
        "changes": search.changes,
        "sha256": sha256(search.raw).hexdigest(),
    }
    args.output.write_bytes(search.raw)
    args.output.with_suffix(".json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test")
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--metric", action="store_true")
    parser.add_argument("--calls", type=int, default=run.FRAMES)
    parser.add_argument("--max-cycles", type=int, default=provenance.MAX_CYCLES)
    parser.add_argument("--mean-cycles", type=float, default=provenance.MAX_CYCLES)
    parser.add_argument("--passes", default=",".join(PASSES))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    try:
        if args.replay:
            args.output.write_bytes(
                replay(args.source.read_bytes(), json.loads(args.replay.read_text(encoding="utf8")))
            )
        else:
            if min(args.calls, args.max_cycles, args.mean_cycles, args.timeout) <= 0:
                raise ValueError("positive caps required")
            _reduce(args)
    except (ValueError, OSError, RuntimeError, KeyError, IndexError, TypeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
