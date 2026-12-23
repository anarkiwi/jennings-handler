"""Replay debugger checkpoints from the original launch, verifying each edit boundary."""

import json
from pathlib import Path
from zipfile import BadZipFile, is_zipfile

from tqdm import tqdm

from . import continuation
from .expansion import SessionError

_REGS = ("pc", "a", "x", "y", "sp", "p")


def _position(s):
    if s.cps is None:
        raise SessionError("checkpoint replay needs a cloneable machine")
    if s.edits is None:
        raise SessionError("external monitor edits cannot be replayed")
    hit = s.m.last_stop
    drive = None
    if hit is not None and hit.unit is not None:
        drive = (hit.unit, s.m.drive_cpu(hit.unit)[6])
    return {
        "start": s.cps.start,
        "initial": s.cps.saved[0].digest.hex(),
        "cycle": s.cycle,
        "digest": s.m.digest().hex(),
        "cpu": s.cpu,
        "drive": drive,
        "controls": s.controls,
    }


def edit(s, key, value):
    """Apply a monitor edit and start a fresh reverse history at the edited decode."""
    position = _position(s)
    if isinstance(key, str):
        if key not in _REGS or not 0 <= value <= (65535 if key == "pc" else 255):
            raise SessionError("invalid register or value")
        regs = s.regs()
        regs[key] = value
        state = tuple(regs[k] for k in _REGS)
        s.m._monitor_set_regs(s.cpu or 0, state)  # pylint: disable=protected-access
    else:
        data = bytes.fromhex(value)
        if not 0 <= key <= 65535 or key + len(data) > 65536:
            raise SessionError("memory write outside CPU address space")
        if not data:
            return
        if s.cpu is None:
            s.m._monitor_write(key, 0, data)  # pylint: disable=protected-access
        else:
            s.m.drive_write(s.cpu, key, data)
    s.edits.append((position, key, value))
    s.reset_history()


def save(s, path, groups=None):
    if Path(path).suffix.lower() == ".jhs":
        return continuation.save(s, path, _position(s), groups or {})
    payload = {"version": 1, "edits": s.edits, "stop": _position(s)}
    with Path(path).open("x", encoding="utf8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    return payload["stop"]


def _reach(s, stop):
    cycle = stop["cycle"]
    if s.cycle != stop["start"] or not s.cycle <= cycle < (1 << 63):
        raise SessionError("invalid replay cycle")
    s.select(stop["cpu"])
    s.schedule_controls(stop["controls"])
    if s.cps.saved[0].digest.hex() != stop["initial"]:
        raise SessionError("checkpoint launch state differs")
    if stop["drive"]:
        unit, at = stop["drive"]
        s.drive_stop(cycle, unit, at)
    with tqdm(
        total=cycle - s.cycle, desc="Replaying", unit="cycles", disable=not s.progress
    ) as progress:
        while s.cycle < cycle:
            before = s.cycle
            s.seek(min(before + s.interval, cycle))
            if s.cycle <= before:
                raise SessionError(f"checkpoint replay stopped at cycle {before}")
            progress.update(s.cycle - before)
    s.apply_controls(stop["controls"])
    if s.cycle != cycle or s.m.digest().hex() != stop["digest"]:
        raise SessionError(f"checkpoint replay diverged at cycle {cycle}")


def resume(s, path):
    """Resume a newly launched session, rejecting inconsistent or malformed records."""
    try:
        if is_zipfile(path) or Path(path).suffix.lower() == ".jhs":
            return continuation.resume(s, path)
        payload = json.loads(Path(path).read_text(encoding="utf8"))
        if payload["version"] != 1:
            raise SessionError("unsupported replay version")
        if s.cps is None:
            raise SessionError("checkpoint replay needs a cloneable machine")
        for stop, key, value in payload["edits"]:
            _reach(s, stop)
            edit(s, key, value)
        _reach(s, payload["stop"])
        return {}
    except (BadZipFile, ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
        raise SessionError(f"invalid replay checkpoint: {exc}") from exc
