"""Disassembly and user annotations on a debugger session's selected CPU."""

import json
import re
from bisect import bisect_right
from dataclasses import asdict, replace
from operator import attrgetter
from pathlib import Path

import dejennings
import numpy as np
from deity_informant_analysis.flow.graph import LEN
from dejennings.decode import operand_text
from dejennings.space import space as address_space
from dejennings.debug_symbols import read_names
from dejennings.labels import symbol_names
from vagrant_moses.kernal import JUMP_TABLE
from vagrant_moses.memmap import RAM_VECTORS
from vagrant_moses.roms import BASIC_ROUTINES, KERNAL_ROUTINES

from .drives import UNITS
from .expansion import SessionError

KINDS = ("bytes", "words", "code", "rts", "vector")
_START = attrgetter("start")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_MAPPING = re.compile(r"ram|rom|port|io|cart:\d+")

RAM_NAMES = {
    addr + offset: name + suffix
    for name, addr in RAM_VECTORS.items()
    for offset, suffix in enumerate(("", "_HI"))
}
_SYSTEM = {
    **{(None, "ram", a): n for a, n in RAM_NAMES.items()},
    **{(None, "rom", a): f"BASIC_{n}" for a, n in BASIC_ROUTINES.items()},
    **{(None, "rom", a): f"KERNAL_{n}" for a, n in KERNAL_ROUTINES.items()},
    **{(None, "rom", a): n for n, a in JUMP_TABLE.items()},
}
_SYSTEM_KEYS = {name: key for key, name in _SYSTEM.items()}


class Notes:
    """Symbols and comments keyed by CPU, visible memory and address."""

    def __init__(self, session):
        self.session = session
        self.symbols = {}
        self.comments = {}
        self.regions = {}
        self._labels = None

    def key(self, addr):
        return self.session.cpu, self.session.mapping(addr), addr

    def label(self, addr, name):
        key = self.key(addr)
        self._labels = None
        if name:
            _valid(name)
            self.symbols[self.session.cpu, name] = key
        else:
            self.symbols = {k: v for k, v in self.symbols.items() if v != key}

    def comment(self, addr, text):
        key = self.key(addr)
        if text:
            self.comments[key] = text
        else:
            self.comments.pop(key, None)

    def region(self, lo, hi, kind, name=None):
        """Mark an inclusive range of the selected CPU in the current mapping."""
        if name:
            _valid(name)
        key = self.key(lo)
        if not self._mapped(lo, hi + 1, key[1]):
            raise SessionError("region crosses memory mappings")
        _add(self.regions, key, hi + 1, kind)
        if name:
            self.label(lo, name)

    def _mapped(self, start, end, mapping):
        if self.session.cpu is None:
            boundaries = (2, *range(4096, 65536, 4096))
        else:
            space = address_space(self.session.units[self.session.cpu])
            boundaries = (a for pair in (*space.rom, *space.volatile) for a in pair)
        return all(self.session.mapping(a) == mapping for a in boundaries if start < a < end)

    def at(self, key):
        spans = self.regions.get(key[:2], ())
        i = bisect_right(spans, key[2], key=_START)
        return spans[i - 1] if i and key[2] < spans[i - 1].end else None

    def unregion(self, addr):
        key = self.key(addr)
        span = self.at(key)
        if span is None:
            raise SessionError("no region at $%04X" % addr)
        self.regions[key[:2]].remove(span)

    def extents(self):
        """Visible typed regions as dejennings extents."""
        for (unit, mapping), spans in self.regions.items():
            if unit != self.session.cpu:
                continue
            for span in spans:
                key = self.key(span.start)
                if key[1] == mapping and self._mapped(span.start, span.end, mapping):
                    yield replace(span, name=self.name(key))

    def lookup(self, name):
        unit = self.session.cpu
        return self.symbols.get((unit, name)) or (_SYSTEM_KEYS.get(name) if unit is None else None)

    def expand(self, expr):
        """Resolve explicit @name references when a command is issued."""

        def address(match):
            name = match[0][1:]
            key = self.lookup(name)
            if key is None:
                raise SessionError("unknown symbol %r" % name)
            return hex(key[2])

        return re.sub(r"@[A-Za-z_][\w.]*", address, expr) if expr else expr

    def visible(self):
        for (unit, name), key in self.symbols.items():
            if unit == self.session.cpu and key == self.key(key[2]):
                yield name, key[2]

    def name(self, key):
        if self._labels is None:
            self._labels = {v: k[1] for k, v in self.symbols.items()}
        return self._labels.get(key)

    def display_name(self, key, *, routine=True):
        """Use ROM routine names for control transfers and visible memory."""
        label = self.name(key)
        if label or (key[1] == "rom" and not routine):
            return label
        name = _SYSTEM.get(key)
        return name if (None, name) not in self.symbols else None

    def get(self, addr, *, routine=True):
        return self.display_name(self.key(addr), routine=routine) or (
            self.session.labels() or {}
        ).get(addr)

    def read(self, path):
        try:
            symbols = read_names(Path(path))
        except ValueError as exc:
            raise SessionError(f"{path}: {exc}") from exc
        accepted = [(n, a) for n, a in symbols.items() if _NAME.fullmatch(n)]
        if not accepted:
            raise SessionError("%s: no usable labels" % path)
        for name, addr in accepted:
            self.label(addr, name)

    def export(self, path, fmt):
        if fmt == "extents":
            _write(path, [asdict(span) for span in self.extents()])
            return
        line = "al C:{addr:04X} .{name}\n" if fmt == "vice" else "{name} = ${addr:04x}\n"
        labels = sorted(self.visible())
        if fmt == "kickass":
            for name, _ in labels:
                if "." in name:
                    raise SessionError(f"Kick Assembler needs a flat label: {name}")
            line = ".label {name} = ${addr:04x}\n"
        text = "".join(line.format(addr=a, name=n) for n, a in labels)
        Path(path).write_text(text, encoding="latin-1")

    def save(self, path):
        rows = [[*key, name] for (_, name), key in self.symbols.items()]
        comments = [[*key, text] for key, text in self.comments.items()]
        regions = [
            [*key, e.start, e.end, e.kind] for key, spans in self.regions.items() for e in spans
        ]
        _write(path, {"schema": 1, "labels": rows, "comments": comments, "regions": regions})

    def take(self, notes):
        """Replace the annotations with a copy of those of ``notes``."""
        self.symbols, self.comments = dict(notes.symbols), dict(notes.comments)
        self.regions = {key: list(spans) for key, spans in notes.regions.items()}
        self._labels = None

    def load(self, path):
        """Replace annotations only after validating the entire file."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data["schema"] != 1:
                raise ValueError("unknown schema")
            symbols, comments = {}, {}
            for unit, mapping, addr, name in data["labels"]:
                key = _checked(unit, mapping, addr)
                _valid(name)
                symbols[unit, name] = key
            for unit, mapping, addr, text in data["comments"]:
                if not isinstance(text, str) or not text.isprintable():
                    raise ValueError("invalid comment")
                comments[_checked(unit, mapping, addr)] = text
            regions = {}
            for unit, mapping, start, end, kind in data.get("regions", ()):
                _add(regions, _checked(unit, mapping, start), end, kind)
        except (KeyError, TypeError, ValueError) as e:
            raise SessionError("%s: invalid annotations (%s)" % (path, e)) from e
        self.symbols, self.comments, self.regions = symbols, comments, regions
        self._labels = None


def ram_notes(labels, comments=None, regions=()):
    """:class:`Notes` of C64 RAM to :meth:`Notes.save`: ``{address: name}``, ``{address:
    text}`` and ``(start, end, kind)`` regions of :data:`KINDS`, ``end`` exclusive."""
    notes = Notes(None)
    for addr, name in labels.items():
        _valid(name)
        notes.symbols[None, name] = (None, "ram", addr)
    if len(notes.symbols) < len(labels):
        raise SessionError("two addresses share a label")
    for addr, text in (comments or {}).items():
        if not text.isprintable():
            raise SessionError("invalid comment at $%04X" % addr)
        notes.comments[None, "ram", addr] = text
    for start, end, kind in regions:
        _add(notes.regions, (None, "ram", start), end, kind)
    return notes


def ram_annotations(path):
    """Return primary RAM names, row notes and typed extents from a saved session."""
    notes = Notes(None)
    try:
        notes.load(path)
    except SessionError as exc:
        raise dejennings.LoadError(str(exc)) from exc
    ram = (None, "ram")
    labels = {name: key[2] for (_, name), key in notes.symbols.items() if key[:2] == ram}
    names = symbol_names(labels)
    comments = {k[2]: [text] for k, text in notes.comments.items() if k[:2] == ram}
    for name, addr in labels.items():
        if names.get(addr) != name:
            comments.setdefault(addr, []).append(name)
    for addr in comments:
        names.setdefault(addr, f"note_{addr:04X}")
    return names, comments, notes.regions.get(ram, ())


def _write(path, data):
    Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _add(regions, key, end, kind):
    start = key[2]
    stride = 1 if kind == "bytes" else 2
    if (
        kind not in KINDS
        or not isinstance(end, int)
        or not start < end <= 65536
        or (end - start) % stride
    ):
        raise SessionError("invalid region: use bytes or whole little-endian words")
    spans = regions.setdefault(key[:2], [])
    i = bisect_right(spans, start, key=_START)
    if (i and spans[i - 1].end > start) or (i < len(spans) and spans[i].start < end):
        raise SessionError("overlapping region")
    spans.insert(i, dejennings.Extent(start, end, stride, kind=kind))


def _valid(name):
    if not _NAME.fullmatch(name):
        raise SessionError("invalid label %r" % name)


def _checked(unit, mapping, addr):
    if (unit is not None and unit not in UNITS) or not _MAPPING.fullmatch(mapping):
        raise ValueError("invalid CPU or mapping")
    if not isinstance(addr, int) or not 0 <= addr <= 65535:
        raise ValueError("invalid address")
    return unit, mapping, addr


def listing(notes, at, count, *, live=False, mark=True):
    """Show recorded execution followed by linear decoding of the current CPU view."""
    s = notes.session
    win = np.zeros(65536, np.uint8)
    if live:
        for row in s.recent(s.cpu)[-count:]:
            yield _instruction(win, row.pc, row.bytes, None, "<") + "  ; cycle %d" % row.cycle
    for _ in range(count):
        key = notes.key(at)
        marker = ">" if mark and at == s.pc else " "
        size, line = _row(win, notes, key, marker)
        label = notes.display_name(key)
        comment = notes.comments.get(key)
        if label:
            line += "  " + label + ":"
        if comment:
            line += "  ; " + comment
        if live:
            mapping = key[1]
            bp = s.breaks.get((s.cpu, at))
            hit = bp and bp.mapping in (None, mapping)
            line += "  [%s%s]" % (mapping, " break" if hit else "")
        yield line
        at = (at + size) & 65535


def _row(win, notes, key, marker):
    s, at = notes.session, key[2]
    if at != s.pc and (span := notes.at(key)):
        size = span.stride
        if size == 2 and ((at - span.start) % 2 or at + 1 == s.pc or s.mapping(at + 1) != key[1]):
            size = 1
        raw = s.mem(at, size)
        body = "<unreadable>"
        if None not in raw:
            value = int.from_bytes(raw, "little")
            body = ".byte $%02X" % value if size == 1 else ".word $%04X" % value
            if size == 2 and span.kind != "words":
                target = (value + (span.kind == "rts")) & 65535
                body += "  ; %s -> %s" % (span.kind, notes.get(target) or "$%04X" % target)
        return size, _line(marker, at, raw, body)
    op = s.peek(at)
    size = 1 if op is None else int(LEN[op])
    if at != s.pc:
        for k in range(1, size):
            operand = (at + k) & 0xFFFF
            if operand == s.pc or (notes.regions and notes.at(notes.key(operand))):
                return 1, _line(marker, at, [op], ".byte $%02X" % op)
    raw = [op, *s.mem(at + 1, size - 1)]
    return size, _instruction(win, at, raw, notes, marker)


def _instruction(win, pc, raw, names, marker):
    if any(x is None for x in raw):
        text = "<unreadable>"
    else:
        for offset, value in enumerate(raw):
            win[(pc + offset) & 65535] = value
        insn = dejennings.decode(win, pc)

        def operand(addr):
            return names.get(addr, routine=insn.target is not None)

        arg = operand_text(insn, operand if names else None)
        text = insn.mn + (" " + arg if arg else "")
        raw = raw[: insn.size]
    return _line(marker, pc, raw, text)


def byte(v):
    """Two hex digits of a byte, ``--`` for one that cannot be read."""
    return "--" if v is None else "%02X" % v


def _line(marker, pc, raw, text):
    return "%s %04X  %-8s  %s" % (marker, pc, " ".join(map(byte, raw)), text)
