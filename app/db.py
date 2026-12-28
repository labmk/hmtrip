"""SQLite schema, connection handling and migrations.

Design note — why `item_fields` instead of wide nullable columns on `items`:

TREK died on exactly this. Its `reservations` table had `local_date`, `timezone`
and `code` columns sitting empty while the extractor had supplied all three. A
wide table makes dropping a field the *default* behaviour: the importer simply
never writes the column, nothing errors, and the loss is invisible until someone
reads the database months later.

Here every extracted value is a row. An extractor cannot "forget" a field — it
either produced a row or it did not, and both are visible. Reconciliation then
picks a winner per field across the paths without destroying the losers, so a
bad LLM guess can always be traced and overridden without re-running ingest.

Migrations are a plain ordered list of scripts. Each runs once, inside a
transaction, and `meta.schema_version` records how far we got. No framework:
the whole history fits on a screen and a home server does not need more.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path

from . import moves

# --- v1: the original shape ---------------------------------------------
V1 = """
CREATE TABLE IF NOT EXISTS trips (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY,
    trip_id       INTEGER REFERENCES trips(id) ON DELETE CASCADE,
    sha256        TEXT NOT NULL UNIQUE,
    filename      TEXT NOT NULL,
    media_type    TEXT,
    byte_size     INTEGER NOT NULL,
    stored_path   TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'booking',
    text_cache    TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY,
    trip_id     INTEGER REFERENCES trips(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS extractions (
    id            INTEGER PRIMARY KEY,
    document_id   INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    note_id       INTEGER REFERENCES notes(id) ON DELETE CASCADE,
    path          TEXT NOT NULL,
    engine        TEXT NOT NULL,
    status        TEXT NOT NULL,
    raw           TEXT,
    error         TEXT,
    duration_ms   INTEGER,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    trip_id     INTEGER REFERENCES trips(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    dedup_key   TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (trip_id, dedup_key)
);

CREATE TABLE IF NOT EXISTS item_fields (
    id            INTEGER PRIMARY KEY,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    field         TEXT NOT NULL,
    value         TEXT,
    path          TEXT NOT NULL,
    confidence    REAL NOT NULL DEFAULT 0.5,
    extraction_id INTEGER REFERENCES extractions(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_item_fields ON item_fields(item_id, field);

CREATE TABLE IF NOT EXISTS item_documents (
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, document_id)
);
"""

# --- v2: people, human-readable refs, accounts ---------------------------
V2 = """
-- A traveller. Scoped to a trip rather than global: "Mum" on one trip and "Mum"
-- on another are the same human, but the tool has no way to know that and
-- guessing would silently merge two families' worth of seats.
CREATE TABLE IF NOT EXISTS persons (
    id          INTEGER PRIMARY KEY,
    trip_id     INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (trip_id, name)
);

-- One row per traveller ON one item. `person_id` is NULLABLE on purpose: a
-- Renfe ticket gives five seats and no names at all, and a seat with an unknown
-- occupant is still a fact worth keeping. Naming it later fills in the person
-- without disturbing the seat.
CREATE TABLE IF NOT EXISTS item_persons (
    id            INTEGER PRIMARY KEY,
    item_id       INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    person_id     INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    seat          TEXT,
    ticket_number TEXT,
    note          TEXT,
    UNIQUE (item_id, seat, ticket_number)
);
CREATE INDEX IF NOT EXISTS idx_item_persons ON item_persons(item_id);

-- Accounts. `role` is 'admin' or 'user'; membership of a trip is separate, so
-- an admin is not implicitly on every trip — they can administer without
-- appearing in someone else's itinerary.
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT,
    role          TEXT NOT NULL DEFAULT 'user',
    telegram_id   INTEGER UNIQUE,
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS trip_users (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (trip_id, user_id)
);

-- Monotonic handle counters. Separate from `items` so a handle is never reused
-- after a deletion: the row that proves train2 was taken must outlive train2.
CREATE TABLE IF NOT EXISTS ref_counters (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    prefix  TEXT NOT NULL,
    last    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (trip_id, prefix)
);

-- Failed logins, for rate limiting and banning. Kept as raw attempts rather
-- than a counter so a ban can be explained after the fact and lifted without
-- losing the history that justified it.
CREATE TABLE IF NOT EXISTS login_attempts (
    id       INTEGER PRIMARY KEY,
    ip       TEXT NOT NULL,
    username TEXT,
    ok       INTEGER NOT NULL,
    at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_login_attempts ON login_attempts(ip, at);

CREATE TABLE IF NOT EXISTS ip_bans (
    ip         TEXT PRIMARY KEY,
    until      TEXT NOT NULL,
    reason     TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

# `ref` is the human handle: train1, apt2, rest3. Added separately because
# SQLite cannot add a UNIQUE column in one ALTER.
V2_REFS = [
    "ALTER TABLE items ADD COLUMN ref TEXT",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_items_ref ON items(trip_id, ref)",
]

# --- v3: TOTP columns ----------------------------------------------------
# Separate `totp_confirmed` from `totp_secret` on purpose: a secret exists from
# the moment enrolment starts, but it must not gate a login until the user has
# proved they can produce a code — otherwise abandoning the QR screen halfway
# locks them out of their own account.
V3 = [
    "ALTER TABLE users ADD COLUMN totp_secret TEXT",
    "ALTER TABLE users ADD COLUMN totp_confirmed INTEGER NOT NULL DEFAULT 0",
]

# --- v4: archiving a finished trip ---------------------------------------
# A flag rather than a separate table or a delete: an archived trip is still a
# trip — you still want last June's hotel address — it simply stops competing
# for newly imported documents and stops crowding the menu.
V4 = [
    "ALTER TABLE trips ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
]

# --- v5: identity, language, and accounts that start life on a ticket -----
#
# `travel_name` is the whole mechanism behind linking a person to an account: a
# boarding pass says "Mr MATTIAS NOVAKOVYANTS" and the account is `mattias`, and
# nothing but a stated alias can bridge those two. It is matched with the same
# fold `persons` uses, so "NOVAKOVYANTS/MATTIAS MR" finds him too.
#
# `status` carries the bilateral half: a traveller who appears on a ticket gets
# a **pending** account immediately — visible to an administrator, unable to
# sign in — rather than being a name in a seat list that somebody must remember
# to turn into a user. Pending accounts have no password and no username worth
# the name; completing one is a deliberate administrative act.
V5 = [
    "ALTER TABLE users ADD COLUMN travel_name TEXT",
    "ALTER TABLE users ADD COLUMN social TEXT",
    "ALTER TABLE users ADD COLUMN language TEXT",
    "ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'",
    "ALTER TABLE users ADD COLUMN seen_on TEXT",
]

# --- v6: notes that belong to a record, and are editable ------------------
#
# A note was a write-only thing: you typed it, an extractor read it, and the
# text sat in a list nobody could correct. Two changes, one column. `item_id`
# lets a note hang off a record — "the door sticks, lift it" belongs on the
# apartment, not in a general pile — and NULL keeps the trip-wide notes exactly
# where they were.
V6 = [
    "ALTER TABLE notes ADD COLUMN item_id INTEGER REFERENCES items(id) ON DELETE CASCADE",
    "ALTER TABLE notes ADD COLUMN edited_at TEXT",
    "CREATE INDEX IF NOT EXISTS idx_notes_item ON notes(item_id)",
]

# --- v7: photos live in Immich, and hmtrip holds only the reference --------
#
# `immich_key` is sealed (see app/immich.py) with a secret from the pod Secret,
# so a copy of this database is not a copy of the family's photo library. It is
# per account, not per app: the blast radius of one leaked key is one user, and
# a trip's gallery belongs to whoever created the trip.
#
# **`album_assets` is an authorisation table before it is a cache.** The photo
# proxy serves an asset only if a row here binds it to a trip the caller may
# see. Checking "does the key work" instead would make hmtrip an open read proxy
# over the whole library by asset-id enumeration — every asset id is a UUID, but
# one leaked album read would hand over thousands of them.
V7 = [
    "ALTER TABLE users ADD COLUMN immich_key TEXT",
    "ALTER TABLE users ADD COLUMN immich_account TEXT",
    """CREATE TABLE IF NOT EXISTS trip_albums (
        trip_id    INTEGER PRIMARY KEY REFERENCES trips(id) ON DELETE CASCADE,
        owner_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        album_id   TEXT NOT NULL,
        album_name TEXT,
        synced_at  TEXT,
        linked_at  TEXT NOT NULL DEFAULT (datetime('now'))
    )""",
    """CREATE TABLE IF NOT EXISTS album_assets (
        trip_id  INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        asset_id TEXT NOT NULL,
        kind     TEXT NOT NULL DEFAULT 'IMAGE',
        filename TEXT,
        taken_at TEXT,
        lat      REAL,
        lon      REAL,
        width    INTEGER,
        height   INTEGER,
        PRIMARY KEY (trip_id, asset_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_album_assets_day ON album_assets(trip_id, taken_at)",
]

# --- v8: the photo store is a choice, and Immich's address is not a constant --
#
# `immich_url` per account, because "the Immich instance" is not a property of
# hmtrip: another household member may run their own, and the default in the
# ConfigMap is a default, not a law. Empty means "use the configured default".
#
# `trip_albums.kind` is the real change: a gallery is either LOCAL (files in
# hmtrip's own storage, always available, nothing to connect) or IMMICH (a
# linked album). Local is the default so the feature works with no external
# service at all; Immich is opt-in for the household that already runs one.
V8 = [
    "ALTER TABLE users ADD COLUMN immich_url TEXT",
    "ALTER TABLE trip_albums ADD COLUMN kind TEXT NOT NULL DEFAULT 'immich'",
    "ALTER TABLE album_assets ADD COLUMN stored_path TEXT",
    "ALTER TABLE album_assets ADD COLUMN bytes INTEGER",
    "ALTER TABLE album_assets ADD COLUMN added_at TEXT",
]

# --- v9: withdrawn --------------------------------------------------------
#
# v9 created an `upload_tokens` table for a share-sheet upload path that was
# built without being asked for and reverted the same day. The number is kept
# and left empty rather than reused: a database that already ran the original
# v9 records itself as version 9, and renumbering would make the next
# migration skip it. v10 drops what v9 made.
V9: list[str] = []

# --- v10: remove the upload-token table -----------------------------------
#
# Dropped rather than left in place: an unused credential table is a thing that
# looks like it means something, and the next person to read the schema would
# assume tokens are a supported way in. `IF EXISTS`, because a database created
# after the revert never had one.
V10 = [
    "DROP TABLE IF EXISTS upload_tokens",
]

# --- v11: remembered station ids for the live board ------------------------
#
# A feed's id for a station never changes, so looking it up once and keeping it
# turns a geocode-per-page-view into a geocode-per-station-ever. The service is
# run by volunteers; this is the difference between using it and abusing it.
# An empty `stop_id` is a real answer — "nothing knows this station" — and is
# stored so it is not asked again.
V11 = [
    """CREATE TABLE IF NOT EXISTS live_stops (
        name_key    TEXT PRIMARY KEY,
        stop_id     TEXT,
        resolved_at TEXT NOT NULL DEFAULT (datetime('now'))
    )""",
]

# --- v12: how many pages a document has ------------------------------------
#
# The in-app viewer draws one <img> per page, so the trip page has to know the
# count to list what an offline copy needs — and asking `pdfinfo` for every
# document on every page view is twenty processes for a page that is usually
# read on a phone over a tunnel. It is a property of the file, which never
# changes, so it is written once when the file is stored.
#
# NULL means "not asked yet", not "no pages": a document stored before this
# column existed has no answer until something opens it, and a zero would be a
# lie that the viewer would then honour.
V12 = [
    "ALTER TABLE documents ADD COLUMN page_count INTEGER",
]

# --- v13: warnings somebody has decided to live with -----------------------
#
# Gaps are computed from the timeline every time it is drawn, so there is no row
# to mark — the ignore is keyed to the FACT (kind, dates, records) instead. See
# `timeline.Gap.key`. A key whose gap no longer exists is never matched again
# and costs a few dozen bytes; deleting it would be tidier and would also mean
# guessing that the person changed their mind.
V13 = [
    """CREATE TABLE IF NOT EXISTS gap_ignores (
        trip_id    INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
        gap_key    TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (trip_id, gap_key)
    )""",
]

# hmtrip#78. `settings` holds what an admin edits on a page (the Google Places
# key is the first): one owner per setting, so nothing here has an environment
# twin. `place_info` is a CACHE of what Google said about an item's place -
# derived, refetchable, and deleted with its item - kept apart from
# item_fields because a lookup is not something the document said.
V14 = [
    """CREATE TABLE IF NOT EXISTS settings (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    )""",
    """CREATE TABLE IF NOT EXISTS place_info (
        item_id    INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
        query      TEXT NOT NULL,
        place_id   TEXT,
        maps_uri   TEXT,
        name       TEXT,
        hours      TEXT,
        status     TEXT NOT NULL,
        fetched_at TEXT NOT NULL
    )""",
]

# hmtrip#84: passkeys, and the epoch that makes a credential change end the
# sessions it should. The PUBLIC key only (x, y of a P-256 point, hex): the
# private half never leaves the device, which is the point of the protocol.
# `passkeys_off` is the administrator's per-account toggle; it hides the rows
# rather than deleting them, so switching it back restores the devices.
# `token_epoch` is carried in the session cookie; bumping it signs out every
# session of that account (hmkit accounts.md, "Revocation goes through the
# existing epoch" - which this app did not have until now).
V15 = [
    """CREATE TABLE IF NOT EXISTS passkeys (
        id            INTEGER PRIMARY KEY,
        user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        credential_id TEXT NOT NULL UNIQUE,
        x             TEXT NOT NULL,
        y             TEXT NOT NULL,
        sign_count    INTEGER NOT NULL DEFAULT 0,
        label         TEXT NOT NULL DEFAULT '',
        created_at    TEXT NOT NULL DEFAULT (datetime('now')),
        last_used     TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS passkeys_user ON passkeys(user_id)",
    "ALTER TABLE users ADD COLUMN passkeys_off INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN token_epoch INTEGER NOT NULL DEFAULT 0",
]

# HMC SSO identity (hmkit contract/spec.md §3). Identity
# only: this column maps a verified token's `sub` to an account, and is set by
# an admin, never by the token itself. NULL for every account that signs in
# with a passphrase only — the partial unique index leaves those free to
# collide (many NULLs, one row each) while still refusing two accounts
# claiming the same `hmc_sub`.
V16 = [
    "ALTER TABLE users ADD COLUMN hmc_sub TEXT",
    "CREATE UNIQUE INDEX IF NOT EXISTS users_hmc_sub ON users(hmc_sub) "
    "WHERE hmc_sub IS NOT NULL",
]

# HMC settings ownership (hmkit contract/spec.md §6, HMC#8 S3). Every stored
# setting was owned by "app" (edited on this app's own admin page) until HMC
# pushed a value through the admin.config route (removed in managed only),
# which flipped it to "hmc". The columns stay for the rows they hold. `ref` names the
# kind of thing HMC pushed in when the setting accepts one ("llm" for the AI
# keys); it travels with the value, not with the column, so it is nullable and
# has no default worth asserting.
V17 = [
    "ALTER TABLE settings ADD COLUMN owner TEXT NOT NULL DEFAULT 'app'",
    "ALTER TABLE settings ADD COLUMN ref TEXT",
]

# Governed mode, contract 1.2 (hmkit contract/spec.md §7).
# `email`/`display_name` are the profile HMC pushes through `admin.users`
# - `travel_name` stays app-owned, never written by HMC, because it is the
# name on a ticket rather than the person's own choice of how to be shown.
# `suspended` is HMC's "active: false": it refuses sign-in without touching
# `role` or `disabled`, so a re-grant restores exactly what was there.
# `gov_disabled`/`gov_created` tell an account governance turned off (had a
# passphrase, comes back on unenroll) apart from one governance made from
# nothing (stays off until an app admin reactivates it by hand) - the two
# `DELETE .../governed` rules would otherwise be indistinguishable from a
# `disabled=1` row alone. `governed_backup_admin` (a row in the existing
# `settings` table, not sealed like a secret) is read by `accounts.governed`.
V18 = [
    "ALTER TABLE users ADD COLUMN email TEXT",
    "ALTER TABLE users ADD COLUMN display_name TEXT",
    "ALTER TABLE users ADD COLUMN suspended INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN gov_disabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN gov_created INTEGER NOT NULL DEFAULT 0",
]

# HMC#10 S5 Part E, contract 1.8 (app/routing.py, app/feed.py): who added a
# document, so the routing feed and `resolve` know whose it is, and the feed
# HMC pulls. AUTOINCREMENT because the id is the cursor and must never be
# reused after a prune.
V19 = [
    "ALTER TABLE documents ADD COLUMN added_by INTEGER REFERENCES users(id) ON DELETE SET NULL",
    """CREATE TABLE IF NOT EXISTS feed_events (
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        at      INTEGER NOT NULL,
        type    TEXT NOT NULL,
        sha256  TEXT,
        uri     TEXT NOT NULL,
        label   TEXT NOT NULL,
        person  TEXT NOT NULL,
        via     TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_feed_events_at ON feed_events(at)",
]



def _v20_documents_autoincrement(con: sqlite3.Connection) -> None:
    """A document id is never reused (2.09.1). The id is the item's uri,
    `hm://hmtrip/document/<id>` (contract 1.8 §11: "never reused for another
    item"), and a plain rowid hands a deleted top row's id to the next
    document: on a test server an HMC undo then a new upload made a second
    `document/1`, so the old receipt's link would have opened the new file.

    SQLite adds AUTOINCREMENT only by rebuilding the table. The table's own
    CREATE statement is reused (it carries every column added since V1), its
    indexes are made again, and every id is kept. Safe here because
    migrations run with foreign keys off (`connect`): dropping the old table
    cascades nothing, and the references in extractions and item_documents
    name `documents`, which the new table becomes. The sequence starts above
    the highest document id the feed has named: a removed top document is
    still in the feed."""
    _autoincrement(con, "documents", "document")


def _autoincrement(con: sqlite3.Connection, table: str, kind: str) -> None:
    """Rebuild `table` with AUTOINCREMENT, ids kept, the sequence above the
    highest `hm://hmtrip/<kind>/<id>` the feed has named. See V20 for why
    this is safe inside `migrate`."""
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                      (table,)).fetchone()[0]
    if "AUTOINCREMENT" in sql.upper():
        return
    new = re.sub(r"(\bid\s+INTEGER\s+PRIMARY\s+KEY)", r"\1 AUTOINCREMENT", sql, count=1, flags=re.I)
    new = re.sub(rf"^CREATE TABLE( IF NOT EXISTS)?\s+\"?{table}\"?", f"CREATE TABLE {table}_new", new, count=1)
    indexes = [r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
                                         "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    cols = ", ".join(r[1] for r in con.execute(f"PRAGMA table_info({table})"))
    con.execute(new)
    con.execute(f"INSERT INTO {table}_new({cols}) SELECT {cols} FROM {table}")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
    for ix in indexes:
        con.execute(ix)
    from . import mount
    prefix = f"hm://{mount.NAME}/{kind}/"
    top = max(con.execute(f"SELECT coalesce(max(id), 0) FROM {table}").fetchone()[0],
              con.execute("SELECT coalesce(max(CAST(substr(uri, ?) AS INTEGER)), 0) FROM feed_events "
                          "WHERE uri LIKE ?", (len(prefix) + 1, prefix + "%")).fetchone()[0])
    con.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
    con.execute("INSERT INTO sqlite_sequence(name, seq) VALUES(?, ?)", (table, top))


V20 = [_v20_documents_autoincrement]


def _v21_trips_autoincrement(con: sqlite3.Connection) -> None:
    """A trip id is never reused (2.12.0). Trips became deletable in the same
    release, and a trip id is a uri too, `hm://hmtrip/trip/<id>`, and the name
    of its photo folder: a plain rowid would give a deleted newest trip's id,
    and its receipts, to the next trip created."""
    _autoincrement(con, "trips", "trip")


V21 = [_v21_trips_autoincrement]

# hmtrip#127 step 3a, contract 1.29 §16 (app/sync.py): the carried copy. One
# row per (person, item), the item as it was last rendered for that person and
# the revision it took; a tombstone keeps its row with `deleted`. `sync_ops` is
# the outbox's memory: a repeated operation is answered from it, not run again.
# The counter and the floor are `meta` keys sync_rev and sync_floor.
V22 = [
    """CREATE TABLE IF NOT EXISTS sync_items (
        user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        uri      TEXT NOT NULL,
        rev      INTEGER NOT NULL,
        digest   TEXT,
        body     TEXT,
        deleted  INTEGER NOT NULL DEFAULT 0,
        reason   TEXT,
        at       INTEGER NOT NULL,
        PRIMARY KEY (user_id, uri)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sync_items_rev ON sync_items(user_id, rev, uri)",
    """CREATE TABLE IF NOT EXISTS sync_ops (
        user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        op_id        TEXT NOT NULL,
        request_sha  TEXT NOT NULL,
        status       INTEGER NOT NULL,
        headers      TEXT NOT NULL,
        body         BLOB NOT NULL,
        at           INTEGER NOT NULL,
        PRIMARY KEY (user_id, op_id)
    )""",
]

# Contract 1.33 §16 "Staged files" (app/stage.py): a file a phone put under its
# own UUID before an action names it. Per person; `attached` is the uri of the
# document it went into, null while it waits; `expires` epoch seconds.
V23 = [
    """CREATE TABLE IF NOT EXISTS stages (
        user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        id        TEXT NOT NULL,
        sha256    TEXT NOT NULL,
        bytes     INTEGER NOT NULL,
        mime      TEXT NOT NULL,
        name      TEXT NOT NULL,
        path      TEXT,
        expires   INTEGER NOT NULL,
        attached  TEXT,
        at        INTEGER NOT NULL,
        PRIMARY KEY (user_id, id)
    )""",
]

# hmtrip#128: travel deals from feeds (app/deals.py). One row per feed item,
# labelled once; what a PERSON did with it is `deal_states`, so one person's
# dismissal does not empty another's page. School holidays per state, cached.
V24 = [
    """CREATE TABLE IF NOT EXISTS deals (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        guid        TEXT NOT NULL UNIQUE,
        source      TEXT NOT NULL,
        title       TEXT NOT NULL,
        body        TEXT NOT NULL DEFAULT '',
        link        TEXT NOT NULL DEFAULT '',
        published   TEXT NOT NULL,
        labels      TEXT,
        origins     TEXT NOT NULL DEFAULT '[]',
        country     TEXT,
        start       TEXT,
        end         TEXT,
        price       REAL,
        labelled_by TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_deals_published ON deals(published)",
    """CREATE TABLE IF NOT EXISTS deal_states (
        user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        deal_id  INTEGER NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
        state    TEXT NOT NULL CHECK (state IN ('dismissed','added')),
        trip_id  INTEGER REFERENCES trips(id) ON DELETE SET NULL,
        at       INTEGER NOT NULL,
        PRIMARY KEY (user_id, deal_id)
    )""",
    """CREATE TABLE IF NOT EXISTS holidays (
        region   TEXT NOT NULL,
        start    TEXT NOT NULL,
        end      TEXT NOT NULL,
        name     TEXT NOT NULL,
        fetched  INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_holidays_region ON holidays(region)",
]

# hmtrip#128 follow-up: the Deals page's last filters and search, per person
# (JSON, app/deals.py `saved_filters`), so every device opens on the same view.
V25 = [
    "ALTER TABLE users ADD COLUMN deal_filters TEXT",
]

# hmtrip#182 part 2 (contract 1.65): HMC decides who may open hmtrip and at which
# level, so every credential and the governed-mode bookkeeping go. Pending and
# dismissed rows were raised for names on tickets; a name now links only to HMC's
# people, so they go too, their seats kept as plain names.
# Generic over every foreign key to `users`, because the constraint is not enforced
# while migrating and a deleted row would leave a dangling reference.
_V26_DROP_COLUMNS = ("password_hash", "totp_secret", "totp_confirmed", "passkeys_off",
                     "token_epoch", "seen_on", "suspended", "gov_disabled", "gov_created",
                     "status", "disabled")


def _v26_accounts_from_hmc(con: sqlite3.Connection) -> None:
    cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
    if "status" in cols:
        gone = [r[0] for r in con.execute(
            "SELECT id FROM users WHERE status IN ('pending','dismissed')")]
        for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for fk in con.execute(f'PRAGMA foreign_key_list("{table}")').fetchall():
                if fk["table"] != "users" or not gone:
                    continue
                marks = ",".join("?" * len(gone))
                if fk["on_delete"] == "CASCADE":
                    con.execute(f'DELETE FROM "{table}" WHERE "{fk["from"]}" IN ({marks})', gone)
                else:
                    con.execute(f'UPDATE "{table}" SET "{fk["from"]}"=NULL '
                                f'WHERE "{fk["from"]}" IN ({marks})', gone)
        con.executemany("DELETE FROM users WHERE id=?", [(i,) for i in gone])
    for table in ("passkeys", "login_attempts", "ip_bans", "settings"):
        con.execute(f"DROP TABLE IF EXISTS {table}")
    for col in _V26_DROP_COLUMNS:
        if col in cols:
            con.execute(f"ALTER TABLE users DROP COLUMN {col}")


V26 = [_v26_accounts_from_hmc]


# Travellers as household-level people (contract 2.8 `people`, app/travellers.py). `persons`
# stays one row per human per trip; `persons.traveller_id` says which traveller it is. The
# backfill makes one traveller per folded name across trips, so a human who is on three trips
# is proposed to HMC once. They start `proposed`: HMC binds them to the household only on the
# operator's button, or at once when a household display name folds to the same key.
def _v27_backfill_travellers(con: sqlite3.Connection) -> None:
    import time
    from . import people
    groups: dict[str, list[str]] = {}
    for r in con.execute("SELECT name FROM persons WHERE traveller_id IS NULL ORDER BY id"):
        key = people.key_of(r["name"])
        if key:
            groups.setdefault(key, []).append(r["name"])
    for key, names in groups.items():
        # The fullest spelling wins as the local name: the same rule `find_or_create` applies.
        name = max(names, key=len)
        tid = con.execute(
            "INSERT INTO traveller(name, key, handle, state, created) "
            "VALUES(?,?,NULL,'proposed',?) RETURNING id", (name, key, int(time.time()))).fetchone()[0]
        con.execute("INSERT INTO traveller_key(key, traveller_id) VALUES(?,?)", (key, tid))
    for r in con.execute("SELECT id, name FROM persons WHERE traveller_id IS NULL").fetchall():
        key = people.key_of(r["name"])
        found = con.execute("SELECT traveller_id FROM traveller_key WHERE key=?", (key,)).fetchone()
        if found:
            con.execute("UPDATE persons SET traveller_id=? WHERE id=?", (found[0], r["id"]))


V27 = [
    """CREATE TABLE IF NOT EXISTS traveller (
        id      INTEGER PRIMARY KEY,
        name    TEXT NOT NULL UNIQUE,
        key     TEXT NOT NULL UNIQUE,
        handle  TEXT UNIQUE,
        state   TEXT NOT NULL CHECK (state IN ('proposed','bound','ignored')),
        created INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS traveller_key (
        key          TEXT PRIMARY KEY,
        traveller_id INTEGER NOT NULL REFERENCES traveller(id) ON DELETE CASCADE
    )""",
    "ALTER TABLE persons ADD COLUMN traveller_id INTEGER REFERENCES traveller(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS idx_persons_traveller ON persons(traveller_id)",
    _v27_backfill_travellers,
]

# Plugins are the app's own (hmkit contract 2.12, blocks/plugins.md): the Google Places key and
# the deal feeds are set up by the admin in the app's menu, under Plugins, and kept here, not as
# HMC settings. `plugin` holds a value (the key sealed with HMTRIP_SECRET); `plugin_feed` is the list of feeds, a row each
# so the menu can edit and remove one. AUTOINCREMENT because the id is the menu's handle.
V28 = [
    """CREATE TABLE IF NOT EXISTS plugin (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        at    INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS plugin_feed (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        url      TEXT NOT NULL UNIQUE,
        added_at INTEGER NOT NULL
    )""",
]

# The photo files a phone may keep, hashed before a walk names them (app/photocopy.py).
V29 = [
    """CREATE TABLE IF NOT EXISTS photo_files (
        trip_id  INTEGER NOT NULL,
        asset_id TEXT NOT NULL,
        size     TEXT NOT NULL,
        path     TEXT NOT NULL,
        mime     TEXT NOT NULL,
        sha256   TEXT NOT NULL,
        bytes    INTEGER NOT NULL,
        PRIMARY KEY (trip_id, asset_id, size),
        FOREIGN KEY (trip_id, asset_id) REFERENCES album_assets(trip_id, asset_id) ON DELETE CASCADE
    )""",
]

# Where a looked-up place is and whether one eats there, for the trip widget's map (app/widgets.py).
# The old rows hold neither, so their age is set back and the next lookup run fills them.
V30 = [
    "ALTER TABLE place_info ADD COLUMN lat REAL",
    "ALTER TABLE place_info ADD COLUMN lng REAL",
    "ALTER TABLE place_info ADD COLUMN eat INTEGER NOT NULL DEFAULT 0",
    "UPDATE place_info SET fetched_at='2000-01-01T00:00:00'",
]

# A place found by its name alone may be another one (app/gplaces.py `same_place`). What was
# stored before that check is asked for again at the next run.
V31 = ["UPDATE place_info SET fetched_at='2000-01-01T00:00:00'"]

MIGRATIONS: list[tuple[int, list]] = [
    (1, [V1]),
    (2, [V2, *V2_REFS]),
    (3, V3),
    (4, V4),
    (5, V5),
    (6, V6),
    (7, V7),
    (8, V8),
    (9, V9),
    (10, V10),
    (11, V11),
    (12, V12),
    (13, V13),
    (14, V14),
    (15, V15),
    (16, V16),
    (17, V17),
    (18, V18),
    (19, V19),
    (20, V20),
    (21, V21),
    (22, V22),
    (23, V23),
    (24, V24),
    (25, V25),
    (26, V26),
    (27, V27),
    (28, V28),
    (29, V29),
    (30, V30),
    (31, V31),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]


def _version(con: sqlite3.Connection) -> int:
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else 0


def migrate(con: sqlite3.Connection) -> int:
    """Apply outstanding migrations. Idempotent, and safe to call every start."""
    current = _version(con)
    if current < SCHEMA_VERSION:
        moves.remove(con)       # a trigger that names a column refuses its removal
        con.commit()
    for version, scripts in MIGRATIONS:
        if version <= current:
            continue
        for script in scripts:
            if callable(script):
                script(con)
                continue
            try:
                con.executescript(script) if ";" in script.strip()[:-1] else con.execute(script)
            except sqlite3.OperationalError as e:
                # Re-running an ALTER on an existing column is not a failure; a
                # migration that has half-applied should still converge.
                if "duplicate column name" not in str(e):
                    raise
        con.execute("INSERT INTO meta(key,value) VALUES('schema_version',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(version),))
        con.commit()
        current = version
    return current


_migration_lock = threading.Lock()


def _snapshot_if_pending(con: sqlite3.Connection, path: Path) -> None:
    """The snapshot before a pending migration (hmkit contract/spec.md §8,
    blocks/backup.md): the rollback for one upgrade, outside the retention
    count. Only for a database that already holds a schema: a fresh one has
    nothing to roll back to. Under a lock, and re-checked inside it, because
    the first requests after a start connect at once and one snapshot is
    enough."""
    if not 0 < _version(con) < SCHEMA_VERSION:
        return
    with _migration_lock:
        if 0 < _version(con) < SCHEMA_VERSION:
            from . import snapshots
            snapshots.before_migration(str(path))


_MIGRATE_LOCK = threading.Lock()


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    # One thread migrates at a time: the ingest worker and the bootstrap both connect while
    # the module is imported, and on a fresh database the second ran V20's table rebuild into
    # the first one's half-made `documents_new` (CI, 2026-11-17: the mounted server never
    # came up, about one start in eight).
    # The switch to WAL is inside the lock too: SQLite answers "database is locked" to it at
    # once, without waiting, while another connection writes.
    with _MIGRATE_LOCK:
        con.execute("PRAGMA journal_mode = WAL")
        # Enforced AFTER migrations run: adding a table that references `users`
        # before `users` exists is legal in SQLite only with the check deferred.
        con.execute("PRAGMA foreign_keys = OFF")
        _snapshot_if_pending(con, path)
        migrate(con)
        moves.install(con, SCHEMA_VERSION)
    con.execute("PRAGMA foreign_keys = ON")
    return con
