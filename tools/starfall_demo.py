"""Render the README APNG from native Starfall captures."""

import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from tqdm import tqdm
from vagrant_moses import raster, video

from jennings_handler.display import PALETTE
from jennings_handler.load import load
from jennings_handler.session import Session
from tools.starfall import ENTRY, build

MINT, GOLD, BLUE = "#69f5ca", "#ffca75", "#9aafff"
WHITE, DIM, BG = "#f5f6ff", "#afbad3", "#0b1020"
ROOT = Path("build/starfall")


@lru_cache
def font(size, mono):
    face = "DejaVuSansMono" if mono else "DejaVuSans-Bold"
    return ImageFont.truetype(str(Path(os.getenv("DEJAVU", ".")) / f"{face}.ttf"), size)


def label(canvas, x, y, text, colour=WHITE, size=18, mono=True):
    ImageDraw.Draw(canvas).text((x, y), text, colour, font=font(size, mono), anchor="lt")


def capture(path, labels):
    img = load(str(path))
    img.entry(ENTRY, "entry")
    session = Session.from_image(img)
    for _ in tqdm(range(32), desc=path.name):
        frame = video.render(raster.capture(session.m, 3, session.roms[0xD000]))
        y, x = np.argwhere(frame.sources["sprite_x"][0] == raster.VIC)[0]
        sources = frame.pixel(int(x), int(y))["sources"]
        pos = sources["sprite_x"]
        if pos["writer"]["pc"] != labels["writer"]:
            raise ValueError("Unexpected sprite writer")
        yield (
            Image.fromarray(PALETTE[frame.pixels]).resize((640, 400), Image.Resampling.NEAREST),
            pos["value"],
            session.m.ram[labels["note"] + 1],
            sources["sprite"]["address"],
        )


def tiles(values, width, height):
    return Image.fromarray(values).resize((width, height), Image.Resampling.NEAREST)


def panel(phase, title, view, memory, initial, rows, caption):
    canvas = Image.new("RGB", (1104, 574), BG)
    draw = ImageDraw.Draw(canvas)
    label(canvas, 28, 22, "JENNINGS / 64", MINT, 19)
    label(canvas, 242, 17, title, WHITE, 28, False)
    label(canvas, 1008, 22, f"0{phase} / 06", DIM, 16)
    canvas.paste(view, (28, 74))
    draw.rectangle((692, 74, 1076, 473), "#151e34")
    label(canvas, 718, 96, "64 KiB RAM    /    $0000–FFFF", BLUE, 17)
    changed = (memory != initial).reshape(16, 64, 64).any(axis=2)
    grid = np.where(changed[:, :, None], [105, 245, 202], [49, 64, 98]).astype(np.uint8)
    canvas.paste(tiles(grid, 320, 80), (720, 130))
    for x in range(720, 1040, 5):
        draw.line((x, 130, x, 209), "#151e34")
    for y in range(130, 210, 5):
        draw.line((720, y, 1039, y), "#151e34")
    label(canvas, 718, 224, "Changed since load", MINT, 15)
    for index, (text, colour) in enumerate(rows):
        label(canvas, 718, 274 + index * 38, text, colour, 18)
    label(canvas, 28, 503, caption, WHITE, 21, False)
    for i in range(6):
        draw.rectangle((28 + i * 176, 551, 195 + i * 176, 554), MINT if i < phase else "#263451")
    return canvas


def compare(original, patched):
    view = Image.new("RGB", (640, 400), BG)
    for y, data, text, ink in (
        (0, original, "01  ORIGINAL", MINT),
        (200, patched, "03  PATCHED", GOLD),
    ):
        image, x, _, _ = data
        label(view, 0, y + 4, f"{text}     $D000 = ${x:02X}", ink, 16)
        view.paste(image.crop((0, 194, 640, 354)), (0, y + 30))
    return view


def animate():
    sym, ram = build(ROOT)
    original = list(capture(ROOT / "recovered.prg", sym))
    patched = list(capture(ROOT / "patched.prg", sym))
    packed = (ROOT / "packed.prg").read_bytes()
    body = (ROOT / "recovered.prg").read_bytes()[2:]
    images, delays = [], []

    def add(ms, phase, title, view, rows, caption, memory=ram[-1]):
        images.append(panel(phase, title, view, memory, ram[0], rows, caption))
        delays.append(ms)

    for image, _, _, _ in original[:16]:
        add(
            135,
            1,
            "Inside Starfall",
            image,
            [
                ("packed.prg", MINT),
                (f"{len(packed)} bytes on disk", WHITE),
                ("Exomizer SFX", BLUE),
                (packed[2:11].hex(" ").upper(), DIM),
                (packed[11:20].hex(" ").upper(), DIM),
            ],
            "Which instruction sets the ship’s speed?",
            ram[0],
        )
    for memory in ram:
        data = memory[ENTRY : ENTRY + len(body)].reshape(-1, 32)
        view = Image.new("RGB", (640, 400), "#11182c")
        label(view, 22, 20, f"DESTINATION    $2000–${ENTRY+len(body)-1:04X}", MINT)
        pixels = np.stack((data // 3, data, data // 2 + 80), axis=2)
        view.paste(tiles(pixels, 592, 308), (22, 64))
        add(
            145,
            2,
            "Unpack in RAM",
            view,
            [
                ("Debugger replay", BLUE),
                ("Break at $2000", WHITE),
                ("", DIM),
                ("Each tile is one byte", MINT),
                ("Brightness tracks value", DIM),
            ],
            "Replay the loader up to the first instruction of the game.",
            memory,
        )
    for image, _, note, _ in original[:24]:
        add(
            155,
            3,
            "Code that rewrites itself",
            image,
            [
                (f"${sym['irq']:04X}   Raster IRQ", BLUE),
                (f"${sym['tickread']:04X}   LAX ${sym['ticks']:04X}", WHITE),
                (f"${sym['modify']:04X}   SAX ${sym['note']+1:04X}", GOLD),
                (f"${sym['note']:04X}   LDX #${note:02X}", MINT),
                ("        LDA tune,X", WHITE),
            ],
            "The SID player uses undocumented LAX and SAX to change the next LDX operand.",
        )
    image, x, _, address = original[15]
    marked = image.copy()
    left = 2 * (x - 24)
    ImageDraw.Draw(marked).rectangle((left - 6, 270, left + 54, 326), outline=GOLD, width=3)
    add(
        3200,
        4,
        "Trace the ship",
        marked,
        [
            (f"Sprite 0   /   ${address:04X}", BLUE),
            (f"VIC-II  $D000 = ${x:02X}", MINT),
            (f"${sym['writer']:04X}   STA $D000", GOLD),
            ("", WHITE),
            (f"${sym['speed']:04X}   ADC #$01", WHITE),
        ],
        "Follow the sprite’s X register to its writer, then back to the addition.",
    )
    for a, b in zip(original, patched):
        add(
            155,
            5,
            "Change one byte",
            compare(a, b),
            [
                (f"Operand at ${sym['speed']+1:04X}", BLUE),
                ("69 01    ADC #$01", MINT),
                ("69 03    ADC #$03", GOLD),
                ("", WHITE),
                ("Same joystick input", DIM),
            ],
            "The patched ship advances three pixels per interrupt. Watch the lower flight path.",
        )
    add(
        3300,
        6,
        "Reassemble the original",
        original[-1][0],
        [
            ("recovered.prg", BLUE),
            ("dis --source --check", WHITE),
            ("recovered.a", WHITE),
            (f"{len(body)} / {len(body)} bytes match", MINT),
            ("ACME round trip passed", MINT),
        ],
        "The recovered source rebuilds the entire game payload before its first IRQ.",
    )
    images[0].save(
        "docs/starfall.png", save_all=True, append_images=images[1:], duration=delays, loop=0
    )


if __name__ == "__main__":
    animate()
