"""Staged files, hmkit contract/spec.md §16 "Staged files" (contract 1.33).

A phone's outbox cannot replay a private page upload, and a lost reply on a
plain upload leaves it guessing whether the file landed (hmtrip#137, #127). So
a file reaches a trip in two steps, each repeatable on its own: the client puts
the bytes under a UUID it chose (`put`), then an action names that UUID in a
`file` input (`take`, then `mark` in the action's own write). A repeat of the
PUT with the same bytes is the same stage; other bytes under that UUID are 409.

A stage is the person's: (user_id, id) is the key, so two people staging the
same UUID hold two stages and one never sees the other's. The bytes wait under
`<storage>/.stages/` until the action copies them into the document store
(`ingest.store`); the row then stays, `attached` naming the document, so a
client asking after a lost reply learns where its file went. An unattached
stage is kept `DAYS` from its last PUT and swept after that.
"""
from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

DAYS = 7
# The app's one upload limit: a stage, `ingest` and the web's forms (web.MAX_UPLOAD_BYTES).
MAX_BYTES = 90 * 1024 * 1024
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def folder(storage: Path) -> Path:
    return storage / ".stages"


def _iso(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _object(row) -> dict:
    return {"id": row["id"], "sha256": row["sha256"], "bytes": row["bytes"], "mime": row["mime"],
            "name": row["name"], "expires": _iso(row["expires"]), "attached": row["attached"]}


def _expired(row, now: float | None = None) -> bool:
    return row["attached"] is None and row["expires"] <= (now or time.time())


def _row(con: sqlite3.Connection, user_id: int, uid: str):
    return con.execute("SELECT * FROM stages WHERE user_id=? AND id=?", (user_id, uid)).fetchone()


def _drop(con: sqlite3.Connection, row) -> None:
    con.execute("DELETE FROM stages WHERE user_id=? AND id=?", (row["user_id"], row["id"]))
    if row["path"]:
        Path(row["path"]).unlink(missing_ok=True)


def sweep(con: sqlite3.Connection) -> int:
    """Forget every expired unattached stage and its bytes. Run before a PUT,
    so retention needs no timer of its own."""
    gone = con.execute("SELECT * FROM stages WHERE attached IS NULL AND expires<=?",
                       (int(time.time()),)).fetchall()
    for row in gone:
        _drop(con, row)
    con.commit()
    return len(gone)


def put(con: sqlite3.Connection, storage: Path, user_id: int, uid: str, data: bytes,
        sha: str | None, mime: str, name: str) -> tuple[int, dict]:
    """PUT <stage>/<uuid>: 201 stored, 200 the same bytes again, 409 other bytes."""
    import hashlib

    uid = uid.lower()
    if not UUID.match(uid):
        return 400, {"error": "not a UUID"}
    if sha is None or not HEX64.match(sha) or sha != hashlib.sha256(data).hexdigest():
        return 400, {"error": "sha256: required, lowercase hex of the bytes"}
    sweep(con)
    now = int(time.time())
    have = _row(con, user_id, uid)
    if have is not None:
        if have["sha256"] != sha:
            return 409, {"error": "that UUID holds other bytes", "stage": _object(have)}
        if have["attached"] is None:
            # Kept from the last PUT (spec §16 Retention).
            con.execute("UPDATE stages SET expires=? WHERE user_id=? AND id=?",
                        (now + DAYS * 86400, user_id, uid))
            con.commit()
            have = _row(con, user_id, uid)
        return 200, _object(have)
    where = folder(storage)
    where.mkdir(parents=True, exist_ok=True)
    path = where / f"{user_id}-{uid}"
    path.write_bytes(data)
    con.execute(
        "INSERT INTO stages(user_id, id, sha256, bytes, mime, name, path, expires, at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (user_id, uid, sha, len(data), mime, name, str(path), now + DAYS * 86400, now))
    con.commit()
    return 201, _object(_row(con, user_id, uid))


def get(con: sqlite3.Connection, user_id: int, uid: str) -> tuple[int, dict]:
    row = _row(con, user_id, uid.lower())
    if row is None:
        return 404, {"error": "no such stage"}
    if _expired(row):
        return 410, {"error": "the stage expired"}
    return 200, _object(row)


def delete(con: sqlite3.Connection, user_id: int, uid: str) -> tuple[int, dict | None]:
    """204 removed or already gone; 409 attached (only an action on the item removes it)."""
    row = _row(con, user_id, uid.lower())
    if row is None:
        return 204, None
    if row["attached"] is not None:
        return 409, {"error": "already attached", "stage": _object(row)}
    _drop(con, row)
    con.commit()
    return 204, None


def _accepts(mime: str, accepts: list[str] | None) -> bool:
    return accepts is None or any(
        a == mime or (a.endswith("/*") and mime.startswith(a[:-1])) for a in accepts)


def take(con: sqlite3.Connection, user_id: int, ids: list[str], accepts: list[str] | None,
         max_bytes: int | None) -> tuple[int, dict | None, list]:
    """Check every stage a `file` input names (spec §13), before anything is
    written: (200, None, rows), or the refusal for the first bad one. A refusal
    leaves every stage as it was, so the draft and its files stay the client's."""
    rows = []
    for x in ids:
        row = _row(con, user_id, x.lower()) if isinstance(x, str) and UUID.match(x.lower()) else None
        if row is None:
            return 400, {"error": "unknown stage", "stage": x}, []
        if not _accepts(row["mime"], accepts):
            return 400, {"error": f"{row['mime']} is not accepted here", "stage": x}, []
        if max_bytes is not None and row["bytes"] > max_bytes:
            return 400, {"error": "over max_bytes", "stage": x}, []
        if _expired(row):
            return 410, {"error": "the stage expired", "stage": x}, []
        if row["attached"] is not None:
            return 409, {"error": "already attached by another operation", "stage": x}, []
        rows.append(row)
    return 200, None, rows


def mark(con: sqlite3.Connection, row, uri: str) -> None:
    """The stage went into `uri`. Caller commits, with the action's own write;
    the bytes file goes after the commit (`release`)."""
    con.execute("UPDATE stages SET attached=? WHERE user_id=? AND id=?",
                (uri, row["user_id"], row["id"]))


def release(row) -> None:
    """The document store holds its own copy now."""
    Path(row["path"]).unlink(missing_ok=True)
