"""Path B — LLM extraction.

A peer of the deterministic path, not a fallback. Roughly half of what a family
actually receives (Ryanair, Booking.com, restaurant confirmations, a note typed
into the share sheet) has no machine-readable artifact at all, so this path is
the only one that ever sees those.

Every call goes through HMC's AI gateway (`app/hmai.py`, contract 2.19 and 2.20): the app names
the purpose `text.extract` and the document, and HMC picks the model, holds the provider's key,
climbs its ladder and meters the call. This module holds no key and no provider request. Whether
the model is local or hosted is the household's choice in HMC, per purpose, never a switch here.

Determinism matters more than eloquence here: the schema generated from the shared field
vocabulary goes in the prompt (the gateway carries a prompt, not a provider's schema option),
and the answer is JSON with no prose. The model is doing structured reading, not writing.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

from .. import hmai
from ..model import ExtractedItem, KINDS, collapse_passengers, json_schema

log = logging.getLogger(__name__)

# Prose is inherently less trustworthy than a signed barcode, and this number is
# what makes the deterministic path win a disagreement automatically.
CONFIDENCE = 0.6

SYSTEM = """You extract travel bookings from documents into structured JSON.

Rules:
- Transcribe only what the document states. Never infer, complete or correct a value.
- If a value is absent, use null. A null is always better than a guess.
- Dates and times are local wall-clock: "2026-08-21T13:30:00", no UTC offset.
  Put the IANA zone in the *_tz field only if the document makes it unambiguous
  (a named city or station is enough; a bare time is not).
- Years: if a document shows a day and month without a year, use the year that
  makes the trip coherent with the other dates present, and only then.
- One array entry per distinct real-world booking. A ticket listing five
  passengers with individual seats is five entries.
- Copy identifiers exactly as printed, including separators and leading zeros.

Field mapping — these are the ones that go wrong most often:
- A hotel, apartment, restaurant or museum name goes in `place_name`, NEVER in
  `address`. `address` is the street address alone.
- Check-in is `start_local` and check-out is `end_local`. So are departure and
  arrival. `valid_from` and `valid_until` are ONLY for identity documents such
  as a passport or visa — never for the dates of a stay or a journey.
- Party descriptions such as "3 adults, 2 children (4 and 6 years old)" go in
  `guests`, copied as written.
- A door code, PIN or lockbox code goes in `access_code`.
- Each field lists the item kinds it applies to. Never set a field on a kind it
  does not apply to; leave it null instead.
"""


@dataclass
class LLMResult:
    items: list[ExtractedItem]
    raw: str
    engine: str
    error: str | None = None
    duration_ms: int = 0
    off: bool = False       # the gateway says the purpose is off: nothing was read, nothing is recorded


def _parse(content: str) -> list[ExtractedItem]:
    """Tolerate a model wrapping JSON in prose or a fenced block.

    Local models do this often enough that failing the whole extraction over a
    stray ``` would throw away a good read.
    """
    s = content.strip()
    if s.startswith("```"):
        s = s.split("```")[1] if "```" in s[3:] else s[3:]
        s = s.split("\n", 1)[1] if "\n" in s else s
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1:
        return []
    try:
        data = json.loads(s[start:end + 1])
    except json.JSONDecodeError:
        return []
    out = []
    for raw in data.get("items", []):
        if not isinstance(raw, dict):
            continue
        kind = str(raw.pop("kind", "")).lower()
        if kind not in KINDS:
            continue
        out.append(ExtractedItem(kind, raw, CONFIDENCE).clean())
    # Same granularity as path A, so a merge is not mistaken for a conflict.
    return collapse_passengers(out)


CLASSIFY_SYSTEM = """You identify what kinds of travel record a document contains.

Answer with JSON only: {"kinds": [...]} using only these values:
  transport - a journey: flight, train, bus, ferry, car hire
  lodging   - somewhere to sleep: hotel, apartment, hostel, B&B
  activity  - a booked thing to do: restaurant, museum, tour, event
  wish      - somewhere someone wants to go, not booked
  docref    - an identity document reference: passport, visa, insurance

List every kind genuinely present. Most documents contain exactly one.
"""


def gateway() -> hmai.Gateway:
    """The client of HMC's gateway, from the two variables the app already reads for App state
    (HMTRIP_HMC_URL, HMTRIP_HMC_APP_KEY). Made per call: it holds nothing but the two values."""
    try:
        return hmai.from_env("HMTRIP")
    except KeyError:
        raise hmai.Unavailable("HMC is not configured (HMTRIP_HMC_URL, HMTRIP_HMC_APP_KEY)") from None


def classify(text: str, job: str) -> set[str]:
    """First pass: what is in this document?

    Cheap (a handful of output tokens) and it is what lets the extraction pass
    run against a narrowed schema. On an answer that is not usable we fall back to
    the full schema rather than guessing — a wrong narrowing would silently drop
    real fields. A purpose that is off, a refusal or an unreachable HMC is raised:
    the extraction call that follows would meet the same.
    """
    schema = {"type": "object", "properties": {"kinds": {
        "type": "array", "items": {"type": "string", "enum": list(KINDS)}}},
        "required": ["kinds"]}
    prompt = ("List the kinds present.\n\nRespond with JSON matching this schema:\n"
              f"{json.dumps(schema)}\n\n--- DOCUMENT ---\n{text[:6000]}\n--- END ---")
    try:
        r = gateway().run("text.extract", {"system": CLASSIFY_SYSTEM, "prompt": prompt,
                                           "format": "json"}, job)
        data = json.loads(r["output"])
        return {k for k in data.get("kinds", []) if k in KINDS}
    except (hmai.Unusable, hmai.LadderEnd, ValueError, AttributeError):
        return set()


def _user_prompt(text: str, hint: str | None, kinds: set[str] | None) -> str:
    head = f"Filename hint: {hint}\n\n" if hint else ""
    schema = json.dumps(json_schema(kinds))
    return (f"{head}Extract every travel booking from the document text below.\n"
            f"Respond with one JSON object matching this JSON Schema. No commentary.\n"
            f"{schema}\n\n"
            f"--- DOCUMENT ---\n{text[:24000]}\n--- END ---")


def _check(r: dict) -> str:
    """The app's own rule for a usable answer, beyond the gateway's (not empty, not cut, JSON):
    an object with an `items` list, and where it lists anything, at least one of a known kind.
    Empty is a legitimate reading (a document with no booking). A reply that fails goes up the
    ladder to a stronger model."""
    try:
        data = json.loads(r["output"])
    except ValueError:
        return "not JSON"
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return "no items list"
    if items and not any(isinstance(i, dict) and str(i.get("kind", "")).lower() in KINDS
                         for i in items):
        return "no item has a known kind"
    return ""


def extract(text: str, hint: str | None = None, job: str = "",
            two_pass: bool = True) -> LLMResult:
    """Read the bookings in `text`. `job` names the work item (the document's hash, the note's id):
    HMC meters its calls as one item and keeps its ladder state under it."""
    job = job or "text"
    if not text or not text.strip():
        return LLMResult([], "", "", "no text to extract from")
    t0 = time.monotonic()

    def ms() -> int:
        return int((time.monotonic() - t0) * 1000)
    try:
        # Two passes. The classification is small and fast, and narrowing the
        # extraction schema to the kinds actually present is what stops a small
        # model reaching for a plausible-looking wrong field.
        kinds = classify(text, job) if two_pass else set()
        got = gateway().climb(
            "text.extract",
            {"system": SYSTEM, "prompt": _user_prompt(text, hint, kinds or None), "format": "json"},
            job, _check)
    except hmai.NoModel:
        return LLMResult([], "", "", None, ms(), off=True)
    except hmai.Error as e:           # refused, unreachable, or a ladder with nothing usable
        if isinstance(e, hmai.Refused):
            log.warning("HMC refused the gateway call: %s", e)
        return LLMResult([], "", "", f"{type(e).__name__}: {e}", ms())
    r = got["answer"]
    if r is None:
        return LLMResult([], "", "", got["why"] or "no usable answer", ms())
    return LLMResult(_parse(r["output"]), r["output"], r["model"], None, ms())
