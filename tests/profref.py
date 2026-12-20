"""The decode-hook profile the native call-stack profile replaced, kept as its reference: each
instruction's cycles, from its decode to the next, to the routine on a shadow stack kept from
the stack pointer and the pushed return address, and to the raster line of its decode."""

import numpy as np

from jennings_handler.session import Profile


def frames(pc, sp, pushed):
    """The routine entry each decode ran in (-1 the first routine) and ``{entry: calls}``: a
    frame opens after a ``JSR`` (two pushed, the return less one) or an interrupt entry."""
    out = np.full(len(pc), -1, np.int64)
    entry, height, calls = [-1], [0x1FF], {}
    for i in range(1, len(pc)):
        drop = sp[i - 1] - sp[i]
        while len(height) > 1 and sp[i] > height[-1]:
            entry.pop()
            height.pop()
        jsr = drop == 2 and pushed[i] == (pc[i - 1] + 2) & 0xFFFF
        if jsr or 3 <= drop <= 5:
            entry.append(int(pc[i]))
            height.append(sp[i])
            calls[entry[-1]] = calls.get(entry[-1], 0) + 1
        out[i] = entry[-1]
    return out, calls


def reference(m, cycles, chunk):
    """Run machine ``m`` ``cycles`` cycles, ``chunk`` at a time, under a decode hook: the
    :class:`~jennings_handler.session.Profile` of its routines and decode lines."""
    rows = [] if m.reset_pending else [(m.cycle - 1, m.mpu.pc, m.mpu.sp, 0)]
    ram = m.ram

    def hook(mc):
        sp = mc.mpu.sp
        pushed = ram[0x100 | ((sp + 1) & 0xFF)] | ram[0x100 | ((sp + 2) & 0xFF)] << 8
        rows.append((mc.cycle, mc.mpu.pc, sp, pushed))

    end = m.cycle + cycles + int(m.reset_pending)
    m.set_decode_hook(hook)
    try:
        while m.cycle < end and not m.jammed:
            m.run(min(end, m.cycle + chunk), boundary=True)
    finally:
        m.set_decode_hook(None)
    a = np.array(rows, np.int64)
    cyc = np.append(a[:, 0], m.cycle - 1)
    spent = np.diff(cyc)
    at, calls = frames(a[:, 1], a[:, 2], a[:, 3])
    line = m.beam(a[:, 0])[1]
    keys, idx = np.unique(at, return_inverse=True)
    own = np.bincount(idx, weights=spent, minlength=len(keys)).astype(np.int64)
    routines = {
        (None if k < 0 else int(k)): (int(c), calls.get(int(k), 0)) for k, c in zip(keys, own)
    }
    lines = {}
    for ln, k, c in zip(line.tolist(), at.tolist(), spent.tolist()):
        row = lines.setdefault(ln, {})
        row[None if k < 0 else k] = row.get(None if k < 0 else k, 0) + c
    return Profile(int(cyc[-1] - cyc[0]), routines, dict(sorted(lines.items())))
