"""What a run without certified play keeps for later queries and a saved snapshot: a
program's run, and a ``.sid``'s interrupt-driven playback."""

from dataclasses import dataclass, fields
from typing import Any

__all__ = ["InterruptRun", "InterruptSong", "ProgramRun", "observed_scope", "typed"]


def observed_scope(frames):
    """The scope of facts observed over ``frames`` frames."""
    return f"observed {frames} frames"


@dataclass
class ProgramRun:  # pylint: disable=too-many-instance-attributes
    """A program's observed run: its facts, the frames it ran, each byte's last writer and
    the image it started from; the end listing's rows, each stage's rows, the raster and
    instruction history evidence and the access log's columns where the run kept them."""

    observed: Any
    frames: int
    writers: Any
    initial: Any = None
    rows: Any = ()
    stage_rows: Any = ()
    raster: Any = None
    history: Any = None
    transfer_file: Any = None
    transfers: Any = None

    @property
    def scope(self):
        return observed_scope(self.frames)


@dataclass
class InterruptSong:
    """One song's interrupt playback: its startup facts, handler entry counts, SID write
    sites and the cycles it ran."""

    startup: Any
    handlers: Any
    sites: Any
    cycles: int


@dataclass
class InterruptRun:
    """Interrupt-driven playback of a ``.sid``'s songs: the facts joined, each song's
    :class:`InterruptSong` and the frames observed."""

    observed: Any
    interrupts: dict
    scope: str


@dataclass
class InterruptFetches:
    """What interrupt-driven playback of a ``.sid``'s songs ran: the opcodes ``fetches`` at each
    PC, and each song's ``cycles`` and ``calls`` of its play source."""

    fetches: dict
    cycles: dict
    calls: dict


def typed(data):
    """``data`` as its record, a snapshot saved as a plain namespace read into one."""
    if isinstance(data, (ProgramRun, InterruptRun)) or hasattr(data, "got"):
        return data
    kept = vars(data)
    if "interrupts" in kept:
        songs = {s: InterruptSong(**vars(i)) for s, i in kept["interrupts"].items()}
        return InterruptRun(kept["observed"], songs, kept["scope"])
    return ProgramRun(**{f.name: kept[f.name] for f in fields(ProgramRun) if f.name in kept})
