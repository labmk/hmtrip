"""Widgets (contract 2.29, spec.md §11 `widgets`, app/widgets.py): the next trip and its next
legs, for the person who may see the trip, each card valid by hmcontract's own validator."""
from __future__ import annotations

from datetime import datetime, timezone

from app import accounts, db, home, widgets
from app.extract import reconcile
from app.model import ACTIVITY, LODGING, TRANSPORT, WISH, ExtractedItem

from .test_routing import _bearer, hc, rt  # noqa: F401

AUG1 = datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc)


def _spain(con, archived=0, year=2026):
    """Anna's trip: a flight with its zone, then a stay without one."""
    anna = accounts.for_person(con, "anna", "user")
    con.execute("INSERT INTO trips(id, name, archived) VALUES(1, 'Spain', ?)", (archived,))
    con.execute("INSERT INTO trip_users(trip_id, user_id) VALUES(1, ?)", (anna.id,))
    for kind, fields in ((TRANSPORT, {"mode": "flight", "number": "FR5095", "from_name": "Nuremberg",
                                      "to_name": "Malaga", "start_local": f"{year}-08-14T11:45:00",
                                      "start_tz": "Europe/Berlin", "end_local": f"{year}-08-14T14:50:00",
                                      "end_tz": "Europe/Madrid"}),
                         (LODGING, {"place_name": "El Marques", "start_local": f"{year}-08-14T15:00:00",
                                    "end_local": f"{year}-08-17T11:00:00"})):
        reconcile.store(con, 1, None, [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])
    con.commit()
    return anna


def test_before_the_trip_counts_down_and_lists_the_legs(tmp_path):
    con = db.connect(tmp_path / "w.sqlite")
    anna = _spain(con)
    body = widgets.cards(con, anna, "en", now=AUG1)
    assert hc.widgets_errors(body) == []
    stat, legs = body["cards"]
    assert stat["role"] == legs["role"] == "trip"
    assert stat["starts"] == "2026-08-14T11:45:00+02:00", "the first entry's moment"
    assert "places" not in stat, "nothing here has coordinates"
    assert stat["data"]["value"] == "13" and stat["data"]["unit"] == "days"
    assert stat["uri"] == "hm://hmtrip/trip/1" and stat["sensitivity"] == "personal"
    assert stat["title"]["en"] == "Next trip" and stat["title"]["ru"] == "Следующая поездка"
    rows = legs["data"]["rows"]
    assert "FR5095" in rows[0]["text"] and rows[0]["uri"].startswith("hm://hmtrip/record/")
    assert rows[0]["at"] == "2026-08-14T11:45:00+02:00", "a leg with its zone carries the moment"
    assert "at" not in rows[1] and "El Marques" in rows[1]["sub"], "a stay without one does not"


def test_during_the_trip_the_stat_is_the_day_and_past_legs_drop(tmp_path):
    con = db.connect(tmp_path / "w.sqlite")
    anna = _spain(con)
    body = widgets.cards(con, anna, "ru", now=datetime(2026, 8, 15, 9, 0, tzinfo=timezone.utc))
    assert hc.widgets_errors(body) == []
    assert [c["id"] for c in body["cards"]] == ["next-trip"]
    assert body["cards"][0]["data"] == {"value": "2/4", "unit": "день", "note": "Spain · 14.08"}


def _add(con, kind, **fields):
    item = reconcile.store(con, 1, None, [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])[0]
    con.commit()
    return item


def _found(con, item, lat, lng, eat=0):
    con.execute("INSERT INTO place_info(item_id, query, status, fetched_at, lat, lng, eat) "
                "VALUES(?, 'q', 'ok', '2026-08-01T00:00:00', ?, ?, ?)", (item, lat, lng, eat))
    con.commit()


def _stat(con, who, *when):
    body = widgets.cards(con, who, "en", now=datetime(*when, tzinfo=timezone.utc))
    assert hc.widgets_errors(body) == []
    return body["cards"][0]


def test_the_places_are_the_trips_own_around_the_stay_of_the_day(tmp_path):
    con = db.connect(tmp_path / "w.sqlite")
    anna = _spain(con)
    _add(con, LODGING, place_name="Casa Sol", lat=36.72, lng=-4.42, start_local="2026-08-14T16:00:00",
         end_local="2026-08-16T11:00:00")
    tapas = _add(con, ACTIVITY, place_name="Bar Uno", address="Calle Uno 1", start_local="2026-08-15T20:00:00")
    _found(con, tapas, 36.721, -4.421, eat=1)
    museum = _add(con, ACTIVITY, place_name="Museo", lat=36.73, lng=-4.43, start_local="2026-08-15T10:00:00")
    _found(con, museum, 50.0, 10.0)
    _add(con, WISH, place_name="Nowhere to be found")
    _add(con, LODGING, place_name="Casa Luna", lat=40.41, lng=-3.70, start_local="2026-08-16T15:00:00",
         end_local="2026-08-17T11:00:00")
    _add(con, TRANSPORT, mode="train", number="AVE 1", from_name="Malaga Centro", from_lat=36.711, from_lng=-4.432,
         to_name="Madrid Atocha", to_lat=40.406, to_lng=-3.689, start_local="2026-08-16T12:00:00",
         start_tz="Europe/Madrid")
    south = [("Casa Sol", "stay"), ("Bar Uno", "eat"), ("Museo", "see"), ("Malaga Centro", "transport")]
    before, during = _stat(con, anna, 2026, 8, 1, 9), _stat(con, anna, 2026, 8, 15, 9)
    for card in (before, during):
        assert [(p["name"], p["kind"]) for p in card["places"]] == south
    assert during["places"][2]["lat"] == 36.73, "the document's own coordinates win"
    assert during["places"][1]["uri"] == f"hm://hmtrip/record/{tapas}"
    assert "starts" not in during and "AVE 1" in during["data"]["note"] and "12:00" in during["data"]["note"]
    moved = _stat(con, anna, 2026, 8, 16, 9)
    assert [p["name"] for p in moved["places"]] == ["Casa Luna", "Madrid Atocha"], "the city changes with the stay"


def test_without_a_stay_the_places_are_around_the_last_one_reached(tmp_path):
    con = db.connect(tmp_path / "w.sqlite")
    anna = accounts.for_person(con, "anna", "user")
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'Day out')")
    con.execute("INSERT INTO trip_users(trip_id, user_id) VALUES(1, ?)", (anna.id,))
    _add(con, TRANSPORT, mode="train", number="1", from_name="Here", from_lat=49.0, from_lng=11.0,
         to_name="There", to_lat=52.0, to_lng=13.0, start_local="2026-08-14T08:00:00")
    for i in range(40):
        _add(con, WISH, place_name=f"Sight {chr(65 + i // 26)}{chr(65 + i % 26)}", lat=52.0 + i / 1000, lng=13.0)
    places = _stat(con, anna, 2026, 8, 14, 12)["places"]
    assert len(places) == 30 and "Here" not in [p["name"] for p in places]


def test_a_start_without_a_zone_is_midnight_at_home_or_nothing(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "w.sqlite")
    anna = _spain(con)
    con.execute("DELETE FROM items WHERE kind=?", (TRANSPORT,))
    monkeypatch.setattr(home, "load", lambda con: None)
    assert "starts" not in _stat(con, anna, 2026, 8, 1)
    monkeypatch.setattr(home, "load", lambda con: {"timezone": "Europe/Berlin"})
    assert _stat(con, anna, 2026, 8, 1)["starts"] == "2026-08-14T00:00:00+02:00"


def test_an_archived_or_finished_trip_shows_nothing(tmp_path):
    con = db.connect(tmp_path / "w.sqlite")
    anna = _spain(con, archived=1)
    assert widgets.cards(con, anna, "en", now=AUG1) == {"cards": []}
    con.execute("UPDATE trips SET archived=0")
    assert widgets.cards(con, anna, "en", now=datetime(2026, 9, 1, tzinfo=timezone.utc)) == {"cards": []}


def test_the_route_is_declared_refuses_a_stranger_and_shows_only_own_trips(rt):
    web, c, tmp = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.29" and doc["widgets"] == "api/hm/widgets"
    assert c.get("/api/hm/widgets").status_code == 401
    con = db.connect(tmp / "r.sqlite")
    try:
        _spain(con, year=2099)
    finally:
        con.close()
    anna = c.get("/api/hm/widgets", headers={**_bearer("anna"), "Accept-Language": "de-DE,de;q=0.9"})
    assert anna.status_code == 200 and hc.widgets_errors(anna.json()) == []
    assert [x["id"] for x in anna.json()["cards"]] == ["next-trip", "next-legs"]
    assert anna.json()["cards"][0]["data"]["unit"] == "Tage", "Accept-Language picks the language"
    ben = c.get("/api/hm/widgets", headers=_bearer("ben"))
    assert ben.json() == {"cards": []}, "ben is not on the trip"
