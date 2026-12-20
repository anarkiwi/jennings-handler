"""List Commodore disk directories and build new media from PRGs."""

import argparse
import json
import sys
from pathlib import Path

from tqdm import tqdm
from vagrant_moses import media


def _directory(args):
    directory = media.read_directory(args.image.read_bytes())
    rows = []
    for entry in directory.entries:
        kind = entry.ftype
        rows.append(
            {
                "name": entry.name,
                "type": media.FILE_TYPES[kind] if kind < len(media.FILE_TYPES) else f"type {kind}",
                "closed": entry.closed,
                "locked": entry.locked,
                "blocks": entry.blocks,
                "track": entry.track,
                "sector": entry.sector,
            }
        )
    if args.json:
        print(
            json.dumps(
                {
                    "name": directory.name,
                    "disk_id": directory.disk_id,
                    "dos_type": directory.dos_type,
                    "blocks_free": directory.blocks_free,
                    "entries": rows,
                }
            )
        )
        return
    print(f'0 "{directory.name}" {directory.disk_id} {directory.dos_type}')
    for row in rows:
        kind = ("" if row["closed"] else "*") + row["type"] + ("<" if row["locked"] else "")
        print(f'{row["blocks"]:5d} "{row["name"]}" {kind}')
    print(f"{directory.blocks_free} BLOCKS FREE.")


def _program(path):
    body = path.read_bytes()
    if path.suffix.lower() != ".prg" or len(body) < 3:
        raise ValueError(f"{path}: expected a PRG with load address and payload")
    return path.stem.upper(), body


def _create(args):
    ext = args.image.suffix.lower()
    if ext == ".p00":
        if len(args.files) != 1:
            raise ValueError("P00 needs one PRG")
        image = media.write_p00(*_program(args.files[0]))
    elif ext in media.DISK_EXTS:
        image = media.format(ext[1:], args.label, args.disk_id)
        for path in tqdm(args.files, desc="write", unit="file", disable=not sys.stderr.isatty()):
            media.write_file(image, *_program(path))
    else:
        raise ValueError("choose a .d64, .d71, .d81 or .p00 output")
    with args.image.open("xb") as dest:
        dest.write(image)


def main(argv=None, prog="jennings-handler disk"):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    sub = parser.add_subparsers(required=True)
    listing = sub.add_parser("list", help="show directory entries and free blocks")
    listing.add_argument("image", type=Path)
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(action=_directory)
    create = sub.add_parser("create", help="create a new disk or P00 from PRGs")
    create.add_argument("image", type=Path)
    create.add_argument("files", type=Path, nargs="+")
    create.add_argument("--label", default="PROGRAMS")
    create.add_argument("--disk-id", default="01")
    create.set_defaults(action=_create)
    args = parser.parse_args(argv)
    try:
        args.action(args)
    except (ValueError, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    return 0
