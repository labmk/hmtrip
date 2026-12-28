"""The photo files a phone may keep (hmkit contract/spec.md §16 Storage classes; docs/architecture.md,
"The carried copy and the outbox").

A Resource names its file's sha256 and size before anyone fetches it, so a photo's file is listed only
once this server holds it: a rendered copy or an original of a local gallery, a kept thumbnail and
preview of an Immich one (whose own copies may be drawn again at any time, with other bytes). `fill`
makes and hashes what is missing and writes it to `photo_files`; the walk only reads that table, so it
never waits for a renderer or for Immich. A file that appears moves its photo's revision.

An Immich original or video stays a network read: its bytes are Immich's to keep.
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import immich, photos, thumbs

# Copies of what Immich holds: a cache, so outside the documents volume that is backed up.
CACHE = Path(os.environ.get("HMTRIP_PHOTO_CACHE", "/data/photos"))

# 2.25 §16: what a person budgets on the phone. A size is the class it falls into.
OFFLINE = [
    {"id": "thumbnails", "label": {"en": "Photo thumbnails", "ru": "Миниатюры фото"},
     "default": {"days": None, "bytes": 200 * 10**6}, "mode_default": "carry"},
    {"id": "pictures", "label": {"en": "Photos, screen size", "ru": "Фото для экрана"},
     "default": {"days": None, "bytes": 10**9}, "mode_default": "cache"},
    {"id": "originals", "label": {"en": "Photo originals and videos", "ru": "Оригиналы фото и видео"},
     "default": {"days": None, "bytes": 2 * 10**9}, "mode_default": "cache"},
]
CLASS = {"thumbnail": "thumbnails", "preview": "pictures", "original": "originals", "video": "originals"}

# An album changes in Immich, not here; a walk's `fill` reads it again when the last read is older.
ALBUM_AGE = 3600
RETRY = 600          # seconds an Immich that failed is left alone
_failed: dict[int, float] = {}


def at(taken: str | None) -> str | None:
    """A Resource's `at`: when it was taken. EXIF has no zone, so a bare time is read as UTC."""
    try:
        t = datetime.fromisoformat((taken or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def resources(con: sqlite3.Connection, tid: int, rows) -> dict[str, list[dict]]:
    """asset id -> its Resources, for the album rows given. None while the album cannot be read
    (its owner took the key away): the proxy answers 503 for the same files."""
    album = photos.album_of(con, tid)
    if album is None or not (album.is_local or photos.client_for(con, album.owner_id)):
        return {}
    taken = {a["asset_id"]: at(a["taken_at"]) for a in rows}
    out: dict[str, list[dict]] = {}
    for f in con.execute("SELECT * FROM photo_files WHERE trip_id=? ORDER BY asset_id, size", (tid,)):
        # A restored database names copies this disk may lack; the next `fill` makes them.
        if f["asset_id"] in taken and Path(f["path"]).is_file():
            out.setdefault(f["asset_id"], []).append({
                "path": f"photo/{f['asset_id']}?trip={tid}&size={f['size']}", "sha256": f["sha256"],
                "bytes": f["bytes"], "mime": f["mime"], "optional": True,
                "class": CLASS[f["size"]], "at": taken[f["asset_id"]]})
    return out


def held(con: sqlite3.Connection, tid: int, asset_id: str, size: str) -> tuple[Path, str] | None:
    """The kept copy of an Immich file, so the bytes served are the bytes the walk named."""
    f = con.execute("SELECT path, mime FROM photo_files WHERE trip_id=? AND asset_id=? AND size=?",
                    (tid, asset_id, size)).fetchone()
    return (Path(f["path"]), f["mime"]) if f and Path(f["path"]).is_file() else None


# --- making and hashing them --------------------------------------------------
def _local(con: sqlite3.Connection, tid: int, a) -> dict[str, tuple[Path, str]]:
    """size -> (file, mime). What cannot be shrunk (HEIC) has no thumbnail, and its screen size is
    the original, as the proxy serves it. A video is one file, at the path its player asks."""
    if a["kind"] == "VIDEO":
        found = photos.local_file(con, tid, a["asset_id"], "video")
        return {"video": found} if found else {}
    out = {s: photos.local_file(con, tid, a["asset_id"], s) for s in ("thumbnail", "preview", "original")}
    if out["original"] is None:
        return {}
    if out["thumbnail"][0] == out["original"][0]:
        del out["thumbnail"]
    return out


def _remote(client, tid: int, a, size: str) -> tuple[Path, str]:
    data, mime, _ = client.media(a["asset_id"], size)
    mime = mime.partition(";")[0].strip()
    path = CACHE / str(tid) / f"{a['asset_id']}-{size}{mimetypes.guess_extension(mime) or ''}"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    part.replace(path)
    return path, mime


def _keep(con: sqlite3.Connection, tid: int, asset_id: str, size: str, path: Path, mime: str) -> None:
    with open(path, "rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    # The photo may have left the album while its file was made: no row, nothing kept.
    con.execute("INSERT OR REPLACE INTO photo_files(trip_id, asset_id, size, path, mime, sha256, bytes) "
                "SELECT trip_id, asset_id, ?, ?, ?, ?, ? FROM album_assets WHERE trip_id=? AND asset_id=?",
                (size, str(path), mime, sha, path.stat().st_size, tid, asset_id))
    con.commit()


def _stale(album: photos.Album) -> bool:
    try:
        read = datetime.fromisoformat(album.synced_at or "").replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return time.time() - read.timestamp() > ALBUM_AGE


def _fill_trip(con: sqlite3.Connection, tid: int) -> int:
    album = photos.album_of(con, tid)
    if album is None:
        return 0
    client = None if album.is_local else photos.client_for(con, album.owner_id)
    if not album.is_local:
        if client is None or time.time() - _failed.get(tid, 0) < RETRY:
            return 0
        if _stale(album):
            photos.sync(con, tid)
    have = {(f["asset_id"], f["size"]): f for f in
            con.execute("SELECT * FROM photo_files WHERE trip_id=?", (tid,))}

    def fresh(asset_id: str, size: str, path: Path | None = None) -> bool:
        f = have.get((asset_id, size))
        p = Path(f["path"]) if f else None
        return bool(p and (path is None or p == path) and p.is_file() and p.stat().st_size == f["bytes"])

    made = 0
    for a in photos.assets(con, tid):
        aid = a["asset_id"]
        if album.is_local:
            for size, (path, mime) in _local(con, tid, a).items():
                if not fresh(aid, size, path):
                    _keep(con, tid, aid, size, path, mime)
                    made += 1
            continue
        for size in ("thumbnail", "preview"):
            if not fresh(aid, size):
                try:
                    _keep(con, tid, aid, size, *_remote(client, tid, a, size))
                    made += 1
                except immich.ImmichError as e:
                    if getattr(e.__cause__, "code", None) != 404:   # one Immich has not drawn yet
                        raise
    return made


def _sweep(con: sqlite3.Connection) -> None:
    """Kept Immich files whose photo left the album, or whose trip is gone."""
    live = {r[0] for r in con.execute("SELECT path FROM photo_files")}
    for folder in (CACHE.iterdir() if CACHE.is_dir() else ()):
        files = list(folder.iterdir()) if folder.is_dir() else []
        gone = [f for f in files if str(f) not in live]
        if files and len(gone) == len(files) or not files and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        else:
            for f in gone:
                f.unlink(missing_ok=True)


_filling = threading.Lock()


def fill(con: sqlite3.Connection, log=print) -> int:
    """Bring every gallery's kept files up to date; how many were made. One failing album
    never costs the others theirs."""
    made = 0
    with _filling:
        for (tid,) in con.execute("SELECT trip_id FROM trip_albums ORDER BY trip_id DESC").fetchall():
            try:
                made += _fill_trip(con, tid)
            except Exception as e:                                  # noqa: BLE001
                _failed[tid] = time.time()
                con.rollback()
                log(f"[photos] files of trip {tid} not kept: {type(e).__name__}: {e}")
        _sweep(con)
    return made


def wake(connect) -> None:
    """`fill` on a thread of its own, one at a time. A walk, an upload and a linked album call this;
    a call while one runs is dropped, since the next walk calls again."""
    if os.environ.get("HMTRIP_MAINTENANCE", "1") == "0" or _filling.locked():
        return

    def run() -> None:
        try:
            con = connect()
            try:
                fill(con)
            finally:
                con.close()
        except Exception as e:                                      # noqa: BLE001
            print(f"[photos] files not kept: {type(e).__name__}: {e}")

    threading.Thread(target=run, name="photo-files", daemon=True).start()
