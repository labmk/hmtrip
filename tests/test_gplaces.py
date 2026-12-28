"""Google Maps links, the Places key, and opening hours (hmtrip#78)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import re

import pytest
from fastapi.testclient import TestClient

from app import db, gplaces, i18n, plugins, settings_store, timeline, ui, views
from app.extract import reconcile
from app.model import ACTIVITY, ExtractedItem, LODGING, TRANSPORT
from tests import hmc

# Google numbers days from Sunday = 0. A museum open 10-18, shut on Monday,
# with a late Thursday split by a lunch break.
PERIODS = [
    {"open": {"day": d, "hour": 10, "minute": 0}, "close": {"day": d, "hour": 18, "minute": 0}}
    for d in (0, 2, 3, 5, 6)
] + [
    {"open": {"day": 4, "hour": 10, "minute": 0}, "close": {"day": 4, "hour": 14, "minute": 0}},
    {"open": {"day": 4, "hour": 15, "minute": 30}, "close": {"day": 4, "hour": 21, "minute": 0}},
]


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'T')")
    c.commit()
    return c


def add(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])[0]


def fake(place=None, fail=False):
    calls = []

    def fetch(key, query, lat, lng, **bias):
        calls.append(query)
        fetch.at.append((lat, lng, bias))
        if fail:
            raise OSError("403 Forbidden")
        return place
    fetch.calls, fetch.at = calls, []
    return fetch


def test_the_address_opens_the_place_on_google_maps(con):
    """Name and address, not coordinates: a pin navigates, the place browses."""
    add(con, LODGING, place_name="El Marques", address="Calle Uno 1, Málaga",
        lat=36.71, lng=-4.42, start_local="2026-08-14T15:00:00")
    html = ui.item(timeline.build(con, 1)[0], "apt1", [], [])
    assert "https://www.google.com/maps/search/?api=1&amp;query=El+Marques%2C+Calle+Uno+1" in html
    assert "36.71" not in html.split('class="geo"')[1].split(">")[0]


def test_there_is_no_menu_and_no_other_maps(con):
    add(con, LODGING, place_name="X", address="Calle Uno 1",
        lat=1.0, lng=2.0, start_local="2026-08-14T15:00:00")
    html = ui.item(timeline.build(con, 1)[0], "apt1", [], [])
    for gone in ("mapmenu", "maps.apple.com", "openstreetmap.org", "maps://"):
        assert gone not in html
    assert "maps://" not in ui.PWA_JS and "geo:" not in ui.PWA_JS


def test_a_name_already_in_the_address_is_not_repeated():
    assert gplaces.query_for({"place_name": "Hotel Uno",
                              "address": "Hotel Uno, Calle 1, Madrid"}) == \
        "Hotel Uno, Calle 1, Madrid"


def test_a_looked_up_place_links_to_googles_own_url(con):
    item = add(con, LODGING, place_name="X", address="Calle Uno 1",
               start_local="2026-08-14T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    gplaces.refresh(con, fetch=fake({"id": "ChIJ1", "googleMapsUri": "https://maps.google.com/?cid=7"}),
                    log=lambda m: None)
    place = gplaces.cached(con, [item])[item]
    html = ui.item(timeline.build(con, 1)[0], "apt1", [], [], place=place)
    assert 'href="https://maps.google.com/?cid=7"' in html


def test_no_key_means_no_request(con):
    add(con, LODGING, place_name="X", address="Calle Uno 1", start_local="2026-08-14T15:00:00")
    fetch = fake({"id": "a"})
    assert gplaces.refresh(con, fetch=fetch, log=lambda m: None)["looked_up"] == 0
    assert fetch.calls == []


def test_journeys_are_not_looked_up(con):
    add(con, TRANSPORT, mode="taxi", from_name="A", to_name="B",
        start_local="2026-08-14T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    fetch = fake({"id": "a"})
    gplaces.refresh(con, fetch=fetch, log=lambda m: None)
    assert fetch.calls == []


def test_a_fresh_lookup_is_not_repeated_and_a_stale_one_is(con):
    add(con, LODGING, place_name="X", address="Calle Uno 1", start_local="2026-08-14T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    now = datetime(2026, 9, 1)
    fetch = fake({"id": "a"})
    gplaces.refresh(con, now=now, fetch=fetch, log=lambda m: None)
    gplaces.refresh(con, now=now + timedelta(days=1), fetch=fetch, log=lambda m: None)
    assert len(fetch.calls) == 1
    gplaces.refresh(con, now=now + timedelta(days=8), fetch=fetch, log=lambda m: None)
    assert len(fetch.calls) == 2


def test_a_failing_key_is_stored_not_raised(con):
    add(con, LODGING, place_name="X", address="Calle Uno 1", start_local="2026-08-14T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    r = gplaces.refresh(con, fetch=fake(fail=True), log=lambda m: None)
    assert r["errors"] == 1
    assert gplaces.summary(con)["last"].startswith("error")


def test_an_error_keeps_what_was_found_and_is_tried_at_the_next_run(con):
    item = add(con, LODGING, place_name="X", address="Calle Uno 1", start_local="2026-08-14T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    now = datetime(2026, 9, 1)
    found = {"id": "a", "location": {"latitude": 36.7, "longitude": -4.4}}
    gplaces.refresh(con, now=now, fetch=fake(found), log=lambda m: None)
    gplaces.refresh(con, now=now + timedelta(days=8), fetch=fake(fail=True), log=lambda m: None)
    row = gplaces.cached(con, [item])[item]
    assert row["status"].startswith("error") and (row["place_id"], row["lat"], row["lng"]) == ("a", 36.7, -4.4)
    again = fake(found)
    gplaces.refresh(con, now=now + timedelta(days=8, minutes=5), fetch=again, log=lambda m: None)
    assert len(again.calls) == 1 and gplaces.cached(con, [item])[item]["status"] == "ok"


def test_a_name_without_an_address_is_looked_for_around_the_stay_of_that_day(con):
    add(con, ACTIVITY, place_name="Central Market", start_local="2026-08-18T10:00:00")
    add(con, ACTIVITY, place_name="Museo", address="Calle Dos 2", start_local="2026-08-18T12:00:00")
    for name, day, lat in (("First", 14, 36.7), ("Second", 17, 40.4)):
        add(con, LODGING, place_name=name, address=f"{name} street 1", lat=lat, lng=-4.0,
            start_local=f"2026-08-{day}T15:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    fetch = fake(named("Central Market"))
    gplaces.refresh(con, fetch=fetch, log=lambda m: None)
    at = dict(zip(fetch.calls, fetch.at))
    assert at["Central Market"] == (40.4, -4.0, {"radius": gplaces.NEAR, "language": "en"})
    assert at["Museo, Calle Dos 2"] == (None, None, {}), "an address needs no help"


@pytest.mark.parametrize("place,eat", [
    ({"primaryType": "tapas_restaurant"}, True), ({"primaryType": "cafe"}, True),
    ({"primaryType": "museum", "types": ["museum", "cafe"]}, False),
    ({"types": ["bakery", "store"]}, True), ({}, False)])
def test_where_one_eats(place, eat):
    assert gplaces.eats(place) is eat


def named(name, address="", **more):
    return {"id": "a", "displayName": {"text": name}, "formattedAddress": address, **more}


@pytest.mark.parametrize("typed,place,same", [
    ("E2E trial museum", named("Museum of Fine Arts", "Main Street 1, Boston"), False),
    ("E2E trial museum", named("Trial Court Museum"), False),
    ("Museum", named("Museum of Fine Arts"), False),
    ("Prado", named("Museo Nacional del Prado", "C. de Ruiz de Alarcón 23, Madrid"), True),
    ("Prado, Madrid", named("Museo Nacional del Prado", "C. de Ruiz de Alarcón 23, Madrid"), True),
    ("Madrid", named("Museo Nacional del Prado", "C. de Ruiz de Alarcón 23, Madrid"), False),
    ("Dinner at Casa Pepe", named("Casa Pepe"), True),
    ("Sagrada Familia", named("Basílica de la Sagrada Família"), True),
    ("Rijksmuseun", named("Rijksmuseum"), True),
    ("Эрмитаж", named("Государственный Эрмитаж"), True),
    ("Anything", {"id": "a"}, False)])
def test_whether_the_found_place_is_the_typed_one(typed, place, same):
    assert gplaces.same_place(typed, place) is same


def test_an_unknown_place_gets_no_hours_of_another(con):
    item = add(con, ACTIVITY, place_name="E2E trial museum", start_local="2026-09-24T11:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    fetch = fake(named("Museum of Fine Arts", regularOpeningHours={"periods": PERIODS},
                       googleMapsUri="https://maps.google.com/?cid=7", location={"latitude": 1.0, "longitude": 2.0}))
    gplaces.refresh(con, fetch=fetch, log=lambda m: None)
    row = gplaces.cached(con, [item])[item]
    assert (row["status"], row["hours"], row["maps_uri"], row["lat"], row["name"]) == ("none", None, None, None, None)
    assert [at[2]["language"] for at in fetch.at] == list(gplaces.LANGUAGES)


def test_a_name_in_another_language_is_found(con):
    item = add(con, ACTIVITY, place_name="Kölner Dom", start_local="2026-09-24T11:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)

    def fetch(key, query, lat, lng, *, language="", **bias):
        return named("Kölner Dom" if language == "de" else "Cologne Cathedral",
                     regularOpeningHours={"periods": PERIODS})
    gplaces.refresh(con, fetch=fetch, log=lambda m: None)
    row = gplaces.cached(con, [item])[item]
    assert row["name"] == "Kölner Dom" and row["hours"]


def test_hours_say_whose_they_are_when_the_name_differs(con):
    item = add(con, ACTIVITY, place_name="Prado", start_local="2026-09-24T11:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    gplaces.refresh(con, fetch=fake(named("Museo Nacional del Prado", regularOpeningHours={"periods": PERIODS})),
                    log=lambda m: None)
    e, place = timeline.build(con, 1)[0], gplaces.cached(con, [item])[item]
    assert "15:30–21:00 · Museo Nacional del Prado</summary>" in ui.item(
        e, "m1", [], [], t=i18n.translator("en"), place=place)
    assert views._card(con, e, [], place, None)["hours"].startswith("Museo Nacional del Prado\nMonday")


def test_the_key_is_a_stored_row_with_no_environment_twin():
    """hmkit blocks/settings.md, one owner per setting."""
    import pathlib
    src = "".join(p.read_text() for p in pathlib.Path("app").rglob("*.py"))
    assert "GOOGLE_PLACES" not in src
    assert not re.search(r"environ[^\n]*PLACES|getenv[^\n]*PLACES", src)


@pytest.mark.parametrize("day,expected", [
    (datetime(2026, 9, 21), "Closed"),                        # Monday
    (datetime(2026, 9, 22), "10:00–18:00"),                   # Tuesday
    (datetime(2026, 9, 24), "10:00–14:00, 15:30–21:00"),      # Thursday
    (datetime(2026, 9, 27), "10:00–18:00"),                   # Sunday
])
def test_hours_are_for_the_day_of_the_visit(day, expected):
    assert gplaces.hours_on(PERIODS, day, i18n.translator("en")) == expected


def test_open_around_the_clock():
    always = [{"open": {"day": 0, "hour": 0, "minute": 0}}]
    assert gplaces.hours_on(always, datetime(2026, 9, 22), i18n.translator("en")) == "Open 24 hours"


def test_the_card_shows_hours_like_an_address(con):
    item = add(con, LODGING, place_name="Museo", address="Calle Uno 1",
               start_local="2026-09-24T11:00:00")
    plugins.put_secret(con, plugins.PLACES_KEY, "k" * 20)
    gplaces.refresh(con, fetch=fake({"id": "a", "regularOpeningHours": {"periods": PERIODS}}),
                    log=lambda m: None)
    place = gplaces.cached(con, [item])[item]
    html = ui.item(timeline.build(con, 1)[0], "m1", [], [], t=i18n.translator("en"),
                   place=place)
    assert "<dt>Hours</dt>" in html
    assert '<summary>10:00–14:00, 15:30–21:00</summary>' in html
    assert "<td>Monday</td><td>Closed</td>" in html


def test_ru_reads_hours_in_russian():
    t = i18n.translator("ru")
    assert gplaces.hours_on(PERIODS, datetime(2026, 9, 21), t) == "Закрыто"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    monkeypatch.setattr(gplaces, "refresh", lambda *a, **k: {})
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    c.db = tmp_path / "w.sqlite"
    return c


def test_the_menu_status_reports_the_apps_key_without_it(client):
    """The key is the app's own (Plugins); the menu's status reports it, never echoes it."""
    from app import menu
    assert client.post("/admin/plugins/google-places", data={"key": "x"}).status_code in (404, 405)
    con = db.connect(client.db)
    assert menu.status(con, "0", 0, 0)["values"]["places"] == "no key"
    plugins.put_secret(con, plugins.PLACES_KEY, "AIzaSECRETVALUE1234")
    con.commit()
    values = menu.status(con, "0", 0, 0)["values"]
    assert "AIzaSECRETVALUE1234" not in str(values), "the key is never echoed back"
    assert values["places"] != "no key"
    assert gplaces.get_key(con) == "AIzaSECRETVALUE1234"
