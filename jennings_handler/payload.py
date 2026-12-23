"""Verified PRG sources and RAM runs reached by replay."""

import hashlib

import dejennings
import numpy as np
from jennings.acme import Acme, AcmeError


def _source(prg, entry):
    image = dejennings.load_bytes(prg, kind="prg")
    start = image.header["load"]
    if entry is not None and start <= entry < start + len(prg) - 2:
        image.entry(entry, "entry")
    listing = dejennings.descend(
        image, image.entries, inside=image.segments, resolve=False, split_rom=False
    )
    source = dejennings.source(listing)
    if Acme([("payload", source)]).run().image() != (start, prg[2:]):
        raise dejennings.RoundTripError("assembled image differs from extracted bytes")
    return source


def write(path, hit, data):
    """Save the exact bytes and reassemble generated source before linking it."""
    start = hit["output_start"]
    prg = start.to_bytes(2, "little") + data
    path.write_bytes(prg)
    row = dict(hit, file=path.name, sha256=hashlib.sha256(data).hexdigest())
    if start + len(data) > 65536:
        row["source_error"] = "payload wraps memory"
        return row
    try:
        source = _source(prg, hit.get("entry"))
    except (dejennings.LoadError, dejennings.RoundTripError, AcmeError) as exc:
        row["source_error"] = str(exc)
    else:
        asm = path.with_suffix(".asm")
        asm.write_text(source, encoding="utf8")
        row["source"] = asm.name
    return row


class Written:
    """First physical RAM store cycle per byte, including unchanged stores."""

    def __init__(self):
        self.zero = None
        self.first = np.full(65536, np.iinfo(np.int64).max, dtype=np.int64)

    def __call__(self, machine, writes):
        if self.zero is None:
            self.zero = machine.cycle
        ram = writes[writes["target"] == 0]
        np.minimum.at(self.first, ram["addr"], ram["cycle"] - self.zero)

    def recover(self, stages):
        """Contiguous previously written RAM containing each cut's executed byte."""
        for index, stage in enumerate(stages[1:], 1):
            pc = stage.pc
            if self.first[pc] >= stage.cycle:
                continue
            untouched = self.first >= stage.cycle
            before = np.flatnonzero(untouched[:pc])
            after = np.flatnonzero(untouched[pc:])
            start = int(before[-1]) + 1 if before.size else 0
            end = pc + int(after[0]) if after.size else 65536
            yield {
                "family": "observed",
                "variant": "write then execute",
                "stage": index,
                "cycle": stage.cycle,
                "entry": pc,
                "output_start": start,
                "output_length": end - start,
                "evidence": "execution in a contiguous run of RAM stores",
            }, stage.state.ram[start:end].tobytes()
