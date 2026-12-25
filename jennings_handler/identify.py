"""Recognition evidence from the selected file's loaded bytes."""

import re

import dejennings
import pydexomizer as exo

from . import pu, boozers, tscrunch, sfx
from .load import SID_KINDS

# TSX, LDA source,X, STA $00FC,X, DEX, BNE back to LDA.
_SFX = re.compile(rb"\xba\xbd..\x9d\xfc\x00\xca\xd0\xf7", re.S)


def _players(body, load):
    try:
        from pysidtracker.sidid import matches  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise dejennings.LoadError("SID identification needs jennings-handler[sid]") from exc
    for match in matches(body):
        yield {
            "family": match.name,
            "evidence": f"SIDId signature {match.signature}",
            "address": (load + match.offset) & 0xFFFF,
            "length": match.length,
        }


def recover(img, proto=exo.PROTO_DEFAULT):
    if img.kind != "prg":
        return
    body = b"".join(img.mem[a:b].tobytes() for a, b in img.segments)
    load = img.header["load"]
    prg = load.to_bytes(2, "little") + body
    yield from pu.recover(prg, load)
    yield from boozers.recover(prg, load)
    yield from tscrunch.recover(prg, load)
    for entry, reason in img.entries.items():
        if reason == "sys" and entry >= load and _SFX.match(body, entry - load):
            try:
                for hit, data in sfx.recover(prg, entry):
                    hit["evidence"] = "SYS stack copy and emulated SFX write region"
                    yield hit, data
            except exo.SfxError:
                continue
    for forward in (False, True):
        try:
            result = exo.decrunch_mem(prg, forward=forward, proto=proto)
        except exo.DecodeError:
            continue
        # The decoder stops at the end marker. Require the whole stream.
        shorter = prg[:-1] if forward else prg[:2] + prg[3:]
        try:
            exo.decrunch_mem(shorter, forward=forward, proto=proto)
        except exo.DecodeError:
            if not result.data:
                continue
            direction = "forward" if forward else "backward"
            yield _exo(f"mem {direction}", f"decoded -P{proto} stream", load, result)


def _exo(variant, evidence, address, result):
    return {
        "family": "Exomizer",
        "variant": variant,
        "evidence": evidence,
        "address": address,
        "output_start": result.start,
        "output_length": len(result.data),
    }, result.data


def identify(img):
    """Return every candidate, preserving SIDId configuration order."""
    if img.kind == "prg":
        return [hit for hit, _ in recover(img)]
    if img.kind not in SID_KINDS:
        return []
    body = b"".join(img.mem[a:b].tobytes() for a, b in img.segments)
    load = img.header["load"]
    return list(_players(body, load))


def describe(hit):
    name = " ".join(filter(None, (hit["family"], hit.get("variant"))))
    return f"{name} at ${hit['address']:04X} ({hit['evidence']})"
