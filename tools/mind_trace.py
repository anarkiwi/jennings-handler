"""Reproduce the debugger stops for A Mind Is Born without storing its bytes."""

import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import dejennings
import numpy as np
from jennings.acme import Acme
from tqdm import tqdm

from jennings_handler.cli import main
from jennings_handler.load import load
from jennings_handler.session import Session


def cli_output(*args):
    with redirect_stdout(StringIO()) as output:
        if main(list(args)):
            raise RuntimeError(f"Failed to run {args}")
    return output.getvalue()


def until(session, pc):
    """Stop before the next execution of pc."""
    stop = session.run_to(pc)
    if stop.reason != "done":
        raise RuntimeError(f"Expected execution at ${pc:04X}, got {stop}")
    return stop.cycle


def access(session, address, cond=None, kind="w"):
    """Record the first matching bus access and its absolute cycle."""
    session.watch(address, cond=cond, kind=kind)
    stop = session.cont(limit=5000 * session.interval)
    session.unwatch()
    if stop.reason != "watch":
        raise RuntimeError(f"Expected access at ${address:04X}, got {stop}")
    hit = session.m.last_stop
    return {"pc": hit.pc, "address": hit.addr, "value": hit.value, "cycle": hit.cycle}


def _relocation(session):
    until(session, 0x08BE)
    ram = session.m.ram
    length = session.regs()["x"]
    source = int.from_bytes(ram[0x08BF:0x08C1], "little") + 1
    target = ram[0x08C2] + 1
    original = bytes(ram[source : source + length])
    until(session, 0x08C9)
    entry = session.step().pc
    if entry != 0xCC or ram[target : target + length] != original:
        raise ValueError("Relocation or jump did not match the copy loop")
    until(session, 0xDA)
    stack = 0x100 + session.regs()["sp"]
    accumulator = session.regs()["a"]
    push = access(session, stack)
    if push["pc"] != 0xDA or push["value"] != accumulator:
        raise ValueError("Expected the stack write from PHA")
    return {
        "source": source,
        "target": target,
        "length": length,
        "jump": 0x08C9,
        "entry": entry,
        "pha": push["pc"],
        "stack": stack,
    }


def _seed(session):
    hit = access(session, 0x14, "value == $41")
    until(session, 0x91)
    initial, before = session.peek(0x14), session.regs()["a"]
    session.step()
    shifted, after = session.peek(0x14), session.regs()["a"]
    store = access(session, 0x14)
    if (initial, shifted, after, store["pc"], store["value"]) != (
        hit["value"],
        initial >> 1,
        before ^ shifted,
        0x95,
        after,
    ):
        raise ValueError("SRE or STA failed to reproduce the seed transition")
    return {
        "initial": initial,
        "before": before,
        "shifted": shifted,
        "after": after,
        "stored": store["value"],
    }


def _opcode(session, change=None):
    cycle = until(session, 0xD5)
    mem = np.frombuffer(session.m.ram, np.uint8)
    size, text = dejennings.insn_text(mem, 0xD5, upper=True)
    opcode, operand = map(int, mem[0xD5:0xD7])
    if (
        size != 2
        or operand != 0xC3
        or (change and (change["pc"], change["value"]) != (0x7A, opcode))
    ):
        raise ValueError("Instruction at $00D5 does not match the watched write")
    if session.step().pc != 0xD7:
        raise ValueError("Expected execution through $00D6")
    return {
        "opcode": opcode,
        "operand": operand,
        "text": text,
        "writer": change and change["pc"],
        "cycle": cycle,
    }


def collect(path: Path):
    """Return JSON-ready coverage, data flow, and executed opcode changes."""
    data = path.read_bytes()
    image = load(str(path))
    source = cli_output("dis", str(path), "--source", "--check")
    base, body = Acme([("static.a", source)]).run().image()
    if base.to_bytes(2, "little") + body != data:
        raise ValueError("Static listing did not reproduce the original PRG")
    static = json.loads(cli_output("info", str(path), "--json"))
    observed = json.loads(cli_output("info", str(path), "--run", "--frames", "6", "--json"))
    entry = next(pc for pc, reason in image.entries.items() if reason == "sys")
    session = Session.from_image(image)
    relocation = _relocation(session)
    read = access(session, 0xD5, "wpc == $ed", "r")
    if session.peek(read["pc"]) != 0x05 or read["value"] != session.peek(0xD5):
        raise ValueError("Expected ORA to read the live opcode")
    seed = _seed(session)
    chips = [access(session, address) for address in (0xD023, 0xD40A)]
    if [(hit["pc"], hit["value"]) for hit in chips] != [
        (0xA2, seed["stored"]),
        (0xAA, seed["stored"]),
    ]:
        raise ValueError("Seed did not reach both chips")
    session = Session.from_image(image)
    opcodes = [_opcode(session)]
    for _ in tqdm(range(2), desc="Opcode changes"):
        change = access(session, 0xD5, "value != old")
        opcodes.append(_opcode(session, change))
    return {
        "size": len(data),
        "loaded": len(body),
        "entry": entry,
        "static": static["instructions"],
        "observed": observed["instructions"],
        "overlaps": observed["overlaps"],
        "roundtrip": True,
        "relocation": relocation,
        "read": read,
        "seed": seed,
        "chips": chips,
        "opcodes": opcodes,
    }
