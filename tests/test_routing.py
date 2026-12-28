"""Contract 1.8 routing (hmkit contract/spec.md §11, HMC#10 S5 Part E):
ingest into the person's trip, resolve and undo, search, the events feed.

Tokens are minted with the vendored `hmtoken` against a throwaway key, so
there are two people and the governor, not only the vectors' one `alice`.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import accounts, db

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "hmkit" / "tools"))
import hmcontract as hc  # noqa: E402
import hmtoken  # noqa: E402

SEED = b"hmtrip routing seed, exactly 32b"
KID, AUD = "rt-1", "https://hmc.example"
PDF = b"%PDF-1.4\n% a booking that reads as nothing\n%%EOF\n"


def _bearer(sub: str, level: str = "user") -> dict:
    return {"Authorization": "Bearer " + hmtoken.issue(SEED, KID, "hmc", AUD, sub, apps={"hmtrip": level})}


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "r.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    monkeypatch.setenv("HMTRIP_MAINTENANCE", "0")
    monkeypatch.setenv("HMTRIP_HMC_JWKS", json.dumps(
        {"keys": [hmtoken.jwk(KID, hmtoken.public_key(SEED))]}))
    monkeypatch.setenv("HMTRIP_HMC_AUD", AUD)
    from app import web
    importlib.reload(web)
    con = db.connect(tmp_path / "r.sqlite")
    try:
        for name in ("anna", "ben"):
            accounts.for_person(con, name, "user")
    finally:
        con.close()
    web._jobs.join()
    return web, TestClient(web.app, base_url="https://testserver"), tmp_path


def _ingest(c, sub="anna", body=PDF, name="booking.pdf", ctype="application/pdf", **data):
    return c.post("/api/hm/ingest", headers=_bearer(sub), files={"file": (name, body, ctype)},
                  data=data)


def test_document_declares_1_8_routing(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.29" and hc.routing_doc_errors(doc) == []
    assert doc["ingest"]["hints"] == ["booking", "ticket"] and doc["entities"] == ["document", "gap", "note", "pass", "photo", "record", "trip"]


def test_every_route_refuses_a_stranger(rt):
    _, c, _ = rt
    for method, path in (("POST", "ingest"), ("GET", "resolve?uri=hm://hmtrip/document/1"),
                         ("DELETE", "resolve?uri=hm://hmtrip/document/1"),
                         ("GET", "search?q=x"), ("GET", "events")):
        assert c.request(method, f"/api/hm/{path}").status_code == 401, path


def test_ingest_files_into_a_new_trip_then_the_same_one(rt):
    web, c, tmp = rt
    r = _ingest(c, hint="booking", sha256=hashlib.sha256(PDF).hexdigest())
    assert r.status_code == 201, r.text
    assert hc.ingest_errors(r.json(), "hmtrip") == []
    again = _ingest(c)
    assert again.status_code == 200 and again.json() == {**r.json(), "duplicate": True}
    second = _ingest(c, body=PDF + b"%2\n", name="ticket.pdf")
    web._jobs.join()
    con = db.connect(tmp / "r.sqlite")
    try:
        rows = con.execute("SELECT trip_id, added_by FROM documents ORDER BY id").fetchall()
        anna = accounts.by_hmc_sub(con, "anna")
        # Anna had no trip: one was made, she is on it, and both files went there.
        assert len({r["trip_id"] for r in rows}) == 1 and {r["added_by"] for r in rows} == {anna.id}
        assert accounts.may_access(con, anna, rows[0]["trip_id"])
    finally:
        con.close()
    assert second.status_code == 201


def test_ingest_refusals(rt):
    _, c, _ = rt
    r = c.post("/api/hm/ingest", headers={**_bearer("anna"), "Content-Type": "application/json"},
               content=b"{}")
    assert r.status_code == 415
    assert _ingest(c, hint="schedule").status_code == 400
    assert _ingest(c, sha256="0" * 64).status_code == 400
    assert _ingest(c, body=b"\x00\x01 not text \xff", name="a.txt", ctype="text/plain").status_code == 415
    assert _ingest(c, name="noname", ctype="application/octet-stream").status_code == 201


def test_resolve_undo_and_privacy(rt):
    web, c, _ = rt
    uri = _ingest(c, name="Lisbon hotel.pdf").json()["from"]["uri"]
    web._jobs.join()
    r = c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna"))
    assert r.status_code == 200 and hc.resolve_errors(r.json(), "hmtrip", ["document", "trip"]) == []
    assert r.json()["label"] == "Lisbon hotel.pdf" and r.json()["url"].startswith("files/")
    # Ben is on no trip of Anna's: not found, never forbidden.
    assert c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/resolve", params={"uri": "hm://hmbi/document/1"},
                 headers=_bearer("anna")).status_code == 400
    assert c.delete("/api/hm/resolve", params={"uri": uri}, headers=_bearer("ben")).status_code == 404
    assert c.delete("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna")).status_code == 204
    assert c.delete("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna")).status_code == 404


def test_a_trip_resolves_but_is_never_removed(rt):
    _, c, _ = rt
    _ingest(c)
    rows = c.get("/api/hm/search", params={"q": "20"}, headers=_bearer("anna")).json()["rows"]
    trip = next(r["from"]["uri"] for r in rows if "/trip/" in r["from"]["uri"])
    r = c.get("/api/hm/resolve", params={"uri": trip}, headers=_bearer("anna"))
    assert r.status_code == 200 and r.json()["url"].startswith("?trip=")
    assert c.delete("/api/hm/resolve", params={"uri": trip}, headers=_bearer("anna")).status_code == 403


def test_search(rt):
    web, c, _ = rt
    _ingest(c, name="Ryanair FR1234.pdf")
    web._jobs.join()
    r = c.get("/api/hm/search", params={"q": "fr1234"}, headers=_bearer("anna"))
    assert r.status_code == 200 and hc.search_errors(r.json(), "hmtrip") == []
    assert [x["from"]["label"] for x in r.json()["rows"]] == ["Ryanair FR1234.pdf"]
    assert c.get("/api/hm/search", params={"q": "fr1234"}, headers=_bearer("ben")).json()["rows"] == []
    assert c.get("/api/hm/search", params={"q": ""}, headers=_bearer("anna")).status_code == 400


def test_events_feed(rt):
    web, c, _ = rt
    gov = _bearer("hmc")
    assert c.get("/api/hm/events", headers=_bearer("anna")).status_code == 403
    start = c.get("/api/hm/events", headers=gov).json()["cursor"]
    uri = _ingest(c).json()["from"]["uri"]
    web._jobs.join()
    c.delete("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna"))
    r = c.get("/api/hm/events", params={"after": start}, headers=gov)
    assert r.status_code == 200 and hc.events_errors(r.json(), "hmtrip") == []
    assert [(e["type"], e["via"], e["person"]) for e in r.json()["events"]] == [
        ("added", "ingest", "anna"), ("removed", "ingest", "anna")]
    again = c.get("/api/hm/events", params={"after": r.json()["cursor"]}, headers=gov)
    assert again.json() == {"events": [], "cursor": r.json()["cursor"]}
    assert c.get("/api/hm/events", params={"after": "99"}, headers=gov).status_code == 400


def test_an_upload_on_the_page_is_a_ui_event(rt):
    """The person's own upload reaches HMC as `via: ui`, with who did it."""
    web, c, tmp = rt
    gov = _bearer("hmc")
    _ingest(c)  # gives Anna a trip
    web._jobs.join()
    con = db.connect(tmp / "r.sqlite")
    trip = con.execute("SELECT id FROM trips").fetchone()["id"]
    con.close()
    start = c.get("/api/hm/events", headers=gov).json()["cursor"]
    r = c.post(f"/upload?trip={trip}", headers=_bearer("anna"),
               files={"files": ("page.pdf", PDF + b"%page\n", "application/pdf")})
    assert r.status_code in (200, 303)
    web._jobs.join()
    ev = c.get("/api/hm/events", params={"after": start}, headers=gov).json()["events"]
    assert [(e["type"], e["via"], e["person"]) for e in ev] == [("added", "ui", "anna")]


def test_a_document_id_is_never_reused(rt):
    """§11: a uri is never reused. Undo the newest, upload again: a new id."""
    web, c, _ = rt
    first = _ingest(c).json()["from"]["uri"]
    web._jobs.join()
    assert c.delete("/api/hm/resolve", params={"uri": first}, headers=_bearer("anna")).status_code == 204
    second = _ingest(c, body=PDF + b"%again\n").json()["from"]["uri"]
    assert second != first


def test_ingest_into_a_named_trip(rt):
    """contract 1.26: `into` files the upload in that trip, not the newest one; another
    app's or kind's uri is 400, a trip the person is not on is 404, and neither stores."""
    from datetime import date
    from app import trips
    web, c, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    anna = con.execute("SELECT id FROM users WHERE username='anna'").fetchone()[0]
    older = trips.start(con, anna, "Older", date(2026, 1, 1))
    newer = trips.start(con, anna, "Newer", date(2026, 9, 1))
    ben = con.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
    bens = trips.start(con, ben, "Bens", date(2026, 9, 2))
    con.commit()
    con.close()
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["ingest"]["into"] == ["trip"] and hc.routing_doc_errors(doc) == []
    r = _ingest(c, body=PDF + b"%into\n", into=f"hm://hmtrip/trip/{older}")
    assert r.status_code == 201, r.text
    did = int(r.json()["from"]["uri"].rsplit("/", 1)[1])
    web._jobs.join()
    for bad, st in ((f"hm://hmtrip/document/{did}", 400), ("hm://other/trip/1", 400), ("trip/1", 400),
                    (f"hm://hmtrip/trip/{bens}", 404), ("hm://hmtrip/trip/999", 404)):
        assert _ingest(c, body=PDF + b"%refused\n", into=bad).status_code == st, bad
    con = db.connect(tmp / "r.sqlite")
    assert con.execute("SELECT trip_id FROM documents WHERE id=?", (did,)).fetchone()[0] == older
    assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == 1   # the refusals kept nothing
    con.close()
    # A duplicate stays where it is; without `into` the newest live trip, as before.
    again = _ingest(c, body=PDF + b"%into\n", into=f"hm://hmtrip/trip/{newer}")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    plain = _ingest(c, body=PDF + b"%plain\n")
    web._jobs.join()
    con = db.connect(tmp / "r.sqlite")
    pid = int(plain.json()["from"]["uri"].rsplit("/", 1)[1])
    assert con.execute("SELECT trip_id FROM documents WHERE id=?", (pid,)).fetchone()[0] != older
    con.close()


SHARED = ("Lisbon, invented itinerary\n12.03. TP 1234 BER 07:10 - LIS 09:45\n"
          "Hotel Exemplo, check-in 15:00, ref ABC123\n\u00e7a va\n").encode()


def test_shared_plain_text_is_a_document(rt):
    """hmtrip#209: selected text shared from a phone arrives as one UTF-8 Shared text.txt,
    text/plain; it is declared, filed as a document, read like a .txt, resolvable, a repeat is
    the duplicate, and a text part with another suffix is stored and served as text."""
    web, c, tmp = rt
    assert "text/plain" in c.get("/.well-known/hm-app.json").json()["ingest"]["accepts"]
    r = _ingest(c, body=SHARED, name="Shared text.txt", ctype="text/plain")
    assert r.status_code == 201, r.text
    uri = r.json()["from"]["uri"]
    assert c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna")).status_code == 200
    again = _ingest(c, body=SHARED, name="Shared text.txt", ctype="text/plain")
    assert again.status_code == 200 and again.json()["duplicate"] is True
    web._jobs.join()
    con = db.connect(tmp / "r.sqlite")
    try:
        row = con.execute("SELECT filename, stored_path, text_cache FROM documents").fetchone()
    finally:
        con.close()
    assert row["filename"] == "Shared text.txt" and row["stored_path"].endswith(".txt")
    assert open(row["stored_path"], "rb").read() == SHARED
    assert "TP 1234" in (row["text_cache"] or ""), row["text_cache"]
    r = _ingest(c, body=b"<script>alert(1)</script>\n", name="x.html", ctype="text/plain")
    assert r.status_code == 201 and r.json()["from"]["label"] == "x.html.txt"
