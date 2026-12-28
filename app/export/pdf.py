"""A very small PDF writer — enough for the emergency kit, and nothing more.

Hand-rolled rather than pulled from PyPI on purpose. This image is reachable
from the internet, its Dockerfile says every package is attack surface, and the
alternatives are heavy: WeasyPrint drags in the pango/cairo stack, a headless
browser is 300 MB of renderer. What is actually needed here is text in a column
and images on pages, which is a few hundred lines of stdlib.

**The font is embedded, and it has to be.** The base-14 fonts every PDF reader
carries are WinAnsi — no `→`, no Cyrillic — and this family travels where the
station names are not Latin-1 (the image ships tesseract-rus for that reason).
So DejaVuSans goes in as a CID font with Identity-H encoding, which costs ~750 KB
per kit and buys every script the font covers. It is **not subsetted**: rebuilding
`loca`/`glyf` correctly is a lot of fiddly code to save half a megabyte in a file
that already carries scanned boarding passes.

A `ToUnicode` CMap is written alongside. Without it the pages render perfectly
and every viewer's *search* and copy-paste return gibberish — which in an
emergency kit is worth more than it costs to add.

Deliberately absent: no bold font (emphasis is faux-bold via text render mode 2,
saving a second embedded font), no line breaking beyond simple word wrap, no
tables, no colour management.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

A4 = (595.28, 841.89)

# Where to look for a Unicode TrueType face. DejaVu is what the runtime image
# has (Qt drags it in for kitinerary); the rest are so the kit can also be built
# on a developer machine. **TrueType only** — an .otf is CFF-flavoured and needs
# a completely different embedding path, so a font list that quietly included
# one would fail at render time rather than here.
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
)


def find_font() -> Path:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return Path(path)
    raise FileNotFoundError(
        "no embeddable TrueType font found; the kit needs one for accented and "
        "non-Latin place names — install fonts-dejavu-core")


class Font:
    """Just enough TrueType to place glyphs and measure them."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        tables = self._tables()
        head = tables["head"]
        self.units = struct.unpack(">H", self.data[head + 18:head + 20])[0]
        hhea = tables["hhea"]
        num_h = struct.unpack(">H", self.data[hhea + 34:hhea + 36])[0]
        self.num_glyphs = struct.unpack(
            ">H", self.data[tables["maxp"] + 4:tables["maxp"] + 6])[0]
        self._advances = self._hmtx(tables["hmtx"], num_h)
        self._cmap = self._parse_cmap(tables["cmap"])
        # Vertical metrics for a sane default leading.
        asc, desc = struct.unpack(">hh", self.data[hhea + 4:hhea + 8])
        self.ascent = asc * 1000 / self.units
        self.descent = desc * 1000 / self.units

    def _tables(self) -> dict[str, int]:
        n = struct.unpack(">H", self.data[4:6])[0]
        out = {}
        for i in range(n):
            off = 12 + i * 16
            tag = self.data[off:off + 4].decode("latin-1")
            out[tag] = struct.unpack(">I", self.data[off + 8:off + 12])[0]
        return out

    def _hmtx(self, off: int, num_h: int) -> list[int]:
        adv = []
        for i in range(num_h):
            adv.append(struct.unpack(">H", self.data[off + i * 4:off + i * 4 + 2])[0])
        # Glyphs past numberOfHMetrics all share the last advance — that is how
        # monospaced tails are stored, and forgetting it makes CJK-ish fonts
        # measure as zero-width.
        while len(adv) < self.num_glyphs:
            adv.append(adv[-1] if adv else 0)
        return adv

    def _parse_cmap(self, off: int) -> dict[int, int]:
        n = struct.unpack(">H", self.data[off + 2:off + 4])[0]
        best = None
        for i in range(n):
            rec = off + 4 + i * 8
            pid, eid, sub = struct.unpack(">HHI", self.data[rec:rec + 8])
            if (pid, eid) in ((3, 10), (3, 1), (0, 4), (0, 3)):
                fmt = struct.unpack(">H", self.data[off + sub:off + sub + 2])[0]
                if fmt in (4, 12):
                    # Prefer format 12: it reaches past the BMP.
                    if best is None or fmt == 12:
                        best = (fmt, off + sub)
        if best is None:
            return {}
        fmt, base = best
        return self._cmap4(base) if fmt == 4 else self._cmap12(base)

    def _cmap4(self, base: int) -> dict[int, int]:
        seg2 = struct.unpack(">H", self.data[base + 6:base + 8])[0]
        seg = seg2 // 2
        ends = base + 14
        starts = ends + seg2 + 2
        deltas = starts + seg2
        ranges = deltas + seg2
        out: dict[int, int] = {}
        for i in range(seg):
            end = struct.unpack(">H", self.data[ends + i * 2:ends + i * 2 + 2])[0]
            start = struct.unpack(">H", self.data[starts + i * 2:starts + i * 2 + 2])[0]
            delta = struct.unpack(">h", self.data[deltas + i * 2:deltas + i * 2 + 2])[0]
            ro = struct.unpack(">H", self.data[ranges + i * 2:ranges + i * 2 + 2])[0]
            if start == 0xFFFF:
                continue
            for c in range(start, end + 1):
                if ro == 0:
                    gid = (c + delta) & 0xFFFF
                else:
                    addr = ranges + i * 2 + ro + (c - start) * 2
                    if addr + 2 > len(self.data):
                        continue
                    gid = struct.unpack(">H", self.data[addr:addr + 2])[0]
                    if gid:
                        gid = (gid + delta) & 0xFFFF
                if gid:
                    out[c] = gid
        return out

    def _cmap12(self, base: int) -> dict[int, int]:
        n = struct.unpack(">I", self.data[base + 12:base + 16])[0]
        out: dict[int, int] = {}
        for i in range(n):
            rec = base + 16 + i * 12
            start, end, gid = struct.unpack(">III", self.data[rec:rec + 12])
            for c in range(start, min(end, start + 0x10000) + 1):
                out[c] = gid + (c - start)
        return out

    def gid(self, ch: str) -> int:
        return self._cmap.get(ord(ch), 0)

    def width(self, ch: str) -> float:
        """Advance in 1/1000 em, the unit PDF text space uses."""
        g = self.gid(ch)
        adv = self._advances[g] if g < len(self._advances) else 0
        return adv * 1000 / self.units

    def measure(self, text: str, size: float) -> float:
        return sum(self.width(c) for c in text) * size / 1000

    def supports(self, ch: str) -> bool:
        return ch in ("\n", "\t") or self.gid(ch) != 0


@dataclass
class Image:
    """A ready-to-embed raster: bytes already in a filter PDF understands."""
    name: str
    width: int
    height: int
    data: bytes
    filter: str          # DCTDecode (JPEG passthrough) or FlateDecode
    colorspace: str      # DeviceRGB / DeviceGray / DeviceCMYK
    bpc: int = 8


@dataclass
class Page:
    width: float
    height: float
    ops: list[str] = field(default_factory=list)
    # Images are recorded here only so the page can declare them as resources;
    # WHERE they are painted is an entry in `ops`, in the order they were
    # placed. Collecting the draws separately and appending them at write time
    # meant every image painted last — the basemap tiles went straight over the
    # route and the markers, and the map came out as an empty map.
    images: list[Image] = field(default_factory=list)


class Pdf:
    def __init__(self, font: Font):
        self.font = font
        self.pages: list[Page] = []
        self.used: set[str] = set()

    # --- page building ---------------------------------------------------
    def page(self, width: float = A4[0], height: float = A4[1]) -> Page:
        p = Page(width, height)
        self.pages.append(p)
        return p

    def text(self, page: Page, x: float, y: float, s: str, size: float = 10,
             bold: bool = False, grey: float = 0.0) -> None:
        """Draw one line. `y` is a normal top-down coordinate — PDF's origin is
        bottom-left, which is a bug factory in layout code, so it is flipped
        here once instead of at every call site."""
        s = "".join(c if self.font.supports(c) else "?" for c in s)
        self.used.update(s)
        hexed = "".join(f"{self.font.gid(c):04X}" for c in s)
        # Text render mode 2 = fill then stroke: a passable bold without
        # embedding a second 750 KB font file.
        emph = "0.3 w 2 Tr" if bold else "0 Tr"
        page.ops.append(
            f"BT {grey} g {emph} /F1 {size} Tf 1 0 0 1 {x:.2f} "
            f"{page.height - y:.2f} Tm <{hexed}> Tj ET")

    def wrap(self, s: str, size: float, width: float) -> list[str]:
        out, line = [], ""
        for word in self._breakable(s, size, width):
            trial = f"{line} {word}".strip()
            if line and self.font.measure(trial, size) > width:
                out.append(line)
                line = word
            else:
                line = trial
        if line:
            out.append(line)
        return out

    def _breakable(self, s: str, size: float, width: float) -> list[str]:
        """Words, with anything wider than the column cut to fit.

        Wrapping on spaces alone cannot help a token that has none — a rail
        ticket's barcode payload is 542 unbroken characters — and the line then
        runs off the edge of the paper, silently truncating the one string
        somebody would retype at a counter.
        """
        out: list[str] = []
        for word in s.split(" "):
            while self.font.measure(word, size) > width and len(word) > 1:
                keep = max(1, int(len(word) * width / self.font.measure(word, size)))
                out.append(word[:keep])
                word = word[keep:]
            out.append(word)
        return out

    def rule(self, page: Page, x0: float, y: float, x1: float,
             grey: float = 0.8) -> None:
        page.ops.append(f"{grey} G 0.6 w {x0:.2f} {page.height - y:.2f} m "
                        f"{x1:.2f} {page.height - y:.2f} l S")

    def place(self, page: Page, img: Image, x: float, y: float,
              w: float, h: float) -> None:
        if not any(i.name == img.name for i in page.images):
            page.images.append(img)
        page.ops.append(f"q {w:.2f} 0 0 {h:.2f} {x:.2f} "
                        f"{page.height - y - h:.2f} cm /{img.name} Do Q")

    # --- serialisation ----------------------------------------------------
    def to_bytes(self) -> bytes:
        objs: list[bytes] = []

        def add(body: bytes) -> int:
            objs.append(body)
            return len(objs)          # 1-based object numbers

        font_file = add(self._stream(self.font.data,
                                     f"/Length1 {len(self.font.data)}"))
        descriptor = add(
            f"<< /Type /FontDescriptor /FontName /DejaVuSans /Flags 32 "
            f"/FontBBox [-1021 -463 1793 1232] /ItalicAngle 0 "
            f"/Ascent {self.font.ascent:.0f} /Descent {self.font.descent:.0f} "
            f"/CapHeight 700 /StemV 80 /FontFile2 {font_file} 0 R >>".encode())
        widths = self._w_array()
        cid_font = add(
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /DejaVuSans "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) "
            f"/Supplement 0 >> /FontDescriptor {descriptor} 0 R "
            f"/DW 1000 /W [{widths}] /CIDToGIDMap /Identity >>".encode())
        to_unicode = add(self._stream(self._tounicode().encode("latin-1")))
        font = add(
            f"<< /Type /Font /Subtype /Type0 /BaseFont /DejaVuSans "
            f"/Encoding /Identity-H /DescendantFonts [{cid_font} 0 R] "
            f"/ToUnicode {to_unicode} 0 R >>".encode())

        page_ids: list[int] = []
        pages_id_placeholder = None
        page_objs: list[tuple[int, Page, dict[str, int]]] = []
        for p in self.pages:
            xobjs = {}
            for img in p.images:
                if img.name in xobjs:
                    continue
                extra = ""
                if img.filter == "DCTDecode" and img.colorspace == "DeviceCMYK":
                    # Adobe JPEGs store CMYK inverted; without this every
                    # CMYK scan comes out as a photographic negative.
                    extra = " /Decode [1 0 1 0 1 0 1 0]"
                xobjs[img.name] = add(self._stream(
                    img.data,
                    f"/Type /XObject /Subtype /Image /Width {img.width} "
                    f"/Height {img.height} /ColorSpace /{img.colorspace} "
                    f"/BitsPerComponent {img.bpc} /Filter /{img.filter}{extra}",
                    compress=False))
            content = add(self._stream("\n".join(p.ops).encode("latin-1", "replace")))
            page_objs.append((content, p, xobjs))

        pages_id = len(objs) + len(page_objs) + 1
        for content, p, xobjs in page_objs:
            res_x = " ".join(f"/{n} {i} 0 R" for n, i in xobjs.items())
            page_ids.append(add(
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 {p.width:.2f} {p.height:.2f}] "
                f"/Resources << /Font << /F1 {font} 0 R >> "
                f"/XObject << {res_x} >> >> /Contents {content} 0 R >>".encode()))
        kids = " ".join(f"{i} 0 R" for i in page_ids)
        add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
        catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for i, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n".encode()
        out += b"0000000000 65535 f \n"
        for off in offsets[1:]:
            out += f"{off:010d} 00000 n \n".encode()
        out += (f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(out)

    @staticmethod
    def _stream(data: bytes, extra: str = "", compress: bool = True) -> bytes:
        if compress:
            data = zlib.compress(data, 6)
            extra = f"{extra} /Filter /FlateDecode".strip()
        head = f"<< /Length {len(data)} {extra} >>\nstream\n".encode()
        return head + data + b"\nendstream"

    def _w_array(self) -> str:
        parts = []
        for ch in sorted(self.used):
            g = self.font.gid(ch)
            if g:
                parts.append(f"{g} [{self.font.width(ch):.0f}]")
        return " ".join(parts)

    def _tounicode(self) -> str:
        pairs = []
        for ch in sorted(self.used):
            g = self.font.gid(ch)
            if not g:
                continue
            code = ord(ch)
            if code > 0xFFFF:      # surrogate pair, as the CMap spec wants
                code -= 0x10000
                hi, lo = 0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)
                dst = f"{hi:04X}{lo:04X}"
            else:
                dst = f"{code:04X}"
            pairs.append(f"<{g:04X}> <{dst}>")
        body = ""
        # bfchar sections are capped at 100 entries by the spec.
        for i in range(0, len(pairs), 100):
            chunk = pairs[i:i + 100]
            body += (f"{len(chunk)} beginbfchar\n" + "\n".join(chunk)
                     + "\nendbfchar\n")
        return ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
                "/CMapName /hmtrip def /CMapType 2 def\n"
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) "
                "/Supplement 0 >> def\n"
                "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
                f"{body}endcmap CMapName currentdict /CMap defineresource pop "
                "end end")


# --- raster decoding ------------------------------------------------------

def jpeg(data: bytes, name: str) -> Image | None:
    """Embed a JPEG byte-for-byte. No decode, no re-encode: a boarding-pass
    barcode must reach the page at the resolution it arrived at, or a gate
    scanner refuses it.

    Progressive JPEGs are rejected rather than embedded — PDF's DCTDecode is
    baseline, and several readers render a progressive stream as a blank box.
    A blank page in an emergency kit is worse than an honest notice.
    """
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1):            # baseline
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            comps = data[i + 9]
            space = {1: "DeviceGray", 3: "DeviceRGB", 4: "DeviceCMYK"}.get(comps)
            return Image(name, w, h, data, "DCTDecode", space or "DeviceRGB") \
                if space else None
        if marker in (0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB):
            return None                        # progressive / arithmetic
        i += 2 + seg_len
    return None


def png(data: bytes, name: str) -> Image | None:
    """Decode and re-deflate. Phone screenshots are PNG, and a screenshot of a
    confirmation is a normal way a booking arrives here.

    Supports 8-bit grey/RGB/RGBA **and palette**, non-interlaced. Palette is not
    an afterthought: OpenStreetMap serves its tiles as colour-type 3, so without
    it the printable kit and the bot's picture came out with the markers drawn
    on a blank white page while the browser — which decodes the same bytes
    itself — showed the basemap perfectly.

    Alpha is composited onto white rather than dropped, because a receipt saved
    with a transparent background otherwise renders as black.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, ihdr, plte, trns = 8, bytearray(), None, b"", b""
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body[:13])
        elif typ == b"IDAT":
            idat += body
        elif typ == b"PLTE":
            plte = body
        elif typ == b"tRNS":
            trns = body
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if not ihdr:
        return None
    w, h, depth, color, comp, filt, interlace = ihdr
    if interlace != 0 or color not in (0, 2, 3, 6):
        return None
    # Sub-byte depths exist and are not exotic: OSM ships a solid-blue ocean
    # tile as **1-bit palette**, 103 bytes for the whole square. Rejecting it
    # left a white hole in the middle of the Atlantic on every map.
    if depth not in (1, 2, 4, 8) or (color in (2, 6) and depth != 8):
        return None
    if color == 3 and len(plte) < 3:
        return None
    channels = {0: 1, 2: 3, 3: 1, 6: 4}[color]
    raw = zlib.decompress(bytes(idat))
    # Filtering works on bytes, and for sub-byte pixels the "previous pixel" is
    # the previous BYTE — one of the corners the spec is easy to get wrong.
    stride = (w * channels * depth + 7) // 8
    bpp = max(1, channels * depth // 8)
    out = bytearray(stride * h)
    prev = bytearray(stride)
    p = 0
    for row in range(h):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            x = line[i]
            if ftype == 1:
                x += a
            elif ftype == 2:
                x += b
            elif ftype == 3:
                x += (a + b) >> 1
            elif ftype == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                x += a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            line[i] = x & 0xFF
        out[row * stride:(row + 1) * stride] = line
        prev = line

    if depth != 8:
        out = _expand_bits(out, w, h, stride, depth, scale=(color == 0))
    if color == 3:                     # expand the palette to RGB
        flat = bytearray(w * h * 3)
        n = len(plte) // 3
        for i, idx in enumerate(out):
            if idx >= n:
                idx = 0
            # A palette entry can be transparent (tRNS); on white paper that is
            # white, and treating it as its palette colour paints the tile's
            # nodata areas an arbitrary shade.
            alpha = trns[idx] if idx < len(trns) else 255
            r, g, b = plte[idx * 3:idx * 3 + 3]
            inv = 255 - alpha
            flat[i * 3] = (r * alpha + 255 * inv) // 255
            flat[i * 3 + 1] = (g * alpha + 255 * inv) // 255
            flat[i * 3 + 2] = (b * alpha + 255 * inv) // 255
        out, channels = flat, 3
    if color == 6:                     # composite RGBA onto white
        flat = bytearray(w * h * 3)
        for i in range(w * h):
            r, g, b, alpha = out[i * 4:i * 4 + 4]
            inv = 255 - alpha
            flat[i * 3] = (r * alpha + 255 * inv) // 255
            flat[i * 3 + 1] = (g * alpha + 255 * inv) // 255
            flat[i * 3 + 2] = (b * alpha + 255 * inv) // 255
        out, channels = flat, 3
    space = {1: "DeviceGray", 3: "DeviceRGB"}[channels]
    return Image(name, w, h, zlib.compress(bytes(out), 6), "FlateDecode", space)


def to_baseline(data: bytes) -> bytes | None:
    """Progressive JPEG -> baseline, losslessly, via jpegtran.

    Worth the extra binary in the image: **both photographs in the live corpus
    are progressive** — that is simply what phones and messengers emit now — so
    refusing them meant the kit printed two apology pages instead of the two
    pictures someone actually needs.

    jpegtran re-codes the entropy stream and leaves the DCT coefficients alone,
    so this is not a re-encode: no resampling, no quality setting, no new
    artefacts across a barcode. A pixel-level transcode would have been the
    wrong tool for exactly that reason.
    """
    import shutil
    import subprocess
    if not shutil.which("jpegtran"):
        return None
    try:
        # -copy none drops EXIF and colour profiles. Deliberate: the profile is
        # not honoured by DCTDecode anyway, and the EXIF in a travel photo is a
        # GPS fix and a timestamp that need not be in a document you hand to a
        # hotel desk.
        out = subprocess.run(["jpegtran", "-copy", "none"], input=data,
                             capture_output=True, timeout=30)
        return out.stdout if out.returncode == 0 and out.stdout else None
    except (OSError, subprocess.SubprocessError):
        return None


def _expand_bits(data: bytearray, w: int, h: int, stride: int, depth: int,
                 scale: bool) -> bytearray:
    """One byte per pixel from a 1/2/4-bit row.

    Palette indices are kept as indices; greyscale samples are scaled up to the
    full range, because 1-bit grey means black and white, not 0 and 1.
    """
    per_byte = 8 // depth
    mask = (1 << depth) - 1
    factor = 255 // mask if scale else 1
    out = bytearray(w * h)
    for row in range(h):
        base = row * stride
        for col in range(w):
            byte = data[base + col // per_byte]
            shift = 8 - depth * (col % per_byte + 1)
            out[row * w + col] = ((byte >> shift) & mask) * factor
    return out


def raster(path: Path, name: str) -> Image | None:
    suffix = path.suffix.lower()
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if suffix in (".jpg", ".jpeg"):
        img = jpeg(data, name)
        if img is None:
            baseline = to_baseline(data)
            if baseline:
                img = jpeg(baseline, name)
        return img
    if suffix == ".png":
        return png(data, name)
    return None
