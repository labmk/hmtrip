"""The app's plugin values (hmkit contract 2.12, blocks/plugins.md): what the household's admin sets
up in HMC's page of this app under Plugins, and the app keeps in its own database.

A plugin belongs to the instance, not to a person, and its value is the app's rather than a setting
HMC holds: the code that uses a value is the code that can tell whether it is right (the menu checks
a feed's address before it is stored, and Check asks Google whether a key works). Two values live
here: the Google Places key and the deal feeds.

A secret is sealed with HMTRIP_SECRET (the same seal as the Immich keys, app/immich.py) and is
write-only: nothing here hands it to a page or to the menu, only to the module that calls the
service with it. Without HMTRIP_SECRET a secret is refused, never stored in the clear: a copy of
the database alone must not yield a working, billable key."""
from __future__ import annotations

import os
import sqlite3
import time

from . import immich

PLACES_KEY = "places.key"        # the sealed Google Places key
FEEDS_MAX = 10


class Unsealable(ValueError):
    """No HMTRIP_SECRET: a secret cannot be stored."""


def _secret() -> str:
    return os.environ.get("HMTRIP_SECRET", "")


def get(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT value FROM plugin WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def put(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT INTO plugin (key, value, at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, at = excluded.at",
                (key, value, int(time.time())))


def drop(con: sqlite3.Connection, key: str) -> None:
    con.execute("DELETE FROM plugin WHERE key = ?", (key,))


def secret(con: sqlite3.Connection, key: str) -> str:
    """The unsealed secret; "" when none is stored or the stored one no longer opens (the deploy
    secret changed: `unreadable` says so, and the admin enters it again)."""
    sealed = get(con, key)
    return (immich.unseal(sealed, _secret()) or "") if sealed and _secret() else ""


def unreadable(con: sqlite3.Connection, key: str) -> bool:
    """A secret is stored and does not open: not the same as none."""
    return get(con, key) is not None and not secret(con, key)


def put_secret(con: sqlite3.Connection, key: str, plain: str) -> None:
    if not _secret():
        raise Unsealable("HMTRIP_SECRET is not set: a key cannot be stored sealed, so it is not stored")
    put(con, key, immich.seal(plain, _secret()))


# --- the deal feeds ------------------------------------------------------------------

def feeds(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute("SELECT id, url FROM plugin_feed ORDER BY id").fetchall()


def add_feed(con: sqlite3.Connection, url: str) -> int:
    """ValueError in words when the list is full or the address is already in it. The address is
    checked by the caller (deals.parse_feeds); this is the list."""
    if con.execute("SELECT count(*) FROM plugin_feed").fetchone()[0] >= FEEDS_MAX:
        raise ValueError(f"at most {FEEDS_MAX} feeds")
    if con.execute("SELECT 1 FROM plugin_feed WHERE url = ?", (url,)).fetchone():
        raise ValueError("that feed is already listed")
    return con.execute("INSERT INTO plugin_feed (url, added_at) VALUES (?, ?)",
                       (url, int(time.time()))).lastrowid


def edit_feed(con: sqlite3.Connection, feed_id: int, url: str) -> bool:
    """False for a feed that is not there; ValueError when another one already has the address."""
    if not con.execute("SELECT 1 FROM plugin_feed WHERE id = ?", (feed_id,)).fetchone():
        return False
    if con.execute("SELECT 1 FROM plugin_feed WHERE url = ? AND id != ?", (url, feed_id)).fetchone():
        raise ValueError("that feed is already listed")
    con.execute("UPDATE plugin_feed SET url = ? WHERE id = ?", (url, feed_id))
    return True


def remove_feed(con: sqlite3.Connection, feed_id: int) -> bool:
    return con.execute("DELETE FROM plugin_feed WHERE id = ?", (feed_id,)).rowcount > 0
