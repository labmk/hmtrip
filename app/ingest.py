"""Ingest — the front door.

The workflow this is built around: throw a pile of files and notes at it and get
back a timeline. Not "create a trip, then fill in each field by hand". So ingest
takes whatever arrives, runs both extraction paths over all of it, and only asks
a human about the things the two paths actually disagreed on.

Both paths run on **every** source, always. Not "machine, and LLM if machine
found nothing" — the machine path is silent about prices, addresses and door
codes even on documents it parses perfectly, and the LLM path reads those. They
are peers with different blind spots.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import dedupe, feed, filenames
from .extract import kitinerary, llm, reconcile, text as textextract, wallet
from .model import ExtractedItem
from .reference.codes import Reference, enrich


@dataclass
class IngestReport:
    document_id: int | None = None
    filename: str = ""
    duplicate: bool = False
    machine_items: int = 0
    llm_items: int = 0
    item_ids: list[int] = field(default_factory=list)
    text_method: str = ""
    text_degraded: bool = False
    merged: list[tuple[str, str]] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.duplicate:
            return f"{self.filename}: already ingested (identical content)"
        bits = [f"machine={self.machine_items}", f"llm={self.llm_items}",
                f"items={len(self.item_ids)}", f"text={self.text_method}"]
        if self.text_degraded:
            bits.append("TEXT DEGRADED")
        if self.errors:
            bits.append("errors=" + "; ".join(self.errors))
        return f"{self.filename}: " + " ".join(bits)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _record_extraction(con: sqlite3.Connection, document_id: int | None,
                       note_id: int | None, path: str, engine: str, status: str,
                       raw: str | None, error: str | None, ms: int) -> int:
    cur = con.execute(
        "INSERT INTO extractions(document_id, note_id, path, engine, status, raw, "
        "error, duration_ms) VALUES(?,?,?,?,?,?,?,?) RETURNING id",
        (document_id, note_id, path, engine, status, raw, error, ms))
    return cur.fetchone()[0]


def _apply_reference(items: list[ExtractedItem], ref: Reference
                     ) -> list[tuple[ExtractedItem, str, int | None]]:
    """Emit reference-derived values as their own candidates.

    Deliberately a separate candidate rather than a mutation of the machine
    item: "Madrid-Chamartín" came from a lookup table, not from the ticket, and
    that distinction stays visible in the provenance. It also means refreshing
    the reference data never silently rewrites what a document said.
    """
    out: list[tuple[ExtractedItem, str, int | None]] = []
    for it in items:
        extra = enrich(it.fields, ref)
        if not extra:
            continue
        # Identity fields are carried so this lands on the same item, but `emit`
        # restricts what it actually claims to the values it derived.
        cand = ExtractedItem(it.kind, {**it.fields, **extra}, 0.8,
                             emit=set(extra)).clean()
        out.append((cand, "reference", None))
    return out


def forget(con: sqlite3.Connection, document_id: int, via: str | None = None,
           person: str | None = None) -> str | None:
    """Drop a document and everything derived from it. Returns its stored path.

    Only ever called for a file that produced no records — the caller checks —
    so there is nothing to cascade into: the extractions are the only children.
    Returns the path rather than deleting the file, because whether the bytes
    go is the caller's decision and re-processing needs them to stay.
    """
    row = con.execute("SELECT stored_path, sha256, filename FROM documents WHERE id=?",
                      (document_id,)).fetchone()
    if row is None:
        return None
    if via:
        feed.add(con, "removed", document_id, row["sha256"], row["filename"], person or "", via)
    con.execute("DELETE FROM extractions WHERE document_id=?", (document_id,))
    con.execute("DELETE FROM item_documents WHERE document_id=?", (document_id,))
    con.execute("DELETE FROM documents WHERE id=?", (document_id,))
    con.commit()
    return row["stored_path"]


def store(con: sqlite3.Connection, trip_id: int, src: Path, storage: Path,
          kind: str = "booking", added_by: int | None = None,
          via: str | None = None, person: str | None = None,
          commit: bool = True) -> tuple[int, bool, Path]:
    """Keep the bytes and the document row; read nothing. Returns the document
    id, whether it was already here, and where it is stored.

    Split out of `ingest_file` for contract 1.8 `ingest` (app/routing.py),
    which must answer with the document's uri before the slow part runs. With
    `via` the addition is a line of the routing feed (app/feed.py). `commit=False`
    leaves the write to the caller, as a staged file's action (app/stage.py)
    attaches it in the same transaction as the rest of the action."""
    digest = sha256(src)
    existing = con.execute("SELECT id, stored_path FROM documents WHERE sha256=?",
                           (digest,)).fetchone()
    if existing:
        # Content-addressed dedup. TREK created a second full reservation from
        # the same file re-uploaded 7 seconds later; re-dropping a file you
        # already filed must be a no-op, because that is what people actually do.
        return existing["id"], True, Path(existing["stored_path"])
    storage.mkdir(parents=True, exist_ok=True)
    stored = storage / f"{digest[:16]}{src.suffix.lower()}"
    if not stored.exists():
        shutil.copy2(src, stored)
    cur = con.execute(
        "INSERT INTO documents(trip_id, sha256, filename, media_type, byte_size, "
        "stored_path, kind, added_by) VALUES(?,?,?,?,?,?,?,?) RETURNING id",
        (trip_id, digest, src.name, None, stored.stat().st_size, str(stored), kind, added_by))
    doc_id = cur.fetchone()[0]
    if via:
        feed.add(con, "added", doc_id, digest, src.name, person or "", via)
    if commit:
        con.commit()
    return doc_id, False, stored


def ingest_file(con: sqlite3.Connection, trip_id: int, src: Path, storage: Path,
                ref: Reference | None = None, llm_provider: str | None = "ollama",
                kind: str = "booking",
                machine: bool = True, added_by: int | None = None,
                via: str | None = None, person: str | None = None) -> IngestReport:
    """Read a document down both paths and store every value with its source.

    `machine=False` skips the deterministic readers and asks the model only.
    That is what the `+🤖` form does: the person is describing something in
    their own words and attaching whatever they have — a photograph of a
    handwritten address, a screenshot of a chat — and kitinerary has nothing to
    say about any of it. Running it anyway costs a subprocess per file and
    files an `empty` extraction that reads like a failure in the admin log.

    It is a hint, never a promotion: values still enter as path `llm`, so the
    precedence rules are unchanged and a later barcode reading of the same
    booking still outranks them.
    """
    rep = IngestReport(filename=src.name)
    doc_id, rep.duplicate, stored = store(con, trip_id, src, storage, kind, added_by, via, person)
    rep.document_id = doc_id
    if rep.duplicate:
        return rep
    return read(con, trip_id, doc_id, src.name, stored, ref, llm_provider, machine, rep)


def read(con: sqlite3.Connection, trip_id: int, doc_id: int, name: str, stored: Path,
         ref: Reference | None = None, llm_provider: str | None = "ollama",
         machine: bool = True,
         rep: IngestReport | None = None) -> IngestReport:
    """Both extraction paths over a document `store` already kept. `name` is
    the original filename: the extractors read it, and the stored one is a
    digest."""
    rep = rep or IngestReport(filename=name, document_id=doc_id)
    ref = ref or Reference()

    candidates: list[tuple[ExtractedItem, str, int | None]] = []

    # --- path A: deterministic ------------------------------------------
    m_items, raw, err, ms = kitinerary.extract(stored) if machine else ([], None, None, 0)
    ex_id = _record_extraction(
        con, rep.document_id, None, "machine", "kitinerary",
        "error" if err else ("ok" if m_items else "empty"), raw, err, ms) if machine else None
    if err:
        rep.errors.append(f"machine: {err}")
    rep.machine_items = len(m_items)
    candidates += [(it, "machine", ex_id) for it in m_items]
    candidates += _apply_reference(m_items, ref)

    # A wallet pass is read directly as well as through kitinerary. Not a
    # fallback for when kitinerary is silent: on a Ryanair pass it speaks and
    # still loses the departure time, returning only `departureDay`, while the
    # pass states 11:45 in plain JSON. Two deterministic readers of the same
    # file are cheap, and the reconciler keeps both as candidates.
    if machine and stored.suffix.lower() == ".pkpass":
        w_items = wallet.read(stored)
        if w_items:
            w_id = _record_extraction(con, rep.document_id, None, "machine",
                                      "wallet", "ok", None, None, 0)
            rep.machine_items += len(w_items)
            candidates += [(it, "machine", w_id) for it in w_items]
            candidates += _apply_reference(w_items, ref)

    # --- path B: LLM -----------------------------------------------------
    # Committed before each slow step (OCR, the model): an open write transaction holds the
    # database lock, and every other writer (an HMC copy, the people list) waited 5 s and
    # answered 500 "database is locked" while a reading took minutes.
    con.commit()
    tr = textextract.from_file(stored)
    rep.text_method, rep.text_degraded = tr.method, tr.degraded
    con.execute("UPDATE documents SET text_cache=? WHERE id=?",
                (tr.text[:200000], rep.document_id))
    con.commit()

    if llm_provider and tr.usable:
        # The document's hash is the job: HMC meters its calls as one item, and a person's
        # "read again" of the same file is the same item.
        sha = con.execute("SELECT sha256 FROM documents WHERE id=?", (rep.document_id,)).fetchone()
        res = llm.extract(tr.text, hint=name, job=f"doc:{sha['sha256'] if sha else rep.document_id}")
        if not res.off:     # the purpose is off in HMC: as with no provider, nothing is recorded
            ex_id = _record_extraction(
                con, rep.document_id, None, "llm", res.engine,
                "error" if res.error else ("ok" if res.items else "empty"),
                res.raw, res.error, res.duration_ms)
            if res.error:
                rep.errors.append(f"llm: {res.error}")
            rep.llm_items = len(res.items)
            candidates += [(it, "llm", ex_id) for it in res.items]
            candidates += _apply_reference(res.items, ref)
    elif llm_provider and not tr.usable:
        # Refusing to call the model on mojibake is deliberate: a confident
        # extraction from garbage is worse than no extraction, because it looks
        # like data and nothing downstream can tell the difference.
        reason = "text degraded" if tr.text.strip() else "no text layer"
        rep.errors.append(f"llm skipped: {reason} ({tr.method})")
        _record_extraction(con, rep.document_id, None, "llm", llm_provider,
                           "empty", None, f"skipped: {reason}", 0)

    rep.item_ids = reconcile.store(con, trip_id, rep.document_id, candidates)
    con.commit()
    # Merge on the way in, not on request. Two readings of one booking — a PDF
    # filed in July and the wallet pass for the same flight in August — must
    # collapse the moment the second arrives, because until they do the copy
    # reports the original's neighbours as broken. This was written weeks ago
    # and never called from anywhere, which is exactly how the duplicate reached
    # the live timeline.
    rep.merged = dedupe.run(con, trip_id)
    # Rename on the way in, once the document is bound to a record and its
    # travellers are known: `flight1_mattias.pkpass` says what a phone's
    # `1dc13c5e…​.pkpass` never did.
    rep.renamed = filenames.apply(con, trip_id)
    return rep


def ingest_note(con: sqlite3.Connection, trip_id: int, body: str,
                llm_provider: str | None = "ollama",
                ref: Reference | None = None,
                note_id: int | None = None) -> IngestReport:
    """Free text: a wish, or a note carrying a document number and expiry.

    Only path B applies — there is no barcode in a sentence.

    `note_id` is for the web path, which now saves the note itself the moment
    it is typed and hands the id over. Without it this inserted a second copy
    and the trip showed every note twice — once as written, once as extracted.
    """
    ref = ref or Reference()
    rep = IngestReport(filename="(note)")
    if note_id is None:
        cur = con.execute("INSERT INTO notes(trip_id, body) VALUES(?,?) RETURNING id",
                          (trip_id, body))
        note_id = cur.fetchone()[0]
        con.commit()

    if not llm_provider:
        return rep
    res = llm.extract(body, hint="free-form note", job=f"note:{note_id}")
    if res.off:
        return rep
    ex_id = _record_extraction(con, None, note_id, "llm", res.engine,
                               "error" if res.error else ("ok" if res.items else "empty"),
                               res.raw, res.error, res.duration_ms)
    if res.error:
        rep.errors.append(f"llm: {res.error}")
    rep.llm_items = len(res.items)
    candidates = [(it, "llm", ex_id) for it in res.items]
    candidates += _apply_reference(res.items, ref)
    rep.item_ids = reconcile.store(con, trip_id, None, candidates)
    con.commit()
    rep.merged = dedupe.run(con, trip_id)
    return rep
