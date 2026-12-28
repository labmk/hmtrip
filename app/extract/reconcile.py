"""Merging the two extraction paths.

The rule is simple and deliberately non-destructive: **every value both paths
produced is stored**, and a winner is chosen per field at read time. Nothing is
overwritten and nothing is discarded, so a disagreement is always inspectable
and a human correction is just another row with a higher precedence.

This is the direct answer to how TREK failed. There, one importer wrote a narrow
subset of what the extractor found and the rest ceased to exist. Here, storing a
field is the only way to process it at all, and the losing value stays visible
next to the winner.

Precedence: human > reference > machine > llm.

Reference above machine looks wrong at first glance — surely a signed barcode
beats a lookup table? It does, and that is preserved, because `enrich()` only
ever emits a value when the machine value is **absent or a bare numeric code**.
By construction the reference layer never has an opinion about a field the
document actually stated, so it cannot clobber real data; when it does speak,
"Madrid-Chamartín-Clara Campoamor" is strictly better than "0017000". Ranking it
below machine instead produced exactly the TREK symptom in our own test suite:
the friendly name was stored, and the numeric code still won the display.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable

from .. import people, refs
from ..model import ExtractedItem

PRECEDENCE = {"human": 400, "reference": 300, "machine": 250, "llm": 100}


def _merge_candidates(groups: Iterable[ExtractedItem]) -> dict[str, list[ExtractedItem]]:
    """Group candidates from all paths by their dedup key.

    Items that agree on identity (same train, same seat, same departure) are one
    real-world thing seen twice, and must merge rather than duplicate — TREK
    created a second reservation from the same file re-uploaded 7s later.
    """
    out: dict[str, list[ExtractedItem]] = {}
    for it in groups:
        out.setdefault(it.dedup_key(), []).append(it)
    return out


def store(con: sqlite3.Connection, trip_id: int, document_id: int | None,
          candidates: list[tuple[ExtractedItem, str, int | None]]) -> list[int]:
    """Persist candidates. Each is (item, path, extraction_id).

    Returns the item ids touched. Re-running extraction over the same document
    is safe: identical (item, field, value, path) rows are collapsed, so an
    improved parser can be re-run across the whole corpus without duplicating.
    """
    by_key = _merge_candidates([c[0] for c in candidates])
    # Keep the path/extraction association alongside each candidate.
    meta = {id(c[0]): (c[1], c[2]) for c in candidates}

    item_ids: list[int] = []
    for key, group in by_key.items():
        kind = group[0].kind
        cur = con.execute(
            "INSERT INTO items(trip_id, kind, dedup_key) VALUES(?,?,?) "
            "ON CONFLICT(trip_id, dedup_key) DO UPDATE SET kind=excluded.kind "
            "RETURNING id", (trip_id, kind, key))
        item_id = cur.fetchone()[0]
        item_ids.append(item_id)

        if document_id is not None:
            con.execute("INSERT OR IGNORE INTO item_documents(item_id, document_id) "
                        "VALUES(?,?)", (item_id, document_id))

        # Every item gets a handle the moment it exists: it is how a person
        # refers to the record in the UI and to the bot ("delete train2"), and
        # assigning it lazily would mean the first mention has nothing to name.
        merged_fields: dict[str, Any] = {}
        for cand in group:
            merged_fields.update(cand.fields)
        refs.assign(con, trip_id, item_id, kind, merged_fields)

        # Travellers are a relation, not a field: a seat with an unknown
        # occupant and a named person with no seat are both real states, and a
        # flat field cannot hold either without lying about the other.
        people.attach(
            con, trip_id, item_id,
            seats=merged_fields.get("seats") or
            ([merged_fields["seat"]] if merged_fields.get("seat") else []),
            tickets=merged_fields.get("ticket_numbers") or
            ([merged_fields["ticket_number"]] if merged_fields.get("ticket_number") else []),
            names=merged_fields.get("persons") or
            ([merged_fields["passenger"]] if merged_fields.get("passenger") else []),
            # `guests` is prose from a booking site; without reading it a hotel
            # shows nobody while the trains show five.
            party_size=(merged_fields.get("party_size")
                        or people.party_from_guests(merged_fields.get("guests"))))

        for cand in group:
            path, extraction_id = meta[id(cand)]
            for field, value in cand.fields.items():
                if cand.emit is not None and field not in cand.emit:
                    continue   # identity-only field: used for matching, not claimed
                if field == "persons":
                    continue   # stored as rows in item_persons, not as a field
                encoded = json.dumps(value, ensure_ascii=False)
                dup = con.execute(
                    "SELECT 1 FROM item_fields WHERE item_id=? AND field=? "
                    "AND value=? AND path=?", (item_id, field, encoded, path)).fetchone()
                if dup:
                    continue
                con.execute(
                    "INSERT INTO item_fields(item_id, field, value, path, confidence, "
                    "extraction_id) VALUES(?,?,?,?,?,?)",
                    (item_id, field, encoded, path, cand.confidence, extraction_id))
    con.commit()
    return item_ids


def resolve(con: sqlite3.Connection, item_id: int) -> dict[str, Any]:
    """Winning value per field, with the provenance that produced it."""
    # ORDER BY id matters: on an equal score the LAST row wins, so a second
    # human edit supersedes the first. Without it the earliest value stuck and
    # corrections silently did nothing — the edit form appeared to work and
    # changed nothing at all.
    rows = con.execute(
        "SELECT field, value, path, confidence FROM item_fields WHERE item_id=? "
        "ORDER BY id", (item_id,)).fetchall()
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        value = json.loads(r["value"])
        score = (PRECEDENCE.get(r["path"], 0), r["confidence"])
        cur = best.get(r["field"])
        if cur is None or _wins(r["field"], value, score, cur, r["path"]):
            best[r["field"]] = {"value": value, "path": r["path"],
                                "confidence": r["confidence"], "_score": score}
    return {k: {kk: vv for kk, vv in v.items() if kk != "_score"}
            for k, v in best.items()}


def _is_date_only(value: Any) -> bool:
    """Kept as a name, delegated as a rule: `model.no_time_of_day` is the one
    definition, so the precedence guard and the dedupe pass cannot drift apart
    about what "the source did not know the time" means."""
    from ..model import no_time_of_day
    return no_time_of_day(value)


def _wins(field: str, value: Any, score: tuple, cur: dict[str, Any],
          path: str) -> bool:
    """Does this candidate beat the incumbent?

    Path rank decides, with one exception that a real import forced: **a
    date-only value never displaces a timestamp for the same day.**

    KItinerary reads a Ryanair wallet pass and emits `departureDay` — a bare
    date — while the model reading the same pass returns 11:45. Machine outranks
    llm, so the better answer lost and the flight was filed as departing at
    midnight. That then reported the *correct* neighbouring records as broken:
    a 00:00 departure makes the taxi before it impossible and the night before
    it unaccounted, so one silent downgrade produced three loud false alarms.

    The rule is about specificity, not about pkpass: any source that knows only
    the day must not overwrite one that knows the hour. If the dates disagree
    the paths are making genuinely different claims, and rank decides as usual.

    **It applies on a tie as well, and that is the whole point of it being
    checked after the score comparison rather than inside it.** Equal scores let
    the later row win — deliberately, so a second human edit supersedes the
    first — and when both candidates come from the same path (one document read
    twice) the midnight one arriving second took the record to 00:00. Live: the
    Paris museums merged correctly and *still* displayed 00:00 afterwards.

    A midnight timestamp counts as knowing no time; see `model.no_time_of_day`
    for why that spelling exists at all.
    """
    if score < cur["_score"]:
        return False
    # A person who types a bare date meant to type a bare date. The guard is
    # about machines being less specific than each other, and an override that
    # the override rules then second-guess is not an override.
    if path == "human":
        return True
    if field.endswith("_local") and _is_date_only(value) and not _is_date_only(cur["value"]):
        return str(cur["value"])[:10] != str(value)[:10]
    return True


def conflicts(con: sqlite3.Connection, item_id: int) -> dict[str, list[dict]]:
    """Fields where the paths disagree on a non-empty value.

    Surfaced rather than silently resolved: when a barcode and a model disagree
    about a departure time, that is worth a human glance, and it is also the
    cheapest available signal that a prompt or a mapping is wrong.
    """
    rows = con.execute(
        "SELECT field, value, path, confidence FROM item_fields WHERE item_id=?",
        (item_id,)).fetchall()
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r["field"], []).append(
            {"value": json.loads(r["value"]), "path": r["path"],
             "confidence": r["confidence"]})
    return {f: vs for f, vs in grouped.items()
            if len({json.dumps(v["value"], sort_keys=True) for v in vs}) > 1}
