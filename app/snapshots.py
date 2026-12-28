"""`admin.backup`: a WAL-safe snapshot on request (hmkit contract/spec.md §8,
contract 1.3; HMC#145 step 2).

**What a snapshot is.** The index-only export of `app/portability.py`: the
database through `VACUUM INTO` plus `manifest.json`, as one `.tar.gz`. Not the
documents: under HMC, zerobyte reads `/data/hmtrip` (the `storage` volume
included) right after the 201, so the documents in the archive would be every
file backed up twice. It is the same format `portability.restore` takes back
(there is no import route since 2.44.0: HMC's migrate path puts the app
directory back, and a restore by hand is `portability.restore`).

**On request, never on a timer.** HMC calls `POST`, then runs zerobyte, in that
order; by hand, the operator runs `python -m app.snapshots snapshot`
ahead of their own backup. This app never had a backup schedule, so there is
none to retire.

**Written aside, fsynced, renamed.** HMC starts zerobyte on the 201, so a 201
for a half-written file is a corrupt backup with a success recorded against it.
The temporary name starts with a dot and so never matches `NAME_RE`.

**A name that is unique, listable and never reused** (hmkit blocks/backup.md,
from hmtree 2.12.0): a second snapshot in the same second takes `-2`, the
pattern matches the suffix, the next suffix is one past the highest present
(never a freed one), and the list sorts by mtime, not by name.

**Retention is short and the app's**: keep the newest `keep()` (default 3),
deleted after a successful snapshot, never before. A `migration` snapshot,
taken before a pending schema migration, is outside the count: it is the
rollback for one upgrade.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tarfile
import threading
import time

from . import portability

KEEP_DEFAULT = 3
TRIGGERS = ("hmc", "admin", "cli", "migration")
NAME_RE = re.compile(r"^hmtrip-\d{8}-\d{6}(-\d+)?\.tar\.gz$")

# ONE SNAPSHOT AT A TIME. HMC's nightly call, the CLI and a migration can meet;
# the second gets a 409 (contract §8) instead of an archive written beside one.
_running = threading.Lock()


class Busy(Exception):
    """Another snapshot is being written."""


def snapshot_dir() -> str:
    """Beside the database by default (`/data/backups` in the container), so it
    lies inside `storage.data`: HMC backs up the whole app directory, and the
    snapshot travels with the data it was taken from."""
    return os.path.abspath(os.environ.get(
        "HMTRIP_BACKUP_DIR", os.path.join(os.path.dirname(portability.db_path()), "backups")))


def keep() -> int:
    try:
        return max(1, int(os.environ.get("HMTRIP_BACKUP_KEEP", KEEP_DEFAULT)))
    except ValueError:
        return KEEP_DEFAULT


def _fsync_dir(path: str) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _next_name(folder: str, stamp: str) -> str:
    taken = [int(m.group(1) or 1) for m in
             (re.match(rf"^hmtrip-{stamp}(?:-(\d+))?\.tar\.gz$", n) for n in os.listdir(folder))
             if m]
    return f"hmtrip-{stamp}-{max(taken) + 1}.tar.gz" if taken else f"hmtrip-{stamp}.tar.gz"


def create(trigger: str, version: str) -> dict:
    """Take one snapshot. Raises `Busy` while another is being written."""
    if trigger not in TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")
    if not _running.acquire(blocking=False):
        raise Busy("a snapshot is already being written")
    try:
        return _create(trigger, version)
    finally:
        _running.release()


def _create(trigger: str, version: str) -> dict:
    folder = snapshot_dir()
    os.makedirs(folder, exist_ok=True)
    name = _next_name(folder, time.strftime("%Y%m%d-%H%M%S", time.gmtime()))
    path = os.path.join(folder, name)
    tmp = os.path.join(folder, f".writing-{name}")
    try:
        portability.build(tmp, media=False, version=version, trigger=trigger)
        with open(tmp, "rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        _fsync_dir(folder)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    st = os.stat(path)
    prune()
    return {"id": name, "created": int(st.st_mtime), "bytes": st.st_size, "trigger": trigger}


def _trigger_of(path: str) -> str:
    """From the manifest, which `build` writes first, so only its header is
    read. Anything unreadable is listed as `admin`: the contract's list is
    closed, and a name in the folder is still a file somebody can fetch."""
    try:
        with tarfile.open(path, "r:gz") as tar:
            member = tar.next()
            if member is not None and member.name == portability.MANIFEST_NAME:
                t = json.load(tar.extractfile(member)).get("trigger")
                if t in TRIGGERS:
                    return t
    except (OSError, tarfile.TarError, ValueError, AttributeError):
        pass
    return "admin"


def listing() -> list[dict]:
    """Newest first, by mtime: `-10` sorts before `-9` as text."""
    folder = snapshot_dir()
    if not os.path.isdir(folder):
        return []
    out = []
    for n in os.listdir(folder):
        if not NAME_RE.match(n):
            continue
        p = os.path.join(folder, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append((st.st_mtime_ns, len(n), n,
                    {"id": n, "created": int(st.st_mtime), "bytes": st.st_size,
                     "trigger": _trigger_of(p)}))
    out.sort(key=lambda r: r[:3], reverse=True)
    return [r[3] for r in out]


def prune() -> int:
    """Keep the newest `keep()` routine snapshots; `migration` ones are outside
    the count. Returns how many went."""
    removed = 0
    for s in [s for s in listing() if s["trigger"] != "migration"][keep():]:
        try:
            os.remove(os.path.join(snapshot_dir(), s["id"]))
            removed += 1
        except OSError:
            pass
    return removed


def path_of(snap_id: str) -> str | None:
    """The id comes from a URL: matching the generated-name pattern is what
    stops `../../etc/passwd`."""
    if not NAME_RE.match(snap_id or ""):
        return None
    p = os.path.join(snapshot_dir(), snap_id)
    return p if os.path.isfile(p) else None


def before_migration(db_file: str) -> None:
    """The rollback for one upgrade: called by `db.connect` when a database
    that already holds a schema is about to be migrated. Waits for a running
    snapshot rather than skipping, because this one is not optional."""
    if os.path.abspath(db_file) != portability.db_path():
        return
    with _running:
        _create("migration", app_version())


def main(argv: list[str] | None = None) -> int:
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["snapshot"]:
        print("usage: python -m app.snapshots snapshot", file=sys.stderr)
        return 2
    # A snapshot of a database the app never created reads as a backup and
    # holds nothing. Say where it looked instead.
    if not os.path.isfile(portability.db_path()):
        print(f"no database at {portability.db_path()}; is HMTRIP_DB set?", file=sys.stderr)
        return 1
    try:
        r = create("cli", app_version())
    except Busy as e:
        print(str(e), file=sys.stderr)
        return 1
    except sqlite3.Error as e:
        print(f"snapshot failed: {e}", file=sys.stderr)
        return 1
    print(json.dumps(r))
    return 0


def app_version() -> str:
    """Same lookup as `web._version`, without importing the web app (the CLI and
    `db.connect` must not start it): env first, then the VERSION file."""
    env = os.environ.get("HMTRIP_VERSION")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    for p in ("/app/VERSION", os.path.join(here, "..", "VERSION")):
        try:
            with open(p, encoding="utf-8") as fh:
                v = fh.read().strip()
            if v:
                return v
        except OSError:
            continue
    return "0.0.0"


if __name__ == "__main__":
    raise SystemExit(main())
