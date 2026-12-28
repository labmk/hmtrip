"""Merging records that turn out to be the same thing.

The motivating case, from live data: one Valencia apartment ingested twice, once
from a PDF and once from a screenshot. OCR turned "Oceanográfic" into
"Oceanogräfic cono Ay", so the names differed and two records were created — but
the **address and the dates were identical**, which is what actually identifies
a stay.

Merging is cheap and safe here precisely because of how values are stored. Every
extracted value is its own row with its own provenance, so a merge is a matter of
re-pointing rows at the surviving record; nothing has to be chosen or discarded
at merge time, and reconciliation keeps resolving the winner per field
afterwards. The garbled name survives as a losing candidate rather than being
deleted.

The lowest id wins, so the record keeps the handle a person may already have
used. Handles are never reused, so the loser's handle simply retires.
"""
from __future__ import annotations

import sqlite3

from .model import (LODGING, TRANSPORT, ExtractedItem, no_time_of_day,
                    normalise_place)


def _signature(con: sqlite3.Connection, item_id: int) -> tuple | None:
    """What identifies this record, if anything does.

    Two shapes only, both chosen because guessing wrongly here destroys a real
    booking:

    * **A stay with an address.** A name alone is too fragile — two rooms in one
      hotel would collapse into one.
    * **A scheduled service with a number**, identified by that number and the
      DAY it runs. A flight number flies once a day, so two records for FR5095
      on the 14th are two readings of one flight — which is exactly what
      happened when a wallet pass was imported for a flight already filed from a
      PDF, and the copy then reported the original's neighbours as broken.
      Restricted to services with a number: a taxi has none, and merging by day
      would fold two rides on one afternoon together.
    """
    row = con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return None
    from .extract import reconcile
    f = reconcile.resolve(con, item_id)

    def val(name):
        return str(f.get(name, {}).get("value", "") or "")

    start = val("start_local")[:10]
    if row["kind"] == LODGING:
        address = normalise_place(val("address"))
        return (LODGING, address, start) if address and start else None
    if row["kind"] == TRANSPORT:
        number = val("number").strip().lower()
        return (TRANSPORT, val("mode").lower(), number, start) \
            if number and start else None
    return None


def _timeless(con: sqlite3.Connection, item_id: int) -> tuple | None:
    """What identifies a record whose reading gave a DAY but no time of day.

    The second live duplicate, and a different shape from the first. Two
    readings of one museum ticket disagreed about the time — one said 11:30 and
    the other only "8 August" — so the timestamps differed, the dedup keys
    differed, and Paris got `act1 musée d'Orsay 11:30` and `act2 musée d'Orsay
    00:00` from a single upload. `_signature` could not see it: an activity has
    neither a service number nor an address, which are the only two identities
    it trusts.

    Midnight is the tell. Nothing in this corpus is scheduled for 00:00 — it is
    what a date with no time becomes — and **a record with no time of day is
    not evidence of a second visit, it is the same visit read worse.** So a
    timeless record may fold into a timed one on the same day with the same
    name. Two timed records (11:30 and 15:00) are left alone: those are two
    visits, and merging them would destroy one.
    """
    from .extract import reconcile
    row = con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return None
    f = reconcile.resolve(con, item_id)

    def val(name):
        return str(f.get(name, {}).get("value", "") or "")

    start = val("start_local")
    name = normalise_place(val("place_name") or val("title") or "")
    if not start or not name:
        return None
    return (row["kind"], name, start[:10]), no_time_of_day(start)


def find(con: sqlite3.Connection, trip_id: int) -> list[list[int]]:
    """Groups of item ids that describe the same real booking."""
    groups: dict[tuple, list[int]] = {}
    for row in con.execute("SELECT id FROM items WHERE trip_id=? ORDER BY id",
                           (trip_id,)).fetchall():
        sig = _signature(con, row["id"])
        if sig:
            groups.setdefault(sig, []).append(row["id"])
    out = [ids for ids in groups.values() if len(ids) > 1]
    claimed = {i for ids in out for i in ids}

    # …then the timeless pass. Kept separate from the signature groups because
    # it merges on a weaker identity and must therefore refuse to guess.
    byday: dict[tuple, dict[bool, list[int]]] = {}
    for row in con.execute("SELECT id FROM items WHERE trip_id=? ORDER BY id",
                           (trip_id,)).fetchall():
        if row["id"] in claimed:
            continue
        found = _timeless(con, row["id"])
        if found:
            sig, is_timeless = found
            byday.setdefault(sig, {}).setdefault(is_timeless, []).append(row["id"])
    for slots in byday.values():
        timed, timeless = slots.get(False, []), slots.get(True, [])
        # EXACTLY ONE timed record, or we do not know which visit the timeless
        # one belongs to. An ambiguous merge deletes a real record; leaving it
        # costs a visible duplicate the reader can fix, which is the cheaper
        # failure. Same rule as trips.match() refusing an ambiguous date.
        if len(timed) == 1 and timeless:
            out.append([timed[0]] + timeless)
    return out


def merge(con: sqlite3.Connection, keep: int, drop: int) -> None:
    """Fold `drop` into `keep`, losing nothing.

    Field rows move across rather than being compared, because each one already
    carries the path and confidence that reconciliation uses to pick a winner.
    The duplicate's values become additional candidates on the surviving record.
    """
    con.execute("UPDATE item_fields SET item_id=? WHERE item_id=?", (keep, drop))
    con.execute("UPDATE OR IGNORE item_documents SET item_id=? WHERE item_id=?",
                (keep, drop))
    con.execute("DELETE FROM item_documents WHERE item_id=?", (drop,))
    # Travellers are deduplicated on the way in: two copies of one booking
    # otherwise doubles the party.
    for r in con.execute("SELECT person_id, seat, ticket_number FROM item_persons "
                         "WHERE item_id=?", (drop,)).fetchall():
        exists = con.execute(
            "SELECT 1 FROM item_persons WHERE item_id=? AND person_id IS ? "
            "AND seat IS ? AND ticket_number IS ?",
            (keep, r["person_id"], r["seat"], r["ticket_number"])).fetchone()
        if not exists:
            con.execute("INSERT INTO item_persons(item_id, person_id, seat, ticket_number) "
                        "VALUES(?,?,?,?)",
                        (keep, r["person_id"], r["seat"], r["ticket_number"]))
    con.execute("DELETE FROM items WHERE id=?", (drop,))
    con.commit()
    # Both readings may name the same traveller, one with a seat and one
    # without. Those are legitimately different rows, and legitimately one
    # person — so the card must not list them twice.
    from . import people
    people.consolidate(con, keep)


def resync_keys(con: sqlite3.Connection, trip_id: int) -> int:
    """Recompute every item's stored `dedup_key` from what it now resolves to.

    The key is written once, at ingest, by whatever rule was in force that day.
    When the rule changes — scheduled services became identified by their day
    rather than their minute — the old keys stay behind, so the *next* import of
    the same flight still fails to match and makes another copy. Recomputing
    closes that gap; `run()` then merges anything the new rule says is the same.
    """
    from .extract import reconcile
    changed = 0
    for row in con.execute("SELECT id, kind FROM items WHERE trip_id=? ORDER BY id",
                           (trip_id,)).fetchall():
        resolved = reconcile.resolve(con, row["id"])
        fields = {k: v["value"] for k, v in resolved.items() if v["value"] is not None}
        key = ExtractedItem(row["kind"], fields, 1.0).clean().dedup_key()
        current = con.execute("SELECT dedup_key FROM items WHERE id=?",
                              (row["id"],)).fetchone()["dedup_key"]
        if key == current:
            continue
        # A collision here means another item already claims this identity, and
        # that is precisely what `run()` is about to merge — so leave the key
        # alone rather than failing the UNIQUE index.
        taken = con.execute("SELECT 1 FROM items WHERE trip_id=? AND dedup_key=? "
                            "AND id<>?", (trip_id, key, row["id"])).fetchone()
        if taken:
            continue
        con.execute("UPDATE items SET dedup_key=? WHERE id=?", (key, row["id"]))
        changed += 1
    con.commit()
    return changed


def _is_timeless(con: sqlite3.Connection, item_id: int) -> bool:
    found = _timeless(con, item_id)
    return bool(found and found[1])


def run(con: sqlite3.Connection, trip_id: int) -> list[tuple[str, str]]:
    """Merge every duplicate on a trip. Returns (kept_ref, dropped_ref) pairs."""
    merged: list[tuple[str, str]] = []
    for ids in find(con, trip_id):
        # The lowest id normally wins, so the survivor keeps the handle someone
        # may already have used — but not blindly: in a timeless group the
        # record that KNOWS THE TIME must be the one that survives, whichever
        # was written first. Both orders occur, since the two extraction paths
        # finish in whatever order they finish.
        keep, *rest = sorted(ids, key=lambda i: (_is_timeless(con, i), i))
        keep_ref = con.execute("SELECT ref FROM items WHERE id=?", (keep,)).fetchone()["ref"]
        for drop in rest:
            row = con.execute("SELECT ref FROM items WHERE id=?", (drop,)).fetchone()
            merge(con, keep, drop)
            merged.append((keep_ref or str(keep), (row["ref"] if row else str(drop)) or str(drop)))
    resync_keys(con, trip_id)
    return merged
