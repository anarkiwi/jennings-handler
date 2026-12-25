"""Indexed queries over a saved CPU transfer log."""

import argparse
from collections import Counter
import json
import sqlite3
import sys
from contextlib import closing
from itertools import repeat
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from tqdm import tqdm
from vagrant_moses import regnames, smc
from vagrant_moses.machine import ACCESS_CHIPS

from . import activation, alignment, fetch, query, run, snapshot, temporal
from .debug import _count as count

_BATCH = 65536


def _batches(rows, label):
    with tqdm(total=len(rows), desc=label, unit=" rows", disable=None) as progress:
        for i in range(0, len(rows), _BATCH):
            batch = rows[i : i + _BATCH]
            yield i, batch
            progress.update(len(batch))


def _generations(history, unit):
    latest = {}
    for _, rows in _batches(history, "Indexing generations"):
        for first, _, _, raw in fetch.generations(rows):
            row = rows[first]
            pc = int(row["pc"])
            key = int(row["mapping"]), raw
            last, number = latest.get(pc, (None, 0))
            if key != last:
                latest[pc] = key, number + 1
                yield unit, pc, int(row["cycle"]), number + 1, raw.hex(), fetch.text(pc, raw)


def _column(values):
    if isinstance(values, np.ndarray):
        return values.tolist()
    return values if isinstance(values, list) else repeat(values)


def _rows(
    trace,
    kind,
    cycle,
    pc,
    op,
    addr,
    value,
    *,
    start=None,
    mapping=None,
    chip=None,
    write=None,
    dummy=False,
    roles="",
    changed=None,
    unit=0,
    local=None,
):
    """Event rows in table order from per-batch columns or one value for the batch."""
    columns = (
        cycle,
        cycle if start is None else start,
        pc,
        op,
        addr,
        mapping,
        value,
        chip,
        write,
        dummy,
        *trace.beam(cycle),
        roles,
        changed,
        unit,
        kind,
        cycle if local is None else local,
    )
    return zip(*map(_column, columns))


def _events(trace):
    for start, batch in _batches(trace.events, "Indexing transfers"):
        roles = [[] for _ in batch]
        for name, indices in sorted(trace.roles.items()):
            left, right = indices.searchsorted([start, start + len(batch)])
            for pos in indices[left:right]:
                roles[pos - start].append(name)
        cycle = batch["cycle"]
        left, right = trace.changed.searchsorted([cycle[0], cycle[-1] + 1])
        yield from _rows(
            trace,
            np.where(batch["op"] == fetch.INTERRUPT, "interrupt", "transfer").tolist(),
            *(batch[key] for key in ("cycle", "pc", "op", "addr", "value")),
            **{key: batch[key] for key in ("start", "mapping", "chip", "write", "dummy")},
            roles=["|".join(names) for names in roles],
            changed=np.isin(cycle, trace.changed[left:right])
            & batch["write"]
            & (batch["chip"] == fetch.RAM),
        )


def _fetches(trace, unit, history):
    for _, batch in _batches(history, "Indexing fetches"):
        opcode = batch["bytes"][:, 0]
        yield from _rows(
            trace,
            "fetch",
            batch["cycle"],
            batch["pc"],
            opcode,
            batch["pc"],
            opcode,
            mapping=batch["mapping"],
            unit=unit,
            local=batch["local" if unit else "cycle"],
        )


def _external(trace):
    for _, batch in _batches(trace.external, "Indexing external writes"):
        source = [smc.WRITERS[kind] for kind in batch["kind"].tolist()]
        yield from _rows(
            trace,
            ["dma" if name == "reu_dma" else "external" for name in source],
            *(batch[key] for key in ("cycle", "pc", "op", "addr", "value")),
            chip=0,
            write=True,
            roles=source,
            changed=batch["value"] != batch["old"],
        )


def _build(path, directory, stamp):
    trace = temporal.transfers(snapshot.restore(directory)[1])
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE source(stamp, changes)")
        db.execute("INSERT INTO source VALUES (?,?)", (stamp, True))
        db.execute(
            "CREATE TABLE code(unit,pc,start,generation,bytes,instruction,"
            "PRIMARY KEY(unit,pc,start)) WITHOUT ROWID"
        )
        db.execute(
            "CREATE TABLE events(cycle INTEGER, start, pc, op, addr, mapping,"
            " value, chip, write, dummy, frame, line, column, roles, changed,unit,kind,local)"
        )
        insert = "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        db.executemany(insert, _events(trace))
        db.executemany(insert, _external(trace))
        for unit, history in {0: trace.history, **trace.drives}.items():
            db.executemany("INSERT INTO code VALUES (?,?,?,?,?,?)", _generations(history, unit))
            db.executemany(insert, _fetches(trace, unit, history))
        for key in ("addr", "pc", "frame", "chip", "cycle", "kind", "unit"):
            db.execute(f"CREATE INDEX by_{key} ON events({key},cycle)")
        db.commit()


def _index(directory):
    files = [directory / "run.pkl"]
    if (directory / "access.bin").exists():
        files.append(directory / "access.bin")
    stamp = "4" + "".join(f"/{s.st_size}/{s.st_mtime_ns}" for s in map(Path.stat, files))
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
    if args.kind == "bus":
        clauses.append("e.kind IN ('transfer','interrupt')")
    elif args.kind != "all":
        clauses.append("e.kind=?")
        params.append(args.kind)
    if args.unit is not None:
        clauses.append("e.unit=?")
        params.append(args.unit)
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
        "SELECT e.*, c.generation, c.bytes,c.instruction FROM events e "
        "LEFT JOIN code c ON c.pc=e.pc AND c.unit=e.unit "
        f"AND e.mapping IS NOT NULL AND e.op<{fetch.INTERRUPT} "
        "AND c.start=(SELECT MAX(start) FROM code "
        "WHERE unit=e.unit AND pc=e.pc AND start<=e.start)"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY e.cycle DESC,e.rowid DESC" if args.last else " ORDER BY e.cycle,e.rowid"
    if args.last or args.nth:
        sql += " LIMIT 1 OFFSET ?"
        params.append((args.nth or 1) - 1)
    return sql, params


def _results(args, saved):
    with closing(sqlite3.connect(_index(saved))) as db:
        db.row_factory = sqlite3.Row
        for result in db.execute(*_select(args)):
            row = dict(result)
            row["chip"] = ACCESS_CHIPS[row["chip"]] if row["chip"] is not None else "cpu"
            row["roles"] = row["roles"].split("|") if row["roles"] else []
            for key in ("write", "dummy", "changed"):
                if row[key] is not None:
                    row[key] = bool(row[key])
            if row["kind"] == "transfer" and fetch.stores(row):
                row["origin"] = [f'origin:{row["addr"]:04x}', "--cycle", str(row["cycle"])]
            yield row


def _context(args):
    _, data = snapshot.restore(args.saved)
    trace = temporal.transfers(data)
    raster = getattr(data, "raster", None)
    calls = activation.collect(trace) if len(trace.history) else []
    edges = Counter((calls[c.parent].key, c.key, c.kind) for c in calls if c.parent >= 0)
    info = {"edges": [(*edge, n) for edge, n in edges.items()], "pixels": [], "origins": []}
    info["screen"] = raster.screen() if raster else None
    info["zero"] = [int(trace.zero)]
    if args.against:
        other = temporal.transfers(snapshot.restore(args.against)[1], "second saved run")
        info["zero"].append(int(other.zero))
        info["anchor"] = alignment.anchor(trace.history, other.history, _BATCH)
    info["sid"] = {i: r.name for i in range(32) if (r := regnames.lookup(0xD400 + i))}
    for coords in args.pixel:
        if not raster:
            raise run.RunError("saved run lacks raster evidence")
        x, y = map(int, coords.split(","))
        info["pixels"].append(raster.pixel(x, y))
    for cycle in args.origin:
        indices = np.searchsorted(trace.events["cycle"], cycle, side="left"), np.searchsorted(
            trace.events["cycle"], cycle, side="right"
        )
        for k in range(*indices):
            if fetch.stores(trace.events[k]):
                info["origins"].append(temporal.origin(trace, k)[1])
                break
        else:
            raise ValueError(f"no CPU store at cycle {cycle}")
    return info


def _json(item):
    return json.dumps(item).replace("<", r"\u003c")


def _html(args):
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    before, after = template.split("DATA")
    context = _context(args)
    with args.html.open("x", encoding="utf8") as stream:
        stream.write(before.replace("CONTEXT", _json(context)) + "[")
        for i, row in enumerate(_results(args, args.saved)):
            if i:
                stream.write(",")
            stream.write(_json(row))
        middle, end = after.split("OTHER")
        stream.write("]" + middle + "[")
        if args.against:
            for i, row in enumerate(_results(args, args.against)):
                if i:
                    stream.write(",")
                stream.write(_json(row))
        stream.write("]" + end)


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
    parser.add_argument(
        "--kind",
        choices=("bus", "transfer", "fetch", "interrupt", "dma", "external", "all"),
        default="bus",
    )
    parser.add_argument("--unit", type=int, help="0 for C64, drive number for drive fetches")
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
    parser.add_argument("--against", type=Path)
    parser.add_argument("--pixel", action="append", default=[], metavar="X,Y")
    parser.add_argument("--origin", action="append", type=int, default=[], metavar="CYCLE")
    args = parser.parse_args(argv)
    if (args.against or args.pixel or args.origin) and not args.html:
        parser.error("--against, --pixel and --origin require --html")
    try:
        if args.html:
            _html(args)
            return 0
        sep = "["
        for row in _results(args, args.saved):
            if args.json:
                print(sep, json.dumps(row), sep="", end="")
                sep = ","
            else:
                if row["kind"] == "fetch":
                    print(
                        f'cycle {row["cycle"]} unit {row["unit"]} local {row["local"]} '
                        f'fetch ${row["pc"]:04X} {row["instruction"]}'
                    )
                else:
                    print(temporal.describe(row), "generation", row["generation"], row["bytes"])
        if args.json:
            print("[]" if sep == "[" else "]")
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
