"""Small copies of large photographs, made with what the image already has.

A gallery that serves originals is not a gallery: twelve 4 MB photographs over
a hotel wifi is a minute of blank squares, and the phone decodes 150 megapixels
to draw a grid of thumbnails.

**No imaging library is added for this.** `djpeg`/`cjpeg` are already in the
image (they arrived with `jpegtran` for the PDF kit), and `djpeg -scale N/8`
downscales **in the DCT domain** — it decodes fewer coefficients rather than
decoding everything and throwing pixels away. That is both faster than a
resize and better looking, and it costs nothing new in an internet-facing
container.

What cannot be done here, stated rather than faked:

* **HEIC** needs libheif, which is not present. The file is stored and served
  untouched; the grid shows a labelled tile instead of a picture.
* **Video** needs a frame grab, i.e. ffmpeg — 100 MB of parsers for every
  container format ever made, in the one container the internet can reach. The
  tile is labelled and the file plays when tapped.
* **PNG** is decoded by hand (they are screenshots here, not photographs) and
  handed to `cjpeg` as a PPM. Subsampled by striding rather than averaged: a
  box filter in pure Python over a 4000px screenshot is seconds of CPU, and
  nobody has ever noticed the difference at 250px.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

# Longest edge, in pixels. The grid draws at 115 CSS px on a phone, so 320
# covers a 2x screen; the preview is a full-screen view on the same screen.
# Bumped whenever the pipeline changes what the pixels look like. It is part
# of the cache filename, so a change invalidates every stale copy by itself.
#
# **This is why it exists:** rotation was added while thumbnails made before it
# were already on disk, and a cached copy is never regenerated — so the same
# photograph showed sideways in the grid and upright in the viewer, which is
# indistinguishable from a bug in the rotation code. v2 = Exif orientation
# applied.
VERSION = 2

SIZES = {"thumbnail": 320, "preview": 1600}
QUALITY = {"thumbnail": 72, "preview": 82}

JPEG = (".jpg", ".jpeg")
RENDERABLE = JPEG + (".png",)


def can_render(name: str) -> bool:
    return Path(name).suffix.lower() in RENDERABLE


def make(source: Path, dest: Path, size: str = "thumbnail") -> Path | None:
    """Write a small JPEG copy of `source` at `dest`. None if it cannot be made."""
    target = SIZES.get(size, SIZES["thumbnail"])
    quality = QUALITY.get(size, 75)
    suffix = source.suffix.lower()
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if suffix in JPEG:
            ppm = _jpeg_ppm(source, target)
        elif suffix == ".png":
            ppm = _png_ppm(source, target)
        else:
            return None
        if not ppm:
            return None
        out = subprocess.run(["cjpeg", "-quality", str(quality), "-optimize"],
                             input=ppm, capture_output=True, timeout=60)
        if out.returncode != 0 or not out.stdout:
            return None
        dest.write_bytes(out.stdout)
        return dest
    except (OSError, subprocess.SubprocessError):
        return None


# Exif orientation -> the jpegtran transform that makes the pixels match the
# tag. Done with jpegtran rather than in Python because it is lossless, it is C,
# and rotating a 12-megapixel image a pixel at a time in an interpreter is
# seconds of CPU per photograph.
TRANSFORMS = {
    2: ["-flip", "horizontal"], 3: ["-rotate", "180"],
    4: ["-flip", "vertical"], 5: ["-transpose"],
    6: ["-rotate", "90"], 7: ["-transverse"], 8: ["-rotate", "270"],
}


def _jpeg_ppm(source: Path, target: int) -> bytes | None:
    """Decode at the smallest DCT scale that still covers `target` pixels.

    Orientation is applied first, because a thumbnail carries no Exif of its
    own: the browser honours the tag on an original and has nothing to honour
    on a re-encoded copy, so the rotation has to be baked into the pixels.
    """
    if not shutil.which("djpeg"):
        return None
    from . import exif
    meta = exif.read(source.read_bytes()[:65536])
    longest = max(meta.get("width") or 0, meta.get("height") or 0)
    scale = "8/8"
    if longest:
        for n in range(1, 9):
            if longest * n / 8 >= target:
                scale = f"{n}/8"
                break

    data = source.read_bytes()
    transform = TRANSFORMS.get(meta.get("orientation") or 1)
    if transform and shutil.which("jpegtran"):
        # -trim: a lossless rotation of a size that is not a multiple of the
        # MCU leaves a sliver of undefined edge pixels otherwise.
        turned = subprocess.run(["jpegtran", "-copy", "none", "-trim", *transform],
                                input=data, capture_output=True, timeout=60)
        if turned.returncode == 0 and turned.stdout:
            data = turned.stdout
    out = subprocess.run(["djpeg", "-scale", scale, "-ppm"],
                         input=data, capture_output=True, timeout=60)
    return out.stdout if out.returncode == 0 and out.stdout else None


def _png_ppm(source: Path, target: int) -> bytes | None:
    data = source.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width = height = depth = colour = None
    idat = bytearray()
    palette = b""
    i = 8
    while i + 8 <= len(data):
        (length,) = struct.unpack_from(">I", data, i)
        tag = data[i + 4:i + 8]
        body = data[i + 8:i + 8 + length]
        if tag == b"IHDR":
            width, height, depth, colour = struct.unpack_from(">IIBB", body, 0)
            if struct.unpack_from(">B", body, 12)[0] != 0:   # interlaced
                return None
        elif tag == b"PLTE":
            palette = body
        elif tag == b"IDAT":
            idat += body
        elif tag == b"IEND":
            break
        i += 12 + length
    if not width or depth != 8 or colour not in (0, 2, 3, 6):
        return None
    channels = {0: 1, 2: 3, 3: 1, 6: 4}[colour]
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    rows = _unfilter(raw, width, height, stride, channels)
    step = max(1, min(width // target if target < width else 1,
                      height // target if target < height else 1) or 1)
    out = bytearray(f"P6\n{len(range(0, width, step))} "
                    f"{len(range(0, height, step))}\n255\n".encode())
    for y in range(0, height, step):
        row = rows[y]
        for x in range(0, width, step):
            at = x * channels
            if colour == 3:
                p = row[at] * 3
                out += palette[p:p + 3] or b"\x00\x00\x00"
            elif channels == 1:
                out += bytes((row[at], row[at], row[at]))
            else:
                out += row[at:at + 3]
    return bytes(out)


def _unfilter(raw: bytes, width: int, height: int, stride: int,
              channels: int) -> list[bytearray]:
    rows: list[bytearray] = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        if pos >= len(raw):
            break
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc
                                      else (b if pb <= pc else c))) & 0xFF
        rows.append(line)
        prev = line
    while len(rows) < height:
        rows.append(bytearray(stride))
    return rows
