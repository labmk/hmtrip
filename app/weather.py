"""Weather for each day of a trip, from Open-Meteo.

Open-Meteo because it is the one that fits the premises: no API key, no account,
no per-request attribution header, CC-BY data, and a free tier meant for exactly
this scale. Nothing about the family's itinerary leaves the box beyond a
latitude, a longitude and a date range — and those go from the *server*, once
per day per place, not from anybody's browser.

**Where you are on a given day comes from the timeline**, which is the point of
putting this next to it: the stay covering that night, or failing that the place
the last journey of the day left you. So the bar under Tuesday is the weather in
Madrid because that is where Tuesday is, without anyone choosing a city.

**The 16-day cliff is real and is not papered over.** A forecast does not exist
for a trip in November, and inventing one would be worse than an empty strip. So
beyond the forecast horizon this falls back to **climatology** — the same
calendar days averaged over the last five years from the archive API — and says
plainly that it is typical weather rather than a forecast. The two are drawn
differently for the same reason.

Nothing here ever blocks a page. The cache is served immediately and refreshed
on a background thread, because a trip page that waits on somebody else's API is
a trip page that fails in a hotel lobby.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import outside

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ATTRIBUTION = "Weather: Open-Meteo"

CACHE = Path(os.environ.get("HMTRIP_WEATHER_CACHE", "/data/weather"))
# A forecast changes through the day but not by the minute, and a trip page is
# opened dozens of times an hour while packing.
TTL = 3 * 3600
# How far out Open-Meteo will forecast. Past this, climatology or nothing.
HORIZON_DAYS = 15
CLIMATE_YEARS = 5

_lock = threading.Lock()
_running: set[str] = set()

# WMO weather codes, folded to the handful of states worth drawing. The full
# table has 28 values and no phone-sized card benefits from telling drizzle
# apart from light drizzle.
WMO = {
    0: ("clear", "☀️"), 1: ("mostly-clear", "🌤️"), 2: ("partly-cloudy", "⛅"),
    3: ("cloudy", "☁️"), 45: ("fog", "🌫️"), 48: ("fog", "🌫️"),
    51: ("drizzle", "🌦️"), 53: ("drizzle", "🌦️"), 55: ("drizzle", "🌦️"),
    56: ("drizzle", "🌦️"), 57: ("drizzle", "🌦️"),
    61: ("rain", "🌧️"), 63: ("rain", "🌧️"), 65: ("rain", "🌧️"),
    66: ("rain", "🌧️"), 67: ("rain", "🌧️"),
    71: ("snow", "🌨️"), 73: ("snow", "🌨️"), 75: ("snow", "🌨️"), 77: ("snow", "🌨️"),
    80: ("showers", "🌦️"), 81: ("showers", "🌦️"), 82: ("showers", "🌦️"),
    85: ("snow", "🌨️"), 86: ("snow", "🌨️"),
    95: ("thunderstorm", "⛈️"), 96: ("thunderstorm", "⛈️"), 99: ("thunderstorm", "⛈️"),
}


@dataclass
class Day:
    day: date
    tmin: float
    tmax: float
    code: int = 0
    typical: bool = False        # climatology, not a forecast

    @property
    def icon(self) -> str:
        return WMO.get(self.code, ("cloudy", "☁️"))[1]

    @property
    def state(self) -> str:
        return WMO.get(self.code, ("cloudy", "☁️"))[0]


def _cache_path(key: str) -> Path:
    return CACHE / f"{key}.json"


def _read_cache(key: str) -> tuple[dict | None, float]:
    path = _cache_path(key)
    try:
        return json.loads(path.read_text()), path.stat().st_mtime
    except Exception:
        return None, 0.0


def _write_cache(key: str, data: dict) -> None:
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        _cache_path(key).write_text(json.dumps(data))
    except OSError:
        pass                     # a cache is an optimisation, not a requirement


def _get(url: str, params: dict, timeout: float = 8.0) -> dict | None:
    if os.environ.get("HMTRIP_WEATHER", "1") == "0":
        return None
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{query}",
                                 headers={"User-Agent": "hmtrip/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _fetch_forecast(lat: float, lng: float, start: date, end: date) -> dict | None:
    return _get(FORECAST_URL, {
        "latitude": round(lat, 2), "longitude": round(lng, 2),
        "daily": "weather_code,temperature_2m_max,temperature_2m_min",
        "timezone": "auto", "start_date": start.isoformat(),
        "end_date": end.isoformat()})


def _fetch_climate(lat: float, lng: float, start: date, end: date) -> dict | None:
    """Typical weather for these calendar days, from the last few years.

    The archive lags real time by about five days, so the window is taken from
    *past* years — asking for last year's copy of a date that has not happened
    yet returns nothing at all.
    """
    out: dict[str, list[float]] = {}
    for years_back in range(1, CLIMATE_YEARS + 1):
        try:
            a = start.replace(year=start.year - years_back)
            b = end.replace(year=end.year - years_back)
        except ValueError:                       # 29 February
            continue
        got = _get(ARCHIVE_URL, {
            "latitude": round(lat, 2), "longitude": round(lng, 2),
            "daily": "temperature_2m_max,temperature_2m_min",
            "timezone": "auto", "start_date": a.isoformat(), "end_date": b.isoformat()})
        daily = (got or {}).get("daily") or {}
        for i, stamp in enumerate(daily.get("time", [])):
            key = stamp[5:]                      # MM-DD
            hi = daily["temperature_2m_max"][i]
            lo = daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            out.setdefault(key, []).append(hi)
            out.setdefault(f"lo{key}", []).append(lo)
    if not out:
        return None
    return {"climate": out}


def _refresh(key: str, lat: float, lng: float, start: date, end: date,
             climate: bool) -> None:
    data = (_fetch_climate(lat, lng, start, end) if climate
            else _fetch_forecast(lat, lng, start, end))
    if data:
        _write_cache(key, data)
    with _lock:
        _running.discard(key)


def _ensure(key: str, lat: float, lng: float, start: date, end: date,
            climate: bool, block: bool) -> dict | None:
    outside.read(_cache_path(key))
    cached, age = _read_cache(key)
    fresh = cached is not None and (time.time() - age) < TTL
    if fresh:
        outside.again(TTL - (time.time() - age))
        return cached
    outside.again()
    if block:
        _refresh(key, lat, lng, start, end, climate)
        return _read_cache(key)[0] or cached
    if cached is None:
        # Nothing to show and nothing to fall back to. A short wait beats an
        # empty strip on the first view of a trip — and it is short precisely
        # once, because after it there is always a cache to serve while a
        # refresh happens behind the page.
        data = (_fetch_climate(lat, lng, start, end) if climate
                else _fetch_forecast(lat, lng, start, end))
        if data:
            _write_cache(key, data)
            outside.read(_cache_path(key))
            return data
        return None
    with _lock:
        if key not in _running:
            _running.add(key)
            threading.Thread(target=_refresh, name="weather",
                             args=(key, lat, lng, start, end, climate),
                             daemon=True).start()
    # Stale is better than blank, and blank is better than a page that hangs.
    return cached


def days(lat: float, lng: float, start: date, end: date, *,
         today: date | None = None, block: bool = False) -> dict[date, Day]:
    """Daily weather for one place across a date range."""
    today = today or date.today()
    horizon = today + timedelta(days=HORIZON_DAYS)
    key = f"{round(lat, 2)}_{round(lng, 2)}_{start}_{end}"
    out: dict[date, Day] = {}

    near_end = min(end, horizon)
    if start <= near_end:
        data = _ensure(f"f_{key}", lat, lng, max(start, today), near_end, False, block)
        daily = (data or {}).get("daily") or {}
        for i, stamp in enumerate(daily.get("time", [])):
            hi = daily["temperature_2m_max"][i]
            lo = daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            out[date.fromisoformat(stamp)] = Day(
                date.fromisoformat(stamp), lo, hi,
                (daily.get("weather_code") or [0] * (i + 1))[i] or 0)

    if end > horizon:
        far_start = max(start, horizon + timedelta(days=1))
        data = _ensure(f"c_{key}", lat, lng, far_start, end, True, block)
        climate = (data or {}).get("climate") or {}
        cursor = far_start
        while cursor <= end:
            highs = climate.get(cursor.strftime("%m-%d")) or []
            lows = climate.get("lo" + cursor.strftime("%m-%d")) or []
            if highs and lows:
                out[cursor] = Day(cursor, sum(lows) / len(lows),
                                  sum(highs) / len(highs), 0, typical=True)
            cursor += timedelta(days=1)
    return out


# --- where the trip is, day by day ----------------------------------------

def places_by_day(entries) -> dict[date, tuple[float, float]]:
    """One coordinate per day: where you actually are.

    A stay covering the night wins — that is where you wake up. Otherwise the
    last journey of the day, at the end it leaves you. A day with neither
    inherits from the day before, because a trip is continuous even when its
    records are not.
    """
    from .model import LODGING, TRANSPORT
    out: dict[date, tuple[float, float]] = {}

    def coord(e, prefix=""):
        lat = e.fields.get(f"{prefix}lat", {}).get("value")
        lng = e.fields.get(f"{prefix}lng", {}).get("value")
        return (float(lat), float(lng)) if lat is not None and lng is not None else None

    for e in entries:
        if e.kind != LODGING or not e.start:
            continue
        here = coord(e)
        if not here:
            continue
        night = e.start.date()
        last = (e.end or e.start).date()
        while night <= last:
            out[night] = here
            night += timedelta(days=1)

    for e in entries:
        if e.kind != TRANSPORT or not e.start:
            continue
        arrival = coord(e, "to_")
        if arrival:
            out.setdefault((e.end or e.start).date(), arrival)
        departure = coord(e, "from_")
        if departure:
            out.setdefault(e.start.date(), departure)

    if out:
        first, last = min(out), max(out)
        cursor, held = first, out[first]
        while cursor <= last:
            held = out.get(cursor, held)
            out[cursor] = held
            cursor += timedelta(days=1)
    return out


def for_trip(con, trip_id: int, entries=None, *, today: date | None = None,
             block: bool = False) -> dict[date, Day]:
    """Weather for every day of a trip, at wherever the trip is that day."""
    from . import timeline
    entries = entries if entries is not None else timeline.build(con, trip_id)
    places = places_by_day(entries)
    if not places:
        return {}
    today = today or date.today()
    out: dict[date, Day] = {}
    # Group consecutive days at one place into a single request: five days in
    # Madrid is one call, not five.
    runs: list[tuple[tuple[float, float], date, date]] = []
    for day in sorted(places):
        here = places[day]
        if runs and runs[-1][0] == here and day - runs[-1][2] == timedelta(days=1):
            runs[-1] = (here, runs[-1][1], day)
        else:
            runs.append((here, day, day))
    for (lat, lng), start, end in runs:
        if end < today:
            continue                      # the past needs no forecast
        out.update(days(lat, lng, max(start, today), end, today=today, block=block))
    return out


# --- drawing --------------------------------------------------------------

# The gradient the clock-weather-card uses, cut down to the stops that matter
# in a European summer: cool green through yellow to hot orange.
SCALE = [(-10, "#4a90d9"), (0, "#7fc9a2"), (10, "#8ed081"), (18, "#d7e06a"),
         (24, "#f2d05a"), (30, "#f0a04b"), (36, "#e2643c"), (42, "#c8352d")]


def colour(temp: float) -> str:
    """Interpolate the scale. A bar coloured by its own temperature is the
    whole idea: 15→34 and 24→31 must not look alike."""
    if temp <= SCALE[0][0]:
        return SCALE[0][1]
    if temp >= SCALE[-1][0]:
        return SCALE[-1][1]
    for (t0, c0), (t1, c1) in zip(SCALE, SCALE[1:]):
        if t0 <= temp <= t1:
            f = (temp - t0) / (t1 - t0) if t1 != t0 else 0
            a = tuple(int(c0[i:i + 2], 16) for i in (1, 3, 5))
            b = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
            mix = tuple(round(a[i] + (b[i] - a[i]) * f) for i in range(3))
            return "#%02x%02x%02x" % mix
    return SCALE[-1][1]


def span(forecast: dict[date, Day]) -> tuple[float, float]:
    """The trip's whole temperature range, which every bar is measured against.

    Scaling each bar to itself would make a 24–31° day and a 15–34° day the
    same width, which is precisely the comparison the strip exists to make.
    """
    if not forecast:
        return (0.0, 1.0)
    lo = min(d.tmin for d in forecast.values())
    hi = max(d.tmax for d in forecast.values())
    return (lo, hi if hi > lo else lo + 1)
