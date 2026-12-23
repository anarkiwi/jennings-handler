"""Recognize C64 TSCrunch 1.3.2 loaders and decode their embedded streams."""

from hashlib import sha256

# Transfer address, compressed source, output address, jump target and zero run.
_PATCHES = {
    "boot": (0x1E, 0x3F, 0x42, 0x7D, 0xCC),
    "blank_boot": (0x23, 0x44, 0x47, 0x82, 0xD1),
    "boot2": (0x26, 0x21, 0x23, 0x85, 0xD4),
}


def fingerprint(name, code):
    header = bytearray(code)
    *words, run = _PATCHES[name]
    for at in words:
        header[at : at + 2] = b"\0\0"
    header[run] = 0
    return len(header), sha256(header).hexdigest()


SIGNATURES = {
    "boot": (232, "69c110d5427e461856c37df592465fbf200105e150d0ab220f4f30357320e184"),
    "blank_boot": (237, "0d0217c4d48b664896a290e977db8b531d0451e35fc87c1bad611c0607ab958e"),
    "boot2": (241, "89b9d851f502b409dea338003449ddd8de69c112b5acb3dfe1272b461f65b261"),
}


def _decode(data, zeros, limit):
    out = bytearray()
    pos = 0
    while len(out) <= limit:
        tag = data[pos]
        pos += 1
        if tag == 0x20:
            if pos != len(data) or not out:
                raise ValueError("invalid terminator")
            return bytes(out)
        if 0 < tag < 0x20:
            out.extend(data[pos : pos + tag])
            pos += tag
            continue
        if tag == 0x81:
            out.extend(bytes(zeros))
            continue
        if tag >= 0x80 and tag & 1:
            out.extend(bytes([data[pos]]) * (1 + ((tag & 127) >> 1)))
            pos += 1
            continue
        if tag < 0x80:
            length, distance = 2, 127 - tag
            if not 1 <= distance <= 94:
                raise ValueError("invalid pair")
        else:
            size = (tag & 127) >> 2
            if tag & 2:
                length, distance = size + 1, data[pos]
                pos += 1
            else:
                high = data[pos + 1]
                length = (size << 1) + (high >> 7) + 1
                distance = 32768 - ((high & 127) << 8) - data[pos]
                pos += 2
            if length < 3 or not 2 <= distance <= 32767:
                raise ValueError("invalid match")
        _expand(out, distance, length)
    raise ValueError("output beyond RAM")


def _expand(out, distance, length):
    if distance > len(out):
        raise ValueError("reference before output")
    start = len(out) - distance
    pattern = out[start : start + length]
    out.extend((pattern * ((length + distance - 1) // distance))[:length])


def decode(raw, start):
    """Decode a headerless memory stream with the supplied destination."""
    if not raw or not raw[0] or not 0 <= start <= 65535:
        raise ValueError("invalid TSCrunch stream parameters")
    try:
        return _decode(raw[1:], raw[0] + 1, 65536 - start)
    except IndexError as exc:
        raise ValueError("truncated TSCrunch stream") from exc


def recover(prg, load):
    if load != 0x801 or len(prg) - 2 > 65536 - load:
        return

    def word(index):
        return int.from_bytes(prg[index : index + 2], "little")

    for name, (size, digest) in SIGNATURES.items():
        if len(prg) <= size or fingerprint(name, prg[:size])[1] != digest:
            continue
        transfer, source, target, jump, run = _PATCHES[name]
        if (
            word(transfer) != len(prg) + 0x6FF
            or word(source) != 65536 - len(prg) + size
            or not prg[run]
        ):
            continue
        start = word(target)
        try:
            decoded = _decode(prg[size:], prg[run] + 1, 65536 - start)
        except (ValueError, IndexError):
            continue
        yield {
            "family": "TSCrunch",
            "variant": {"boot": "-x", "blank_boot": "-x -b", "boot2": "-x2"}[name],
            "address": load,
            "output_start": start,
            "output_length": len(decoded),
            "entry": word(jump),
            "evidence": "loader fingerprint, relocation fields and decoded stream",
        }, decoded
