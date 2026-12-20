"""C64 song initialization with a bus trace shared by proof and reduction."""

from functools import lru_cache

from awhbitahl import freerun, native, provenance
from vagrant_moses import smc

from . import sidlog


@lru_cache(maxsize=1)
def _ready(ntsc, devices):
    return sidlog.boot(ntsc, devices)[0]


def starts(img, init, play, songs, volatile, *, traces=None, limit=provenance.MAX_CYCLES):
    """Call init on independent forks, retaining RAM, port registers and bus provenance."""
    devices = sidlog.devices(img)
    base = _ready(img.header["clock"] == "NTSC", devices).clone()
    if img.kind == "psid":
        freerun.mask(base)
    base.mpu.sp = native.mpu_of().sp
    segments = img.merged()
    for lo, hi in segments:
        base.ram[lo:hi] = img.mem[lo:hi].tobytes()

    idle = 2  # Match provenance.native and the play orbit's return frame.

    def machine(mem, pc, a):
        m = base.clone()
        rec = smc.Recorder(m, bytes(m.ram))
        tracer = smc.Tracer(rec, smc.trace_table(), idle, volatile[0])
        rec.begin()
        # pylint: disable=protected-access
        host = freerun._Host(m, None, idle, [], rec=rec, tracer=tracer)
        host._enter(m, freerun.Call(pc, a, img.ports[pc], True))
        m.breakpoint(idle)
        start = m.cycle
        m.run(start + limit)
        if m.mpu.pc != idle or m.jammed:
            raise RuntimeError(f"init at ${pc:04X} with A=${a:02X}: did not return")
        log, idx, _ = tracer.snap()
        got = tracer.facts()
        if traces is not None:
            traces.append((got, m.cycle - start))
        mem[:] = m.ram
        mem[:2] = (m.port_dir, img.ports[play])
        stored = {x for x, _ in got.writes}
        stored.update((0x100 | base.mpu.sp, 0x100 | ((base.mpu.sp - 1) & 255)))
        stored.update(memoryview(idx).cast("H"))
        return log, stored

    return provenance.starts(bytes(base.ram), init, volatile, [s - 1 for s in songs], machine)
