"""Build Starfall, capture its live unpack and verify the recovered ACME listing."""

import os
import subprocess
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
from jennings.acme import Acme
from tqdm import tqdm

from jennings_handler.cli import main
from jennings_handler.load import load
from jennings_handler.session import Session

SOURCE = Path(__file__).resolve().parents[1] / "docs/examples/starfall.a"
ENTRY = 0x2000


def _capture(packed):
    session = Session.from_image(load(str(packed)))
    start = session.m.cycle
    stop = session.run_to(ENTRY, limit=session.interval * 100)
    if stop.reason != "done":
        raise RuntimeError(f"Unpack failed: {stop}")
    frames = []
    for cycle in tqdm(np.linspace(start, stop.cycle, 20, dtype=int), desc="Unpacking Starfall"):
        session.seek(int(cycle))
        frames.append(np.frombuffer(session.m.ram, np.uint8).copy())
    return frames


def build(directory: Path):
    """Write packed, recovered and patched PRGs and return labels and unpack RAM frames."""
    directory.mkdir(parents=True, exist_ok=True)
    acme = Acme([(SOURCE.name, SOURCE.read_text("ascii"))]).run()
    start, body = acme.image()
    labels = acme.symbols()
    if start != ENTRY:
        raise ValueError("Expected Starfall at $2000")
    original = directory / "starfall.prg"
    packed = directory / "packed.prg"
    recovered = directory / "recovered.prg"
    header = start.to_bytes(2, "little")
    original.write_bytes(header + body)
    subprocess.run(
        [os.getenv("EXOMIZER", "exomizer"), "sfx", hex(start), "-q", original, "-o", packed],
        check=True,
    )
    frames = _capture(packed)
    payload = bytearray(frames[-1][start : start + len(body)])
    if payload != body:
        raise RuntimeError("RAM at entry differs from assembled program")
    recovered.write_bytes(header + payload)
    with (directory / "recovered.a").open("w", encoding="utf-8") as source, redirect_stdout(source):
        if main(["dis", str(recovered), "--entry", "2000", "--source", "--check"]):
            raise RuntimeError("Recovered listing failed ACME round trip")
    operand = labels["speed"] + 1 - start
    if payload[operand] != 1:
        raise ValueError("Expected speed operand 1")
    payload[operand] = 3
    (directory / "patched.prg").write_bytes(header + payload)
    return labels, frames
