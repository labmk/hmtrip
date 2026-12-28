"""Take the trip archive out, and put it back somewhere else.

**Restic already answers "the disk died."** This answers *I want this somewhere
else*, *I want to try an upgrade*, and *I want to leave* — and the third is
what makes the other two trustworthy.

One `.tar.gz` a person downloads from Settings and hands to a deployment that
has nothing, openable with whatever their operating system already has. The
person holding it may be restoring precisely because the machine that made it
is gone, so it must need no tool of ours to read.

**MEDIA IS IN BY DEFAULT, and leaving it out is the deliberate act.** An
export without the documents is not a copy of the archive — it is a copy of
the *index* to an archive that no longer exists, and whoever needs it will not
find that out until the day they need it. `media=False` is still right for
moving a deployment to a box that already has its storage, or for testing an
upgrade: cases where somebody has decided, which is when a flag should be
typed.

**`VACUUM INTO`, never `cp`.** A copy that omits the `-wal` is a database
missing its most recent writes, and it opens perfectly happily — the damage is
invisible until somebody looks for something recent.

**Nothing derived.** Thumbnails, rendered PDF pages and the offline cache are
all rebuildable from the originals. hmtrip already versions its generated
copies (`thumbs.VERSION`), which is exactly the machinery that makes them safe
to drop.

Shared shape with hmedia's `app/portability.py` on purpose — same manifest
keys, same refusals, same reasons — so the rule lives in one place
(`hmkit blocks/portability.md`) and two apps cannot drift about what an export
is.
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Iterator

MANIFEST_NAME = "manifest.json"
DB_NAME = "database.sqlite"
MEDIA_PREFIX = "media/"

DERIVED = ("thumbnails", "rendered document pages", "the offline cache",
           "live departure lookups")


def db_path() -> str:
    return os.path.abspath(os.environ.get("HMTRIP_DB", "data/hmtrip.sqlite"))


def storage_dir() -> str:
    return os.path.abspath(os.environ.get("HMTRIP_STORAGE", "storage"))


def snapshot_db(into: str) -> None:
    src = db_path()
    if not os.path.exists(src):
        raise FileNotFoundError(f"no database at {src!r}")
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        con.execute("VACUUM INTO ?", (into,))
    finally:
        con.close()


def counts(db_file: str) -> dict:
    """Row counts, for the manifest and for the import to check against.

    An import that says "done" without saying what arrived is
    indistinguishable from one that silently dropped half of it.
    """
    out = {}
    con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        for (name,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"):
            try:
                out[name] = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            except sqlite3.Error:
                continue
    finally:
        con.close()
    return out


def manifest(db_file: str, media: bool, version: str, trigger: str | None = None) -> dict:
    man = {
        "app": "hmtrip",
        "version": version,
        "taken_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "media": media,
        "counts": counts(db_file),
        "excludes": list(DERIVED) + ([] if media else ["the document files themselves"]),
    }
    # Who asked, for an `admin.backup` snapshot (hmkit contract/spec.md §8,
    # app/snapshots.py). A download from Settings has no trigger.
    if trigger:
        man["trigger"] = trigger
    return man


def media_files() -> Iterator[tuple]:
    """Every stored original. Walked, not listed: the store has subdirectories
    and `os.listdir` on it returns directories rather than files."""
    root = storage_dir()
    if not os.path.isdir(root):
        return
    for dirpath, dirs, files in os.walk(root):
        if dirpath == root and ".tmp" in dirs:
            dirs.remove(".tmp")   # temporary files, the export's own among them (web._temp_on_disk)
        for name in files:
            full = os.path.join(dirpath, name)
            yield full, MEDIA_PREFIX + os.path.relpath(full, root)


def build(dest: str, media: bool = True, version: str = "0",
          trigger: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = os.path.join(tmp, DB_NAME)
        snapshot_db(db_copy)
        man = manifest(db_copy, media, version, trigger)
        # `w|gz` is a STREAM: a large export must never exist twice on the disk
        # it is being taken off.
        with tarfile.open(dest, "w|gz") as tar:
            blob = json.dumps(man, indent=2).encode()
            info = tarfile.TarInfo(MANIFEST_NAME)
            info.size = len(blob)
            tar.addfile(info, io.BytesIO(blob))
            tar.add(db_copy, arcname=DB_NAME)
            if media:
                for full, arcname in media_files():
                    try:
                        tar.add(full, arcname=arcname)
                    except OSError:
                        # A file that vanished under us is skipped, never
                        # fatal: an export that dies at 90% because of one
                        # deleted document is one nobody ever completes.
                        continue
    return man


class Refused(Exception):
    """An import that must not proceed, with the reason in words."""


def _tuple(v: str) -> tuple:
    try:
        return tuple(int(p) for p in v.strip().split("."))
    except ValueError:
        return ()


def check(man: dict, our_version: str, existing_rows: int,
          confirmed: bool = False) -> None:
    """Refuse an import that must not proceed, with the reason in words.

    THERE IS ONLY ONE MODE HERE, AND THAT IS THE DESIGN. hmedia can merge two
    archives because a meme owns nothing; a trip owns its documents, its
    travellers and their seats through foreign keys, so combining two exports
    would mean rebuilding every link between them — and one wrong link
    attaches a boarding pass to the wrong flight, which is worse than
    refusing. So an import replaces, and the only question is whether the
    person asking knows that: `confirmed` is the typed REPLACE from the form,
    never a default, so a deployment holding trips cannot be emptied by a
    request that merely forgot the field.
    """
    if man.get("app") != "hmtrip":
        raise Refused(f"This is an export from {man.get('app') or 'something else'}, "
                      "not from hmtrip.")
    theirs, ours = _tuple(man.get("version", "")), _tuple(our_version)
    if theirs and ours and theirs > ours:
        raise Refused(
            f"That export is from version {man['version']} and this deployment "
            f"is {our_version}. Upgrade this one first — importing a newer "
            "export loses whatever it knows that this build does not.")
    if existing_rows and not confirmed:
        raise Refused(
            f"This deployment already holds {existing_rows} trip(s) and an "
            "import replaces everything, with no undo. Confirm the "
            "replacement to go ahead.")


def restore(tar_path: str, our_version: str, existing_rows: int,
            confirmed: bool = False) -> dict:
    with tarfile.open(tar_path, "r:*") as tar:
        member = tar.extractfile(MANIFEST_NAME)
        if member is None:
            raise Refused("That file has no manifest — it is not an hmtrip export.")
        man = json.loads(member.read().decode())
        check(man, our_version, existing_rows, confirmed=confirmed)

        target = db_path()
        # Read before the old -wal goes: the latest revision may be only there.
        from . import sync
        past = sync.counter_of(target)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        # Written beside and renamed: a half-written database at the live path
        # is an app that starts and answers wrongly.
        tmp_db = target + ".importing"
        with tar.extractfile(DB_NAME) as src, open(tmp_db, "wb") as dst:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                dst.write(chunk)
        # The old `-wal`/`-shm` describe a file about to be replaced; left
        # behind, SQLite reads them against the new one.
        for suffix in ("-wal", "-shm"):
            stale = target + suffix
            if os.path.exists(stale):
                os.unlink(stale)
        # Every cursor handed out by the database being replaced must be 410
        # in the restored one (contract §16), or a device applies changes
        # after a revision that means something else here.
        sync.lift_file(tmp_db, past)
        os.replace(tmp_db, target)

        root = storage_dir()
        restored = 0
        for m in tar.getmembers():
            if not m.name.startswith(MEDIA_PREFIX) or not m.isfile():
                continue
            rel = m.name[len(MEDIA_PREFIX):]
            # PATH TRAVERSAL. This route takes a file from a person, so
            # `../../etc/something` is the difference between an import and an
            # arbitrary file write.
            dest = os.path.normpath(os.path.join(root, rel))
            if not dest.startswith(root + os.sep):
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with tar.extractfile(m) as src, open(dest, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
            restored += 1
    return {"manifest": man, "media_files": restored}
