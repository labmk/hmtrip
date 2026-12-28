"""Reference data — turning codes into places.

This is the direct fix for the most visible failure of the TREK trial: the UI
showed `0017000 → 0003216` because KItinerary reports Renfe's raw operator code
in the station `name`, while separately providing `identifier: uic:7117000` and
exact coordinates. The information needed to say "Madrid-Chamartín" was present
the whole time and nothing looked it up.

Deliberately a **local lookup, not a geocoder call**. Reverse-geocoding the
coordinates was tried during the trial and is unreliable: at zoom 18 Nominatim
returned "La Premiosa" and a street name for two of the four stations, because a
station's centroid is surrounded by POIs. A curated code table is exact, has no
rate limit, and works with the network off — which matters for a tool whose
whole point is documents that still work with no signal.

Sources, both open and rebuildable via tools/build_reference.py:
  * trainline-eu/stations — ~72k European stations, UIC + name + tz
  * OurAirports          — ~80k airports, IATA/ICAO + name + tz
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "reference.sqlite"


@dataclass
class Place:
    name: str
    lat: float | None
    lng: float | None
    timezone: str | None
    country: str | None
    source: str
    # The city. Present for airports, where the airport's own name says almost
    # nothing about where you have landed.
    city: str | None = None


class Reference:
    """Read-only code→place lookup. Missing database degrades to no-op.

    Absence must never break ingest: a station we cannot name is still a station
    with correct coordinates and a correct time, and the raw code stays visible.
    Silently returning nothing is the honest behaviour.
    """

    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path or DEFAULT_DB)
        self._con: sqlite3.Connection | None = None
        if self.path.exists():
            self._con = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            self._con.row_factory = sqlite3.Row

    @property
    def available(self) -> bool:
        return self._con is not None

    def lookup(self, code: str | None) -> Place | None:
        """Accepts 'uic:7117000', 'iata:AGP', a bare UIC number, or a bare
        3-letter IATA code."""
        if not code or self._con is None:
            return None
        raw = str(code).strip()
        scheme, _, value = raw.partition(":")
        scheme, value = (scheme.lower(), value) if value else ("", raw)

        if scheme == "uic" or (not scheme and re.fullmatch(r"\d{5,9}", value)):
            return self._uic(value)
        if scheme in ("iata", "airport") or (not scheme and re.fullmatch(r"[A-Za-z]{3}", value)):
            return self._iata(value.upper())
        return None

    def _uic(self, value: str) -> Place | None:
        # Renfe prints a 7-digit national code; the UIC form prefixes the country
        # (71 = Spain). Try as given, then without the country prefix, so both
        # "7117000" and "0017000" find the same station.
        candidates = [value.lstrip("0"), value]
        if len(value) >= 7:
            candidates.append(value[2:].lstrip("0"))
        for cand in dict.fromkeys(candidates):
            row = self._con.execute(
                "SELECT * FROM stations WHERE uic=? OR uic_national=? LIMIT 1",
                (cand, cand)).fetchone()
            if row:
                return Place(row["name"], row["lat"], row["lng"], row["timezone"],
                             row["country"], "trainline-eu")
        return None

    def _iata(self, value: str) -> Place | None:
        row = self._con.execute(
            "SELECT * FROM airports WHERE iata=? LIMIT 1", (value,)).fetchone()
        if not row:
            return None
        # `municipality` is missing from databases built before it was added;
        # a reference file older than the code must not break a lookup.
        try:
            city = row["municipality"]
        except (IndexError, KeyError):
            city = None
        return Place(row["name"], row["lat"], row["lng"], row["timezone"],
                     row["country"], "ourairports", city)


    def by_name(self, name: str | None) -> Place | None:
        """A station looked up by the name printed on the ticket.

        THE MAP HAD NOTHING TO DRAW FOR HALF A TRIP because of this gap. The
        code path above only fires when a document carries a UIC or IATA code,
        and the Deutsche Bahn tickets on the live France trip carry names —
        `Nürnberg Hbf`, `Stuttgart Hbf` — and no codes. Every German leg was
        therefore stored with no coordinates, the map drew only the Paris
        points, and nothing said why: a journey with no coordinates is simply
        absent from it.

        Exact, case-insensitive match, and **it refuses to guess**: rows without
        coordinates are ignored, and if what remains describes more than one
        place the answer is None. "Stuttgart Hbf" is three rows in this data —
        one located, two not — which is the case that has to work; two rows in
        different cities would be the case that must not.
        """
        if not name or self._con is None:
            return None
        text = " ".join(str(name).split())
        if not text:
            return None
        rows = self._con.execute(
            "SELECT * FROM stations WHERE lower(name)=lower(?) "
            "AND lat IS NOT NULL AND lng IS NOT NULL", (text,)).fetchall()
        if not rows:
            return None
        spots = {(round(r["lat"], 3), round(r["lng"], 3)) for r in rows}
        if len(spots) != 1:
            return None
        r = rows[0]
        return Place(r["name"], r["lat"], r["lng"], r["timezone"],
                     r["country"], "trainline-eu")


def enrich(fields: dict, ref: Reference) -> dict:
    """Return reference-sourced field values for a transport item.

    Only ever *adds*: a name already stated by the document is left alone unless
    it is obviously a bare operator code, because the printed name is what the
    traveller will see on the departure board.
    """
    out: dict = {}
    if not ref.available:
        return out
    for side in ("from", "to"):
        place = ref.lookup(fields.get(f"{side}_code"))
        if place is None:
            # No code on the ticket: try the printed name. Adds coordinates
            # and a timezone, never a name — the name is already the one the
            # traveller will read on the board.
            place = ref.by_name(fields.get(f"{side}_name"))
        if place is None:
            continue
        current = str(fields.get(f"{side}_name") or "")
        if not current or re.fullmatch(r"\d{4,9}", current):
            out[f"{side}_name"] = place.name
        if fields.get(f"{side}_lat") is None and place.lat is not None:
            out[f"{side}_lat"] = place.lat
        if fields.get(f"{side}_lng") is None and place.lng is not None:
            out[f"{side}_lng"] = place.lng
        tz_field = "start_tz" if side == "from" else "end_tz"
        if not fields.get(tz_field) and place.timezone:
            out[tz_field] = place.timezone
    return out
