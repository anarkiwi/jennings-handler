"""Run snapshots and portable stage comparisons."""

import argparse
import contextlib
import difflib
import hashlib
import io
import json
import pickle
import sys
from collections import defaultdict
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from deity_informant_evidence import facts, factsdiff
from dejennings import cli

from . import accessfile, proof, run, triage
from .records import InterruptRun, ProgramRun, typed
from .load import load
from .result import address_ranges

_LIBS = (
    "deity-informant deity-informant-ir deity-informant-evidence deity-informant-memory "
    "deity-informant-6502 deity-informant-analysis dejennings pypsid vagrant-moses jennings numpy"
)
_FIELDS = "entry form kind closed calls scope claim exact"


def _observed(obs):
    return facts.Facts(
        executed=frozenset(obs.starts),
        edges=frozenset(map(tuple, obs.edges)),
        accesses=obs.accesses,
        fetches=obs.fetches,
        cells=obs.writes,
    )


def _save(args, data, img, options, listing):
    dest = Path(args.save)
    dest.mkdir(parents=True, exist_ok=True)

    def dump(name, obj):
        (dest / (name + ".json")).write_text(
            json.dumps(obj, default=int, sort_keys=True) + "\n", encoding="utf8"
        )

    certified = data if isinstance(data, proof.Analysis) else None
    got = certified and certified.got
    observed = _observed(data.observed)
    if isinstance(data, InterruptRun):
        dump(
            "interrupts",
            {
                song: {
                    "handlers": [
                        {"source": source, "pc": pc, "entries": n}
                        for (source, pc), n in info.handlers.items()
                    ],
                    "sid_writes": [
                        {"pc": pc, "address": a, "source": source, "handler": handler, "count": n}
                        for (pc, a, source, handler), n in info.sites.items()
                    ],
                    "cycles": info.cycles,
                    "startup": triage.listed(_observed(info.startup), numeric=False),
                }
                for song, info in data.interrupts.items()
            },
        )
    source = Path(args.image)
    raw = source.read_bytes() if source.is_file() else img.mem.tobytes()
    dump(
        "stamp",
        {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "options": options,
            "scope": data.scope,
            "versions": {lib: version(lib) for lib in _LIBS.split()},
        },
    )
    dump(
        "states",
        [
            {"song": s.label + 1, "sha256": hashlib.sha256(bytes(s.memory)).hexdigest()}
            for s in (certified.states if certified else ())
        ],
    )
    records = []
    if got:
        for rec in got.certificates:
            fields = {k: rec.get(k) for k in _FIELDS.split()}
            fields["claim"] = fields["claim"] or (fields["exact"] or {}).get("claim")
            records.append(fields)
    dump(
        "facts",
        {
            "observed": triage.listed(observed, numeric=False),
            "certified": triage.listed(got, numeric=False) if got else {},
            "certificates": records,
        },
    )
    dump(
        "sides",
        {
            f"${pc:04X}-${target:04X}": v
            for (pc, target), v in (certified.sides if certified else {}).items()
        },
    )
    lay = certified and certified.lay
    addresses = {a for lo, hi in img.merged() for a in range(lo, hi)}
    for f in (observed, got):
        if f:
            for at in f.accesses.values():
                addresses.update(at)
    model = triage.memory(lay, sorted(addresses), progress=sys.stderr.isatty())
    for section in ("layout", "cells", "because"):
        dump(section, model.get(section, {}))
    for name, obj in (
        ("facts", {"observed": data.observed, "certified": got}),
        ("synth", certified and certified.synthetic),
        ("run", (img if not run.program(img) else replace(img), data)),
    ):
        with (dest / (name + ".pkl")).open("wb") as stream:
            pickle.dump(obj, stream)
    (dest / "listing.s").write_text(listing, encoding="utf8")


def save_command(argv, prog, front):
    """Render the full listing from the same dejennings context as the requested command."""
    args = cli._parser(prog, front).parse_args(argv)  # pylint: disable=protected-access
    options = {k: v for k, v in vars(args).items() if k not in ("fn", "drives")}
    options["argv"] = argv
    try:
        if args.command not in ("dis", "xref", "info"):
            raise ValueError("--save needs dis, xref or info")
        context = cli._context(args, load, front)  # pylint: disable=protected-access
        output = io.StringIO()
        full = SimpleNamespace(
            **(
                vars(args)
                | {
                    "source": False,
                    "dialect": "acme",
                    "ranges": [],
                    "no_bytes": False,
                    "html": False,
                    "dot": None,
                }
            )
        )
        with contextlib.redirect_stdout(output):
            cli.cmd_dis(full, *context)
        _save(args, front.run.analysis, context[0], options, output.getvalue())
        if args.command == "dis" and not (
            args.ranges or args.source or args.no_bytes or args.html or args.dot
        ):
            print(output.getvalue(), end="")
        else:
            args.fn(args, *context)
    except (cli.CliError, OSError, ValueError, pickle.PickleError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    return 0


class _Reader(pickle.Unpickler):
    """Limit cached object reconstruction to run data types."""

    def find_class(self, module, name):
        allowed = {
            "builtins": "int set list dict tuple frozenset",
            "collections": "defaultdict Counter",
            "types": "SimpleNamespace",
            "numpy": "ndarray dtype",
            "numpy._core.multiarray": "_reconstruct scalar",
            "numpy.core.multiarray": "_reconstruct scalar",
            "dejennings.load": "Image",
            "dejennings.model": "Extent",
            "jennings_handler.accessfile": "Columns",
            "jennings_handler.proof": "Analysis",
            "jennings_handler.records": "ProgramRun InterruptRun InterruptSong",
            "jennings_handler.scanout": "Evidence",
            "vagrant_moses.raster": "Raster",
            "vagrant_moses.memmap": "Video",
            "retrochipmap.timing": "Video",
            "vagrant_moses.freerun": "WhoWrites",
            "deity_informant_evidence.core.observation": "Facts",
            "deity_informant_evidence.core.proof": "Facts",
            "deity_informant_evidence.core.origins": "State",
            "deity_informant_evidence.core.records": "Synthesized Run Side Evidence",
            "deity_informant_evidence.synthexplain": "Explanation",
            "deity_informant.memory_adapter.extents": "Program",
            "deity_informant_memory.layout": "Layout Overrun",
            "deity_informant_memory.partition": "Table",
            "deity_informant_memory.program": "Program Flow Range Instruction Access Transfer",
            "deity_informant_ir": "Site Address",
            "deity_informant_analysis.flow.graph": "Graph",
            "deity_informant_analysis.ranges": "Range",
        }
        if name not in allowed.get(module, "").split():
            raise pickle.UnpicklingError(f"unsupported snapshot type {module}.{name}")
        return super().find_class(module, name)


def _read(path):
    with path.open("rb") as stream:
        return _Reader(stream).load()


def restore(directory):
    try:
        img, data = _read(Path(directory) / "run.pkl")
        data = typed(data)
        if isinstance(data, ProgramRun) and data.transfer_file is not None:
            data.transfers = accessfile.restore(directory, data.transfer_file)
        return img, data
    except (pickle.PickleError, EOFError, ImportError, AttributeError) as exc:
        raise run.RunError(str(exc)) from exc


def _stage(directory):
    path = Path(directory)

    def read(name):
        return json.loads((path / (name + ".json")).read_text(encoding="utf8"))

    if not read("stamp")["sha256"] or not isinstance(read("states"), list):
        raise ValueError("invalid stamp")
    layout = read("layout")
    objects = {
        o["start"]: (o["end"], (o["proof"] or {}).get("kind")) for o in layout.get("objects", [])
    }
    model = {int(a): (v["class"], v["kind"]) for a, v in read("because").items()}
    return {
        "facts": read("facts"),
        "sides": read("sides"),
        "layout": {
            "objects": objects,
            "bytes": model,
            "overruns": layout.get("overruns", []),
            "mirrors": read("cells").get("mirrors", []),
        },
        "listing": (path / "listing.s").read_text(encoding="utf8").splitlines(),
    }


def _facts(a, b):
    lines = []
    for source in ("certified", "observed"):
        diff = triage.elements_diff(a[source], b[source])
        for kind, rows in sorted(diff.items()):
            for how in ("removed", "added"):
                keys = rows[how]
                groups = defaultdict(list)
                for key in keys:
                    groups[tuple(key[:-1])].append(key[-1])
                for prefix, values in groups.items():
                    what = f"{kind} {prefix}" if prefix else kind
                    if kind == "access":
                        pc, store = prefix
                        what = f"{'store' if store else 'load'} ${pc:04X} of"
                    lines.append(
                        f"{source} {what} {', '.join(address_ranges(sorted(values)))} {how}"
                    )
    if a["certificates"] != b["certificates"]:
        lines.append("certificate records changed")
    return lines


def _layout(a, b):
    def span(start, item):
        return f"${start:04X}-${item[0]-1:04X} ({item[1]})" if item else "absent"

    out = []
    for start, old, new in triage.deltas(a["objects"], b["objects"]):
        out.append(f"object {span(start,old)} now {span(start,new)}")
    for addr, old, new in triage.deltas(a["bytes"], b["bytes"]):
        out.append(f"${addr:04X} {old} -> {new}")
    for kind in ("overruns", "mirrors"):
        if a[kind] != b[kind]:
            out.append(f"{kind} {a[kind]} -> {b[kind]}")
    return out


def _cached(directory):
    cache = _read(Path(directory) / "facts.pkl")
    return cache["certified"] or _observed(cache["observed"])


def compare(left, right):
    a, b = _stage(left), _stage(right)
    changes = {
        "facts": _facts(a["facts"], b["facts"]),
        "sides": [f"{key} {x} -> {y}" for key, x, y in triage.deltas(a["sides"], b["sides"])],
        "layout": _layout(a["layout"], b["layout"]),
        "listing": list(difflib.unified_diff(a["listing"], b["listing"], left, right, lineterm="")),
    }
    result = {"first": next((k for k, v in changes.items() if v), None), **changes}
    if changes["facts"]:
        try:
            result["elements"] = factsdiff.compare(_cached(left), _cached(right))
        except (
            pickle.PickleError,
            EOFError,
            KeyError,
            OSError,
            ImportError,
            AttributeError,
            TypeError,
            ValueError,
        ):
            pass
    return result


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("left")
    parser.add_argument("right")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = compare(args.left, args.right)
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, default=int))
    else:
        print("first " + result["first"] if result["first"] else "equal")
        for stage in ("facts", "sides", "layout", "listing"):
            if result[stage]:
                print(stage, *result[stage], sep="\n")
    return int(bool(result["first"]))
