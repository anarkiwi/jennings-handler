"""Generate Pucrunch C64 header fingerprints from mist64/pucrunch pucrunch.h."""

import hashlib
import re
import sys
from pathlib import Path
from itertools import pairwise

FIELDS = "SizeLo EndLo InposLo EscValue OutposLo EscBits MaxGamma ExtraBits Ranks RankBits"
# CPX #ranks, BCC, TXA, LDX #4: a byte value past the rank table keeps its low bits in the stream.
_RANKS = bytes.fromhex("e01090068aa204")


def signatures(header):
    for name, data in re.findall(r"header(C64\w*)\[\] = \{(.*?)\};", header, re.S):
        table = header.split(f"fixTable{name}[] = {{")[1].split("};")[0]
        raw = bytearray(int(n, 16) for n in re.findall(r"0x([0-9a-fA-F]{2})\b", data))[:-15]
        ranks = raw.index(_RANKS)
        fields = {"Ranks": ranks + 1, "RankBits": ranks + 6}
        mask = list(fields.values())
        for offset in mask:
            raw[offset] = 0
        for key, a, b in re.findall(r"\{ft(\w+),\s*(0x\w+)\s*-\s*(0x\w+)", table):
            offset = int(a, 16) - int(b, 16)
            fields[key] = offset
            mask.append(offset)
            raw[offset] = 0
        entry = fields.get("ExecLo")
        if entry is not None and fields.get("ExecHi") != entry + 1:
            raise ValueError(f"split execution address in {name}")
        yield (
            name,
            len(raw),
            hashlib.sha256(raw).hexdigest(),
            bytes(b - a for a, b in pairwise([0, *sorted(mask)])).hex(),
            tuple(fields[k] for k in FIELDS.split()),
            entry,
        )


if __name__ == "__main__":
    print("SIGNATURES =", tuple(signatures(Path(sys.argv[1]).read_text(encoding="latin1"))))
