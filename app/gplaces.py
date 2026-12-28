"""Google Places: which place an address IS, and when it is open.

hmtrip#78. A card used to link its address to coordinates, which navigates but
does not browse: Google Maps opened a pin, not the restaurant, so its hours,
photos and reviews were one search away. And the question a traveller asks of
a museum on the day - is it open - had no answer on the card at all.

TWO HALVES, AND ONLY THE SECOND NEEDS A KEY:

- The LINK needs nothing. A Google Maps search URL for "name, address" opens
  the place's own page in almost every case, so the card identifies the place
  with no key and no lookup (`maps_url`).
- The HOURS need the Places API, which is paid, so the key is entered by an
  admin under Administration -> Plugins. No key means no
  hours and no request to Google; the link still works.

THE KEY IS A STORED ROW, NEVER AN ENVIRONMENT VARIABLE. It is edited on a page,
so the page owns it: a second owner in the environment is the hmedia bug in
hmkit blocks/settings.md "One owner per setting", where a value nobody reading
the page could see silently overruled it.

NOTHING IS FETCHED WHILE A PAGE RENDERS. The trip page is read on hotel wifi
and cached by the service worker; a render that waits on Google is a render
that fails on a train. Lookups run in the background - after the key is saved,
after an ingest, and in the nightly maintenance - and the page reads the
cache. Hours are kept as Google's structured `periods` and rendered here in the
reader's language, rather than as Google's pre-formatted lines in whichever
language the lookup happened to ask for.

THE SAME LOOKUP SAYS WHERE THE PLACE IS and whether one eats there, which is
what puts it on the trip widget's map (app/widgets.py). Coordinates a document
carries win over these.

A NAME ALONE IS CHECKED AGAINST WHAT CAME BACK. Google answers a text search with
the nearest thing it has, so an unknown name gets some other place's hours, and a
traveller stands before a closed door. Without an address to hold the search in
place the found name has to be the typed one (`same_place`), else nothing is kept.
Where hours are shown and the names differ, the found name stands with them.
"""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import plugins
from .model import ACTIVITY, LODGING, WISH

ENDPOINT = "https://places.googleapis.com/v1/places:searchText"
FIELDS = ("places.id,places.displayName,places.googleMapsUri,places.regularOpeningHours,"
          "places.location,places.primaryType,places.types,places.formattedAddress")
# Hours change with the season, not the day. A week keeps the card honest and
# the bill small: a trip of forty places costs forty lookups a week.
MAX_AGE = timedelta(days=7)
# One run never spends more than this, whatever it finds. A first key on an
# instance with years of trips is the case it is for.
PER_RUN = 200
KINDS = (LODGING, ACTIVITY, WISH)
# A name with no address is looked for around the stay of that day: "Central
# Market" is in every city. Metres; Google takes 50 km at most.
NEAR = 30000.0
# Google names a place in the language it is asked in: "Kölner Dom" is "Cologne Cathedral"
# in English. A name that does not match is asked for again in the app's other languages.
LANGUAGES = ("en", "de", "ru")
# Words that say what a place is or what one does there, not which one it is. They
# never make two names the same place.
GENERIC = set("""
a an and at by for from in of on the to visit tour dinner lunch breakfast brunch drinks tickets ticket
museum gallery restaurant cafe coffee bar pub hotel hostel church cathedral castle palace park garden
gardens market square bridge tower theatre theater opera house beach lake zoo station centre center old new
der die das dem den des ein eine und am an im in zu zum zur von vom bei mit fur besuch abendessen mittagessen
fruhstuck museen galerie kirche dom schloss burg palast garten markt platz brucke turm theater oper haus
strand see bahnhof zentrum
el la los las le les de del della du di da do dos y e et il lo museo musee museu restaurante ristorante
iglesia eglise chiesa plaza place piazza mercado marche mercato
и в во на у к от до с музеи галерея ресторан кафе бар отель гостиница церковь собор замок дворец парк сад
рынок площадь мост башня театр опера дом пляж озеро зоопарк вокзал центр ужин обед завтрак экскурсия
""".split())
# Google's types for a place one goes to eat or drink; every `*_restaurant` counts too.
EAT = {"restaurant", "cafe", "coffee_shop", "bar", "pub", "wine_bar", "bakery", "food_court",
       "ice_cream_shop", "meal_takeaway", "meal_delivery", "tea_house", "diner", "deli"}


# --- the key -----------------------------------------------------------------

# SEALED AT REST (hmkit blocks/integrations.md, "holding someone else's key",
# rule 3): sealed with HMTRIP_SECRET, which lives in the pod Secret, so a copy of
# the database alone does not yield a working, billable key. The same sealing
# as the per-account Immich keys; rotating the secret means re-entering this.
# It is an INSTANCE key, not a per-user one (rule 1), because what it spends is
# the instance's bill and it reaches nobody's data at the far end. The admin sets it
# in the menu under Plugins, write-only (app/menu.py); the sealing is app/plugins.py.

def get_key(con: sqlite3.Connection) -> str:
    return plugins.secret(con, plugins.PLACES_KEY)


def masked(value: str) -> str:
    """Enough to recognise which key is set, never enough to reuse it."""
    return f"…{value[-4:]}" if len(value) > 8 else ("…" if value else "")


# --- the link ----------------------------------------------------------------

def query_for(fields: dict) -> str:
    name = str(fields.get("place_name") or "").strip()
    address = str(fields.get("address") or "").strip()
    if name and address and name.lower() not in address.lower():
        return f"{name}, {address}"
    return address or name


def maps_url(query: str, info=None) -> str:
    """Google's own URL for the place when a lookup found one, else a search
    by name and address - which lands on the place's page, not on a pin."""
    if info is not None and info["maps_uri"]:
        return info["maps_uri"]
    params = {"api": "1", "query": query}
    if info is not None and info["place_id"]:
        params["query_place_id"] = info["place_id"]
    return "https://www.google.com/maps/search/?" + urllib.parse.urlencode(params)


# --- the lookup --------------------------------------------------------------

def lookup(key: str, query: str, lat=None, lng=None, *, radius: float = 500.0,
           language: str = "", timeout: float = 10.0) -> dict | None:
    """One Text Search, the best match only. None when Google knows no place."""
    body: dict = {"textQuery": query, "pageSize": 1}
    if language:
        body["languageCode"] = language
    if lat is not None and lng is not None:
        body["locationBias"] = {"circle": {
            "center": {"latitude": float(lat), "longitude": float(lng)},
            "radius": radius}}
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-Goog-Api-Key": key,
                 "X-Goog-FieldMask": FIELDS})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        found = json.load(r).get("places") or []
    return found[0] if found else None


def _words(text: str) -> list[str]:
    """The words of a name, without case and accents."""
    plain = unicodedata.normalize("NFKD", str(text or "").casefold())
    return re.findall(r"\w+", "".join(c for c in plain if not unicodedata.combining(c)))


def _among(word: str, words) -> bool:
    """The word itself, or one slip of the finger away from it."""
    return word in words or (len(word) >= 5 and bool(difflib.get_close_matches(word, words, 1, 0.8)))


def same_name(typed: str, found: str) -> bool:
    return _words(typed) == _words(found)


def same_place(typed: str, place: dict) -> bool:
    """Whether what Google found is the place that was typed.

    Most of the typed words that tell places apart have to be in the found name. A
    word that is only in the address ("Prado, Madrid") counts neither way. A name of
    generic words alone ("Central Market" keeps "central") has to be the found name.
    """
    name = (place.get("displayName") or {}).get("text") or ""
    want, have = _words(typed), _words(name)
    if not want or not have:
        return False
    if want == have:
        return True
    where = set(_words(place.get("formattedAddress")))
    telling = [w for w in want if w not in GENERIC and (_among(w, have) or w not in where)]
    hits = sum(_among(w, have) for w in telling)
    return bool(hits) and hits * 2 > len(telling)


def _find(fetch, key: str, query: str, typed: str, lat, lng, bias: dict) -> tuple[dict | None, int]:
    """The place, and how many requests it took. `typed` is the name to hold it to, empty
    when an address says where it is."""
    if not typed:
        return fetch(key, query, lat, lng, **bias), 1
    for n, language in enumerate(LANGUAGES, 1):
        place = fetch(key, query, lat, lng, language=language, **bias)
        if place is None or same_place(typed, place):
            return place, n
    return None, len(LANGUAGES)


def eats(place: dict) -> bool:
    """Google's main type decides; a museum with a cafe in it is a museum."""
    main = place.get("primaryType")
    return any(k in EAT or k.endswith("_restaurant") for k in ([main] if main else place.get("types") or []))


def _near(con: sqlite3.Connection, trip_id: int, day: str) -> tuple | None:
    """Where the trip sleeps on `day` (the first stay for an undated place), for a name-only lookup."""
    from .extract import reconcile
    stays = []
    for r in con.execute("SELECT i.id, p.lat, p.lng FROM items i LEFT JOIN place_info p ON p.item_id = i.id "
                         "WHERE i.trip_id=? AND i.kind=?", (trip_id, LODGING)).fetchall():
        f = {k: v["value"] for k, v in reconcile.resolve(con, r["id"]).items()}
        at = (f.get("lat"), f.get("lng")) if None not in (f.get("lat"), f.get("lng")) else (r["lat"], r["lng"])
        if None not in at and f.get("start_local"):
            stays.append((str(f["start_local"])[:10], *at))
    if not stays:
        return None
    before = [s for s in stays if day and s[0] <= day]
    return (max(before) if before else min(stays))[1:]


def _candidates(con: sqlite3.Connection, trip_id: int | None):
    from .extract import reconcile
    sql = ("SELECT i.id, i.kind, i.trip_id FROM items i JOIN trips t ON t.id = i.trip_id "
           "WHERE coalesce(t.archived, 0) = 0 AND i.kind IN (?,?,?)")
    args: list = list(KINDS)
    if trip_id is not None:
        sql += " AND i.trip_id = ?"
        args.append(trip_id)
    # Stays first: the other lookups lean on where they are.
    sql += " ORDER BY i.kind <> 'lodging', i.id"
    for row in con.execute(sql, args).fetchall():
        fields = {k: v["value"] for k, v in reconcile.resolve(con, row["id"]).items()}
        query = query_for(fields)
        if query:
            lat, lng, bias = fields.get("lat"), fields.get("lng"), {}
            if None in (lat, lng) and row["kind"] != LODGING and not fields.get("address"):
                if near := _near(con, row["trip_id"], str(fields.get("start_local") or "")[:10]):
                    (lat, lng), bias = near, {"radius": NEAR}
            typed = "" if fields.get("address") else str(fields.get("place_name") or "")
            yield row["id"], query, typed, lat, lng, bias


def refresh(con: sqlite3.Connection, *, trip_id: int | None = None,
            now: datetime | None = None, fetch=lookup, log=print) -> dict:
    """Look up every place whose cache is missing, stale or for another query.

    `fetch` is an argument so a test can stand in for Google. A failure is
    stored as a status, not raised: one bad key must not stop the maintenance
    run it is part of, and the admin page reads the status to say why. It is
    tried again at the next run, and what an earlier lookup found stays.
    """
    key = get_key(con)
    if not key:
        return {"checked": 0, "looked_up": 0, "errors": 0}
    now = now or datetime.utcnow()
    checked = looked = spent = errors = 0
    for item_id, query, typed, lat, lng, bias in _candidates(con, trip_id):
        checked += 1
        row = con.execute("SELECT query, status, fetched_at FROM place_info WHERE item_id=?",
                          (item_id,)).fetchone()
        same = row is not None and row["query"] == query
        if (same and not row["status"].startswith("error")
                and now - datetime.fromisoformat(row["fetched_at"]) < MAX_AGE):
            continue
        if spent >= PER_RUN:
            break
        looked += 1
        try:
            place, asked = _find(fetch, key, query, typed, lat, lng, bias)
            spent += asked
            status = "ok" if place else "none"
        except Exception as e:                                      # noqa: BLE001
            place, status = None, f"error: {type(e).__name__}: {e}"[:200]
            errors += 1
            spent += 1
            if same:
                con.execute("UPDATE place_info SET status=?, fetched_at=? WHERE item_id=?",
                            (status, now.isoformat(timespec="seconds"), item_id))
                con.commit()
                if errors >= 3 and errors == looked:
                    break
                continue
        place = place or {}
        at = place.get("location") or {}
        con.execute(
            "INSERT INTO place_info(item_id, query, place_id, maps_uri, name, hours, "
            "status, fetched_at, lat, lng, eat) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id) DO UPDATE SET "
            "query=excluded.query, place_id=excluded.place_id, maps_uri=excluded.maps_uri, "
            "name=excluded.name, hours=excluded.hours, status=excluded.status, "
            "fetched_at=excluded.fetched_at, lat=excluded.lat, lng=excluded.lng, eat=excluded.eat",
            (item_id, query, place.get("id"), place.get("googleMapsUri"),
             (place.get("displayName") or {}).get("text"),
             json.dumps((place.get("regularOpeningHours") or {}).get("periods"))
             if place.get("regularOpeningHours") else None,
             status, now.isoformat(timespec="seconds"),
             at.get("latitude"), at.get("longitude"), int(eats(place))))
        con.commit()
        if errors >= 3 and errors == looked:
            # Three failures and no success is the key, not the places.
            break
    result = {"checked": checked, "looked_up": looked, "errors": errors}
    log(f"[gplaces] {result}")
    return result


def cached(con: sqlite3.Connection, item_ids) -> dict:
    ids = list(item_ids)
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r["item_id"]: r for r in con.execute(
        f"SELECT * FROM place_info WHERE item_id IN ({marks})", ids).fetchall()}


def summary(con: sqlite3.Connection) -> dict:
    row = con.execute(
        "SELECT count(*) n, sum(hours IS NOT NULL) hours, "
        "sum(status LIKE 'error%') errors FROM place_info").fetchone()
    last = con.execute("SELECT status FROM place_info ORDER BY fetched_at DESC "
                       "LIMIT 1").fetchone()
    return {"places": row["n"] or 0, "hours": row["hours"] or 0,
            "errors": row["errors"] or 0, "last": last["status"] if last else ""}


# --- the hours ---------------------------------------------------------------

def _hm(point: dict) -> str:
    return f'{point.get("hour", 0):02d}:{point.get("minute", 0):02d}'


def hours_on(periods, day: datetime | None, t) -> str | None:
    """The opening hours for one date, in words the reader can use.

    Google numbers days from Sunday = 0; Python from Monday = 0. A period that
    opens with no close is Google's way of saying open around the clock.
    """
    if periods is None:
        return None
    if isinstance(periods, str):
        periods = json.loads(periods)
    if not periods:
        return None
    if len(periods) == 1 and "close" not in periods[0]:
        return t("open24h")
    when = day or datetime.now()
    g_day = (when.weekday() + 1) % 7
    spans = [f'{_hm(p["open"])}–{_hm(p["close"])}' for p in periods
             if p.get("open", {}).get("day") == g_day and "close" in p]
    return ", ".join(spans) if spans else t("closed")


def found_name(place, typed: str) -> str:
    """Whose hours these are, when that is not the name the card already shows."""
    name = str(place["name"] or "").strip()
    return "" if not name or same_name(typed, name) else name


def week(periods, t) -> list[tuple[str, str]]:
    """Monday to Sunday, for the fold under today's line."""
    if isinstance(periods, str):
        periods = json.loads(periods)
    monday = datetime(2024, 1, 1)  # a Monday; only the weekday is used
    return [(t(f"day{i}"), hours_on(periods, monday + timedelta(days=i), t) or "")
            for i in range(7)]
