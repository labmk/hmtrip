"""HMC holds hmtrip's settings and hmtrip pulls them (hmkit contract/spec.md §4 App state, contract 2.0;
hmtrip#182). The document declares them, every page reads HMC's copy and none writes one.

HMC is `settings_store.use({...})`: the copy the long poll would hold. The client itself
(app/hmstate.py) is hmkit's, tested there against mock-hmc.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, settings_store

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
import hmcontract as hc  # noqa: E402
from tests import hmc

HELD = {"backend": "ollama", "model": "qwen3:30b-a3b-instruct-2507-q4_K_M",
        "endpoint": "http://192.0.2.10:11434"}
# Made-up: nowhere real, inside the view of the trip the tests draw.
HOME = {"precision": "city", "lat": 38.5, "lon": -4.0, "radius_m": 300000,
        "country": "ES", "city": "Mocktown", "timezone": "Europe/Madrid"}


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    dbpath = tmp_path / "w.sqlite"
    monkeypatch.setenv("HMTRIP_DB", str(dbpath))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return dbpath


@pytest.fixture
def client(app_env):
    from app import web
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    return c, web, app_env


# --- the document -------------------------------------------------------------

def test_the_document_declares_settings_and_no_settings_routes(client):
    c, web, _ = client
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.36" and doc["profile"] == ["birth_date"]
    assert "schema" not in doc["admin"] and "config" not in doc["admin"]
    assert all(s["layer"] == "instance" for s in doc["settings"])
    assert hc.settings_errors({"schema": "hm-settings/1", "settings": doc["settings"]}) == []
    # contract 2.12: a plugin is the app's own, so no setting is `place: plugins` (deprecated).
    assert not [s for s in doc["settings"] if s.get("place") == "plugins"]
    assert not {s["key"] for s in doc["settings"]} & {"google_places_key", "deals_feeds"}
    rep = hc.Report("t")
    hc.declared_settings(doc, rep)
    assert rep.passed
    for path in ("/api/admin/settings-schema", "/api/admin/config"):
        assert c.get(path).status_code == 404, path


def test_home_is_declared_as_a_location(client):
    c, _, _ = client
    row = next(s for s in c.get("/.well-known/hm-app.json").json()["settings"] if s["key"] == "home")
    assert row == {"key": "home", "layer": "instance", "type": "location", "ref": "hm/location",
                   "label": "Home", "group": "look",
                   "help": "Where the household lives, from HMC. Drawn on the map."}


def test_no_page_writes_a_setting(client):
    c, web, _ = client
    for path in ("/admin/theme", "/admin/plugins/google-places", "/admin/plugins/openai",
                 "/deals/feeds", "/deals/where"):
        assert c.post(path, data={}).status_code in (404, 405), path


# --- HMC's values reach the app ---------------------------------------------------

def test_no_theme_is_declared_and_the_device_decides(client):
    # 3.01.0: Tron went (hmkit 7.01.0); light and dark follow the device, so no setting.
    from app import web
    c, _, _ = client
    assert "theme" not in {s["key"] for s in web.INSTANCE_SETTINGS}
    settings_store.use({"theme": "tron"})
    page = c.get("/settings").text
    assert "data-theme" not in page[:200] and 'data-theme="tron"' not in page


def test_a_held_purpose_governs(client):
    from app import purposes
    c, _, dbpath = client
    settings_store.use({"ai_extract": HELD})
    con = db.connect(dbpath)
    try:
        assert purposes.provider(con, "ai_extract") == (
            "ollama", {"model": HELD["model"], "host": HELD["endpoint"]})
        assert purposes.provider(con, "ai_ask") == (None, {})   # HMTRIP_LLM="" here
    finally:
        con.close()
    settings_store.use({"ai_ask": {"backend": "none", "model": None, "endpoint": None}})
    assert c.get("/health").status_code == 200


def test_every_purpose_takes_every_backend_hmc_calls(client):
    from app import purposes
    for key in purposes.KEYS:
        for backend in ("ollama", "openai", "anthropic", "gemini"):
            value = {"backend": backend, "model": "m", "endpoint": None}
            assert purposes.normalise(key, value) == value


def test_the_app_holds_no_provider_key(client):
    """The models are called through HMC's gateway, which holds the keys (contract 2.19): no
    provider-key setting is declared, none is reported in the menu, none is offered on a page."""
    from app import menu, web
    c, _, dbpath = client
    assert not [i for i in web.INSTANCE_SETTINGS if i.get("ref", "").startswith("llm")]
    assert "openai_api_key" not in {i["key"] for i in web.INSTANCE_SETTINGS}
    con = db.connect(dbpath)
    try:
        values = menu.status(con, "0", 0, 0)["values"]
    finally:
        con.close()
    assert "openai" not in values
    assert 'name="key"' not in c.get("/settings").text


def _trip_with_a_map(dbpath):
    from app.extract import reconcile
    from app.model import ExtractedItem
    con = db.connect(dbpath)
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'T')")
    con.commit()
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "06021", "start_local": "2026-08-17T11:34:00",
        "from_name": "Maria Zambrano", "to_name": "Atocha",
        "from_lat": 36.7115, "from_lng": -4.4318,
        "to_lat": 40.4067, "to_lng": -3.6900}, 1.0).clean(), "machine", None)])
    con.close()


def test_home_is_shown_read_only_and_drawn_when_in_view(client):
    c, _, dbpath = client
    _trip_with_a_map(dbpath)
    assert 'aria-label="Home"' not in c.get("/map?trip=1").text
    settings_store.use({"home": HOME})
    assert 'name="home"' not in c.get("/settings").text
    assert 'aria-label="Home"' in c.get("/map?trip=1").text
    settings_store.use({"home": {**HOME, "lat": 60.0, "lon": 30.0}})
    assert 'aria-label="Home"' not in c.get("/map?trip=1").text
    settings_store.use({"home": {"precision": "none"}})
    assert 'aria-label="Home"' not in c.get("/map?trip=1").text


def test_local_location_check_agrees_with_the_vendored_one():
    from app import home
    for v in (HOME, {"precision": "none"}, {**HOME, "lat": 91}, {**HOME, "address": "x"},
              {**HOME, "radius_m": True}, {"precision": "city"}, [], "x", {**HOME, "city": None},
              {**HOME, "city": 5}, {"precision": "none", "city": None}, {**HOME, "country": "ESP"},
              {**HOME, "region": "ES-AN"}, {**HOME, "region": "DE-BY"}, {**HOME, "region": "Andalusia"},
              {**HOME, "region": None}, {"precision": "none", "region": "ES-AN"}):
        assert bool(home.errors(v)) == bool(hc.location_errors(v, "home")), v


# --- a change in HMC ------------------------------------------------------------------

def test_without_hmc_the_app_refuses_to_start(monkeypatch):
    monkeypatch.setattr(settings_store, "STATE", None)
    monkeypatch.delenv("HMTRIP_HMC_URL", raising=False)
    monkeypatch.delenv("HMTRIP_HMC_APP_KEY", raising=False)
    with pytest.raises(RuntimeError):
        settings_store.start()


def test_a_secret_never_reaches_the_database(app_env):
    from app import web
    importlib.reload(web)
    settings_store.use({"theme": "gp-in-memory"})
    db.connect(app_env).close()
    raw = Path(app_env).read_bytes()
    assert b"gp-in-memory" not in raw


def test_the_first_copy_is_a_start_not_a_change(monkeypatch):
    seen, firsts = [], []
    monkeypatch.setattr(settings_store, "_hooks", [lambda b, a: seen.append((b, a))])
    monkeypatch.setattr(settings_store, "_first", [lambda: firsts.append(1)])
    st = settings_store._Pulled("http://hmc.invalid", "hma_" + "k" * 43, "hmtrip")
    answers = iter([(200, {"version": "1", "settings": {"x": 1}, "people": []}),
                    (200, {"version": "2", "settings": {"x": 2}, "people": []})])
    monkeypatch.setattr(st, "_call", lambda *a, **k: next(answers))
    st.refresh()
    assert seen == [] and firsts == [1], "the hand-over runs on the first copy"
    st.refresh(wait=5)
    assert seen == [({"x": 1}, {"x": 2})] and firsts == [1]


def test_start_serves_without_waiting_for_hmc(monkeypatch):
    """HMC reads the document from the running app at every Update and answers app/state only
    once it declares settings: 2.42.0 waited for HMC first and never came up (hmkit 6.16.2)."""
    import time
    monkeypatch.setattr(settings_store, "STATE", None)
    monkeypatch.setenv("HMTRIP_HMC_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("HMTRIP_HMC_APP_KEY", "hma_" + "k" * 43)
    t0 = time.monotonic()
    settings_store.start()
    try:
        assert time.monotonic() - t0 < 1
        assert not settings_store.STATE.ready.is_set()
        assert settings_store.value("theme") is None and settings_store.get_secret(None, "theme") == ""
    finally:
        settings_store.STATE.stop()
