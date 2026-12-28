"""Text extraction — the input to path B.

Both the Ryanair and Booking.com fixtures are iOS print-to-PDF renders. They
carry no barcode and no structured metadata, but they do carry real text, which
is why the LLM path can succeed where the deterministic one returns nothing.

Extraction order matters. `pdftotext -layout` (poppler) is tried first because
it reconstructs column layout, and these documents are laid out in columns —
"CHECK-IN 14 AUGUST" sits in a box beside "CHECK-OUT". Losing the layout runs
those columns together and the model then has to guess which date is which.

The pure-Python fallback exists so ingest degrades rather than fails when
poppler is absent, but its output is materially worse: the Ryanair PDF uses
subset CID fonts, so byte-level extraction returns mojibake. When that happens
we say so via `degraded` instead of feeding a model garbage and trusting the
result.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class TextResult:
    text: str
    method: str
    degraded: bool = False

    @property
    def usable(self) -> bool:
        """Enough legible content to be worth a model call."""
        return len(self.text.strip()) >= 40 and not self.degraded


def _legibility(s: str) -> float:
    """Share of characters that look like real prose.

    Subset-CID mojibake scores low because it is mostly accented Latin-1 noise;
    genuine multilingual text still scores high because letters and digits count
    regardless of script.
    """
    if not s:
        return 0.0
    good = sum(1 for c in s if c.isalnum() or c in " .,:;/@()-+€$£\n\t'\"")
    return good / len(s)


def _pdftotext(path: Path) -> str | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(path), "-"],
                           capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else None


def _pypdf(path: Path) -> str | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
    except Exception:
        return None


def _raw_streams(path: Path) -> str:
    """Last resort: pull literal strings out of decompressed content streams.

    Correct only for documents whose fonts use a standard encoding. Kept because
    a partial read still lets a human see what a file is, which beats a blank.
    """
    data = path.read_bytes()
    out: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            chunk = zlib.decompress(m.group(1))
        except Exception:
            continue
        for tok in re.findall(rb"\((?:[^()\\]|\\.)*\)", chunk):
            s = tok[1:-1].decode("latin-1")
            if s.strip():
                out.append(s)
    return re.sub(r"[ \t]{2,}", " ", " ".join(out))


def from_pdf(path: Path) -> TextResult:
    for method, fn in (("pdftotext", _pdftotext), ("pypdf", _pypdf)):
        got = fn(path)
        if got and got.strip():
            return TextResult(got, method, degraded=_legibility(got) < 0.80)
    # No text layer at all: it is a scan, so rasterise and OCR before falling
    # back to picking strings out of content streams.
    scanned = _ocr_pdf(path)
    if scanned:
        return TextResult(scanned, "ocr-pdf", degraded=False)
    got = _raw_streams(path)
    return TextResult(got, "raw-streams", degraded=_legibility(got) < 0.80)


def _strip_xml(blob: bytes) -> str:
    """Text content of an OOXML part.

    Paragraph and row ends become newlines before tags are stripped, or an
    entire itinerary collapses onto one line and the model loses the structure
    that says which date belongs to which leg.
    """
    text = blob.decode("utf-8", "replace")
    text = re.sub(r"</(w:p|a:p|w:tr|c)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"[ \t]{2,}", " ", text)


def _ooxml(path: Path) -> str | None:
    """docx / pptx / xlsx — all of them are a zip of XML.

    Worth doing without a dependency: this corpus is 13% Office documents
    (itineraries someone typed up, hotel vouchers pasted into Word), and every
    one of them was previously invisible to both extraction paths.
    """
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            wanted = [n for n in names if
                      n == "word/document.xml"
                      or n.startswith("ppt/slides/slide")
                      or n in ("xl/sharedStrings.xml",)
                      or (n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))]
            if not wanted:
                return None
            return "\n".join(_strip_xml(z.read(n)) for n in sorted(wanted))
    except Exception:
        return None


def _pkpass(path: Path) -> str | None:
    """Apple Wallet pass — a zip whose pass.json holds the whole booking.

    KItinerary has 31 pkpass extractors but every one is VENDOR-SPECIFIC: an
    issuer it does not recognise yields nothing at all from path A. pass.json is
    plain structured JSON regardless of issuer, so reading it here makes any
    wallet pass work through path B. Since Ryanair and others have moved to
    wallet-only boarding passes, this is the difference between a whole airline
    being readable and not.
    """
    import json
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            raw = json.loads(z.read("pass.json").decode("utf-8", "replace"))
    except Exception:
        return None
    lines: list[str] = []
    for key in ("organizationName", "description", "serialNumber"):
        if raw.get(key):
            lines.append(f"{key}: {raw[key]}")
    if raw.get("relevantDate"):
        lines.append(f"date: {raw['relevantDate']}")
    # Field labels and values live in nested arrays under whichever pass style
    # the issuer used (boardingPass, eventTicket, generic, ...).
    for style, body in raw.items():
        if not isinstance(body, dict):
            continue
        if style == "boardingPass" and body.get("transitType"):
            lines.append(f"transit: {body['transitType']}")
        for group, fields in body.items():
            if not isinstance(fields, list):
                continue
            for f in fields:
                if isinstance(f, dict) and f.get("value") is not None:
                    lines.append(f"{f.get('label') or f.get('key')}: {f['value']}")
    return "\n".join(lines) or None


def _eml(path: Path) -> str | None:
    """A saved email. Prefer text/plain; fall back to de-tagged HTML.

    Note path A reads .eml too and does it better when the sender embedded
    JSON-LD — this is for the ones that did not.
    """
    try:
        import email
        from email import policy
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        parts, html = [], []
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                parts.append(part.get_content())
            elif ctype == "text/html":
                html.append(part.get_content())
        body = "\n".join(parts) or re.sub(r"<[^>]+>", " ", "\n".join(html))
        head = " ".join(str(msg.get(h, "")) for h in ("Subject", "From", "Date"))
        return f"{head}\n\n{body}".strip() or None
    except Exception:
        return None


def _markup(path: Path) -> str | None:
    try:
        raw = path.read_text("utf-8", "replace")
    except Exception:
        return None
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"<[^>]+>", " ", raw))


# Languages to offer tesseract. Passing several costs little and a booking
# confirmation is routinely bilingual — a Spanish hotel writing to a Russian
# guest in English. Order matters only for tie-breaking.
OCR_LANGS = os.environ.get("HMTRIP_OCR_LANGS", "eng+spa+ita+deu+fra+rus")


def _ocr(path: Path, source: str = "image") -> str | None:
    """Read text off an image.

    OCR output is deliberately marked lower quality than a text layer: it
    mis-reads digits, and a confirmation number is exactly the kind of value
    where a wrong character is worse than a missing one. The LLM path still
    gets it, but reconciliation ranks it below anything a real text layer or a
    barcode produced.
    """
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        p = subprocess.run([exe, str(path), "stdout", "-l", OCR_LANGS],
                           capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        return None
    if p.returncode != 0:
        return None
    out = p.stdout.decode("utf-8", "replace").strip()
    return out or None


def _ocr_pdf(path: Path) -> str | None:
    """A PDF that carries no text layer is a scan. Rasterise, then OCR.

    Only reached after pdftotext and pypdf both come back empty, so the cost is
    paid exactly once per genuinely-scanned document rather than on every PDF.
    """
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return None
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        try:
            # 200 dpi and the first four pages: enough for a booking, and a
            # bound on what a 60-page brochure can cost us. The long side is
            # fitted to an A4 page at 200 dpi, not taken at 200 dpi: a phone's
            # scan declares one point per camera pixel (pages.SIDE).
            subprocess.run(["pdftoppm", "-scale-to", "2339", "-f", "1", "-l", "4",
                            "-png", str(path), f"{tmp}/pg"],
                           capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            return None
        pages = sorted(Path(tmp).glob("pg*.png"))
        chunks = [t for t in (_ocr(p) for p in pages) if t]
        return "\n".join(chunks) or None


def from_file(path: Path, media_type: str | None = None) -> TextResult:
    suffix = path.suffix.lower()
    if suffix == ".pdf" or (media_type or "").endswith("pdf"):
        return from_pdf(path)
    if suffix == ".pkpass":
        got = _pkpass(path)
        return TextResult(got or "", "pkpass", degraded=not got)
    if suffix in (".docx", ".pptx", ".xlsx"):
        got = _ooxml(path)
        return TextResult(got or "", "ooxml", degraded=not got)
    if suffix == ".eml":
        got = _eml(path)
        return TextResult(got or "", "eml", degraded=not got)
    if suffix in (".html", ".htm", ".xhtml", ".xml"):
        got = _markup(path)
        return TextResult(got or "", "markup", degraded=not got)
    if suffix in (".txt", ".md", ".ics", ".json", ".csv"):
        return TextResult(path.read_text("utf-8", "replace"), "plain")
    if suffix in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".heic"):
        got = _ocr(path)
        return TextResult(got or "", "ocr", degraded=not got)
    return TextResult("", "unsupported", degraded=True)
