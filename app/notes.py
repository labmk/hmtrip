"""Notes: typed, edited and deleted by a person.

They began as an ingest input — you wrote one, an extractor read it, and the
text landed in a list that could not be corrected. That is the wrong shape for
the thing people actually use them for: a door that sticks, a code that changed,
"ask for the terrace". Those get rewritten, and until now rewriting meant
deleting a note you could not delete and typing another.

So a note is now a first-class record with its own edit and delete, and it can
belong to an item (`item_id`) or to the trip (NULL). Extraction still runs over
new ones — a note is often where a booking arrives — but it is no longer the
reason the note exists.
"""
from __future__ import annotations

import sqlite3


def add(con: sqlite3.Connection, trip_id: int, body: str,
        item_id: int | None = None, commit: bool = True) -> int | None:
    body = str(body or "").strip()
    if not body:
        return None
    cur = con.execute(
        "INSERT INTO notes(trip_id, item_id, body) VALUES(?,?,?) RETURNING id",
        (trip_id, item_id, body))
    note_id = cur.fetchone()[0]
    if commit:
        con.commit()
    return note_id


def edit(con: sqlite3.Connection, note_id: int, body: str) -> bool:
    """Rewrite a note. Empty text deletes it — that is what an emptied box means."""
    body = str(body or "").strip()
    if not body:
        return delete(con, note_id)
    con.execute("UPDATE notes SET body=?, edited_at=datetime('now') WHERE id=?",
                (body, note_id))
    con.commit()
    return True


def delete(con: sqlite3.Connection, note_id: int) -> bool:
    con.execute("DELETE FROM notes WHERE id=?", (note_id,))
    con.commit()
    return True


def get(con: sqlite3.Connection, note_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()


def for_trip(con: sqlite3.Connection, trip_id: int, limit: int = 50) -> list[sqlite3.Row]:
    """Trip-wide notes only: the ones on a record are shown on that record."""
    return con.execute(
        "SELECT * FROM notes WHERE trip_id=? AND item_id IS NULL "
        "ORDER BY id DESC LIMIT ?", (trip_id, limit)).fetchall()


def for_item(con: sqlite3.Connection, item_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM notes WHERE item_id=? ORDER BY id", (item_id,)).fetchall()


def by_item(con: sqlite3.Connection, trip_id: int) -> dict[int, list[sqlite3.Row]]:
    """Every record's notes in one query, so a long timeline is not N+1."""
    out: dict[int, list[sqlite3.Row]] = {}
    for row in con.execute(
            "SELECT * FROM notes WHERE trip_id=? AND item_id IS NOT NULL "
            "ORDER BY id", (trip_id,)).fetchall():
        out.setdefault(row["item_id"], []).append(row)
    return out
