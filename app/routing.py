"""Contract 1.8 routing (hmkit contract/spec.md §11, HMC#10 S5 Part E).

HMC is the only caller; the routes in web.py are thin and the decisions are
here. `ingest`, `resolve` and `search` act as the person (their trips, their
access); `events` is the governor's.

**Where an ingested document goes.** HMTrip files everything into a trip and
HMC names none, so the document goes where the person's own upload would: the
trip the app opens on for them (their newest live trip, `accounts.trips_for`),
or a new trip they are on when they have none. Reason: no question at ingest
time (app/trips.py: "throw a pile of files in and walk away"), and the place it
lands is the place the person looks first. **Unless the upload names its trip**
(contract 1.26 `into`, hmtrip#127): a phone uploading from inside a trip sends
`hm://hmtrip/trip/<id>`, and the file goes there or nowhere (`into_trip`). The uri is answered at once and
the reading runs on the ingest worker, like an upload's.

**Duplicates are by content across the instance**, as they always were here
(`documents.sha256` is unique): the same bytes already filed answer 200
`duplicate` with that document, even when it sits in a trip this person is not
on. Two copies of one booking would make two reservations (app/ingest.py).
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date

from . import accounts, feed, trips

# `record` and `gap` since 2.16.0: the itinerary's entities (app/views.py);
# a gap's id is `<trip>-<digest>` (views._gap_id), every other id a number.
# `note` and `photo` since 2.23.0 (hmtrip#127 part 4); a photo's id is
# `<trip>-<asset>` (views.PHOTO_ID), as an asset is unique only in its trip.
# `pass` since hmtrip#144: a wallet pass, whose id is its document's.
ENTITIES = ["document", "gap", "note", "pass", "photo", "record", "trip"]
HINTS = ["booking", "ticket"]
# What a staged file attached in the app may be (views' file input, stage.take).
ATTACH = ["application/pdf", "image/*", "application/vnd.apple.pkpass"]
# What HMC may route in: text/plain since 3.11.0, selected text shared from a phone (a schedule,
# booking notes), checked as readable UTF-8 and kept as a .txt by web.hm_ingest.
ACCEPTS = ATTACH + ["text/plain"]
URI = re.compile(rf"^hm://{re.escape(feed.APP)}/(document|gap|note|pass|photo|record|trip)/([A-Za-z0-9._-]{{1,64}})$")
GAP_ID = re.compile(r"^\d+-[0-9a-f]{16}$")

_MAGIC = ((b"%PDF-", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"),
          (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))


def declaration(max_bytes: int) -> dict:
    return {
        "ingest": {"url": "api/hm/ingest", "accepts": ACCEPTS, "hints": HINTS,
                   "max_bytes": max_bytes, "resumable": False, "into": ["trip"],
                   # 1.64: the phone's Home Screen scan offers only apps that declare one.
                   # No hint: a scan is a booking or a ticket, and the reader tells which.
                   "scan": {"label": "Scan to HMTrip"}},
        "resolve": "api/hm/resolve",
        "search": "api/hm/search",
        "events": "api/hm/events",
        "entities": ENTITIES,
    }


def sniff(head: bytes, filename: str) -> str:
    """The type of bytes sent as application/octet-stream (§11)."""
    for magic, ctype in _MAGIC:
        if head.startswith(magic):
            return ctype
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1"):
        return "image/heic"
    if head[:2] == b"PK" and filename.lower().endswith(".pkpass"):
        return "application/vnd.apple.pkpass"
    return "application/octet-stream"


def plain_text(data: bytes) -> bool:
    """Readable UTF-8 text: strict UTF-8, no control characters but line breaks and tabs."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return bool(text.strip()) and not any(
        (ord(c) < 32 and c not in "\t\n\r\f") or c == "\x7f" for c in text)


def accepted(ctype: str) -> bool:
    ctype = ctype.split(";", 1)[0].strip().lower()
    return any(a == ctype or (a.endswith("/*") and ctype.startswith(a[:-1])) for a in ACCEPTS)


def target_trip(con: sqlite3.Connection, account) -> int:
    """The trip an ingested document is filed in (module docstring)."""
    for row in accounts.trips_for(con, account):
        if not row["archived"]:
            return row["id"]
    trip_id = trips.create(con, date.today(), None, reuse=False)
    con.execute("INSERT OR IGNORE INTO trip_users(trip_id, user_id) VALUES(?,?)",
                (trip_id, account.id))
    con.commit()
    return trip_id


def into_trip(con: sqlite3.Connection, account, into: str | None) -> tuple[int, int | None]:
    """(status, trip id) for an upload's `into` (contract 1.26 §11): 200 and None when
    absent; 400 for anything but this app's trip uri; 404 for a trip the person is not
    on, the same as one that does not exist. An archived trip is still theirs to file into,
    as the trip page's own upload does."""
    if into is None:
        return 200, None
    parsed = parse(into)
    if parsed is None or parsed[0] != "trip":
        return 400, None
    if parsed[1] is None or not accounts.may_access(con, account, parsed[1]):
        return 404, None
    if con.execute("SELECT 1 FROM trips WHERE id=?", (parsed[1],)).fetchone() is None:
        return 404, None
    return 200, parsed[1]


def from_(kind: str, id_: int, label: str) -> dict:
    return {"app": feed.APP, "uri": f"hm://{feed.APP}/{kind}/{id_}", "label": (label or kind)[:200]}


def parse(uri: str | None) -> tuple[str, int | str | None] | None:
    """(kind, id) of one of this app's uris; id None when it cannot exist.
    None for a malformed or foreign uri (400)."""
    m = URI.match(uri or "")
    if not m:
        return None
    if m.group(1) == "gap":
        return "gap", m.group(2) if GAP_ID.match(m.group(2)) else None
    if m.group(1) == "photo":
        return "photo", m.group(2)
    return m.group(1), int(m.group(2)) if m.group(2).isdigit() else None


def find(con: sqlite3.Connection, account, kind: str, id_: int | None):
    """The row, if this person may see it. Unknown, gone and someone else's
    are one answer (§11)."""
    if id_ is None:
        return None
    if kind == "trip":
        row = con.execute("SELECT * FROM trips WHERE id=?", (id_,)).fetchone()
        return row if row is not None and accounts.may_access(con, account, id_) else None
    if kind in ("record", "gap", "note", "photo"):
        from . import views  # views imports this module
        return {"record": views.record_item, "gap": views.gap_item, "note": views.note_item,
                "photo": views.photo_item}[kind](con, account, id_)
    if kind == "pass":
        from . import views
        return views.pass_item(con, account, str(id_))
    row = con.execute("SELECT * FROM documents WHERE id=?", (id_,)).fetchone()
    if row is None or row["trip_id"] is None or not accounts.may_access(con, account, row["trip_id"]):
        return None
    return row


def resolved(kind: str, row) -> dict:
    if kind == "photo":
        trip, asset = row["id"].split("-", 1)
        return {"uri": f"hm://{feed.APP}/photo/{row['id']}", "kind": kind, "label": row["name"][:200],
                "url": f"photos/{asset}?trip={trip}"}
    if kind in ("pass", "record", "gap", "note"):
        trip = row["trip"].rsplit("/", 1)[1]
        label = {"pass": "title", "record": "title", "gap": "message", "note": "body"}[kind]
        # A pass opens the trip's Passes page, the carousel the web has.
        page = f"passes?trip={trip}" if kind == "pass" else f"?trip={trip}"
        return {"uri": f"hm://{feed.APP}/{kind}/{row['id']}", "kind": kind, "url": page,
                "label": row[label][:200]}
    if kind == "trip":
        return {"uri": f"hm://{feed.APP}/trip/{row['id']}", "label": row["name"],
                "url": f"?trip={row['id']}", "kind": "trip"}
    return {"uri": f"hm://{feed.APP}/document/{row['id']}", "label": row["filename"],
            "url": f"files/{row['id']}/view", "kind": "document"}


def used(con: sqlite3.Connection, doc_id: int) -> bool:
    """A document that backs a record cannot be removed (web.delete_file)."""
    return con.execute("SELECT 1 FROM item_documents WHERE document_id=? LIMIT 1",
                       (doc_id,)).fetchone() is not None


def _snippet(text: str | None, q: str) -> str | None:
    if not text:
        return None
    i = text.lower().find(q)
    if i < 0:
        return None
    lo = max(0, i - 60)
    return " ".join(text[lo:i + len(q) + 60].split())


def search(con: sqlite3.Connection, account, q: str, limit: int) -> list[dict]:
    """Trips by name, then bookings by what they are and where, then documents by name, then by
    their text."""
    ql = q.lower()
    visible = {r["id"]: r for r in accounts.trips_for(con, account)}
    rows: list[dict] = []
    for t in visible.values():
        if ql in (t["name"] or "").lower():
            rows.append({"from": from_("trip", t["id"], t["name"])})
    if visible:
        # A booking as its own list finds it, by title, and by the places and the number a person knows (hmobile#517).
        from . import views   # it imports this module
        found = []
        for tid, e, _ in views._all_records(con, account):
            if tid not in visible:
                continue
            named = ql in (e.title or "").lower()
            told = [str(v) for v in (views._value(e, k) for k in ("place_name", "from_name", "to_name", "address", "confirmation")) if v]
            if named or any(ql in v.lower() for v in told):
                found.append((not named, tid, e))
        found.sort(key=lambda f: f[0])
        for _, tid, e in found:
            day = e.start.date().isoformat() if e.start else None
            rows.append({"from": from_("record", e.item_id, e.title),
                         "snippet": " · ".join(x for x in (visible[tid]["name"], day) if x)[:200]})
    if visible:
        marks = ",".join("?" * len(visible))
        docs = con.execute(
            f"SELECT id, trip_id, filename, text_cache FROM documents WHERE trip_id IN ({marks}) "
            "AND (lower(filename) LIKE ? OR lower(text_cache) LIKE ?) ORDER BY id DESC LIMIT ?",
            (*visible, f"%{ql}%", f"%{ql}%", limit * 2)).fetchall()
        by_name = [d for d in docs if ql in d["filename"].lower()]
        by_text = [d for d in docs if ql not in d["filename"].lower()]
        for d in by_name + by_text:
            row = {"from": from_("document", d["id"], d["filename"])}
            snip = _snippet(d["text_cache"], ql)
            trip = visible[d["trip_id"]]["name"]
            row["snippet"] = (snip or trip)[:200]
            rows.append(row)
    return rows[:limit]


def events(con: sqlite3.Connection, after: str | None, limit: int) -> tuple[int, dict | None]:
    """(status, body) for one page of the feed."""
    seq = feed.last_issued(con)
    start = 0
    if after is not None:
        if not after.isdigit() or int(after) > seq:
            return 400, None
        start = int(after)
        oldest = con.execute("SELECT min(id) FROM feed_events").fetchone()[0]
        if oldest is not None and start < oldest - 1:
            return 410, None
    found = con.execute("SELECT * FROM feed_events WHERE id > ? ORDER BY id LIMIT ?",
                        (start, limit)).fetchall()
    out = [{"id": str(e["id"]), "at": e["at"], "type": e["type"], "sha256": e["sha256"],
            "from": {"app": feed.APP, "uri": e["uri"], "label": e["label"]},
            "person": e["person"], "via": e["via"]} for e in found]
    # Nothing new: unchanged, or with no `after` the last id ever issued, so a
    # pruned, empty feed never hands out a cursor older than what it keeps.
    cursor = str(found[-1]["id"]) if found else (after if after is not None else str(seq))
    return 200, {"events": out, "cursor": cursor}
