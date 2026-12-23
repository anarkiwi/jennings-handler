"""Export physical memory and observed facts at unpacking cuts."""

import json
import sys
from pathlib import Path

import numpy as np
from cloudchaymber.flow.graph import LEN
from tqdm import tqdm
from vagrant_moses import cartridge

from . import media, payload, run


def _ranges(mask):
    edges = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    return edges.reshape(-1, 2).tolist()


def _executed(facts):
    """Physical RAM covered by observed instruction forms, split at mapping boundaries."""
    mask = np.zeros(65536, dtype=bool)
    for pc, ops in facts.fetches.items():
        mappings = facts.banks.get(pc, ())
        for mapping in mappings:
            opcodes = facts.bank_fetches.get((pc, mapping))
            if opcodes:
                width = max(LEN[op] for op in opcodes)
            else:
                select = min if len(mappings) > 1 else max
                width = select(LEN[op] for op in ops)
            for offset in range(width):
                addr = (pc + offset) & 65535
                if cartridge.chip_at(addr, mapping & 7, mapping)[0] == "ram":
                    mask[addr] = True
    return mask


def _candidate(index, pc, prior):
    """Logical stores and copy observations from the immediately preceding stage."""
    return {
        "stage": index,
        "entry": pc,
        "evidence": "execution at a rewritten address",
        "store_pcs": sorted(
            site for (site, store), addresses in prior.accesses.items() if store and pc in addresses
        ),
        "copy_sources": [
            (src + pc - dst) & 65535
            for dst, src, length, _ in prior.copies
            if (pc - dst) & 65535 < length
        ],
    }


def _stage(root, index, stage, previous):
    state = stage.state
    stem = f"stage{index}"
    ram = root / f"{stem}.bin"
    ram.write_bytes(state.ram.tobytes())
    facts = root / f"{stem}.json"
    facts.write_text(stage.facts.dumps(), encoding="utf8")
    executed = _executed(stage.facts)
    changed = []
    changed_code = []
    if previous is not None:
        mask = state.ram != previous
        changed = _ranges(mask)
        changed_code = _ranges(mask & executed)
    drives = {}
    for unit, drive in state.drives.items():
        path = root / f"{stem}-drive{unit}.bin"
        path.write_bytes(drive.ram.tobytes())
        drives[unit] = {"ram": path.name, "pc": drive.pc}
    row = {
        "entry": stage.pc,
        "cycle": stage.cycle,
        "end": stage.end,
        "registers": state.regs(),
        "cartridge": state.cart_state,
        "drives": drives,
        "ram": ram.name,
        "changed": changed,
        "executed_ram": _ranges(executed),
        "changed_code": changed_code,
        "facts": facts.name,
        "copies": stage.facts.copies,
        "copies_dropped": stage.facts.copies_dropped,
    }
    for start, end in row["executed_ram"]:
        if start <= stage.pc < end:
            hit = {"entry": stage.pc, "output_start": start, "output_length": end - start}
            row["entry_code"] = payload.write(
                root / f"{stem}.prg", hit, state.ram[start:end].tobytes()
            )
            break
    return row


def write(directory, img, stages):
    """Write the manifest last and never reuse an existing destination."""
    root = Path(directory)
    rows = []
    candidates = []
    manifest = {
        "post_unpack_entries": candidates,
        "version": 1,
        "kind": img.kind,
        "resumable": False,
        "stages": rows,
    }
    try:
        root.mkdir(parents=True)
        if img.kind == media.CRT:
            manifest["cartridge"] = "source.crt"
            (root / "source.crt").write_bytes(img.crt)
        previous = None
        for index, stage in enumerate(tqdm(stages, unit="stage", disable=not sys.stderr.isatty())):
            if previous is not None:
                candidates.append(_candidate(index, stage.pc, previous.facts))
            rows.append(_stage(root, index, stage, previous.state.ram if previous else None))
            previous = stage
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    except OSError as exc:
        raise run.RunError(f"--extract: {exc}") from exc
