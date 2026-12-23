"""Debugger source lines and observed callers at the current stop."""

from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

from dejennings.debug_symbols import _FIELDS as fields
from jennings import acme


class _Listing(acme.Acme):
    """Keep instruction sites from the final assembler pass, including macro bodies."""

    def __init__(self, path):
        super().__init__([(str(path), path.read_text(encoding="utf8"))], cpu="6510")
        self.lines = [i for i, char in enumerate(self.streams[0][1]) if char == acme.SOL]
        self.sites = {}

    def _pass(self):
        self.sites.clear()
        super()._pass()

    def _instruction(self, modes):
        pc, offset, line = self.pc, self.wi, bisect_left(self.lines, self.i) + 1
        super()._instruction(modes)
        self.sites[pc] = line, bytes(self.mem[offset : self.wi])


def _ld65(path):
    tables = defaultdict(dict)
    for line in path.read_text(encoding="latin-1").splitlines():
        kind, _, text = line.partition("\t")
        if kind in ("seg", "file", "line", "span"):
            row = {key: value.strip('"') for key, value in fields.findall(text)}
            tables[kind][row["id"]] = row
    for row in tables["line"].values():
        if "span" not in row:
            continue
        source = (path.parent / tables["file"][row["file"]]["name"]).resolve()
        for key in row["span"].split("+"):
            span = tables["span"][key]
            base = tables["seg"][span["seg"]]["start"]
            yield int(base, 0) + int(span["start"], 0), source, int(row["line"])


def _source(path):
    return {"path": str(path), "name": path.name}


class Sources:
    def __init__(self, args, session):
        self.locations = {}
        self.expected = {}
        offset = args.get("sourceOffset", 0)
        if not isinstance(offset, int) or not -65535 <= offset <= 65535:
            raise ValueError("invalid sourceOffset")
        self.lines = defaultdict(lambda: defaultdict(set))
        if args.get("source"):
            path = Path(args["source"]).resolve()
            try:
                listing = _Listing(path).run()
            except acme.AcmeError as exc:
                raise ValueError(str(exc)) from exc
            memory = session.image()
            for pc, (line, code) in listing.sites.items():
                pc += offset
                if (
                    pc < 0
                    or pc + len(code) > 65536
                    or memory[pc : pc + len(code)].tobytes() != code
                ):
                    raise ValueError(f"{path}:{line} disagrees with memory at ${pc:04X}")
                self.expected[pc] = code
                self.add(pc, path, line)
        if args.get("sourceMap"):
            for pc, path, line in _ld65(Path(args["sourceMap"])):
                self.add(pc + offset, path, line)

    def add(self, pc, path, line):
        if not 0 <= pc <= 65535 or line < 1:
            raise ValueError("invalid source location")
        self.locations[pc] = (path, line)
        self.lines[path][line].add(pc)

    def loaded(self):
        return {"sources": [_source(path) for path in self.lines]}

    def location(self, unit, pc, field="source"):
        if unit is None and pc in self.locations:
            path, line = self.locations[pc]
            return {field: _source(path), "line": line, "column": 1}
        return {}

    def addresses(self, path, line):
        sites = self.lines.get(path, {}).get(line)
        if not sites:
            raise ValueError(f"line {line} has no mapped instruction")
        return sorted(sites)


def callers(session):
    """Validate live stack slots for calls and C64 interrupt entries."""
    stack = []
    for row in session.recent(session.cpu):
        via = getattr(row, "interrupt", None)
        if via in ("IRQ", "NMI"):
            stack.append((via, row))
        op = row.bytes[0]
        if op == 0x20:
            stack.append(("JSR", row))
        elif op == 0:
            stack.append(("BRK", row))
        elif op in (0x60, 0x40) and stack:
            kind, _ = stack.pop()
            if (op == 0x60) != (kind == "JSR"):
                stack.clear()
    if not stack:
        return
    page = session.mem(0x100, 256)
    top = session.regs()["sp"]
    available = 255
    for kind, row in reversed(stack):
        hardware = kind in ("IRQ", "NMI")
        sp = (row.sp + 3) & 255 if hardware else row.sp
        drop = (sp - top) & 255
        size = 2 if kind == "JSR" else 3
        if not size <= drop <= available:
            return
        ret = page[sp] * 256 + page[(sp - 1) & 255]
        if hardware:
            row = row._replace(pc=ret, sp=sp, p=page[(sp - 2) & 255])
        elif ret != (row.pc + 2) & 65535:
            return
        yield kind, row
        available -= drop
        top = sp
