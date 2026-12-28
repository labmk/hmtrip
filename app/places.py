"""Saying where you are in the words a person would use.

A timeline reads "Málaga-Costa del Sol Airport → Apartamentos El Marqués -
Málaga Centro Histórico", which is correct and says one thing twice. A day
header has room for "Málaga → Madrid" and nothing more, so this reduces a place
to its city.

Two sources, in order: the **reference data**, which knows that iata:AGP is
Málaga — the airport's own name does not contain it in any parseable way — and
failing that a **text reduction** of the name itself. The reduction is a
heuristic and is allowed to be: the cost of "Madrid Atocha" where "Madrid" was
wanted is a slightly long header, not a wrong one.
"""
from __future__ import annotations

import re

# Words that describe the kind of place rather than the place. Stripped from
# the end of a name, where they always sit.
_QUALIFIERS = re.compile(
    r"\b(airport|aeropuerto|aeroport|aeroporto|flughafen|airfield|international|"
    r"terminal|bahnhof|hauptbahnhof|hbf|station|estaci[oó]n|stazione|gare|"
    r"centraal|central|centrale|city|district|centro|hist[oó]rico|"
    r"parkway|interchange)\b", re.I)

# A separator means the tail is a qualifier of the head: "Madrid-Chamartín" is
# in Madrid, "Salamanca District – Retiro Park" is Salamanca.
_SPLIT = re.compile(r"\s*[-–—/,(]\s*")

# Cities whose name really is two words. Without this "New York Penn" reduces
# to "New".
def _fold(text: str) -> str:
    import unicodedata
    out = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in out if not unicodedata.combining(c)).strip()


# Countries as they appear at the end of a printed address. Not exhaustive on
# purpose: an unknown one is simply treated as the city, which is what a
# one-line address means anyway.
COUNTRIES = {
    "spain", "espana", "españa", "germany", "deutschland", "france", "italy",
    "italia", "portugal", "netherlands", "nederland", "belgium", "belgique",
    "austria", "osterreich", "switzerland", "schweiz", "uk", "united kingdom",
    "england", "scotland", "ireland", "poland", "polska", "czechia", "czech republic",
    "greece", "turkey", "turkiye", "usa", "united states", "canada", "mexico",
    "russia", "россия", "armenia", "georgia", "japan", "china", "thailand",
    "united arab emirates", "uae", "egypt", "morocco", "maroc", "israel",
}

COMPOUND = {"new", "san", "santa", "santo", "sao", "são", "los", "las", "la",
            "le", "les", "saint", "st", "port", "bad", "den", "el", "ciudad",
            "villa", "puerto", "rio", "mount", "fort", "great", "north",
            "south", "east", "west", "upper", "lower", "bourg", "kuala",
            "ho", "abu", "al", "ras", "tel"}


def short(name: str, code: str | None = None, ref=None) -> str:
    """The city, or the shortest honest version of the name."""
    if code and ref is not None:
        place = ref.lookup(code) if hasattr(ref, "lookup") else None
        if place is not None and getattr(place, "city", None):
            return str(place.city)

    text = str(name or "").strip()
    if not text:
        return ""
    head = _SPLIT.split(text)[0].strip()
    head = _QUALIFIERS.sub(" ", head)
    head = re.sub(r"\s+", " ", head).strip(" -–—,")
    if not head:
        head = _SPLIT.split(text)[0].strip()
    words = head.split()
    if not words:
        return text
    # One word, because the rest of a station name is almost always what the
    # station is called rather than where it is: "Madrid Atocha" is in Madrid
    # and "Valencia Joaquín Sorolla" is in Valencia. The exception is a city
    # whose name genuinely starts with one of these — "New York", "San
    # Sebastián" — where cutting after the first word gives nonsense.
    if len(words) > 1 and words[0].lower().strip(".") in COMPOUND:
        return " ".join(words[:2])
    return words[0]


def day_route(entries, all_entries=None) -> tuple[str, str]:
    """Where a day starts and where it ends, in city names.

    Taken from the day's own records in order: the first place that expects you
    and the last place that leaves you. A day with no journeys returns the same
    city twice, which the caller renders as one name rather than an arrow.

    `all_entries` is the whole trip, and it matters: a taxi leaving the Madrid
    apartment says it departs "Salamanca District – Retiro Park & Movistar
    Arena", which reduces to *Salamanca* — a different city entirely. The stay
    it names knows its own address, so the trip's stays are used as a lookup
    from property name to city.
    """
    from .model import LODGING, TRANSPORT
    from .reference.codes import Reference
    ref = Reference()
    stays = _stay_cities(all_entries if all_entries is not None else entries)

    def city_of_place(name: str, code=None) -> str:
        known = stays.get(_key(name))
        return known or short(name, code, ref)

    first = last = ""
    for e in entries:
        if e.kind == TRANSPORT:
            start = city_of_place(e.fields.get("from_name", {}).get("value", ""),
                                  e.fields.get("from_code", {}).get("value"))
            end = city_of_place(e.fields.get("to_name", {}).get("value", ""),
                                e.fields.get("to_code", {}).get("value"))
        elif e.kind == LODGING:
            start = end = _city_of(e)
        else:
            continue
        first = first or start
        last = end or last
    return first, last


def day_routes(entries) -> dict:
    """{date: "Madrid → Seville" | "Madrid"} for every dated day of a trip, the trip
    page's day header as text (hmtrip#127): a native client gets the city names the
    page prints, never station or airport names to reduce itself. A day with no
    journey and no stay has no entry."""
    by_day: dict = {}
    for e in entries:
        if e.start:
            by_day.setdefault(e.start.date(), []).append(e)
    out = {}
    for day, rows in by_day.items():
        a, b = day_route(rows, entries)
        if a or b:
            out[day] = f"{a} → {b}" if a and b and a != b else (a or b)
    return out


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())[:40]


def _stay_cities(entries) -> dict[str, str]:
    """Property name -> city, for every stay on the trip that states an address."""
    from .model import LODGING
    out: dict[str, str] = {}
    for e in entries or []:
        if e.kind != LODGING:
            continue
        name = str(e.fields.get("place_name", {}).get("value", "") or "")
        city = _city_of(e)
        if name and city:
            out[_key(name)] = city
    return out


def _city_of(e) -> str:
    """A stay's city: from its address if it has one, else its name.

    An address ends "28009 Madrid, Spain", so the part before the country is
    the city — more reliable than a property name, which is marketing.
    """
    address = str(e.fields.get("address", {}).get("value", "") or "")
    if address:
        # Walk the address backwards past the country and the postcode. Taking
        # a fixed position gets it wrong both ways: "Calle Marqués de Larios 4,
        # Málaga" has the city last, and "…, 29005 Málaga, Spain" does not —
        # the first version read the street as the city.
        for part in reversed([p.strip() for p in address.split(",") if p.strip()]):
            if _fold(part) in COUNTRIES:
                continue
            city = re.sub(r"\b[\d-]{3,10}\b", " ", part).strip(" -")
            if city and not city.isdigit():
                return short(city)
    return short(str(e.fields.get("place_name", {}).get("value", "") or ""))
