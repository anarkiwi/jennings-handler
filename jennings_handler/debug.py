"""``jennings-handler debug``: a scripted or interactive debugger session
(:class:`~jennings_handler.session.Session`) over any input the app loads."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import dejennings
from vagrant_moses import smc, binmon
from vice_driver.screen import hex_grid

from . import drives, inputs, live, inspection, buslog, debug_replay
from .expr import ExprError
from .load import load, load_run
from .drivecpu import cpu_name, tag
from .media import CRT, TAP
from .expansion import TAPE_KEYS
from .session import KINDS, LOOPBACK, PORT, VIEWS, Session, SessionError, known_old, names

__all__ = ["COMMANDS", "Debugger", "file_option", "image_options", "main"]

#: Frames a run, step over, step out or run-to may take by default.
FRAMES = 100
_FLAGS = "NV-BDIZC"


class CommandError(ValueError):
    """A command that cannot be parsed or carried out."""


def _addr(text):
    try:
        v = int(text.lower().lstrip("$").removeprefix("0x"), 16)
    except ValueError as e:
        raise CommandError("bad address %r" % text) from e
    if not 0 <= v <= 0xFFFF:
        raise CommandError("address out of range: %r" % text)
    return v


def _count(text):
    try:
        v = int(text, 0)
    except ValueError as e:
        raise CommandError("bad count %r" % text) from e
    if v < 1:
        raise CommandError("a count must be at least 1: %r" % text)
    return v


def _positive(text):
    try:
        return _count(text)
    except CommandError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _split_if(words):
    if "if" in words:
        k = words.index("if")
        return words[:k], " ".join(words[k + 1 :])
    return words, None


def _hex(v, width=2):
    return "--" if v is None else "%0*X" % (width, v)


def _flags(p):
    return "".join(f if p >> (7 - k) & 1 else "." for k, f in enumerate(_FLAGS))


def unit_of(text):
    """The CPU ``text`` names: None for ``c64``, else a drive unit number."""
    if text.lower() == "c64":
        return None
    try:
        return int(text, 10)
    except ValueError as e:
        raise CommandError("cpu c64|UNIT: not a CPU %r" % text) from e


def _name(entry):
    if entry is None:
        return "(start)"
    named = names(entry)
    return "$%04X" % entry + (" %s" % named if named else "")


class Debugger:
    """Commands (:data:`COMMANDS`) on a :class:`Session`, each printing to ``out``."""

    def __init__(self, session, frames=FRAMES, out=None):
        self.s, self.out = session, out or sys.stdout
        self.frame = session.interval
        self.limit = frames * self.frame
        self.notes = live.Notes(session)
        self.window = 0

    def target(self, text):
        """Address and optional mapping guard of a numeric address or symbol."""
        key = self.notes.lookup(text.removeprefix("@"))
        if key is not None:
            return key[2], key[1]
        return _addr(text), None

    def addr(self, text):
        return self.target(text)[0]

    def say(self, text=""):
        print(text, file=self.out)

    def cycles(self, text):
        """Cycles of ``N`` or ``Nf`` (frames)."""
        if text.lower().endswith("f"):
            return _count(text[:-1]) * self.frame
        return _count(text)

    def run(self, line):
        """Carry out one command line; raise :class:`CommandError` on a bad one."""
        words = line.split()
        if not words:
            return
        cmd, args = words[0].lower(), words[1:]
        fn = COMMANDS.get(ALIASES.get(cmd, cmd))
        if fn is None:
            raise CommandError("unknown command %r (try help)" % cmd)
        try:
            fn(self, args)
        except (SessionError, ExprError, OSError, UnicodeError) as e:
            raise CommandError(str(e)) from e

    def prompt(self):
        """The interactive prompt, naming the current CPU."""
        return "(jh %s) " % ("c64" if self.s.cpu is None else self.s.cpu)

    def where(self, stop=None):
        """The stop, the instruction at the current CPU's pc and its registers."""
        if stop is not None:
            bank = "" if stop.bank is None else " (bank %d)" % stop.bank
            self.say(("%s %s" % (stop.reason, stop.detail)).rstrip() + bank)
        for line in live.listing(
            self.notes, self.s.pc, self.window or 1, live=bool(self.window), mark=bool(self.window)
        ):
            self.say(line)
        r, (f, ln, lc) = self.s.regs(), self.s.beam()
        if self.s.cpu is not None:
            self.say(
                "  drive %d A=%02X X=%02X Y=%02X SP=%02X P=%s  cycle %d"
                % (self.s.cpu, r["a"], r["x"], r["y"], r["sp"], _flags(r["p"]), r["cycle"])
            )
            return
        self.say(
            "  A=%02X X=%02X Y=%02X SP=%02X P=%s $00=%02X $01=%02X  cycle %d  beam %d:%d:%d"
            % (
                r["a"],
                r["x"],
                r["y"],
                r["sp"],
                _flags(r["p"]),
                r["port_dir"],
                r["port"],
                r["cycle"],
                f,
                ln,
                lc,
            )
        )


def _spec(args, usage):
    """The one word and the condition of ``WORD [if EXPR]``."""
    words, cond = _split_if(args)
    if len(words) != 1:
        raise CommandError(usage)
    return words[0], cond


def _break(d, args):
    at, cond = _spec(args, "break ADDR [if EXPR]")
    addr, mapping = d.target(at)
    d.s.break_at(addr, d.notes.expand(cond), mapping=mapping)


def _delete(d, args):
    d.s.delete(d.addr(args[0]) if args else None)


def _watch(d, args):
    words, cond = _split_if(args)
    usage = "watch LO[-HI] [%s] [if EXPR]" % "|".join(KINDS)
    if not 1 <= len(words) <= 2 or (len(words) == 2 and words[1].lower() not in KINDS):
        raise CommandError(usage)
    lo, _, hi = words[0].partition("-")
    d.s.watch(
        d.addr(lo),
        d.addr(hi) if hi else None,
        d.notes.expand(cond),
        words[1].lower() if len(words) == 2 else "w",
    )


def _unwatch(d, args):
    del args
    d.s.unwatch()


def _breaks(d, args):
    del args
    for b in d.s.breaks.values():
        scope = " [%s]" % b.mapping if b.mapping else ""
        d.say(
            "break %s$%04X" % (tag(b.unit), b.pc)
            + scope
            + (" if %s" % b.cond.text if b.cond else "")
        )
    for w in d.s.watches:
        span = "$%04X" % w.lo + ("-$%04X" % w.hi if w.hi != w.lo else "")
        cond = " if %s" % w.cond.text if w.cond else ""
        d.say("watch %s%s %s%s" % (tag(w.unit), span, w.kind, cond))


def _cpu(d, args):
    if len(args) > 1:
        raise CommandError("cpu [c64|UNIT]")
    if args:
        d.s.select(unit_of(args[0]))
    units = " ".join("%d" % u for u in sorted(d.s.units)) or "none"
    d.say("cpu %s (drives: %s)" % (cpu_name(d.s.cpu), units))
    d.where()


def _limit(d, args):
    return d.cycles(args[0]) if args else d.limit


def _cont(d, args):
    d.where(d.s.cont(_limit(d, args)))


def _step(d, args):
    d.where(d.s.step(_count(args[0]) if args else 1))


def _next(d, args):
    d.where(d.s.next(_count(args[0]) if args else 1, d.limit))


def _finish(d, args):
    del args
    d.where(d.s.finish(d.limit))


def _until(d, args):
    if len(args) != 1:
        raise CommandError("until ADDR")
    addr, mapping = d.target(args[0])
    d.where(d.s.run_to(addr, d.limit, mapping=mapping))


def _back(d, args):
    d.where(d.s.back(_count(args[0]) if args else 1))


def _seek(d, args):
    if len(args) != 1:
        raise CommandError("seek CYCLE")
    try:
        cycle = int(args[0], 0)
    except ValueError as e:
        raise CommandError("bad cycle %r" % args[0]) from e
    d.where(d.s.seek(cycle))


def _regs(d, args):
    del args
    d.where()


def _mem(d, args):
    if not args:
        raise CommandError("mem ADDR [N] [%s]" % "|".join(VIEWS))
    view = args[-1].lower() if args[-1].lower() in VIEWS else "cpu"
    rest = [a for a in args[1:] if a.lower() not in VIEWS]
    at, n = d.addr(args[0]), _count(rest[0]) if rest else 16
    got, labels = d.s.mem(at, n, view), d.notes if view == "cpu" else d.s.labels() or {}
    head = view if d.s.cpu is None else "%d:%s" % (d.s.cpu, view)
    for k in range(0, n, 16):
        a = (at + k) & 0xFFFF
        label = labels.get(a)
        name = "  %s" % label if label else ""
        d.say("%s %04X  %s%s" % (head, a, " ".join(map(_hex, got[k : k + 16])), name))


def _dis(d, args):
    at = d.addr(args[0]) if args else d.s.pc
    n = _count(args[1]) if len(args) > 1 else 8
    for line in live.listing(d.notes, at, n):
        d.say(line)


def _live(d, args):
    if len(args) > 1:
        raise CommandError("live [N|off]")
    if args == ["off"]:
        d.window = 0
        return
    d.window = _count(args[0]) if args else 8
    d.where()


def _label(d, args):
    if len(args) not in (1, 2):
        raise CommandError("label ADDR [NAME]")
    d.notes.label(d.addr(args[0]), args[1] if len(args) == 2 else "")


def _comment(d, args):
    if not args:
        raise CommandError("comment ADDR [TEXT]")
    d.notes.comment(d.addr(args[0]), " ".join(args[1:]))


def _region(d, args):
    if not args:
        for span in sorted(d.notes.extents(), key=lambda e: e.start):
            d.say("$%04X-$%04X %s %s" % (span.start, span.end - 1, span.kind, span.name or ""))
        return
    lo, _, hi = args[0].partition("-")
    if len(args) not in (2, 3) or not hi or args[1] not in live.KINDS:
        raise CommandError("region LO-HI %s [NAME]" % "|".join(live.KINDS))
    d.notes.region(d.addr(lo), d.addr(hi), *args[1:])


def _unregion(d, args):
    if len(args) != 1:
        raise CommandError("unregion ADDR")
    d.notes.unregion(d.addr(args[0]))


def _symbols(d, args):
    if args:
        d.notes.read(" ".join(args))
        return
    for name, at in sorted(d.notes.visible()):
        d.say("%s = $%04X" % (name, at))


def _export(d, args):
    if (
        len(args) not in (1, 2)
        or len(args) == 2
        and args[1] not in ("vice", "acme", "kickass", "extents")
    ):
        raise CommandError("export FILE [vice|acme|kickass|extents]")
    d.notes.export(args[0], args[1] if len(args) == 2 else "vice")


def _save(d, args):
    if not args:
        raise CommandError("save FILE")
    d.notes.save(" ".join(args))


def _load(d, args):
    if not args:
        raise CommandError("load FILE")
    d.notes.load(" ".join(args))


def _who(d, args):
    if len(args) != 1:
        raise CommandError("who ADDR")
    got = d.s.who(d.addr(args[0]))
    if d.s.cpu is not None:
        _drive_who(d, got)
        return
    w = got.writer
    if w is not None:
        d.say(
            "who $%04X: %s at $%04X (op $%02X), decoded on cycle %d"
            % (got.addr, w.kind, w.pc, w.op, w.cycle)
        )
    elif len(got.writes):
        d.say("who $%04X: no owner (I/O); the writes:" % got.addr)
    else:
        d.say("who $%04X: not written since the start" % got.addr)
    known = known_old(got.writes["target"])
    for row, target, k in zip(got.writes, got.target, known):
        was = "$%02X" % row["old"] if k else "--"
        d.say(
            "  cycle %d  $%04X  %s -> $%02X  %-6s %s"
            % (row["cycle"], row["pc"], was, row["value"], target, smc.WRITERS[row["kind"]])
        )
    if got.dropped:
        d.say("  (%d earlier writes)" % got.dropped)


def _drive_who(d, got):
    head = "who drive %d $%04X" % (got.unit, got.addr)
    if not got.writes:
        d.say("%s: not written since the start" % head)
        return
    last = got.writes[-1]
    d.say("%s: $%04X, on drive cycle %d" % (head, last.pc, last.cycle))
    for hit in got.writes:
        dummy = " (dummy)" if hit.dummy else ""
        d.say(
            "  cycle %d  $%04X  $%02X -> $%02X  %s%s"
            % (hit.cycle, hit.pc, hit.old, hit.value, hit.chip, dummy)
        )
    if got.dropped:
        d.say("  (%d earlier writes)" % got.dropped)


def _profile(d, args):
    p = d.s.profile(_limit(d, args[:1]) if args else d.frame)
    d.say("profile %d cycles" % p.cycles)
    for entry, (cyc, calls) in sorted(p.routines.items(), key=lambda kv: -kv[1][0]):
        d.say(
            "  %-22s %10d  %5.1f%%  %d calls" % (_name(entry), cyc, 100.0 * cyc / p.cycles, calls)
        )
    d.say("lines (the routine with the most cycles on each)")
    run, prev = [], None
    for line, row in p.lines.items():
        top = max(row.items(), key=lambda kv: (kv[1], -1 if kv[0] is None else kv[0]))[0]
        if run and prev == top and line == run[-1][1] + 1:
            run[-1][1] = line
            run[-1][2] += sum(row.values())
        else:
            run.append([line, line, sum(row.values()), top])
        prev = top
    for lo, hi, cyc, top in run:
        d.say("  %03d-%03d  %-22s %10d" % (lo, hi, _name(top), cyc))


def _print(d, args):
    if not args:
        raise CommandError("print EXPR")
    v = d.s.evaluate(d.notes.expand(" ".join(args)))
    d.say("%d $%X" % (v, v & 0xFFFFFFFF))


def _beam(d, args):
    del args
    d.say("frame %d line %d cycle %d" % d.s.beam())


def _cart(d, args):
    del args
    state = d.s.cart_state()
    d.say("cart " + " ".join("%s=%s" % kv for kv in state.items()))


def _freeze(d, args):
    del args
    d.s.freeze()
    d.say("freeze pressed")
    _cart(d, ())


def _screen(d, args):
    snap = binmon.screen(d.s.m)
    if not args:
        d.say(snap.text())
    elif args == ["hex"]:
        d.say("\n".join(hex_grid(snap)))
    elif args == ["info"]:
        d.say(
            f"mode {snap.vic_mode} bank {snap.vic_bank} screen ${snap.screen_addr:04X} "
            f"charset ${snap.charset_addr:04X} bitmap ${snap.bitmap_addr:04X}"
        )
    else:
        raise CommandError("screen [hex|info]")


def _wait(d, args):
    if not args:
        raise CommandError("wait EXPR or wait screen TEXT")
    if args[0] == "screen":
        text = " ".join(args[1:])
        if not text:
            raise CommandError("wait screen TEXT")
        end = d.s.cycle + d.limit
        while not binmon.screen(d.s.m).contains(text):
            if d.s.cycle >= end:
                raise CommandError("screen text not found")
            stop = d.s.cont(min(d.frame, end - d.s.cycle))
            if stop.reason != "limit":
                raise CommandError(f"interrupted by {stop.reason}")
        d.where()
    else:
        stop = d.s.wait_condition(d.notes.expand(" ".join(args)), d.limit)
        d.where(stop)
        if stop.reason != "done":
            raise CommandError(f"condition not reached ({stop.reason})")


def _bus(d, args):
    if len(args) != 2:
        raise CommandError("bus FILE FRAMES")
    try:
        buslog.capture(d.s, args[0], _count(args[1]))
    except (RuntimeError, ValueError) as exc:
        raise CommandError(str(exc)) from exc


def _reu(d, args):
    try:
        inspection.reu_command(d, args)
    except (ValueError, RuntimeError) as exc:
        raise CommandError(str(exc)) from exc


def _tape(d, args):
    if len(args) == 2 and args[0].lower() == "seek":
        try:
            pulse = int(args[1], 10)
        except ValueError as e:
            raise CommandError("bad tape pulse %r" % args[1]) from e
        d.s.tape_seek(pulse)
    elif len(args) > 1:
        raise CommandError("tape [%s] or tape seek PULSE" % "|".join(TAPE_KEYS))
    elif args:
        d.s.tape_key(args[0].lower())
    t = d.s.tape_state()
    d.say(
        "tape %s at pulse %d of %d, motor %s"
        % (t["button"], t["position"], t["length"], "on" if t["motor"] else "off")
    )


def _serve(d, args):
    if len(args) > 1:
        raise CommandError("serve [PORT]")
    port = PORT
    if args:
        try:
            port = int(args[0], 10)
        except ValueError as e:
            raise CommandError("bad port %r" % args[0]) from e
        if not 0 <= port <= 0xFFFF:
            raise CommandError("port out of range: %r" % args[0])

    def ready(address):
        d.say("serving on %s:%d until QUIT (VICE binary monitor)" % address)
        d.out.flush()

    d.s.serve(LOOPBACK, port, ready=ready)
    d.say("served: the reverse history starts here")
    d.where()


def _checkpoint(d, args):
    if not args:
        raise CommandError("checkpoint FILE")
    stop = debug_replay.save(d.s, " ".join(args))
    d.say(f"saved cycle {stop['cycle']} digest {stop['digest']}")


def _help(d, args):
    del args
    for name, text in HELP.items():
        d.say("  %-34s %s" % (name, text))


COMMANDS = {
    "cpu": _cpu,
    "checkpoint": _checkpoint,
    "reu": _reu,
    "bus": _bus,
    "screen": _screen,
    "wait": _wait,
    "break": _break,
    "delete": _delete,
    "watch": _watch,
    "unwatch": _unwatch,
    "breaks": _breaks,
    "run": _cont,
    "step": _step,
    "next": _next,
    "finish": _finish,
    "until": _until,
    "back": _back,
    "seek": _seek,
    "regs": _regs,
    "mem": _mem,
    "dis": _dis,
    "live": _live,
    "label": _label,
    "comment": _comment,
    "region": _region,
    "unregion": _unregion,
    "symbols": _symbols,
    "export": _export,
    "save": _save,
    "load": _load,
    "who": _who,
    "profile": _profile,
    "print": _print,
    "beam": _beam,
    "cart": _cart,
    "freeze": _freeze,
    "tape": _tape,
    "serve": _serve,
    "help": _help,
}
ALIASES = {
    "b": "break",
    "w": "watch",
    "c": "run",
    "continue": "run",
    "s": "step",
    "n": "next",
    "out": "finish",
    "to": "until",
    "r": "regs",
    "m": "mem",
    "d": "dis",
    "p": "print",
}
HELP = {
    "screen [hex|info]": "VIC text, codes or active memory bases",
    "wait EXPR | wait screen TEXT": "run until a condition or screen text",
    "bus FILE FRAMES": "save bus writes from a fork as revice RBT1",
    "reu [mem|dis BANK LO HI|save PATH|dma N]": "inspect or save expansion RAM",
    "cpu [c64|UNIT]": "the CPU the other commands act on: the C64's or drive UNIT's",
    "break ADDR [if EXPR]": "stop before executing ADDR when EXPR holds",
    "delete [ADDR]": "remove a breakpoint (all without ADDR)",
    "watch LO[-HI] [r|w|rw] [if EXPR]": (
        "stop after a read, write (default) or either of LO..HI (value, old, addr, wpc)"
    ),
    "unwatch": "remove every watchpoint",
    "breaks": "list every CPU's breakpoints and watchpoints",
    "run [N|Nf]": "run until any CPU's stop, N cycles or N frames at most",
    "step [N]": "execute N instructions",
    "next [N]": "step over JSR",
    "finish": "step out of the current routine",
    "until ADDR": "run to ADDR",
    "back [N]": "undo N instructions",
    "seek CYCLE": "go to the first instruction at or after CYCLE",
    "regs": "registers, $00/$01, cycle and beam",
    "mem ADDR [N] [VIEW]": "N bytes in VIEW: cpu (default), ram, rom or io",
    "dis [ADDR] [N]": "disassemble N instructions (default at pc)",
    "live [N|off]": "at each stop show N recent instructions and N from pc (default 8)",
    "label ADDR [NAME]": "name ADDR in this mapping, or remove its labels",
    "comment ADDR [TEXT]": "annotate ADDR in this mapping, or clear its comment",
    "region [LO-HI TYPE [NAME]]": "list visible regions or mark %s" % "|".join(live.KINDS),
    "unregion ADDR": "remove the region containing ADDR, keeping its label",
    "symbols [FILE]": "list visible labels or import ACME, VICE, Kick Assembler or ld65 labels",
    "export FILE [vice|acme|kickass|extents]": "write labels or typed extents (default vice)",
    "checkpoint FILE": "write native state (.jhs) or verified replay (.json)",
    "save FILE": "write labels, regions and comments to JSON",
    "load FILE": "replace labels, regions and comments from JSON",
    "who ADDR": "the last writer of ADDR and its latest writes",
    "profile [N|Nf]": "run N cycles or frames: cycles per routine and raster line",
    "print EXPR": (
        "evaluate EXPR (a x y sp p pc cycle frame line lc port bank, cpu() ram() rom() io())"
    ),
    "beam": "frame, line and line cycle",
    "cart": "the cartridge's state: bank, mode, EXROM/GAME, enabled, RAM, NMI",
    "freeze": "press the cartridge's freeze button",
    "tape [play|stop|rewind]": "the datasette's button, position and motor; press a key",
    "tape seek PULSE": "position the tape without changing the keys",
    "serve [PORT]": "serve the machine to a VICE binary-monitor client on 127.0.0.1 until it "
    "sends QUIT (history starts anew)",
    "help": "this list",
}


def commands(text):
    """The commands of a script: lines and ``;``-separated parts, ``#`` comments dropped."""
    out = []
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        out.extend(part.strip() for part in line.split(";") if part.strip())
    return out


def file_option(group):
    """``--file NAME``: the file picked from a container."""
    group.add_argument(
        "--file", metavar="NAME", help="the file in a disk, tape or archive (name or pattern)"
    )


def image_options(ap, what="any input the app loads"):
    """IMAGE (``what``) and the options that load it: ``--file``, ``--base``, ``--kind`` and
    ``--entry``."""
    ap.add_argument("image", metavar="IMAGE", help=what)
    file_option(ap)
    ap.add_argument("--base", metavar="ADDR", help="raw load address")
    ap.add_argument("--kind", choices=("prg", "vsf", "dump", "raw"))
    ap.add_argument("--entry", metavar="ADDR", help="enter here instead")


def console_options(ap):
    """The options :func:`console` reads: ``--frames``, ``--do``, ``--script``, ``--live``,
    ``--symbols`` and ``--annotations``."""
    ap.add_argument(
        "--frames",
        type=_positive,
        default=FRAMES,
        metavar="N",
        help="the most a run, next, finish or until runs (default %(default)s)",
    )
    ap.add_argument(
        "--do", action="append", default=[], metavar="CMDS", help="commands, ';'-separated"
    )
    ap.add_argument(
        "--symbols",
        "--labels",
        action="append",
        default=[],
        metavar="FILE",
        help="import ACME, VICE, Kick Assembler or ld65 labels (repeatable)",
    )
    ap.add_argument(
        "--annotations",
        metavar="FILE",
        help="load labels, regions and comments saved by the debugger",
    )
    ap.add_argument(
        "--live",
        nargs="?",
        const=8,
        default=0,
        type=_positive,
        metavar="N",
        help="show the last N and next N instructions at each stop (default 8)",
    )
    ap.add_argument("--script", metavar="FILE", help="a file of commands")


def parser(prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="A debugger session on a booted C64 (vagrant-moses) and its disk drives' "
        "CPUs: run, step into, over and out, breakpoints with conditions, read and write "
        "watchpoints, reverse steps, who wrote a byte, banked memory views and a profile. "
        "A .crt is attached and reset; a .tap is in the datasette of a C64 booted to READY. "
        "Remote: debug --connect HOST:PORT or debug --vice IMAGE. "
        "Commands: %s." % ", ".join(COMMANDS),
    )
    image_options(ap)
    ap.add_argument("--resume", help="resume a checkpoint from the same launch")
    ap.add_argument("--reu", type=Path, help="attach a raw REU image")
    ap.add_argument("--song", type=int, metavar="N", help="a .sid's song, from 1")
    ap.add_argument(
        "--stub",
        action="store_true",
        help="vagrant-moses' ROM-less KERNAL stub instead of the real ROMs: no boot",
    )
    ap.add_argument(
        "--interval", type=int, metavar="CYCLES", help="cycles between checkpoints (a frame)"
    )
    console_options(ap)
    inputs.options(ap)
    drives.options(ap)
    return ap


def session_image(args, *, replay=False):
    """Load the selected image and apply an explicit entry point."""
    base = None if args.base is None else _addr(args.base)
    if replay:
        img = load_run(args.image, base, args.kind, args.file)
    else:
        img = load(args.image, base, args.kind, args.file, tapes=False)
    if args.entry is not None:
        if img.kind in (CRT, TAP):
            raise CommandError("--entry: a cartridge runs from its reset, a tape from READY")
        img.entry(_addr(args.entry), "entry")
    return img


def open_session(args, img=None):
    """The :class:`Session` of parsed ``args``."""
    if img is None:
        img = session_image(args)
    session = Session.from_image(
        img,
        stub=args.stub,
        reu=args.reu.read_bytes() if getattr(args, "reu", None) else None,
        song=args.song,
        interval=args.interval,
        progress=sys.stderr.isatty(),
        inputs=args.inputs,
        drives=drives.chosen(img, args.drives, args.no_drive),
    )
    if getattr(args, "resume", None):
        debug_replay.resume(session, args.resume)
    return session


def console(session, args, prog="jennings-handler debug", notes=None):
    """Run the debugger's commands on ``session`` from ``args`` (:func:`console_options`), else
    from stdin; the exit status. ``notes`` (:func:`jennings_handler.live.ram_notes`) annotate it
    unless ``--annotations`` does. Raise :class:`CommandError`, :class:`SessionError` or
    ``OSError`` before the first command when an option cannot be carried out."""
    d = Debugger(session, args.frames)
    d.window = args.live
    if args.annotations:
        d.notes.load(args.annotations)
    elif notes is not None:
        d.notes.take(notes)
    for path in args.symbols:
        d.notes.read(path)
    script = [command for text in args.do for command in commands(text)]
    if args.script:
        script += commands(Path(args.script).read_text(encoding="utf-8"))
    if args.do or args.script:
        return _batch(d, script, prog)
    return _interactive(d, prog)


def main(argv=None, prog="jennings-handler debug"):
    """Open a session on an image and run :func:`console` on it."""
    args = parser(prog).parse_args(argv)
    try:
        return console(open_session(args), args, prog)
    except (dejennings.LoadError, SessionError, CommandError, OSError, UnicodeError) as e:
        print("%s: error: %s" % (prog, e), file=sys.stderr)
        return 1


def _batch(d, script, prog):
    for line in script:
        d.say("> %s" % line)
        try:
            d.run(line)
        except CommandError as e:
            print("%s: error: %s" % (prog, e), file=sys.stderr)
            return 1
    return 0


def _interactive(d, prog):
    tty = sys.stdin.isatty()
    d.where()
    while True:
        if tty:
            print(d.prompt(), end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            return 0
        if line.strip() in ("quit", "q", "exit"):
            return 0
        for part in commands(line):
            try:
                d.run(part)
            except CommandError as e:
                print("%s: error: %s" % (prog, e), file=sys.stderr)
