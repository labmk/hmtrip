"""The app icon: a trip-blue aeroplane on white, drawn in code.

A PWA needs real PNGs — 192, 512 and an Apple touch icon — and this image has
no image toolchain: no Pillow, no ImageMagick, deliberately, because it is
reachable from the internet and every package is attack surface. Writing a PNG
is zlib and a header, so the icon is drawn here rather than committed as a
binary nobody can diff.

**The plane is filled from the same outline the timeline uses for a flight**, so
the home screen and the cards agree. It is not the ✈ character: DejaVu has that
glyph inside the runtime image but not on a developer machine, and an icon that
renders differently depending on where it was built is an icon that will one day
be a grey box.
"""
from __future__ import annotations

import struct
import zlib

# White ground, blue plane: every HM app icon is a drawing on a white
# square with one colour (hmkit design/webapp.md §3); a blue tile stood out as another family's.
BG = (255, 255, 255)
FG = (26, 95, 180)          # the transport tone the flight cards use

# The flight glyph in a 24x24 box, as a polygon: the same silhouette as the
# inline SVG in `ui.ICONS`, with its one small arc (the nose) flattened, which
# is invisible at 40px on a home screen.
PLANE = [
    (21, 16), (21, 14), (13, 9), (13, 3.5), (12.4, 2.4), (11.5, 2.0), (10.6, 2.4),
    (10, 3.5), (10, 9), (2, 14), (2, 16), (10, 13.5), (10, 19), (8, 20.5),
    (8, 22), (11.5, 21), (15, 22), (15, 20.5), (13, 19), (13, 13.5),
]


def _png(width: int, height: int, pixels: bytearray) -> bytes:
    def chunk(tag: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))

    raw = bytearray()
    stride = width * 3
    for row in range(height):
        raw.append(0)                       # filter: none
        raw += pixels[row * stride:(row + 1) * stride]
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def _fill(px: bytearray, size: int, points: list[tuple[float, float]],
          colour: tuple[int, int, int], samples: int = 4) -> None:
    """Scanline fill with anti-aliased edges.

    Coverage is accumulated per pixel and composited ONCE. Blending each sample
    straight into the buffer looks equivalent and is not: three passes at a
    third opacity reach 70% of the colour, never 100%, so the first version
    drew a pale blue aeroplane instead of a white one.
    """
    n = len(points)
    cover = [0.0] * (size * size)
    for py in range(size):
        for sy in range(samples):
            y = py + (sy + 0.5) / samples
            crossings = []
            for i in range(n):
                x0, y0 = points[i]
                x1, y1 = points[(i + 1) % n]
                if (y0 <= y < y1) or (y1 <= y < y0):
                    crossings.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
            crossings.sort()
            for i in range(0, len(crossings) - 1, 2):
                a, b = crossings[i], crossings[i + 1]
                for x in range(max(0, int(a)), min(size, int(b) + 1)):
                    covered = min(b, x + 1) - max(a, x)
                    if covered > 0:
                        cover[py * size + x] += min(1.0, covered) / samples
    for i, weight in enumerate(cover):
        if weight <= 0:
            continue
        weight = min(1.0, weight)
        idx = i * 3
        for c in range(3):
            px[idx + c] = round(px[idx + c] + (colour[c] - px[idx + c]) * weight)


_cache: dict[int, bytes] = {}
_digests: dict[int, str] = {}


def png(size: int) -> bytes:
    """The icon at this size, drawn once per process."""
    if size not in _cache:
        _cache[size] = render(size)
    return _cache[size]


def digest(size: int) -> str:
    """A short content hash, for the filename.

    **iOS caches a home-screen icon by URL and does not let go.** Re-adding the
    app after changing the artwork gives you the old picture forever, because
    the URL never changed — which is exactly what happened here, and what hmtree
    already solved the same way. A hash in the name makes a changed icon a
    changed URL, so there is nothing to invalidate.
    """
    import hashlib
    if size not in _digests:
        _digests[size] = hashlib.sha256(png(size)).hexdigest()[:8]
    return _digests[size]


def render(size: int = 192) -> bytes:
    """A square icon: a trip-blue plane, tilted, on white."""
    px = bytearray()
    for _ in range(size * size):
        px += bytes(BG)

    # Scale the 24x24 outline into the icon with a margin, and tilt it the way
    # the ✈ emoji sits — a plane pointing straight up reads as an arrow.
    import math
    pad = size * 0.19
    scale = (size - 2 * pad) / 24.0
    angle = math.radians(45)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    cx = cy = size / 2
    placed = []
    for x, y in PLANE:
        dx, dy = (x - 12) * scale, (y - 12) * scale
        placed.append((cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a))
    _fill(px, size, placed, FG)
    return _png(size, size, px)
