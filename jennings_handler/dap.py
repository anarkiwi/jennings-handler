"""Debug Adapter Protocol over standard input and output."""

import argparse
import base64
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from collections import defaultdict
from pathlib import Path
from threading import Event, Lock

import dejennings
from cloudchaymber.flow.graph import LEN

from . import debug, drives, dap_source, debug_replay
from .session import condition

_CAPABILITIES = {
    "supportsConfigurationDoneRequest": True,
    "supportsConditionalBreakpoints": True,
    "supportsInstructionBreakpoints": True,
    "supportsDataBreakpoints": True,
    "supportsReadMemoryRequest": True,
    "supportsDisassembleRequest": True,
    "supportsEvaluateForHovers": True,
    "supportsStepBack": True,
    "supportsSteppingGranularity": True,
    "supportsSetVariable": True,
    "supportsWriteMemoryRequest": True,
    "supportsLoadedSourcesRequest": True,
    "supportsBreakpointLocationsRequest": True,
    "supportsTerminateRequest": True,
}
_METHODS = {
    "continue": "cont",
    "next": "next",
    "stepIn": "step",
    "stepOut": "finish",
    "stepBack": "back",
    "reverseContinue": "reverse",
}
_ERRORS = (ValueError, KeyError, OSError, TypeError, RuntimeError, argparse.ArgumentTypeError)


def _receive(stream):
    headers = {}
    while line := stream.readline():
        if line == b"\r\n":
            size = int(headers.get(b"content-length", 0))
            if size <= 0:
                raise ValueError("missing Content-Length")
            message = json.loads(stream.read(size))
            if not isinstance(message, dict) or message.get("type") != "request":
                raise ValueError("expected a DAP request")
            return message
        key, value = line.split(b":", 1)
        headers[key.lower()] = value.strip()
    if headers:
        raise ValueError("truncated DAP headers")
    return None


def _ref(unit, addr):
    return f"0x{(unit or 0) << 16 | addr:04x}"


def _length(n):
    if not 0 <= n <= 65536:
        raise ValueError("outside CPU address space")
    return n


def _launch(args):
    options = argparse.Namespace(
        image=args["program"],
        file=args.get("file"),
        base=args.get("base"),
        kind=args.get("kind"),
        entry=args.get("entry"),
        stub=args.get("stub", False),
        song=args.get("song"),
        inputs=(),
        interval=None,
        no_drive=args.get("noDrive", False),
        drives=[drives.spec(d) for d in args.get("drives", ())],
    )
    debugger = debug.Debugger(debug.open_session(options))
    debugger.s.progress = False
    for path in args.get("symbols", ()):
        debugger.notes.read(path)
    return debugger


class _Target:
    def __init__(self, args):
        self.debugger = _launch(args)
        self.s = self.debugger.s
        self.notes = self.debugger.notes
        self.s.pause_requested = Event()
        self.entry = args.get("stopOnEntry", True)
        self.sources = dap_source.Sources(args, self.s)
        self.groups = {}
        if args.get("resume"):
            self.groups = debug_replay.resume(self.s, args["resume"])
        self.entry_thread = self.s.cpu or 1

    def select(self, thread):
        self.s.select(None if thread == 1 else thread)

    def address(self, reference, offset=0):
        unit, address = divmod(int(reference, 0), 65536)
        self.s.select(unit or None)
        address += offset
        if not 0 <= address <= 65535:
            raise ValueError("invalid offset")
        return address

    def advance(self, method, granularity):
        session = self.s
        location = self.sources.locations.get(session.pc) if session.cpu is None else None
        seen = set()
        while True:
            seen.add(session.pc)
            stop = session.next(limit=math.inf) if method == "next" else getattr(session, method)()
            if (
                granularity == "instruction"
                or location is None
                or stop.reason != "step"
                or session.pause_requested.is_set()
            ):
                return stop
            if (
                session.pc in seen
                or (session.cpu, session.pc) in session.breaks
                or self.sources.locations.get(session.pc) != location
            ):
                return stop

    def reverse(self):
        """Search checkpoint intervals backwards for the last matching stop."""
        session = self.s
        if not session.cps or not (session.breaks or session.watches):
            return session.seek(0)
        end = session.cycle
        starts = [cp.cycle for cp in session.cps.saved if cp.cycle < end]
        for start in reversed(starts):
            session.seek(start)
            last = None
            while session.cycle < end:
                stop = session.cont(end - session.cycle)
                if stop.reason == "pause":
                    return stop
                if stop.reason not in ("watch", "break") or session.cycle >= end:
                    break
                last = (session.cycle, stop)
            if last:
                cycle, stop = last
                if stop.unit is not None:
                    session.drive_stop(cycle, stop.unit, stop.cycle)
                session.seek(cycle)
                return stop
            end = start + 1
        return session.seek(0)

    def inspect(self, command, args):
        handlers = {
            "stackTrace": self.stack,
            "variables": self.variables,
            "setVariable": self.set_variable,
            "writeMemory": self.write_memory,
            "setBreakpoints": self.source_breaks,
            "breakpointLocations": self.locations,
            "loadedSources": lambda _: self.sources.loaded(),
            "jennings/checkpoint": lambda a: debug_replay.save(self.s, a["path"], self.groups),
            "evaluate": self.evaluate,
            "readMemory": self.memory,
            "disassemble": self.disassemble,
            "dataBreakpointInfo": self.data_info,
        }
        if command == "threads":
            threads = [{"id": 1, "name": "C64"}]
            threads.extend({"id": u, "name": f"Drive {u} ({m})"} for u, m in self.s.units.items())
            return {"threads": threads}
        if command == "scopes":
            return {
                "scopes": [
                    {
                        "name": "Registers",
                        "presentationHint": "registers",
                        "variablesReference": args["frameId"],
                        "expensive": False,
                    }
                ]
            }
        if command in ("setInstructionBreakpoints", "setDataBreakpoints"):
            return self.breakpoints(args, command == "setDataBreakpoints")
        if command == "setExceptionBreakpoints":
            return {}
        if command not in handlers:
            raise ValueError(f"unsupported command {command}")
        return handlers[command](args)

    def frames(self):
        yield None, self.s.regs()
        for kind, row in dap_source.callers(self.s):
            yield kind, {k: getattr(row, k) for k in ("a", "x", "y", "sp", "p", "pc", "cycle")}

    def stack(self, args):
        thread = args["threadId"]
        self.select(thread)
        frames = []
        for depth, (kind, regs) in enumerate(self.frames()):
            pc = regs["pc"]
            frame = {
                "id": depth * 16 + thread,
                "name": self.notes.get(pc) or f"${pc:04X}",
                "line": 0,
                "column": 0,
                "instructionPointerReference": _ref(self.s.cpu, pc),
            }
            if kind in ("IRQ", "NMI", "BRK"):
                frame["name"] = f"{kind} · " + frame["name"]
            frame.update(self.sources.location(self.s.cpu, pc))
            if not depth and self.s.cpu is None and pc in self.sources.expected:
                if any(self.s.peek(pc + i) != v for i, v in enumerate(self.sources.expected[pc])):
                    frame["name"] += " [modified]"
            frames.append(frame)
        start = args.get("startFrame", 0)
        stop = start + (args.get("levels") or len(frames))
        return {"stackFrames": frames[start:stop], "totalFrames": len(frames)}

    def frame(self, ref):
        depth, thread = divmod(ref, 16)
        self.select(thread)
        if depth == 0:
            return self.s.regs()
        for i, (_, regs) in enumerate(self.frames()):
            if i == depth:
                return regs
        raise ValueError("unknown frame")

    def set_variable(self, args):
        ref = args["variablesReference"]
        if ref >= 16:
            raise ValueError("caller registers are read-only")
        self.select(ref)
        name = args["name"]
        value = self.s.evaluate(self.notes.expand(args["value"]))
        debug_replay.edit(self.s, name, value)
        return {"value": hex(self.s.regs()[name]), "variablesReference": 0}

    def write_memory(self, args):
        at = self.address(args["memoryReference"], args.get("offset", 0))
        data = base64.b64decode(args["data"], validate=True)
        debug_replay.edit(self.s, at, data.hex())
        return {"bytesWritten": len(data)}

    def variables(self, args):
        regs = self.frame(args["variablesReference"])
        return {
            "variables": [
                {"name": name, "value": hex(value), "variablesReference": 0, "evaluateName": name}
                for name, value in regs.items()
            ]
        }

    def evaluate(self, args):
        regs = self.frame(args.get("frameId", 1))
        expr = args["expression"]
        if not expr.strip():
            raise ValueError("empty expression")
        value = self.s.evaluate(condition(self.notes.expand(expr)), regs)
        result = {"result": hex(value), "variablesReference": 0}
        if 0 <= value <= 65535:
            result["memoryReference"] = _ref(self.s.cpu, value)
        return result

    def memory(self, args):
        at = self.address(args["memoryReference"], args.get("offset", 0))
        size = _length(args["count"])
        data = bytearray()
        for byte in self.s.mem(at, min(size, 65536 - at)):
            if byte is None:
                break
            data.append(byte)
        return {
            "address": _ref(self.s.cpu, at),
            "data": base64.b64encode(data).decode(),
            "unreadableBytes": size - len(data),
        }

    def disassemble(self, args):
        pc = self.address(args["memoryReference"], args.get("offset", 0))
        n = _length(args["instructionCount"])
        offset = args.get("instructionOffset", 0)
        _length(abs(offset))
        mem = self.s.image()
        labels = {addr: name for name, addr in self.notes.visible()}
        for _ in range(offset):
            pc = (pc + int(LEN[mem[pc]])) & 65535
        preceding = []
        for row in reversed(self.s.recent(self.s.cpu)) if offset < 0 else ():
            length = int(LEN[mem[row.pc]])
            if (row.pc + length) & 65535 != pc:
                break
            preceding.append(row.pc)
            pc = row.pc
            if len(preceding) == -offset:
                break
        unknown = max(0, -offset - len(preceding))
        pc = (pc - unknown) & 65535
        result = []
        for i in range(n):
            length, text = (
                (1, "??") if i < unknown else dejennings.insn_text(mem, pc, labels, upper=True)
            )
            raw = bytes(mem[(pc + j) & 65535] for j in range(length))
            item = {
                "address": _ref(self.s.cpu, pc),
                "instruction": text,
                "instructionBytes": raw.hex(" "),
            }
            item.update(self.sources.location(self.s.cpu, pc, "location"))
            if self.s.cpu is None and self.sources.expected.get(pc, raw) != raw:
                item["presentationHint"] = "deemphasize"
            symbol = self.notes.get(pc)
            if symbol:
                item["symbol"] = symbol
            result.append(item)
            pc = (pc + length) & 65535
        return {"instructions": result}

    def data_info(self, args):
        self.frame(args.get("frameId") or args.get("variablesReference") or 1)
        address = self.debugger.addr(args["name"])
        return {
            "dataId": _ref(self.s.cpu, address),
            "description": f"${address:04X}",
            "accessTypes": ["read", "write", "readWrite"],
        }

    def locations(self, args):
        path = Path(args["source"]["path"]).resolve()
        start = args["line"]
        end = args.get("endLine", start)
        return {
            "breakpoints": [
                {"line": n} for n in sorted(self.sources.lines.get(path, {})) if start <= n <= end
            ]
        }

    def source_breaks(self, args):
        return self.breakpoints(args, False, Path(args["source"]["path"]).resolve())

    def breakpoints(self, args, data, path=None):
        if data:
            self.s.unwatch()
        results = []
        sites = []
        for spec in args["breakpoints"]:
            try:
                if path:
                    self.select(1)
                    pcs = self.sources.addresses(path, spec["line"])
                else:
                    key = "dataId" if data else "instructionReference"
                    pcs = [self.address(spec[key], spec.get("offset", 0))]
                cond = self.notes.expand(spec.get("condition"))
                if data:
                    kinds = {"read": "r", "write": "w", "readWrite": "rw"}
                    self.s.watch(pcs[0], cond=cond, kind=kinds[spec.get("accessType", "write")])
                else:
                    condition(cond)
                    sites.extend((self.s.cpu, pc, cond) for pc in pcs)
                result = {"verified": True, "instructionReference": _ref(self.s.cpu, pcs[0])}
                if path:
                    result["line"] = spec["line"]
                results.append(result)
            except _ERRORS as exc:
                results.append({"verified": False, "message": str(exc)})
        if not data:
            self.groups[path] = sites
            self.install()
        return {"breakpoints": results}

    def install(self):
        combined = defaultdict(list)
        for group in self.groups.values():
            for unit, pc, cond in group:
                combined[unit, pc].append(cond)
        self.s.delete()
        for (unit, pc), conditions in combined.items():
            self.s.select(unit)
            expr = " or ".join(f"({c})" for c in conditions) if all(conditions) else None
            self.s.break_at(pc, expr)


class _Adapter:
    def __init__(self, output, executor):
        self.output, self.executor = output, executor
        self.target = self.job = None
        self.sequence = count(1)
        self.lock = Lock()
        self.running = Event()

    def send(self, **fields):
        with self.lock:
            payload = json.dumps({"seq": next(self.sequence), **fields}).encode()
            self.output.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
            self.output.flush()

    def event(self, name, **body):
        self.send(type="event", event=name, body=body)

    def interrupt(self):
        if self.job:
            self.target.s.pause_requested.set()
            self.job.result(timeout=30)
            self.job = None

    def execute(self, method, granularity):
        session = self.target.s
        try:
            if method == "reverse":
                stop = self.target.reverse()
            elif method in ("cont", "finish"):
                stop = getattr(session, method)(limit=math.inf)
            else:
                stop = self.target.advance(method, granularity)
            reason = {
                "break": "breakpoint",
                "watch": "data breakpoint",
                "pause": "pause",
                "jam": "exception",
                "start": "entry",
            }.get(stop.reason, "step")
            thread, detail = stop.unit or 1, stop.detail or stop.reason
        except _ERRORS as exc:
            reason, thread, detail = "exception", session.cpu or 1, str(exc)
        self.running.clear()
        self.event(
            "stopped", reason=reason, threadId=thread, allThreadsStopped=True, description=detail
        )

    def dispatch(self, command, args):
        if command in ("disconnect", "terminate", "pause"):
            if command != "pause":
                self.interrupt()
            return {}
        if self.running.is_set():
            raise ValueError("pause execution first")
        if command == "initialize":
            return _CAPABILITIES
        if command == "launch":
            self.target = _Target(args)
            return {}
        if not self.target:
            raise ValueError("launch a program first")
        if command == "configurationDone":
            return {}
        if command in _METHODS:
            self.target.select(args["threadId"])
            return {"allThreadsContinued": True} if command == "continue" else {}
        return self.target.inspect(command, args)

    def request(self, message):
        command = message["command"]
        header = {"type": "response", "request_seq": message["seq"], "command": command}
        try:
            body = self.dispatch(command, message.get("arguments", {}))
        except _ERRORS as exc:
            self.send(**header, success=False, message=str(exc))
            return True
        self.send(**header, success=True, body=body)
        if command in ("disconnect", "terminate"):
            self.event("terminated")
            return False
        if command == "pause":
            self.interrupt()
        if command == "launch":
            self.event("initialized")
        if command == "configurationDone":
            if self.target.entry:
                self.event(
                    "stopped",
                    reason="entry",
                    threadId=self.target.entry_thread,
                    allThreadsStopped=True,
                )
            else:
                self.target.select(self.target.entry_thread)
                command = "continue"
        if command in _METHODS:
            self.target.s.pause_requested.clear()
            self.running.set()
            self.job = self.executor.submit(
                self.execute, _METHODS[command], message.get("arguments", {}).get("granularity")
            )
        return True


def serve(source, output):
    with ThreadPoolExecutor(max_workers=1) as executor:
        adapter = _Adapter(output, executor)
        try:
            while message := _receive(source):
                if not adapter.request(message):
                    break
        finally:
            adapter.interrupt()


def main(argv, prog):
    argparse.ArgumentParser(prog=prog, description=__doc__).parse_args(argv)
    try:
        serve(sys.stdin.buffer, sys.stdout.buffer)
    except (ValueError, KeyError, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    return 0
