"""Recognition evidence from the selected file's loaded bytes."""

import re
import struct

import dejennings
import pydexomizer as exo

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


def _pucrunch(body, load):
    """Pucrunch -c0, as written by SavePack and OutputEof in pucrunch.c."""
    if not body.startswith(b"pu") or len(body) < 14:
        return
    end, esc, start, bits, width, limit, extra, count = struct.unpack_from("<HBHBBBB2xB", body, 2)
    size = end + 256 - load
    if count > 15 or len(body) != 14 + count + size or size <= 0:
        return
    if bits > 8 or esc >= 1 << bits or extra > 4 or not 6 <= width <= 8:
        return
    gamma = width - 1
    if limit != 1 << gamma:
        return
    # EOF after the escape selector is gamma(2), then the maximum gamma code.
    marker = "100" + "1" * (2 * gamma)
    suffix = f"{int.from_bytes(body[-4:], 'big'):032b}".rstrip("0")
    padding = 32 - len(suffix)
    if padding > 7 or not suffix.endswith(marker):
        return
    if size * 8 <= bits + len(marker) + padding:
        return
    yield {
        "family": "Pucrunch",
        "variant": "-c0",
        "address": load,
        "output_start": start,
        "evidence": "pu header, packed extent and EOF marker",
    }


def _packed(img, body, load):
    yield from _pucrunch(body, load)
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
