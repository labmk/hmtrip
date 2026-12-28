"""What has been written about each trip, counted by the database itself (app/sync.py).

A walk over the carried copy renders only the trips whose count moved. The counting is done by
triggers, one set per table a rendering reads, so no write path can forget it: a page, Telegram,
an import and a cache all move it by writing. An update that changes nothing moves nothing.

`COMMON` counts what every trip may show, such as people's names. Every table is either in
`_TRIP` or in `UNTRACKED` with a reason, and tests/test_sync_speed.py fails for one that is in neither.
"""
from __future__ import annotations

import sqlite3

COMMON = 0

_ITEM = "(SELECT trip_id FROM items WHERE id={row}.item_id)"
# table -> the trip a row belongs to; `{row}` is NEW or OLD.
_TRIP = {
    "trips": "{row}.id",
    "documents": "{row}.trip_id",
    "notes": "{row}.trip_id",
    "items": "{row}.trip_id",
    "persons": "{row}.trip_id",
    "trip_albums": "{row}.trip_id",
    "album_assets": "{row}.trip_id",
    "photo_files": "{row}.trip_id",
    "gap_ignores": "{row}.trip_id",
    "item_fields": _ITEM,
    "item_documents": _ITEM,
    "item_persons": _ITEM,
    "place_info": _ITEM,
    "users": str(COMMON),
    "traveller": str(COMMON),
    "traveller_key": str(COMMON),
    "plugin": str(COMMON),
}
UNTRACKED = {
    "meta": "counters of this module and of app/sync.py",
    "trip_moves": "the counts themselves",
    "trip_users": "a walk reads the list of trips every time",
    "ref_counters": "the handle it gives out is on the item",
    "extractions": "what was read lands in item_fields",
    "live_stops": "the live board is not carried",
    "sync_items": "the carried copy itself",
    "sync_ops": "the outbox's memory",
    "stages": "a file is carried once it is a document",
    "feed_events": "HMC's feed, not a trip's",
    "deals": "not carried",
    "deal_states": "not carried",
    "holidays": "only the deals use it",
    "plugin_feed": "only the deals use it",
}
# Written in passing and never carried: a gallery read again, a remembered filter.
_PASSING = {"trip_albums": {"synced_at"}, "users": {"deal_filters"}}
# Moves with the triggers below, so an installed database gets the new ones.
_REVISION = 1


def install(con: sqlite3.Connection, schema: int) -> None:
    """The table and its triggers, once per schema version: a migration may add a column or
    rebuild a table, which drops its triggers."""
    want = f"{schema}.{_REVISION}"
    have = con.execute("SELECT value FROM meta WHERE key='moves_for'").fetchone()
    if have is not None and have[0] == want:
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("CREATE TABLE IF NOT EXISTS trip_moves (trip_id INTEGER PRIMARY KEY, n INTEGER NOT NULL)")
        remove(con)
        for table, trip in _TRIP.items():
            _count(con, table, trip)
        con.execute("INSERT INTO trip_moves(trip_id, n) SELECT id, 0 FROM trips "
                    "WHERE id NOT IN (SELECT trip_id FROM trip_moves)")
        con.execute("INSERT INTO trip_moves(trip_id, n) SELECT ?, 0 "
                    "WHERE NOT EXISTS (SELECT 1 FROM trip_moves WHERE trip_id=?)", (COMMON, COMMON))
        con.execute("INSERT INTO meta(key, value) VALUES('moves_for', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (want,))
        con.commit()
    except BaseException:
        con.rollback()
        raise


def remove(con: sqlite3.Connection) -> None:
    """No triggers, until `install` makes them again. A migration changes tables without them."""
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger' "
                               "AND name LIKE 'moves\\_%' ESCAPE '\\'").fetchall():
        con.execute(f'DROP TRIGGER "{name}"')
    con.execute("DELETE FROM meta WHERE key='moves_for'")


def _count(con: sqlite3.Connection, table: str, trip: str) -> None:
    # An UPDATE of a row that is there, never an upsert: a trigger inherits the conflict
    # policy of the statement that fired it, and an INSERT OR IGNORE would drop the count.
    def moved(row: str) -> str:
        return f"UPDATE trip_moves SET n=n+1 WHERE trip_id={trip.format(row=row)};"

    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})") if r[1] not in _PASSING.get(table, ())]
    differs = " OR ".join(f'OLD."{c}" IS NOT NEW."{c}"' for c in cols)
    new, old = moved("NEW"), moved("OLD")
    if table == "trips":
        new, old = "INSERT INTO trip_moves(trip_id, n) VALUES(NEW.id, 0);", "DELETE FROM trip_moves WHERE trip_id=OLD.id;"
    con.execute(f"CREATE TRIGGER moves_{table}_i AFTER INSERT ON {table} BEGIN {new} END")
    con.execute(f"CREATE TRIGGER moves_{table}_d AFTER DELETE ON {table} BEGIN {old} END")
    con.execute(f"CREATE TRIGGER moves_{table}_u AFTER UPDATE ON {table} WHEN {differs} "
                f"BEGIN {moved('NEW')} {moved('OLD')} END")


def counts(con: sqlite3.Connection) -> dict[int, int]:
    return {r[0]: r[1] for r in con.execute("SELECT trip_id, n FROM trip_moves")}
