"""`/metrics`, and who is allowed to read it.

Until this existed the only signal about this app was a blackbox HTTP probe —
*is it answering*, not *is it healthy*. The numbers were all there, computed for
the administration page and rendered into a `<dl>` where nothing can scrape them
(hmtrip#42).

The half worth testing hardest is the gate. This app is published through a
tunnel, so the internet reaches it, and `/metrics` says how many trips and
travellers exist and how often sign-ins fail.
"""
from __future__ import annotations

import importlib
import os

import pytest
from fastapi.testclient import TestClient

from tests import hmc


def _client(tmp_path, monkeypatch, *, token: str = ""):
    from app import web
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_METRICS_TOKEN", token)
    importlib.reload(web)
    return TestClient(web.app, base_url="https://testserver")


@pytest.fixture
def client(tmp_path, monkeypatch):
    return _client(tmp_path, monkeypatch)


def metrics(text: str) -> dict[str, str]:
    """Sample lines only, keyed by name — the HELP/TYPE headers are asserted
    separately because a scrape rejects a body whose types disagree."""
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition(" ")
            out[name] = value
    return out


# --- the gate -------------------------------------------------------------

@pytest.mark.parametrize("headers", [
    {},                                       # the socket peer, on the LAN
    {"x-forwarded-for": "192.168.1.44"},       # a LAN client through Traefik
    {"x-forwarded-for": "192.168.1.9, 192.168.1.10"},
])
def test_a_private_caller_is_let_in(client, headers):
    assert client.get("/metrics", headers=headers).status_code == 200


@pytest.mark.parametrize("headers", [
    {"x-forwarded-for": "8.8.8.8"},
    # THE ONE THAT MATTERS. `_client_ip()` takes the LEFTMOST entry, which is
    # right for banning and wrong for an authorisation gate: a caller sends
    # their own X-Forwarded-For and Cloudflare APPENDS to it rather than
    # replacing it, so the leftmost value is attacker-controlled. The gate reads
    # every address in the chain and refuses if any one of them is routable —
    # entries can be added, but the real one the edge appends cannot be removed.
    {"x-forwarded-for": "127.0.0.1, 8.8.8.8"},
    {"x-forwarded-for": "10.0.0.1, 8.8.8.8, 10.0.0.2"},
    # CF-Connecting-IP is set by Cloudflare and cannot be forged past it, so its
    # presence means the request came through the tunnel — WAN — whatever the
    # addresses claim.
    {"cf-connecting-ip": "10.0.0.1"},
])
def test_a_caller_from_the_internet_is_not(client, headers):
    r = client.get("/metrics", headers=headers)
    assert r.status_code == 404, r.text[:200]


def test_it_is_404_and_not_401(client):
    """An authentication prompt confirms there is something here worth coming
    back for."""
    r = client.get("/metrics", headers={"x-forwarded-for": "8.8.8.8"})
    assert r.status_code == 404
    assert "www-authenticate" not in {k.lower() for k in r.headers}


def test_a_token_lets_a_remote_scraper_in(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch, token="s3cret")
    wan = {"x-forwarded-for": "8.8.8.8"}
    assert c.get("/metrics", headers=wan).status_code == 404
    assert c.get("/metrics", headers={**wan, "authorization": "Bearer nope"}
                 ).status_code == 404
    assert c.get("/metrics", headers={**wan, "authorization": "Bearer s3cret"}
                 ).status_code == 200


def test_with_no_token_set_there_is_no_way_in_from_outside(client):
    """An unset token must mean "nobody", never "anybody"."""
    assert client.get("/metrics", headers={"x-forwarded-for": "8.8.8.8",
                                           "authorization": "Bearer "}
                      ).status_code == 404


# --- the numbers ----------------------------------------------------------

def test_it_counts_what_the_admin_page_counts(client):
    from app import db
    from app.extract import reconcile
    from app.model import ExtractedItem
    hmc.sign_in(client)
    client.post("/trips/new", follow_redirects=False)
    con = db.connect(os.environ["HMTRIP_DB"])
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "A", "start_local": "2026-08-17T11:00:00",
        "from_name": "Malaga", "to_name": "Madrid"}, 1.0).clean(), "human", None)])
    con.commit()

    m = metrics(client.get("/metrics").text)
    assert m["hmtrip_trips_total"] == "1"
    assert m["hmtrip_items_total"] == "1"
    assert m["hmtrip_documents_total"] == "0"
    assert m["hmtrip_users_total"] == "1"
    assert int(m["hmtrip_schema_version"]) >= 13
    assert m['hmtrip_build_info{version="'
             + client.get("/version").json()["version"] + '"}'] == "1"


def test_every_sample_has_a_help_and_a_type(client):
    """A scrape rejects a body whose declarations and samples disagree, and a
    metric with no HELP is one nobody can interpret six months later."""
    text = client.get("/metrics").text
    declared_help = {l.split()[2] for l in text.splitlines() if l.startswith("# HELP")}
    declared_type = {l.split()[2] for l in text.splitlines() if l.startswith("# TYPE")}
    for name in metrics(text):
        base = name.split("{")[0]
        assert base in declared_help, f"{base} has no HELP"
        assert base in declared_type, f"{base} has no TYPE"


def test_the_queue_reports_depth_and_age(client):
    """A depth alone cannot tell a busy minute from a wedged worker, which is
    the thing worth alerting on."""
    from app import metrics as met, web
    with web._pending_lock:
        web._queued_at.append(__import__("time").monotonic() - 90)
    depth, oldest = web.queue_state()
    assert depth == 1 and 89 <= oldest <= 95
    m = metrics(client.get("/metrics").text)
    assert m["hmtrip_queue_depth"] == "1"
    assert float(m["hmtrip_queue_oldest_seconds"]) >= 89
    with web._pending_lock:
        web._queued_at.clear()
    assert met.age_of(None) == 0.0


def test_extractions_are_broken_down_by_engine_and_outcome(client):
    from app import db, trips
    from datetime import date
    con = db.connect(os.environ["HMTRIP_DB"])
    trips.create(con, date(2026, 8, 17))
    con.execute("INSERT INTO documents(trip_id, sha256, filename, byte_size, "
                "stored_path) VALUES(1,'x','a.pdf',1,'/x')")
    for engine, status in (("kitinerary", "ok"), ("kitinerary", "empty"),
                           ("llm", "ok")):
        con.execute("INSERT INTO extractions(document_id, path, engine, status) "
                    "VALUES(1,'A',?,?)", (engine, status))
    con.commit()
    m = metrics(client.get("/metrics").text)
    assert m['hmtrip_extractions_total{engine="kitinerary",status="ok"}'] == "1"
    assert m['hmtrip_extractions_total{engine="kitinerary",status="empty"}'] == "1"
    assert m['hmtrip_extractions_total{engine="llm",status="ok"}'] == "1"


def test_a_label_value_cannot_break_the_format(client):
    """`status` has carried an extractor's own word before now."""
    from app import metrics as met
    assert met._label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'


def test_the_scrape_never_touches_the_session(client):
    """It is read by Prometheus, which has no cookie and must not be redirected
    to /login like every other route in this app."""
    r = client.get("/metrics", follow_redirects=False)
    assert r.status_code == 200
    assert "text/plain" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-store"


def test_every_declared_series_is_exposed(client):
    """Contract 1.10 §12 (HMC#62 part 5): HMC draws a panel per declared series, so a name the
    exposition lacks would be an empty panel."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
    import hmcontract as hc
    obs = client.get("/.well-known/hm-app.json").json()["observability"]
    text = client.get("/" + obs["metrics"]).text
    missing = [s["name"] for s in obs["series"] if not hc.series_seen(text, s["name"])]
    assert not missing and len({s["name"] for s in obs["series"]}) == len(obs["series"])
