"""ByteBoozer 2 and Doynamite 1.0 interleaved LZ streams."""

from hashlib import sha256

_WIDTHS = ((4, 7, 10, 13), (3, 6, 8, 10))
_B2 = "bb23a8a5b4ff30094838a94f351c9798615e8b79710bc7fd9d5448d9c0174da6"


class _Reader:
    def __init__(self, data):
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
        widths = _WIDTHS[short]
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


def decode(stream, start, doy=False):
    src = _Reader(stream)
    out = bytearray()
    while len(out) <= 65536 - start:
        if src.bit() == doy:
            n = src.length(doy)
            block = stream[src.index : src.index + n]
            if len(block) != n:
                raise ValueError("truncated literals")
            src.index += n
            out.extend(block[::-1] if doy else block)
            if n == 255 + doy:
                continue
        n, distance = src.match(doy)
        if n == 256 + doy:
            pad = src.bits & 255
            if doy and distance != 1:
                raise ValueError("invalid end marker")
            if not out or src.index != len(stream) or pad & (pad - 1) or len(out) > 65536 - start:
                raise ValueError("invalid stream end")
            return bytes(out)
        if distance > len(out):
            raise ValueError("invalid match distance")
        for _ in range(n):
            out.append(out[-distance])
    raise ValueError("output beyond RAM")


def recover(prg, load):
    if load != 0x801 or len(prg) <= 215:
        return
    code = bytearray(prg[2:215])
    transfer, start, source, _ = (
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
        "output_start": start,
        "output_length": len(data),
        "evidence": "loader fingerprint and decoded stream",
    }, data
