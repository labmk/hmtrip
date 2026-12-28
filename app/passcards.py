"""The wallet passes of a trip as cards (hmtrip#144).

One calculation for two renderers: the trip's Passes page (app/web.py,
`ui.pass_card`) and the `pass` entity of the views API (app/views.py), which
a native client draws as the same swipeable carousel. A client that parsed the
page, or re-derived the route and the passenger from the pass, would drift from
the web the first time either changed; so the order, the title, the passenger
and the four fields are computed here and only here.

The barcode leaves as a PNG as well as a module matrix: the web draws vectors,
but a phone's image loader cannot decode an SVG, and a boarding pass that must
scan offline needs a raster it can keep.
"""
from __future__ import annotations

import sqlite3
import struct
import zlib
from pathlib import Path

from . import places, timeline
from .export import wallet_page
from .reference.codes import Reference

# Pixels per module, and modules of white around the symbol. The quiet zone is
# the web's (`ui.barcode_svg`): a card drawn on a dark theme must still put the
# symbol on white, and a scanner reads contrast, not the page's padding.
SCALE = 8
QUIET = 2


def png(matrix: list[list[int]]) -> bytes:
    """The module matrix as a PNG: black modules on white, `SCALE` pixels each,
    `QUIET` modules of white around it, 8-bit greyscale, no antialiasing.

    Written by hand (zlib and struct) rather than with Pillow, which the image
    does not carry: the file format is a dozen lines and a new dependency is a
    thing to keep patched. Greyscale 0/255 only, so no decoder has a colour
    profile or palette to interpret and the contrast is exact.
    """
    span = (len(matrix) + QUIET * 2) * SCALE
    white = b"\xff" * span
    rows = [white] * (QUIET * SCALE)
    for line in matrix:
        cells = bytes(0 if on else 255 for on in line)
        row = (b"\xff" * (QUIET * SCALE)
               + b"".join(bytes([c]) * SCALE for c in cells)
               + b"\xff" * (QUIET * SCALE))
        rows += [row] * SCALE
    rows += [white] * (QUIET * SCALE)
    # Filter type 0 (none) in front of every scanline.
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", span, span, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def symbol(path: Path) -> bytes | None:
    """The PNG for the pass stored at `path`, or None when it has no symbol we
    draw (unreadable, no barcode, a symbology other than Aztec)."""
    data = wallet_page.read(path) if path.exists() else None
    matrix = wallet_page.barcode(data["pass"])[0] if data else None
    return png(matrix) if matrix else None


def cards(con: sqlite3.Connection, trip_id: int, entries: list | None = None) -> list[dict]:
    """The trip's `.pkpass` documents, in the order the journeys happen.

    Ordered by the record, not by upload: at a gate you want this flight's
    passes together and the return leg three screens away.

    The one calculation behind the trip's Passes page and the `pass` entity of
    the views API (app/views.py): order, title, passenger and the four fields
    are decided here and nowhere else, so a phone's carousel and the web's
    cannot disagree. `entries` is the trip's timeline when the caller already
    built it.
    """
    if entries is None:
        entries = timeline.build(con, trip_id)
    order = {e.item_id: n for n, e in enumerate(entries)}
    # The route the pass is FOR, in city names — the same shortening the day
    # headers use, so `train1` reads "Málaga → Madrid" in both places. Taken
    # from the record rather than from the pass: six passes for one journey
    # agree with each other and with the timeline, and a pass that only carries
    # airport codes still gets a title somebody can read.
    ref = Reference()
    routes = {}
    for e in entries:
        def field(name):
            return str(e.fields.get(name, {}).get("value", "") or "")
        a = places.short(field("from_name"), field("from_code") or None, ref)
        b = places.short(field("to_name"), field("to_code") or None, ref)
        if a or b:
            routes[e.item_id] = f"{a} → {b}" if a and b and a != b else (a or b)
    rows = con.execute(
        "SELECT d.id, d.filename, d.stored_path, d.byte_size, d.sha256, i.item_id, it.ref "
        "FROM documents d LEFT JOIN item_documents i ON i.document_id = d.id "
        "LEFT JOIN items it ON it.id = i.item_id "
        "WHERE d.trip_id=? AND lower(d.filename) LIKE '%.pkpass' "
        "ORDER BY d.id", (trip_id,)).fetchall()
    cards = []
    for row in rows:
        path = Path(row["stored_path"])
        if not path.exists():
            continue
        data = wallet_page.read(path)
        if not data:
            continue
        table = data.get("strings") or {}
        fields = wallet_page.fields(data["pass"], table)
        matrix, fmt, message = wallet_page.barcode(data["pass"])
        # The passenger is the point of a card: six passes for one flight
        # differ by nothing else.
        who = next((v for _g, label, v in fields
                    if "passenger" in label.lower() or "пассажир" in label.lower()), "")
        # Four fields, and which four matters: at a gate the questions are
        # "where do I sit", "when does it close", "which flight". The pass's
        # own order puts the route first, which the card already says.
        wanted = ("seat", "gate", "boarding", "flight", "coach", "carr",
                  "queue", "место", "выход", "рейс", "вагон")
        skip = ("from", "to", "origin", "destination", "departure station",
                "arrival station", "station", "откуда", "куда")
        rest = [(label, value) for _g, label, value in fields
                if value and value != who
                and not any(w == label.lower() or w in label.lower() for w in skip)]
        first = [row for row in rest if any(w in row[0].lower() for w in wanted)]
        shown = (first + [row for row in rest if row not in first])[:4]
        # "Train — iryo — Málaga → Madrid": what it is, who runs it, where it
        # goes. Nineteen cards titled "Flight — Ryanair" are nineteen cards you
        # have to open to tell apart.
        operator = wallet_page.operator(data["pass"])
        route = routes.get(row["item_id"]) or _pass_route(fields)
        title = " — ".join(part for part in (operator, route) if part)
        cards.append({
            "doc_id": row["id"], "filename": row["filename"],
            "byte_size": row["byte_size"], "sha256": row["sha256"],
            "ref": row["ref"] or "",
            "icon": wallet_page.icon_name(data["pass"]),
            "title": title or wallet_page.title(data["pass"]),
            "who": who or Path(row["filename"]).stem,
            "matrix": matrix, "format": fmt.replace("PKBarcodeFormat", ""),
            "message": message, "fields": shown,
            "sort": (order.get(row["item_id"], 999), row["id"]),
        })
    return sorted(cards, key=lambda c: c["sort"])


def _pass_route(fields: list) -> str:
    """A route read out of the pass itself, for one that is attached to nothing.

    Issuers put it in two shapes: values that are codes with the place in the
    LABEL (iryo writes `Málaga-María Zambrano` as the label of a time), or
    plain origin/destination values (Ryanair's `NUE`/`AGP`). Both are better
    than a card that says only who operates it.
    """
    named = [(label, value) for _g, label, value in fields]
    ends = [value for label, value in named
            if label.lower() in ("from", "to", "origin", "destination")]
    if len(ends) >= 2:
        return f"{places.short(ends[0])} → {places.short(ends[1])}"
    stations = [label for label, _v in named
                if label and len(label) > 4 and not label.lower().startswith(
                    ("seat", "gate", "flight", "date", "queue", "boarding"))]
    if len(stations) >= 2:
        return f"{places.short(stations[0])} → {places.short(stations[1])}"
    return ""


