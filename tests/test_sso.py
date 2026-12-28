"""hm-access/1 verification (hmkit contract/spec.md §3).

The vectors are vendored byte-identical from hmkit `contract/vectors.json` —
every case's `expect` must hold at the file's own `now`/`aud`/`jwks`, so a
verifier that agrees with the reference for every OTHER app agrees with this
one too.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import sso
from tests import hmc

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "hm-access-vectors.json").read_text())


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["name"])
def test_vector(case):
    verdict, _claims = sso.verify(case["token"], VECTORS["jwks"], VECTORS["aud"], VECTORS["now"])
    assert verdict == case["expect"], case["name"]


def _valid_token():
    return next(c["token"] for c in VECTORS["cases"] if c["name"] == "valid")


def test_exactly_one_set_refuses_startup():
    with pytest.raises(SystemExit):
        sso.load_config({"HMTRIP_HMC_JWKS": json.dumps(VECTORS["jwks"])})
    with pytest.raises(SystemExit):
        sso.load_config({"HMTRIP_HMC_AUD": VECTORS["aud"]})


def test_malformed_jwks_refuses_startup():
    with pytest.raises(SystemExit):
        sso.load_config({"HMTRIP_HMC_JWKS": "not json", "HMTRIP_HMC_AUD": VECTORS["aud"]})
    with pytest.raises(SystemExit):
        sso.load_config({"HMTRIP_HMC_JWKS": "{}", "HMTRIP_HMC_AUD": VECTORS["aud"]})


def test_both_set_loads():
    jwks, aud = sso.load_config({"HMTRIP_HMC_JWKS": json.dumps(VECTORS["jwks"]),
                                 "HMTRIP_HMC_AUD": VECTORS["aud"]})
    assert jwks == VECTORS["jwks"] and aud == VECTORS["aud"]


def test_managed_by_unset_refuses_to_start():
    with pytest.raises(SystemExit):
        sso.load_managed_by({}, jwks=VECTORS["jwks"])


def test_managed_by_needs_the_trust_pair():
    with pytest.raises(SystemExit):
        sso.load_managed_by({"HMTRIP_MANAGED_BY": "hmc"}, jwks=None)
    with pytest.raises(SystemExit):
        sso.load_managed_by({"HMTRIP_MANAGED_BY": "HMC!"}, jwks=VECTORS["jwks"])
    assert sso.load_managed_by({"HMTRIP_MANAGED_BY": "hmc"}, jwks=VECTORS["jwks"]) == "hmc"


def test_the_contract_names_the_governor(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_MANAGED_BY", "hmc")
    _web, c = _client(tmp_path, monkeypatch)
    assert c.get("/.well-known/hm-app.json").json()["managed_by"] == "hmc"


# --- wired into _account() -------------------------------------------------

def _client(tmp_path, monkeypatch, *, vectors=True):
    """The app on a fresh database; `vectors` trusts the vendored keys, else the suite's own."""
    from fastapi.testclient import TestClient
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_LLM", "")
    if vectors:
        monkeypatch.setenv("HMTRIP_HMC_JWKS", json.dumps(VECTORS["jwks"]))
        monkeypatch.setenv("HMTRIP_HMC_AUD", VECTORS["aud"])
    import importlib
    from app import web
    importlib.reload(web)
    return web, TestClient(web.app, base_url="https://testserver")


@pytest.fixture
def client(tmp_path, monkeypatch):
    _web, c = _client(tmp_path, monkeypatch)
    return c


def test_a_valid_token_without_an_hmtrip_entry_is_refused(client, monkeypatch):
    """The vectors' `alice` carries no `apps` claim: HMC has not given her hmtrip."""
    monkeypatch.setattr("time.time", lambda: VECTORS["now"])
    r = client.get("/", headers={"Authorization": f"Bearer {_valid_token()}"},
                   follow_redirects=False)
    assert r.status_code == 403


def test_the_header_beats_the_cookie_and_an_invalid_one_is_signed_out(tmp_path, monkeypatch):
    _web, c = _client(tmp_path, monkeypatch, vectors=False)
    hmc.sign_in(c, "hmadmin", "admin")
    c.post("/trips/new", follow_redirects=False)
    assert c.get("/?trip=1", follow_redirects=False).status_code == 200
    user = {"Authorization": "Bearer " + hmc.token("selina", "user")}
    assert c.get("/?trip=1", headers=user, follow_redirects=False).status_code == 404
    bad = {"Authorization": "Bearer not.a.jwt.at.all"}
    r = c.get("/", headers=bad, follow_redirects=False)
    assert r.status_code == 303 and "/_hmc/login" in r.headers["location"]


def test_a_bearer_token_alone_signs_in_and_makes_the_row(tmp_path, monkeypatch):
    from app import accounts, db
    _web, c = _client(tmp_path, monkeypatch, vectors=False)
    r = c.get("/", headers={"Authorization": "Bearer " + hmc.token("alice", "user")},
              follow_redirects=False)
    assert r.status_code == 200
    con = db.connect(str(tmp_path / "t.sqlite"))
    try:
        me = accounts.by_hmc_sub(con, "alice")
        assert me is not None and me.role == "user"
    finally:
        con.close()
