"""The emergency kit: one PDF — the timeline, then every document behind it.

This replaced the offline zip package, which was the wrong shape for the moment
it existed for: on iOS its nested `index.html` opened to a blank screen and the
PDFs inside it would not open at all (hmtrip#1), so the artefact you carried for
a lost phone or a dead battery was exactly the artefact that misbehaved on a
phone. A PDF is the one format both a phone and a hotel printer handle without
argument, and it is a single file, so there is no folder to get lost in.

**What a PDF cannot be is still served separately.** It cannot be a calendar and
cannot be a map, so `/calendar` and `/map.kml` hand over `trip.ics` and
`trip.kml` as themselves — one file each, opened directly by the app that wants
them. Folding them into an archive is what broke them in the first place.

Three rules the implementation follows, all of them learned the hard way:

* **Originals go in page for page.** A PDF is appended untouched — vectors stay
  vectors — and a photo is embedded at its native resolution. Re-rendering a
  boarding pass at a lower DPI produces a barcode a gate scanner refuses, and
  you would not find out until the gate.
* **A wallet pass is rendered as a pass, barcode and all.** It used to get an
  apology page telling you to open it in Wallet — advice that is useless in the
  one situation the kit exists for, a dead phone. `.docx`, `.eml` and HEIC still
  cannot be rendered, so each gets a page saying so and naming where the
  original is. A document that vanishes without a word is the failure mode this
  whole codebase is built against.
* **Every attachment is reachable.** The timeline cites the page number of each
  record's documents, and the PDF carries an outline so a reader's sidebar jumps
  straight to them. Sixty pages with no index would be worse than the folder.
"""
from __future__ import annotations

import hashlib
import io
import os
import sqlite3
import tempfile
from pathlib import Path

from .. import home as homeloc
from .. import people
from ..model import LODGING, TRANSPORT
from ..timeline import Entry, build as build_timeline, gaps_for as find_gaps
from . import mapview
from . import pdf as pdfw

MARGIN = 42.0
LEAD = 14.0
# The map on the cover, in layout pixels: the tiles are read for this box once
# (_Inputs) and drawn into it on every pass.
MAP_BOX = {"width": 880, "height": 430}


class _Doc:
    """One attachment and what can be done with it."""

    def __init__(self, doc_id: int, ref: str, filename: str, path: Path):
        self.id = doc_id
        self.ref = ref
        self.filename = filename
        self.path = path
        self.pages = 1
        self.kind = "notice"          # pdf | raster | notice
        self.image: pdfw.Image | None = None
        self.wallet: dict | None = None
        self.reason = ""
        self.start = 0                # 1-based page in the finished kit

    def inspect(self) -> None:
        if not self.path.exists():
            self.reason = "the stored original is missing"
            return
        if self.path.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader
                self.pages = max(1, len(PdfReader(str(self.path)).pages))
                self.kind = "pdf"
                return
            except Exception as e:
                self.reason = f"unreadable PDF ({type(e).__name__})"
                return
        if self.path.suffix.lower() == ".pkpass":
            from . import wallet_page
            self.wallet = wallet_page.read(self.path)
            if self.wallet:
                self.kind = "wallet"
                return
        img = pdfw.raster(self.path, f"Im{self.id}")
        if img is not None:
            self.kind, self.image = "raster", img
            return
        self.reason = {
            ".pkpass": "a Wallet pass this kit could not read",
            ".heic": "an HEIC photo, which PDF cannot carry",
            ".docx": "an Office document",
            ".eml": "an email",
        }.get(self.path.suffix.lower(), "not a format this kit can render")


def _v(e: Entry, name: str) -> str:
    return str(e.fields.get(name, {}).get("value", "") or "")


def _duration(e: Entry) -> str:
    """Nights for a stay, hours for a journey, nothing for a connector.

    The connector rule reached the digest in August and neither the picture nor
    this page, so the printed kit kept asserting `taxi5 (4h 30m)` — a transfer
    built to fill the gap between a check-out and a flight, not a cab ride.
    """
    from ..timeline import duration_text, nights
    n = nights(e)
    if n is not None:
        return f"{n} night{'s' if n != 1 else ''}"
    return duration_text(e)


def _detail(con: sqlite3.Connection, e: Entry) -> str:
    """The line you actually need while standing at a desk."""
    bits = []
    for label, key in (("conf", "confirmation"), ("code", "access_code"),
                       ("coach", "coach"), ("seat", "seat")):
        if _v(e, key):
            bits.append(f"{label} {_v(e, key)}")
    if _v(e, "address"):
        bits.append(_v(e, "address"))
    if _v(e, "phone"):
        bits.append(f"tel {_v(e, 'phone')}")
    return " · ".join(bits)


def _travellers(con: sqlite3.Connection, e: Entry) -> list[str]:
    """One line per traveller, seat beside the name — same shape as the card."""
    return people.lines(people.for_item(con, e.item_id))


def _collect(con: sqlite3.Connection, trip_id: int, inspect: bool = True
             ) -> tuple[list[Entry], list[_Doc], dict[int, list[_Doc]]]:
    entries = build_timeline(con, trip_id)
    refs = {r["id"]: (r["ref"] or "") for r in
            con.execute("SELECT id, ref FROM items WHERE trip_id=?", (trip_id,))}
    by_item: dict[int, list[_Doc]] = {}
    loose: list[_Doc] = []
    seen: set[int] = set()
    for r in con.execute(
            "SELECT d.id, d.filename, d.stored_path, i.item_id FROM documents d "
            "LEFT JOIN item_documents i ON i.document_id=d.id WHERE d.trip_id=? "
            "ORDER BY d.id", (trip_id,)).fetchall():
        if r["id"] in seen:
            # One document can back several records; it is bound to the first,
            # and cited from the rest, rather than printed twice.
            continue
        seen.add(r["id"])
        d = _Doc(r["id"], refs.get(r["item_id"] or 0, ""), r["filename"],
                 Path(r["stored_path"]))
        if inspect:
            d.inspect()
        if r["item_id"]:
            by_item.setdefault(r["item_id"], []).append(d)
        else:
            loose.append(d)
    ordered = [d for e in entries for d in by_item.get(e.item_id, [])] + loose
    return entries, ordered, by_item


def _wallet_page(doc: pdfw.Pdf, d: "_Doc") -> None:
    """One page per wallet pass: issuer, fields, and the barcode itself.

    The barcode is drawn as filled squares rather than an image, so it stays
    sharp at any zoom and prints at whatever resolution the printer has — a
    boarding pass is scanned off paper, and a rasterised one is a gamble on DPI.
    """
    from . import wallet_page
    width, height = pdfw.A4
    page = doc.page(width, height)
    data = d.wallet["pass"]
    y = MARGIN + 10

    doc.text(page, MARGIN, y, wallet_page.title(data), 15, bold=True)
    y += 18
    doc.text(page, MARGIN, y, f"{d.ref} · {d.filename}", 8.5, grey=0.45)
    y += 8
    doc.rule(page, MARGIN, y, width - MARGIN, grey=0.55)
    y += 20

    matrix, fmt, message = wallet_page.barcode(data)
    if matrix:
        # 3 points per module keeps a 27-module symbol around 8 cm, which is
        # comfortably above what a handheld scanner needs off paper.
        modules = len(matrix)
        size = min(230.0, (width - 2 * MARGIN) * 0.55)
        cell = size / modules
        left = width - MARGIN - size
        top = page.height - y
        page.ops.append(f"1 1 1 rg {left - 8:.1f} {top - size - 8:.1f} "
                        f"{size + 16:.1f} {size + 16:.1f} re f")
        page.ops.append("0 g")
        for r, row in enumerate(matrix):
            run = None
            for c, on in enumerate(list(row) + [0]):
                if on and run is None:
                    run = c
                elif not on and run is not None:
                    page.ops.append(
                        f"{left + run * cell:.2f} {top - (r + 1) * cell:.2f} "
                        f"{(c - run) * cell:.2f} {cell:.2f} re f")
                    run = None
        doc.text(page, left, y + size + 18, fmt.replace("PKBarcodeFormat", ""),
                 7.5, grey=0.5)
    elif message:
        doc.text(page, MARGIN, y, f"{fmt.replace('PKBarcodeFormat', '')} barcode — "
                 f"not drawn by this kit; the code is printed below so it can be "
                 f"keyed in.", 8.5, grey=0.45)
        y += 14

    inner = (width - 2 * MARGIN) * 0.42
    for group, label, value in wallet_page.fields(data, d.wallet.get("strings")):
        if y > height - MARGIN - 30:
            page = doc.page(width, height)
            y = MARGIN
        doc.text(page, MARGIN, y, label[:34], 8, grey=0.45)
        for line in doc.wrap(value, 11, inner):
            y += 13
            doc.text(page, MARGIN, y, line, 11)
        y += 16

    if message:
        y = max(y, MARGIN + 300)
        doc.text(page, MARGIN, y, "barcode payload", 7.5, grey=0.5)
        y += 10
        for line in doc.wrap(message, 6.5, width - 2 * MARGIN):
            doc.text(page, MARGIN, y, line, 6.5, grey=0.3)
            y += 8


def _weather_bar(doc, page, day, span, x: float, y: float, w: float) -> None:
    """The day's temperature range, in the same shape the screen draws it.

    The gradient is a run of small rectangles rather than a PDF shading
    dictionary: twelve slices are indistinguishable at this size and need no
    new object types in the writer.
    """
    if day is None:
        return
    from . import weather_paint
    weather_paint.draw(doc, page, day, span, x, y, w)


def _render_front(doc: pdfw.Pdf, trip_name: str, entries: list[Entry],
                  gaps, con: sqlite3.Connection, by_item: dict[int, list[_Doc]],
                  page_of: dict[int, int], forecast: dict, tiles: list) -> int:
    """Cover + timeline. Returns the page count.

    Called twice: once to learn how long it is (attachment page numbers depend
    on it), then again with the real numbers. The second pass produces the same
    number of lines, so the geometry cannot drift between them.
    """
    from .. import weather as wx
    wx_span = wx.span(forecast)

    width, height = pdfw.A4
    inner = width - 2 * MARGIN
    page = doc.page()
    y = MARGIN + 12

    doc.text(page, MARGIN, y, trip_name, 17, bold=True)
    y += 20
    dated = [e for e in entries if e.start]
    if dated:
        first = min(e.start for e in dated)
        last = max((e.end or e.start) for e in dated)
        doc.text(page, MARGIN, y, f"{first:%d %b %Y} – {last:%d %b %Y} · "
                                  f"{len(entries)} records", 10, grey=0.35)
    y += 13
    # No generation time: the kit's bytes are a function of the trip's data, so the
    # carried copy (app/sync.py) keeps one hash for an unchanged trip and a phone does
    # not fetch megabytes again for a clock (hmtrip#137).
    doc.text(page, MARGIN, y, "Emergency kit · the calendar and map files download separately",
             8.5, grey=0.45)
    y += 10
    doc.rule(page, MARGIN, y, width - MARGIN, grey=0.55)
    y += 16

    # The map first. On paper especially, a page of times tells you nothing
    # about where any of it is.
    view = mapview.layout(entries, **MAP_BOX, home=homeloc.load(con))
    if not view.empty:
        scale = (width - 2 * MARGIN) / view.width
        mapview.draw_pdf(doc, page, view, MARGIN, y, scale, tiles)
        y += view.height * scale + 18

    day = None
    for e in entries:
        docs = by_item.get(e.item_id, [])
        detail = _detail(con, e)
        needed = LEAD * (3 + (len(doc.wrap(detail, 9, inner - 60)) if detail else 0)
                         + len(docs) + len(_travellers(con, e)))
        if y + needed > height - MARGIN:
            page = doc.page()
            y = MARGIN
        this_day = e.start.strftime("%A %d %B") if e.start else "Undated"
        if this_day != day:
            y += 6
            doc.text(page, MARGIN, y, this_day.upper(), 9.5, bold=True, grey=0.25)
            if e.start:
                _weather_bar(doc, page, forecast.get(e.start.date()), wx_span,
                             width - MARGIN - 190, y, 150)
            y += 4
            doc.rule(page, MARGIN, y, width - MARGIN)
            y += 14
            day = this_day

        from ..timeline import clock_span
        when = clock_span(e) if e.start else "  —  "
        doc.text(page, MARGIN, y, when, 10.5, bold=True)
        # The gutter is measured, not assumed: it held "11:45" for months and
        # "11:34 – 14:22" ran straight under the title the day arrivals were
        # added. Found by rendering the kit, which is the only way this shows.
        gutter = max(42, doc.font.measure(when, 10.5) + 10)
        head = e.title
        dur = _duration(e)
        if dur:
            head = f"{head}  ({dur})"
        # The handle is right-aligned, so the title must be wrapped short of it.
        # A full-width title ran straight under it: "…Clara Campoamor (2h 30m)taxi3".
        ref_w = doc.font.measure(e.ref, 8.5) + 12 if e.ref else 0
        if e.ref:
            doc.text(page, width - MARGIN - doc.font.measure(e.ref, 8.5), y,
                     e.ref, 8.5, grey=0.45)
        for line in doc.wrap(head, 10.5, inner - gutter - ref_w):
            doc.text(page, MARGIN + gutter, y, line, 10.5)
            y += LEAD
        for line in doc.wrap(detail, 9, inner - gutter - 18) if detail else []:
            doc.text(page, MARGIN + gutter, y, line, 9, grey=0.35)
            y += 12
        for who in _travellers(con, e):
            doc.text(page, MARGIN + gutter, y, who, 9, grey=0.35)
            y += 12
        if docs:
            cite = ", ".join(
                f"{d.filename} (p. {page_of.get(d.id, 0)})" for d in docs)
            for line in doc.wrap(cite, 8.5, inner - 60):
                doc.text(page, MARGIN + gutter, y, line, 8.5, grey=0.5)
                y += 11
        y += 5

    if gaps:
        if y + 60 > height - MARGIN:
            page = doc.page()
            y = MARGIN
        y += 10
        doc.text(page, MARGIN, y, f"NEEDS ATTENTION ({len(gaps)})", 9.5,
                 bold=True, grey=0.25)
        y += 4
        doc.rule(page, MARGIN, y, width - MARGIN)
        y += 14
        for g in gaps:
            for line in doc.wrap(g.message, 9, inner):
                doc.text(page, MARGIN, y, line, 9)
                y += 12
            y += 4
    return len(doc.pages)


def _render_attachment_pages(doc: pdfw.Pdf, docs: list[_Doc]) -> dict[int, int]:
    """A page for every raster and every file that cannot be rendered.

    Returns doc id -> index of its generated page within this document, so the
    assembler can interleave them with the untouched PDFs.
    """
    width, height = pdfw.A4
    index: dict[int, int] = {}
    for d in docs:
        if d.kind == "pdf":
            continue
        if d.kind == "wallet" and d.wallet:
            _wallet_page(doc, d)
            index[d.id] = len(doc.pages) - 1
            continue
        if d.kind == "raster" and d.image:
            img = d.image
            # Match the page to the picture: a landscape screenshot on a
            # portrait page wastes half the paper and halves the barcode.
            landscape = img.width > img.height
            pw, ph = (height, width) if landscape else (width, height)
            page = doc.page(pw, ph)
            doc.text(page, MARGIN, MARGIN - 14,
                     f"{d.ref + ' · ' if d.ref else ''}{d.filename}", 8.5, grey=0.45)
            avail_w, avail_h = pw - 2 * MARGIN, ph - 2 * MARGIN - 10
            scale = min(avail_w / img.width, avail_h / img.height)
            w, h = img.width * scale, img.height * scale
            doc.place(page, img, (pw - w) / 2, MARGIN + 8, w, h)
        else:
            page = doc.page()
            doc.text(page, MARGIN, MARGIN + 10,
                     f"{d.ref + ' · ' if d.ref else ''}{d.filename}", 11, bold=True)
            for i, line in enumerate(doc.wrap(
                    f"This file is {d.reason}. The original is on the server "
                    f"under this record; it could not be placed in this PDF.",
                    9.5, width - 2 * MARGIN)):
                doc.text(page, MARGIN, MARGIN + 30 + i * 12, line, 9.5, grey=0.3)
        index[d.id] = len(doc.pages) - 1
    return index


class _Inputs:
    """Everything the front matter prints, read once: the kit's key and its body
    are made from the same values, so a weather refresh between the two cannot
    leave the file named for one forecast and drawn with another."""

    def __init__(self, con: sqlite3.Connection, trip_id: int, inspect: bool = True):
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        self.trip_name = row["name"] if row else f"Trip {trip_id}"
        self.entries, self.docs, self.by_item = _collect(con, trip_id, inspect)
        # gaps_for: the kit is the thing you carry, and a warning somebody has
        # decided to live with must not be printed and taken to an airport.
        self.gaps = find_gaps(con, trip_id, self.entries)
        # Served from the weather cache, as every page does (weather.py: nothing
        # blocks): a stale forecast is a kit whose hash a refresh moves, not a
        # walk that waits on somebody else's API.
        from .. import weather as wx
        self.forecast = wx.for_trip(con, 0, self.entries) if self.entries else {}
        # The basemap likewise, fetched once: a tile that drops out of one fetch and
        # not the other left a file named for a map with a hole and drawn with the
        # tile, and the next walk rebuilt the kit and moved the trip's revision.
        self.tiles = mapview.tile_images(mapview.layout(self.entries, **MAP_BOX))


def cache_dir() -> Path:
    """Next to the originals, in the `.cache` the page renderings use: regenerable,
    so a restore may leave it out. Read from the environment at each call, as web.STORAGE
    is at import."""
    return Path(os.environ.get("HMTRIP_STORAGE", "storage")) / ".cache" / "kit"


def _key(con: sqlite3.Connection, trip_id: int, inp: _Inputs) -> str:
    """A digest of what the kit is made from, without making it. The front matter is
    drawn into a throwaway PDF (text only, fast) and hashed: whatever it prints is in
    the key, with no list of inputs to keep in step. The attachments are named by the
    stored hash of each original, so the pictures and pages are not decoded to learn
    that nothing changed. The version is in it because a layout change must rebuild."""
    from .. import snapshots
    probe = pdfw.Pdf(pdfw.Font(pdfw.find_font()))
    _render_front(probe, inp.trip_name, inp.entries, inp.gaps, con, inp.by_item, {}, inp.forecast, inp.tiles)
    h = hashlib.sha256(probe.to_bytes())
    h.update(snapshots.app_version().encode())
    for d in inp.docs:
        have = con.execute("SELECT sha256 FROM documents WHERE id=?", (d.id,)).fetchone()
        h.update(f"|{d.id}:{d.ref}:{d.filename}:{have[0] if have else ''}:{d.path.exists()}".encode())
    return h.hexdigest()


def cached(con: sqlite3.Connection, trip_id: int) -> Path:
    """The kit for the trip as it is now, built once per distinct content.

    The web route serves this file and the carried copy (app/sync.py) hashes it, so the
    `sha256` of the resource is of the bytes the route answers (§16), and a walk over
    an unchanged trip neither rebuilds nor moves a revision."""
    inp = _Inputs(con, trip_id, inspect=False)
    folder = cache_dir()
    dest = folder / f"trip{trip_id}-{_key(con, trip_id, inp)[:40]}.pdf"
    if dest.exists():
        return dest
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f"trip{trip_id}-", suffix=".part", dir=folder)
    os.close(fd)
    try:
        build(con, trip_id, Path(tmp), inp)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    for old in folder.glob(f"trip{trip_id}-*.pdf"):
        if old != dest:
            old.unlink(missing_ok=True)
    return dest


def build(con: sqlite3.Connection, trip_id: int, dest: Path, inp: _Inputs | None = None) -> Path:
    """Write the kit. Returns its path. `inp` is `cached`'s reading, whose originals
    are not inspected yet."""
    from pypdf import PdfReader, PdfWriter

    if inp is None:
        inp = _Inputs(con, trip_id)
    else:
        for d in inp.docs:
            d.inspect()
    trip_name, entries, docs, by_item, gaps = inp.trip_name, inp.entries, inp.docs, inp.by_item, inp.gaps
    font = pdfw.Font(pdfw.find_font())

    # Pass one: how long is the front matter? Attachment page numbers depend on
    # it, and it in turn cites them.
    probe = pdfw.Pdf(font)
    front_pages = _render_front(probe, trip_name, entries, gaps, con, by_item, {}, inp.forecast, inp.tiles)

    page_of: dict[int, int] = {}
    cursor = front_pages + 1
    for d in docs:
        d.start = cursor
        page_of[d.id] = cursor
        cursor += d.pages

    # Pass two, with real page numbers. Same content, same line count, so the
    # front matter cannot grow and invalidate what it just cited.
    gen = pdfw.Pdf(font)
    actual_front = _render_front(gen, trip_name, entries, gaps, con, by_item, page_of, inp.forecast,
                                 inp.tiles)
    if actual_front != front_pages:      # belt and braces; layout is stable
        for d in docs:
            d.start += actual_front - front_pages
            page_of[d.id] = d.start
        gen = pdfw.Pdf(font)
        actual_front = _render_front(gen, trip_name, entries, gaps, con, by_item,
                                     page_of, inp.forecast, inp.tiles)
    gen_index = _render_attachment_pages(gen, docs)

    generated = PdfReader(io.BytesIO(gen.to_bytes()))
    out = PdfWriter()
    for i in range(actual_front):
        out.add_page(generated.pages[i])
    out.add_outline_item("Timeline", 0)
    for d in docs:
        if d.kind == "pdf":
            try:
                src = PdfReader(str(d.path))
                for p in src.pages:
                    out.add_page(p)
            except Exception:
                # An original that turns unreadable between inspection and here
                # must not take the whole kit down with it.
                continue
        else:
            out.add_page(generated.pages[gen_index[d.id]])
        label = f"{d.ref} · {d.filename}" if d.ref else d.filename
        out.add_outline_item(label[:90], d.start - 1)

    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as fh:
        out.write(fh)
    return dest
