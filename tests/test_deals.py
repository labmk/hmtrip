"""The Deals page (hmtrip#128, docs/user.md, "Deals"): feeds in, labels, filters, add
and dismiss. No network: feeds are parsed from strings, holidays are seeded rows,
the model is a stand-in."""
from __future__ import annotations

import importlib
import json
import os
import time
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import db, deals, plugins, settings_store
from tests import hmc


RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>t</title>
<item><title>Malta: 7 N\xc3\xa4chte im Hotel inkl. Flug ab Memmingen</title>
<link>https://example.org/malta</link><guid>m1</guid>
<pubDate>Sun, 15 Nov 2026 13:29:52 +0100</pubDate>
<description>&lt;p&gt;Flug &amp;amp; Hotel&lt;br&gt;ab 399&amp;euro;&lt;/p&gt;</description></item>
<item><title>Mit dem ICE nach Paris</title><link>https://example.org/paris</link>
<guid>p1</guid><pubDate>not a date</pubDate><description>Sparpreis Bahn</description></item>
<item><title></title><guid>empty</guid></item>
</channel></rss>"""

# A city centre, not anybody's address: what HMC pushes at precision `city`.
MUNICH = {"precision": "city", "lat": 48.137, "lon": 11.575, "radius_m": 8000,
          "country": "DE", "city": "Munich"}


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    db.migrate(c)
    yield c
    c.close()


def _feeds(*urls, con=None):
    """The admin's feed list in the menu under Plugins: Deals is on (the default sites when none given)."""
    own = con is None
    con = con or db.connect(os.environ["HMTRIP_DB"])
    con.execute("DELETE FROM plugin_feed")
    for url in urls or [u for _, u in deals.SOURCES]:
        plugins.add_feed(con, url)
    con.commit()
    if own:
        con.close()


def _deals_on():
    _feeds()


def test_feed_items_become_plain_text_rows():
    items = deals.parse_feed("mydealz", RSS)
    assert [i["guid"] for i in items] == ["mydealz:m1", "mydealz:p1"]
    assert items[0]["body"] == "Flug & Hotel\nab 399€"
    assert items[0]["published"] == "2026-11-15T12:29:52+00:00"
    assert items[1]["published"]                     # a bad date is "now", not a drop
    assert deals.parse_feed("x", b"<not rss") == []


def test_storing_twice_keeps_one_row(con):
    items = deals.parse_feed("mydealz", RSS)
    assert deals.store(con, items) == 2
    assert deals.store(con, items) == 0


def test_keywords_label_when_there_is_no_model():
    assert deals.rule_labels("Malta: 7 Nächte inkl. Flug", "") == ["flight", "hotel"]
    assert deals.rule_labels("Mit dem ICE nach Paris", "Sparpreis") == ["train"]
    assert deals.rule_labels("Kreuzfahrt Karibik", "") == []


def test_the_models_answer_is_cleaned():
    got = deals.clean({"labels": ["flight", "cruise"], "origins": ["fmm", "Memmingen", "MUC"],
                       "country": " Malta ", "start": "2027-04-10", "end": "2027-04-03",
                       "price": "399"})
    assert got == {"labels": ["flight"], "origins": ["FMM", "MUC"], "country": "Malta",
                   "start": "2027-04-10", "end": "2027-04-10", "price": 399.0}


class _Gate:
    """HMC's gateway as a stand-in: what a call asked, and what it answers."""
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def run(self, purpose, input, job, rung="basic"):
        self.calls.append((purpose, job, input))
        if self.error:
            raise self.error
        return {"output": json.dumps(self.answer), "model": "test/model", "rung": "basic",
                "usage": {"in": 1, "out": 1}, "next": None}


def test_a_model_labels_and_a_failure_falls_back(con, monkeypatch):
    from app import hmai
    from app.extract import llm
    monkeypatch.setenv("HMTRIP_LLM", "ollama")
    deals.store(con, deals.parse_feed("mydealz", RSS))
    answer = {"labels": ["flight", "hotel"], "origins": ["FMM"], "country": "Malta",
              "start": "2027-04-01", "end": "2027-04-08", "price": 399}
    gate = _Gate(answer)
    monkeypatch.setattr(llm, "gateway", lambda: gate)
    assert deals.label_pending(con) == 2
    row = con.execute("SELECT * FROM deals WHERE guid='mydealz:m1'").fetchone()
    assert (row["country"], row["start"], row["labelled_by"]) == ("Malta", "2027-04-01", "test/model")
    assert {c[0] for c in gate.calls} == {"text.extract"}
    assert {c[1] for c in gate.calls} == {f"deal:{r['id']}" for r in con.execute("SELECT id FROM deals")}

    monkeypatch.setattr(llm, "gateway", lambda: _Gate(error=hmai.Unavailable("HMC unreachable")))
    con.execute("UPDATE deals SET labels=NULL")
    deals.label_pending(con)
    row = con.execute("SELECT * FROM deals WHERE guid='mydealz:p1'").fetchone()
    assert (json.loads(row["labels"]), row["labelled_by"]) == (["train"], "rules")


def test_state_and_airports_come_from_the_home(con):
    assert deals.region(con) is None and deals.airports(con) == []
    settings_store.STATE.settings["home"] = MUNICH
    assert deals.region(con) == "DE-BY"
    near = deals.airports(con)
    assert near[0] == "MUC" and "NUE" in near
    settings_store.STATE.settings.update({deals.STATE_KEY: "de-bw",
                                          deals.AIRPORTS_KEY: "stR, fra; nonsense"})
    assert deals.region(con) == "DE-BW"
    assert deals.airports(con) == ["STR", "FRA"]


def test_holiday_overlap():
    windows = [(date(2027, 3, 29), date(2027, 4, 9), "Osterferien")]
    assert deals.in_holidays("2027-04-05", "2027-04-12", windows) == "Osterferien"
    assert deals.in_holidays("2027-05-01", None, windows) is None
    assert deals.in_holidays(None, None, windows) is None


def _seed(con, user_id=1):
    rows = [("a", "Flug nach Malta", ["flight"], ["FMM"], "Malta", "2027-04-01"),
            ("b", "Hotel in Berlin", ["hotel"], [], "Germany", None),
            ("c", "ICE nach Paris", ["train"], [], "France", "2027-06-01"),
            ("d", "Flug ab Hamburg", ["flight"], ["HAM"], "Spain", "2027-04-02")]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for guid, title, labels, origins, country, start in rows:
        con.execute("INSERT INTO deals(guid, source, title, published, labels, origins, country, "
                    "start, end, labelled_by) VALUES(?,?,?,?,?,?,?,?,?, 'test')",
                    (guid, "mydealz", title, now, json.dumps(labels), json.dumps(origins),
                     country, start, start))
    con.execute("INSERT INTO holidays VALUES('DE-BY','2027-03-29','2027-04-09','Osterferien',?)",
                (int(time.time()),))
    con.commit()


def test_filters(con):
    settings_store.STATE.settings["home"] = MUNICH
    _seed(con)
    titles = lambda f: sorted(r["title"] for r in deals.listing(con, 1, f, date(2026, 11, 15),
                                                              fetch_holidays=False))
    # Default: flight and train; the Hamburg flight is not from a home airport.
    assert titles(deals.DEFAULT_FILTERS) == ["Flug nach Malta", "ICE nach Paris"]
    assert titles({"hotel": True}) == ["Hotel in Berlin"]
    assert titles({"school": True, "flight": True, "train": True}) == ["Flug nach Malta"]
    assert len(titles({})) == 4                     # nothing ticked is no label filter
    assert deals.filters_from({}) == {**deals.DEFAULT_FILTERS, "q": ""}
    assert deals.filters_from({"f": "1", "hotel": "1", "q": "  Ryanair   Malta "}) == {
        "flight": False, "train": False, "hotel": True, "school": False, "q": "Ryanair Malta"}
    # No form submitted: what the person chose last stands over the defaults.
    assert deals.filters_from({}, {"hotel": True, "q": "x"})["hotel"] is True


def test_search_needs_every_word_in_the_title_or_text(con):
    settings_store.STATE.settings["home"] = MUNICH
    _seed(con)
    con.execute("UPDATE deals SET body='Hin und zurück mit Ryanair' WHERE title='Hotel in Berlin'")
    titles = lambda q: sorted(r["title"] for r in deals.listing(
        con, 1, {"q": q}, date(2026, 11, 15), fetch_holidays=False))
    assert titles("MALTA") == ["Flug nach Malta"]
    assert titles("ryanair") == ["Hotel in Berlin"]
    assert titles("nach paris") == ["ICE nach Paris"]
    assert titles("nach rom") == []


# --- the page ----------------------------------------------------------------------

class DealClock(datetime):
    instant = datetime(2026, 3, 31, 23, 30, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import web
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setattr(deals, "datetime", DealClock)
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    c.post("/trips/new", follow_redirects=False)
    return c


def _db():
    return db.connect(os.environ["HMTRIP_DB"])


def _ids(con):
    return {r["guid"]: r["id"] for r in con.execute("SELECT id, guid FROM deals")}


def test_expiry_and_dates_follow_the_household(client, monkeypatch):
    _deals_on()
    con = _db()
    con.executemany(
        "INSERT INTO deals(guid, source, title, published, labels, start, end) "
        "VALUES(?, 'test', ?, '2026-03-30', ?, ?, ?)",
        [(tag, title, json.dumps(["flight"]), start, end) for tag, title, start, end in (
            ("expired-start", "Expired Single", "2026-03-31", None),
            ("expired-range", "Expired Range", "2026-03-23", "2026-03-31"),
            ("active", "Still Available", "2026-03-30", "2026-04-01"),
            ("undated", "Open Date", None, None),
            ("end-only", "Last Day Only", None, "2026-04-02"),
        )],
    )
    con.commit()
    con.close()

    values = settings_store.STATE.settings
    monkeypatch.setitem(values, "timezone", "Europe/Berlin")
    monkeypatch.setitem(values, "language", "en")
    document = client.get("/.well-known/hm-app.json").json()
    refs = {item["key"]: item["ref"] for item in document["settings"] if "ref" in item}
    assert refs["timezone"] == "hm/timezone" and refs["language"] == "hm/language"

    page = client.get("/deals").text
    assert "Expired Single" not in page and "Expired Range" not in page
    assert all(title in page for title in ("Still Available", "Open Date", "Last Day Only"))
    assert "30 March 2026 – 1 April 2026" in page and "2 April 2026" in page

    monkeypatch.setitem(values, "language", "de")
    assert "30. März 2026 – 1. April 2026" in client.get("/deals").text
    monkeypatch.setitem(values, "language", "ru")
    assert "30 марта 2026 – 1 апреля 2026" in client.get("/deals").text

    monkeypatch.setitem(values, "timezone", "America/Los_Angeles")
    page = client.get("/deals").text
    assert "Expired Single" in page and "Expired Range" in page


def test_the_page_lists_filters_and_dismisses(client):
    _deals_on()
    con = _db()
    settings_store.STATE.settings["home"] = MUNICH
    _seed(con)
    ids = _ids(con)
    con.close()
    page = client.get("/deals").text
    assert "Flug nach Malta" in page and "ICE nach Paris" in page
    assert "Hotel in Berlin" not in page and "Flug ab Hamburg" not in page
    assert "DE-BY" in page and "MUC" in page
    assert "Hotel in Berlin" in client.get("/deals?f=1&hotel=1").text
    r = client.post(f"/deals/{ids['c']}/dismiss", data={"back": "f=1&flight=1&train=1"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/deals?f=1&flight=1&train=1&hotel=0&school=0")
    assert "ICE nach Paris" not in client.get("/deals").text
    assert client.post("/deals/999/dismiss", follow_redirects=False).status_code == 404
    r = client.post(f"/deals/{ids['a']}/dismiss", data={"back": "f=1&flight=1&q=Ryan air&x=1"},
                    follow_redirects=False)
    assert r.headers["location"].endswith("/deals?f=1&flight=1&train=0&hotel=0&school=0&q=Ryan+air")


def test_the_last_filters_are_kept_for_that_person(client):
    _deals_on()
    con = _db()
    settings_store.STATE.settings["home"] = MUNICH
    _seed(con)
    con.close()
    client.get("/deals?f=1&hotel=1&q=berlin")
    page = client.get("/deals").text
    assert "Hotel in Berlin" in page and "Flug nach Malta" not in page
    assert 'value="berlin"' in page
    con = _db()
    kept = con.execute("SELECT COUNT(*) FROM users WHERE deal_filters IS NOT NULL").fetchone()[0]
    con.close()
    assert kept == 1                                 # one person's choice, not the household's
    client.get("/deals?f=1&flight=1&train=1")
    assert "Flug nach Malta" in client.get("/deals").text


def test_adding_files_the_deal_into_its_months_trip(client):
    con = _db()
    _seed(con)
    ids = _ids(con)
    con.close()
    r = client.post(f"/deals/{ids['a']}/add", follow_redirects=False)
    assert r.status_code == 303 and "/?trip=" in r.headers["location"]
    con = _db()
    trip = con.execute("SELECT id FROM trips WHERE name='April 2027 · Malta'").fetchone()
    assert trip is not None
    assert con.execute("SELECT body FROM notes WHERE trip_id=?", (trip["id"],)).fetchone()["body"] \
        .startswith("Flug nach Malta")
    assert con.execute("SELECT state FROM deal_states WHERE deal_id=?", (ids["a"],)).fetchone()[0] == "added"
    con.close()
    assert "Flug nach Malta" not in client.get("/deals").text


def test_a_deal_missing_its_month_asks(client):
    con = _db()
    _seed(con)
    ids = _ids(con)
    con.close()
    r = client.post(f"/deals/{ids['b']}/add", follow_redirects=False)
    assert r.status_code == 303 and f"/deals/{ids['b']}/add" in r.headers["location"]
    form = client.get(f"/deals/{ids['b']}/add").text
    assert 'type="month"' in form and 'value="Germany"' in form
    r = client.post(f"/deals/{ids['b']}/add", data={"month": "2027-08", "country": "Germany"},
                    follow_redirects=False)
    assert r.status_code == 303
    con = _db()
    assert con.execute("SELECT 1 FROM trips WHERE name='August 2027 · Germany'").fetchone()
    con.close()


def test_tools_opens_the_page(client):
    page = client.get("/").text
    assert page.count('href="/deals"') == 1


def test_an_admin_is_sent_to_hmc_for_where_from(client):
    """hmtrip#182: HMC's Settings holds the state and airports; the page only reports them."""
    page = client.get("/deals").text
    assert 'action="/deals/where"' not in page
    settings_store.STATE.settings.update({deals.STATE_KEY: "de-bw", deals.AIRPORTS_KEY: "str fra"})
    con = _db()
    assert (deals.region(con), deals.airports(con)) == ("DE-BW", ["STR", "FRA"])
    con.close()


# --- the gate: nothing is fetched until an administrator turns Deals on ----------------

def test_a_fresh_install_fetches_nothing(con, monkeypatch):
    """A stranger's install requested two German deal sites every three hours,
    unasked. Off, a refresh opens no connection at all: no feed, no holidays."""
    def no_network(url):
        raise AssertionError(f"fetched {url} while Deals is off")
    monkeypatch.setattr(deals, "_get", no_network)
    assert deals.feeds(con) == [] and not deals.enabled(con)
    assert deals.refresh(con, log=lambda m: None)["off"] is True


def test_the_listed_feeds_are_what_is_fetched(con, monkeypatch):
    _feeds("https://example.org/travel.rss", con=con)
    seen = []
    monkeypatch.setattr(deals, "_get", lambda url: seen.append(url) or RSS)
    monkeypatch.setattr(deals, "region", lambda con: None)
    got = deals.refresh(con, log=lambda m: None)
    assert seen == ["https://example.org/travel.rss"] and got["new"] > 0
    assert con.execute("SELECT DISTINCT source FROM deals").fetchone()[0] == "example"


def test_feed_addresses_are_https_and_bounded():
    assert deals.parse_feeds(" https://a.example/f \n\nhttps://a.example/f,https://b.example/g") == [
        "https://a.example/f", "https://b.example/g"]
    for bad in ("http://a.example/f", "ftp://a.example", "file:///etc/passwd", "a.example/f"):
        with pytest.raises(ValueError):
            deals.parse_feeds(bad)
    with pytest.raises(ValueError):
        deals.parse_feeds("\n".join(f"https://a.example/{i}" for i in range(deals.FEEDS_MAX + 1)))


def test_the_page_is_off_until_feeds_are_listed(client):
    page = client.get("/deals").text
    assert "Deals is off" in page and "Plugins" in page
    assert 'name="q"' not in page, "no filters over nothing"
    assert client.post("/deals/feeds", data={"turn": "on"}).status_code in (404, 405)
    _feeds("https://example.org/a.rss")
    con = _db()
    assert deals.feeds(con) == [("example", "https://example.org/a.rss")]
    con.close()
    page = client.get("/deals").text
    assert "Deals is off" not in page and 'name="q"' in page
    con = _db()
    con.execute("DELETE FROM plugin_feed")
    con.commit()
    con.close()
    assert "Deals is off" in client.get("/deals").text


def test_the_page_shows_a_page_of_deals_then_more(client):
    """hmtrip#179: prod drew 41 cards, 10 448 px; twenty, then More, and an action keeps the page."""
    _deals_on()
    con = _db()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for i in range(25):
        con.execute("INSERT INTO deals(guid, source, title, published, labels, origins, country, start, end, "
                    "labelled_by) VALUES(?,?,?,?,?,?,?,?,?, 'test')",
                    (f"g{i}", "mydealz", f"Hotel Nummer {i:02d}", now, '["hotel"]', "[]", "Italy", None, None))
    con.commit()
    first = _ids(con)["g0"]
    con.close()
    page = client.get("/deals?f=1&hotel=1").text
    assert page.count('class="card deal"') == 20 and "n=40" in page and ">More<" in page
    assert 'class="card-meta">mydealz' not in page   # the feed's name and date went from the card
    page = client.get("/deals?f=1&hotel=1&n=40").text
    assert page.count('class="card deal"') == 25 and ">More<" not in page
    r = client.post(f"/deals/{first}/dismiss", data={"back": "f=1&hotel=1&n=40"}, follow_redirects=False)
    assert r.headers["location"].endswith("&n=40")
