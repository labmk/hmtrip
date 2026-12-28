"""Naming a document after what it is, not after what the phone called it.

Files arrive as `1dc13c5e4606cfcc2686942efb0dad5dec337d3c.pkpass` and
`Booking #5844877895.pdf`, and a list of those is unreadable in the kit, in the
package and in the timeline. The scheme the operator asked for:

    <record>_<who or what>.<ext>      flight1_mattias.pkpass
                                      apt1_booking.pdf

The second half is chosen in order of what the document actually identifies:

1. **The traveller it belongs to**, by their account username where one exists —
   a boarding pass is one person's, and six of them for one flight are only
   distinguishable that way.
2. **The provider**, when the document is about a booking rather than a person:
   Booking.com's confirmation is `booking`, Renfe's is `renfe`.
3. Failing both, whatever the original name was, cleaned up — losing the only
   clue there was would be worse than an ugly name.

**The stored path is untouched.** It is content-addressed by digest, which is
what makes re-uploading the same file a no-op; this renames the *display* name,
which is all any of the exports show.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata

# Words that identify nobody. A pass whose "provider" is the pass type is worse
# than one with no provider at all.
NOISE = {"pass", "com", "app", "www", "ltd", "inc", "gmbh", "sa", "bv", "the"}


def slug(text: str, limit: int = 18) -> str:
    """A filename-safe, accent-free, lowercase token."""
    folded = unicodedata.normalize("NFKD", str(text or ""))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", folded).strip("-").lower()
    return cleaned[:limit].strip("-")


def _provider_slug(value: str) -> str:
    """"pass.com.ryanair" -> "ryanair"; "Booking.com" -> "booking"."""
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", str(value or "").lower())
             if p and p not in NOISE]
    return parts[-1][:18] if parts else ""


def _person_token(con: sqlite3.Connection, doc_id: int, item_id: int) -> str:
    """The traveller this document is about, if it is about exactly one.

    Six boarding passes for one flight differ only by passenger, so the name is
    the whole point. Where the person has an account, their username is used —
    it is shorter, it is stable, and it is what the family calls them.
    """
    from . import people
    rows = con.execute(
        "SELECT p.name, u.username FROM item_persons ip "
        "JOIN persons p ON p.id = ip.person_id "
        "LEFT JOIN users u ON u.id = p.user_id "
        "WHERE ip.item_id=? AND ip.person_id IS NOT NULL", (item_id,)).fetchall()
    text = (con.execute("SELECT text_cache FROM documents WHERE id=?",
                        (doc_id,)).fetchone() or {"text_cache": ""})["text_cache"] or ""
    folded = people.normalise(text)
    named = [r for r in rows if r["name"] and people.normalise(r["name"])
             and all(tok in folded for tok in people.normalise(r["name"]).split())]
    if len(named) != 1:
        # Either the document names everyone on the booking or it names nobody;
        # in both cases a person's name in the filename would be a guess.
        return ""
    row = named[0]
    # A linked user is an HMC person (their handle), never a name raised from a ticket
    # (hmtrip#182: no pending accounts), so the username is always one a person chose.
    return slug(row["username"] or str(row["name"]).split()[0], limit=14)


def suggest(con: sqlite3.Connection, doc_id: int) -> str | None:
    """The name this document should carry, or None to leave it alone."""
    doc = con.execute(
        "SELECT d.id, d.filename, d.stored_path, i.item_id FROM documents d "
        "LEFT JOIN item_documents i ON i.document_id = d.id WHERE d.id=?",
        (doc_id,)).fetchone()
    if doc is None or not doc["item_id"]:
        return None                    # unattached: nothing to name it after
    item = con.execute("SELECT ref FROM items WHERE id=?", (doc["item_id"],)).fetchone()
    if item is None or not item["ref"]:
        return None

    from .extract import reconcile
    fields = reconcile.resolve(con, doc["item_id"])
    ext = "".join(c for c in str(doc["filename"] or "")[-8:] if c.isalnum() or c == ".")
    ext = ext[ext.rfind("."):].lower() if "." in ext else ""

    # A ticket belongs to a passenger; a hotel booking belongs to a hotel. Both
    # can name a person, and only one of them means it.
    kind = con.execute("SELECT kind FROM items WHERE id=?",
                       (doc["item_id"],)).fetchone()["kind"]
    provider = _provider_slug(str(fields.get("provider", {}).get("value", "") or ""))
    if kind == "transport":
        tag = _person_token(con, doc_id, doc["item_id"]) or provider
    else:
        tag = provider or _person_token(con, doc_id, doc["item_id"])
    if not tag:
        stem = str(doc["filename"] or "")
        stem = stem[:stem.rfind(".")] if "." in stem else stem
        tag = slug(stem)
    if not tag:
        return None
    return f"{item['ref']}_{tag}{ext}"


def apply(con: sqlite3.Connection, trip_id: int) -> list[tuple[str, str]]:
    """Rename every document on a trip that has an obvious name. Returns the
    (old, new) pairs actually changed.

    Collisions get a numeric suffix rather than overwriting: two passes for the
    same person on the same flight is unusual but not impossible, and silently
    presenting them as one file would hide a document.
    """
    changed: list[tuple[str, str]] = []
    rows = con.execute("SELECT id, filename FROM documents WHERE trip_id=? ORDER BY id",
                       (trip_id,)).fetchall()

    # Every desired name is computed BEFORE any is assigned. Numbering as we go
    # let a name freed by one rename be taken by the next, so a run of three
    # came out as -2 and -4 with no -3 — which reads as a lost file.
    wanted = {row["id"]: suggest(con, row["id"]) for row in rows}
    groups: dict[str, list[int]] = {}
    for row in rows:
        if wanted[row["id"]]:
            groups.setdefault(wanted[row["id"]], []).append(row["id"])

    final: dict[int, str] = {}
    for name, ids in groups.items():
        stem, _, ext = name.rpartition(".")
        for n, doc_id in enumerate(sorted(ids), start=1):
            final[doc_id] = name if n == 1 else (
                f"{stem}-{n}.{ext}" if stem else f"{name}-{n}")

    for row in rows:
        candidate = final.get(row["id"])
        if not candidate or candidate == row["filename"]:
            continue
        con.execute("UPDATE documents SET filename=? WHERE id=?",
                    (candidate, row["id"]))
        changed.append((row["filename"], candidate))
    if changed:
        con.commit()
    return changed
