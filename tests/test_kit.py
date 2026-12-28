"""The printable emergency kit.

The assertions worth having here are about loss, not looks: that an original
arrives page-for-page at its own resolution, and that a file which cannot be
rendered still says so instead of quietly disappearing.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from pypdf import PdfReader

from app import db, people
from app.export import kit, mapview, pdf as pdfw
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


def add(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.95).clean(), "machine", None)])[0]


def attach_doc(con, item_id: int | None, path: Path, name: str | None = None) -> int:
    cur = con.execute(
        "INSERT INTO documents(trip_id, sha256, filename, byte_size, stored_path) "
        "VALUES(1,?,?,?,?) RETURNING id",
        (str(path) + (name or ""), name or path.name,
         path.stat().st_size if path.exists() else 0, str(path)))
    doc_id = cur.fetchone()[0]
    if item_id:
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                    (item_id, doc_id))
    con.commit()
    return doc_id


def trip(con):
    train = add(con, TRANSPORT, mode="train", number="06021", coach="7",
                confirmation="RENFE-8812", from_name="Málaga-María Zambrano",
                to_name="Madrid Atocha", start_local="2026-08-17T11:34:00",
                end_local="2026-08-17T14:22:00")
    add(con, LODGING, place_name="Retiro Park & Movistar Arena",
        address="Calle Uno 1, Madrid", access_code="2481",
        start_local="2026-08-17T15:00:00", end_local="2026-08-21T11:00:00")
    return train


def png_bytes(w: int, h: int) -> bytes:
    """A tiny valid RGB PNG, written by hand — no Pillow in the runtime image."""
    raw = b"".join(b"\x00" + bytes([row % 256, 90, 200]) * w for row in range(h))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


# --- the writer -----------------------------------------------------------

def test_text_survives_as_searchable_unicode(con, tmp_path):
    """Identity-H without a ToUnicode CMap renders perfectly and copies out as
    gibberish — useless in the one document you might have to read aloud."""
    trip(con)
    out = kit.build(con, 1, tmp_path / "kit.pdf")
    text = PdfReader(str(out)).pages[0].extract_text()
    assert "Málaga-María Zambrano" in text
    assert "→" in text
    assert "Retiro Park & Movistar Arena" in text


def test_cyrillic_is_not_mangled(con, tmp_path):
    """The base-14 fonts are WinAnsi; this family's documents are not."""
    item = add(con, LODGING, place_name="Гостиница Москва",
               start_local="2026-08-17T15:00:00")
    people.attach(con, 1, item, names=["Селина Новаковянц"])
    out = kit.build(con, 1, tmp_path / "kit.pdf")
    text = PdfReader(str(out)).pages[0].extract_text()
    assert "Гостиница Москва" in text
    assert "Селина" in text


# --- attachments ----------------------------------------------------------

def test_a_pdf_original_is_embedded_page_for_page(con, tmp_path):
    """Never re-rendered: a boarding-pass barcode rasterised at a lower DPI is
    one a gate scanner refuses, and you find out at the gate."""
    src = FIXTURES / "synthetic_lodging_confirmation.pdf"
    pages_in = len(PdfReader(str(src)).pages)
    train = trip(con)
    attach_doc(con, train, src, "ticket.pdf")
    out = kit.build(con, 1, tmp_path / "kit.pdf")
    reader = PdfReader(str(out))
    front = len(reader.pages) - pages_in
    assert front >= 1
    original = reader.pages[front].extract_text()
    assert original.strip(), "the original's own text must come through untouched"


def test_a_screenshot_becomes_a_page_at_its_own_resolution(con, tmp_path):
    shot = tmp_path / "screenshot.png"
    shot.write_bytes(png_bytes(240, 320))
    train = trip(con)
    attach_doc(con, train, shot)
    out = kit.build(con, 1, tmp_path / "kit.pdf")
    raw = out.read_bytes()
    assert b"/Image" in raw
    assert b"/Width 240" in raw and b"/Height 320" in raw, \
        "the image must go in at native size, not resampled"


def test_a_landscape_image_gets_a_landscape_page(con, tmp_path):
    shot = tmp_path / "wide.png"
    shot.write_bytes(png_bytes(400, 150))
    attach_doc(con, trip(con), shot)
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    last = reader.pages[-1]
    assert last.mediabox.width > last.mediabox.height


def test_an_unrenderable_file_says_so_instead_of_vanishing(con, tmp_path):
    """Silent omission is the failure this whole codebase is built against —
    and a pass missing from the kit is only discovered at the gate."""
    p = tmp_path / "boarding.pkpass"
    p.write_bytes(b"PK\x03\x04not-really-a-pass")
    attach_doc(con, trip(con), p)
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "boarding.pkpass" in text
    assert "Wallet" in text


def test_a_missing_original_is_reported_not_skipped(con, tmp_path):
    attach_doc(con, trip(con), tmp_path / "gone.pdf", "gone.pdf")
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert "gone.pdf" in text and "missing" in text


def test_the_timeline_cites_the_page_its_documents_are_on(con, tmp_path):
    src = FIXTURES / "synthetic_lodging_confirmation.pdf"
    attach_doc(con, trip(con), src, "ticket.pdf")
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    front = reader.pages[0].extract_text()
    assert "ticket.pdf (p. " in front
    cited = int(front.split("ticket.pdf (p. ")[1].split(")")[0])
    assert 1 <= cited <= len(reader.pages)
    assert reader.pages[cited - 1].extract_text().strip(), \
        "the cited page must be the document, not blank"


def test_every_document_is_reachable_from_the_outline(con, tmp_path):
    src = FIXTURES / "synthetic_lodging_confirmation.pdf"
    attach_doc(con, trip(con), src, "ticket.pdf")
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    titles = [o.title for o in reader.outline if hasattr(o, "title")]
    assert "Timeline" in titles
    assert any("ticket.pdf" in t for t in titles)


def test_the_kit_says_where_the_calendar_and_map_are(con, tmp_path):
    """A PDF cannot be an .ics or a .kml, so it must say the two files exist
    rather than let someone assume the kit is everything."""
    trip(con)
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    assert "download separately" in reader.pages[0].extract_text()


def test_an_empty_trip_still_produces_a_readable_kit(con, tmp_path):
    out = kit.build(con, 1, tmp_path / "kit.pdf")
    assert len(PdfReader(str(out)).pages) >= 1


# --- raster decoding ------------------------------------------------------

def test_progressive_jpeg_is_refused_rather_than_embedded_blank(tmp_path):
    """PDF's DCTDecode is baseline. Several readers show a progressive stream
    as an empty box — a blank page in an emergency kit is worse than a notice."""
    prog = (b"\xff\xd8\xff\xc2\x00\x11\x08\x01\x00\x01\x00\x03"
            + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01" + b"\xff\xd9")
    p = tmp_path / "p.jpg"
    p.write_bytes(prog)
    assert pdfw.raster(p, "Im1") is None


def test_baseline_jpeg_is_passed_through_untouched(tmp_path):
    body = (b"\xff\xd8\xff\xc0\x00\x11\x08\x00\xc8\x01\x2c\x03"
            + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01" + b"\xff\xd9")
    p = tmp_path / "b.jpg"
    p.write_bytes(body)
    img = pdfw.raster(p, "Im1")
    assert img and (img.width, img.height) == (300, 200)
    assert img.filter == "DCTDecode" and img.data == body, "no re-encoding"


def test_a_png_with_alpha_composites_onto_white(tmp_path):
    """Dropping the alpha channel instead renders a transparent receipt black."""
    def chunk(tag, body):
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))
    w = h = 2
    raw = b"".join(b"\x00" + bytes([0, 0, 0, 0]) * w for _ in range(h))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    p = tmp_path / "a.png"
    p.write_bytes(data)
    img = pdfw.raster(p, "Im1")
    assert img and img.colorspace == "DeviceRGB"
    assert zlib.decompress(img.data) == b"\xff" * (w * h * 3)


def test_a_progressive_jpeg_is_transcoded_losslessly_when_possible(tmp_path):
    """Both photos in the real corpus are progressive — that is what phones
    emit. jpegtran re-codes the entropy stream only, so the DCT coefficients
    (and therefore any barcode) survive untouched."""
    import shutil
    if not shutil.which("jpegtran"):
        pytest.skip("jpegtran is only in the runtime image")
    src = FIXTURES / "progressive.jpg"
    if not src.exists():
        pytest.skip("no progressive fixture")
    img = pdfw.raster(src, "Im1")
    assert img is not None and img.filter == "DCTDecode"


def test_a_wallet_pass_is_rendered_with_its_barcode(con, tmp_path):
    """The phone with Wallet on it is the thing that died — the printed pass is
    the fallback, and without a scannable code it is a piece of paper with a
    name on it."""
    import json as _json
    import zipfile as _zip
    p = tmp_path / "boarding.pkpass"
    with _zip.ZipFile(p, "w") as z:
        z.writestr("pass.json", _json.dumps({
            "organizationName": "Ryanair",
            "barcodes": [{"format": "PKBarcodeFormatAztec",
                          "message": "M1NOVAKOVYANTS/MATTIAS  E8UOMEV NUEAGP",
                          "messageEncoding": "UTF-8"}],
            "boardingPass": {"transitType": "PKTransitTypeAir",
                             "primaryFields": [{"key": "origin", "value": "NUE"}],
                             "auxiliaryFields": [{"key": "seat", "value": "27C"}]},
        }))
    attach_doc(con, trip(con), p)
    reader = PdfReader(str(kit.build(con, 1, tmp_path / "kit.pdf")))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "Flight — Ryanair" in text
    assert "27C" in text, "the fields are printed"
    assert "Aztec" in text, "and the symbology is named"
    # The symbol is drawn as filled rectangles, not embedded as a picture, so
    # it stays crisp at any zoom — a printed barcode is scanned by a machine.
    ops = b"".join(page.get_contents().get_data() for page in reader.pages
                   if page.get_contents() is not None)
    # Horizontal runs are coalesced into single rects, so this is well under the
    # module count — but far more than a page of text and a picture would emit.
    assert ops.count(b" re f") > 50, "the Aztec matrix is drawn as modules"


def test_the_barcode_uses_the_encoding_the_pass_states(tmp_path):
    """A symbol built from the wrong encoding scans cleanly and decodes to the
    wrong string — the gate reads something and rejects it."""
    from app.export import wallet_page
    latin = {"barcodes": [{"format": "PKBarcodeFormatAztec",
                           "message": "RENFE-Ñ-542", "messageEncoding": "iso-8859-1"}]}
    utf = {"barcodes": [{"format": "PKBarcodeFormatAztec",
                         "message": "RENFE-Ñ-542", "messageEncoding": "UTF-8"}]}
    a, _, _ = wallet_page.barcode(latin)
    b, _, _ = wallet_page.barcode(utf)
    assert a and b and a != b, "the two encodings must not produce one symbol"


def test_an_unsupported_symbology_says_so_rather_than_inventing_one(tmp_path):
    """A plausible-looking wrong barcode is worse than an honest absence."""
    from app.export import wallet_page
    matrix, fmt, message = wallet_page.barcode(
        {"barcodes": [{"format": "PKBarcodeFormatPDF417", "message": "X123"}]})
    assert matrix is None and message == "X123" and "PDF417" in fmt


def test_unquoted_string_keys_are_localised_too(tmp_path):
    """iryo quotes no keys at all; Ryanair quotes every one. Reading only the
    quoted form left every rail label printed as `label_seat`."""
    import zipfile as _zip
    from app.export import wallet_page
    p = tmp_path / "iryo.pkpass"
    with _zip.ZipFile(p, "w") as z:
        z.writestr("en.lproj/pass.strings",
                   'label_seat = "SEAT";\n"label_booking" = "BOOKING";\n')
    with _zip.ZipFile(p) as z:
        table = wallet_page.strings(z)
    assert table == {"label_seat": "SEAT", "label_booking": "BOOKING"}


def test_a_payload_with_no_spaces_still_fits_the_page(tmp_path):
    """A rail barcode payload is 542 unbroken characters. Wrapping on spaces
    alone ran it off the edge of the paper, truncating the one string a person
    would retype at a counter."""
    from app.export import pdf as pdfw
    doc = pdfw.Pdf(pdfw.Font(pdfw.find_font()))
    lines = doc.wrap("9" * 542, 6.5, 200)
    assert len(lines) > 1
    assert all(doc.font.measure(line, 6.5) <= 200 for line in lines)
    assert "".join(lines) == "9" * 542, "nothing is dropped, only broken"


def test_a_kit_reads_its_basemap_once_and_is_named_for_that_reading(con, tmp_path, monkeypatch):
    """The key's probe and the body drew the map from separate fetches: a tile that
    dropped out of one of them named the file for one map and drew another, and the
    next walk rebuilt it and moved the trip (2026-11-02 audit, refs hmtrip#137)."""
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    add(con, TRANSPORT, mode="train", number="06021", from_name="Málaga-María Zambrano",
        to_name="Madrid Atocha", start_local="2026-08-17T11:34:00",
        end_local="2026-08-17T14:22:00", from_lat=36.7115, from_lng=-4.4318,
        to_lat=40.4067, to_lng=-3.6900)
    tile = png_bytes(256, 256)
    asked = []

    def fetch(z, x, y, timeout=6.0):
        asked.append((z, x, y))
        return None if len(asked) == 1 else tile      # the first tile drops out once

    monkeypatch.setattr(mapview, "fetch_tile", fetch)
    made = kit.cached(con, 1)
    assert asked, "the trip draws no map, so this proves nothing"
    assert len(asked) == len(set(asked)), "one reading of the basemap per kit"
    # The body is the map with the hole, the one the name was made from.
    dropped = asked[0]
    monkeypatch.setattr(mapview, "fetch_tile",
                        lambda z, x, y, timeout=6.0: None if (z, x, y) == dropped else tile)
    again = kit.build(con, 1, tmp_path / "again.pdf")
    assert again.read_bytes() == made.read_bytes()
