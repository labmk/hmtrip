"""What Prometheus can see, declared once.

Until now the only signal about this app was a blackbox HTTP probe: *is it
answering*, not *is it healthy*. The numbers an administrator actually looks at
— entity counts, the ingest queue, storage, extraction outcomes —
already existed, computed for `/admin` and rendered into a `<dl>`, where nothing
can scrape them (hmtrip#42, from the kit audit: `blocks/observability.md`).

**Declared once, rendered twice.** OpenTelemetry wants dotted names
(`hmtrip.documents.total`); Prometheus allows `[a-zA-Z0-9_:]` only. So the list
below is the single declaration and `prometheus_lines()` renders it with the
dots turned into underscores — exactly what the OTel Prometheus exporter does.
There is no OTLP exporter here yet; when there is one, it reads this same list
rather than a second copy of it, which is the whole reason the names are dotted.

**No new dependencies.** stdlib string building, like hmtree. This app's
dependency list is three packages and that is a feature.

**No backup metric.** The issue proposed "the age of the last successful
backup". The off-box copy is zerobyte's, which reports its own status; under
HMC the nightly `admin.backup` snapshot (app/snapshots.py) is recorded in
HMC's own list, one place for every app. A second record here is a second
place to look.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

# name -> (kind, help). Dotted is the OTel form; `/metrics` renders the same
# list underscored.
METRICS: list[tuple[str, str, str]] = [
    ("hmtrip.trips.total", "gauge", "Trips, archived included"),
    ("hmtrip.items.total", "gauge", "Records across all trips"),
    ("hmtrip.documents.total", "gauge", "Stored original documents"),
    ("hmtrip.notes.total", "gauge", "Notes"),
    ("hmtrip.persons.total", "gauge", "Travellers named on a record"),
    ("hmtrip.users.total", "gauge", "Accounts, pending included"),
    ("hmtrip.photos.total", "gauge", "Photographs in trip galleries"),
    ("hmtrip.queue.depth", "gauge", "Documents waiting to be read"),
    ("hmtrip.queue.oldest.seconds", "gauge",
     "Age of the oldest job still in the queue"),
    ("hmtrip.storage.bytes", "gauge", "Bytes of stored originals"),
    ("hmtrip.schema.version", "gauge", "Database schema version"),
]


def prom_name(dotted: str) -> str:
    return dotted.replace(".", "_")


def collect(con: sqlite3.Connection, storage: Path, *,
            queue_depth: int = 0, queue_oldest: float = 0.0) -> dict[str, float]:
    """Current value of each named metric.

    One connection, passed in: the caller already has one, and opening a second
    per scrape would be a write-lock contender every 30 seconds for nothing.
    """
    one = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    counts = {t: one(f"SELECT count(*) FROM {t}")
              for t in ("trips", "items", "documents", "notes", "persons", "users")}
    try:
        photos = one("SELECT count(*) FROM album_assets")
    except sqlite3.OperationalError:      # a database older than v7
        photos = 0
    # The same sum the admin page shows, so the two cannot disagree: files
    # directly in the storage root, which is where originals live. Photographs
    # sit in per-trip subdirectories and are counted as rows above.
    size = (sum(f.stat().st_size for f in storage.glob("*") if f.is_file())
            if storage.exists() else 0)
    return {
        "hmtrip.trips.total": counts["trips"],
        "hmtrip.items.total": counts["items"],
        "hmtrip.documents.total": counts["documents"],
        "hmtrip.notes.total": counts["notes"],
        "hmtrip.persons.total": counts["persons"],
        "hmtrip.users.total": counts["users"],
        "hmtrip.photos.total": photos,
        "hmtrip.queue.depth": queue_depth,
        "hmtrip.queue.oldest.seconds": round(queue_oldest, 1),
        "hmtrip.storage.bytes": size,
        "hmtrip.schema.version":
            one("SELECT value FROM meta WHERE key='schema_version'"),
    }


def _label(value: str) -> str:
    """Escape a Prometheus label value: backslash, quote, newline. Nothing else
    is special, and nothing here is guessed — `engine` and `status` come from
    our own code, but `status` has carried an extractor's word before now."""
    return (str(value or "").replace("\\", "\\\\")
            .replace('"', '\\"').replace("\n", "\\n"))


def extraction_lines(con: sqlite3.Connection) -> list[str]:
    """Extraction outcomes, by engine and status.

    Labelled rather than one metric per combination, because that is the
    question — *is path B failing more than path A*.

    Neither label is unbounded, but `engine` is not the fixed set it looks like:
    path B records the MODEL, so the live values are `kitinerary`, `wallet` and
    `openai:gpt-4.1`. Changing model or provider adds a series rather than
    continuing an existing one — which is the right behaviour (the old model's
    numbers are not this model's), and worth knowing before writing a rule that
    counts distinct engines.
    """
    rows = con.execute(
        "SELECT engine, status, count(*) n FROM extractions "
        "GROUP BY engine, status ORDER BY engine, status").fetchall()
    out = ["# HELP hmtrip_extractions_total Extractions by engine and outcome",
           "# TYPE hmtrip_extractions_total counter"]
    for r in rows:
        out.append(f'hmtrip_extractions_total{{engine="{_label(r["engine"])}",'
                   f'status="{_label(r["status"])}"}} {r["n"]}')
    return out


def prometheus_lines(values: dict[str, float], version: str) -> list[str]:
    out = ["# HELP hmtrip_build_info The running build, as a label",
           "# TYPE hmtrip_build_info gauge",
           f'hmtrip_build_info{{version="{_label(version)}"}} 1']
    for dotted, kind, help_ in METRICS:
        name = prom_name(dotted)
        out += [f"# HELP {name} {help_}", f"# TYPE {name} {kind}",
                f"{name} {values.get(dotted, 0)}"]
    return out


def render(con: sqlite3.Connection, storage: Path, version: str, *,
           queue_depth: int = 0, queue_oldest: float = 0.0) -> str:
    lines = prometheus_lines(
        collect(con, storage, queue_depth=queue_depth, queue_oldest=queue_oldest),
        version)
    lines += extraction_lines(con)
    return "\n".join(lines) + "\n"


def age_of(queued_at: float | None) -> float:
    """Seconds since a job was queued, 0 for none. `time.monotonic()`, never the
    wall clock: a clock step would otherwise report a queue that has been stuck
    since before the machine booted."""
    return 0.0 if queued_at is None else max(0.0, time.monotonic() - queued_at)
