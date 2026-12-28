"""iCalendar export.

A **downloaded file**, never a subscription feed. A feed needs the server
reachable at the moment you look, which is exactly the moment you are abroad on
a foreign network; a file in your calendar needs nothing.

Written by hand rather than via a library because RFC 5545 is small, and the
only parts that actually bite — escaping and the 75-octet line fold — are
handled explicitly below where they can be seen.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Iterable

from ..timeline import Entry


def _esc(text: str) -> str:
    """RFC 5545 §3.3.11. Backslash first, or it would escape its own escapes."""
    return (str(text).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def _boundary(raw: bytes, width: int) -> int:
    """The longest cut of at most `width` octets that ends between characters. The
    octet AT the cut must not be a continuation byte: trimming continuation bytes
    off the end of the chunk instead left a lead byte behind (0xE2 of an en dash),
    and the decode raised, so every sync walk over that trip answered 500."""
    if len(raw) <= width:
        return len(raw)
    while width and (raw[width] & 0xC0) == 0x80:
        width -= 1
    return width


def _fold(line: str) -> str:
    """Fold at 75 octets, continuing with a leading space.

    Octets, not characters: a station name like 'Madrid-Chamartín' is UTF-8, and
    folding by character count can split a multi-byte sequence and produce a file
    that some clients silently refuse to import.
    """
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    out, width = [], 75
    while raw:
        cut = _boundary(raw, width)
        out.append(("" if not out else " ") + raw[:cut].decode("utf-8"))
        raw, width = raw[cut:], 74   # a continuation line spends one octet on its space
    return "\r\n".join(out)


def _dt(value: datetime, tz: str | None) -> tuple[str, str]:
    """Local wall-clock with a TZID, not UTC.

    Deliberate: a traveller reads '13:30 from Chamartín', and that is what the
    ticket says. Converting to UTC and back is a chance to be wrong for no gain,
    and floating local time shifts when the phone crosses a border.
    """
    stamp = value.strftime("%Y%m%dT%H%M%S")
    return (f";TZID={tz}" if tz else ""), stamp


def _uid_host() -> str:
    """The right-hand side of each UID: this deployment's host when it has one.

    Not a domain written into the code: that belonged to one house and every
    other install would have claimed it (hmkit blocks/oss.md). The passkey RP
    ID is the one configured name hmtrip already knows itself by.
    """
    return os.environ.get("HMTRIP_PASSKEY_RP", "").strip().lower() or "hmtrip.invalid"


# DTSTAMP wants the moment the object was made. That is a different value on every
# request, so the carried copy (app/sync.py) would see a new file, and a new hash, at
# every walk of an unchanged trip (hmtrip#137). The latest write to the trip's records
# stands in: a calendar is as old as the data in it. An empty trip stamps the epoch.
EPOCH = "19700101T000000Z"


def stamp_for(con, trip_id: int) -> str:
    row = con.execute(
        "SELECT max(f.created_at) FROM item_fields f JOIN items i ON i.id = f.item_id "
        "WHERE i.trip_id=?", (trip_id,)).fetchone()
    top = max([v for v in (row[0], con.execute(
        "SELECT max(created_at) FROM items WHERE trip_id=?", (trip_id,)).fetchone()[0]) if v],
        default=None)
    try:
        return datetime.strptime(top, "%Y-%m-%d %H:%M:%S").strftime("%Y%m%dT%H%M%SZ")
    except (TypeError, ValueError):
        return EPOCH


def body(con, trip_id: int, entries: Iterable[Entry] | None = None) -> bytes:
    """What `GET /calendar` answers, the same bytes at every request until the data
    changes. One function for the route and the carried copy, as the kit's."""
    from ..timeline import build as build_timeline
    name = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()["name"]
    entries = build_timeline(con, trip_id) if entries is None else entries
    return build(entries, name, stamp_for(con, trip_id)).encode()


def build(entries: Iterable[Entry], trip_name: str, stamp: str = EPOCH) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//hmtrip//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_esc(trip_name)}"]
    host = _uid_host()

    for e in entries:
        if not e.start:
            continue  # an undated wish is not a calendar event
        def val(name: str) -> str:
            return str(e.fields.get(name, {}).get("value", "") or "")

        start_tz, start = _dt(e.start, val("start_tz") or None)
        lines += ["BEGIN:VEVENT",
                  f"UID:hmtrip-{e.item_id}@{host}",
                  f"DTSTAMP:{stamp}",
                  f"DTSTART{start_tz}:{start}"]
        if e.end:
            end_tz, end = _dt(e.end, val("end_tz") or val("start_tz") or None)
            lines.append(f"DTEND{end_tz}:{end}")

        lines.append(f"SUMMARY:{_esc(e.title)}")

        detail = []
        for label, name in (("Confirmation", "confirmation"), ("Coach", "coach"),
                            ("Party", "guests"), ("Door code", "access_code"),
                            ("Phone", "phone"), ("Price", "price")):
            if val(name):
                detail.append(f"{label}: {val(name)}")
        seats = e.fields.get("seats", {}).get("value")
        if seats:
            detail.append("Seats: " + ", ".join(seats))
        tickets = e.fields.get("ticket_numbers", {}).get("value")
        if tickets:
            detail.append("Tickets: " + ", ".join(tickets))
        if detail:
            lines.append(f"DESCRIPTION:{_esc(chr(10).join(detail))}")

        where = val("from_name") or val("place_name") or val("address")
        if where:
            lines.append(f"LOCATION:{_esc(where)}")
        lat = e.fields.get("from_lat", {}).get("value") or e.fields.get("lat", {}).get("value")
        lng = e.fields.get("from_lng", {}).get("value") or e.fields.get("lng", {}).get("value")
        if lat is not None and lng is not None:
            lines.append(f"GEO:{lat};{lng}")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"
