"""Widgets (contract 2.29, hmkit contract/spec.md §11 `widgets`): the cards HMC puts on a home
screen, a lock screen or a TV for the person.

Two cards, both `personal` (where someone travels is theirs, not the room's), each left out when
it has nothing to say:

- `next-trip`, a `stat`: days until the next trip starts, or which day of it this is while it
  runs. The next trip is the live trip whose span ends today or later, soonest start first.
  Before it, `starts` is the moment of its first entry; while it runs, `note` is its next leg.
  `places` are the trip's own records around where the person is that day (`_places`).
- `next-legs`, a `list`: the next departures and check-ins on the person's live trips, at most
  five. A leg with a zone carries `at`; one without compares by day only, since its wall clock
  has no honest offset (views._moment).

Both have role `trip`, so a phone's Trip widget finds them.

The GET changes nothing; the trips are the ones `accounts.trips_for` shows the person.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from . import accounts, feed, gplaces, home, i18n, timeline, trips, views
from .model import DOCREF, LODGING, TRANSPORT, normalise_place

ROWS = 5
PLACES = 30         # the contract's most (§11 `places`)
AROUND_KM = 30      # a city and its airport; the next city is another map


def _title(key: str) -> dict[str, str]:
    """A text per language, `en` always (§13)."""
    return {lang["code"]: i18n.strings(lang["code"]).get(key, key)[:40] for lang in i18n.available()}


def _live(con: sqlite3.Connection, account) -> list[sqlite3.Row]:
    return [t for t in accounts.trips_for(con, account) if not t["archived"]]


def _coords(lat, lng) -> tuple[float, float] | None:
    try:
        at = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    return at if abs(at[0]) <= 90 and abs(at[1]) <= 180 else None      # NaN fails both


def _point(e: timeline.Entry, info: dict) -> tuple[float, float] | None:
    """Where an entry is: what its documents say, else what Google said. A journey is where it ends."""
    if e.kind == TRANSPORT:
        return _coords(views._value(e, "to_lat"), views._value(e, "to_lng"))
    found = info.get(e.item_id)
    return (_coords(views._value(e, "lat"), views._value(e, "lng"))
            or (_coords(found["lat"], found["lng"]) if found else None))


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2)
    return 2 * 6371.0 * math.asin(math.sqrt(min(1.0, h)))


def _anchor(entries: list[timeline.Entry], info: dict, day: date) -> tuple[float, float] | None:
    """Where the person is on `day`: the stay covering it (the one entered last on a changeover day),
    else the last place reached; before the trip, its first stay or first place."""
    placed = [(e, at) for e in entries if e.start and (at := _point(e, info))]
    stays = [(e, at) for e, at in placed if e.kind == LODGING]
    begun = [x for x in placed if x[0].start.date() <= day]
    here = [x for x in stays if x[0].start.date() <= day <= (x[0].end or x[0].start).date()]
    if here or begun:
        return max(here or begun, key=lambda x: x[0].start)[1]
    return min(stays or placed, key=lambda x: x[0].start)[1] if placed else None


def _places(entries: list[timeline.Entry], info: dict, day: date) -> list[dict]:
    """The trip's own records around the anchor, stays first, then the nearest. A record without
    coordinates is left out; nothing beyond the trip is suggested."""
    anchor = _anchor(entries, info, day)
    if anchor is None:
        return []
    found = []
    for e in entries:
        if e.kind == TRANSPORT:
            ends = [(views._value(e, f"{side}_name"), "transport",
                     _coords(views._value(e, f"{side}_lat"), views._value(e, f"{side}_lng")))
                    for side in ("from", "to")]
        elif e.kind == DOCREF:
            continue
        else:
            row = info.get(e.item_id)
            kind = "stay" if e.kind == LODGING else "eat" if row and row["eat"] else "see"
            ends = [(views._value(e, "place_name") or e.title, kind, _point(e, info))]
        for name, kind, at in ends:
            name = " ".join(str(name or "").split())[:80]
            if name and at and (km := _km(anchor, at)) <= AROUND_KM:
                found.append((kind != "stay", km, {"name": name, "kind": kind, "lat": at[0], "lon": at[1],
                                                   "uri": f"hm://{feed.APP}/record/{e.item_id}"}))
    found.sort(key=lambda x: x[:2])
    out: dict = {}
    for _, _, p in found:
        out.setdefault((p["kind"], normalise_place(p["name"]) or p["name"].lower()), p)
    return list(out.values())[:PLACES]


def _starts(con: sqlite3.Connection, entries: list[timeline.Entry], start: date) -> str | None:
    """The first entry's moment; without a zone, midnight of that day at home, else none."""
    first = next((e for e in entries if e.start), None)
    if first and (at := views._moment(first, first.start, "start_tz")):
        return at
    zone = (home.load(con) or {}).get("timezone")
    try:
        return datetime.combine(start, time(), ZoneInfo(zone)).isoformat() if zone else None
    except (KeyError, ValueError, OSError):
        return None


def _next_trip(con: sqlite3.Connection, account, now: datetime, t: i18n.T) -> dict | None:
    today = now.date()
    spans = [(s, tr) for tr in _live(con, account) if (s := trips.span(con, tr["id"])) and s[1] >= today]
    if not spans:
        return None
    (start, end), tr = min(spans, key=lambda x: (x[0][0], x[1]["id"]))
    entries = timeline.build(con, tr["id"])
    note, more = f"{tr['name']} · {start:%d.%m}", {}
    if start > today:
        value, unit = str((start - today).days), t("widgetDays")
        if at := _starts(con, entries, start):
            more["starts"] = at
    else:
        value, unit = f"{(today - start).days + 1}/{(end - start).days + 1}", t("widgetDay")
        if leg := next((e for e in entries if _upcoming(e, now)), None):
            note = f"{leg.title[:50]} · {_when(leg)}"
    if places := _places(entries, gplaces.cached(con, [e.item_id for e in entries]), today):
        more["places"] = places
    return {"id": "next-trip", "role": "trip", "title": _title("widgetNextTrip"), "template": "stat",
            "data": {"value": value[:24], "unit": unit[:12],
                     "note": note[:80]},
            "uri": f"hm://{feed.APP}/trip/{tr['id']}", "sensitivity": "personal",
            "refresh": 3600 if start > today else 900, **more}


def _upcoming(e: timeline.Entry, now: datetime) -> bool:
    if e.start is None or e.kind not in (TRANSPORT, LODGING):
        return False
    at = views._moment(e, e.start, "start_tz")
    if at:
        return datetime.fromisoformat(at) >= now
    return e.start.date() >= now.date()


def _when(e: timeline.Entry) -> str:
    clock = timeline.clock_span(e) if views._timed(e) else ""
    return " · ".join(p for p in (f"{e.start:%d.%m}", clock) if p)


def _next_legs(con: sqlite3.Connection, account, now: datetime) -> dict | None:
    legs = [(tr["id"], e) for tr in _live(con, account)
            for e in timeline.build(con, tr["id"]) if _upcoming(e, now)]
    legs.sort(key=lambda x: (x[1].start, x[1].item_id))
    if not legs:
        return None
    rows = []
    for _, e in legs[:ROWS]:
        where = (" → ".join(p for p in (views._value(e, "from_name"), views._value(e, "to_name")) if p)
                 if e.kind == TRANSPORT else views._value(e, "place_name")) or ""
        row = {"text": e.title[:80], "sub": " · ".join(p for p in (_when(e), where) if p)[:80],
               "uri": f"hm://{feed.APP}/record/{e.item_id}"}
        if at := views._moment(e, e.start, "start_tz"):
            row["at"] = at
        rows.append(row)
    return {"id": "next-legs", "role": "trip", "title": _title("widgetNextLegs"), "template": "list",
            "data": {"rows": rows}, "uri": f"hm://{feed.APP}/trip/{legs[0][0]}",
            "sensitivity": "personal", "refresh": 900}


def cards(con: sqlite3.Connection, account, language: str | None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    t = i18n.translator(language)
    found = (_next_trip(con, account, now, t), _next_legs(con, account, now))
    return {"cards": [c for c in found if c]}
