"""Path A — deterministic extraction via KDE's kitinerary-extractor.

This path is authoritative wherever it produces anything, because its inputs are
signed barcodes and structured metadata rather than prose. On the Renfe fixtures
it yields train number, exact local departure AND arrival times, IANA timezone,
UIC station identifiers, coordinates, coach, seat and per-passenger ticket
numbers — offline, with no model involved.

It produces *nothing* for the Ryanair and Booking.com fixtures. That is not a
defect to work around: both are iOS print-to-PDF renders with no barcode and no
structured data, and Ryanair no longer issues PDF boarding passes at all. That
gap is the entire justification for path B being a peer rather than a fallback.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from ..model import ExtractedItem, LODGING, TRANSPORT, collapse_passengers

# Overridable so the container can pin the absolute path (Debian installs it
# under /usr/lib/*/libexec/kf6/) and so development can point at a wrapper
# without the binary installed on the host. Same variable name TREK used.
BINARY = os.environ.get("KITINERARY_EXTRACTOR_PATH") or "kitinerary-extractor"

# The barcode gives the truth to the second, so machine output is trusted far
# above anything read from prose. Not 1.0: the extractor can still mis-map a
# vendor quirk, and leaving headroom means a human correction can outrank it.
CONFIDENCE = 0.95


def available() -> bool:
    return shutil.which(BINARY) is not None or Path(BINARY).is_file()


def run(path: Path, timeout: int = 60) -> tuple[list[dict], str | None, int]:
    """Return (raw records, error, duration_ms)."""
    t0 = time.monotonic()
    if not available():
        return [], f"{BINARY} not found", 0
    try:
        proc = subprocess.run(
            [BINARY, str(path)],
            capture_output=True, timeout=timeout,
            # Qt refuses to start without a UTF-8 locale and will otherwise
            # emit a warning banner onto stderr on every single invocation.
            env={"QT_QPA_PLATFORM": "offscreen", "LC_ALL": "C.UTF-8",
                 "XDG_CACHE_HOME": "/tmp/kf6-cache", "PATH": "/usr/bin:/usr/local/bin"},
        )
    except subprocess.TimeoutExpired:
        return [], f"timed out after {timeout}s", int((time.monotonic() - t0) * 1000)
    ms = int((time.monotonic() - t0) * 1000)
    if proc.returncode != 0:
        return [], (proc.stderr.decode("utf-8", "replace")[:500] or f"exit {proc.returncode}"), ms
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace") or "[]")
    except json.JSONDecodeError as e:
        return [], f"unparseable output: {e}", ms
    return (data if isinstance(data, list) else [data]), None, ms


def _station(node: dict | None) -> dict[str, Any]:
    """Pull everything a TrainStation/Airport node offers.

    Note `name`: for Renfe, KItinerary sets this to the raw numeric operator code
    ("0017000") while separately providing `identifier: uic:7117000` and exact
    coordinates. We keep all three unchanged here and let the reference-data
    layer resolve a human name later — guessing at this layer would destroy the
    evidence that the code is what the document actually said.
    """
    if not isinstance(node, dict):
        return {}
    out: dict[str, Any] = {}
    if node.get("name"):
        out["name"] = str(node["name"])
    if node.get("identifier"):
        out["code"] = str(node["identifier"])
    elif node.get("iataCode"):
        out["code"] = "iata:" + str(node["iataCode"])
    geo = node.get("geo") or {}
    if isinstance(geo, dict):
        if isinstance(geo.get("latitude"), (int, float)):
            out["lat"] = float(geo["latitude"])
        if isinstance(geo.get("longitude"), (int, float)):
            out["lng"] = float(geo["longitude"])
    return out


def _dt(node: Any) -> tuple[str | None, str | None]:
    """KItinerary emits {'@value': '2026-08-21T13:30:00+02:00', 'timezone': 'Europe/Madrid'}.

    We keep local wall-clock and the zone separately. Collapsing to the offset
    alone loses which zone it was, and every later display would have to guess.
    """
    if isinstance(node, str):
        return node[:19] or None, None
    if not isinstance(node, dict):
        return None, None
    val = node.get("@value")
    local = str(val)[:19] if val else None
    return local, (node.get("timezone") or None)


def to_items(records: list[dict]) -> list[ExtractedItem]:
    items: list[ExtractedItem] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rtype = str(rec.get("@type", ""))
        res_for = rec.get("reservationFor") or {}
        ticket = rec.get("reservedTicket") or {}
        seat = ticket.get("ticketedSeat") or {}

        common: dict[str, Any] = {}
        if rec.get("reservationNumber"):
            common["confirmation"] = str(rec["reservationNumber"])
        if ticket.get("ticketNumber"):
            common["ticket_number"] = str(ticket["ticketNumber"])
        under = rec.get("underName") or {}
        if isinstance(under, dict) and under.get("name"):
            common["passenger"] = str(under["name"])

        if rtype in ("TrainReservation", "FlightReservation", "BusReservation"):
            mode = {"TrainReservation": "train", "FlightReservation": "flight",
                    "BusReservation": "bus"}[rtype]
            f = dict(common, mode=mode)

            num = (res_for.get("trainNumber") or res_for.get("busNumber")
                   or res_for.get("flightNumber"))
            if num:
                f["number"] = str(num)
            if mode == "flight" and res_for.get("airline", {}).get("iataCode"):
                f["number"] = f"{res_for['airline']['iataCode']}{f.get('number','')}".strip()

            dep_key = "departureStation" if mode != "flight" else "departureAirport"
            arr_key = "arrivalStation" if mode != "flight" else "arrivalAirport"
            for prefix, key in (("from_", dep_key), ("to_", arr_key)):
                for k, v in _station(res_for.get(key)).items():
                    f[prefix + k] = v

            start, stz = _dt(res_for.get("departureTime"))
            end, etz = _dt(res_for.get("arrivalTime"))
            # Some operators emit only a date for the departure day; keep it
            # rather than discarding, since a date alone still places the item
            # on the timeline.
            if not start and res_for.get("departureDay"):
                start = str(res_for["departureDay"])
            if start:
                f["start_local"] = start
            if stz:
                f["start_tz"] = stz
            if end:
                f["end_local"] = end
            if etz or stz:
                f["end_tz"] = etz or stz

            if seat.get("seatNumber"):
                f["seat"] = str(seat["seatNumber"])
            if seat.get("seatSection"):
                f["coach"] = str(seat["seatSection"])

            prov = res_for.get("provider") or {}
            if isinstance(prov, dict) and (prov.get("name") or prov.get("identifier")):
                f["provider"] = str(prov.get("name") or prov["identifier"])

            items.append(ExtractedItem(TRANSPORT, f, CONFIDENCE).clean())

        elif rtype in ("LodgingReservation", "FoodEstablishmentReservation",
                       "EventReservation", "TouristAttractionVisit"):
            f = dict(common)
            place = (rec.get("reservationFor") or {})
            if place.get("name"):
                f["place_name"] = str(place["name"])
            addr = place.get("address") or {}
            if isinstance(addr, dict):
                street = " ".join(str(addr.get(k, "")) for k in
                                  ("streetAddress", "postalCode", "addressLocality")).strip()
                if street:
                    f["address"] = street
            for k, v in _station(place).items():
                if k in ("lat", "lng"):
                    f[k] = v
            if place.get("telephone"):
                f["phone"] = str(place["telephone"])
            start, stz = _dt(rec.get("checkinTime"))
            end, etz = _dt(rec.get("checkoutTime"))
            if start:
                f["start_local"] = start
            if stz:
                f["start_tz"] = stz
            if end:
                f["end_local"] = end
            if etz:
                f["end_tz"] = etz
            kind = LODGING if rtype == "LodgingReservation" else "activity"
            items.append(ExtractedItem(kind, f, CONFIDENCE).clean())

    # Five passengers on one train is one booking with five seats.
    return collapse_passengers(items)


def extract(path: Path) -> tuple[list[ExtractedItem], str, str | None, int]:
    """Returns (items, raw_json, error, duration_ms)."""
    records, err, ms = run(path)
    return to_items(records), json.dumps(records, ensure_ascii=False), err, ms
