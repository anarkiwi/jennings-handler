"""Debugger state archives for trusted machines with matching hardware."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from jennings.replay import Saved
from tqdm import tqdm
from vagrant_moses.machine import C64Instruction, Instruction

from .expansion import SessionError


def _stops(rows):
    return [{**row._asdict(), "cond": row.cond.text if row.cond else None} for row in rows]


def _history(session, unit):
    return [row._replace(bytes=row.bytes.hex()) for row in session.recent(unit)]


def save(session, path, stop, groups):
    """Preserve retained reverse bases as well as the exact current machine."""
    data = {
        "version": 1,
        "groups": [(str(k) if k else None, v) for k, v in groups.items()],
        "stop": stop,
        "edits": session.edits,
        "breaks": _stops(session.breaks.values()),
        "watches": _stops(session.watches),
        "drives": session.drive_stops,
        "history": [(u, _history(session, u)) for u in (None, *session.units)],
        "bases": [(cp.cycle, cp.digest.hex()) for cp in session.cps.saved],
    }
    with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr("current", session.m.state_bytes())
        for i, cp in enumerate(
            tqdm(session.cps.saved, desc="Saving", unit="checkpoint", disable=not session.progress)
        ):
            archive.writestr(str(i), cp.state.state_bytes())
        archive.writestr("session.json", json.dumps(data))
    return stop


def _machine(template, archive, name, cycle, digest):
    m = template.restored(archive.read(name))
    if m.cycle != cycle or m.digest().hex() != digest:
        raise SessionError(f"checkpoint state differs at cycle {cycle}")
    return m


def _recent(unit, rows):
    cls = Instruction if unit is not None else C64Instruction
    for raw in rows:
        row = cls(*raw)
        yield row._replace(bytes=bytes.fromhex(row.bytes))


def resume(session, path):
    with ZipFile(path) as archive:
        data = json.loads(archive.read("session.json"))
        if data["version"] != 1:
            raise SessionError("unsupported native checkpoint version")
        stop = data["stop"]
        current = _machine(session.m, archive, "current", stop["cycle"], stop["digest"])
        saved = []
        for i, (cycle, digest) in enumerate(
            tqdm(data["bases"], desc="Restoring", unit="checkpoint", disable=not session.progress)
        ):
            if cycle > current.cycle or (saved and cycle <= saved[-1].cycle):
                raise SessionError("invalid reverse checkpoint order")
            machine = _machine(session.m, archive, str(i), cycle, digest)
            saved.append(Saved(cycle, machine, bytes.fromhex(digest)))
        if not saved or saved[0].cycle != stop["start"] or saved[0].digest.hex() != stop["initial"]:
            raise SessionError("invalid reverse checkpoint base")
    before = {u: list(_recent(u, rows)) for u, rows in data["history"]}
    session.restore_native(current, saved, before, data["drives"], stop["controls"])
    session.edits = data["edits"]
    session.delete()
    session.unwatch()
    for b in data["breaks"]:
        session.select(b["unit"])
        session.break_at(b["pc"], b["cond"], mapping=b["mapping"])
    for w in data["watches"]:
        session.select(w["unit"])
        session.watch(w["lo"], w["hi"], w["cond"], w["kind"], w["dummy"])
    session.select(stop["cpu"])
    return {Path(k) if k else None: sites for k, sites in data.get("groups", [])}
