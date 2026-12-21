"""Typography for the illustrated debugger walkthroughs."""

import os
from functools import lru_cache
from pathlib import Path

from PIL import ImageDraw, ImageFont

WHITE = "#f5f6ff"


@lru_cache
def font(size, mono):
    face = "DejaVuSansMono" if mono else "DejaVuSans-Bold"
    return ImageFont.truetype(str(Path(os.getenv("DEJAVU", ".")) / f"{face}.ttf"), size)


def label(canvas, x, y, text, colour=WHITE, size=18, mono=True):
    ImageDraw.Draw(canvas).text((x, y), text, colour, font=font(size, mono), anchor="lt")
