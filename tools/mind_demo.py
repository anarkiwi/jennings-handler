"""Trace A Mind Is Born and illustrate the verified events without embedding the program."""

import json
from pathlib import Path

from fixturecache import Cache, Entry
from PIL import Image, ImageDraw
from tqdm import tqdm

from tools.demo_art import WHITE, label
from tools.mind_trace import cli_output, collect

ROOT = Path("build/mind")
PRG = Entry(
    "7da29c8eed5acc39c5a1d3f0d40f5057c516cb6d2a04a18b15d71e6f8903f1f5",
    "a_mind_is_born.prg",
    ("https://hd0.linusakesson.net/files/a_mind_is_born.prg",),
)
BG, PANEL, GRID = "#0b1020", "#151e34", "#314264"
MINT, GOLD, BLUE, DIM = "#69f5ca", "#ffca75", "#9aafff", "#afbad3"


def acquire(root):
    cached = Cache(root / "cache").resolve(PRG)
    path = root / PRG.filename
    path.write_bytes(cached.read_bytes())
    return path


def pixel(path, png=None):
    """Require agreement on the frame, fetch, register state and actual bus writers."""
    args = [str(path), "--frames", "6", "--json"]
    options = ["--png", str(png)] if png else []
    display = json.loads(cli_output("display", *args, "--pixel", "16", "4", *options))
    view = dict(display["pixels"][0], frame=display["frame"])
    why = json.loads(cli_output("why", *args, "pixel:16,4"))["pixel"]
    glyph = view["sources"]["charset"]
    if view != why or not 0x100 <= glyph["address"] < 0x200 or glyph["writer"]["pc"] != 0xDA:
        raise ValueError("Expected matching stack glyph evidence from display and why")
    return view


def _page(title, step, caption):
    im = Image.new("RGB", (1120, 600), BG)
    label(im, 42, 30, "JENNINGS / 64", MINT, 19)
    label(im, 260, 30, "A MIND IS BORN   /   LINUS ÅKESSON", DIM, 19)
    label(im, 985, 30, f"0{step} / 05", BLUE, 19)
    label(im, 40, 83, title, WHITE, 39, False)
    label(im, 42, 511, caption, WHITE, 22, False)
    draw = ImageDraw.Draw(im)
    for n in range(5):
        draw.rectangle((42 + 209 * n, 562, 240 + 209 * n, 566), MINT if n < step else GRID)
    return im


def _grid(im, marks, base=0):
    draw = ImageDraw.Draw(im)
    for i in range(256):
        x, y = 94 + i % 16 * 19, 162 + i // 16 * 19
        if not i % 64:
            label(im, 30, y, f"${base+i:04X}", DIM, 15)
        draw.rectangle((x, y, x + 15, y + 15), marks.get(i, GRID))


def _row(im, y, name, value, ink=MINT):
    label(im, 450, y, name, DIM, 20)
    label(im, 698, y - 3, value, ink, 25)


def opening(data):
    move = data["relocation"]
    for n in range(17):
        im = _page(
            "What can 256 bytes hide?",
            1,
            "The source reassembles exactly. Running it reveals the instructions.",
        )
        end = move["target"] + move["length"]
        marks = dict.fromkeys(range(end - n * move["length"] // 16, end), BLUE)
        if not n:
            marks = dict.fromkeys(range(data["size"] - data["loaded"]), GOLD)
        _grid(im, marks)
        label(im, 94, 472, "ZERO PAGE" if n else "FILE OFFSETS", BLUE if n else GOLD, 16)
        _row(im, 180, "PRG", f"{data['loaded']} bytes + header", GOLD)
        _row(im, 245, "BASIC SYS", f"${data['entry']:04X}")
        _row(im, 310, "Static", f"{data['static']} instructions")
        if n:
            _row(im, 375, "After 6 frames", f"{data['observed']} instructions", BLUE)
            label(
                im,
                450,
                438,
                f"${move['source']:04X} → ${move['target']:04X}"
                f"   {move['length']} bytes   /   JMP ${move['entry']:04X}",
                MINT,
                20,
            )
        yield im, 1650 if n in (0, 16) else 90


def stack(data):
    point = data["pixel"]
    glyph = point["sources"]["charset"]
    addr = glyph["address"]
    for n in range(9):
        im = _page(
            "The stack doubles as a font",
            2,
            "The VIC-II reads character graphics from bytes pushed by the CPU.",
        )
        _grid(im, {addr - 256: GOLD}, 256)
        _row(im, 177, "Stack write", f"${glyph['writer']['pc']:04X}   PHA")
        _row(im, 245, "Glyph byte", f"${addr:04X}   =   ${glyph['value']:02X}", GOLD)
        for i, bit in enumerate(f"{glyph['value']:08b}"):
            x = 452 + 72 * i
            ImageDraw.Draw(im).rectangle(
                (x, 307, x + 61, 368), MINT if i < n and bit == "1" else GRID
            )
            if i < n:
                label(im, x + 22, 325, bit, BG if bit == "1" else WHITE, 25)
        _row(
            im,
            421,
            f"Pixel ({point['x']},{point['y']})",
            f"colour {point['colour']}   /   frame {point['frame']}",
            BLUE,
        )
        yield im, 2600 if n == 8 else 190


def split(data):
    seed = data["seed"]
    vic, sid = data["chips"]
    delta = sid["cycle"] - vic["cycle"]
    for n in range(25):
        im = _page(
            "One byte, two chips",
            3,
            "The same byte sets a background colour and shapes the melody’s pulse wave.",
        )
        draw = ImageDraw.Draw(im)
        for i, (name, field) in enumerate(
            (("SEED", "initial"), ("SRE $14", "shifted"), ("STA $14", "stored"))
        ):
            x = 44 + 175 * i
            ink = MINT if n >= i * 4 else GRID
            label(im, x, 236, name, DIM, 20)
            label(im, x, 285, f"${seed[field]:02X}", ink, 51, False)
            if i < 2:
                label(im, x + 124, 296, "→", DIM, 26)
        label(
            im,
            44,
            393,
            f"A = ${seed['before']:02X} XOR ${seed['shifted']:02X} = ${seed['after']:02X}",
            MINT if n >= 8 else DIM,
            22,
        )
        for i, (chip, name, role, ink) in enumerate(
            ((vic, "VIC-II", "Background 2", GOLD), (sid, "SID", "Voice 2 pulse width", BLUE))
        ):
            y = 220 + 162 * i
            points = [(512, 310), (587, 310), (587, y), (668, y)]
            draw.line(points, GRID, 4)
            progress = min(1, max(0, (n - 8 - i * 6) / 8))
            if progress:
                stop = progress * (len(points) - 1)
                k = int(stop)
                a, b = points[k], points[min(k + 1, 3)]
                pos = tuple(round(u + (v - u) * (stop - k)) for u, v in zip(a, b))
                draw.line(points[: k + 1] + [pos], ink, 4)
                draw.ellipse((pos[0] - 7, pos[1] - 7, pos[0] + 7, pos[1] + 7), ink)
            draw.rounded_rectangle((670, y - 63, 1076, y + 63), 12, PANEL)
            label(im, 694, y - 40, f"{name}   ${chip['address']:04X}", ink, 25, False)
            label(im, 694, y + 13, role, DIM, 20)
            if progress == 1:
                label(im, 962, y - 39, f"${chip['value']:02X}", ink, 30)
        if n >= 22:
            label(im, 693, 462, f"Writes separated by {delta} cycles", WHITE, 18)
        yield im, 2300 if n == 24 else 220


def rewrite(data):
    read = data["read"]
    for n, op in enumerate(data["opcodes"]):
        im = _page(
            "One address, three instructions",
            4,
            "The IRQ store at $007A rewrites the opcode. The operand stays fixed at $C3.",
        )
        label(im, 50, 180, f"${read['address']:04X}       ${read['address']+1:04X}", DIM, 23)
        for i, key in enumerate(("opcode", "operand")):
            x = 46 + i * 168
            ink = (GOLD, BLUE)[i]
            ImageDraw.Draw(im).rounded_rectangle((x, 224, x + 142, 349), 13, ink)
            label(im, x + 30, 258, f"{op[key]:02X}", BG, 56, False)
        label(im, 49, 392, "OPCODE      OPERAND", DIM, 22)
        for i, row in enumerate(data["opcodes"][: n + 1]):
            y = 180 + i * 105
            label(im, 480, y, f"{i+1:02}   {row['text']}", MINT if i == n else DIM, 34, False)
            label(im, 552, y + 47, f"CPU cycle {row['cycle']:,}", DIM, 18)
        yield im, 2450


def close(data):
    read = data["read"]
    offsets = (0x14, read["address"])
    im = _page(
        "Code is data, too",
        5,
        "The graphics loop also reads the opcode as a mask when building the screen.",
    )
    _grid(im, {offsets[0]: MINT, offsets[1]: GOLD})
    _row(im, 180, "$0014", "Colour + pulse width")
    _row(im, 260, f"${offsets[1]:04X}", "Opcode + mask", GOLD)
    _row(im, 340, "Read by", f"${read['pc']:04X}   ORA ${read['address']:02X}", GOLD)
    _row(im, 420, "ACME check", f"{data['size']} bytes match", BLUE)
    yield im, 4000


def animate(data, output):
    images, times = [], []
    for scene in tqdm((opening, stack, split, rewrite, close), desc="Rendering", unit="scene"):
        for image, ms in scene(data):
            images.append(image)
            times.append(ms)
    images[0].save(output, save_all=True, append_images=images[1:], duration=times, loop=0)


def main():
    path = acquire(ROOT)
    data = collect(path)
    data["pixel"] = pixel(path, ROOT / "frame.png")
    (ROOT / "trace.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    animate(data, Path("docs/mind.png"))


if __name__ == "__main__":
    main()
