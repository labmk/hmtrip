"""Live departures — platform and delay, where anybody publishes them.

**Live is live. If it is not live, this shows nothing.** No spinner, no
"unknown", no yesterday's platform: a stale track number sends somebody to the
wrong end of a station, which is worse than making them read the board.

The source is **Transitous** (`api.transitous.org`), a community MOTIS instance
that aggregates the GTFS and GTFS-RT feeds operators publish. No key, no
account. What it can answer was measured, not assumed:

* **Nürnberg Hbf** — `realTime: true`, `track: "4"`, scheduled against actual
  departure. Platform and delay, which is the whole feature.
* **Málaga-María Zambrano, Madrid Atocha, València Joaquín Sorolla** — the
  Renfe, Ouigo and RENFE-Larga-Distancia feeds are all there, and every one
  answers `realTime: false` with `track: null`. **Spain publishes the timetable
  and not the board**, so on a Spanish trip this module correctly shows
  nothing.

**Flights are not covered and cannot be, for free.** ADS-B services (OpenSky,
adsb.lol, adsb.fi — all reachable and all free) answer "is that aircraft
airborne and where", which is not the passenger's question: gate, terminal and
departure status come from schedule data that only commercial providers sell
(AeroDataBox, FlightAware, Cirium). Rather than half-answer it with an aircraft
position, flights are left alone until somebody buys a key.

Two rules keep this from becoming a liability:

* **Only what is imminent.** A record departing in six days gets no lookup —
  the platform is not published that far ahead and nobody is standing at the
  station. That also keeps a volunteer-run service barely touched.
* **Never block the page.** Every lookup runs against a deadline; whatever has
  not answered by then is simply absent from the render.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

BASE = os.environ.get("HMTRIP_LIVE_URL", "https://api.transitous.org/api/v1")
# Per request. The page must render either way, so this is small on purpose.
TIMEOUT = float(os.environ.get("HMTRIP_LIVE_TIMEOUT", "2.5"))
# Total budget for a page's worth of lookups, whatever the number of records.
BUDGET = float(os.environ.get("HMTRIP_LIVE_BUDGET", "3.0"))
# How far ahead a departure is worth asking about.
HORIZON = timedelta(hours=int(os.environ.get("HMTRIP_LIVE_HORIZON", "6")))
# A departure matches a record if it is within this of the booked time.
MATCH = timedelta(minutes=25)
CACHE_TTL = 60.0

# A volunteer-run service. Identify honestly, cache, and never poll. The
# contact is this deployment's own host when it has one, never a name written
# into the code (hmkit blocks/oss.md).
_HOST = os.environ.get("HMTRIP_PASSKEY_RP", "").strip().lower()
UA = (f"hmtrip/1.0 (+https://{_HOST}; household travel tool)" if _HOST
      else "hmtrip/1.0 (self-hosted household travel tool)")

_boards: dict[tuple[str, int], tuple[float, list[dict]]] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class Live:
    """What the operator is saying right now about one departure."""
    track: str
    scheduled: datetime | None
    actual: datetime | None
    cancelled: bool
    source: str

    @property
    def delay_minutes(self) -> int:
        if not (self.scheduled and self.actual):
            return 0
        return round((self.actual - self.scheduled).total_seconds() / 60)


def _get(path: str, params: dict) -> dict | list | None:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        # Every failure is the same failure here: no live data. The page says
        # nothing rather than apologising.
        return None


def stop_id(con: sqlite3.Connection, name: str) -> str | None:
    """The feed's id for a station, remembered once.

    Station names on tickets are close enough to the feeds' own
    ("Málaga-María Zambrano"), and the answer does not change, so it is looked
    up once per name and kept — a geocode per page view would be rude to a
    service somebody runs for free.
    """
    key = " ".join(str(name or "").split()).lower()
    if not key:
        return None
    row = con.execute("SELECT stop_id FROM live_stops WHERE name_key=?",
                      (key,)).fetchone()
    if row is not None:
        return row["stop_id"] or None

    found = _get("/geocode", {"text": name})
    stop = ""
    if isinstance(found, list):
        for entry in found:
            if entry.get("type") == "STOP":
                stop = str(entry.get("id") or "")
                break
    # Remembered even when empty: a station nothing knows about should be asked
    # about once, not on every render.
    con.execute("INSERT OR REPLACE INTO live_stops(name_key, stop_id, resolved_at) "
                "VALUES(?,?,datetime('now'))", (key, stop))
    con.commit()
    return stop or None


def board(stop: str, when: datetime) -> list[dict]:
    """Departures around `when`, cached for a minute."""
    key = (stop, int(when.timestamp() // 60))
    now = time.monotonic()
    with _lock:
        cached = _boards.get(key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]
    data = _get("/stoptimes", {
        "stopId": stop, "n": 24, "arriveBy": "false",
        "time": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    rows = (data or {}).get("stopTimes") or [] if isinstance(data, dict) else []
    with _lock:
        _boards[key] = (now, rows)
    return rows


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _matches(row: dict, e, booked: datetime) -> bool:
    place = row.get("place") or {}
    when = _parse(place.get("scheduledDeparture")) or _parse(place.get("departure"))
    if not when or abs(when - booked) > MATCH:
        return False
    # A train number in the record is the strongest signal there is; without
    # one, closeness in time has to do.
    number = "".join(ch for ch in str(
        e.fields.get("number", {}).get("value", "") or "") if ch.isdigit())
    if not number:
        return True
    haystack = f"{row.get('routeShortName') or ''} {row.get('tripShortName') or ''}"
    digits = "".join(ch for ch in haystack if ch.isdigit())
    return number in digits or digits in number or not digits


def for_entry(con: sqlite3.Connection, e, *, now: datetime | None = None) -> Live | None:
    """The live line for one journey, or None — which is most of the time."""
    from .model import TRANSPORT
    now = now or datetime.now()
    if e.kind != TRANSPORT or not e.start:
        return None
    if not (now - timedelta(minutes=30) <= e.start <= now + HORIZON):
        return None
    station = str(e.fields.get("from_name", {}).get("value", "") or "")
    stop = stop_id(con, station)
    if not stop:
        return None
    booked = e.start.replace(tzinfo=e.start.tzinfo or timezone.utc)
    for row in board(stop, e.start):
        if not _matches(row, e, booked):
            continue
        place = row.get("place") or {}
        track = str(place.get("track") or place.get("scheduledTrack") or "")
        scheduled = _parse(place.get("scheduledDeparture"))
        actual = _parse(place.get("departure"))
        cancelled = bool(row.get("cancelled") or row.get("tripCancelled"))
        live = bool(row.get("realTime"))
        # Nothing live and no platform is nothing worth showing. This is the
        # Spanish case: the feed knows the timetable, which the ticket already
        # said.
        if not (live or track or cancelled):
            return None
        return Live(track=track, scheduled=scheduled, actual=actual,
                    cancelled=cancelled,
                    source=str(row.get("agencyName") or "").strip())
    return None


def for_entries(con_factory, entries, *, now: datetime | None = None) -> dict:
    """`{item_id: Live}` for whatever answers inside the budget.

    Runs the lookups in threads against one deadline. A slow or dead upstream
    costs the page `BUDGET` seconds at worst and shows nothing, which is the
    same thing it shows when the operator publishes nothing.
    """
    now = now or datetime.now()
    candidates = [e for e in entries
                  if e.start and now - timedelta(minutes=30) <= e.start <= now + HORIZON]
    if not candidates:
        return {}
    out: dict = {}

    def one(entry):
        con = con_factory()
        try:
            found = for_entry(con, entry, now=now)
            if found:
                out[entry.item_id] = found
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            con.close()

    with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as pool:
        wait([pool.submit(one, e) for e in candidates], timeout=BUDGET)
    return out
