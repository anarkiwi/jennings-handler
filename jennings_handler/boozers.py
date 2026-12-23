"""ByteBoozer 2 and Doynamite 1.0 interleaved LZ streams."""

from hashlib import sha256

from . import lz

_WIDTHS = ((4, 7, 10, 13), (3, 6, 8, 10))
_B2 = "bb23a8a5b4ff30094838a94f351c9798615e8b79710bc7fd9d5448d9c0174da6"


class _Reader:
    def __init__(self, data, widths):
        self.widths = widths
        self.data = data
        self.index = self.bits = 0

    def byte(self):
        if self.index == len(self.data):
            raise ValueError("truncated LZ data")
        self.index += 1
        return self.data[self.index - 1]

    def bit(self):
        if not self.bits & 127:
            self.bits = self.byte() * 2 + 1
        else:
            self.bits <<= 1
        self.bits &= 511
        return self.bits >> 8

    def length(self, doy):
        n = 1
        while (doy or n < 128) and self.bit() != doy:
            n = 2 * n + self.bit()
            if n > 256:
                raise ValueError("invalid length")
        return n

    def distance(self, short, doy):
        prefix = 2 * self.bit() + self.bit()
        if doy and short:
            prefix ^= 3
        widths = self.widths[short]
        n = widths[prefix]
        offset = 0
        for _ in range(n % 8):
            offset = offset * 2 + (self.bit() ^ (doy or n < 8))
        if n >= 8:
            offset = offset * 256 + 255 - self.byte()
        if doy:
            offset += sum(1 << k for k in widths[:prefix])
        return offset + 1

    def match(self, doy):
        if doy:
            short = self.bit()
            distance = self.distance(short, True)
            if short:
                return 2, distance
            n = 1
            while n < 256:
                n = n * 2 + self.bit()
                if self.bit():
                    return n + 1, distance
            raise ValueError("invalid match")
        n = self.length(False)
        return n + 1, self.distance(n == 1, False) if n != 255 else 0


def parse_widths(text):
    if text is None:
        return _WIDTHS
    short, long = text.split(":")
    tables = tuple(tuple(int(n) for n in group.split("/")) for group in (long, short))
    for sizes in tables:
        if len(sizes) != 4 or not 0 < sizes[0] < sizes[1] < sizes[2] < sizes[3] <= 15:
            raise ValueError("expected four increasing offset lengths in 1..15")
    return tables


def blocks(stream, start, doy=False, *, window=None, per_page=False, offset_lengths=None):
    """Yield decoded runs. Windowed streams retain only recent match history."""
    if window is not None and (window < 256 or window & (window - 1)):
        raise ValueError("window must be a power of two >= 256")
    src = _Reader(stream, parse_widths(offset_lengths))
    history = bytearray()
    cursor = start
    while window or cursor <= 65536:
        if window and len(history) >= window * 2:
            del history[:-window]
        if src.bit() == doy:
            n = src.length(doy)
            literal = stream[src.index : src.index + n]
            if len(literal) != n:
                raise ValueError("truncated literals")
            src.index += n
            block = literal[::-1] if doy else literal
            history.extend(block)
            yield block
            cursor += n
            explicit = (cursor - n) >> 8 != cursor >> 8 if window or per_page else n == 255 + doy
            if explicit:
                continue
        n, distance = src.match(doy)
        if n == 256 + doy:
            pad = src.bits & 255
            if doy and distance != 1:
                raise ValueError("invalid end marker")
            if (
                not history
                or src.index != len(stream)
                or pad & (pad - 1)
                or (not window and cursor > 65536)
            ):
                raise ValueError("invalid stream end")
            return
        if window and distance > window:
            raise ValueError("invalid match distance")
        if window and any(at % window + n > window for at in (cursor, cursor - distance)):
            raise ValueError("match crosses a window boundary")
        block = lz.match(history, distance, n)
        history.extend(block)
        yield block
        cursor += n
    raise ValueError("output beyond RAM")


def decode(stream, start, doy=False, **options):
    return b"".join(blocks(stream, start, doy, **options))


def recover(prg, load):
    if load != 0x801 or len(prg) <= 215:
        return
    code = bytearray(prg[2:215])
    transfer, start, source, entry = (
        int.from_bytes(code[k : k + 2], "little") for k in (31, 133, 188, 202)
    )
    for k in (31, 133, 188, 202):
        code[k : k + 2] = b"\0\0"
    if (
        sha256(code).hexdigest() != _B2
        or transfer != len(prg) + 0x6FF
        or source != 65536 - len(prg) + 215
    ):
        return
    try:
        data = decode(prg[215:], start)
    except ValueError:
        return
    yield {
        "family": "ByteBoozer 2",
        "variant": "sfx",
        "address": load,
        "entry": entry,
        "output_start": start,
        "output_length": len(data),
        "evidence": "loader fingerprint and decoded stream",
    }, data
