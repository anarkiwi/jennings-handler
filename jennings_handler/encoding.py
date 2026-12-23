"""Restore Exomizer -E headers and validate Doynamite 1.0 offset tables."""

import re

import pydexomizer as exo

from . import boozers

_REVERSE = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _prefix(table, first):
    """Splice a byte-aligned table before a partial bit buffer with a stop bit."""
    if not first or table[0] != 128:
        raise ValueError("invalid Exomizer bit buffer marker")
    marker = first & -first
    count = 8 - marker.bit_length()
    bits = int.from_bytes(table[1:], "big")
    width = (len(table) - 1) * 8
    top = bits >> (width - count)
    rest = ((bits << count) & ((1 << width) - 1)) | (first >> (8 - count))
    return bytes([top << (8 - count) | marker]) + rest.to_bytes(width // 8, "big")


def restore(table, stream, proto):
    """Inline the separate binary encoding. Both inputs are in decoder order."""
    aligned = proto & exo.PFLAG_BITS_ALIGN_START
    size = 34 if proto & exo.PFLAG_4_OFFSET_TABLES else 26
    if not stream or len(table) != size + (not aligned):
        raise ValueError("invalid Exomizer encoding length or empty stream")
    if aligned:
        return table + stream
    if proto & exo.PFLAG_BITS_ORDER_BE:
        header = _prefix(table, stream[0])
    else:
        header = _prefix(table.translate(_REVERSE), _REVERSE[stream[0]]).translate(_REVERSE)
    return header + stream[1:]


def _offsets(widths):
    base = 1
    for n in widths:
        delta = 32768 if n > 8 else 256 if n == 8 else 0
        yield n, -(base + 1 + delta) & 65535
        base += 1 << n


def offset_lengths(text):
    """Read an lz --emit-offset-tables file, checking both offset adjustments."""
    rows = [s.partition(";")[0].strip() for s in text.splitlines()]
    rows = [s for s in rows if s]
    if len(rows) < 19 or rows[0] != "_lz_moff_length" or rows[9] != "_lz_moff_adjust_lo":
        raise ValueError("invalid Doynamite table structure")
    codes = {255 >> (n - 1): n for n in range(1, 8)}
    codes.update({191 >> (n - 9): n for n in range(9, 16)})
    codes[0] = 8

    def value(row):
        match = re.fullmatch(r"\.byte\s+%([01]{8})", row)
        if not match:
            raise ValueError("invalid Doynamite table byte")
        return int(match[1], 2)

    widths = [codes.get(value(row), 0) for row in rows[1:9]]
    lengths = ":".join("/".join(map(str, group)) for group in (widths[7:3:-1], widths[:4]))
    long, short = boozers.parse_widths(lengths)
    offsets = [*_offsets(long), *reversed(list(_offsets(short)))]
    lo = [adjust & 255 for _, adjust in offsets]
    hi = [adjust >> 8 for n, adjust in offsets if n >= 8]
    skipped = sum(n < 8 for n in long)
    if (
        rows[18] != f"_lz_moff_adjust_hi = *-{skipped}"
        or [value(row) for row in rows[10:18] + rows[19:]] != lo + hi
    ):
        raise ValueError("inconsistent Doynamite offset adjustments")
    return lengths
