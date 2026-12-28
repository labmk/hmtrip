"""Path A for Apple Wallet passes — `pass.json`, read directly.

KItinerary ships 31 pkpass extractors and every one is vendor-specific, so an
issuer it does not know yields nothing at all. Worse, for one it *does* know it
can yield less than the file contains: from a Ryanair boarding pass it returns
`departureDay` — a bare date — while the pass itself carries
`departTime: 2026-08-14T11:45Z` in plain sight. Filed as a date, that flight
departed at midnight, which then made the taxi before it impossible and the
night before it unaccounted: **one silent downgrade, three false alarms.**

A pass is structured JSON regardless of issuer, so this reads it as a peer of
the barcode path rather than as prose. It emits only what the file states.

**The timezone trap:** boarding-pass time fields are written as
`2026-08-14T11:45Z` together with `ignoresTimeZone: true`. That `Z` is a lie of
convenience — the value is local wall-clock time at the departure airport, and
the flag says so. Reading it as UTC shifts a summer European departure by two
hours, which is exactly the sort of error nobody notices until the gate closes.
So the zone is dropped and the wall time kept, which is what `start_local` means.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from ..model import ExtractedItem, TRANSPORT

# Same confidence as the barcode path: this is a parse of a structured file, not
# a reading of prose. Below 1.0 so a human correction still outranks it.
CONFIDENCE = 0.95

_TRANSIT = {
    "PKTransitTypeAir": "flight",
    "PKTransitTypeTrain": "train",
    "PKTransitTypeBus": "bus",
    "PKTransitTypeBoat": "ferry",
    "PKTransitTypeGeneric": "transfer",
}

# Wallet field keys carry no schema, only convention. These are the ones seen on
# real passes; anything else is left to the model on path B rather than guessed.
_DEPART_KEYS = ("departtime", "departuretime", "boardingtime", "departure")
_NUMBER_KEYS = ("flight", "flightnumber", "train", "trainnumber", "service")
_PNR_KEYS = ("recordlocator", "confirmation", "confirmationnumber", "pnr",
             "bookingreference", "reservation")
_SEAT_KEYS = ("seat", "seatnumber")
_COACH_KEYS = ("coach", "car", "wagon")
_PASSENGER_KEYS = ("passenger", "passengername", "name", "traveler", "traveller")
_GATE_KEYS = ("gate",)
_ORIGIN_KEYS = ("origin", "from", "departurestation", "source")
_DEST_KEYS = ("destination", "to", "arrivalstation", "dest")


def _wall_time(value: Any) -> str | None:
    """An ISO-ish wallet timestamp as a local wall time, zone discarded.

    `2026-08-14T11:45Z` -> `2026-08-14T11:45:00`. Seconds are filled in so the
    value matches the shape every other extractor produces; a bare date is
    returned unchanged and callers decide what to do with it.
    """
    text = str(value or "").strip()
    if len(text) < 10 or text[4] != "-" or text[7] != "-":
        return None
    if len(text) == 10:
        return text
    # Drop the zone designator BEFORE measuring. Leaving the Z on made
    # "2026-08-14T11:45Z" 17 characters — neither 16 nor 19 — so the whole value
    # was discarded and the code fell through to relevantDate, which is a real
    # UTC instant. The pass then read 09:45: the exact two-hour shift this
    # function exists to prevent.
    body = text[:19]
    for cut in ("Z", "+", "z"):
        if cut in body[10:]:
            body = body[:10] + body[10:].split(cut)[0]
            break
    if len(body) == 16:              # minutes, no seconds
        body += ":00"
    return body if len(body) == 19 else None


def _fields(pass_body: dict) -> list[dict]:
    out = []
    for group, fields in pass_body.items():
        if isinstance(fields, list):
            for f in fields:
                if isinstance(f, dict):
                    out.append(f)
    return out


def _pick(fields: list[dict], keys: tuple[str, ...]) -> str | None:
    for f in fields:
        key = str(f.get("key") or "").lower()
        if key in keys and f.get("value") not in (None, ""):
            return str(f["value"])
    return None


def read(path: Path) -> list[ExtractedItem]:
    """One pass -> at most one item. Returns [] for anything unreadable."""
    try:
        with zipfile.ZipFile(path) as z:
            raw = json.loads(z.read("pass.json").decode("utf-8", "replace"))
    except Exception:
        return []
    body = raw.get("boardingPass")
    if not isinstance(body, dict):
        # Event tickets and store cards are passes too, but they are not
        # journeys and guessing a kind from them belongs to path B.
        return []

    fields = _fields(body)
    f: dict[str, Any] = {"mode": _TRANSIT.get(str(body.get("transitType") or ""),
                                              "transfer")}

    depart = None
    for f_ in fields:
        key = str(f_.get("key") or "").lower()
        if key in _DEPART_KEYS:
            when = _wall_time(f_.get("value"))
            # Prefer a value that actually carries a time: a pass often has both
            # departDate and departTime holding the same instant, and whichever
            # is read last must not be the one that throws the clock away.
            if when and (depart is None or (len(when) > 10 and len(depart) == 10)):
                depart = when
    if depart is None:
        # relevantDate is a real instant with a real zone — the pass uses it to
        # decide when to surface on the lock screen. It is a fallback only,
        # because converting it to local time needs a zone we do not have here.
        depart = _wall_time(raw.get("relevantDate"))
    if depart:
        f["start_local"] = depart

    for name, keys in (("number", _NUMBER_KEYS), ("confirmation", _PNR_KEYS),
                       ("seat", _SEAT_KEYS), ("coach", _COACH_KEYS),
                       ("passenger", _PASSENGER_KEYS), ("gate", _GATE_KEYS),
                       ("from_name", _ORIGIN_KEYS), ("to_name", _DEST_KEYS)):
        value = _pick(fields, keys)
        if value:
            f[name] = value

    # Airports arrive as bare IATA codes in `origin`/`destination`. Handing them
    # over as codes lets the reference table produce the real name, instead of a
    # timeline that says "NUE → AGP".
    for side in ("from", "to"):
        name = str(f.get(f"{side}_name") or "")
        if f["mode"] == "flight" and len(name) == 3 and name.isalpha():
            f[f"{side}_code"] = f"iata:{name.upper()}"
            f.pop(f"{side}_name")

    if raw.get("organizationName"):
        f["provider"] = str(raw["organizationName"])
    if f.get("passenger"):
        f["persons"] = [f["passenger"]]

    if not (f.get("number") or f.get("start_local")):
        return []                     # nothing identifying: not worth an item
    return [ExtractedItem(TRANSPORT, f, CONFIDENCE).clean()]
