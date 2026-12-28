"""Nightly housekeeping for the photo galleries.

**What this is, and what it is not.** Correctness does not depend on it: a copy
is generated on demand and its filename carries the pipeline version, so a
change to how the pixels are made invalidates stale copies by itself. This job
does two lesser but real things:

* **Warms the copies.** The first person to open a gallery after a pipeline
  change otherwise pays for every thumbnail at once, on a phone, over a tunnel
  — the one moment it is most annoying.
* **Collects the garbage.** Copies from older pipeline versions, and copies of
  assets that have since been deleted, are never read again and nobody would
  ever notice them growing.

**Active trips only.** An archived trip is finished; regenerating its
thumbnails every night is work nobody asked for, and the copies are still made
on demand if anyone opens it.

Runs in-process on a timer thread rather than as a systemd timer on the host.
The app is the only thing that knows where the files are and which trips are
active, and a unit that `podman exec`s into a container is one more thing to
drift out of the repo.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

# 03:30 local. After the backups start at 02:00 and long before anyone opens
# the app, so a burst of jpeg decoding lands on an idle box.
HOUR = int(os.environ.get("HMTRIP_MAINTENANCE_HOUR", "3"))
MINUTE = int(os.environ.get("HMTRIP_MAINTENANCE_MINUTE", "30"))

# Generated ahead of time. `preview` is deliberately NOT included: it is one
# file per photograph at 1600px, it is only read when somebody opens that one
# photograph, and pre-rendering a whole album of them would cost minutes of CPU
# and a few hundred megabytes to serve a page nobody may visit.
WARM_SIZES = ("thumbnail",)


def backfill_places(con: sqlite3.Connection, *, log=print) -> dict:
    """Give existing journeys the coordinates the reference can now supply.

    A lookup that only worked from a UIC code left every named-but-uncoded
    station without coordinates, and a journey with no coordinates is simply
    absent from the map — the live France trip drew Paris and nothing else,
    with no hint that half of it was missing. `Reference.by_name` closed the
    gap for new imports; this is the same fix applied to what is already
    stored.

    It goes in as path `reference` with its own provenance, exactly like the
    ingest-time enrichment, so a human correction still outranks it and nothing
    the document actually said is overwritten. Values that already exist are
    left alone: `enrich()` only ever adds.
    """
    from .extract import reconcile
    from .model import ExtractedItem, TRANSPORT
    from .reference.codes import Reference, enrich

    ref = Reference()
    if not ref.available:
        log("[places] no reference database; nothing to do")
        return {"checked": 0, "filled": 0}

    checked = filled = 0
    rows = con.execute("SELECT id, trip_id FROM items WHERE kind=?",
                       (TRANSPORT,)).fetchall()
    for row in rows:
        checked += 1
        resolved = reconcile.resolve(con, row["id"])
        fields = {k: v["value"] for k, v in resolved.items() if v["value"] is not None}
        extra = enrich(fields, ref)
        # Only the coordinates: a name or a timezone this pass could add is one
        # the ingest already had a chance at, and re-deciding it now would be a
        # lookup table quietly editing a ticket months later.
        extra = {k: v for k, v in extra.items()
                 if k.endswith(("_lat", "_lng")) and fields.get(k) is None}
        if not extra:
            continue
        cand = ExtractedItem(TRANSPORT, {**fields, **extra}, 0.8,
                             emit=set(extra)).clean()
        reconcile.store(con, row["trip_id"], None, [(cand, "reference", None)])
        filled += 1
    con.commit()
    result = {"checked": checked, "filled": filled}
    log(f"[places] {result}")
    return result


def run_once(con: sqlite3.Connection, *, log=print) -> dict:
    """Warm and sweep every active local gallery. Returns what it did."""
    from . import gplaces, photos, thumbs

    # Opening hours go stale with the season; a week-old lookup is refetched.
    # Its own guard, so a Places outage never costs the galleries their night.
    try:
        gplaces.refresh(con, log=log)
    except Exception as e:                                          # noqa: BLE001
        log(f"[gplaces] failed: {type(e).__name__}: {e}")

    # The routing feed keeps a month (app/feed.py); its own guard as above.
    try:
        from . import feed
        feed.prune(con)
    except Exception as e:                                          # noqa: BLE001
        log(f"[feed] prune failed: {type(e).__name__}: {e}")

    made = swept = missing = 0
    trips = con.execute(
        "SELECT t.id, t.name FROM trips t JOIN trip_albums a ON a.trip_id = t.id "
        "WHERE coalesce(t.archived, 0) = 0 AND a.kind = 'local' ORDER BY t.id"
    ).fetchall()

    for trip in trips:
        rows = photos.assets(con, trip["id"])
        live = {row["asset_id"] for row in rows}
        for row in rows:
            stored = row["stored_path"]
            if not stored or not Path(stored).exists():
                # The row outlived its file. Left alone deliberately: deleting
                # data because a mount was not ready is a worse failure than a
                # broken tile, and this is a report, not a repair.
                missing += 1
                continue
            if not thumbs.can_render(Path(stored).name):
                continue
            for size in WARM_SIZES:
                cache = (Path(stored).parent / ".cache"
                         / f"{row['asset_id']}-{size}-v{thumbs.VERSION}.jpg")
                if cache.exists():
                    continue
                if photos.local_file(con, trip["id"], row["asset_id"], size):
                    made += 1

        # Sweep: anything in .cache that is not a current-version copy of a
        # current asset. Both halves matter — an old version and a deleted
        # photograph leave exactly the same kind of unreadable file.
        folders = {Path(row["stored_path"]).parent / ".cache"
                   for row in rows if row["stored_path"]}
        for folder in folders:
            if not folder.is_dir():
                continue
            for copy in folder.glob("*.jpg"):
                asset, _, tail = copy.stem.partition("-")
                if asset not in live or not tail.endswith(f"-v{thumbs.VERSION}"):
                    try:
                        copy.unlink()
                        swept += 1
                    except OSError:
                        pass

    # The photo files phones may keep, Immich's album changes included.
    try:
        from . import photocopy
        photocopy.fill(con, log=log)
    except Exception as e:                                          # noqa: BLE001
        log(f"[photos] fill failed: {type(e).__name__}: {e}")

    result = {"trips": len(trips), "generated": made, "swept": swept,
              "missing_files": missing}
    log(f"[maintenance] {result}")
    return result


def _next_run(now: datetime) -> datetime:
    target = now.replace(hour=HOUR, minute=MINUTE, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def start(connect, *, log=print) -> threading.Thread:
    """Run `run_once` every night. `connect` returns a fresh connection.

    A daemon thread with its own connection, because SQLite objects belong to
    the thread that made them and this one must not touch the request path's.
    """
    def loop() -> None:
        while True:
            wait = (_next_run(datetime.now()) - datetime.now()).total_seconds()
            time.sleep(max(60.0, wait))
            con = None
            try:
                con = connect()
                run_once(con, log=log)
            except Exception as e:                             # noqa: BLE001
                # Housekeeping must never take the app down with it.
                log(f"[maintenance] failed: {type(e).__name__}: {e}")
            finally:
                if con is not None:
                    con.close()

    thread = threading.Thread(target=loop, name="maintenance", daemon=True)
    thread.start()
    # Announced at startup, because a nightly job that silently never started
    # is indistinguishable from one that runs and finds nothing to do.
    log(f"[maintenance] scheduled for {_next_run(datetime.now()):%Y-%m-%d %H:%M}")
    return thread


if __name__ == "__main__":                                     # pragma: no cover
    # Manual run: `podman exec hmtrip-app python -m app.maintenance`
    # `--places` backfills coordinates on journeys already stored, which the
    # nightly job deliberately does not do: it is a one-off repair after the
    # lookup learned something new, not housekeeping.
    import sys
    from . import db
    connection = db.connect(os.environ.get("HMTRIP_DB", "data/hmtrip.sqlite"))
    db.migrate(connection)
    if "--places" in sys.argv:
        backfill_places(connection)
    else:
        run_once(connection)
