"""Plugins are the app's own (hmkit contract 2.12, blocks/plugins.md, app/plugins.py, app/menu.py).

The Google Places key and the deal feeds are set up by the admin in the menu under Plugins and kept
in the app's database."""
from __future__ import annotations

import importlib
import sqlite3
import sys
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, deals, gplaces, plugins, settings_store
from tests import hmc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
import hmcontract  # noqa: E402

GOV = {"Authorization": "Bearer " + hmc.token("hmc", None), "X-HM-Actor": "hmadmin"}
KEY = "AIzaSyTESTKEYNOTREAL0123456789abcd"      # made-up
P = "/api/menu/plugins"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "p.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    return tmp_path / "p.sqlite"


@pytest.fixture
def client(env, monkeypatch):
    from app import web
    importlib.reload(web)
    monkeypatch.setattr(gplaces, "refresh", lambda *a, **k: {})
    c = TestClient(web.app, base_url="https://testserver")
    c.web, c.db = web, env
    return c


@pytest.fixture
def con(env):
    c = db.connect(env)
    yield c
    c.close()


def _rows(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT key, value FROM plugin").fetchall()
    finally:
        c.close()


# --- the menu ----------------------------------------------------------------------

def test_the_plugins_group_is_valid_and_placed(client):
    body = client.get("/api/menu", headers=GOV).json()
    assert hmcontract.app_menu_errors(body) == []
    plugins_node = next(n for n in body["children"] if n["id"] == "plugins")
    assert plugins_node["place"] == "plugins"
    ids = []
    def walk(n):
        ids.append(n["id"])
        for k in n.get("children", []):
            walk(k)
    walk(plugins_node)
    assert ids == ["plugins", "plugins/places", "plugins/places/state", "plugins/places/key", "plugins/feeds"]
    feeds = plugins_node["children"][1]
    assert [a["id"] for a in feeds["actions"]] == ["edit", "remove"] and feeds["create"]["form"]
    key_form = plugins_node["children"][0]["children"][1]["form"]
    assert {x["key"]: x["type"] for x in key_form} == {"key": "secret", "remove": "bool"}


def test_only_hmcs_token_reaches_the_plugin_routes(client):
    admin = {"Authorization": "Bearer " + hmc.token("hmadmin", "admin")}
    for method, path in (("get", f"{P}/places"), ("get", f"{P}/places/key"), ("get", f"{P}/feeds"),
                         ("post", f"{P}/places/check"), ("post", f"{P}/places/key"),
                         ("post", f"{P}/feeds"), ("post", f"{P}/feeds/1/remove")):
        call = getattr(client, method)
        assert call(path).status_code == 401, path
        assert call(path, headers=admin).status_code == 403, path


# --- the Google Places key: write-only, sealed --------------------------------------

def test_the_key_is_write_only_and_sealed(client):
    r = client.get(f"{P}/places", headers=GOV).json()["values"]
    assert r["key"] == "not set"
    r = client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    assert r.status_code == 200 and KEY not in r.text
    for path in (f"{P}/places", f"{P}/places/key", "/api/menu/status", "/api/menu"):
        assert KEY not in client.get(path, headers=GOV).text, path
    assert client.get(f"{P}/places", headers=GOV).json()["values"]["key"] == "set"
    assert client.get("/api/menu/status", headers=GOV).json()["values"]["places"] != "no key"
    stored = dict(_rows(client.db))[plugins.PLACES_KEY]
    assert KEY not in stored and KEY.encode() not in Path(client.db).read_bytes(), "sealed at rest"
    con = db.connect(client.db)
    assert gplaces.get_key(con) == KEY
    con.close()


def test_an_empty_key_keeps_the_stored_one_and_remove_drops_it(client):
    client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    r = client.post(f"{P}/places/key", headers=GOV, json={"key": "", "remove": False})
    assert r.status_code == 200 and "kept" in r.json()["message"]
    assert client.get(f"{P}/places", headers=GOV).json()["values"]["key"] == "set"
    assert client.post(f"{P}/places/key", headers=GOV,
                       json={"key": KEY, "remove": True}).status_code == 400
    assert client.post(f"{P}/places/key", headers=GOV, json={"remove": True}).status_code == 200
    assert client.get(f"{P}/places", headers=GOV).json()["values"]["key"] == "not set"
    assert plugins.PLACES_KEY not in dict(_rows(client.db))


def test_a_bad_key_or_body_writes_nothing(client):
    for body in ({"key": "short"}, {"key": "has a space in it 12345"}, {"key": "x" * 300}):
        assert client.post(f"{P}/places/key", headers=GOV, json=body).status_code == 400
    assert client.post(f"{P}/places/key", headers=GOV, content=b"[]").status_code == 400
    assert _rows(client.db) == []


def test_without_the_deploy_secret_a_key_is_refused_not_stored_in_the_clear(client, monkeypatch):
    monkeypatch.delenv("HMTRIP_SECRET")
    r = client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    assert r.status_code == 400 and "HMTRIP_SECRET" in r.json()["error"] and KEY not in r.text
    assert KEY.encode() not in Path(client.db).read_bytes() and _rows(client.db) == []


def test_a_key_the_deploy_secret_no_longer_opens_says_so(client, monkeypatch):
    client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    monkeypatch.setenv("HMTRIP_SECRET", "another-secret")
    v = client.get(f"{P}/places", headers=GOV).json()["values"]
    assert "enter it again" in v["key"]
    con = db.connect(client.db)
    assert gplaces.get_key(con) == "" and plugins.unreadable(con, plugins.PLACES_KEY)
    con.close()


def test_a_new_key_drops_the_lookups_and_looks_up_again(client, monkeypatch):
    c = db.connect(client.db)
    c.execute("INSERT INTO trips(id, name) VALUES(1,'T')")
    c.execute("INSERT INTO items(id, trip_id, kind) VALUES(1, 1, 'lodging')")
    c.execute("INSERT INTO place_info(item_id, query, status, fetched_at) VALUES (1,'q','ok','2026-01-01')")
    c.commit()
    c.close()
    started = []
    monkeypatch.setattr(client.web, "_start_gplaces_refresh", lambda: started.append(1))
    client.post(f"{P}/places/key", headers=GOV, json={"key": ""})
    assert started == []
    client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    c = db.connect(client.db)
    assert c.execute("SELECT count(*) FROM place_info").fetchone()[0] == 0 and started == [1]
    c.close()


def test_check_asks_google_and_never_echoes_the_key(client, monkeypatch):
    assert client.post(f"{P}/places/check", headers=GOV).status_code == 400    # no key yet
    client.post(f"{P}/places/key", headers=GOV, json={"key": KEY})
    seen = []
    monkeypatch.setattr(gplaces, "lookup", lambda key, q, lat, lng, **k: seen.append(key) or
                        {"displayName": {"text": "Eiffel Tower"}})
    r = client.post(f"{P}/places/check", headers=GOV)
    assert r.status_code == 200 and "Eiffel Tower" in r.json()["message"] and seen == [KEY]

    def refused(*a, **k):
        raise urllib.error.HTTPError("https://x/?key=" + KEY, 403, "Forbidden", {}, None)
    monkeypatch.setattr(gplaces, "lookup", refused)
    r = client.post(f"{P}/places/check", headers=GOV)
    assert r.status_code == 400 and "403" in r.json()["error"] and KEY not in r.text


# --- the deal feeds: a list the app keeps -----------------------------------------

def test_the_feeds_resource_creates_edits_and_removes(client, monkeypatch):
    woke = []
    monkeypatch.setattr(client.web, "DEALS_ON", True)
    monkeypatch.setattr(deals, "wake", lambda: woke.append(1))
    assert client.get(f"{P}/feeds", headers=GOV).json() == {"items": []}
    r = client.post(f"{P}/feeds", headers=GOV, json={"address": "https://example.org/travel.rss"})
    assert r.status_code == 200 and woke == [1]
    client.post(f"{P}/feeds", headers=GOV, json={"address": "https://www.mydealz.de/rss/gruppe/reisen"})
    items = client.get(f"{P}/feeds", headers=GOV).json()["items"]
    assert [(i["title"], i["facts"]["address"]) for i in items] == [
        ("example", "https://example.org/travel.rss"),
        ("mydealz", "https://www.mydealz.de/rss/gruppe/reisen")]
    first = items[0]["id"]
    r = client.post(f"{P}/feeds/{first}/edit", headers=GOV, json={"address": "https://example.org/other.rss"})
    assert r.status_code == 200 and woke == [1, 1, 1]
    con = db.connect(client.db)
    assert deals.feeds(con)[0] == ("example", "https://example.org/other.rss")
    con.close()
    assert client.post(f"{P}/feeds/{first}/remove", headers=GOV, json={}).status_code == 400
    assert client.post(f"{P}/feeds/{first}/remove", headers=GOV, json={"confirm": "remove"}).status_code == 200
    assert [i["title"] for i in client.get(f"{P}/feeds", headers=GOV).json()["items"]] == ["mydealz"]
    assert client.post(f"{P}/feeds/{first}/remove", headers=GOV, json={"confirm": "remove"}).status_code == 404
    assert client.post(f"{P}/feeds/{first}/edit", headers=GOV, json={"address": "https://a.example/f"}).status_code == 404
    assert client.post(f"{P}/feeds/1/other", headers=GOV, json={}).status_code == 404


def test_a_feed_address_is_one_https_address_not_listed_twice_and_bounded(client):
    post = lambda a: client.post(f"{P}/feeds", headers=GOV, json={"address": a})
    for bad in ("http://a.example/f", "a.example/f", "", "  ", "https://a.example/f https://b.example/g"):
        assert post(bad).status_code == 400, bad
    assert client.post(f"{P}/feeds", headers=GOV, json={"address": 5}).status_code == 400
    assert post("https://a.example/f").status_code == 200
    assert post("https://a.example/f").status_code == 400
    for i in range(plugins.FEEDS_MAX - 1):
        assert post(f"https://a.example/{i}").status_code == 200
    r = post("https://a.example/one-more")
    assert r.status_code == 400 and "at most" in r.json()["error"]
    other = client.get(f"{P}/feeds", headers=GOV).json()["items"][1]["id"]
    r = client.post(f"{P}/feeds/{other}/edit", headers=GOV, json={"address": "https://a.example/f"})
    assert r.status_code == 400 and "already" in r.json()["error"]


def test_the_listed_feeds_turn_deals_on(client):
    hmc.sign_in(client)
    assert "Deals is off" in client.get("/deals").text
    client.post(f"{P}/feeds", headers=GOV, json={"address": "https://example.org/a.rss"})
    assert "Deals is off" not in client.get("/deals").text
