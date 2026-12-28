"""Answering questions about a trip: fields first, documents second.

"Does the second apartment have a washing machine" and "when is my flight
tomorrow" are the two shapes real questions take, and they want different
machinery. The first is a **field lookup** — which is why amenities became
fields rather than sentences in `notes`. The second is a **filter over records**
by kind and date. Neither needs a language model to find the answer; both need
one to understand the question, and only sometimes.

So retrieval is ours and phrasing is the model's:

1. **Resolve the subject.** A handle (`apt2`), an ordinal ("the second
   apartment"), a kind ("flight"), or a date ("tomorrow") narrows the trip to a
   few records. Ordinals are free here because handles are already numbered per
   kind — "the second apartment" *is* apt2.
2. **Answer from fields if a field answers it.** A washing machine is a field on
   a record; if it is set, the answer is that value and nothing else is
   consulted. This path costs nothing and cannot hallucinate.
3. **Otherwise search the documents.** Every document keeps its extracted text,
   so the passages around the question's own words are retrievable without an
   index or embeddings — on a family trip the corpus is a hundred documents, not
   a hundred thousand.
4. **Hand what was found to the model.** It sees the records and the passages
   and nothing else, and is told to say so when the answer is not there. With no
   model configured the structured answer still stands on its own.

**It never answers from general knowledge.** A confident sentence about a hotel
that this trip's documents do not support is worse than "I could not find that",
because it is indistinguishable from a real answer.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import people, timeline
from .model import LODGING, TRANSPORT

log = logging.getLogger(__name__)

# Words that point at a field. Deliberately a small hand-written table rather
# than anything clever: these are the questions people actually ask about a
# booking, and a wrong guess here answers about the wrong thing entirely.
FIELD_WORDS: list[tuple[tuple[str, ...], str]] = [
    (("washing machine", "washer", "laundry", "стиральн", "прачечн"), "washing_machine"),
    (("air conditioning", "aircon", "air-con", " ac ", "climate", "кондиционер"),
     "air_conditioning"),
    (("kitchen", "kitchenette", "кухн"), "kitchen"),
    (("wifi", "wi-fi", "wlan", "internet", "вайфай", "интернет"), "wifi"),
    (("luggage", "baggage", "suitcase", "bag", "багаж", "чемодан"), "luggage"),
    (("door code", "access code", "pin", "keybox", "код двери", "код от двери"),
     "access_code"),
    (("address", "where is", "адрес"), "address"),
    (("phone", "telephone", "телефон"), "phone"),
    (("confirmation", "booking reference", "pnr", "бронь", "номер брони"), "confirmation"),
    (("seat", "место"), "seats"),
    (("coach", "carriage", "вагон"), "coach"),
    (("price", "cost", "how much", "цена", "стоимость"), "price"),
    (("check in", "check-in", "заселение"), "start_local"),
    (("check out", "check-out", "выселение"), "end_local"),
]

KIND_WORDS: list[tuple[tuple[str, ...], str, str]] = [
    (("flight", "plane", "fly", "рейс", "самол", "лет"), TRANSPORT, "flight"),
    (("train", "поезд"), TRANSPORT, "train"),
    (("taxi", "такси"), TRANSPORT, "taxi"),
    (("apartment", "flat", "apt", "квартир", "апартамент"), LODGING, ""),
    (("hotel", "отел", "гостиниц"), LODGING, ""),
    (("stay", "accommodation", "прожив", "ночл"), LODGING, ""),
]

ORDINALS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "last": -1,
    "перв": 1, "втор": 2, "трет": 3, "четверт": 4, "пят": 5, "последн": -1,
}


@dataclass
class Answer:
    text: str
    refs: list[str] = field(default_factory=list)
    source: str = "none"          # fields | documents | model | none


def _fold(text: str) -> str:
    out = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in out if not unicodedata.combining(c))


def _wanted_fields(q: str) -> list[str]:
    padded = f" {q} "
    return [name for words, name in FIELD_WORDS if any(w in padded for w in words)]


def _wanted_kinds(q: str) -> list[tuple[str, str]]:
    return [(kind, mode) for words, kind, mode in KIND_WORDS if any(w in q for w in words)]


def _wanted_day(q: str, today: date) -> date | None:
    if "tomorrow" in q or "завтра" in q:
        return today + timedelta(days=1)
    if "today" in q or "сегодня" in q or "tonight" in q:
        return today
    if "yesterday" in q or "вчера" in q:
        return today - timedelta(days=1)
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", q)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _subject(entries, q: str, today: date):
    """The records a question is about, narrowed as far as the words allow."""
    folded = _fold(q)

    # A handle is decisive: nothing else can mean apt2.
    named = [e for e in entries if e.ref and re.search(rf"\b{re.escape(e.ref)}\b", folded)]
    if named:
        return named

    kinds = _wanted_kinds(folded)
    pool = entries
    if kinds:
        pool = [e for e in entries
                if any(e.kind == kind and
                       (not mode or _fold(str(e.fields.get("mode", {}).get("value", ""))) == mode)
                       for kind, mode in kinds)]
    day = _wanted_day(folded, today)
    if day:
        dated = [e for e in pool if e.start and e.start.date() == day]
        # A stay spanning the day counts as being "on" it, which is what
        # someone asking "where are we staying tomorrow" means.
        dated += [e for e in pool if e.kind == LODGING and e.start and e.end
                  and e.start.date() <= day < e.end.date() and e not in dated]
        pool = dated
    elif kinds:
        # "when is my flight" with no day: the next one from now is the answer
        # people mean, not the whole list.
        upcoming = [e for e in pool if e.start and e.start.date() >= today]
        if upcoming:
            pool = upcoming[:3]

    for word, n in ORDINALS.items():
        if re.search(rf"\b{word}", folded) and kinds:
            ordered = [e for e in (pool or entries) if e.kind == kinds[0][0]]
            if ordered:
                return [ordered[-1] if n == -1 else ordered[min(n, len(ordered)) - 1]]
    return pool


def _value(e, name: str) -> str:
    return str(e.fields.get(name, {}).get("value", "") or "")


def _describe(e, con: sqlite3.Connection) -> str:
    """One record, flattened to text a model can read and a person can check."""
    bits = [f"{e.ref or 'record'} ({e.kind})", e.title]
    if e.start:
        bits.append(f"starts {e.start:%Y-%m-%d %H:%M}")
    if e.end:
        bits.append(f"ends {e.end:%Y-%m-%d %H:%M}")
    for name, value in sorted(e.fields.items()):
        raw = value.get("value")
        if raw in (None, "") or name in ("start_local", "end_local"):
            continue
        if name.endswith(("_lat", "_lng")) or name in ("lat", "lng"):
            continue
        bits.append(f"{name}: {raw}")
    who = people.label(people.for_item(con, e.item_id))
    if who:
        bits.append(f"travellers: {who}")
    return " · ".join(str(b) for b in bits if b)


def _passages(con: sqlite3.Connection, trip_id: int, q: str, limit: int = 4
              ) -> list[tuple[str, str]]:
    """Windows of document text around the question's own words.

    No index and no embeddings: a family trip is a hundred documents, and the
    honest answer to "does this need a vector database" is no.

    Returns (filename, snippet, document id). The id is what lets a search hit
    be tapped: a passage that cannot take you to the thing it came from is a
    quotation, not a result.
    """
    terms = [t for t in re.split(r"\W+", _fold(q)) if len(t) > 3]
    if not terms:
        return []
    scored: list[tuple[int, str, str, int]] = []
    for row in con.execute(
            "SELECT id, filename, text_cache FROM documents WHERE trip_id=? "
            "AND text_cache IS NOT NULL", (trip_id,)).fetchall():
        text = row["text_cache"] or ""
        folded = _fold(text)
        best, where = 0, 0
        for m in re.finditer("|".join(re.escape(t) for t in terms), folded):
            window = folded[max(0, m.start() - 200):m.start() + 200]
            hits = sum(window.count(t) for t in terms)
            if hits > best:
                best, where = hits, m.start()
        if best:
            snippet = text[max(0, where - 200):where + 400].strip()
            scored.append((best, row["filename"], " ".join(snippet.split()), row["id"]))
    scored.sort(key=lambda x: -x[0])
    return [(name, snippet, doc_id) for _, name, snippet, doc_id in scored[:limit]]


def answer(con: sqlite3.Connection, trip_id: int, question: str, *,
           provider: str | None = None, today: date | None = None,
           lang: str = "en") -> Answer:
    question = " ".join(str(question or "").split())
    if not question:
        return Answer("", [], "none")
    today = today or date.today()
    entries = timeline.build(con, trip_id)
    subject = _subject(entries, question, today) or entries
    wanted = _wanted_fields(_fold(question))

    # --- fields ----------------------------------------------------------
    hits: list[tuple[str, str, str]] = []
    for e in subject:
        for name in wanted:
            value = _value(e, name)
            if value:
                hits.append((e.ref or "record", name, value))
    if hits and len(subject) <= 3:
        lines = [f"{ref}: {name.replace('_', ' ')} — {value}" for ref, name, value in hits]
        return Answer("\n".join(lines), sorted({h[0] for h in hits}), "fields")

    # A "when" question about one record needs no model either.
    if not wanted and len(subject) <= 3 and any(e.start for e in subject) and \
            re.search(r"\bwhen\b|\bwhat time\b|когда|во сколько", _fold(question)):
        lines = []
        for e in subject:
            if e.start:
                lines.append(f"{e.ref or 'record'}: {e.title} — {e.start:%a %d %b %H:%M}")
        if lines:
            return Answer("\n".join(lines), [e.ref for e in subject if e.ref], "fields")

    # --- documents -------------------------------------------------------
    passages = _passages(con, trip_id, question)
    if provider:
        context = [_describe(e, con) for e in subject[:8]]
        context += [f"document {name}: {snippet}" for name, snippet, _ in passages]
        got = _model_answer(con, trip_id, question, context, lang,
                            [e.ref for e in subject[:8] if e.ref])
        if got is not None:
            return got
    # No model, or the purpose is off in HMC: the structured answer stands on its own.
    if passages:
        name, snippet, _ = passages[0]
        return Answer(f"{name}: …{snippet[:400]}…", [], "documents")
    return Answer("", [], "none")


SYSTEM = (
    "You answer questions about one family's trip using ONLY the records and "
    "document extracts provided. If the answer is not in them, say plainly that "
    "the trip's documents do not say — never answer from general knowledge, and "
    "never guess a time, a code or an address. Be short: one or two sentences. "
    "Refer to records by their handle (apt2, train1) where it helps."
)


# The model is told the language by name: a code ("de") is read as a token, not
# as an instruction. A language added as a file only (HMTRIP_I18N_DIR) is not
# here and gets English, which is the interface's own fallback.
ANSWER_IN = {"en": "English", "ru": "Russian", "de": "German"}


def _model_answer(con: sqlite3.Connection, trip_id: int, question: str, context: list[str],
                  lang: str, refs: list[str]) -> Answer | None:
    """The `text.ask` purpose through HMC's gateway (app/hmai.py, contract 2.19): HMC picks the
    model and holds its key. None when the purpose is off there, so the caller answers as it does
    with no model. The job is the question on this trip: asking it again is the same item."""
    from . import hmai
    from .extract.llm import gateway
    body = ("Question: " + question + "\n\nTrip records and document extracts:\n"
            + "\n".join(f"- {c}" for c in context if c))
    system = SYSTEM + f" Answer in {ANSWER_IN.get(lang, 'English')}."
    job = f"ask:{trip_id}:{hashlib.sha256(question.encode()).hexdigest()[:32]}"
    try:
        r = gateway().run("text.ask", {"system": system, "prompt": body, "format": "text"}, job)
    except hmai.NoModel:
        return None
    except hmai.Error as e:
        if isinstance(e, hmai.Refused):
            log.warning("HMC refused the gateway call: %s", e)
        return Answer(f"(the model could not be reached: {type(e).__name__})", refs, "none")
    text = (r.get("output") or "").strip()
    return Answer(text, refs, "model") if text else Answer("", refs, "none")


@dataclass
class Hit:
    """One search result, and where tapping it goes.

    `item_id` is the timeline entry to land on — the whole point of a result
    being tappable. `doc_id` is the fallback for a document belonging to no
    record. `dupe` marks a passage from a file that is already listed inside a
    record we are showing anyway.
    """
    kind: str
    title: str
    snippet: str
    item_id: int | None = None
    doc_id: int | None = None
    dupe: bool = False
    note_id: int | None = None


def search(con: sqlite3.Connection, trip_id: int, q: str,
           limit: int = 12) -> list[tuple[str, str, str]]:
    """Plain search over the trip: its records AND the text inside its documents.

    Separate from `answer()` on purpose. Asking a model a question is a
    different act from looking something up — it costs a round trip to a third
    party, it can be wrong in a fluent and convincing way, and it is the wrong
    tool for "which file said Málaga". This returns what matched and where, and
    the reader decides.

    It reuses `_passages`, which is why PDF text is included for free: every
    document already keeps its extracted text (`documents.text_cache`), so the
    windows around the search words are retrievable with no index, no
    embeddings and no network. A family trip is a hundred documents.

    Returns a Hit per match, carrying where tapping it should land: the
    timeline entry itself. A document that is attached to a record leads to
    THAT RECORD rather than to the file — the record is where the fact lives in
    context, with its times, its people and the file still one tap further. A
    loose document leads to the file, because there is nowhere else to go.
    """
    q = " ".join(str(q or "").split())
    if not q:
        return []
    folded = _fold(q)
    terms = [t for t in re.split(r"\W+", folded) if len(t) > 1]
    out: list[Hit] = []

    # Records first: a handle or a place is what people search for, and it is
    # the answer itself rather than a passage that mentions it.
    for e in timeline.build(con, trip_id):
        hay = _fold(" ".join(str(x) for x in (
            e.ref or "", e.title or "", _describe(e, con))))
        if terms and any(t in hay for t in terms):
            out.append(Hit("record", e.ref or (e.title or ""), _describe(e, con),
                           item_id=e.item_id))
        if len(out) >= limit:
            break

    # …then inside the documents, which is the half a timeline cannot answer.
    seen = {h.item_id for h in out}
    for name, snippet, doc_id in _passages(con, trip_id, q, limit=limit):
        row = con.execute(
            "SELECT item_id FROM item_documents WHERE document_id=?", (doc_id,)).fetchone()
        item_id = row["item_id"] if row else None
        # A document already reached through its own record is not a second
        # result: the file is listed inside that card.
        out.append(Hit("document", name, snippet, item_id=item_id, doc_id=doc_id,
                       dupe=item_id in seen))
    # A scan with no text in it is still found by its name.
    found = {h.doc_id for h in out if h.doc_id}
    for row in con.execute("SELECT d.id, d.filename, min(i.item_id) AS item_id FROM documents d "
                           "LEFT JOIN item_documents i ON i.document_id=d.id WHERE d.trip_id=? "
                           "GROUP BY d.id ORDER BY d.id", (trip_id,)):
        if row["id"] not in found and terms and any(t in _fold(row["filename"]) for t in terms):
            out.append(Hit("document", row["filename"], "", item_id=row["item_id"], doc_id=row["id"],
                           dupe=row["item_id"] in seen))
    # What somebody wrote down themselves. A note on a booking opens that booking.
    for row in con.execute("SELECT id, item_id, body, created_at FROM notes WHERE trip_id=? ORDER BY id", (trip_id,)):
        if terms and any(t in _fold(row["body"]) for t in terms):
            out.append(Hit("note", str(row["created_at"])[:10], " ".join(row["body"].split())[:160],
                           item_id=row["item_id"], note_id=row["id"]))
    return [h for h in out if not h.dupe][:limit]
