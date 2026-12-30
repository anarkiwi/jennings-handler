"""PSID reference renders, data watches and HVSC captures for the sid extra."""

import functools

import numpy as np
import zstandard
from deity_informant_evidence import provenance
from deity_informant_evidence.components import MAX_CYCLES
from pypsid import parse_sid_header
from pysidtracker.emu import SidWriteLog, set_iomap, wire_mpu
from pysidtracker.errors import SidError
from pysidtracker.gridcmp import verdict_lead
from pysidtracker.image import SidImage
from pysidtracker.irqhost import InterruptHost
from pysidtracker.oracle import sidtrace_cadence
from pysidtracker.oracle import aligned_match, boot_flat
from pysidtracker.poweron import place_tune, power_on_ram, psid_play_bank
from pysidtracker.psid import entry_run, psid_entry_regs, psid_init_regs
from pysidtracker.registers import sid_model_for_flags
from pysidtracker.survey import (
    oracle_frames,
    read_sidtrace,
    sidtrace_calls,
    song_frames,
    song_list,
)
from tqdm import tqdm

MODEL_FLAGS = {"6581": 0x10, "8580": 0x20}
#: The fewest calls `play_entry` checks.
LEAST_CALLS = 64


def machine(load, image, poke=None, sid_model="6581"):
    """(mem, mpu): pysidtracker's C64 over its PSID power-on RAM holding `image` placed
    at `load` with the BASIC LOAD pointers, and `poke` {addr: byte}."""
    ram = power_on_ram()
    place_tune(ram, load, image)
    for addr, value in (poke or {}).items():
        ram[addr] = value
    mpu, mem = wire_mpu(ram, sid_model=sid_model)
    return mem, mpu


def sid_image(data, sid_model=None):
    """SidImage of a PSID, its header naming `sid_model` alone when given."""
    image = SidImage.from_sid(data)
    if sid_model:
        flags = image.header.flags & ~0x30 | MODEL_FLAGS[sid_model]
        image.header = image.header.replace(flags=flags)
    return image


def boot(data, song=None, *, poke=None, sid_model=None, setup=None, run_init=None):
    """(mpu, mem, play) after init of 0-based `song` (default the start song) on
    pysidtracker's PSID machine (`oracle.boot_flat`), on the header's SID model unless
    `sid_model`; `poke` {addr: byte} is set and `setup(mpu, ram)` called before init, which
    `run_init` (as boot_flat's `init_run`) may replace. Init of a tune with a play address is
    entered with the registers the PSID driver has (`init_entry`). A SidError where init of a tune
    with a play address does not return: the driver never calls play then."""

    start = []

    def before(mpu, ram):
        start.append(mpu.sp)
        for addr, value in (poke or {}).items():
            ram[addr] = value
        if setup:
            setup(mpu, ram)
        if returns:
            _, mpu.x, mpu.y, mpu.p = init_entry(bytes(data), song)

    song = default_song(data) if song is None else song
    image = sid_image(data, sid_model)
    returns = image.header.play_address
    limit = provenance.MAX_CYCLES if returns else MAX_CYCLES
    _, mpu, mem, play = boot_flat(image, song, limit, setup=before, init_run=run_init)
    if returns and mpu.sp < start[0]:
        raise SidError(f"init did not return within {limit} cycles")
    return mpu, mem, play


def boot_ram(data, sid_model=None):
    """The RAM `boot` starts `data`'s init on."""
    ram = []
    boot(
        data,
        sid_model=sid_model,
        setup=lambda _mpu, live: ram.append(bytearray(live)),
        run_init=lambda *_: None,
    )
    return ram[0]


def header_model(data):
    """The SID model pysidtracker plays a PSID on, from its header."""
    return sid_model_for_flags(parse_sid_header(data).flags)


def default_song(data):
    """0-based start song of a PSID."""
    return parse_sid_header(data).start_song - 1


@functools.lru_cache(maxsize=256)
def init_entry(data, song):
    """``(A, X, Y, P)``: the registers the PSID driver enters init of 0-based `song` with."""
    return psid_init_regs(data, song)


@functools.lru_cache(maxsize=256)
def played(data):
    """The address the PSID driver calls `data`'s play at, again and again, 0 where the start
    song plays itself: the header has none, init takes the driver's interrupt over, or play
    never returns."""
    play = parse_sid_header(data).play_address
    if play and len(entry_run(SidImage.from_bytes(data), default_song(data), 2)[0]) < 2:
        return 0
    return play


@functools.lru_cache(maxsize=256)
def play_entry(data, song, calls=LEAST_CALLS):
    """``((A, X, Y, P), bank)``: the registers and ``$01`` the PSID driver enters play of 0-based
    `song` with, the same at every call: it sets A and ``$01`` and its interrupt's return
    restores the X, Y and flags init left. A ValueError where the registers vary within
    `calls` calls or play stops being called."""
    play = parse_sid_header(data).play_address
    return psid_entry_regs(data, song, max(calls, LEAST_CALLS)), psid_play_bank(play)


def patched(data, patches):
    """PSID `data` with the image bytes loaded at {address: byte} `patches` replaced."""
    head, out = parse_sid_header(data), bytearray(data)
    for addr, value in patches.items():
        out[head.data_start + addr - head.real_load_address] = value
    return bytes(out)


def psid_parts(data):
    """Return (load, init, play, image) of a PSID file."""
    s = SidImage.from_sid(data)
    return s.load, s.header.init_address or s.load, s.header.play_address, s.image


def trace_psid(
    data,
    frames,
    watch=None,
    on_watch=None,
    song=None,
    *,
    poke=None,
    sid_model=None,
    detail=False,
    observe=None,
    remap=None,
):
    """SID writes of init then `frames` play calls on `boot`'s machine: a list per frame,
    init first; init and play run under the jennings Remap `remap`. Each play call is entered
    as the PSID driver enters it (`play_entry`), whatever the call before it left.

    Writes to `watch` addresses are passed to on_watch(frame, addr, value); each write is a
    (register, value) pair, with `detail` a pysidtracker SidWriteLog record (register, address
    read last, pc, value, cycle from its call's start). `observe(mpu, mem,
    log)` is called once the machine is wired; len(log.calls) - 1 is the current call.
    """
    box = []

    def setup(mpu, _ram):
        log = SidWriteLog(mpu, detail=detail, cycles=detail)
        box.append(log)
        if watch:
            mpu.memory.subscribe_to_write(
                watch, lambda addr, value: on_watch(len(log.calls) - 1, addr, value)
            )
        if observe:
            observe(mpu, mpu.memory, log)
        log.start()

    def run_init(mpu, _mem, init, a, max_cycles):
        mpu.run_to_rts(init, a, max_cycles, remap)

    song = default_song(data) if song is None else song
    mpu, _, play = boot(data, song, poke=poke, sid_model=sid_model, setup=setup, run_init=run_init)
    driven = frames and parse_sid_header(data).play_address
    regs, bank = play_entry(bytes(data), song, frames) if driven else (None, None)
    for _ in tqdm(range(frames), desc="psid", unit="frame"):
        depth = mpu.sp
        box[0].start()
        if driven:
            _, mpu.x, mpu.y, mpu.p = regs
            set_iomap(mpu, bank)
        mpu.run_to_rts(play, 0, MAX_CYCLES, remap)
        if mpu.sp < depth:
            raise SidError("play call did not return")
    return box[0].calls


def song_calls(data, song, hvsc):
    """Play calls of 0-based subtune `song` over its HVSC length, at the tune's cadence;
    `hvsc` is a directory holding DOCUMENTS/Songlengths.md5."""
    return song_frames(data, song + 1, hvsc=hvsc)


def against(path, data, song, max_lead=4):
    """None if the render of 1-based `song` of SID `data`
    matches the sidtrace capture at `path` over its play calls within a silent lead-in, else
    (frame, register, capture, render) at their first difference."""
    try:
        rows = read_sidtrace(path)
    except zstandard.ZstdError as exc:
        raise ValueError(f"invalid compressed capture: {exc}") from exc
    calls = sidtrace_calls(rows, cycles_per_frame=sidtrace_cadence(rows))
    if not calls:
        raise ValueError("capture contains no complete play calls")
    n, ref = oracle_frames(rows, nframes=calls)
    got = np.asarray(InterruptHost(data, song - 1).grid(n + max_lead))
    if np.array_equal(ref, got[:n]) or aligned_match(ref.tolist(), got.tolist(), max_lead=max_lead):
        return None
    v = verdict_lead(ref, got[:n], max_lead=0)
    f, r = v.first, v.first_reg
    return f, r, int(ref[f, r]), int(got[f, r])


def songs(spec, data):
    """0-based subtunes of an HVSC-style 1-based spec ('all', '1,3-5')."""
    return [s - 1 for s in song_list(spec, parse_sid_header(data).songs)]
