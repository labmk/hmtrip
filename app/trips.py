"""Trip identity and assignment.

Naming is **month / year / country** by operator decision: "August 2026 ·
Spain". It is what a person says out loud about a trip, it sorts sensibly, and
it needs no input at ingest time because both parts are derivable from the
documents themselves.

Assignment is date-range matching with an **unfiled tray** for anything
ambiguous. Deliberately never a dialogue during ingest: the workflow is throw a
pile of files in and walk away, and a modal asking "which trip is this?" for
each of twenty files is precisely the per-item fiddling this tool exists to
avoid. Ambiguity is deferred to a tray you visit once, not twenty interruptions.
"""
from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .extract import reconcile

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

# How far outside a trip's known span a document may fall and still be assumed
# to belong to it. A return flight booked as a separate document often sits a
# few days past the last thing already filed.
SLACK = timedelta(days=3)


@dataclass
class TripMatch:
    trip_id: int | None
    confidence: float
    reason: str

    @property
    def unfiled(self) -> bool:
        return self.trip_id is None


def suggest_name(when: date, country: str | None) -> str:
    """'August 2026 · Spain', or 'August 2026' when the country is unknown."""
    stem = f"{MONTHS[when.month - 1]} {when.year}"
    return f"{stem} · {country}" if country else stem


def span(con: sqlite3.Connection, trip_id: int) -> tuple[date, date] | None:
    """Observed date range of a trip, derived from its items rather than stored.

    Derived on purpose: a stored range drifts the moment a document is added or
    corrected, and a stale range silently misfiles the next thing you drop in.
    """
    rows = con.execute(
        "SELECT i.id FROM items i WHERE i.trip_id=?", (trip_id,)).fetchall()
    dates: list[date] = []
    for r in rows:
        f = reconcile.resolve(con, r["id"])
        for key in ("start_local", "end_local"):
            raw = f.get(key, {}).get("value")
            if not raw:
                continue
            try:
                dates.append(datetime.fromisoformat(str(raw)[:19]).date())
            except ValueError:
                continue
    return (min(dates), max(dates)) if dates else None


def match(con: sqlite3.Connection, when: date | None) -> TripMatch:
    """Pick the trip a document belongs to, or defer it to the unfiled tray."""
    if when is None:
        return TripMatch(None, 0.0, "no date found in the document")

    candidates: list[tuple[int, str, tuple[date, date]]] = []
    # Archived trips are out of the running. That is most of the point of
    # archiving: a document dated inside last summer's dates should not silently
    # join a trip that is over, and after a few years of use the overlap between
    # old trips and new ones is what makes automatic filing untrustworthy.
    for row in con.execute("SELECT id, name FROM trips WHERE archived=0").fetchall():
        sp = span(con, row["id"])
        if sp:
            candidates.append((row["id"], row["name"], sp))

    inside = [(tid, name) for tid, name, (lo, hi) in candidates if lo <= when <= hi]
    if len(inside) == 1:
        return TripMatch(inside[0][0], 1.0, f"falls inside {inside[0][1]}")
    if len(inside) > 1:
        # Overlapping trips are a real situation (a day trip inside a longer
        # holiday) and guessing between them is exactly the kind of silent
        # wrong answer that erodes trust in the whole timeline.
        names = ", ".join(n for _, n in inside)
        return TripMatch(None, 0.0, f"ambiguous — matches {names}")

    near = [(tid, name, min(abs((when - lo).days), abs((when - hi).days)))
            for tid, name, (lo, hi) in candidates
            if lo - SLACK <= when <= hi + SLACK]
    if len(near) == 1:
        tid, name, days = near[0]
        return TripMatch(tid, 0.7, f"{days} day(s) outside {name}, within slack")
    if len(near) > 1:
        return TripMatch(None, 0.0, "ambiguous — near several trips")
    return TripMatch(None, 0.0, "no trip covers this date")


def unfiled(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM documents WHERE trip_id IS NULL ORDER BY created_at").fetchall()


def create(con: sqlite3.Connection, when: date, country: str | None = None,
           *, reuse: bool = True) -> int:
    """Make (or find) the trip a date belongs to.

    `reuse=True` is the INGEST path: a document arriving for a month that
    already has a trip must join that trip, not start a second one beside it.

    `reuse=False` is a person pressing "Start a trip", and it is a different
    question with the same words. Reuse there was a real bug: the default name
    is the month, so starting a second trip in a month whose first trip had not
    been renamed yet returned the EXISTING id — the route then renamed it and
    redirected to it, so the household's current trip silently became the new
    one and no trip was created. It looked like a rename nobody asked for.
    Verified: two `create(today)` calls returned id 1 twice.
    """
    name = suggest_name(when, country)
    row = con.execute("SELECT id FROM trips WHERE name=?", (name,)).fetchone()
    if row and reuse:
        return row["id"]
    if row:
        # Names are unique (create() and rename() both key on them), so a
        # deliberate second trip needs one of its own. The caller usually
        # renames it a moment later; until then it must still be nameable.
        n = 2
        while con.execute("SELECT 1 FROM trips WHERE name=?",
                          (f"{name} ({n})",)).fetchone():
            n += 1
        name = f"{name} ({n})"
    # Consume the RETURNING cursor BEFORE committing. sqlite3 raises
    # "cannot commit transaction - SQL statements in progress" otherwise, and
    # only for statements that return rows — which is why the same pattern works
    # elsewhere and fails only here.
    cur = con.execute("INSERT INTO trips(name) VALUES(?) RETURNING id", (name,))
    trip_id = cur.fetchone()[0]
    con.commit()
    return trip_id


def start(con: sqlite3.Connection, user_id: int, name: str | None, today: date) -> int | None:
    """Start a trip for this person (the page's form and the views' `start`, contract 1.16).

    The creator is on it, because a trip nobody is on is invisible to everybody,
    including whoever just made it. A name already taken starts nothing (None):
    names are unique, and a trip quietly called after the month instead of what
    was typed would be a second surprise."""
    wanted = " ".join(str(name or "").split())
    if wanted and con.execute("SELECT 1 FROM trips WHERE name=?", (wanted,)).fetchone():
        return None
    trip_id = create(con, today, None, reuse=False)
    if wanted:
        rename(con, trip_id, wanted)
    con.execute("INSERT OR IGNORE INTO trip_users(trip_id, user_id) VALUES(?,?)", (trip_id, user_id))
    con.commit()
    return trip_id


def rename(con: sqlite3.Connection, trip_id: int, name: str) -> bool:
    """Rename a trip. Names are unique, since `create()` reuses one by name."""
    name = " ".join(str(name or "").split())
    if not name:
        return False
    clash = con.execute("SELECT 1 FROM trips WHERE name=? AND id<>?",
                        (name, trip_id)).fetchone()
    if clash:
        return False
    con.execute("UPDATE trips SET name=? WHERE id=?", (name, trip_id))
    con.commit()
    return True


def set_archived(con: sqlite3.Connection, trip_id: int, archived: bool) -> None:
    con.execute("UPDATE trips SET archived=? WHERE id=?", (1 if archived else 0, trip_id))
    con.commit()


def delete(con: sqlite3.Connection, trip_id: int, photos_dir: Path,
           via: str | None = None, person: str | None = None) -> bool:
    """Delete a trip and everything filed under it (hmtrip#100).

    The rows go by `ON DELETE CASCADE` from `trips`: documents, notes, items,
    members, gap ignores, the album link and its assets. The bytes do not, so
    they are collected first and removed after the commit: each document's
    original and rendered pages, and the trip's local photo folder. An Immich
    album is only forgotten with its row, never touched: hmtrip has no delete
    permission there and must never be the thing that loses a photo.

    Each document is a line of the routing feed as `removed`, like a single
    file deletion, so HMC's receipts for it stop pointing at something here.
    A file left on disk after the rows are gone is litter, not a loss, so a
    failure to remove one is not an error.
    """
    from . import feed, pages, photos

    if con.execute("SELECT 1 FROM trips WHERE id=?", (trip_id,)).fetchone() is None:
        return False
    docs = con.execute("SELECT id, sha256, filename, stored_path FROM documents "
                       "WHERE trip_id=?", (trip_id,)).fetchall()
    album = photos.album_of(con, trip_id)
    if via:
        for d in docs:
            feed.add(con, "removed", d["id"], d["sha256"], d["filename"], person or "", via)
    con.execute("DELETE FROM trips WHERE id=?", (trip_id,))
    con.commit()
    for d in docs:
        if not d["stored_path"]:
            continue
        stored = Path(d["stored_path"])
        pages.forget(stored, d["id"])
        try:
            stored.unlink(missing_ok=True)
        except OSError:
            pass
    if album is not None and album.is_local:
        shutil.rmtree(photos_dir / str(trip_id), ignore_errors=True)
    return True
