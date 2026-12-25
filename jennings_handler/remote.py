"""Live VICE and vagrant-moses binary monitor sessions."""

import argparse
import shlex
import sys
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from vice_driver import display, history, keys, screen
from vice_driver.binmon import BinMon, BinmonError, HISTORY_MAX
from vice_driver.vice import Vice, memspace
from vice_driver.vice_docker import DiskMount, ViceContainerError

from . import debug, options

HELP = """regs | cpu main|8..11 | mem START END [BANK] | step [N] | next [N] |
until ADDR | history N [FILE.npy] | keys TEXT | tap KEY... | screen [hex] |
display FILE.png | save FILE.vsf | load FILE.vsf | help | quit"""


@contextmanager
def connection(args):
    if args.connect is not None:
        host, sep, port = args.connect.rpartition(":")
        if not sep or not host or not port.isdecimal() or not 0 < int(port) <= 65535:
            raise ValueError("expected HOST:PORT")
        with BinMon(host, int(port), auto_resume=False) as client:
            yield client
    else:
        image = Path(args.vice).resolve(strict=True)
        if not image.is_file():
            raise ValueError("expected a file")
        target = "/media/" + image.name
        with Vice(mounts=[DiskMount(str(image), target, read_only=True)], autostart=target) as vm:
            yield vm.mon


class Remote:
    space = 0
    say = staticmethod(print)

    def __init__(self, client, timeout):
        self.client = client
        self.timeout = timeout

    def prompt(self):
        return "vice> "

    def where(self):
        ids = self.client.registers_available(self.space)
        values = self.client.registers_get(self.space)
        print(" ".join(f"{k}=${values[i]:02X}" for k, i in ids.items() if i in values))

    def run(self, line):
        try:
            self.execute(shlex.split(line))
        except (ValueError, OSError, BinmonError, KeyError) as exc:
            raise debug.CommandError(str(exc)) from exc

    def execute(self, words):
        mon = self.client
        match words:
            case ["help"]:
                print(HELP)
            case ["cpu", unit]:
                self.space = memspace(None if unit == "main" else int(unit))
            case ["regs"]:
                self.where()
            case ["mem", start, end, *bank] if len(bank) <= 1:
                lo, hi = options.addr(start), options.addr(end)
                if hi < lo:
                    raise ValueError("end before start")
                print(
                    mon.mem_get(lo, hi, memspace=self.space, bank=bank[0] if bank else 0).hex(" ")
                )
            case ["until", addr]:
                if not mon.run_until(options.addr(addr), self.space, self.timeout):
                    raise ValueError("stopped before target or timed out")
                self.where()
            case ["step" | "next" as op, *counts] if len(counts) <= 1 and not self.space:
                n = options.count(counts[0]) if counts else 1
                if n > 65535:
                    raise ValueError("too many instructions")
                mon.advance_instructions(n, op == "next")
                self.where()
            case _:
                self.capture(words)

    def capture(self, words):
        mon = self.client
        match words:
            case ["history", count, *path] if len(path) <= 1:
                n = options.count(count)
                if n > HISTORY_MAX:
                    raise ValueError("history exceeds monitor limit")
                rows = history.cpuhistory_array(
                    mon, n, self.space, mon.registers_available(self.space)
                )
                if path:
                    np.save(path[0], rows, allow_pickle=False)
                else:
                    for row in rows:
                        print(f"{row['clock']} ${row['pc']:04X} {row['op'].tobytes().hex(' ')}")
            case ["keys", text]:
                mon.keyboard_feed(text.replace(r"\r", "\r"))
            case ["tap", first, *rest]:
                mon.keymatrix_tap(keys.chord_to_keys(first, *rest))
            case ["screen"] | ["screen", "hex"]:
                snap = screen.parse_screen_response(mon.screen_get())
                print(snap.text() if len(words) == 1 else "\n".join(screen.hex_grid(snap)))
            case ["display", path]:
                snap = display.parse_display_response(mon.display_get())
                snap.save_png(path, display.parse_palette_response(mon.palette_get()))
            case ["save", path]:
                mon.save_snapshot(path)
            case ["load", path]:
                mon.load_snapshot(path)
            case _:
                raise ValueError(HELP)


def main(argv, prog):
    parser = argparse.ArgumentParser(prog=prog, description=HELP)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--connect", metavar="HOST:PORT")
    target.add_argument("--vice", metavar="IMAGE")
    parser.add_argument("--timeout", type=options.positive, default=5)
    parser.add_argument("--do", action="append", default=[])
    parser.add_argument("--script", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.script:
            args.do.append(args.script.read_text(encoding="utf-8"))
        with connection(args) as client:
            session = Remote(client, args.timeout)
            if args.do:
                return debug.batch(session, debug.commands("\n".join(args.do)), prog)
            return debug.interactive(session, prog)
    except (OSError, ValueError, BinmonError, ViceContainerError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
