"""Travellers as household-level people (contract 2.8 `people`, app/travellers.py).

A person on a trip is one appearance of a traveller; HMC is told about the traveller once. The
names here are invented.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import moves, db, people, settings_store, travellers
from tests import hmc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
import hmcontract as hc  # noqa: E402

HOUSEHOLD = [{"handle": "ada", "display": "Ada Quill", "sign_in": True},
             {"handle": "bruno", "display": "Bruno Quill", "sign_in": False}]


@pytest.fixture
def con(tmp_path):
    settings_store.use({}, HOUSEHOLD)
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'Alps'),(2,'Coast')")
    c.commit()
    yield c
    settings_store.use({})


@pytest.fixture
def app(tmp_path, monkeypatch):
    settings_store.use({}, HOUSEHOLD)
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    from app import web
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    yield web, c, tmp_path
    settings_store.use({})


def _gov():
    return {"Authorization": "Bearer " + hmc.token("hmc", None)}


def _listing(c):
    r = c.get("/api/hm/people", headers=_gov())
    assert r.status_code == 200 and hc.people_errors(r.json()) == [], r.text
    return {p["name"]: p for p in r.json()["people"]}


def _put(c, ident, body):
    return c.put(f"/api/hm/people/{ident}", json=body, headers=_gov())


# --- one traveller across trips --------------------------------------------

def test_the_same_name_on_two_trips_is_one_traveller(con):
    a = people.find_or_create(con, 1, "Mr CARLA WREN")
    b = people.find_or_create(con, 2, "Wren, Carla")
    assert a != b
    rows = con.execute("SELECT * FROM traveller").fetchall()
    assert len(rows) == 1 and rows[0]["state"] == "proposed" and rows[0]["handle"] is None
    assert travellers.document(con)["people"][-1]["count"] == 2


def test_a_name_the_household_holds_is_bound_at_once(con):
    people.find_or_create(con, 1, "ADA QUILL")
    row = con.execute("SELECT * FROM traveller WHERE handle='ada'").fetchone()
    assert row["state"] == "bound"


def test_migration_gives_one_traveller_per_folded_name(tmp_path):
    c = db.connect(tmp_path / "m.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'A'),(2,'B')")
    moves.remove(c)
    for stmt in ("DROP INDEX idx_persons_traveller", "ALTER TABLE persons DROP COLUMN traveller_id",
                 "DROP TABLE traveller_key", "DROP TABLE traveller",
                 "UPDATE meta SET value='26' WHERE key='schema_version'"):
        c.execute(stmt)
    c.execute("INSERT INTO persons(trip_id,name) VALUES(1,'Carla Wren'),(2,'WREN CARLA'),(2,'Dov Finch')")
    c.commit()
    db.migrate(c)
    names = {r["name"] for r in c.execute("SELECT name FROM traveller")}
    assert names == {"Carla Wren", "Dov Finch"}
    assert c.execute("SELECT count(*) FROM persons WHERE traveller_id IS NULL").fetchone()[0] == 0


# --- the contract's answers -------------------------------------------------

def test_get_lists_household_bound_and_found_people(app):
    web, c, tmp = app
    con = db.connect(tmp / "w.sqlite")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'Alps')")
    people.find_or_create(con, 1, "Carla Wren")
    con.commit()
    con.close()
    got = _listing(c)
    assert got["Ada Quill"]["state"] == "bound" and got["Ada Quill"]["handle"] == "ada"
    assert got["Carla Wren"]["state"] == "proposed" and got["Carla Wren"]["count"] == 1
    assert c.get("/api/hm/people", headers=_gov()).json()["label"] == "trips"


def test_only_hmc_reads_or_writes_people(app):
    _, c, _ = app
    assert c.get("/api/hm/people").status_code == 401
    person = {"Authorization": "Bearer " + hmc.token("hmadmin", "admin")}
    assert c.get("/api/hm/people", headers=person).status_code == 403
    assert c.put("/api/hm/people/1", json={}, headers=person).status_code == 403


def test_put_name_renames_every_trip(app):
    web, c, tmp = app
    con = db.connect(tmp / "w.sqlite")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'A'),(2,'B')")
    people.find_or_create(con, 1, "Carla Wren")
    people.find_or_create(con, 2, "Carla Wren")
    con.commit()
    tid = _listing(c)["Carla Wren"]["id"]
    r = _put(c, tid, {"name": "Carla"})
    assert r.status_code == 200 and hc.person_errors(r.json()) == [] and r.json()["name"] == "Carla"
    assert {x["name"] for x in con.execute("SELECT name FROM persons")} == {"Carla"}
    # the old spelling on a later ticket is still her, not a new proposal
    people.find_or_create(con, 1, "CARLA WREN")
    assert con.execute("SELECT count(*) FROM traveller WHERE state='proposed'").fetchone()[0] == 1
    # empty, and taken by another person
    assert _put(c, tid, {"name": "  "}).status_code == 400
    assert _put(c, tid, {"name": "Ada Quill"}).status_code == 400
    assert _put(c, "9999", {"name": "x"}).status_code == 404


def test_put_handle_binds_and_merges_into_the_bound_one(app):
    web, c, tmp = app
    con = db.connect(tmp / "w.sqlite")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'A')")
    con.execute("INSERT INTO items(id,trip_id,kind) VALUES(1,1,'transport')")
    people.attach(con, 1, 1, names=["Ada Quill", "Ada Quillen"], seats=["3A", "3B"])
    con.commit()
    got = _listing(c)
    assert got["Ada Quill"]["state"] == "bound"
    stray = got["Ada Quillen"]
    assert _put(c, stray["id"], {"handle": "nobody"}).status_code == 400
    r = _put(c, stray["id"], {"handle": "ada"})
    assert r.status_code == 200 and r.json()["id"] == got["Ada Quill"]["id"]
    assert r.json()["count"] == 1
    assert _put(c, stray["id"], {"name": "x"}).status_code == 404       # this id is gone
    assert {x["name"] for x in people.for_item(con, 1) if x["name"]} == {"Ada Quill"}
    # a fresh handle binds without a merge
    got = _listing(c)
    people.find_or_create(con, 1, "Dov Finch")
    con.commit()
    dov = _listing(c)["Dov Finch"]
    r = _put(c, dov["id"], {"handle": "bruno"})
    assert r.json()["state"] == "bound" and r.json()["handle"] == "bruno"


def test_ignored_loses_the_name_and_stays_ignored(app):
    web, c, tmp = app
    con = db.connect(tmp / "w.sqlite")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'A')")
    con.execute("INSERT INTO items(id,trip_id,kind) VALUES(1,1,'transport')")
    people.attach(con, 1, 1, names=["Acme Travel"], seats=["1A"])
    con.commit()
    acme = _listing(c)["Acme Travel"]
    r = _put(c, acme["id"], {"state": "ignored"})
    assert r.json()["state"] == "ignored" and r.json()["handle"] is None
    assert [t["name"] for t in people.for_item(con, 1)] == [None]
    assert people.for_item(con, 1)[0]["seat"] == "1A"
    assert people.find_or_create(con, 1, "ACME TRAVEL") is None
    assert _put(c, acme["id"], {"state": "proposed"}).json()["state"] == "proposed"
    assert [t["name"] for t in people.for_item(con, 1)] == ["Acme Travel"]
    # a household person is not a thing to ignore
    ada = _listing(c)["Ada Quill"]
    assert _put(c, ada["id"], {"state": "ignored"}).status_code == 400
    assert _put(c, acme["id"], {"state": "dancing"}).status_code == 400


def test_a_household_person_who_is_already_proposed_binds_on_sync(con):
    settings_store.use({}, [])
    people.find_or_create(con, 1, "Bruno Quill")
    assert con.execute("SELECT state FROM traveller").fetchone()[0] == "proposed"
    settings_store.use({}, HOUSEHOLD)
    travellers.sync_household(con)
    row = con.execute("SELECT * FROM traveller WHERE handle='bruno'").fetchone()
    assert row["state"] == "bound" and con.execute("SELECT count(*) FROM traveller").fetchone()[0] == 2


# --- the document and the page -----------------------------------------------

def test_the_document_declares_people(app):
    _, c, _ = app
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.29" and doc["people"] == "api/hm/people"


def test_the_fold_is_for_administrators(app):
    web, c, tmp = app
    con = db.connect(tmp / "w.sqlite")
    con.execute("INSERT INTO trips(id,name) VALUES(1,'Alps')")
    people.find_or_create(con, 1, "Carla Wren")
    con.commit()
    hmc.sign_in(c)
    c.post("/trips/new", follow_redirects=False)
    assert "people-fold" not in c.get("/").text          # the household's, not the trip page's
    page = c.get("/settings").text
    assert 'people-fold' in page and "Carla Wren" in page and "/_hmc/apps/" in page and '/people"' in page
    r = c.post("/people/" + _listing(c)["Carla Wren"]["id"], data={"name": "Carla"},
               follow_redirects=False)
    assert r.status_code == 303 and "open=people" in r.headers["location"]
    assert "Carla" in _listing(c)
    hmc.sign_in(c, "kim", "user")
    assert "people-fold" not in c.get("/settings").text
    r = c.post("/people/1", data={"name": "x"}, follow_redirects=False)
    assert r.status_code == 403
