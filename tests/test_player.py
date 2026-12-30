"""The routine an interrupt-driven tune plays from, on assembled tunes and on HVSC's."""

from types import SimpleNamespace

import numpy as np
import pytest

from conftest import sid
from vagrant_moses import memmap, roms

from jennings_handler import player
from jennings_handler.load import load_bytes

pytest.importorskip("pysidtracker")

#: LDX #v, INX, STX $1100, STX $D400 as a subroutine at $1080.
PLAY = "ae0011 e8 8e0011 8e00d4 60"
EXIT = "4c81ea"
#: Raise a CIA 2 timer NMI every $2000 cycles.
TIMER = "a9008d04dd a9208d05dd a9818d0ddd a9118d0edd"


def tune(handler, *, vector=0x0314, setup="", main="60", play=PLAY, more="", **header):
    """An RSID whose init points `vector` at `handler` ($1040), runs `setup`, then `main`, with
    `play` at $1080 and `more` at $10C0."""
    low, high = vector & 255, vector >> 8
    install = f"78 a9408d{low:02x}{high:02x} a9108d{low+1:02x}{high:02x} {setup} 58 {main}"
    parts = (bytes.fromhex(x) for x in (install, handler, play, more))
    image = b"".join(p.ljust(64, b"\xea") for p in parts)
    return load_bytes(sid(image=image, kind="RSID", play=0, embed_load=True, **header))


@pytest.mark.parametrize("ack", ["ad0ddc", "0e19d0", ""])
def test_a_called_subroutine_is_the_player(ack):
    got = player.find(tune(f"208010 {ack} {EXIT}"), count=20)
    assert got and (got.kind, got.entry, got.handlers) == ("subroutine", 0x1080, (0x1040,))
    assert (got.calls, got.reads) == (20, ())
    assert got.writes[:2] == (((0xD400, 1),), ((0xD400, 2),))
    assert got.image[0x1100] == 0 and got.image[0x0314:0x0316] == b"\x40\x10"


@pytest.mark.parametrize(
    "vector, handler, setup, reads",
    [
        (0x0314, f"ee0011 ad0011 8d00d4 ad0ddc {EXIT}", "", (0xDC0D,)),
        (0xFFFE, "48 ee0011 ad0011 8d00d4 ad0ddc 68 40", "a9358501", (0xDC0D,)),
        (0x0318, "48 ee0011 ad0011 8d00d4 ad0ddd 68 40", TIMER, (0xDD0D,)),
        (0x0314, f"208010 20c010 {EXIT}", "", ()),
    ],
    ids=["kernal", "vector", "nmi", "two subroutines"],
)
def test_a_handler_is_the_player(vector, handler, setup, reads):
    img = tune(handler, vector=vector, setup=setup, more="a90f 8d18d4 60")
    got = player.find(img, count=20)
    assert (got.kind, got.entry, got.handlers) == ("handler", player.STUB, (0x1040,))
    assert set(reads) <= set(got.reads)


def test_the_period_is_the_timers():
    got = player.find(tune(f"208010 ad0ddc {EXIT}"), count=20)
    assert got.period == pytest.approx(16422, abs=50)


@pytest.mark.parametrize("register", ["1bd4", "12d0", "04dc"])
def test_a_device_read_is_an_input(register):
    """What the SID, the raster and a timer read goes to the SID: the player is given it."""
    play = f"ad{register} 8d00d4 60"
    got = player.find(tune(f"208010 ad0ddc {EXIT}", play=play), count=20)
    assert got.kind == "subroutine"
    assert got.reads == (int.from_bytes(bytes.fromhex(register), "little"),)


def test_a_flag_a_handler_tests_is_the_machines():
    """A handler that plays only where the CIA says timer A raised its interrupt."""
    img = tune(f"ad0ddc 2901 f003 208010 {EXIT}")
    assert player.find(img, count=20).kind in ("subroutine", "handler")


def test_a_handler_that_runs_itself_again_is_called_once():
    img = tune(f"ce0111 1003 4c4b10 4c4010 ee0011 ad0011 8d00d4 a9038d0111 ad0ddc {EXIT}")
    got = player.find(img, count=20)
    assert (got.kind, got.calls) == ("handler", 20)


def test_a_load_is_of_the_interrupt_that_makes_it():
    """A handler that lets the pending interrupt in again before it acknowledges it: the outer
    one's load of the flags comes after the whole of the inner one."""
    once = "ad0111 d008 ee0111 58 ea 4c5b10 a900 8d0111"
    img = tune(f"ee0011 ad0011 8d00d4 {once} ad0ddc {EXIT}")
    got = player.find(img, count=20)
    assert (got.kind, got.reads) == ("handler", (0xDC0D,))


#: Run (op) for A * 256 * 256 turns, X and Y zero.
SPIN = "{} ca d0fa 88 d0f7 38 e901 d0f2"


def test_a_load_after_later_calls_began_is_of_its_own_call(monkeypatch):
    """One interrupt lets the next ones in for longer than the machine runs at a time, then
    loads the raster."""
    monkeypatch.setattr(player, "CHUNK", 1)
    more = f"58 a901 a200 a000 {SPIN.format('ee2011')} 78 ad12d0 60"
    img = tune(f"ee0011 ad0011 8d00d4 ae0ddc c90a d003 20c010 {EXIT}", more=more)
    got = player.find(img, count=60)
    assert (got.kind, got.calls, got.reads) == ("handler", 60, (0xD012, 0xDC0D))


def test_each_interrupt_enters_the_handler_its_vector_holds():
    """Two handlers that install each other, of which one alone writes the SID."""
    first = f"ee0011 ad0011 8d00d4 a9c0 8d1403 ad0ddc {EXIT}"
    second = f"ee0011 ee0011 a940 8d1403 ad0ddc {EXIT}"
    got = player.find(tune(first, more=second), count=20)
    assert (got.kind, got.handlers) == ("handler", (0x1040, 0x10C0))


def test_setup_by_the_foreground_is_not_playing():
    """The main program silences the SID after the first interrupts, then leaves it alone."""
    main = "a200 a000 88 d0fd ca d0f8 a900 8d18d4 4c1b10"
    got = player.find(tune(f"208010 ad0ddc {EXIT}", main=main), count=20)
    assert got.kind == "subroutine" and (0xD418, 0) in got.sid


def test_a_jammed_tune_has_none():
    assert player.find(tune(f"208010 ad0ddc {EXIT}", main="a90f 8d18d4 02")).kind == "jammed"


def test_ram_under_the_devices_is_read():
    play = "ae0011 e8 8e0011 78 a934 8501 bd00d0 a037 8401 8d00d4 60"
    got = player.find(tune(f"208010 ad0ddc {EXIT}", play=play), count=20)
    assert got.kind == "subroutine"


def test_a_second_sid_is_compared():
    play = "ae0011 e8 8e0011 8e00d4 8e20d4 60"
    img = tune(f"208010 ad0ddc {EXIT}", play=play, version=3, second_sid=0x42)
    assert player.find(img, count=20).kind == "subroutine"


def test_a_tune_that_starts_late_is_taken_from_its_install():
    """Init waits some frames in its own code: interrupts before the install are not calls."""
    img = tune(f"208010 ad0ddc {EXIT}", setup="a203 ad12d0 d0fb cd12d0 f0fb ca d0f3")
    assert player.find(img, count=20).kind == "subroutine"


def test_no_player_is_claimed():
    """Each tune the handler alone does not play."""
    silent = tune(f"ad0ddc {EXIT}")
    assert player.find(silent, count=20).kind == "silent"
    foreground = tune(f"208010 ad0ddc {EXIT}", main="ee18d4 4c0b10")
    assert player.find(foreground, count=20).kind == "foreground"
    fed = tune(f"208010 ad0ddc {EXIT}", play="ad0011 8d00d4 60", main="ee0011 4c0b10")
    got = player.find(fed, count=20)
    assert (got.kind, got.entry, got.image) == ("differs", None, None) and got.first < 20
    assert not any(map(bool, (player.find(silent, count=20), got)))


def test_a_song_found_again_is_what_a_fresh_find_gives(monkeypatch):
    """The start of a song is run once for its counts of calls, and is another's for another
    file, song or set of SIDs."""
    booted, starts = [], player.interrupt.started

    def watched(sid_file, song, *args):
        booted.append(song)
        return starts(sid_file, song, *args)

    def fresh(*args):
        player._opening.cache_clear()  # pylint: disable=protected-access
        return player.find(*args)

    def same():
        return tune(f"208010 ad0ddc {EXIT}", songs=2)

    feeding = tune(f"208010 ad0ddc {EXIT}", play="ad0011 8d00d4 60", main="ee0011 4c0b10")
    asked = [(same(), 1, 20), (same(), 1, 70), (same(), 1, 20), (feeding, 1, 40), (same(), 2, 20)]
    want = [fresh(*args) for args in asked]
    assert [p.calls for p in want[:3]] == [20, 70, 20] and not want[3]
    player._opening.cache_clear()  # pylint: disable=protected-access
    monkeypatch.setattr(player.interrupt, "started", watched)
    assert [player.find(*args) for args in asked] == want
    assert booted == [1, 1, 2]
    second = same()
    second.header["models"] = [2]
    player.find(second, 2, 20)
    assert booted == [1, 1, 2, 2]


@pytest.fixture(name="attempts")
def _attempts(monkeypatch):
    """``(entries, frames run)`` of each attempt :func:`player.find` makes."""
    made, played = [], player._played  # pylint: disable=protected-access

    def watched(machine, entries, *args):
        begin = machine.cycle
        try:
            yield from played(machine, entries, *args)
        finally:
            frame = memmap.video(machine.ntsc).cycles_per_frame
            made.append((tuple(entries), (machine.cycle - begin) / frame))

    monkeypatch.setattr(player, "_played", watched)
    return made


def test_the_machine_is_not_run_past_a_difference(attempts):
    fed = tune(f"208010 ad0ddc {EXIT}", play="ad0011 8d00d4 60", main="ee0011 4c0b10")
    got = player.find(fed, count=600)
    assert got.kind == "differs" and got.first < got.calls < 600
    assert [entries for entries, _ in attempts] == [(0x1080,), (0x1040,)] * 2
    assert max(frames for _, frames in attempts) < 2 * player.CHUNK


def test_a_call_that_never_returns_is_compared_as_it_stands(attempts):
    """The handler that counts to 5 lets the next ones in and stays: no later load changes how
    it ends."""
    handler = f"ee0011 ad0011 8d00d4 ae0ddc c905 d004 58 4c4f10 {EXIT}"
    got = player.find(tune(handler), count=3000)
    assert got.kind == "differs" and got.first < 256 and got.calls < 512
    assert max(frames for _, frames in attempts) < 4 * player.CHUNK


def test_a_call_that_never_returns_may_agree():
    """Each handler plays, lets the next ones in and stays."""
    got = player.find(tune("208010 ad0ddc 58 4c4710"), count=100)
    assert (got.kind, got.calls) == ("subroutine", 100)


def test_a_call_that_never_returns_does_not_hold_up_the_next(attempts):
    """The first call agrees; what its handler does as it stays makes a later one differ."""
    got = player.find(tune("208010 ad0ddc 58 ee0011 4c4710"), count=3000)
    assert got.kind == "differs"
    assert max(frames for _, frames in attempts) < 2 * player.CHUNK


def test_a_call_that_may_still_load_is_not_judged():
    """A call that lacks a load is as if it was not made while the load may yet come."""
    image = bytearray(0x10000)
    image[0x1000:0x1010] = bytes.fromhex("ee0011 ad0011 8d00d4 ad12d0 8d01d4 60")
    call, reads = player._alone(  # pylint: disable=protected-access
        image, (0, 0, 0, 0x24), 0x1000, {0xD400}
    )
    row, writes = (0x1009, 0xD012, 7), [(0xD400, 1), (0xD401, 7)]
    assert call([], False) is call([], False) is player.WAITING and not reads
    assert call([row], False) == writes and reads == {0xD012}
    assert call([]) is None


def test_a_source_that_stops_is_waited_for_at_its_own_pace(attempts):
    """A timer some forty times a frame that its handler stops after 200 calls."""
    timer = "a9008d04dd a9028d05dd a9818d0ddd a9118d0edd"
    handler = "48 ee0011 ad0011 8d00d4 ad0ddd c9c8 ea ad0011 c9c8 d005 a97f 8d0ddd 68 40"
    got = player.find(tune(handler, vector=0x0318, setup=timer), count=2000)
    assert got.calls < 200
    assert max(frames for _, frames in attempts) < 2 * player.WINDOW


def test_a_player_never_called_from_a_start_is_waited_for_at_its_own_pace():
    """The first call has as long to come as the calls take at their pace: a subroutine the
    machine never calls ends its attempt, at the time a quarter frame's pace gives."""
    machine, _ = player.interrupt.booted(tune(f"208010 ad0ddc {EXIT}"), 1, False)
    frame, begin, count = memmap.video(machine.ntsc).cycles_per_frame, machine.cycle, 400
    args = machine, [0x1FF0], count, set(machine.sids), False
    for pace, most in ((frame / 4, 0.25), (float("inf"), 1)):
        machine = args[0].clone()
        list(player._played(machine, *args[1:], pace))  # pylint: disable=protected-access
        want = player.WINDOW + player.PATIENCE * count * most
        assert want <= (machine.cycle - begin) / frame < want + 1


def test_the_pace_of_calls_is_the_mean_between_their_starts():
    """Per subroutine, or per source of interrupts, of those the window shows; one call alone
    has none."""
    history = {"cycle": np.arange(0, 1000, 10)}

    def call(start, entry=None, nmi=None):
        kind = "irq" if entry is None else "jsr"
        trigger = None if nmi is None else {"nmi": nmi}
        return SimpleNamespace(start=start, entry=entry, kind=kind, trigger=trigger)

    calls = [call(0, 0x1080), call(4, nmi=1), call(10, 0x1080), call(26, 0x1080)]
    calls += [call(30, nmi=0), call(34, nmi=1), call(40, 0x2000)]
    paces = [(True, None), (False, None), (True, 0x1080), (True, 0x2000)]
    got = [player._pace(history, calls, *p) for p in paces]  # pylint: disable=protected-access
    assert got == [300, np.inf, 130, np.inf]


def test_a_player_is_compared_in_one_attempt(attempts):
    got = player.find(tune(f"208010 ad0ddc {EXIT}"), count=300)
    assert (got.kind, got.calls, len(attempts)) == ("subroutine", 300, 1)


@pytest.mark.parametrize("turns, kind", [("08", "foreground"), ("0c", "differs")])
def test_the_foreground_counts_where_it_is_heard_by_the_difference(turns, kind):
    """The main program feeds play from the start and writes the SID after `turns`."""
    main = f"a9{turns} a200 a000 {SPIN.format('ee0011')} 8d18d4 4c2010"
    img = tune(f"208010 ad0ddc {EXIT}", play="ad0011 8d00d4 60", main=main)
    got = player.find(img, count=600)
    assert got.kind == kind and got.first < 20 < got.calls < 600


@pytest.mark.parametrize("turns", ["09", "00"])
def test_a_silent_tune_that_differs_may_sound_later(turns):
    """Play sounds once it has counted to 5, which the main program holds back from the third
    second on, for `turns` or for good: called alone it sounds where the machine is silent."""
    hold = f"a9{turns} {SPIN.format('4e0111')} 4c3010"
    main = f"a903 a200 a000 {SPIN.format('ee2011')} {hold}"
    play = "ee0111 ad0111 c905 9003 8d00d4 60"
    got = player.find(tune(f"208010 ad0ddc {EXIT}", play=play, main=main))
    assert got.kind == "differs" and got.first < 10 < got.calls < player.CALLS


def test_an_irq_and_an_nmi_are_two_sources():
    nmi = f"a9c08d1803 a9108d1903 {TIMER}"
    img = tune(f"208010 ad0ddc {EXIT}", setup=nmi, more="48 a90f 8d18d4 ad0ddd 68 40")
    got = player.find(img, count=20)
    assert (got.kind, got.handlers) == ("sources", ())


def test_interrupts_are_followed_as_their_events_arrive():
    """An NMI inside an IRQ, its events read in two parts."""
    events = [(10, "irq_entry"), (20, "nmi_entry")]
    machine = SimpleNamespace(events=events, clear_events=lambda: setattr(machine, "events", []))
    running = player._Frames(machine)  # pylint: disable=protected-access
    assert running([5, 10, 25]).tolist() == [0, 1, 2]
    machine.events = [(30, "rti"), (40, "rti"), (45, "rti"), (50, "irq_entry")]
    assert running([5, 25, 30, 42, 50]).tolist() == [0, 2, 1, 0, 3]
    ends = [running.over([0, 1, 2, 3], cycle).tolist() for cycle in (29, 30, 60)]
    assert ends == [[False] * 4, [False, False, True, False], [False, True, True, False]]


#: The HVSC tunes ``fixtures.toml`` pins: kind, entry and a handler.
HVSC = {
    "wonderland-xiii-tune-1": ("subroutine", 0x0C03, 0x0A86),
    "galdrumway": ("subroutine", 0xC186, 0xC041),
    "jump-jet": ("subroutine", 0x9051, None),
    "nemesis": ("subroutine", 0x1AB5, 0x5526),
    "voyager": ("subroutine", 0xC003, 0x8F31),
    "mozart-ii": ("handler", player.STUB, 0xC738),
    "skull-island": ("handler", player.STUB, 0xC185),
    "break-the-chain": ("handler", player.STUB, 0x1050),
    "amiga-works-ii-part-3": ("handler", player.STUB, 0xC179),
    "harcon": ("handler", player.STUB, 0x4E1E),
    "get-up": ("handler", player.STUB, 0x1F34),
    "miniseq-loop-song": ("jammed", None, None),
    "3-oversample": ("foreground", None, None),
    "burger-chase": ("foreground", None, None),
    "lickpipe-tune-3": ("sources", None, None),
    "digital-acid": ("handler", player.STUB, 0x11FE),
    "mrg-01": ("differs", None, 0xC84C),
}


@pytest.mark.skipif(not roms.roms_available(), reason="no real C64 ROMs")
@pytest.mark.local_hvsc
@pytest.mark.parametrize("name", HVSC)
def test_hvsc(name, fixture_cache):
    kind, entry, handler = HVSC[name]
    got = player.find(load_bytes(fixture_cache(name).read_bytes()))
    assert (got.kind, got.entry) == (kind, entry)
    assert handler is None or handler in got.handlers
    if kind == "differs":
        assert got.first < got.calls < player.CALLS
    else:
        assert got.calls == (player.CALLS if got else 0)
