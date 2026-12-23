"""Decode register-level sample candidates and plot write density."""

from collections import Counter


class Samples:
    """Keep both halves of each pulse width and the TEST and waveform bits."""

    def __init__(self):
        self.regs = bytearray(32)
        self.kinds = Counter()

    def decode(self, writes):
        for cycle, reg, value in writes:
            self.regs[reg] = value
            if reg == 24:
                if (
                    all(self.regs[base + 4 : base + 7] == b"\x49\x0f\xff" for base in (0, 7, 14))
                    and self.regs[21:24] == b"\xff\xff\x03"
                ):
                    kind, code = "mahoney-preset", value
                else:
                    kind, code = "volume", value & 15
                voice = None
            elif reg < 21 and reg % 7 in (2, 3):
                base = reg - reg % 7
                voice = reg // 7 + 1
                code = self.regs[base + 2] | (self.regs[base + 3] & 15) << 8
                kind = "test-pulse" if self.regs[base + 4] & 0xF8 == 0x48 else "pulse"
            else:
                continue
            self.kinds[kind] += 1
            yield cycle, kind, voice, code


def plot(output, frames, bases, lanes):
    """One independently scaled lane per chip and written register."""
    width = 960
    height = 64 + 48 * len(lanes)
    output.write(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 {height}" '
        'font-family="monospace" font-size="14" fill="#183641">'
    )
    output.write('<rect width="100%" height="100%" fill="#f4f8f9"/>')
    output.write(
        f'<text x="18" y="28">SID writes per video period · {frames} periods · peak at right</text>'
    )
    for i, ((chip, reg), lane) in enumerate(sorted(lanes.items())):
        y = 84 + 48 * i
        peak = max(lane.values())
        addr = bases[chip] + reg
        output.write(
            f'<text x="18" y="{y-9}">{chip}  ${addr:04X}</text>'
            f'<text x="1090"  y="{y-9}">{peak}</text>'
        )
        output.write(f'<rect x="110" y="{y-36}" width="{width}" height="36" fill="#dde9ed"/>')
        output.write(
            f'<svg x="110" y="{y-36}" width="{width}" height="36" viewBox="0 0 {frames} {peak}" '
            'preserveAspectRatio="none">'
        )
        path = "".join(f"M{frame} {peak}v-{count}h1v{count}z" for frame, count in lane.items())
        output.write(f'<path fill="#147468" d="{path}"/></svg>')
    output.write("</svg>")
