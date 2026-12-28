"""The trip's gallery — local files by default, an Immich album if you have one.

**Local is the default and Immich is opt-in.** hmtrip must work on its own: a
household with no photo server should still be able to put the pictures from a
trip next to the trip, and an integration that is the *only* way to have a
gallery is a dependency dressed up as a feature. So a trip's album is one of:

* **`local`** — files in hmtrip's own storage, under the trip. Always
  available, backed up by the same restic schedule as everything else here,
  deletable (they are ours), thumbnails made with `djpeg`/`cjpeg`, and the day
  and place read out of the file's own EXIF.
* **`immich`** — a linked Immich album. Immich already stores, dedupes,
  transcodes and geocodes 86k assets on this box; where it exists it is the
  better home, and the household that runs it should not have two copies.

Everything downstream of that choice is identical: the same `album_assets`
rows, the same day grouping, the same authorisation rule, the same absence
from the kit and the offline copy. Only where the bytes come from differs.

This module owns the *model* — which album a trip points at, whose key opens
it, which assets are allowed through the proxy — so no route has to remember
the rules. hmtree's worst bug was an invariant that lived in the routes and was
missing from two of them; this one lives here.

Shape of the thing:

* A trip has **at most one album**, and it belongs to the account that linked
  it (normally whoever created the trip). Everyone on the trip sees the
  gallery; only the owner's key ever talks to Immich.
* `album_assets` mirrors the album's contents and is refreshed on demand. It is
  the **authorisation list** for the proxy, and only incidentally a cache of
  the EXIF the gallery groups by.
* Nothing here writes image bytes to hmtrip's disk. The photos live in Immich;
  hmtrip holds ids.
"""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from . import immich

# Local originals live beside the documents, so one restic schedule covers both
# and `/data/hmtrip` remains the single thing to back up.
PHOTOS_DIR = Path(os.environ.get(
    "HMTRIP_PHOTOS", str(Path(os.environ.get("HMTRIP_STORAGE", "storage")) / "photos")))

LOCAL, IMMICH = "local", "immich"


@dataclass(frozen=True)
class Album:
    trip_id: int
    owner_id: int
    album_id: str
    album_name: str
    synced_at: str | None
    kind: str = IMMICH

    @property
    def is_local(self) -> bool:
        return self.kind == LOCAL


def _secret() -> str:
    # The same secret that signs session cookies. One secret, one place to
    # rotate; losing it means re-pasting keys, not losing photos.
    return os.environ.get("HMTRIP_SECRET", "")


# --- per-account credentials ---------------------------------------------

def set_key(con: sqlite3.Connection, user_id: int, key: str,
            url: str = "") -> str:
    """Validate a key against Immich, then store it sealed. Returns the account.

    Validating first is the point: a key that is typed wrong, revoked or scoped
    without `user.read` fails here, with Immich's own words, instead of at the
    moment somebody opens a gallery on a train.
    """
    if url.strip():
        set_base(con, user_id, url)
    account = immich.Immich(key, base_for(con, user_id)).whoami()
    con.execute("UPDATE users SET immich_key=?, immich_account=? WHERE id=?",
                (immich.seal(key, _secret()), account, user_id))
    con.commit()
    return account


def clear_key(con: sqlite3.Connection, user_id: int) -> None:
    con.execute("UPDATE users SET immich_key=NULL, immich_account=NULL WHERE id=?",
                (user_id,))
    con.commit()


def base_for(con: sqlite3.Connection, user_id: int) -> str:
    """The Immich address this account uses.

    Configurable per account, because "the Immich instance" is not a property
    of hmtrip: the value in the ConfigMap is a default, not a law, and someone
    running their own server should not need a redeploy to point at it.
    """
    row = con.execute("SELECT immich_url FROM users WHERE id=?", (user_id,)).fetchone()
    return ((row["immich_url"] if row and "immich_url" in row.keys() else "")
            or immich.BASE).rstrip("/")


def set_base(con: sqlite3.Connection, user_id: int, url: str) -> None:
    con.execute("UPDATE users SET immich_url=? WHERE id=?",
                (url.strip().rstrip("/") or None, user_id))
    con.commit()


def web_base(con: sqlite3.Connection, album: "Album") -> str:
    """Where a person opens this album in Immich's own UI.

    Derived from the account's configured API address unless a separate web
    address is set, because the two are the same host in every deployment
    except this one — where the API is reached by IP and the UI by name.
    """
    api = base_for(con, album.owner_id)
    return (immich.WEB or api) if api == immich.BASE else api


def client_for(con: sqlite3.Connection, user_id: int) -> immich.Immich | None:
    row = con.execute("SELECT immich_key FROM users WHERE id=?", (user_id,)).fetchone()
    if not row or not row["immich_key"]:
        return None
    key = immich.unseal(row["immich_key"], _secret())
    return immich.Immich(key, base_for(con, user_id)) if key else None


def account_name(con: sqlite3.Connection, user_id: int) -> str | None:
    row = con.execute("SELECT immich_account FROM users WHERE id=?",
                      (user_id,)).fetchone()
    return row["immich_account"] if row else None


# --- the trip's album -----------------------------------------------------

def album_of(con: sqlite3.Connection, trip_id: int) -> Album | None:
    row = con.execute("SELECT * FROM trip_albums WHERE trip_id=?", (trip_id,)).fetchone()
    if row is None:
        return None
    return Album(row["trip_id"], row["owner_id"], row["album_id"],
                 row["album_name"] or "", row["synced_at"],
                 row["kind"] if "kind" in row.keys() else IMMICH)


def link(con: sqlite3.Connection, trip_id: int, owner_id: int,
         album_id: str, album_name: str, kind: str = IMMICH) -> Album:
    con.execute(
        "INSERT INTO trip_albums(trip_id, owner_id, album_id, album_name, kind) "
        "VALUES(?,?,?,?,?) ON CONFLICT(trip_id) DO UPDATE SET "
        "owner_id=excluded.owner_id, album_id=excluded.album_id, "
        "album_name=excluded.album_name, kind=excluded.kind, "
        "linked_at=datetime('now')",
        (trip_id, owner_id, album_id, album_name, kind))
    con.commit()
    return album_of(con, trip_id)


def start_local(con: sqlite3.Connection, trip_id: int, owner_id: int,
                name: str) -> Album:
    """Begin a gallery held by hmtrip itself. Nothing to connect, nothing to
    validate — which is the entire point of it being the default."""
    return link(con, trip_id, owner_id, LOCAL, name, kind=LOCAL)


def unlink(con: sqlite3.Connection, trip_id: int) -> None:
    """Forget an Immich album. **Nothing is deleted from Immich** — hmtrip has
    no delete permission and must never be the thing that loses a photo.

    Refuses a local gallery outright: there "forget the album" would mean
    orphaning files nobody can reach, which is deletion with extra steps.
    Delete local photos one at a time, deliberately.
    """
    album = album_of(con, trip_id)
    if album is not None and album.is_local:
        raise immich.ImmichError(
            "This gallery is stored in hmtrip. Delete the photos you want gone; "
            "unlinking would leave files nobody can see.")
    con.execute("DELETE FROM album_assets WHERE trip_id=?", (trip_id,))
    con.execute("DELETE FROM trip_albums WHERE trip_id=?", (trip_id,))
    con.commit()


def create_for_trip(con: sqlite3.Connection, trip_id: int, owner_id: int,
                    name: str) -> Album:
    client = client_for(con, owner_id)
    if client is None:
        raise immich.ImmichError("No Immich key on this account.")
    made = client.create_album(name)
    album = link(con, trip_id, owner_id, made["id"], made["name"])
    sync(con, trip_id)
    return album


# --- mirroring the album --------------------------------------------------

def sync(con: sqlite3.Connection, trip_id: int) -> int:
    """Re-read the album from Immich. Returns the number of assets known after.

    Assets that left the album are dropped from `album_assets` — which also
    revokes them from the proxy, because membership *is* the authorisation.
    Photos removed from an album in Immich must stop being reachable through a
    trip page, and they do, on the next sync.
    """
    album = album_of(con, trip_id)
    if album is None:
        return 0
    if album.is_local:
        # The database IS the album. There is no remote to reconcile with, and
        # a "refresh" that could drop rows would be a way to lose photos.
        return count(con, trip_id)
    client = client_for(con, album.owner_id)
    if client is None:
        raise immich.ImmichError("The account that linked this album has no key.")
    name, assets = client.album(album.album_id)
    keep = {a.id for a in assets}
    for a in assets:
        con.execute(
            "INSERT INTO album_assets(trip_id, asset_id, kind, filename, taken_at,"
            " lat, lon, width, height) VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(trip_id, asset_id) DO UPDATE SET kind=excluded.kind, "
            "filename=excluded.filename, taken_at=excluded.taken_at, "
            "lat=excluded.lat, lon=excluded.lon, width=excluded.width, "
            "height=excluded.height",
            (trip_id, a.id, a.kind, a.filename,
             a.taken_at.isoformat() if a.taken_at else None,
             a.lat, a.lon, a.width, a.height))
    stale = [r["asset_id"] for r in
             con.execute("SELECT asset_id FROM album_assets WHERE trip_id=?", (trip_id,))
             if r["asset_id"] not in keep]
    for asset_id in stale:
        con.execute("DELETE FROM album_assets WHERE trip_id=? AND asset_id=?",
                    (trip_id, asset_id))
    con.execute("UPDATE trip_albums SET album_name=?, synced_at=datetime('now') "
                "WHERE trip_id=?", (name or album.album_name, trip_id))
    con.commit()
    return len(keep)


def assets(con: sqlite3.Connection, trip_id: int) -> list[sqlite3.Row]:
    """Newest first within a day, days in trip order (oldest first)."""
    return con.execute(
        "SELECT * FROM album_assets WHERE trip_id=? "
        "ORDER BY taken_at IS NULL, taken_at, asset_id", (trip_id,)).fetchall()


def by_day(con: sqlite3.Connection, trip_id: int) -> list[tuple[date | None, list]]:
    """Group the gallery by the day the photo was taken.

    The day is what makes this a travel gallery rather than a folder: a photo
    sits next to the record from the same afternoon. Assets with no timestamp
    are not guessed at — they go in a final undated group, which is honest and
    also visibly odd enough that somebody fixes the metadata.
    """
    groups: dict[date | None, list] = {}
    for row in assets(con, trip_id):
        when = row["taken_at"]
        day = None
        if when:
            try:
                day = datetime.fromisoformat(when).date()
            except ValueError:
                day = None
        groups.setdefault(day, []).append(row)
    dated = sorted((d for d in groups if d is not None))
    out: list[tuple[date | None, list]] = [(d, groups[d]) for d in dated]
    if None in groups:
        out.append((None, groups[None]))
    return out


def may_serve(con: sqlite3.Connection, trip_id: int, asset_id: str) -> bool:
    """The whole authorisation rule for the proxy, in one place.

    A row in `album_assets` means: this asset is in the album this trip points
    at, as of the last sync. No row, no bytes — regardless of what the owner's
    key could technically fetch.
    """
    return con.execute(
        "SELECT 1 FROM album_assets WHERE trip_id=? AND asset_id=?",
        (trip_id, asset_id)).fetchone() is not None


def add_upload(con: sqlite3.Connection, trip_id: int, filename: str,
               data: bytes, taken_at: datetime | None = None) -> tuple[str, bool]:
    """Put one file in Immich and in this trip's album. Returns (id, duplicate).

    The upload goes in under the **album owner's** key, not the uploader's:
    the album belongs to one Immich account, and an asset owned by somebody
    else cannot be added to it.
    """
    album = album_of(con, trip_id)
    if album is None:
        raise immich.ImmichError("This trip has no photo album yet.")
    if album.is_local:
        return _store_local(con, trip_id, filename, data, taken_at)
    client = client_for(con, album.owner_id)
    if client is None:
        raise immich.ImmichError("The account that linked this album has no key.")
    asset_id, duplicate = client.upload(filename, data, taken_at)
    client.add_to_album(album.album_id, [asset_id])
    sync(con, trip_id)
    return asset_id, duplicate


def count(con: sqlite3.Connection, trip_id: int) -> int:
    return con.execute("SELECT count(*) c FROM album_assets WHERE trip_id=?",
                       (trip_id,)).fetchone()["c"]


# --- the local store ------------------------------------------------------
#
# One file per photo, content-addressed, under the trip. Content addressing is
# what makes sending the same picture twice a no-op — the phone and the laptop
# both send it, and the family should see one copy — and it is the same trick
# the document store already uses.

def _store_local(con: sqlite3.Connection, trip_id: int, filename: str,
                 data: bytes, taken_at: datetime | None) -> tuple[str, bool]:
    import hashlib
    from . import exif

    digest = hashlib.sha256(data).hexdigest()[:32]
    suffix = Path(filename).suffix.lower()[:8] or ".jpg"
    folder = PHOTOS_DIR / str(trip_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}{suffix}"

    existing = con.execute("SELECT asset_id FROM album_assets WHERE trip_id=? "
                           "AND asset_id=?", (trip_id, digest)).fetchone()
    if existing:
        return digest, True
    if not path.exists():
        path.write_bytes(data)

    meta = exif.read(data)
    when = meta["taken_at"] or taken_at
    kind = "VIDEO" if suffix in (".mov", ".mp4", ".m4v", ".avi") else "IMAGE"
    con.execute(
        "INSERT INTO album_assets(trip_id, asset_id, kind, filename, taken_at,"
        " lat, lon, width, height, stored_path, bytes, added_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,datetime('now'))",
        (trip_id, digest, kind, filename, when.isoformat() if when else None,
         meta["lat"], meta["lon"], meta["width"], meta["height"],
         str(path), len(data)))
    con.commit()
    return digest, False


def local_file(con: sqlite3.Connection, trip_id: int, asset_id: str,
               size: str = "thumbnail") -> tuple[Path, str] | None:
    """The file to serve for a local asset, making the small copy on demand.

    Thumbnails are cached beside the originals and regenerated if they are
    missing, so clearing the cache directory is always safe.
    """
    from . import thumbs
    row = con.execute("SELECT * FROM album_assets WHERE trip_id=? AND asset_id=?",
                      (trip_id, asset_id)).fetchone()
    if row is None or not row["stored_path"]:
        return None
    original = Path(row["stored_path"])
    if not original.exists():
        return None
    if size in ("original", "video") or not thumbs.can_render(original.name):
        # Anything we cannot shrink is served as itself rather than not at all.
        import mimetypes
        return original, (mimetypes.guess_type(original.name)[0]
                          or "application/octet-stream")
    cache = (original.parent / ".cache"
             / f"{asset_id}-{size}-v{thumbs.VERSION}.jpg")
    if not cache.exists():
        if thumbs.make(original, cache, size) is None:
            import mimetypes
            return original, (mimetypes.guess_type(original.name)[0]
                              or "application/octet-stream")
    return cache, "image/jpeg"


def delete_local(con: sqlite3.Connection, trip_id: int, asset_id: str) -> bool:
    """Remove one local photo, its cached copies and its row.

    Only local photos: an Immich asset is not ours to delete, and the key is
    deliberately scoped so that hmtrip could not do it even by mistake.
    """
    album = album_of(con, trip_id)
    if album is None or not album.is_local:
        return False
    row = con.execute("SELECT stored_path FROM album_assets WHERE trip_id=? "
                      "AND asset_id=?", (trip_id, asset_id)).fetchone()
    if row is None:
        return False
    if row["stored_path"]:
        path = Path(row["stored_path"])
        for victim in (path, *path.parent.glob(f".cache/{asset_id}-*.jpg")):
            try:
                victim.unlink()
            except OSError:
                pass
    con.execute("DELETE FROM album_assets WHERE trip_id=? AND asset_id=?",
                (trip_id, asset_id))
    con.commit()
    return True


def local_bytes(con: sqlite3.Connection, trip_id: int) -> int:
    row = con.execute("SELECT coalesce(sum(bytes),0) b FROM album_assets "
                      "WHERE trip_id=?", (trip_id,)).fetchone()
    return int(row["b"] or 0)


def already_here(con: sqlite3.Connection, trip_id: int,
                 files: list[dict]) -> list[int]:
    """Indexes of the files this trip already has, so they are never re-sent.

    **Whoever uploaded them.** A trip has one gallery, so "already there" is a
    property of the album and not of the person asking — the second traveller
    to send the same photograph from the same dinner should see it skipped, not
    uploaded again beside the first copy.

    Local: a local asset is named by the digest of its bytes, so one index
    lookup answers it.

    Immich: `bulk-upload-check` answers for the whole account rather than for
    this album, which cannot simply be treated as "skip" — an asset the account
    has but the album does not would then never arrive. So a duplicate is
    **added to the album by id**, costing no upload, and only then reported as
    known.
    """
    album = album_of(con, trip_id)
    if album is None or not files:
        return []
    if album.is_local:
        digests = {str(f.get("sha256") or "")[:32]: i for i, f in enumerate(files)}
        digests.pop("", None)
        if not digests:
            return []
        marks = ",".join("?" * len(digests))
        rows = con.execute(
            f"SELECT asset_id FROM album_assets WHERE trip_id=? "
            f"AND asset_id IN ({marks})", (trip_id, *digests)).fetchall()
        return sorted(digests[r["asset_id"]] for r in rows)

    client = client_for(con, album.owner_id)
    if client is None:
        return []
    wanted = {str(f.get("sha1") or ""): i for i, f in enumerate(files)}
    wanted.pop("", None)
    if not wanted:
        return []
    try:
        found = client.bulk_check(list(wanted))
        if found:
            # Join them to the album rather than dropping them: the point of the
            # check is to skip the bytes, not to skip the photograph.
            client.add_to_album(album.album_id, list(found.values()))
            sync(con, trip_id)
    except immich.ImmichError:
        # A check that fails must not block an upload — the worst case without
        # it is that Immich dedupes on its own side, which it does anyway.
        return []
    return sorted(wanted[c] for c in found)
