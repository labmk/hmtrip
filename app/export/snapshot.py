"""The timeline as a picture, at phone width.

A chat is a narrow column, and a twelve-record trip pasted into it as text
becomes a wall — the digest was legible in principle and nasty in practice. A
picture of the timeline reads the way the timeline reads, because it *is* the
timeline: same cards, same tones, same weather bars, folded exactly as the phone
folds them.

**Drawn, not screenshotted.** The obvious approach is a headless browser, and it
was rejected for the same reason as in `pdf.py`: 300 MB of renderer inside an
internet-facing container to lay out a list. This reuses the PDF writer already
here and hands the page to poppler, which is already here too — so the picture
costs one small module and no new dependency.

Sized in points at **390 wide**, an iPhone's logical width, and rasterised at
220 dpi so it arrives sharp on a retina screen without being a wallpaper.
"""
from __future__ import annotations

import sqlite3
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from .. import i18n, people
from ..model import LODGING, TRANSPORT
from . import pdf as pdfw
from . import weather_paint

WIDTH = 390.0
MARGIN = 14.0
DPI = 220

# The card tones from the stylesheet, as PDF colours. Keeping them in step
# matters: the whole point is that the picture looks like the app.
TONES = {
    TRANSPORT: (0.10, 0.37, 0.71),
    LODGING: (0.65, 0.34, 0.06),
    "activity": (0.42, 0.25, 0.63),
    "wish": (0.35, 0.38, 0.44),
    "docref": (0.20, 0.48, 0.36),
}


def _tone(kind: str):
    return TONES.get(kind, (0.35, 0.38, 0.44))


def _summary(con: sqlite3.Connection, e) -> str:
    """The one line a folded card shows — the same one the phone shows."""
    def v(name):
        return str(e.fields.get(name, {}).get("value", "") or "")
    bits = []
    if v("confirmation"):
        bits.append(f"conf {v('confirmation')}")
    if v("coach"):
        bits.append(f"coach {v('coach')}")
    if v("access_code"):
        bits.append(f"code {v('access_code')}")
    travellers = people.for_item(con, e.item_id)
    if len(travellers) > 1:
        named = [t["name"] for t in travellers if t["name"]]
        bits.append(f"{named[0].split()[-1]} +{len(travellers) - 1}" if named
                    else f"{len(travellers)} travellers")
    elif travellers and travellers[0]["name"]:
        bits.append(str(travellers[0]["name"]))
    return " · ".join(bits[:3])


def _duration(e) -> str:
    """Nights for a stay, hours for a journey, nothing for a connector.

    The connector rule was fixed in the text digest in August and never here,
    so the picture the bot posts kept claiming things like `taxi5 (4h 30m)`: a
    transfer built to fill the gap between a check-out and a flight spans that
    whole gap, and printing it as a duration asserts a four-and-a-half-hour cab
    ride nobody booked. Found by rendering the live trip while adding arrival
    times.
    """
    from ..timeline import duration_text, nights
    n = nights(e)
    if n is not None:
        return f"({n} night{'s' if n != 1 else ''})"
    text = duration_text(e)
    return f"({text})" if text else ""


def _layout(doc: pdfw.Pdf, con, entries, forecast, span, t, page=None,
            measure: bool = False) -> float:
    """Draw the strip, or measure it. One function so the two cannot disagree
    about how tall a card is — a second pass that guessed would clip the last
    record off the bottom."""
    inner = WIDTH - 2 * MARGIN - 14
    y = MARGIN + 6
    day = None

    for e in entries:
        this_day = (i18n.long_date(t, e.start) if e.start else t("undated"))
        if this_day != day:
            y += 10
            if not measure:
                doc.text(page, MARGIN, y, this_day.upper(), 7.5, bold=True, grey=0.45)
            sky = forecast.get(e.start.date()) if e.start else None
            if sky and not measure:
                weather_paint.draw(doc, page, sky, span, MARGIN + 150, y - 2,
                                   WIDTH - MARGIN - 190, height=4)
            y += 12
            day = this_day

        title = doc.wrap(e.title, 9.5, inner - 76)
        n_title = len(title)
        summary = _summary(con, e)
        bars = 0
        if e.kind == LODGING and e.start and forecast:
            last = (e.end or e.start).date()
            cursor = e.start.date()
            while cursor <= last:
                bars += 1 if cursor in forecast else 0
                cursor = date.fromordinal(cursor.toordinal() + 1)

        height = 16 + n_title * 12 + (11 if summary else 0) + bars * 9 + 8
        if not measure:
            r, g, b = _tone(e.kind)
            top = page.height - y
            # The card: a light panel with the kind's colour as a left rail,
            # which is what separates getting somewhere from staying somewhere
            # at a glance.
            page.ops.append(f"0.98 0.98 0.98 rg {MARGIN:.1f} {top - height:.1f} "
                            f"{WIDTH - 2 * MARGIN:.1f} {height:.1f} re f")
            page.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {MARGIN:.1f} "
                            f"{top - height:.1f} 3 {height:.1f} re f")

            x = MARGIN + 10
            doc.text(page, x, y + 10, e.ref or "—", 8, bold=True, grey=0.45)
            from ..timeline import clock_span
            stamp = clock_span(e) if e.start else "—"
            doc.text(page, x + 44, y + 10, stamp, 10, bold=True)
            doc.text(page, x + 44 + doc.font.measure(stamp, 10) + 6, y + 10,
                     _duration(e), 8, grey=0.45)
            ty = y + 24
            for line in title:
                doc.text(page, x, ty, line, 9.5)
                ty += 12
            if summary:
                doc.text(page, x, ty, summary[:64], 8, grey=0.4)
                ty += 11
            if bars:
                cursor = e.start.date()
                while cursor <= (e.end or e.start).date():
                    sky = forecast.get(cursor)
                    if sky:
                        doc.text(page, x, ty + 3, t(f"day{cursor.weekday()}")[:3],
                                 6.5, grey=0.5)
                        weather_paint.draw(doc, page, sky, span, x + 44, ty,
                                           WIDTH - MARGIN - 110, height=3.5)
                        ty += 9
                    cursor = date.fromordinal(cursor.toordinal() + 1)
        y += height + 6
    return y + MARGIN


def render(con: sqlite3.Connection, trip_id: int, lang: str | None = None
           ) -> bytes | None:
    """The trip as a PNG at phone width. None if it cannot be drawn."""
    from .. import timeline, weather as wx
    t = i18n.translator(lang)
    entries = timeline.build(con, trip_id)
    if not entries:
        return None
    forecast = wx.for_trip(con, trip_id, entries)
    span = wx.span(forecast)

    try:
        font = pdfw.Font(pdfw.find_font())
    except FileNotFoundError:
        return None

    # Measure first: a page has to be given its height before anything is drawn
    # on it, and guessing would clip the last record off the bottom.
    probe = pdfw.Pdf(font)
    height = _layout(probe, con, entries, forecast, span, t, measure=True)

    doc = pdfw.Pdf(font)
    page = doc.page(WIDTH, height)
    row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
    doc.text(page, MARGIN, MARGIN, row["name"] if row else "", 12, bold=True)
    _layout(doc, con, entries, forecast, span, t, page=page)

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "t.pdf"
        src.write_bytes(doc.to_bytes())
        try:
            subprocess.run(["pdftoppm", "-png", "-r", str(DPI), "-singlefile",
                            str(src), str(Path(tmp) / "out")],
                           capture_output=True, timeout=90, check=True)
        except (OSError, subprocess.SubprocessError):
            return None
        out = Path(tmp) / "out.png"
        return out.read_bytes() if out.exists() else None
