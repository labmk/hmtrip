"""The trip as a short message: an emoji per record, bold day headers.

Written for Telegram, where the reply to a pile of dropped files should be the
thing you actually wanted — "here is your trip now" — rather than twenty
acknowledgements.

**HTML, never Markdown, and every interpolated value is escaped.** Markdown
breaks on `_`, `*`, `[` and `(`, all of which occur in real filenames and place
names; HTML's escape surface is only `< > &`. That `&` is not hypothetical — the
live trip contains *"Salamanca District – Retiro Park & Movistar Arena"*, and a
single unescaped ampersand makes Telegram answer 400 and the message is **lost
silently**, which for a batch summary means the user simply never hears back.
Only `<b>` is used; Telegram rejects unknown tags.

`markup=False` still yields the same text with no tags, which is what the
offline paths and the tests read.

Kept out of `telegram.py` because it is worth having on its own: the same digest
answers `/timeline` on demand, and it can be tested without a bot token.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from html import escape

from . import people, timeline
from .model import ACTIVITY, DOCREF, LODGING, TRANSPORT, WISH

# Telegram's ceiling is 4096 characters and a message that long is unreadable on
# a phone anyway. Long trips are truncated with an explicit count of what was
# left out — silently showing half a trip is worse than saying so.
MAX_LINES = 40

# One glyph per kind, and per mode for a journey. Emoji rather than the inline
# SVGs the web UI uses: a chat has no stylesheet, and these render on every
# phone without loading anything.
ICONS = {
    "flight": "✈️", "train": "🚂", "bus": "🚌", "coach": "🚌", "ferry": "⛴️",
    "taxi": "🚕", "car": "🚗", "tram": "🚊", "metro": "🚇", "walk": "🚶",
    "bike": "🚲", "shuttle": "🚐", "transfer": "➡️",
    LODGING: "🏨", ACTIVITY: "🎟️", WISH: "❤️", DOCREF: "📄",
}

# Modes whose "duration" is not a journey time. These records are usually made
# by the Connect action, which spans the hole between two legs — so a 2h 30m
# taxi3 means "checked out at 11:00, train at 13:30", not a two-hour cab ride.
# Printing it asserts something no document said, and it is how the 68-hour taxi
# looked before it was fixed.
# One definition, in the model: the digest, the picture and the kit must agree
# about which journeys have a duration worth printing.
from .timeline import CONNECTOR_MODES  # noqa: F401  (re-exported for callers)


def _icon(e) -> str:
    if e.kind == TRANSPORT:
        mode = str(e.fields.get("mode", {}).get("value", "") or "").lower()
        return ICONS.get(mode, ICONS["transfer"])
    return ICONS.get(e.kind, "•")


def _clock(dt: datetime | None) -> str:
    return dt.strftime("%H:%M") if dt else "  —  "


def _when(e) -> str:
    """`11:45` or `11:45–14:50`, padded so the column still lines up."""
    from .timeline import clock_span
    return clock_span(e, dash="–").replace(" – ", "–") if e.start else "  —  "


def _duration(e) -> str:
    """Hours for a journey, nights for a stay, nothing for a connector.

    Both rules come from `timeline`, which is the only place either is decided.
    This function is now punctuation.
    """
    from .timeline import duration_text, nights
    n = nights(e)
    if n is not None:
        return f" ({n} night{'s' if n != 1 else ''})"
    text = duration_text(e)
    return f" ({text})" if text else ""


def _span(entries) -> str:
    dated = [e for e in entries if e.start]
    if not dated:
        return ""
    first = min(e.start for e in dated)
    last = max((e.end or e.start) for e in dated)
    if first.date() == last.date():
        return first.strftime("%d %b %Y")
    if (first.year, first.month) == (last.year, last.month):
        return f"{first:%d}–{last:%d %b %Y}"
    return f"{first:%d %b} – {last:%d %b %Y}"


def _fmt(markup: bool):
    """Escaper and bolder for the requested output mode."""
    if not markup:
        return (lambda s: str(s)), (lambda s: str(s))
    # quote=False: apostrophes and quotation marks are legal in HTML text and
    # escaping them only makes place names ugly.
    def esc(s):
        return escape(str(s), quote=False)
    return esc, (lambda s: f"<b>{esc(s)}</b>")


def digest(con: sqlite3.Connection, trip_id: int, *, max_lines: int = MAX_LINES,
           markup: bool = False, t=None) -> str:
    """One message: what the trip looks like now, and what is still missing."""
    from . import i18n
    t = t or i18n.translator(None)
    esc, bold = _fmt(markup)
    row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
    name = row["name"] if row else f"trip {trip_id}"
    entries = timeline.build(con, trip_id)
    gaps = timeline.gaps_for(con, trip_id, entries)

    if not entries:
        return f"{bold(name)}\n{esc(t('botNothingFiled'))}"

    span = _span(entries)
    head = bold(f"{name}" + (f" — {span}" if span else ""))
    lines = [head, esc(t("botRecords", n=len(entries)))]

    # Weather rides on the day header: one glance says whether tomorrow is the
    # day for the long walk. Cached-or-nothing — a chat reply must not wait on
    # an API, and the trip page will have warmed the cache anyway.
    from . import weather as wx
    forecast = wx.for_trip(con, trip_id, entries)

    shown, day = 0, None
    for e in entries:
        if shown >= max_lines:
            lines.append(esc(f"… and {len(entries) - shown} more — see the web UI."))
            break
        this_day = e.start.strftime("%a %d %b") if e.start else "Undated"
        if this_day != day:
            lines.append("")            # a blank line before each day header
            sky = forecast.get(e.start.date()) if e.start else None
            weather_bit = (f"  {sky.icon} {round(sky.tmin)}–{round(sky.tmax)}°"
                           if sky else "")
            lines.append(bold(this_day) + esc(weather_bit))
            day = this_day
        lines.append(f"{_icon(e)} {esc(_when(e))}  "
                     f"{esc(e.ref or '—')}  {esc(e.title)}{esc(_duration(e))}")
        shown += 1

    if gaps:
        lines.append("")
        lines.append(bold(t("botAttention", n=len(gaps))))
        for g in gaps[:6]:
            lines.append(esc(f"{'❗' if g.severity == 'error' else '·'} {g.message}"))
        if len(gaps) > 6:
            lines.append(esc(f"… and {len(gaps) - 6} more"))
    return "\n".join(lines)


def gaps_text(con: sqlite3.Connection, trip_id: int, *, markup: bool = False,
              t=None) -> str:
    """The `/gaps` answer. Here rather than in the bot so that every string
    Telegram ever sees is escaped in exactly one place."""
    from . import i18n
    t = t or i18n.translator(None)
    esc, bold = _fmt(markup)
    found = timeline.gaps_for(con, trip_id)
    if not found:
        return esc(t("botNothingWrong"))
    lines = [bold(t("botAttention", n=len(found)))]
    for g in found:
        lines.append(esc(f"{'❗' if g.severity == 'error' else '·'} {g.message}"))
        lines.append(esc(f"      {g.remedy}"))
    return "\n".join(lines)


def batch_note(outcomes: list[tuple[str, str]], *, markup: bool = False,
               t=None) -> str:
    """What arrived, one line each — the receipt half of the reply.

    `outcomes` is (filename, result). Files that produced nothing are still
    listed: "the original is filed and searchable" is a real outcome, and
    omitting it reads as the file having been dropped.
    """
    if not outcomes:
        return ""
    from . import i18n
    t = t or i18n.translator(None)
    esc, bold = _fmt(markup)
    lines = [bold(t("botFiled", n=len(outcomes)))]
    for filename, result in outcomes[:20]:
        lines.append(esc(f"· {filename} — {result}"))
    if len(outcomes) > 20:
        lines.append(esc(f"… and {len(outcomes) - 20} more"))
    return "\n".join(lines)
