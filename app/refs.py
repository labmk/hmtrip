"""Human-readable record handles: `train1`, `apt2`, `rest3`.

Every item gets one, and it is the name a person uses to talk about the record —
in the UI, and to the bot ("delete train2"). Database ids are unusable for that:
nobody remembers that the Valencia train is item 47, and a mistyped digit
silently deletes something else.

The prefix comes from what the thing *is*, and the number is per-prefix per-trip,
so the first hotel on a trip is `hotel1` regardless of what else was filed first
or in what order. Refs are assigned once and never reused, including after a
deletion — `train2` must not come back as a different train later, or a note
saying "cancel train2" becomes actively dangerous.
"""
from __future__ import annotations

import re
import sqlite3

from .model import ACTIVITY, DOCREF, LODGING, TRANSPORT, WISH

# Words that identify a lodging as self-catering rather than a hotel. Matched
# against the place name; the operator asked for `apt` and `hotel` to be
# distinguishable, and the booking itself is the only evidence available.
_APARTMENT = re.compile(
    r"\b(apartments?|apartamentos?|apartaments?|aptos?|aparthotel|flat|studio|"
    r"ferienwohnung|villa|casa|cottage|cabin|loft)\b", re.I)
_RESTAURANT = re.compile(
    r"\b(restaurant|restaurante|ristorante|bar|caf[eé]|cafeteria|bistro|"
    r"taberna|tapas|trattoria|osteria|brasserie|pizzeria|dinner|lunch)\b", re.I)

# Includes the short transfer modes a person types into a gap ("taxi", "tram",
# "sub"), because a connecting hop is a first-class step in the chain and
# deserves its own handle. Without them everything fell back to `trip1`, which
# says nothing about what it was.
_MODE_PREFIX = {
    "train": "train", "flight": "flight", "bus": "bus", "ferry": "ferry",
    "car": "car", "taxi": "taxi", "tram": "tram", "metro": "metro",
    "sub": "metro", "subway": "metro", "underground": "metro", "tube": "metro",
    "walk": "walk", "foot": "walk", "bike": "bike", "cycle": "bike",
    "transfer": "transfer", "shuttle": "shuttle", "coach": "bus",
}


def prefix_for(kind: str, fields: dict) -> str:
    """Pick the handle prefix from the item's own content.

    Deliberately a small, legible heuristic rather than a model call: getting
    `hotel3` when it is really an apartment is a cosmetic annoyance, and paying
    a second of latency per item to avoid it is not worth it.
    """
    def val(name: str) -> str:
        v = fields.get(name)
        return str(v.get("value") if isinstance(v, dict) else (v or ""))

    if kind == TRANSPORT:
        return _MODE_PREFIX.get(val("mode").lower(), "trip")
    if kind == LODGING:
        text = f"{val('place_name')} {val('title')}"
        return "apt" if _APARTMENT.search(text) else "hotel"
    if kind == ACTIVITY:
        text = f"{val('place_name')} {val('title')}"
        return "rest" if _RESTAURANT.search(text) else "act"
    if kind == WISH:
        return "wish"
    if kind == DOCREF:
        return "doc"
    return "item"


def assign(con: sqlite3.Connection, trip_id: int, item_id: int,
           kind: str, fields: dict) -> str:
    """Give an item its ref, or return the one it already has."""
    row = con.execute("SELECT ref FROM items WHERE id=?", (item_id,)).fetchone()
    if row and row["ref"]:
        return row["ref"]

    prefix = prefix_for(kind, fields)
    # A monotonic counter per (trip, prefix), NOT a scan of existing refs.
    # Scanning was the first implementation and it silently reused handles:
    # deleting train2 removed the only record that the number had ever been
    # taken, so the next train became train2 again — and a note saying "cancel
    # train2" would then hit a different journey.
    con.execute("INSERT OR IGNORE INTO ref_counters(trip_id, prefix, last) "
                "VALUES(?,?,0)", (trip_id, prefix))
    con.execute("UPDATE ref_counters SET last = last + 1 "
                "WHERE trip_id=? AND prefix=?", (trip_id, prefix))
    nth = con.execute("SELECT last FROM ref_counters WHERE trip_id=? AND prefix=?",
                      (trip_id, prefix)).fetchone()["last"]
    ref = f"{prefix}{nth}"
    con.execute("UPDATE items SET ref=? WHERE id=?", (ref, item_id))
    return ref


def reassign(con: sqlite3.Connection, trip_id: int, item_id: int,
             kind: str, fields: dict) -> str | None:
    """Re-derive the handle after an edit changed what the record *is*.

    Correcting a taxi to a tram must make `taxi3` into `tram1`: the handle is
    the record's name, and a tram called taxi3 is a lie that the timeline, the
    kit and the bot all repeat.

    **The old handle is retired, not recycled.** Counters only ever go up, so
    `taxi3` is never handed to a later taxi — a note saying "cancel taxi3" must
    not become dangerous because a record was retyped. Returns the new handle,
    or None if the prefix did not change.
    """
    row = con.execute("SELECT ref FROM items WHERE id=?", (item_id,)).fetchone()
    current = row["ref"] if row else None
    prefix = prefix_for(kind, fields)
    if current and current.rstrip("0123456789") == prefix:
        return None
    con.execute("UPDATE items SET ref=NULL WHERE id=?", (item_id,))
    return assign(con, trip_id, item_id, kind, fields)


def resolve(con: sqlite3.Connection, trip_id: int, handle: str) -> int | None:
    """Look up an item by its handle. Case- and space-insensitive, because this
    arrives typed into a chat on a phone."""
    cleaned = re.sub(r"\s+", "", str(handle or "")).lower()
    if not cleaned:
        return None
    row = con.execute(
        "SELECT id FROM items WHERE trip_id=? AND lower(ref)=?",
        (trip_id, cleaned)).fetchone()
    return row["id"] if row else None
