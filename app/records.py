"""A booking's edit, delete and manual create: one copy, called by the web page
and by the phone's API (hmtrip#127 part 4, contract 1.28 `when`).

The web posts `EDITABLE` names; the API posts the record's field keys, so the
phone's prefill (a form key is filled from the item field of the same key)
works, and `API_KEYS` maps them back. Both end in the same human field rows.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from . import filenames, people, refs, timeline
from .extract import reconcile
from .german import DE
from .model import ExtractedItem

# Fields offered on the edit form, per kind. Deliberately a short list: the
# point is correcting what a reader can see on the card, not exposing all
# thirty-odd extraction fields as a spreadsheet.
EDITABLE = {
    "transport": ["mode", "number", "from_name", "to_name", "start_local",
                  "end_local", "coach", "confirmation", "luggage", "price", "notes"],
    "lodging": ["place_name", "address", "start_local", "end_local",
                "confirmation", "access_code", "phone", "guests", "price",
                # Amenities are editable because they are the questions people
                # ask, and a document often does not state them at all.
                "air_conditioning", "washing_machine", "kitchen", "wifi", "notes"],
    "activity": ["place_name", "address", "start_local", "end_local",
                 "confirmation", "phone", "price", "notes"],
    "wish": ["place_name", "address", "notes"],
    "docref": ["doc_kind", "doc_number", "doc_holder", "doc_valid_from",
               "doc_valid_until", "notes"],
}

# The record field key a phone form uses for an `EDITABLE` name, where the two
# differ. `notes` is `remark` because the record's `notes` is its note refs.
API_KEYS = {"from_name": "from", "to_name": "to", "place_name": "place",
            "start_local": "starts", "end_local": "ends", "notes": "remark"}
# Empty or absent leaves these unchanged: `starts` is absent from a record whose
# ticket names no zone, and a prefilled-empty picker must not blank the time.
MOMENTS = {"start_local": "start_tz", "end_local": "end_tz"}


def api_key(name: str) -> str:
    return API_KEYS.get(name, name)


def form_for(kind: str) -> list[dict]:
    """The phone's form for one kind: the record's keys, in `EDITABLE` order."""
    fields = []
    for name in EDITABLE[kind]:
        # A moment is called Starts or Ends, as on the record's own page.
        key = api_key(name)
        type_ = "datetime" if name in MOMENTS else "string"
        label = "Remark" if name == "notes" else key.capitalize() if name in MOMENTS else (
            name.replace("_name", "").replace("_", " ").capitalize()
        )
        field = {"key": key, "type": type_, "label": label}
        if kind == "transport":
            field["labels"] = {"en": label, "de": DE[label]}
        fields.append(field)
    return fields


def _wall(value: str, zone) -> str:
    """An RFC 3339 moment as the booking's own wall clock, `YYYY-MM-DDTHH:MM`.
    Without a zone the time is kept as the phone sent it."""
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if zone is not None and moment.tzinfo is not None:
        moment = moment.astimezone(zone)
    return moment.strftime("%Y-%m-%dT%H:%M")


def from_api(con: sqlite3.Connection, item_id: int | None, kind: str,
             body: dict) -> tuple[dict | None, str | None]:
    """A phone body as `EDITABLE` values, or the refusal naming the key."""
    names = {api_key(n): n for n in EDITABLE[kind]}
    fields = reconcile.resolve(con, item_id) if item_id is not None else {}
    out = {}
    for key, value in body.items():
        if key not in names:
            return None, f"{key}: not a field of a {kind} booking"
        if value is not None and not isinstance(value, str):
            return None, f"{key}: a string expected"
        name, value = names[key], (value or "").strip()
        if name in MOMENTS:
            if not value:
                continue
            try:
                value = _wall(value, timeline._zone(fields, MOMENTS[name]))
            except ValueError:
                return None, f"{key}: an RFC 3339 date and time expected"
        out[name] = value
    return out, None


def edit(con: sqlite3.Connection, item_id: int, values: dict,
         persons: list[str] | None = None) -> tuple[int, str | None]:
    """Write changed values as `human` field rows; (rows written, new handle).

    Committed. A name not in the item's kind's `EDITABLE` is ignored, as the web
    form never offered it.
    """
    row = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    resolved = reconcile.resolve(con, item_id)
    changed = 0
    for name in EDITABLE.get(row["kind"], EDITABLE["activity"]):
        if name not in values:
            continue
        new = str(values[name]).strip()
        old = resolved.get(name, {}).get("value")
        old = "" if old is None else str(old)
        # A picker's minute is the stored one whether or not seconds were kept.
        if new == old or (name in MOMENTS and new and new[:16] == old[:16]):
            continue
        # Written as a normal field row on the 'human' path rather than an
        # update. Nothing is overwritten, the extractors' values stay
        # inspectable, and precedence makes the human answer win.
        con.execute(
            "INSERT INTO item_fields(item_id, field, value, path, confidence) "
            "VALUES(?,?,?,'human',1.0)",
            (item_id, name, json.dumps(new) if new else json.dumps(None)))
        changed += 1

    # If the edit changed what the record *is* — a taxi corrected to a
    # tram — the handle has to follow. A tram called taxi3 is a lie the
    # timeline, the kit and the bot all repeat.
    renamed = None
    if changed:
        con.commit()
        resolved = reconcile.resolve(con, item_id)
        renamed = refs.reassign(con, row["trip_id"], item_id, row["kind"], resolved)
        if renamed:
            con.commit()
            filenames.apply(con, row["trip_id"])

    if persons:
        con.execute("DELETE FROM item_persons WHERE item_id=? AND person_id IS NOT NULL",
                    (item_id,))
        people.attach(con, row["trip_id"], item_id, names=persons)
    con.commit()
    return changed, renamed


def delete(con: sqlite3.Connection, item_id: int) -> None:
    con.execute("DELETE FROM items WHERE id=?", (item_id,))
    con.commit()


def create(con: sqlite3.Connection, trip_id: int, kind: str, fields: dict) -> int:
    """A booking typed by hand, its item id. Path 'human' outranks every
    extractor, so it is not re-won by the next re-extract."""
    return reconcile.store(con, trip_id, None, [(ExtractedItem(kind, fields, 1.0).clean(), "human", None)])[0]


# --- the Needs attention panel's two remedies --------------------------------
#
# One copy for the page (`/gaps/connect`, `/gaps/stay`) and the phone's `connect` and
# `stay` actions (views.gap_connect, gap_stay): a second copy would drift, and the kit,
# the digest and the carried copy all read what these write.

def _out_of(f: dict, kind: str):
    """Where the previous step leaves you, and when.

    A stay leaves you at its own address at CHECK-OUT, not at check-in.
    Taking the start instead produced a transfer spanning the whole stay
    - a 68-hour taxi on the live timeline.
    """
    if kind == "lodging":
        return (f.get("place_name", {}).get("value", ""),
                f.get("end_local", {}).get("value", ""),
                f.get("lat", {}).get("value"), f.get("lng", {}).get("value"))
    return (f.get("to_name", {}).get("value", ""),
            f.get("end_local", {}).get("value")
            or f.get("start_local", {}).get("value", ""),
            f.get("to_lat", {}).get("value"), f.get("to_lng", {}).get("value"))


def _into(f: dict, kind: str):
    if kind == "lodging":
        return (f.get("place_name", {}).get("value", ""),
                f.get("start_local", {}).get("value", ""),
                f.get("lat", {}).get("value"), f.get("lng", {}).get("value"))
    return (f.get("from_name", {}).get("value", ""),
            f.get("start_local", {}).get("value", ""),
            f.get("from_lat", {}).get("value"), f.get("from_lng", {}).get("value"))


def connect(con: sqlite3.Connection, trip_id: int, from_item: int, to_item: int,
            mode: str = "") -> int:
    """Fill a break in the journey with whatever the person says it was: the arrival
    of one leg and the departure of the next, the stated mode between them. No routing
    and no guessing - every change here is human-driven. The new record's item id."""
    a = reconcile.resolve(con, from_item)
    b = reconcile.resolve(con, to_item)
    a_kind = con.execute("SELECT kind FROM items WHERE id=?", (from_item,)).fetchone()
    b_kind = con.execute("SELECT kind FROM items WHERE id=?", (to_item,)).fetchone()
    fn, ft, flat, flng = _out_of(a, a_kind["kind"] if a_kind else "")
    tn, tt, tlat, tlng = _into(b, b_kind["kind"] if b_kind else "")
    fields = {"mode": (mode.strip() or "transfer").lower(),
              "from_name": fn, "to_name": tn,
              "start_local": ft, "end_local": tt,
              "from_lat": flat, "from_lng": flng, "to_lat": tlat, "to_lng": tlng}
    fields = {k: v for k, v in fields.items() if v not in ("", None)}
    return create(con, trip_id, "transport", fields)


def add_stay(con: sqlite3.Connection, trip_id: int, start: str = "", end: str = "",
             place: str = "") -> int:
    """A stay for the nights nobody accounted for. `end` is the last unaccounted
    NIGHT, so check-out is the morning after. The new record's item id."""
    from datetime import timedelta
    fields = {"place_name": place.strip() or "Stay"}
    if start:
        fields["start_local"] = f"{start}T15:00:00"
    if end:
        try:
            out = datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)
            fields["end_local"] = out.strftime("%Y-%m-%dT11:00:00")
        except ValueError:
            pass
    return create(con, trip_id, "lodging", fields)
