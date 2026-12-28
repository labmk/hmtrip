"""Canonical field vocabulary and the shape both extraction paths must produce.

The vocabulary is deliberately explicit rather than free-form. Both paths — the
deterministic extractor and the LLM — emit the *same* field names, which is what
makes reconciliation a per-field comparison rather than a schema translation
exercise. It is also what the LLM's JSON schema is generated from, so the model
is physically unable to invent a field name we do not understand.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

TRANSPORT = "transport"
LODGING = "lodging"
ACTIVITY = "activity"
WISH = "wish"
DOCREF = "docref"

KINDS = (TRANSPORT, LODGING, ACTIVITY, WISH, DOCREF)

# field -> human description. The description is not decoration: it is fed to the
# LLM verbatim as the property description, so ambiguity here becomes bad data.
FIELDS: dict[str, dict[str, Any]] = {
    # --- universal -------------------------------------------------------
    "title":        {"type": "string", "kinds": "*", "desc": "Short human label for the item."},
    "confirmation": {"type": "string", "kinds": "*", "desc": "Booking/confirmation/reference number as printed."},
    "provider":     {"type": "string", "kinds": "*", "desc": "Company providing the service (airline, rail operator, hotel chain, platform)."},
    "price":        {"type": "string", "kinds": "*", "desc": "Total price including currency symbol or code, as printed."},
    "notes":        {"type": "string", "kinds": "*", "desc": "Anything important that does not fit another field."},
    "phone":        {"type": "string", "kinds": "*", "desc": "Contact phone number as printed."},

    # --- time ------------------------------------------------------------
    # Local wall-clock plus IANA zone, never a bare UTC instant: a traveller
    # reads "13:30 from Chamartin", and collapsing that to UTC makes every
    # display re-derive something we were told directly.
    "start_local":  {"type": "string", "kinds": "*", "desc": "Start as local wall-clock ISO 8601 without offset, e.g. 2026-08-21T13:30:00. Departure for transport, check-in for lodging."},
    "start_tz":     {"type": "string", "kinds": "*", "desc": "IANA timezone for start_local, e.g. Europe/Madrid."},
    "end_local":    {"type": "string", "kinds": "*", "desc": "End as local wall-clock ISO 8601 without offset. Arrival for transport, check-out for lodging."},
    "end_tz":       {"type": "string", "kinds": "*", "desc": "IANA timezone for end_local."},

    # --- transport -------------------------------------------------------
    "mode":         {"type": "string", "kinds": "transport", "desc": "One of: train, flight, bus, ferry, car."},
    "number":       {"type": "string", "kinds": "transport", "desc": "Service number, e.g. train 06132 or flight FR1234."},
    "from_name":    {"type": "string", "kinds": "transport", "desc": "Departure place name as printed."},
    "from_code":    {"type": "string", "kinds": "transport", "desc": "Departure station/airport code, e.g. uic:7117000 or iata:AGP."},
    "from_lat":     {"type": "number", "kinds": "transport", "desc": "Departure latitude in decimal degrees."},
    "from_lng":     {"type": "number", "kinds": "transport", "desc": "Departure longitude in decimal degrees."},
    "to_name":      {"type": "string", "kinds": "transport", "desc": "Arrival place name as printed."},
    "to_code":      {"type": "string", "kinds": "transport", "desc": "Arrival station/airport code."},
    "to_lat":       {"type": "number", "kinds": "transport", "desc": "Arrival latitude in decimal degrees."},
    "to_lng":       {"type": "number", "kinds": "transport", "desc": "Arrival longitude in decimal degrees."},
    # Per-passenger values as extracted. Both paths emit one entry per traveller
    # and `collapse_passengers` folds them into the booking-level lists below —
    # five people on one train is one booking, not five bookings.
    "seat":         {"type": "string", "kinds": "transport", "desc": "Seat number for THIS passenger, e.g. 10D."},
    "coach":        {"type": "string", "kinds": "transport", "desc": "Coach/carriage/section, e.g. 005."},
    "ticket_number": {"type": "string", "kinds": "transport", "desc": "Ticket number for THIS passenger."},
    # Booking-level aggregates, produced by collapsing the above.
    "seats":        {"type": "array", "kinds": "transport", "desc": "All seats on this booking, e.g. ['09C','10C']."},
    "ticket_numbers": {"type": "array", "kinds": "transport", "desc": "All ticket numbers on this booking."},
    "party_size":   {"type": "number", "kinds": "transport", "desc": "Number of travellers on this booking."},
    "passenger":    {"type": "string", "kinds": "transport", "desc": "Passenger name this item belongs to, if stated."},
    # Who is on this booking. Asked of the model explicitly because the operator
    # wants people mapped onto the timeline, and only some documents name them:
    # a flight manifest does, a Renfe ticket gives seats and no names at all.
    "persons":      {"type": "array", "desc": "Full names of every traveller on this booking, in the same order as `seats` if both are shown."},

    # --- place (lodging / activity / wish) --------------------------------
    "place_name":   {"type": "string", "kinds": "lodging, activity, wish", "desc": "Name of the hotel, apartment, restaurant, museum or attraction."},
    "address":      {"type": "string", "kinds": "lodging, activity, wish", "desc": "Full street address as printed."},
    "lat":          {"type": "number", "kinds": "lodging, activity, wish", "desc": "Latitude in decimal degrees."},
    "lng":          {"type": "number", "kinds": "lodging, activity, wish", "desc": "Longitude in decimal degrees."},
    "guests":       {"type": "string", "kinds": "lodging", "desc": "Party description as printed, e.g. '3 adults, 2 children (4 and 6 years old)'."},
    "access_code":  {"type": "string", "kinds": "lodging", "desc": "PIN, door code or similar access credential."},
    # Amenities as their own fields rather than buried in `notes`. The point is
    # answerable questions: "does the second apartment have a washing machine"
    # has to resolve against a field, not against a paragraph that may or may
    # not mention one. An absent field means the document did not say — which
    # is NOT the same as "no", and the UI must not render it as one.
    "air_conditioning": {"type": "string", "kinds": "lodging", "desc": "Air conditioning, as stated: 'yes', 'no', or a short phrase like 'in bedrooms only'. Omit entirely if the document does not mention it."},
    "washing_machine":  {"type": "string", "kinds": "lodging", "desc": "Washing machine, as stated: 'yes', 'no', or a short phrase like 'shared, in basement'. Omit entirely if not mentioned."},
    "kitchen":      {"type": "string", "kinds": "lodging", "desc": "Kitchen or kitchenette, as stated. Omit if not mentioned."},
    "wifi":         {"type": "string", "kinds": "lodging", "desc": "Wi-Fi, as stated — including the network name or password if the document gives them. Omit if not mentioned."},

    # --- allowances -------------------------------------------------------
    "luggage":      {"type": "string", "kinds": "transport", "desc": "Baggage allowance exactly as printed, e.g. '1 x 20kg checked + 1 cabin bag 10kg' or 'priority & 2 cabin bags'. Omit if not stated."},

    # --- document reference ----------------------------------------------
    # Trip-scoped only. Deliberately NOT an identity-document vault: passports
    # live in Vaultwarden. This exists so a note like "passport 12345678 expires
    # 2029-04-01" stays attached to the trip that needs it.
    "doc_kind":     {"type": "string", "kinds": "docref", "desc": "Kind of document referenced, e.g. passport, visa, insurance, driving licence."},
    "doc_number":   {"type": "string", "kinds": "docref", "desc": "Document number exactly as written."},
    "doc_holder":   {"type": "string", "kinds": "docref", "desc": "Person the document belongs to."},
    # Named with the doc_ prefix on purpose. As `valid_from`/`valid_until` the
    # model repeatedly used them for a hotel stay's check-in and check-out — a
    # stay does read as something with a validity period — even when the prompt
    # forbade it explicitly. Grouping them with the other doc_ fields fixed it
    # where instruction alone did not: the name carries the scope.
    "doc_valid_from":   {"type": "string", "kinds": "docref", "desc": "Passport/visa validity START as ISO date. Never a stay or journey."},
    "doc_valid_until":  {"type": "string", "kinds": "docref", "desc": "Passport/visa EXPIRY as ISO date. Never a stay or journey."},
}

# Fields that identify an item across the two paths. Two extractions agreeing on
# these are the same real-world thing and must merge rather than duplicate.
DEDUP_FIELDS = {
    # Seat and ticket number are deliberately ABSENT: including them made every
    # passenger a separate booking, so a family of five appeared as five
    # identical-looking rows differing only in a field the UI never showed.
    TRANSPORT: ("mode", "number", "start_local"),
    # `address` first: it is the field that survives OCR damage to a property
    # name, and two records for the same stay must collapse.
    LODGING:   ("address", "start_local"),
    ACTIVITY:  ("place_name", "start_local"),
    WISH:      ("place_name",),
    DOCREF:    ("doc_kind", "doc_number", "doc_holder"),
}


# Words that carry no identifying signal in an address and vary between sources.
_ADDRESS_NOISE = {
    "street", "st", "calle", "c", "avenida", "avda", "av", "via", "carrer",
    "road", "rd", "strasse", "str", "platz", "plaza", "pl", "spain", "espana",
    "italy", "italia", "germany", "deutschland", "france", "portugal",
    "district", "distrito", "centro", "center", "centre", "apartment",
    "apartamento", "apartamentos", "apt", "flat", "floor", "piso", "no", "num",
}


def no_time_of_day(value: Any) -> bool:
    """Does this moment carry a date but no time?

    Two spellings, and only knowing the first cost us a live bug. A bare date
    (`2026-08-08`) is the obvious one. **Midnight is the other**: an extractor
    that must emit a timestamp writes `2026-08-08T00:00:00` for a reading that
    knew only the day, and that string defeats every rule written against the
    first spelling. It is why the Paris museums merged correctly and still
    showed 00:00 afterwards — the surviving record then had both candidates on
    it, and the one that knew nothing won on a tie.

    Nothing in this corpus is scheduled for 00:00. A genuine midnight departure
    would lose to a timed reading of the same day, which is the trade being
    made deliberately: a wrong midnight is common and a real one is not.
    """
    text = str(value or "").strip()
    if len(text) == 10:
        return text[4] == "-" and text[7] == "-"
    return text[11:16] == "00:00"


def normalise_place(text: str) -> str:
    """Fold a place name or address to something comparable.

    Deliberately aggressive: accents stripped because OCR and transliteration
    both mangle them, generic address furniture dropped because it varies by
    source, and the remaining tokens sorted so word order does not matter. What
    survives is the distinctive part — a street name and a number, or the
    distinctive words of a property name.
    """
    import re
    import unicodedata
    folded = unicodedata.normalize("NFKD", str(text or ""))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", folded.lower()) if t]
    keep = [t for t in tokens if t not in _ADDRESS_NOISE and (len(t) > 1 or t.isdigit())]
    return " ".join(sorted(set(keep)))


@dataclass
class ExtractedItem:
    """One candidate item from one extraction path.

    `emit` exists for candidates that should be *identified* by a full field set
    but only *assert* part of it. The reference layer is the motivating case: it
    needs mode/number/seat to land on the right item, but must only claim the
    station name it actually derived. Without this it re-asserted every field it
    was handed and stole provenance for values it never produced — which showed
    up as `from_code` being attributed to a lookup table rather than the barcode.
    """
    kind: str
    fields: dict[str, Any] = dc_field(default_factory=dict)
    confidence: float = 0.5
    emit: set[str] | None = None

    def clean(self) -> "ExtractedItem":
        """Drop unknown fields and empty values.

        Unknown field names are discarded rather than stored: an LLM that
        hallucinates `departure_date_time` must not quietly create a column
        nothing reads. The loss is visible because the raw output is kept.
        """
        out = {}
        for k, v in self.fields.items():
            if k not in FIELDS:
                continue
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            if isinstance(v, (list, tuple)) and not v:
                continue
            out[k] = v.strip() if isinstance(v, str) else v
        self.fields = out
        return self

    def dedup_key(self) -> str:
        parts = [self.kind]
        for f in DEDUP_FIELDS.get(self.kind, ()):
            value = self.fields.get(f, "")
            if f in ("place_name", "address"):
                # Places are matched on a normalised form. OCR of a screenshot
                # turned "Oceanográfic" into "Oceanogräfic cono Ay", which is a
                # different string and therefore became a second apartment for
                # the same booking. The address survives that better than the
                # name, so it is preferred where present.
                value = normalise_place(self.fields.get("address") or value)
            elif f.endswith("_local") and self._identified_by_service():
                # A scheduled service is identified by its number and the DAY it
                # runs, never the minute. Two readings of one flight disagreed —
                # the wallet pass gave 11:45 and kitinerary only the date — so
                # the same Ryanair flight was filed twice, and the second copy
                # then reported the first one's neighbours as broken.
                #
                # Restricted to services with a number on purpose: an ad-hoc
                # transfer has no number, and collapsing to the day would merge
                # two taxis taken on the same afternoon into one.
                value = str(value)[:10]
            parts.append(str(value).lower())
        return "|".join(parts)

    def _identified_by_service(self) -> bool:
        return self.kind == TRANSPORT and bool(str(self.fields.get("number") or "").strip())


def collapse_passengers(items: list["ExtractedItem"]) -> list["ExtractedItem"]:
    """Fold per-passenger extractions into one booking carrying a seat list.

    Applied to BOTH paths so they agree on granularity before reconciliation —
    otherwise the deterministic path would offer five items and the LLM one, and
    every merge would look like a conflict.

    Single-passenger bookings are normalised the same way, so downstream code
    reads `seats` uniformly instead of branching on how many people travelled.
    """
    grouped: dict[str, list[ExtractedItem]] = {}
    passthrough: list[ExtractedItem] = []
    for it in items:
        if it.kind != TRANSPORT:
            passthrough.append(it)
            continue
        grouped.setdefault(it.dedup_key(), []).append(it)

    out: list[ExtractedItem] = []
    for group in grouped.values():
        merged: dict[str, Any] = {}
        seats: list[str] = []
        tickets: list[str] = []
        for it in group:
            for k, v in it.fields.items():
                if k == "seat":
                    label = f"{it.fields.get('coach')}/{v}" if it.fields.get("coach") else str(v)
                    if label not in seats:
                        seats.append(label)
                elif k == "ticket_number":
                    if str(v) not in tickets:
                        tickets.append(str(v))
                elif k == "persons":
                    merged.setdefault("persons", [])
                    for name in (v if isinstance(v, list) else [v]):
                        if name not in merged["persons"]:
                            merged["persons"].append(name)
                elif k not in merged:
                    merged[k] = v
        # Bare seat labels when every passenger shares one coach: "005/09C" five
        # times over is noise, and the coach is already its own field.
        coaches = {s.split("/")[0] for s in seats if "/" in s}
        if len(coaches) == 1:
            seats = [s.split("/", 1)[1] for s in seats]
        if seats:
            merged["seats"] = sorted(seats)
        if tickets:
            merged["ticket_numbers"] = sorted(tickets)
        if len(group) > 1:
            merged["party_size"] = len(group)
        out.append(ExtractedItem(TRANSPORT, merged,
                                 max(i.confidence for i in group)).clean())
    return out + passthrough


def fields_for(kinds: set[str] | None) -> list[str]:
    """Field names applicable to a set of item kinds (None = all)."""
    if not kinds:
        return list(FIELDS)
    out = []
    for name, spec in FIELDS.items():
        scope = spec.get("kinds", "*")
        if scope == "*" or any(k in scope for k in kinds):
            out.append(name)
    return out


def json_schema(kinds: set[str] | None = None) -> dict:
    """JSON schema handed to the LLM. Generated from FIELDS so the two paths
    can never drift apart in what they are allowed to say.

    `kinds` narrows the schema to the fields that can apply. This is not an
    optimisation, it is what makes a small local model usable: offered all 36
    fields at once, a 7B put a hotel name in `address`, its check-in dates in the
    passport-validity fields, and its confirmation number in `doc_number`.
    Removing inapplicable fields removes the wrong answer from the option set
    entirely, which works where instructions did not.
    """
    allowed = set(fields_for(kinds))
    props = {}
    for k, v in FIELDS.items():
        if k not in allowed:
            continue
        if k == "persons":
            # The one array the model DOES fill: names cannot be derived from
            # anything else, unlike seats which are collapsed from per-passenger
            # records.
            props[k] = {"type": ["array", "null"], "items": {"type": "string"},
                        "description": v["desc"]}
            continue
        if v["type"] == "array":
            # Aggregates are produced by collapse_passengers, never asked of the
            # model: a model listing seats itself tends to invent the missing
            # ones to make the list look complete.
            continue
        scope = v.get("kinds", "*")
        # The scope is prefixed onto the description because a flat schema is
        # what caused the first real path-B failure: offered all 30-odd fields at
        # once, a 7B model put a hotel's name in `address` and its check-in dates
        # in `valid_from`/`valid_until` — the identity-document fields. Naming the
        # applicable kinds inline is what stops semantically-adjacent fields from
        # looking equally valid.
        desc = v["desc"] if scope == "*" else f"[{scope} only] {v['desc']}"
        props[k] = {"type": [v["type"], "null"], "description": desc}
    props["kind"] = {"type": "string", "enum": sorted(kinds) if kinds else list(KINDS),
                     "description": "What sort of thing this is."}
    return {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "description": (
                    "One entry per distinct real-world booking. A ticket for five "
                    "passengers is five entries if per-passenger seats or ticket "
                    "numbers are shown, otherwise one."
                ),
                # EVERY property is required, and every one is nullable. With
                # grammar-constrained decoding an optional field is simply never
                # emitted — the model takes the cheapest path and returns three
                # fields out of twenty. Requiring them forces a decision on each,
                # and `null` remains available for "not stated". Recall went from
                # 3 fields to the full set on the lodging fixture.
                "items": {"type": "object", "properties": props,
                          "required": sorted(props)},
            }
        },
        "required": ["items"],
    }
