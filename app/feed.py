"""The contract 1.8 `events` feed (hmkit contract/spec.md §11, HMC#10).

One line per document added or removed, pulled by HMC with a cursor, so a file
dropped on HMTrip's own page shows up as a receipt in HMC without HMTrip
knowing where HMC is. The row id is the cursor; AUTOINCREMENT keeps it from
ever being handed out twice, and HMC deduplicates on it.
"""
from __future__ import annotations

import sqlite3
import time

from . import mount

APP = mount.NAME     # the install's name (contract 2.23)
# §11 keeps events at least 7 days; a month covers a long outage.
KEEP_DAYS = 30


def uri(doc_id: int) -> str:
    return f"hm://{APP}/document/{doc_id}"


def person(account) -> str:
    """The `sub` HMC knows the person by, or the local username."""
    return getattr(account, "hmc_sub", None) or account.username


def add(con: sqlite3.Connection, kind: str, doc_id: int, sha256: str | None,
        label: str, who: str, via: str) -> None:
    """Caller commits."""
    con.execute("INSERT INTO feed_events(at, type, sha256, uri, label, person, via) "
                "VALUES(?,?,?,?,?,?,?)",
                (int(time.time()), kind, sha256, uri(doc_id), (label or "document")[:200],
                 who or "unknown", via))


def last_issued(con: sqlite3.Connection) -> int:
    row = con.execute("SELECT seq FROM sqlite_sequence WHERE name='feed_events'").fetchone()
    return int(row[0]) if row else 0


def prune(con: sqlite3.Connection) -> None:
    con.execute("DELETE FROM feed_events WHERE at < ?", (int(time.time()) - KEEP_DAYS * 86400,))
    con.commit()
