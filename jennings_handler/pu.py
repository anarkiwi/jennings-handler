"""Bounded Pucrunch decoding with C64 loader and -c0 header validation."""

from hashlib import sha256
from itertools import accumulate
from struct import unpack_from

from .pu_headers import SIGNATURES


class _Bits:
    def __init__(self, data, gamma):
        self.data = data
        self.gamma = gamma
        self.pos = 0

    def take(self, n):
        i, off = divmod(self.pos, 8)
        self.pos += n
        if self.pos > 8 * len(self.data):
            raise ValueError("truncated token")
        word = int.from_bytes(self.data[i : i + 2], "big")
        return (word >> (8 * min(2, len(self.data) - i) - off - n)) & ((1 << n) - 1)

    def code(self):
        n = 0
        while n < self.gamma and self.take(1):
            n += 1
        return (1 << n) + self.take(n)

    def repeat(self, table, low):
        """A run: its byte is ranked in ``table`` or, past ``256 >> low`` ranks, given by its
        high bits in the code and its ``low`` bits."""
        ranks = 256 >> low
        n = self.code()
        if n >= 1 << self.gamma:
            rest = 8 - self.gamma
            n = ((n - (1 << self.gamma)) << rest) + self.take(rest) + ((self.code() - 1) << 8)
        key = self.code()
        byte = table[key - 1] if key < ranks else ((key - ranks) << low) + self.take(low)
        return bytes([byte]) * (n + 1)


def _decode(stream, table, esc, bits, width, extra, low, limit):
    src = _Bits(stream, width - 1)
    out = bytearray()
    while len(out) <= limit:
        tag = src.take(bits)
        if tag != esc:
            out.append((tag << (8 - bits)) + src.take(8 - bits))
            continue
        length = src.code() + 1
        high = delta = 0
        if length > 2:
            high = src.code() - 1
            if high == (1 << width) - 2:
                if length == 3:
                    remaining = len(stream) * 8 - src.pos
                    if not out or remaining > 7 or src.take(remaining):
                        raise ValueError("invalid end")
                    return bytes(out)
                delta = src.take(8)
                high = 0
            else:
                high = (high << extra) + src.take(extra)
        elif src.take(1):
            if src.take(1):
                out.extend(src.repeat(table, low))
            else:
                esc = src.take(bits)
                out.append((tag << (8 - bits)) + src.take(8 - bits))
            continue
        distance = (high << 8) + 256 - src.take(8)
        if distance > len(out):
            raise ValueError("invalid distance")
        for _ in range(length):
            out.append((out[-distance] + delta) & 255)
    raise ValueError("output beyond RAM")


def _header(prg, load):
    def word(i):
        return int.from_bytes(prg[i : i + 2], "little")

    if prg[2:4] == b"pu" and len(prg) >= 16:
        end, esc, start, bits, width, limit, extra, count = unpack_from("<HBHBBBB2xB", prg, 4)
        if (
            6 <= width <= 8
            and limit == 1 << (width - 1)
            and end + 256 - load == len(prg) - 16 - count
        ):
            yield "-c0", 16, count, start, esc, bits, width, extra, 4, word(13)
    if load != 0x801:
        return
    for name, n, digest, mask, offsets, entry in SIGNATURES:
        if n >= len(prg):
            continue
        code = bytearray(prg[:n])
        for i in accumulate(bytes.fromhex(mask)):
            code[i] = 0
        if sha256(code).hexdigest() == digest:
            size, end, source, esc, start, bits, width, extra, ranks, low = offsets
            if prg[ranks] != 256 >> prg[low]:
                continue
            count = ((word(size) - word(end) + word(source) - load + 2) & 65535) - n
            params = (prg[i] for i in (esc, bits, width, extra, low))
            yield name, n, count, word(start), *params, None if entry is None else word(entry)


def recover(prg, load):
    for name, n, count, start, esc, bits, width, extra, low, entry in _header(prg, load):
        if not (
            0 <= count < 256 >> low
            and 0 <= bits <= 8
            and esc < 1 << bits
            and 6 <= width <= 8
            and extra <= 4
        ):
            continue
        try:
            stream, table = prg[n + count :], prg[n : n + count]
            data = _decode(stream, table, esc, bits, width, extra, low, 65536 - start)
        except (ValueError, IndexError):
            continue
        hit = {
            "family": "Pucrunch",
            "variant": name,
            "address": load,
            "output_start": start,
            "output_length": len(data),
            "evidence": "validated header and decoded stream",
        }
        if entry not in (None, 0xFFFF):
            hit["entry"] = entry
        yield hit, data
