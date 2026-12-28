"""The carried copy on the wire (hmkit contract/spec.md §16, contract 1.29;
hmkit blocks/sync.md; docs/architecture.md, "The carried copy and the outbox").

The revision log is OBSERVED, not bumped. A walk's first page renders every
item the person may see with the detail functions of app/views.py and gives
the next revision to each one whose rendering changed, and a tombstone to each
one the person held that is gone (`revoked` when the item still exists). hmtrip
writes from the web forms, Telegram, extraction, ingest, the views API and its
weather and places caches, and a gap is derived from records: a bump in every
write path misses one sooner or later, and a missed bump is an offline copy
that is silently wrong. One rendering point cannot miss one.

A trip is rendered again only when something it was rendered from moved: the
database counts its own writes per trip (app/moves.py), the caches name the
files they read (app/outside.py), and the day, HMC's settings and the reader
are compared. What was rendered is remembered in memory, so the first walk
after a start renders everything, which also covers a new version.

Rows are per person, `(user_id, uri)`: sharing or unsharing a trip arrives item
by item in a `since` walk (new items, `revoked` tombstones), and `scope` only
has to cover the account and its role. Two people can hold one item at two
revisions; a person only ever compares their own.

The live board is left out of a rendered record: it is a network read that
changes by the minute, and it would move the revision of every train on every
walk. The detail path still answers it.
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NamedTuple

from . import accounts, home, i18n, mount, moves, outside, pages, passcards, photocopy, photos, places, settings_store, \
    timeline, views

APP = mount.NAME     # the install's name (contract 2.23)
# A photo's files fall into the classes of app/photocopy.py, so a person budgets the
# gallery on the phone. A boarding pass is what a gate asks for, so `pass` is carried
# whole: the card, its barcode PNG and its .pkpass.
KINDS = ["document", "gap", "note", "pass", "photo", "record", "trip"]
LIMIT, MAX_LIMIT = 200, 500
TOMBSTONE_DAYS = 90
OP_DAYS = 30


def declaration() -> dict:
    # 1.33 `stage` (app/stage.py): where a phone puts a file before an action names it.
    return {"sync": {"url": "api/hm/sync", "kinds": KINDS, "stage": "api/hm/stage",
                     "offline": photocopy.OFFLINE}}


# --- created items, for `Location` ------------------------------------------
#
# A create answers the trip (or the record a note is filed on), not the item it
# made. The write wrapper in web.py puts a holder here; the create functions
# name what they made. A dict, not a value: a sync route runs in a worker
# thread with a copy of the context, and only a shared object comes back.
_CREATED: contextvars.ContextVar[dict | None] = contextvars.ContextVar("sync_created", default=None)


def holder() -> dict:
    h: dict = {}
    _CREATED.set(h)
    return h


def created(kind: str, id_) -> None:
    h = _CREATED.get()
    if h is not None and id_ is not None:
        h["uri"] = f"hm://{APP}/{kind}/{id_}"


# --- the counter -------------------------------------------------------------
def _meta(con: sqlite3.Connection, key: str) -> int:
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return int(row[0]) if row else 0


def _set_meta(con: sqlite3.Connection, key: str, value: int) -> None:
    con.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def counter(con: sqlite3.Connection) -> int:
    return _meta(con, "sync_rev")


def floor(con: sqlite3.Connection) -> int:
    return _meta(con, "sync_floor")


def _next(con: sqlite3.Connection) -> int:
    n = counter(con) + 1
    _set_meta(con, "sync_rev", n)
    return n


def lift(con: sqlite3.Connection, past: int) -> None:
    """After a restore (§16): counter and floor move past every revision handed
    out before it, so each such cursor is 410 and its client walks a snapshot."""
    # One past: a cursor AT the old counter must be 410 too (`since < floor`).
    top = max(counter(con), floor(con), past) + 1
    _set_meta(con, "sync_rev", top)
    _set_meta(con, "sync_floor", top)
    # Its own key, not the floor: pruning raises the floor too, and a walk
    # begun before a prune still resumes; one begun before a restore must not.
    _set_meta(con, "sync_lifted", top)
    con.commit()


def lift_file(path: str, past: int) -> None:
    """`lift` on the database at `path`: the restored file before it is renamed
    into place, since the app is restarted after a restore."""
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        lift(con, past)
    finally:
        con.close()


def counter_of(path: str) -> int:
    """The counter of the database at `path`, read before a restore replaces it."""
    if not os.path.exists(path):
        return 0
    try:
        con = sqlite3.connect(path)
        try:
            row = con.execute("SELECT value FROM meta WHERE key='sync_rev'").fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()
    except sqlite3.Error:
        return 0


# --- rendering ---------------------------------------------------------------
_hashes: dict[tuple[str, int, int], str] = {}


def _file_sha(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _hashes:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _hashes[key] = h.hexdigest()
    return _hashes[key]


def _resources(con: sqlite3.Connection, d) -> list[dict]:
    """The original and its rendered pages, the trip page's offline list less
    the viewer page. None optional: a booking's pages are what a gate wants."""
    outside.read(d["stored_path"])      # a file taken out of the store changes the trip too
    f = views.file_value(d)
    out = [{"path": f["path"], "sha256": d["sha256"], "bytes": d["byte_size"],
            "mime": f["mime"], "optional": False}]
    if not pages.viewable(d["filename"]):
        return out
    for n in range(1, pages.count_for(con, d) + 1):
        made = pages.render(Path(d["stored_path"]), d["id"], n)
        if made is None:
            outside.again()
            continue
        out.append({"path": f"files/{d['id']}/page/{n}.jpg", "sha256": _file_sha(made),
                    "bytes": made.stat().st_size, "mime": "image/jpeg", "optional": False})
    return out


def _document(con: sqlite3.Connection, did: int) -> tuple[dict, list] | None:
    d = con.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
    if d is None:
        return None
    res = _resources(con, d)
    # Read again: `count_for` writes page_count the first time, and the item
    # carries it. `ensure_text` fills the read text the item's `text` carries.
    d = views.ensure_text(con, con.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone(),
                          store=True)
    return views.doc_detail(d), res


def _trip_resources(con: sqlite3.Connection, tid: int, entries=None) -> list[dict]:
    """The trip's two downloads at the paths its `kit` and `calendar` fields name,
    hashed from the bytes those routes answer (export/kit.cached, export/calendar.body:
    both a function of the data, no clock in either). Required: a printed kit and an
    import-ready calendar are what a trip is carried for."""
    from .export import calendar, kit, mapview
    out = []
    try:
        made = kit.cached(con, tid)
        out.append({"path": f"kit?trip={tid}", "sha256": _file_sha(made), "bytes": made.stat().st_size,
                    "mime": "application/pdf", "optional": False})
    except Exception as e:
        # A kit that cannot be drawn (no font, a broken original) must not stop the
        # walk: the trip's other items still arrive, and the resource appears, with a
        # new revision, on the first walk after it can be made.
        outside.again()
        print(f"[sync] kit for trip {tid} not carried: {type(e).__name__}: {e}")
    ics = calendar.body(con, tid, entries)
    out.append({"path": f"calendar?trip={tid}", "sha256": hashlib.sha256(ics).hexdigest(),
                "bytes": len(ics), "mime": "text/calendar", "optional": False})
    # The map the trip page draws, at the path its `map` field names (web.trip_map),
    # required: a map that waits on the network is the one a station has no signal
    # for. Its tiles come from the disk cache, so it moves only when a tile that
    # was missing arrives, which is a real change in the file (hmtrip#137).
    if entries is None:
        entries = timeline.build(con, tid)
    drawn = mapview.trip_svg(entries, home.load(con)).encode()
    if drawn:
        out.append({"path": f"map?trip={tid}", "sha256": hashlib.sha256(drawn).hexdigest(),
                    "bytes": len(drawn), "mime": "image/svg+xml", "optional": False})
    return out


def _trip_items(con: sqlite3.Connection, account, tid: int) -> dict[str, tuple[dict, list]]:
    out: dict[str, tuple[dict, list]] = {}
    entries = timeline.build(con, tid)
    out[f"hm://{APP}/trip/{tid}"] = (views.trip_item(con, account, tid), _trip_resources(con, tid, entries))
    routes = places.day_routes(entries)
    for e in entries:
        out[f"hm://{APP}/record/{e.item_id}"] = (views.record_detail(con, tid, entries, e, routes), [])
    for g in views._gaps_of(con, tid):
        out[f"hm://{APP}/gap/{g['id']}"] = (g, [])
    for (did,) in con.execute("SELECT id FROM documents WHERE trip_id=?", (tid,)).fetchall():
        doc = _document(con, did)
        if doc is not None:
            out[f"hm://{APP}/document/{did}"] = doc
    for n in con.execute("SELECT * FROM notes WHERE trip_id=?", (tid,)).fetchall():
        out[f"hm://{APP}/note/{n['id']}"] = (views._note_row(n), [])
    shots = photos.assets(con, tid)
    files = photocopy.resources(con, tid, shots) if shots else {}
    for a in shots:
        out[f"hm://{APP}/photo/{tid}-{a['asset_id']}"] = (views._photo_row(tid, a, detail=True),
                                                         files.get(a["asset_id"], []))
    t = i18n.translator(account.language)
    for c in passcards.cards(con, tid, entries):
        out[f"hm://{APP}/pass/{c['doc_id']}"] = (views._pass_row(tid, c, t), views.pass_resources(c))
    return out


class _Rendered(NamedTuple):
    key: tuple                  # what the trip was rendered from (`_keys`)
    uris: frozenset[str]
    read: outside.Reading


# (database, person) -> trip -> what was rendered at the last walk; and per person a lock, so
# two walks of one person's devices do the work once.
_rendered: dict[tuple[str, int], dict[int, _Rendered]] = {}
_walking: dict[tuple[str, int], threading.Lock] = {}
# `observe` writes a row beside a walk; counted, so the next walk looks at that trip again.
_observed: Counter[tuple[str, int | None]] = Counter()


def _file(con: sqlite3.Connection) -> str:
    return con.execute("PRAGMA database_list").fetchone()[2]


def _keys(con: sqlite3.Connection, account) -> dict[int, tuple]:
    """Everything but files that the rendering of each trip the person may see depends on.
    Read before rendering, so a write during it is seen by the next walk."""
    n, file, state = moves.counts(con), _file(con), settings_store.STATE
    shared = (account, n.get(moves.COMMON), _meta(con, "sync_lifted"), date.today(),
              id(state), getattr(state, "version", None), _observed[file, None])
    return {t["id"]: (*shared, n.get(t["id"]), _observed[file, t["id"]])
            for t in accounts.trips_for(con, account)}


def _parse(uri: str) -> tuple[str, str]:
    kind, _, id_ = uri.removeprefix(f"hm://{APP}/").partition("/")
    return kind, id_


def _trip_of(con: sqlite3.Connection, kind: str, id_: str) -> int | None:
    """The trip an item belongs to, whoever may see it; None when it is gone."""
    if kind == "gap":
        tid = id_.partition("-")[0]
        return int(tid) if tid.isdigit() and con.execute(
            "SELECT 1 FROM trips WHERE id=?", (int(tid),)).fetchone() else None
    if kind == "photo":
        tid, _, asset = id_.partition("-")
        return int(tid) if tid.isdigit() and photos.may_serve(con, int(tid), asset) else None
    if not id_.isdigit():
        return None
    sql = {"trip": "SELECT id FROM trips WHERE id=?", "record": "SELECT trip_id FROM items WHERE id=?",
           "document": "SELECT trip_id FROM documents WHERE id=?",
           "note": "SELECT trip_id FROM notes WHERE id=?",
           "pass": "SELECT trip_id FROM documents WHERE id=? AND lower(filename) LIKE '%.pkpass'"}.get(kind)
    row = con.execute(sql, (int(id_),)).fetchone() if sql else None
    return row[0] if row else None


def render(con: sqlite3.Connection, account, uri: str) -> tuple[dict, list] | None:
    """One item as the walk renders it, or None when the person may not see it."""
    kind, id_ = _parse(uri)
    tid = _trip_of(con, kind, id_)
    if tid is None or not accounts.may_access(con, account, tid):
        return None
    if kind == "trip":
        it = views.trip_item(con, account, tid)
        return (it, _trip_resources(con, tid)) if it else None
    if kind == "record":
        it = views.record_item(con, account, int(id_))
        return (it, []) if it else None
    if kind == "gap":
        it = views.gap_item(con, account, id_)
        return (it, []) if it else None
    if kind == "document":
        return _document(con, int(id_))
    if kind == "note":
        it = views.note_item(con, account, int(id_))
        return (it, []) if it else None
    if kind == "photo":
        found = views._find_photo(con, account, id_)
        return (views._photo_row(*found, detail=True),
                photocopy.resources(con, tid, [found[1]]).get(found[1]["asset_id"], [])) if found else None
    if kind == "pass":
        found = views.find_pass(con, account, id_)
        t = i18n.translator(account.language)
        return (views._pass_row(found[0], found[1], t), views.pass_resources(found[1])) if found else None
    return None


def _revoked(con: sqlite3.Connection, uri: str) -> bool:
    """Gone for this person but still there: someone else may see it."""
    kind, id_ = _parse(uri)
    tid = _trip_of(con, kind, id_)
    if tid is not None and kind == "gap":
        # A gap is derived: its trip existing says nothing about it. One connected, given a
        # stay or corrected is deleted, and a retry from an old copy must hear 410, not 404.
        return any(g["id"] == id_ for g in views._gaps_of(con, tid))
    return tid is not None


# --- the log -------------------------------------------------------------------
def _digest(item: dict, resources: list) -> tuple[str, str]:
    body = json.dumps({"item": item, "resources": resources}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest(), body


def _observe(con: sqlite3.Connection, user_id: int, uri: str, seen, revoked: bool) -> int | None:
    """Write one item's row if it changed; its rev. Inside the caller's transaction."""
    row = con.execute("SELECT rev, digest, deleted FROM sync_items WHERE user_id=? AND uri=?",
                      (user_id, uri)).fetchone()
    if seen is None:
        if row is None:
            return None
        if row["deleted"]:
            return row["rev"]
        rev = _next(con)
        con.execute("UPDATE sync_items SET rev=?, digest=NULL, body=NULL, deleted=1, reason=?, "
                    "at=? WHERE user_id=? AND uri=?",
                    (rev, "revoked" if revoked else None, int(time.time()), user_id, uri))
        return rev
    digest, body = _digest(*seen)
    if row is not None and not row["deleted"] and row["digest"] == digest:
        return row["rev"]
    rev = _next(con)
    con.execute("INSERT INTO sync_items(user_id, uri, rev, digest, body, deleted, reason, at) "
                "VALUES(?, ?, ?, ?, ?, 0, NULL, ?) ON CONFLICT(user_id, uri) DO UPDATE SET "
                "rev=excluded.rev, digest=excluded.digest, body=excluded.body, deleted=0, "
                "reason=NULL, at=excluded.at", (user_id, uri, rev, digest, body, int(time.time())))
    return rev


def _prune(con: sqlite3.Connection) -> None:
    cut = int(time.time()) - TOMBSTONE_DAYS * 86400
    top = con.execute("SELECT max(rev) FROM sync_items WHERE deleted=1 AND at < ?", (cut,)).fetchone()[0]
    if top is not None:
        con.execute("DELETE FROM sync_items WHERE deleted=1 AND at < ?", (cut,))
        _set_meta(con, "sync_floor", max(floor(con), top))
    con.execute("DELETE FROM sync_ops WHERE at < ?", (int(time.time()) - OP_DAYS * 86400,))


def reconcile(con: sqlite3.Connection, account) -> None:
    """Bring the person's rows up to what they may see now. Rendered first,
    because the renderers commit (page counts, caches); written in one
    immediate transaction so two walkers never take one revision twice."""
    who = (_file(con), account.id)
    with _walking.setdefault(who, threading.Lock()):
        before, keys = _rendered.get(who), _keys(con, account)
        now = {tid: r for tid, r in (before or {}).items() if keys.get(tid) == r.key and r.read.holds()}
        if before is not None and len(now) == len(before) == len(keys):
            return
        kept = set().union(*(r.uris for r in now.values()))
        seen: dict[str, tuple[dict, list]] = {}
        for tid, key in keys.items():
            if tid in now:
                continue
            with outside.watch() as read:
                items = _trip_items(con, account, tid)
            now[tid] = _Rendered(key, frozenset(items), read)
            seen.update(items)
        con.commit()
        con.execute("BEGIN IMMEDIATE")
        try:
            held = {r[0] for r in con.execute(
                "SELECT uri FROM sync_items WHERE user_id=? AND deleted=0", (account.id,))}
            for uri, it in seen.items():
                _observe(con, account.id, uri, it, False)
            for uri in held - set(seen) - kept:
                _observe(con, account.id, uri, None, _revoked(con, uri))
            _prune(con)
            con.commit()
        except BaseException:
            con.rollback()
            raise
        _rendered[who] = now


def observe(con: sqlite3.Connection, account, uri: str) -> tuple[int | None, tuple | None]:
    """(rev, (item, resources) or None) for one item, its row brought up to date."""
    seen = render(con, account, uri)
    revoked = seen is None and _revoked(con, uri)
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        rev = _observe(con, account.id, uri, seen, revoked)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    _observed[_file(con), _trip_of(con, *_parse(uri))] += 1
    return rev, seen


def tombstone(con: sqlite3.Connection, user_id: int, uri: str) -> dict | None:
    row = con.execute("SELECT rev, deleted, reason FROM sync_items WHERE user_id=? AND uri=?",
                      (user_id, uri)).fetchone()
    return _change(uri, row["rev"], None, row["reason"]) if row is not None and row["deleted"] else None


def scope(account) -> str:
    """The account and its role: what a person may see changes per trip, and
    that arrives item by item (module docstring)."""
    role = "admin" if account.is_admin else "user"
    return hashlib.sha256(f"hmtrip-sync/1:{account.id}:{role}".encode()).hexdigest()[:24]


def _change(uri: str, rev: int, body: str | None, reason: str | None) -> dict:
    if body is None:
        out = {"uri": uri, "rev": rev, "deleted": True}
        if reason:
            out["reason"] = reason
        return out
    data = json.loads(body)
    return {"uri": uri, "rev": rev, "item": data["item"], "resources": data["resources"]}


def _cursor(**c) -> str:
    return base64.urlsafe_b64encode(json.dumps(c, separators=(",", ":")).encode()).decode().rstrip("=")


def _uncursor(s: str) -> dict | None:
    try:
        c = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)))
    except (ValueError, TypeError):
        return None
    ok = (isinstance(c, dict) and set(c) == {"p", "a", "s", "r", "u"}
          and all(isinstance(c[k], int) and not isinstance(c[k], bool) for k in ("p", "a", "r"))
          and (c["s"] is None or isinstance(c["s"], int)) and isinstance(c["u"], str))
    return c if ok else None


def walk(con: sqlite3.Connection, account, since: str | None, after: str | None,
         limit: str | None) -> tuple[int, dict]:
    """(status, body) of `GET api/hm/sync` (§16)."""
    if limit is None:
        n = LIMIT
    elif limit.isdigit() and 1 <= int(limit) <= MAX_LIMIT:
        n = int(limit)
    else:
        return 400, {"error": f"malformed limit: 1 to {MAX_LIMIT}"}
    if since is not None and not since.isdigit():
        return 400, {"error": "malformed since"}
    s = int(since) if since is not None else None
    if after is not None:
        c = _uncursor(after)
        if c is None or c["p"] != account.id or (since is not None and c["s"] != s):
            return 400, {"error": "malformed after"}
        as_of, s, key = c["a"], c["s"], (c["r"], c["u"])
        # `as_of < sync_lifted`: a walk begun in the database a restore replaced.
        if as_of > counter(con) or as_of < _meta(con, "sync_lifted") \
                or (s is not None and s < floor(con)):
            return 410, {"error": "this walk's revisions are no longer kept; walk a snapshot"}
    else:
        if s is not None and (s > counter(con) or s < floor(con)):
            return 410, {"error": "since is not a revision this app keeps; walk a snapshot"}
        reconcile(con, account)
        as_of, key = counter(con), (-1, "")
    sql = ("SELECT uri, rev, body, reason FROM sync_items WHERE user_id=? AND rev <= ? "
           "AND (rev > ? OR (rev = ? AND uri > ?)) ")
    args: list = [account.id, as_of, key[0], key[0], key[1]]
    if s is None:
        sql += "AND deleted=0 "
    else:
        sql += "AND rev > ? "
        args.append(s)
    rows = con.execute(sql + "ORDER BY rev, uri LIMIT ?", (*args, n + 1)).fetchall()
    more = len(rows) > n
    rows = rows[:n]
    nxt = (_cursor(p=account.id, a=as_of, s=s, r=rows[-1]["rev"], u=rows[-1]["uri"])
           if more else None)
    return 200, {"as_of": as_of, "scope": scope(account), "next": nxt,
                 "changes": [_change(r["uri"], r["rev"], r["body"], r["reason"]) for r in rows]}


# --- the outbox's operations -------------------------------------------------
def op_get(con: sqlite3.Connection, user_id: int, op_id: str):
    return con.execute("SELECT * FROM sync_ops WHERE user_id=? AND op_id=?", (user_id, op_id)).fetchone()


def op_put(con: sqlite3.Connection, user_id: int, op_id: str, request_sha: str, status: int,
           headers: dict, body: bytes) -> None:
    con.execute("INSERT OR IGNORE INTO sync_ops(user_id, op_id, request_sha, status, headers, body, at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (user_id, op_id, request_sha, status, json.dumps(headers), body, int(time.time())))
    con.commit()
