"""Recognition evidence from the selected file's loaded bytes."""

import re

import dejennings
import pydexomizer as exo

# TSX, LDA source,X, STA $00FC,X, DEX, BNE back to LDA.
_SFX = re.compile(rb"\xba\xbd..\x9d\xfc\x00\xca\xd0\xf7", re.S)


def _players(body, load):
    try:
        from pysidtracker.sidid import default_signatures  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise dejennings.LoadError("SID identification needs jennings-handler[sid]") from exc
    for name, signatures in default_signatures():
        for index, pattern in enumerate(signatures, 1):
            match = pattern.search(body)
            if match:
                yield {
                    "family": name,
                    "evidence": f"SIDId signature {index}",
                    "address": (load + match.start()) & 0xFFFF,
                    "length": match.end() - match.start(),
                }
                break


def _packed(img, body, load):
    prg = load.to_bytes(2, "little") + body
    for entry, reason in img.entries.items():
        if reason == "sys" and entry >= load and _SFX.match(body, entry - load):
            try:
                result = exo.decrunch_sfx(prg, entry=entry)
            except exo.SfxError:
                continue
            if result.data:
                yield _exo("sfx", "SYS stack copy and emulated extraction", entry, result)
    for forward in (False, True):
        try:
            result = exo.decrunch_mem(prg, forward=forward)
        except exo.DecodeError:
            continue
        # The decoder stops at the end marker. Require the whole stream.
        shorter = prg[:-1] if forward else prg[:2] + prg[3:]
        try:
            exo.decrunch_mem(shorter, forward=forward)
        except exo.DecodeError:
            if not result.data:
                continue
            direction = "forward" if forward else "backward"
            yield _exo(f"mem {direction}", "decoded -P39 stream", load, result)


def _exo(variant, evidence, address, result):
    return {
        "family": "Exomizer",
        "variant": variant,
        "evidence": evidence,
        "address": address,
        "output_start": result.start,
        "output_length": len(result.data),
    }


def identify(img):
    """Return every candidate, preserving SIDId configuration order."""
    if img.kind not in ("psid", "rsid", "prg"):
        return []
    body = b"".join(img.mem[a:b].tobytes() for a, b in img.segments)
    load = img.header["load"]
    return list(_packed(img, body, load) if img.kind == "prg" else _players(body, load))


def describe(hit):
    name = " ".join(filter(None, (hit["family"], hit.get("variant"))))
    return f"{name} at ${hit['address']:04X} ({hit['evidence']})"
