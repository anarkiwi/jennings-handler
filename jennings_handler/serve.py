"""``jennings-handler serve``: the machine a ``debug`` session starts on, served to VICE
binary-monitor clients (vagrant-moses ``binmon.serve``) until one sends QUIT."""

from __future__ import annotations

import argparse
import ipaddress
import socket
import sys
from pathlib import Path

import dejennings

from . import debug, drives, inputs
from .session import LOOPBACK, MONITOR_HISTORY, PORT, SessionError

__all__ = ["loopback", "main", "parser", "warning"]


def loopback(host):
    """Whether every address ``host`` names is a loopback one."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    try:
        found = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return all(ipaddress.ip_address(info[4][0]).is_loopback for info in found)


def warning(host):
    """The warning a non-loopback ``host`` gets, else None: the protocol has no
    authentication."""
    if loopback(host):
        return None
    return (
        "warning: serving on %s, not a loopback interface; the VICE binary monitor has no "
        "authentication, so anyone who reaches it controls the machine" % host
    )


def _u16(what, low=0):
    """The argparse type of ``what``, ``low`` to 65535."""

    def parse(text):
        try:
            v = int(text, 10)
        except ValueError as e:
            raise argparse.ArgumentTypeError("bad %s %r" % (what, text)) from e
        if not low <= v <= 0xFFFF:
            raise argparse.ArgumentTypeError("%s out of range: %r" % (what, text))
        return v

    return parse


def parser(prog):
    ap = argparse.ArgumentParser(
        prog=prog,
        description="Serve a C64 booted as debug boots it (and its drives, cartridge or tape) "
        "to VICE binary-monitor clients until one sends QUIT. The protocol has no "
        "authentication: bind only to trusted interfaces.",
    )
    debug.image_options(ap)
    ap.add_argument("--reu", type=Path, help="attach a raw REU image")
    ap.add_argument("--song", type=int, metavar="N", help="a .sid's song, from 1")
    ap.add_argument(
        "--stub", action="store_true", help="vagrant-moses' ROM-less KERNAL stub: no boot"
    )
    ap.add_argument(
        "--host", default=LOOPBACK, help="the interface to listen on (default %(default)s)"
    )
    ap.add_argument(
        "--port", type=_u16("port"), default=PORT, help="the TCP port (default %(default)s, 0 auto)"
    )
    ap.add_argument(
        "--history",
        type=_u16("history"),
        default=MONITOR_HISTORY,
        metavar="N",
        help="instructions of CPU history kept per CPU (default %(default)s, 0 none)",
    )
    inputs.options(ap)
    drives.options(ap)
    return ap


def main(argv=None, prog="jennings-handler serve"):
    """Serve the machine of ``argv``'s image until a client sends QUIT."""
    args = parser(prog).parse_args(argv)
    args.interval = None
    try:
        s = debug.open_session(args)
        said = warning(args.host)
        if said:
            print(said, file=sys.stderr)

        def ready(address):
            print(
                "serving %s on %s:%d until QUIT (VICE binary monitor)" % (args.image, *address[:2]),
                file=sys.stderr,
                flush=True,
            )

        s.serve(args.host, args.port, args.history, ready=ready)
    except (dejennings.LoadError, SessionError, debug.CommandError) as e:
        print("%s: error: %s" % (prog, e), file=sys.stderr)
        return 1
    return 0
