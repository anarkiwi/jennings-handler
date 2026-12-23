"""Indexed queries over a saved CPU transfer log."""

import argparse
from collections import Counter
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import dejennings
import numpy as np
from tqdm import tqdm
from vagrant_moses import raster, regnames, smc, video
from vagrant_moses.machine import ACCESS_CHIPS

from . import activation, alignment, display, query, run, snapshot, temporal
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


def _generations(history, unit):
    ram = bytearray(65536)
    latest = {}
    for _, rows in _batches(history, "Indexing generations"):
        for first, _, _, raw in groups(rows, None):
            row = rows[first]
            pc = int(row["pc"])
            key = int(row["mapping"]), raw
            last, number = latest.get(pc, (None, 0))
            if key != last:
                latest[pc] = key, number + 1
                for offset, byte in enumerate(raw):
                    ram[(pc + offset) & 65535] = byte
                _, text = dejennings.insn_text(ram, pc, upper=True)
                yield unit, pc, int(row["cycle"]), number + 1, raw.hex(), text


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
            yield (
                *event,
                int(frame),
                int(line),
                int(column),
                "|".join(names),
                change,
                0,
                "interrupt" if event[3] == 256 else "transfer",
                event[0],
            )


def _position(trace, cycle):
    frame, at = divmod(cycle - trace.zero, trace.timing.cycles_per_frame)
    line, column = divmod(at, trace.timing.cycles_per_line)
    return int(frame), int(line), int(column)


def _fetches(trace, unit, history):
    for _, batch in _batches(history, "Indexing fetches"):
        for row in batch.tolist():
            if unit:
                cycle, local, pc, mapping, raw = row[:5]
            else:
                cycle, pc, mapping, raw = row
                local = cycle
            yield (
                cycle,
                cycle,
                pc,
                int(raw[0]),
                pc,
                mapping,
                int(raw[0]),
                None,
                None,
                False,
                *_position(trace, cycle),
                "",
                None,
                unit,
                "fetch",
                local,
            )


def _external(trace):
    for _, batch in _batches(getattr(trace, "external", ()), "Indexing external writes"):
        for cycle, addr, pc, value, old, op, kind, _ in batch.tolist():
            source = smc.WRITERS[kind]
            yield (
                cycle,
                cycle,
                pc,
                op,
                addr,
                None,
                value,
                0,
                True,
                False,
                *_position(trace, cycle),
                source,
                value != old,
                0,
                "dma" if source == "reu_dma" else "external",
                cycle,
            )


def _build(path, directory, stamp):
    _, data = snapshot.restore(directory)
    trace = getattr(data, "transfers", None)
    if trace is None:
        raise run.RunError("saved run lacks --access-log")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE source(stamp, changes)")
        db.execute("INSERT INTO source VALUES (?,?)", (stamp, hasattr(trace, "changed")))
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
        for unit, history in {0: trace.history, **getattr(trace, "drives", {})}.items():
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
        "AND e.mapping IS NOT NULL AND e.op<256 "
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


def _results(args):
    with closing(sqlite3.connect(_index(args.saved))) as db:
        if args.changed and not db.execute("SELECT changes FROM source").fetchone()[0]:
            raise run.RunError("recapture with --access-log for RAM changes")
        db.row_factory = sqlite3.Row
        for result in db.execute(*_select(args)):
            row = dict(result)
            row["chip"] = ACCESS_CHIPS[row["chip"]] if row["chip"] is not None else "cpu"
            row["roles"] = row["roles"].split("|") if row["roles"] else []
            for key in ("write", "dummy", "changed"):
                if row[key] is not None:
                    row[key] = bool(row[key])
            if row["kind"] == "transfer" and row["write"] and not row["dummy"] and row["op"] < 256:
                row["origin"] = [f'origin:{row["addr"]:04x}', "--cycle", str(row["cycle"])]
            yield row


def _source_runs(trace, addresses, cycles, visible):
    """Pixel intervals with one physical address and reaching writer."""
    addr = np.where(visible, addresses, -1).ravel()
    if not np.any(addr >= 0):
        return []
    values, writers = trace.read(np.maximum(addr, 0), cycles.ravel())
    writers[addr < 0] = -1
    starts = np.flatnonzero(np.r_[True, (np.diff(addr) != 0) | (np.diff(writers) != 0)])
    bases = np.array([0, raster.VIC, raster.COLOUR, raster.CIA, raster.ROM])
    devices = ("ram", "vic", "colour", "cia2", "chargen")
    offsets = np.array([0, 0xD000, 0xD800, 0xDD00, 0x1000]) - bases
    regions = bases.searchsorted(addr[starts], "right") - 1
    rows = []
    for i, region in zip(starts.tolist(), regions.tolist()):
        if addr[i] < 0:
            rows.append([i])
            continue
        row = [i, devices[region], int(addr[i] + offsets[region]), int(values[i])]
        if writers[i] >= 0:
            writer = trace.log[writers[i]]
            row.extend((int(writer["cycle"]), smc.WRITERS[writer["kind"]], int(writer["pc"])))
        rows.append(row)
    return rows


def screen(evidence):
    """Encode observed scanout and source runs for offline pixel inspection."""
    if evidence is None:
        return None
    trace = evidence.last or evidence.partial
    if trace is None:
        return None
    frame = video.render(trace)
    y, x = np.ogrid[:200, :320]
    clock = trace.start + (y + 51) * trace.timing.cycles_per_line + 16 + x // 8
    visible = (clock >= evidence.start) & (clock < evidence.end)
    sources = {}
    for name, (addresses, cycles) in frame.sources.items():
        runs = _source_runs(trace, addresses, cycles, visible)
        if runs:
            sources[name] = runs
    return {
        "frame": int(trace.frame),
        "palette": display.PALETTE.tolist(),
        "pixels": np.where(visible, frame.pixels, 255).astype(np.uint8).tobytes().hex(),
        "sources": sources,
    }


def _context(args):
    _, data = snapshot.restore(args.saved)
    trace = getattr(data, "transfers", None)
    if trace is None:
        raise run.RunError("saved run lacks --access-log")
    calls = activation.collect(trace) if len(trace.history) else []
    edges = Counter((calls[c.parent].key, c.key, c.kind) for c in calls if c.parent >= 0)
    info = {"edges": [(*edge, n) for edge, n in edges.items()], "pixels": [], "origins": []}
    info["screen"] = screen(getattr(data, "raster", None))
    info["zero"] = [int(trace.zero)]
    if args.against:
        _, other = snapshot.restore(args.against)
        if getattr(other, "transfers", None) is None:
            raise run.RunError("second saved run lacks --access-log")
        info["zero"].append(int(other.transfers.zero))
        info["anchor"] = alignment.anchor(trace.history, other.transfers.history, _BATCH)
    info["sid"] = {i: r.name for i in range(32) if (r := regnames.lookup(0xD400 + i))}
    for coords in args.pixel:
        if not getattr(data, "raster", None):
            raise run.RunError("saved run lacks raster evidence")
        x, y = map(int, coords.split(","))
        info["pixels"].append(data.raster.pixel(x, y))
    for cycle in args.origin:
        indices = np.searchsorted(trace.events["cycle"], cycle, side="left"), np.searchsorted(
            trace.events["cycle"], cycle, side="right"
        )
        for k in range(*indices):
            event = trace.events[k]
            if event["write"] and not event["dummy"] and event["op"] < 256:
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
        for i, row in enumerate(_results(args)):
            if i:
                stream.write(",")
            stream.write(_json(row))
        middle, end = after.split("OTHER")
        stream.write("]" + middle + "[")
        if args.against:
            other = argparse.Namespace(**vars(args))
            other.saved = args.against
            for i, row in enumerate(_results(other)):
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
        for row in _results(args):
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
                    print(describe(row), "generation", row["generation"], row["bytes"])
        if args.json:
            print("[]" if sep == "[" else "]")
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
