"""Indexed queries over a saved CPU transfer log."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from tqdm import tqdm
from vagrant_moses.machine import ACCESS_CHIPS

from . import query, run, snapshot
from .debug import _count as count
from .history import _groups as groups
from .temporal import _describe as describe

_BATCH = 65536


def _batches(rows, label):
    with tqdm(total=len(rows), desc=label, unit=" rows", disable=None) as progress:
        for i in range(0, len(rows), _BATCH):
            batch = rows[i : i + _BATCH]
            yield i, batch
            progress.update(len(batch))


def _generations(history):
    latest = {}
    for _, rows in _batches(history, "Indexing generations"):
        for first, _, _, raw in groups(rows, None):
            row = rows[first]
            pc = int(row["pc"])
            key = int(row["mapping"]), raw
            last, number = latest.get(pc, (None, 0))
            if key != last:
                latest[pc] = key, number + 1
                yield pc, int(row["cycle"]), number + 1, raw.hex()


def _events(trace):
    changes = getattr(trace, "changed", None)
    for start, batch in _batches(trace.events, "Indexing transfers"):
        roles = [[] for _ in batch]
        for name, indices in sorted(trace.roles.items()):
            left, right = indices.searchsorted([start, start + len(batch)])
            for pos in indices[left:right]:
                roles[pos - start].append(name)
        changed = [None] * len(batch)
        if changes is not None:
            left, right = changes.searchsorted([batch["cycle"][0], batch["cycle"][-1] + 1])
            actual = np.isin(batch["cycle"], changes[left:right])
            changed = (
                actual & batch["write"] & (batch["chip"] == ACCESS_CHIPS.index("ram"))
            ).tolist()
        for event, names, change in zip(batch.tolist(), roles, changed):
            frame, at = divmod(event[0] - trace.zero, trace.timing.cycles_per_frame)
            line, column = divmod(at, trace.timing.cycles_per_line)
            yield (*event, int(frame), int(line), int(column), "|".join(names), change)


def _build(path, directory, stamp):
    _, data = snapshot.restore(directory)
    trace = getattr(data, "transfers", None)
    if trace is None:
        raise run.RunError("saved run lacks --access-log")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE source(stamp, changes)")
        db.execute("INSERT INTO source VALUES (?,?)", (stamp, hasattr(trace, "changed")))
        db.execute(
            "CREATE TABLE code(pc, start, generation, bytes, PRIMARY KEY(pc,start)) WITHOUT ROWID"
        )
        db.executemany("INSERT INTO code VALUES (?,?,?,?)", _generations(trace.history))
        db.execute(
            "CREATE TABLE events(cycle INTEGER PRIMARY KEY, start, pc, op, addr, mapping,"
            " value, chip, write, dummy, frame, line, column, roles, changed)"
        )
        db.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", _events(trace))
        for key in ("addr", "pc", "frame", "chip"):
            db.execute(f"CREATE INDEX by_{key} ON events({key})")
        db.commit()


def _index(directory):
    files = [directory / "run.pkl"]
    if (directory / "access.bin").exists():
        files.append(directory / "access.bin")
    stamp = "2" + "".join(f"/{s.st_size}/{s.st_mtime_ns}" for s in map(Path.stat, files))
    path = directory / "timeline.sqlite"
    if path.is_file():
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT stamp FROM source").fetchone() == (stamp,):
                return path
    with TemporaryDirectory(dir=directory) as temp:
        built = Path(temp) / path.name
        _build(built, directory, stamp)
        built.replace(path)
    return path


def _span(text):
    low, _, high = text.partition(":")
    a, b = int(low), int(high or low)
    if b < a:
        raise ValueError("empty interval")
    return a, b


def _select(args):
    clauses, params = [], []
    for key in ("addr", "pc", "cycle", "frame", "mapping"):
        span = getattr(args, key)
        if span is not None:
            low, high = span
            clauses.append(f"e.{key} BETWEEN ? AND ?")
            params.extend((low, low if high is None else high))
    if args.device:
        clauses.append("e.chip=?")
        params.append(ACCESS_CHIPS.index(args.device))
    if args.generation:
        clauses.append("c.generation=?")
        params.append(args.generation)
    if args.write is not None:
        clauses.append("e.write=?")
        params.append(args.write)
    if args.changed:
        clauses.append("e.changed=1 AND e.addr BETWEEN ? AND ?")
        low, high = args.changed
        params.extend((low, low if high is None else high))
    sql = (
        "SELECT e.*, c.generation, c.bytes FROM events e LEFT JOIN code c ON c.pc=e.pc "
        "AND e.op<256 AND c.start=(SELECT MAX(start) FROM code WHERE pc=e.pc AND start<=e.start)"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY e.cycle DESC" if args.last else " ORDER BY e.cycle"
    if args.last or args.nth:
        sql += " LIMIT 1 OFFSET ?"
        params.append((args.nth or 1) - 1)
    return sql, params


def _results(args):
    with closing(sqlite3.connect(_index(args.saved))) as db:
        if args.changed and not db.execute("SELECT changes FROM source").fetchone()[0]:
            raise run.RunError("recapture with --access-log for RAM changes")
        db.row_factory = sqlite3.Row
        for result in db.execute(*_select(args)):
            row = dict(result)
            row["chip"] = ACCESS_CHIPS[row["chip"]]
            row["roles"] = row["roles"].split("|") if row["roles"] else []
            for key in ("write", "dummy", "changed"):
                if row[key] is not None:
                    row[key] = bool(row[key])
            if row["write"] and not row["dummy"] and row["op"] < 256:
                row["origin"] = [f'origin:{row["addr"]:04x}', "--cycle", str(row["cycle"])]
            yield row


def _html(args):
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    before, after = template.split("DATA")
    with args.html.open("x", encoding="utf8") as stream:
        stream.write(before + "[")
        for i, row in enumerate(_results(args)):
            if i:
                stream.write(",")
            stream.write(json.dumps(row).replace("<", r"\u003c"))
        stream.write("]" + after)


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("saved", type=Path)
    for option, dest in (
        ("address", "addr"),
        ("pc", "pc"),
        ("mapping", "mapping"),
        ("changed", "changed"),
    ):
        parser.add_argument("--" + option, dest=dest, type=query.parse_range, metavar="HEX[:HEX]")
    parser.add_argument("--frames", dest="frame", type=_span, metavar="N[:N]")
    parser.add_argument("--cycles", dest="cycle", type=_span, metavar="N[:N]")
    parser.add_argument("--device", choices=ACCESS_CHIPS)
    parser.add_argument("--generation", type=count)
    direction = parser.add_mutually_exclusive_group()
    direction.add_argument("--reads", dest="write", action="store_const", const=False)
    direction.add_argument("--writes", dest="write", action="store_const", const=True)
    occurrence = parser.add_mutually_exclusive_group()
    occurrence.add_argument("--first", dest="nth", action="store_const", const=1)
    occurrence.add_argument("--last", action="store_true")
    occurrence.add_argument("--nth", type=count)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--html", type=Path, metavar="FILE")
    args = parser.parse_args(argv)
    try:
        if args.html:
            _html(args)
            return 0
        sep = "["
        for row in _results(args):
            if args.json:
                print(sep, json.dumps(row), sep="", end="")
                sep = ","
            else:
                print(describe(row), "generation", row["generation"], row["bytes"])
        if args.json:
            print("[]" if sep == "[" else "]")
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
