"""Disassembly and user annotations on a debugger session's selected CPU."""

import json
import re
from pathlib import Path

import dejennings
import numpy as np
from cloudchaymber.flow.graph import LEN
from jennings.image import read_labels

from .drives import UNITS
from .expansion import SessionError

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_MAPPING = re.compile(r"ram|rom|port|io|cart:\d+")


class Notes:
    """Symbols and comments keyed by CPU, visible memory and address."""

    def __init__(self, session):
        self.session = session
        self.symbols = {}
        self.comments = {}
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

    def lookup(self, name):
        return self.symbols.get((self.session.cpu, name))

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

    def get(self, addr):
        """dejennings operand lookup, retaining a drive's built-in names."""
        return self.name(self.key(addr)) or (self.session.labels() or {}).get(addr)

    def read(self, path):
        symbols = read_labels(Path(path).read_text(encoding="latin-1"))
        accepted = [(n, a) for n, a in symbols.items() if _NAME.fullmatch(n)]
        if not accepted:
            raise SessionError("%s: no usable labels" % path)
        for name, addr in accepted:
            self.label(addr, name)

    def export(self, path, fmt):
        line = "al C:{addr:04X} .{name}\n" if fmt == "vice" else "{name} = ${addr:04x}\n"
        text = "".join(line.format(addr=a, name=n) for n, a in sorted(self.visible()))
        Path(path).write_text(text, encoding="latin-1")

    def save(self, path):
        rows = [[*key, name] for (_, name), key in self.symbols.items()]
        comments = [[*key, text] for key, text in self.comments.items()]
        data = {"schema": 1, "labels": rows, "comments": comments}
        Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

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
        except (KeyError, TypeError, ValueError) as e:
            raise SessionError("%s: invalid annotations (%s)" % (path, e)) from e
        self.symbols, self.comments = symbols, comments
        self._labels = None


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
            yield _instruction(win, row.pc, row.bytes, {}, "<") + "  ; cycle %d" % row.cycle
    for _ in range(count):
        op = s.peek(at)
        size = 1 if op is None else int(LEN[op])
        raw = [op, *s.mem(at + 1, size - 1)]
        marker = ">" if mark and at == s.pc else " "
        line = _instruction(win, at, raw, notes, marker)
        key = notes.key(at)
        label = notes.name(key)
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


def _instruction(win, pc, raw, names, marker):
    if any(x is None for x in raw):
        text = "<unreadable>"
    else:
        for offset, value in enumerate(raw):
            win[(pc + offset) & 65535] = value
        size, text = dejennings.insn_text(win, pc, names, upper=True)
        raw = raw[:size]
    data = " ".join("--" if x is None else "%02X" % x for x in raw)
    return "%s %04X  %-8s  %s" % (marker, pc, data, text)
