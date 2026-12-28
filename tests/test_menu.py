"""The app's menu (contract 2.0 §4 Menu, app/menu.py, HMC#557).

The Administration page is gone: HMC draws these nodes and calls them with its own token, so an
admin's own token and a person's are refused, and the
membership form carries the whole matrix (a trip's members among HMC's people)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import accounts, db
from tests import hmc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
import hmcontract  # noqa: E402

GOV = {"Authorization": "Bearer " + hmc.token("hmc", None)}


@pytest.fixture
def app_(tmp_path, monkeypatch):
    """Managed, with two of HMC's people, one Telegram-only sender and two trips."""
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "m.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    monkeypatch.setenv("HMTRIP_MANAGED_BY", "hmc")
    from app import web
    importlib.reload(web)
    con = db.connect(tmp_path / "m.sqlite")
    admin = accounts.for_person(con, "hmadmin", "admin").id
    selina = accounts.for_person(con, "selina", "user").id
    con.execute("INSERT INTO users(username, role) VALUES('tg-sender', 'user')")
    tg = con.execute("SELECT id FROM users WHERE username='tg-sender'").fetchone()["id"]
    for name in ("Vienna", "Lisbon"):
        con.execute("INSERT INTO trips(name) VALUES(?)", (name,))
    vienna, lisbon = (r["id"] for r in con.execute("SELECT id FROM trips ORDER BY id"))
    con.executemany("INSERT INTO trip_users(trip_id, user_id) VALUES(?,?)",
                    [(vienna, admin), (vienna, tg), (lisbon, admin)])
    con.commit()
    ids = {"admin": admin, "selina": selina, "tg": tg, "vienna": vienna, "lisbon": lisbon}
    return TestClient(web.app, base_url="https://testserver"), con, ids


def _members(con, trip):
    return {r["user_id"] for r in con.execute("SELECT user_id FROM trip_users WHERE trip_id=?", (trip,))}


def test_the_document_declares_the_menu_at_1_71(app_):
    c, _con, _ids = app_
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.29" and doc["menu"] == "api/menu"


def test_the_menu_is_valid_and_the_membership_form_has_a_set_per_trip(app_):
    c, _con, ids = app_
    body = c.get("/api/menu", headers=GOV).json()
    assert hmcontract.app_menu_errors(body) == []
    nodes = {n["id"]: n for n in body["children"]}
    assert set(nodes) == {"plugins", "status", "membership", "extractions"}
    form = {x["key"]: x for x in nodes["membership"]["form"]}
    assert set(form) == {f"trip_{ids['vienna']}", f"trip_{ids['lisbon']}"}
    # HMC's people only: a Telegram-only sender is not offered.
    assert form[f"trip_{ids['vienna']}"]["choices"] == [str(ids["admin"]), str(ids["selina"])]
    # contract 2.2 `place`: the Status node only; membership and extractions stay App specifics.
    # contract 2.12: the Plugins group is `place: plugins`, HMC's card of the app under that caption.
    assert {i: n.get("place") for i, n in nodes.items()} == {
        "plugins": "plugins", "status": "status", "membership": None, "extractions": None}


def test_only_hmcs_token_reaches_the_menu(app_, monkeypatch):
    c, _con, _ids = app_
    admin = {"Authorization": "Bearer " + hmc.token("hmadmin", "admin")}
    person = {"Authorization": "Bearer " + hmc.token("selina", "user")}
    for path in ("/api/menu", "/api/menu/status", "/api/menu/membership", "/api/menu/extractions"):
        assert c.get(path).status_code == 401
        assert c.get(path, headers=admin).status_code == 403
        assert c.get(path, headers=person).status_code == 403
    assert c.put("/api/menu/membership", headers=admin, json={}).status_code == 403


def test_status_reads(app_):
    c, _con, _ids = app_
    v = c.get("/api/menu/status", headers=GOV).json()["values"]
    assert v["trips"] == "2" and v["people"] == "2"
    assert v["places"] == "no key" and v["reader"] == "none"


def test_membership_reads_hmcs_people_per_trip(app_):
    c, _con, ids = app_
    v = c.get("/api/menu/membership", headers=GOV).json()["values"]
    assert v == {f"trip_{ids['vienna']}": [str(ids["admin"])], f"trip_{ids['lisbon']}": [str(ids["admin"])]}


def test_membership_can_take_access_away_and_leaves_what_it_did_not_show(app_):
    """It was a list of names with a box to type a username into and no way to remove anybody,
    then a matrix on the app's own page; it is the same matrix as HMC's form."""
    c, con, ids = app_
    r = c.put("/api/menu/membership", headers={**GOV, "X-HM-Actor": "hmadmin"},
              json={f"trip_{ids['vienna']}": [str(ids["selina"])]})
    assert r.status_code == 200 and r.json()["message"] == "1 added, 1 removed"
    # The Telegram-only row was not on the form, so it stays; Lisbon had no key, so it stays.
    assert _members(con, ids["vienna"]) == {ids["selina"], ids["tg"]}
    assert _members(con, ids["lisbon"]) == {ids["admin"]}
    c.put("/api/menu/membership", headers=GOV,
          json={f"trip_{ids['vienna']}": [], f"trip_{ids['lisbon']}": []})
    assert _members(con, ids["vienna"]) == {ids["tg"]} and _members(con, ids["lisbon"]) == set()


def test_a_bad_membership_body_writes_nothing(app_):
    c, con, ids = app_
    for body in ({"trip_999": []}, {"nonsense": []},
                 {f"trip_{ids['vienna']}": [str(ids["tg"])]},
                 {f"trip_{ids['vienna']}": "1"},
                 {f"trip_{ids['lisbon']}": [], "trip_999": []}):
        assert c.put("/api/menu/membership", headers=GOV, json=body).status_code == 400
    assert c.put("/api/menu/membership", headers=GOV, content=b"[]").status_code == 400
    assert _members(con, ids["lisbon"]) == {ids["admin"]}


def test_extractions_is_a_log(app_):
    c, con, _ids = app_
    con.execute("INSERT INTO extractions(path, engine, status, duration_ms) VALUES('a.pdf','none','ok',12)")
    con.commit()
    lines = c.get("/api/menu/extractions?lines=5", headers=GOV).json()["lines"]
    assert len(lines) == 1 and "a.pdf" in lines[0] and "12 ms" in lines[0]


def test_there_is_no_administration_page(app_):
    c, _con, _ids = app_
    hmc.sign_in(c, "hmadmin", "admin")
    assert c.get("/admin", follow_redirects=False).status_code == 404
    assert c.post("/admin/membership", data={"m": []}).status_code in (404, 405)
    assert "/admin" not in c.get("/settings").text.split("</style>")[-1]
