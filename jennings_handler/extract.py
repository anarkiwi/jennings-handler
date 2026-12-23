"""Export physical memory and observed facts at unpacking cuts."""

import json
import sys
from pathlib import Path

import numpy as np
from tqdm import tqdm

from . import media, run


def _stage(root, index, stage, previous):
    state = stage.state
    stem = f"stage{index}"
    ram = root / f"{stem}.bin"
    ram.write_bytes(state.ram.tobytes())
    facts = root / f"{stem}.json"
    facts.write_text(stage.facts.dumps(), encoding="utf8")
    changed = []
    if previous is not None:
        mask = state.ram != previous
        edges = np.flatnonzero(np.diff(mask, prepend=False, append=False))
        changed = edges.reshape(-1, 2).tolist()
    drives = {}
    for unit, drive in state.drives.items():
        path = root / f"{stem}-drive{unit}.bin"
        path.write_bytes(drive.ram.tobytes())
        drives[unit] = {"ram": path.name, "pc": drive.pc}
    return {
        "entry": stage.pc,
        "cycle": stage.cycle,
        "end": stage.end,
        "registers": state.regs(),
        "cartridge": state.cart_state,
        "drives": drives,
        "ram": ram.name,
        "changed": changed,
        "facts": facts.name,
        "copies": stage.facts.copies,
        "copies_dropped": stage.facts.copies_dropped,
    }


def write(directory, img, stages):
    """Write the manifest last and never reuse an existing destination."""
    root = Path(directory)
    rows = []
    manifest = {"version": 1, "kind": img.kind, "resumable": False, "stages": rows}
    try:
        root.mkdir(parents=True)
        if img.kind == media.CRT:
            manifest["cartridge"] = "source.crt"
            (root / "source.crt").write_bytes(img.crt)
        previous = None
        for index, stage in enumerate(tqdm(stages, unit="stage", disable=not sys.stderr.isatty())):
            rows.append(_stage(root, index, stage, previous))
            previous = stage.state.ram
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    except OSError as exc:
        raise run.RunError(f"--extract: {exc}") from exc
