"""Generate the PWA icons (PNG) without image libraries.

PLACEHOLDER ARTWORK: no official ConnectHiveCRM logo file is in the repository, so the icons
are a simple honeycomb mark in the brand colours (orange #FF7900 on white). Replace
public/icons/*.png and public/icons/icon.svg with the approved logo assets when available.

    python scripts/generate-icons.py
"""

import math
import struct
import zlib
from pathlib import Path

ORANGE = (0xFF, 0x79, 0x00)
WHITE = (0xFF, 0xFF, 0xFF)
INK = (0x17, 0x17, 0x17)
OUT = Path(__file__).resolve().parent.parent / "public" / "icons"


def hexagon(cx: float, cy: float, r: float, x: float, y: float) -> bool:
    """Point inside a flat-sided (pointy-top) regular hexagon."""
    dx, dy = abs(x - cx), abs(y - cy)
    w = r * math.sqrt(3) / 2
    return dx <= w and dy <= r - dx / math.sqrt(3)


def pixel(size: int, x: int, y: int, maskable: bool) -> tuple[int, int, int, int]:
    s = size
    px, py = x + 0.5, y + 0.5
    # Rounded square background (full bleed for maskable icons).
    radius = 0 if maskable else s * 0.22
    inside = True
    if radius:
        for cx, cy in ((radius, radius), (s - radius, radius), (radius, s - radius), (s - radius, s - radius)):
            if (px < radius or px > s - radius) and (py < radius or py > s - radius):
                inside = (px - cx) ** 2 + (py - cy) ** 2 <= radius**2 if abs(px - cx) <= radius and abs(py - cy) <= radius else inside
        if (px < radius and py < radius and (px - radius) ** 2 + (py - radius) ** 2 > radius**2) or (
            px > s - radius and py < radius and (px - s + radius) ** 2 + (py - radius) ** 2 > radius**2
        ) or (px < radius and py > s - radius and (px - radius) ** 2 + (py - s + radius) ** 2 > radius**2) or (
            px > s - radius and py > s - radius and (px - s + radius) ** 2 + (py - s + radius) ** 2 > radius**2
        ):
            inside = False
    if not inside:
        return (0, 0, 0, 0)
    scale = 0.30 if maskable else 0.36  # keep the mark inside the maskable safe zone
    r = s * scale
    c = s / 2
    if hexagon(c, c, r, px, py) and not hexagon(c, c, r * 0.62, px, py):
        return (*WHITE, 255)
    if hexagon(c, c, r * 0.36, px, py):
        return (*INK, 255)
    return (*ORANGE, 255)


def png(size: int, maskable: bool) -> bytes:
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            rows.extend(pixel(size, x, y, maskable))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")


def svg() -> str:
    pts = lambda r: " ".join(  # noqa: E731
        f"{50 + r * math.cos(math.radians(a)):.2f},{50 + r * math.sin(math.radians(a)):.2f}" for a in range(-90, 270, 60)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="100" height="100" rx="22" fill="#FF7900"/>'
        f'<polygon points="{pts(36)}" fill="#FFFFFF"/><polygon points="{pts(22.3)}" fill="#FF7900"/>'
        f'<polygon points="{pts(13)}" fill="#171717"/></svg>\n'
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        (OUT / f"icon-{size}.png").write_bytes(png(size, maskable=False))
    (OUT / "maskable-512.png").write_bytes(png(512, maskable=True))
    (OUT / "apple-touch-icon.png").write_bytes(png(180, maskable=True))
    (OUT / "icon.svg").write_text(svg(), encoding="utf-8")
    print("icons written to", OUT)
