"""Disk-backed capture columns for saved program runs."""

from contextlib import contextmanager, ExitStack
from shutil import copyfileobj
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
from tqdm import tqdm
from vagrant_moses import smc
from vagrant_moses.machine import ACCESS_DTYPE, HISTORY_DTYPE

from . import temporal

_DTYPES = (HISTORY_DTYPE, ACCESS_DTYPE, smc.WRITE_FIELDS, "<i8")


def _map(path, dtype, mode="r"):
    if path.stat().st_size:
        return np.memmap(path, dtype=dtype, mode=mode)
    return np.empty(0, dtype=dtype)


class _Capture(temporal.Recorder):
    def __init__(self, root, entry, stack):
        super().__init__()
        self.root = root
        self.entry = entry
        self.last = None
        self.unsorted = False
        self.files = {
            key: stack.enter_context((root / key).open("wb"))
            for key in ("0", "1", "2", "3", "layout")
        }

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
        events = _map(self.root / "1", ACCESS_DTYPE, "r+")
        if self.unsorted:
            events.sort(order="cycle")
        writes = _map(self.root / "layout", smc.WRITE_FIELDS)
        roles = {}
        with ExitStack() as stack:
            for name, indices in temporal.role_batches(self.initial, self.timing, events, writes):
                if name not in roles:
                    path = self.root / str(len(_DTYPES) + len(roles))
                    roles[name] = stack.enter_context(path.open("wb"))
                roles[name].write(indices.astype("<i8", copy=False).tobytes())
        sizes = []
        with (self.root / "access.bin").open("wb") as output:
            for i in tqdm(
                range(len(_DTYPES) + len(roles)),
                unit="column",
                desc="Saving access log",
                disable=None,
            ):
                path = self.root / str(i)
                sizes.append(path.stat().st_size)
                with path.open("rb") as source:
                    copyfileobj(source, output)
        (self.root / "access.bin").replace(dest / "access.bin")
        return SimpleNamespace(
            sizes=sizes, names=list(roles), timing=self.timing, zero=self.zero, calls=[]
        )


@contextmanager
def capture(args, entry):
    if not args.access_log:
        yield None
        return
    dest = Path(args.save)
    dest.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest) as temp, ExitStack() as stack:
        log = _Capture(Path(temp), entry, stack)
        yield log
        args.analysis.transfer_file = log.finish(dest)


def restore(directory, meta):
    path = Path(directory) / "access.bin"
    if len(meta.sizes) != len(_DTYPES) + len(meta.names) or sum(meta.sizes) != path.stat().st_size:
        raise ValueError("incomplete access log")
    arrays = []
    offset = 0
    for size, dtype in zip(meta.sizes, _DTYPES + ("<i8",) * len(meta.names)):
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
    return SimpleNamespace(
        history=history,
        events=events,
        external=external,
        changed=changed,
        roles=dict(zip(meta.names, roles)),
        timing=meta.timing,
        zero=meta.zero,
        calls=meta.calls,
    )
