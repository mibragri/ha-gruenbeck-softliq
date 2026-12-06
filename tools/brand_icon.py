"""Render the integration's brand icon: an original crystal-and-drop mark, not a manufacturer logo.

Usage: python brand_icon.py <output-dir>   (needs Pillow)
Writes icon.png (256 px) and icon@2x.png (512 px), the sizes Home Assistant expects.
"""

import math
from pathlib import Path
import sys

from PIL import Image, ImageChops, ImageDraw

SIZE = 512
SCALE = 4
TOP, BOTTOM = (77, 208, 196), (0, 121, 107)  # light teal to deep teal


def up(points):
    """Scale points to the oversampled canvas."""
    return [(x * SCALE, y * SCALE) for x, y in points]


def _hexagon(cx=256, cy=256, r=232):
    return [
        (
            cx + r * math.cos(math.radians(60 * i - 90)),
            cy + r * math.sin(math.radians(60 * i - 90)),
        )
        for i in range(6)
    ]


def _drop(cx=256, cy=300, r=96, tip=120):
    arc = [
        (cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
        for a in range(-30, 211, 2)
    ]
    return [(cx, tip), *arc]


def render() -> Image.Image:
    """Draw the icon at the oversampled size."""
    big = SIZE * SCALE
    gradient = Image.new("RGB", (1, big))
    for y in range(big):
        t = y / (big - 1)
        gradient.putpixel(
            (0, y),
            tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM, strict=False)),
        )
    gradient = gradient.resize((big, big))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).polygon(up(_hexagon()), fill=255)
    hole = Image.new("L", (big, big), 0)
    ImageDraw.Draw(hole).polygon(up(_drop()), fill=255)
    mask = ImageChops.subtract(mask, hole)
    icon = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    icon.paste(gradient, (0, 0), mask)
    return icon.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    """Write icon.png and icon@2x.png."""
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    icon = render()
    icon.save(target / "icon@2x.png", optimize=True)
    icon.resize((256, 256), Image.LANCZOS).save(target / "icon.png", optimize=True)


if __name__ == "__main__":
    main()
