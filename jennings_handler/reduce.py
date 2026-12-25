"""Delta reduction of PSID images with a replayable edit log."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys

import numpy as np
from pypsid import SidFile
from tqdm import tqdm

from . import run, reducepasses
from .reducecost import Caps, measure

#: ``{name: (offset, size)}`` of the big-endian PSID header fields a reduction edits.
FIELDS = {"songs": (14, 2), "start_song": (16, 2), "init": (10, 2), "speed": (18, 4)}


def _header(raw, **fields):
    data = bytearray(raw)
    for field, value in fields.items():
        offset, size = FIELDS[field]
        data[offset : offset + size] = value.to_bytes(size, "big")
    return bytes(data)


def _edit(old, new):
    before, after = map(SidFile.parse, (old, new))
    fields = {}
    for name, (offset, size) in FIELDS.items():
        pair = [int.from_bytes(data[offset : offset + size], "big") for data in (old, new)]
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
        match = re.search(rb"^reduce-cost:\s*(-?\d+(?:\.\d+)?)\s*$", result.stdout, re.M)
        return float(match[1]) if match else None
    return 0


class Search:  # pylint: disable=too-many-instance-attributes
    def __init__(self, args, path, progress):
        self.args = args
        self.path = path
        self.progress = progress
        self.raw = args.source.read_bytes()
        self.info = measure(self.raw, args)
        self.changes = []
        self.seen = {sha256(self.raw).digest()}
        self.rng = random.Random(args.seed)
        self.base = SidFile.parse(self.raw).load_address
        self.mem = np.zeros(65536, np.uint8)
        self._sync()
        try:
            self.metric = _test(args, path, self.raw)
        except KeyboardInterrupt:
            self.metric = None
        self.before = self.cost
        self.explore = not self.info.closed and not any(state[2] for state in self.info.states)
        self.generation = 0
        self.best = self.raw, self.info, self.metric

    def _sync(self):
        data = np.frombuffer(self.raw, np.uint8)[-len(self.info.used) :]
        self.mem[self.base : self.base + len(data)] = data

    @property
    def cost(self):
        return (self.metric, *self.info.cost)

    def accept(self, raw):
        key = sha256(raw).digest()
        if key in self.seen:
            return False
        self.seen.add(key)
        self.progress.update()
        try:
            info = measure(raw, self.args, explore=self.info.boot if self.explore else None)
        except (ValueError, RuntimeError):
            return False
        if (
            self.progress.desc == "slice"
            and not self.args.metric
            and info.cost[1] >= self.info.cost[1]
        ):
            return False
        if not self.args.metric and info.cost >= self.info.cost:
            return False
        metric = _test(self.args, self.path, raw)
        if metric is None or (metric, *info.cost) >= self.cost:
            return False
        self.raw, self.info, self.metric = raw, info, metric
        self._sync()
        self.generation += 1
        self._record(raw, info, metric)
        return True

    def _record(self, raw, info, metric):
        """Combine speculative edits until banking confirms a strict improvement."""
        if self.explore:
            try:
                info = measure(raw, self.args)
            except (ValueError, RuntimeError):
                return
        old, previous, score = self.best
        if (metric, *info.cost) >= (score, *previous.cost):
            return
        if (
            self.progress.desc == "slice"
            and not self.args.metric
            and info.cost[1] >= previous.cost[1]
        ):
            return
        edit = _edit(old, raw)
        self.best = raw, info, metric
        self.changes.append(
            dict(
                edit,
                **{
                    "pass": self.progress.desc,
                    "size": len(info.used),
                    "cost": (metric, *info.cost),
                },
            )
        )
        self.progress.set_postfix(calls=info.cost[0], touched=info.cost[1], refresh=False)

    def patch(self, atoms):
        data = bytearray(self.raw)
        offset = len(data) - len(self.info.used) - self.base
        for atom in atoms:
            for addr, value in atom:
                data[offset + addr] = value
        return self.accept(bytes(data))

    def subset(self, atoms, grain=1):
        if self.args.seed:
            self.rng.shuffle(atoms)
        pending = [atoms] if atoms else []
        while pending:
            part = pending.pop()
            if not self.patch(part) and len(part) > grain:
                mid = len(part) // 2
                pending.extend((part[mid:], part[:mid]))

    def bisect(self, lo, hi, edit):
        if lo >= hi or self.patch([edit(lo)]):
            return
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.patch([edit(mid)]):
                hi = mid
            else:
                lo = mid


def _songs(search):
    sid = SidFile.parse(search.raw)
    head = sid.header
    n = head.songs
    if n > 1 and search.accept(_header(search.raw, songs=1, start_song=1)):
        return
    low = 2
    while low < n:
        half = (low + n) // 2
        if search.accept(_header(search.raw, songs=half, start_song=min(half, head.start_song))):
            n = half
        else:
            low = half + 1
    for song in sorted(range(1, n), key=lambda number: number != head.start_song - 1):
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


def _trim(search):
    end = int(np.flatnonzero(search.info.used)[-1]) + 1 if search.info.used.any() else 1
    search.accept(search.raw[: len(search.raw) - len(search.info.used) + end])


PASSES = {
    "one_song": _songs,
    "inert": reducepasses.inert,
    "voices": reducepasses.voices,
    "sequences": reducepasses.sequences,
    "counters": reducepasses.counters,
    "trim": _trim,
    "slice": reducepasses.slice_code,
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
                before = -1
                while before != search.generation:
                    before = search.generation
                    for name in passes:
                        progress.set_description_str(name)
                        PASSES[name](search)
                    if before == search.generation and "sequences" in passes:
                        progress.set_description_str("sequences")
                        reducepasses.terminated(search)
        except KeyboardInterrupt:
            pass
    search.raw, search.info, search.metric = search.best
    report = {
        "input": str(args.source),
        "input_sha256": sha256(args.source.read_bytes()).hexdigest(),
        "test": args.test,
        "metric": args.metric,
        "passes": passes,
        "seed": args.seed,
        "voices": args.voices,
        "closed": search.info.closed,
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
    parser.add_argument("--max-cycles", type=int, default=Caps.max_cycles)
    parser.add_argument("--mean-cycles", type=float, default=Caps.mean_cycles)
    parser.add_argument("--passes", default=",".join(k for k in PASSES if k != "slice"))
    parser.add_argument("--voices", type=int, default=3)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    try:
        if args.replay:
            args.output.write_bytes(
                replay(args.source.read_bytes(), json.loads(args.replay.read_text(encoding="utf8")))
            )
        else:
            if min(args.calls, args.max_cycles, args.mean_cycles, args.timeout, args.voices) <= 0:
                raise ValueError("positive caps required")
            _reduce(args)
    except (ValueError, OSError, RuntimeError, KeyError, IndexError, TypeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
