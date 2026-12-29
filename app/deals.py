"""Travel deals from feeds, labelled for the Deals page (hmtrip#128, docs/user.md, "Deals").

Two RSS feeds an evaluation probed from the server: mydealz's travel group
(broad, noisy) and Urlaubspiraten (curated packages). Polled on a daemon thread
every few hours, kept 30 days. Feeds, not airline APIs: the fare endpoints are
unofficial, break and carry a terms risk; a newsletter needs a mailbox this app
does not have.

**The model labels, the rules decide.** Each new item is labelled once by the
`text.extract` purpose (flight, train, hotel; departure airports; destination
country; dates; price). With the purpose `none` or the model unreachable a
keyword rule labels it, so the page still works and `labelled_by` says which.
What is SHOWN is plain code over those labels: the filters, the household's
school holidays (OpenHolidays, per state) and its home airports.

**The household's place is derived, never typed here.** HMC pushes the home
(app/home.py: a point and a country, never the address). The nearest airport with
scheduled service in the home country names the state (OurAirports `iso_region`,
NUE -> DE-BY), and the scheduled airports within `RADIUS_KM` are the home
airports. Both can be overridden by the instance settings `deals_state` and
`deals_airports`, because a household on a state border may school its children
across it.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import home, plugins, settings_store

# THE OFFERED DEFAULTS, NOT WHAT RUNS. Until an administrator turns Deals on the
# app fetches nothing: a stranger's fresh install used to request two German
# deal sites every three hours, unasked. `feeds()` is what
# the poller reads; these two are what the page proposes.
SOURCES = (
    ("mydealz", "https://www.mydealz.de/rss/gruppe/reisen"),
    ("urlaubspiraten", "https://www.urlaubspiraten.de/feed"),
)
HOLIDAYS_URL = os.environ.get("HMTRIP_HOLIDAYS_URL", "https://openholidaysapi.org/SchoolHolidays")

LABELS = ("flight", "train", "hotel")
DEFAULT_FILTERS = {"flight": True, "train": True, "hotel": False, "school": False}
# The search box: words a deal's title or text must all carry ("Ryanair Malta").
QUERY_MAX = 80
KEEP = timedelta(days=30)
EVERY = timedelta(hours=3)
HOLIDAYS_FOR = timedelta(days=1)
RADIUS_KM = 200
# A run labels at most this many new items, so a first fetch of eighty does not
# hold a local 7B model for half an hour; the rest are labelled next run and
# shown with their keyword labels until then.
LABEL_BATCH = 40
TIMEOUT = 20

STATE_KEY = "deals_state"
AIRPORTS_KEY = "deals_airports"
# The feed list is the app's own (app/plugins.py `plugin_feed`, set up in the menu under Plugins).
FEEDS_MAX = plugins.FEEDS_MAX

# The keyword fallback. German and English, because both feeds are German and a
# third source would most likely be English.
_RULES = {
    "flight": re.compile(r"\b(flug|flüge|flights?|fliegen|nonstop|airline|ryanair|"
                         r"easyjet|eurowings|condor|lufthansa|wizz)\w*", re.I),
    "train": re.compile(r"\b(bahn|zug|züge|train|ice|db\b|flixtrain|nightjet|"
                        r"railjet|interrail|sparpreis)\w*", re.I),
    "hotel": re.compile(r"\b(hotel|nächte|nacht|übernachtung|resort|apartment|"
                        r"appartement|ferienwohnung|ferienhaus|unterkunft|nights?)\w*", re.I),
}

SYSTEM = """You label travel deals from German or English deal feeds.

Answer with JSON only:
  labels:  which of "flight", "train", "hotel" the deal INCLUDES (a package
           with a flight and a hotel is both; a cruise alone is neither)
  origins: IATA codes of the departure airports it names ("ab Memmingen" -> FMM),
           [] when none is named
  country: the destination country's English name ("Spain"), "" when unclear
  start:   the first travel date it names as YYYY-MM-DD, "" when none; a month
           alone ("im April") is the 1st of that month in the coming year
  end:     the last travel date, YYYY-MM-DD, "" when none
  price:   the price per person in euros, 0 when none is named
"""

SCHEMA = {"type": "object", "properties": {
    "labels": {"type": "array", "items": {"type": "string", "enum": list(LABELS)}},
    "origins": {"type": "array", "items": {"type": "string"}},
    "country": {"type": "string"},
    "start": {"type": "string"},
    "end": {"type": "string"},
    "price": {"type": "number"},
}, "required": ["labels", "origins", "country", "start", "end", "price"]}


# --- feeds -------------------------------------------------------------------

def _get(url: str) -> bytes | None:
    from .live import UA
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def text_of(markup: str) -> str:
    """A feed description as plain text: tags out, entities decoded, blank runs
    collapsed. The page shows text, never the feed's HTML."""
    s = re.sub(r"<(br|/p|/li|/div)[^>]*>", "\n", markup or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    lines = (" ".join(line.split()) for line in s.splitlines())
    return "\n".join(line for line in lines if line).strip()


def parse_feed(source: str, raw: bytes) -> list[dict]:
    """RSS 2.0 items as rows for `deals`. A feed that does not parse is no
    items, never an exception: one broken source must not stop the other."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        title = " ".join((item.findtext("title") or "").split())
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link or title).strip()
        if not title or not guid:
            continue
        try:
            when = parsedate_to_datetime(item.findtext("pubDate") or "")
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            when = datetime.now(timezone.utc)
        out.append({"guid": f"{source}:{guid}", "source": source, "title": title,
                    "body": text_of(item.findtext("description") or "")[:4000],
                    "link": link if link.startswith(("https://", "http://")) else "",
                    "published": when.astimezone(timezone.utc).isoformat(timespec="seconds")})
    return out


def store(con: sqlite3.Connection, items: list[dict]) -> int:
    """Insert what is new; an item already stored keeps its labels."""
    n = 0
    for it in items:
        cur = con.execute(
            "INSERT OR IGNORE INTO deals(guid, source, title, body, link, published) "
            "VALUES(:guid, :source, :title, :body, :link, :published)", it)
        n += cur.rowcount
    con.commit()
    return n


def prune(con: sqlite3.Connection, now: datetime) -> int:
    cut = (now - KEEP).astimezone(timezone.utc).isoformat(timespec="seconds")
    n = con.execute("DELETE FROM deals WHERE published < ?", (cut,)).rowcount
    con.commit()
    return n


# --- labelling -----------------------------------------------------------------

def rule_labels(title: str, body: str) -> list[str]:
    text = f"{title}\n{body}"
    return [k for k in LABELS if _RULES[k].search(text)]


def _day(value) -> str | None:
    try:
        return date.fromisoformat(str(value or "")[:10]).isoformat()
    except ValueError:
        return None


def clean(data: dict) -> dict:
    """The model's answer, reduced to what the page may trust."""
    labels = [k for k in LABELS if k in (data.get("labels") or [])]
    origins = sorted({o.strip().upper() for o in data.get("origins") or []
                      if isinstance(o, str) and re.fullmatch(r"[A-Za-z]{3}", o.strip())})
    country = " ".join(str(data.get("country") or "").split())[:60] or None
    start, end = _day(data.get("start")), _day(data.get("end"))
    if start and end and end < start:
        end = None
    try:
        price = float(data.get("price") or 0) or None
    except (TypeError, ValueError):
        price = None
    return {"labels": labels, "origins": origins, "country": country,
            "start": start, "end": end or start, "price": price}


def _model(con: sqlite3.Connection, text: str, job: str) -> tuple[dict, str] | None:
    """The labels a model reads off one offer, through HMC's gateway (`text.extract`, the purpose
    the app declares for reading text into fields). None when the purpose is off, the call fails or
    the answer is not an object: the keyword rules label it then."""
    from . import hmai, purposes
    from .extract.llm import gateway
    if not purposes.provider(con, "ai_extract")[0]:
        return None
    prompt = (f"Label this deal.\n\nRespond with one JSON object matching this JSON Schema:\n"
              f"{json.dumps(SCHEMA)}\n\n{text}")
    try:
        r = gateway().run("text.extract", {"system": SYSTEM, "prompt": prompt, "format": "json"}, job)
        data = json.loads(r["output"])
    except (hmai.Error, ValueError):
        return None
    return (clean(data), r["model"]) if isinstance(data, dict) else None


def label(con: sqlite3.Connection, row) -> dict:
    """Label one deal: the model when there is one, else the keywords."""
    got = _model(con, f"{row['title']}\n\n{row['body']}", f"deal:{row['id']}")
    if got:
        fields, who = got
    else:
        fields = {"labels": rule_labels(row["title"], row["body"]), "origins": [],
                  "country": None, "start": None, "end": None, "price": None}
        who = "rules"
    con.execute("UPDATE deals SET labels=?, origins=?, country=?, start=?, end=?, "
                "price=?, labelled_by=? WHERE id=?",
                (json.dumps(fields["labels"]), json.dumps(fields["origins"]),
                 fields["country"], fields["start"], fields["end"], fields["price"],
                 who, row["id"]))
    con.commit()
    return fields


def label_pending(con: sqlite3.Connection, limit: int = LABEL_BATCH) -> int:
    rows = con.execute("SELECT id, title, body FROM deals WHERE labels IS NULL "
                       "ORDER BY published DESC LIMIT ?", (limit,)).fetchall()
    for row in rows:
        label(con, row)
    return len(rows)


# --- where the household is ------------------------------------------------------

def _reference():
    from .reference.codes import DEFAULT_DB
    if not DEFAULT_DB.exists():
        return None
    return sqlite3.connect(f"file:{DEFAULT_DB}?mode=ro", uri=True)


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(h))


def _nearby(here: dict) -> list[tuple[float, str, str | None, str | None]]:
    """(km, iata, region, country) of scheduled airports within RADIUS_KM."""
    ref = _reference()
    if ref is None:
        return []
    try:
        rows = ref.execute("SELECT iata, lat, lng, region, country FROM airports "
                           "WHERE scheduled=1 AND lat IS NOT NULL").fetchall()
    except sqlite3.OperationalError:            # a reference built before the column
        return []
    finally:
        ref.close()
    at = (float(here["lat"]), float(here["lon"]))
    out = [(_km(at, (r[1], r[2])), r[0], r[3], r[4]) for r in rows]
    return sorted(x for x in out if x[0] <= RADIUS_KM)


def _home(con: sqlite3.Connection) -> dict | None:
    val = home.load(con)
    return val if val and val.get("precision") != "none" else None


def region(con: sqlite3.Connection) -> str | None:
    """ISO 3166-2 of the household's state: the setting, else derived."""
    wanted = settings_store.get_secret(con, STATE_KEY).strip().upper()
    if wanted:
        return wanted
    here = _home(con)
    if not here:
        return None
    for _, _, reg, country in _nearby(here):
        if country == here["country"] and reg:
            return reg
    return None


def airports(con: sqlite3.Connection) -> list[str]:
    """The household's home airports: the setting, else derived."""
    wanted = settings_store.get_secret(con, AIRPORTS_KEY)
    if wanted.strip():
        return [c for c in re.split(r"[\s,;]+", wanted.upper()) if re.fullmatch(r"[A-Z]{3}", c)]
    here = _home(con)
    return [iata for _, iata, _, _ in _nearby(here)] if here else []


# --- school holidays -------------------------------------------------------------

def holidays(con: sqlite3.Connection, reg: str | None, today: date,
             *, fetch: bool = True) -> list[tuple[date, date, str]]:
    """The state's school holidays from today for a year. Refreshed once a day;
    a failed refresh keeps the last list, since holidays do not move."""
    if not reg:
        return []
    row = con.execute("SELECT MAX(fetched) FROM holidays WHERE region=?", (reg,)).fetchone()
    stale = not row[0] or time.time() - row[0] > HOLIDAYS_FOR.total_seconds()
    if fetch and stale:
        country = reg.split("-")[0]
        q = urllib.parse.urlencode({
            "countryIsoCode": country, "subdivisionCode": reg, "languageIsoCode": "DE",
            "validFrom": today.isoformat(),
            "validTo": (today + timedelta(days=400)).isoformat()})
        raw = _get(f"{HOLIDAYS_URL}?{q}")
        try:
            got = json.loads(raw) if raw else None
        except ValueError:
            got = None
        if isinstance(got, list):
            now = int(time.time())
            con.execute("DELETE FROM holidays WHERE region=?", (reg,))
            for h in got:
                names = h.get("name") or [{}]
                if _day(h.get("startDate")) and _day(h.get("endDate")):
                    con.execute("INSERT INTO holidays VALUES(?,?,?,?,?)",
                                (reg, _day(h["startDate"]), _day(h["endDate"]),
                                 str(names[0].get("text") or ""), now))
            if not got:                       # remember the attempt, keep none
                con.execute("INSERT INTO holidays VALUES(?,?,?,?,?)", (reg, "", "", "", now))
            con.commit()
    return [(date.fromisoformat(s), date.fromisoformat(e), n) for s, e, n in con.execute(
        "SELECT start, end, name FROM holidays WHERE region=? AND start != '' AND end >= ? "
        "ORDER BY start", (reg, today.isoformat()))]


def in_holidays(start: str | None, end: str | None,
                windows: list[tuple[date, date, str]]) -> str | None:
    """The name of the holiday a deal's dates overlap, None when they do not or
    the deal names no dates."""
    if not start:
        return None
    s, e = date.fromisoformat(start), date.fromisoformat(end or start)
    for ws, we, name in windows:
        if s <= we and e >= ws:
            return name or "holidays"
    return None


# --- the page ---------------------------------------------------------------------

def filters_from(params, saved: dict | None = None) -> dict:
    """Filters from the page's GET form. `f=1` marks a submitted form, so ticking
    everything off is told apart from arriving with no query at all; arriving
    with none keeps what this person last chose (`saved`), else the defaults."""
    if not params.get("f"):
        return {**DEFAULT_FILTERS, "q": "", **(saved or {})}
    out = {k: params.get(k) == "1" for k in DEFAULT_FILTERS}
    out["q"] = " ".join((params.get("q") or "").split())[:QUERY_MAX]
    return out


PAGE = 20      # hmtrip#179: deals shown at once; More adds a page (prod had 41 cards, 10 448 px)


def shown(value) -> int:
    """How many deals the page shows: a multiple of PAGE, at least one page."""
    try:
        n = int(value or PAGE)
    except (TypeError, ValueError):
        n = PAGE
    return max(PAGE, min(n - n % PAGE, 50 * PAGE))


def query(filters: dict, n: int = PAGE) -> str:
    """The form's own query string, carried by every action on the page."""
    params = {"f": 1, **{k: int(bool(filters.get(k))) for k in DEFAULT_FILTERS}}
    if filters.get("q"):
        params["q"] = filters["q"]
    if n > PAGE:
        params["n"] = n
    return urllib.parse.urlencode(params)


def saved_filters(con: sqlite3.Connection, user_id: int) -> dict:
    """What this person last chose on the page, per account and not per browser,
    so a phone, a laptop and a native client open on the same view. A value
    that is not ours is ignored rather than trusted."""
    row = con.execute("SELECT deal_filters FROM users WHERE id=?", (user_id,)).fetchone()
    try:
        data = json.loads(row[0]) if row and row[0] else {}
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {k: bool(data[k]) for k in DEFAULT_FILTERS if k in data}
    if isinstance(data.get("q"), str):
        out["q"] = data["q"][:QUERY_MAX]
    return out


def remember(con: sqlite3.Connection, user_id: int, filters: dict) -> None:
    keep = {k: bool(filters.get(k)) for k in DEFAULT_FILTERS}
    keep["q"] = filters.get("q") or ""
    con.execute("UPDATE users SET deal_filters=? WHERE id=?", (json.dumps(keep), user_id))
    con.commit()


def household_day(con: sqlite3.Connection) -> date:
    for name in (settings_store.value("timezone"), (home.load(con) or {}).get("timezone")):
        if isinstance(name, str) and name:
            try:
                return datetime.now(ZoneInfo(name)).date()
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return date.today()


def listing(con: sqlite3.Connection, user_id: int, filters: dict, today: date,
            *, fetch_holidays: bool = True) -> list[dict]:
    """The current or undated deals this person has not acted on, newest first.

    The labels are OR: a deal shows when it has any ticked label; none ticked is
    no label filter. A flight counts only from a home airport, when the deal
    names where it departs. School holidays only keeps a deal whose dates
    overlap the state's holidays; one with no dates cannot be shown to fit.
    The search keeps a deal whose title or text carries every word, any case."""
    reg = region(con)
    windows = holidays(con, reg, today, fetch=fetch_holidays)
    home_codes = set(airports(con))
    wanted = {k for k in LABELS if filters.get(k)}
    rows = con.execute(
        "SELECT d.* FROM deals d LEFT JOIN deal_states s ON s.deal_id=d.id AND s.user_id=? "
        "WHERE s.deal_id IS NULL ORDER BY d.published DESC, d.id DESC", (user_id,)).fetchall()
    words = (filters.get("q") or "").casefold().split()
    cutoff = today.isoformat()
    out = []
    for r in rows:
        start, end = _day(r["start"]), _day(r["end"])
        last = end or start
        if last and last < cutoff:
            continue
        if words:
            text = f'{r["title"]}\n{r["body"]}'.casefold()
            if not all(w in text for w in words):
                continue
        labels = set(json.loads(r["labels"]) if r["labels"] else rule_labels(r["title"], r["body"]))
        origins = json.loads(r["origins"] or "[]")
        away = bool(origins) and bool(home_codes) and not (set(origins) & home_codes)
        matched = {k for k in labels if not (k == "flight" and away)}
        if wanted and not (matched & wanted):
            continue
        fits = in_holidays(start, end, windows)
        if filters.get("school") and not fits:
            continue
        out.append({**dict(r), "start": start, "end": end, "labels": sorted(labels), "origins": origins,
                    "holiday": fits, "away": away})
    return out


def context(con: sqlite3.Connection) -> dict:
    """What the page says it derived: state, airports, last fetch, labeller."""
    row = con.execute("SELECT MAX(published), COUNT(*) FROM deals").fetchone()
    by = con.execute("SELECT labelled_by FROM deals WHERE labelled_by IS NOT NULL "
                     "ORDER BY id DESC LIMIT 1").fetchone()
    return {"region": region(con), "airports": airports(con), "latest": row[0],
            "count": row[1], "labelled_by": by[0] if by else None}


# --- acting on one -----------------------------------------------------------------

def get(con: sqlite3.Connection, deal_id: int):
    return con.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()


def dismiss(con: sqlite3.Connection, user_id: int, deal_id: int) -> bool:
    if not get(con, deal_id):
        return False
    con.execute("INSERT INTO deal_states(user_id, deal_id, state, at) VALUES(?,?,'dismissed',?) "
                "ON CONFLICT(user_id, deal_id) DO UPDATE SET state='dismissed', at=excluded.at",
                (user_id, deal_id, int(time.time())))
    con.commit()
    return True


def note_text(row) -> str:
    parts = [row["title"]]
    if row["link"]:
        parts.append(row["link"])
    if row["body"]:
        parts.append(row["body"])
    return "\n\n".join(parts)


def add(con: sqlite3.Connection, user_id: int, deal_id: int, month: date,
        country: str) -> int | None:
    """File a deal into the trip of its month and country, starting that trip
    when there is none (the ingest naming, `trips.create(reuse=True)`), with the
    person on it and the deal as a note. None when the deal is gone."""
    from . import notes, trips
    row = get(con, deal_id)
    if not row:
        return None
    trip_id = trips.create(con, month.replace(day=1), country or None, reuse=True)
    con.execute("INSERT OR IGNORE INTO trip_users(trip_id, user_id) VALUES(?,?)",
                (trip_id, user_id))
    notes.add(con, trip_id, note_text(row), commit=False)
    con.execute("INSERT INTO deal_states(user_id, deal_id, state, trip_id, at) "
                "VALUES(?,?,'added',?,?) ON CONFLICT(user_id, deal_id) DO UPDATE SET "
                "state='added', trip_id=excluded.trip_id, at=excluded.at",
                (user_id, deal_id, trip_id, int(time.time())))
    con.commit()
    return trip_id


# --- the gate ------------------------------------------------------------------------

def source_name(feed_url: str) -> str:
    """The short name a deal carries on its card: the default's own name, else
    the host without `www.` and its last label."""
    for name, known in SOURCES:
        if known == feed_url:
            return name
    host = (urllib.parse.urlsplit(feed_url).hostname or "feed").removeprefix("www.")
    return host.rsplit(".", 1)[0] or host


def parse_feeds(text: str) -> list[str]:
    """The https URLs in a typed list, in order, once each. ValueError names the
    first line that is not one, or says the list is too long."""
    urls: list[str] = []
    for line in re.split(r"[\s,]+", text.strip()):
        if not line:
            continue
        parts = urllib.parse.urlsplit(line)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError(line[:200])
        if line not in urls:
            urls.append(line)
    if len(urls) > FEEDS_MAX:
        raise ValueError(f"at most {FEEDS_MAX} feeds")
    return urls


def feeds(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(source, url) for every feed to fetch; empty while Deals is off. The list is the one an
    admin keeps in the menu under Plugins (app/plugins.py); nothing listed is off."""
    return [(source_name(r["url"]), r["url"]) for r in plugins.feeds(con)]


def enabled(con: sqlite3.Connection) -> bool:
    return bool(feeds(con))


# The poller sleeps three hours; turning Deals on should not wait for it.
_wake = threading.Event()


def wake() -> None:
    _wake.set()


# --- the poller ----------------------------------------------------------------------

def refresh(con: sqlite3.Connection, *, now: datetime | None = None, log=print) -> dict:
    now = now or datetime.now(timezone.utc)
    new = 0
    sources = feeds(con)
    if not sources:
        # Off: no feed, no holiday calendar, no model call. What is stored stays
        # and ages out by `prune` when Deals is next on.
        return {"new": 0, "pruned": 0, "labelled": 0, "off": True}
    for source, url in sources:
        raw = _get(url)
        if raw is None:
            log(f"[deals] {source}: not reachable, keeping what is stored")
            continue
        new += store(con, parse_feed(source, raw))
    gone = prune(con, now)
    labelled = label_pending(con)
    reg = region(con)
    if reg:
        holidays(con, reg, now.date())
    return {"new": new, "pruned": gone, "labelled": labelled}


def start(connect, *, log=print) -> threading.Thread:
    """Refresh now and every EVERY. Its own connection, like the maintenance
    thread: SQLite objects belong to the thread that made them."""
    def loop() -> None:
        while True:
            con = None
            try:
                con = connect()
                got = refresh(con, log=log)
                if not got.get("off"):
                    log(f"[deals] {got['new']} new, {got['labelled']} labelled, "
                        f"{got['pruned']} pruned")
            except Exception as e:                             # noqa: BLE001
                log(f"[deals] failed: {type(e).__name__}: {e}")
            finally:
                if con is not None:
                    con.close()
            _wake.wait(EVERY.total_seconds())
            _wake.clear()

    thread = threading.Thread(target=loop, name="deals", daemon=True)
    thread.start()
    return thread
