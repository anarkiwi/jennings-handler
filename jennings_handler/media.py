"""Cartridge and tape images, bare or inside gzip and zip nesting (:func:`found`): a ``.crt``
(vagrant-moses ``cartridge.read_crt``) as what the C64 sees at power-up, each other bank of its
ROML and ROMH chips an address space of its own (``romlN``, ``romhN``); a ``.tap``
(vagrant-moses ``tape.parse_tap``), which has no file listing and is debugged in the datasette."""

from __future__ import annotations

import gzip
import io
import zipfile
from collections.abc import Mapping

import dejennings
from vagrant_moses import cartridge as crt
from vagrant_moses import tape

__all__ = [
    "CRT",
    "TAP",
    "cart_image",
    "cart_lines",
    "cart_spaces",
    "found",
    "is_media",
    "mode",
    "tape_image",
    "windows",
]

#: The kind of a cartridge image and of a tape image.
CRT, TAP = "crt", "tap"
#: The cartridge's windows: ROML from ``$8000``, ROMH from ``$A000`` (``$E000`` in Ultimax).
ROML, ROMH, ROMH_ULTIMAX, WINDOW = 0x8000, 0xA000, 0xE000, 0x2000
#: The CBM80 signature at ``$8004`` the KERNAL's reset looks for, and its two vectors.
CBM80, CBM80_AT, COLD, WARM = b"\xc3\xc2\xcd\x38\x30", 0x8004, 0x8000, 0x8002
#: The 6502's NMI, reset and IRQ vectors, read from ROMH in Ultimax.
VECTORS = ((0xFFFA, "nmi"), (0xFFFC, "reset"), (0xFFFE, "irq"))
#: The mode each pair of EXROM and GAME levels (0 low, active) sets.
MODES = {(1, 1): "off", (0, 1): "8k", (0, 0): "16k", (1, 0): "ultimax"}
#: The keys of the banks the C64 sees at power-up.
START = ("roml0", "romh0")


def is_media(data):
    """Whether ``data`` is a CRT or a TAP image."""
    return bytes(data[:16]).startswith((crt.SIGNATURE, tape.SIGNATURE))


def found(name, data):
    """``[(path, bytes)]`` of the CRT and TAP images ``data`` is or holds through gzip and zip
    nesting, paths joined with ``/`` as vagrant-moses ``media.iter_prgs`` joins them."""
    if isinstance(data, Mapping):
        return []
    data = bytes(data)
    if is_media(data):
        return [(name, data)]
    try:
        if data[:2] == b"\x1f\x8b":
            inner = name[:-3] if name.lower().endswith(".gz") else name
            return found(inner, gzip.decompress(data))
        if data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                return [
                    m
                    for info in zf.infolist()
                    if not info.is_dir()
                    for m in found("%s/%s" % (name, info.filename), zf.read(info))
                ]
    except (OSError, EOFError, zipfile.BadZipFile):
        return []
    return []


def mode(cart):
    """``8k``, ``16k``, ``ultimax`` or ``off``: the mode the header's EXROM and GAME set."""
    return MODES[(int(bool(cart.exrom)), int(bool(cart.game)))]


def windows(cart):
    """``[(key, bank, addr, bytes)]`` of the cartridge's ROM chips, ``key`` ``romlN`` or
    ``romhN``: each at its load address, a 16 KiB chip at ``$8000`` split into ROML and ROMH,
    and ROMH at ``$E000`` when the header sets Ultimax and the chip loads at ``$A000``."""
    high = ROMH_ULTIMAX if mode(cart) == "ultimax" else ROMH
    out = []
    for chip in cart.chips:
        data = bytes(chip.data)
        if chip.kind == crt.RAM or not data:
            continue
        parts = [(chip.addr, data)]
        if chip.addr == ROML and len(data) > WINDOW:
            parts = [(ROML, data[:WINDOW]), (high, data[WINDOW : 2 * WINDOW])]
        for addr, part in parts:
            low = ROML <= addr < ROMH
            if addr == ROMH:
                addr = high
            out.append(("%s%d" % ("roml" if low else "romh", chip.bank), chip.bank, addr, part))
    return out


def _word(img, at):
    if not img.loaded()[at : at + 2].all():
        return None
    return int(img.mem[at]) | int(img.mem[at + 1]) << 8


def _entries(img, ultimax):
    """The entries of a cartridge image: in Ultimax the 6502's vectors in ROMH, else the
    CBM80 cold start (``reset``) and warm start (``nmi``) at ``$8000``."""
    if ultimax:
        named = VECTORS
    else:
        end = CBM80_AT + len(CBM80)
        signed = img.loaded()[CBM80_AT:end].all() and img.mem[CBM80_AT:end].tobytes() == CBM80
        named = ((COLD, "reset"), (WARM, "nmi")) if signed else ()
    for at, why in named:
        target = _word(img, at)
        if target is not None:
            img.entry(target, why)
    return img


def _bank_image(cart, parts):
    img = dejennings.Image()
    for _, _, addr, data in parts:
        img.place(addr, data)
    return _entries(img, mode(cart) == "ultimax")


def cart_image(data):
    """The dejennings ``Image`` of CRT image ``data``: bank 0's chips (:func:`windows`),
    entries from the reset and start vectors, the CRT's bytes as ``crt``, its ``Cartridge`` as
    ``cart``, and its type, mode, EXROM and GAME levels and banks in ``header``.

    Raises:
      dejennings.LoadError: a damaged CRT image.
    """
    try:
        cart = crt.read_crt(data)
    except crt.CrtError as e:
        raise dejennings.LoadError("CRT: %s" % e) from e
    parts = windows(cart)
    img = _bank_image(cart, [p for p in parts if p[1] == 0])
    img.kind, img.crt, img.cart = CRT, bytes(data), cart
    img.header = {
        "name": cart.name,
        "type": crt.HW_TYPES.get(cart.hw_type, "type %d" % cart.hw_type),
        "hw_type": cart.hw_type,
        "mode": mode(cart),
        "exrom": cart.exrom,
        "game": cart.game,
        "banks": {
            key: "$%04X-$%04X" % (addr, addr + len(part) - 1) for key, _, addr, part in parts
        },
    }
    return img


def cart_spaces(img):
    """``{key: (Image, None)}`` as ``FrontEnd.spaces`` gives them: each bank but 0 of a
    cartridge image's chips (:func:`windows`), keyed ``romlN`` or ``romhN``."""
    cart = getattr(img, "cart", None)
    if cart is None:
        return {}
    out = {}
    for part in windows(cart):
        if part[1]:
            out.setdefault(part[0], []).append(part)
    return {key: (_bank_image(cart, parts), None) for key, parts in out.items()}


def _level(v):
    return "high" if v else "low"


def cart_lines(img):
    """``info``'s lines on a cartridge image: its type, mode and banks."""
    h = img.header
    supported = "" if h["hw_type"] in crt.HW_TYPES else ", not run by vagrant-moses"
    out = [
        "cartridge %s (type %d%s) %r" % (h["type"], h["hw_type"], supported, h["name"]),
        "mode      %s (EXROM %s, GAME %s)" % (h["mode"], _level(h["exrom"]), _level(h["game"])),
    ]
    for key, span in h["banks"].items():
        out.append("bank      %-6s %s%s" % (key, span, "  start" if key in START else ""))
    return out


def tape_image(data):
    """The dejennings ``Image`` of TAP image ``data``: nothing placed, the TAP's bytes as
    ``tap``, its version, platform, clock and pulse count in ``header``.

    Raises:
      dejennings.LoadError: a damaged TAP image.
    """
    try:
        tap = tape.parse_tap(data)
    except ValueError as e:
        raise dejennings.LoadError("TAP: %s" % e) from e
    img = dejennings.Image()
    img.kind, img.tap = TAP, bytes(data)
    img.header = {
        "version": tap.version,
        "platform": tap.platform,
        "clock": "NTSC" if tap.video else "PAL",
        "pulses": len(tape.full_waves(tap)),
    }
    return img
