"""Disk-backed capture columns for saved program runs."""

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field, fields
from shutil import copyfileobj
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from tqdm import tqdm
from vagrant_moses import smc
from vagrant_moses.machine import ACCESS_DTYPE, HISTORY_DTYPE, EXECUTION_DTYPE

from . import temporal

_DTYPES = (HISTORY_DTYPE, ACCESS_DTYPE, smc.WRITE_FIELDS, "<i8")


def column(path, dtype, mode="r"):
    if path.stat().st_size:
        return np.memmap(path, dtype=dtype, mode=mode)
    return np.empty(0, dtype=dtype)


@dataclass
class Columns:
    """The columns of a saved access log: each one's size in bytes, the role names, the
    video timing and first cycle, the drive units logged, the calls of a hosted song and the
    inputs scheduled."""

    sizes: list
    names: list
    timing: Any
    zero: int
    units: list = field(default_factory=list)
    scheduled: Any = ()
    calls: list = field(default_factory=list)


class _Capture(temporal.Recorder):  # pylint: disable=too-many-instance-attributes
    def __init__(self, root, entry, stack, units):
        super().__init__()
        self.root = root
        self.entry = entry
        self.start = None
        self.last = None
        self.unsorted = False
        self.meta = None
        self.files = {
            key: stack.enter_context((root / key).open("wb"))
            for key in ("0", "1", "2", "3", "layout")
        }

        self.drives = {
            unit: stack.enter_context((root / f"drive{unit}").open("wb")) for unit in units
        }

    def __call__(self, machine, instructions, events, writes):
        super().__call__(machine, instructions, events, writes)
        limit = 2 * self.timing.cycles_per_frame + 2
        for unit, stream in self.drives.items():
            if not machine.drive_history_armed(unit):
                self.start = machine.cycle
                machine.drive_history_arm(unit, limit)
            else:
                batch = machine.execution_array(unit)
                if len(batch) == limit and batch["cycle"][0] >= self.start:
                    raise ValueError(f"incomplete drive {unit} history")
                stream.write(batch[batch["cycle"].searchsorted(self.start) :].tobytes())

    def append(self, instructions, events, writes, other, changed):
        if self.entry is not None:
            found = np.flatnonzero(instructions["pc"] == self.entry)
            if found.size:
                self.entry = None
                instructions = instructions[found[0] :]
            else:
                instructions = instructions[:0]
        if events.size:
            cycles = events["cycle"]
            if (self.last is not None and cycles[0] < self.last) or np.any(
                cycles[1:] < cycles[:-1]
            ):
                self.unsorted = True
            self.last = cycles[-1]
        for key, rows in zip(
            ("0", "1", "2", "3", "layout"), (instructions, events, other, changed, writes)
        ):
            self.files[key].write(rows.tobytes())

    def finish(self, dest):
        for stream in self.files.values():
            stream.close()
        events = column(self.root / "1", ACCESS_DTYPE, "r+")
        if self.unsorted:
            events.sort(order="cycle")
        writes = column(self.root / "layout", smc.WRITE_FIELDS)
        roles = {}
        with ExitStack() as stack:
            for name, indices in temporal.role_batches(self.initial, self.timing, events, writes):
                if name not in roles:
                    path = self.root / str(len(_DTYPES) + len(roles))
                    roles[name] = stack.enter_context(path.open("wb"))
                roles[name].write(indices.astype("<i8", copy=False).tobytes())
        for i, stream in enumerate(self.drives.values(), len(_DTYPES) + len(roles)):
            stream.close()
            Path(stream.name).rename(self.root / str(i))
        sizes = []
        with (self.root / "access.bin").open("wb") as output:
            for i in tqdm(
                range(len(_DTYPES) + len(roles) + len(self.drives)),
                unit="column",
                desc="Saving access log",
                disable=None,
            ):
                path = self.root / str(i)
                sizes.append(path.stat().st_size)
                with path.open("rb") as source:
                    copyfileobj(source, output)
        (self.root / "access.bin").replace(dest / "access.bin")
        return Columns(
            sizes, list(roles), self.timing, self.zero, list(self.drives), self.scheduled
        )


@contextmanager
def capture(dest, entry, units=()):
    """Log a run's CPU transfers from ``entry``, and those of the drives ``units``, into the
    directory ``dest``; once the block ends the log's ``meta`` describes the saved columns, as
    :func:`restore` takes it."""
    dest = Path(dest)
    dest.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest) as temp, ExitStack() as stack:
        log = _Capture(Path(temp), entry, stack, list(units))
        yield log
        log.meta = log.finish(dest)


def restore(directory, meta):
    """The :class:`~jennings_handler.temporal.Trace` of the access log in ``directory`` that
    ``meta`` (:class:`Columns`, or the namespace an earlier snapshot saved) describes."""
    if not isinstance(meta, Columns):
        kept = vars(meta)
        meta = Columns(**{f.name: kept[f.name] for f in fields(Columns) if f.name in kept})
    path = Path(directory) / "access.bin"
    units = meta.units
    types = _DTYPES + ("<i8",) * len(meta.names) + (EXECUTION_DTYPE,) * len(units)
    if len(meta.sizes) != len(types) or sum(meta.sizes) != path.stat().st_size:
        raise ValueError("incomplete access log")
    arrays = []
    offset = 0
    for size, dtype in zip(meta.sizes, types):
        if size < 0 or size % np.dtype(dtype).itemsize:
            raise ValueError("invalid access column")
        arrays.append(
            np.memmap(
                path,
                dtype=dtype,
                mode="r",
                offset=offset,
                shape=(size // np.dtype(dtype).itemsize,),
            )
            if size
            else np.empty(0, dtype)
        )
        offset += size
    history, events, external, changed, *roles = arrays
    return temporal.Trace(
        history=history,
        events=events,
        external=external,
        changed=changed,
        roles=dict(zip(meta.names, roles)),
        drives=dict(zip(units, roles[len(meta.names) :])),
        timing=meta.timing,
        zero=meta.zero,
        calls=meta.calls,
        scheduled=meta.scheduled,
    )
