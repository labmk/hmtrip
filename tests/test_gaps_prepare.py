"""hmtrip#127, the last of part 4: the Needs attention panel's `connect` and `stay` as item
actions of a gap, and `prepare` (contract 1.17) on every booking's edit. Invented data only;
the booking reader is a double, never a model."""
from __future__ import annotations

import json

from app import db
from tests.test_routing import _bearer, hc, rt  # noqa: F401  (fixture)
from tests.test_views import _entity, _itinerary, _stay_and_visit, _views

A, B = _bearer("anna"), _bearer("ben")


def _gaps(c, trip):
    t = c.get(f"/api/hm/trips/{trip}", headers=A).json()
    return {g["code"]: g for g in (c.get("/api/hm/gaps/" + u.rsplit("/", 1)[1], headers=A).json()
                                   for u in t["gaps"])}


def _count(rt, table="items"):
    con = db.connect(rt[2] / "r.sqlite")
    try:
        return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def test_the_declaration_names_both_remedies_and_the_prepared_edits(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert hc.views_errors(_views(c), doc) == []
    gap = _entity(c, "gap")
    acts = {a["id"]: a for a in gap["actions"]}
    assert list(acts) == ["ignore", "connect", "stay"]
    assert acts["connect"]["path"] == "api/hm/gaps/{id}/connect" and acts["connect"]["method"] == "POST"
    assert acts["connect"]["when"] == {"code": ["location_discontinuity"]}
    assert [f["key"] for f in acts["connect"]["form"]] == ["mode"]
    assert acts["stay"]["when"] == {"code": ["unaccounted_nights"]}
    assert [f["key"] for f in acts["stay"]["form"]] == ["place"]
    edits = [a for a in _entity(c, "record")["actions"] if a["id"].startswith("edit-")]
    assert len(edits) == 5 and {a["prepare"] for a in edits} == {"api/hm/records/{id}/proposal"}


def test_connect_is_the_panels_connect_with_the_gaps_own_legs(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    gap = _gaps(c, trip)["location_discontinuity"]
    assert gap["code"] == "location_discontinuity" and len(gap["records"]) == 2
    before = _count(rt)
    path = f"/api/hm/gaps/{gap['id']}/connect"
    # Refusals change nothing: a stranger and a stale id are 404, another kind of warning,
    # an unknown key and a wrong type are 400 naming the key.
    assert c.post(path, json={"mode": "taxi"}, headers=B).status_code == 404
    assert c.post("/api/hm/gaps/1-deadbeef/connect", json={}, headers=A).status_code == 404
    nights = _gaps(c, trip)["unaccounted_nights"]
    wrong = c.post(f"/api/hm/gaps/{nights['id']}/connect", json={}, headers=A)
    assert wrong.status_code == 400 and "not a break" in wrong.json()["error"]
    bad = c.post(path, json={"how": "taxi"}, headers=A)
    assert bad.status_code == 400 and bad.json()["error"].startswith("how:")
    bad = c.post(path, json={"mode": 3}, headers=A)
    assert bad.status_code == 400 and bad.json()["error"].startswith("mode:")
    assert c.post(path, json=["taxi"], headers=A).status_code == 400
    assert _count(rt) == before
    # The write: a taxi from where the flight lands to where the train leaves.
    done = c.post(path, json={"mode": " Taxi "}, headers={**A, "Idempotency-Key": "k-connect-1"})
    assert done.status_code == 200, done.text
    ent = _entity(c, "trip")
    assert hc.item_errors(done.json(), ent) == []
    assert len(done.json()["itinerary"]) == 3
    recs = [c.get("/api/hm/records/" + u.rsplit("/", 1)[1], headers=A).json() for u in done.json()["itinerary"]]
    taxi = next(r for r in recs if r["mode"] == "taxi")
    assert (taxi["from"], taxi["to"]) == ("Tashkent", "Samarkand")
    # As the page's form writes it (records.connect): leaves at the flight's landing, is
    # there for the train, both wall clocks.
    assert taxi["day"] == "2026-08-18" and taxi["clock"].startswith("00:10")
    assert gap["id"] not in [g["id"] for g in c.get("/api/hm/gaps", headers=A).json()["items"]]
    # The same key again is answered, not run again.
    again = c.post(path, json={"mode": " Taxi "}, headers={**A, "Idempotency-Key": "k-connect-1"})
    assert again.status_code == 200 and again.content == done.content and _count(rt) == before + 1
    # With no key it is a stale target now.
    assert c.post(path, json={"mode": "taxi"}, headers=A).status_code == 404


def test_stay_is_the_panels_add_stay_for_the_gaps_nights(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    nights = _gaps(c, trip)["unaccounted_nights"]
    path = f"/api/hm/gaps/{nights['id']}/stay"
    before = _count(rt)
    assert c.post(path, json={"place": "Anna"}, headers=B).status_code == 404
    wrong = c.post(f"/api/hm/gaps/{_gaps(c, trip)['location_discontinuity']['id']}/stay", json={}, headers=A)
    assert wrong.status_code == 400
    assert c.post(path, json={"place": 7}, headers=A).json()["error"].startswith("place:")
    assert c.post(path, json={"mode": "x"}, headers=A).json()["error"].startswith("mode:")
    assert _count(rt) == before
    done = c.post(path, json={"place": "Friend's flat"}, headers=A)
    assert done.status_code == 200 and hc.item_errors(done.json(), _entity(c, "trip")) == []
    recs = [c.get("/api/hm/records/" + u.rsplit("/", 1)[1], headers=A).json() for u in done.json()["itinerary"]]
    stay = next(r for r in recs if r["type"] == "lodging")
    assert stay["place"] == "Friend's flat" and stay["day"] == nights["starts"] and stay["nights"] == 4
    # The nights are covered: that warning is gone, and an empty place is just "Stay".
    assert "unaccounted_nights" not in _gaps(c, trip)


def test_if_match_refuses_a_gap_connected_since_the_draft(rt):
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    gap = _gaps(c, trip)["location_discontinuity"]
    uri = f"hm://hmtrip/gap/{gap['id']}"
    walk = c.get("/api/hm/sync", headers=A).json()
    rev = next(ch["rev"] for ch in walk["changes"] if ch["uri"] == uri)
    path = f"/api/hm/gaps/{gap['id']}/connect"
    # A stale revision is refused with the current item and nothing is written.
    before = _count(rt)
    stale = c.post(path, json={"mode": "tram"}, headers={**A, "If-Match": f'"{rev + 99}"'})
    assert stale.status_code == 412 and stale.json()["current"]["id"] == gap["id"] and _count(rt) == before
    ok = c.post(path, json={"mode": "tram"}, headers={**A, "If-Match": f'"{rev}"'})
    assert ok.status_code == 200 and ok.headers["ETag"].startswith('"')
    # The warning is a tombstone now, and the ETag is its revision.
    gone = c.post(path, json={"mode": "tram"}, headers={**A, "If-Match": f'"{rev}"'})
    assert gone.status_code == 410 and gone.json()["tombstone"]["deleted"] is True


# --- prepare ------------------------------------------------------------------------------

READ = """Booking confirmation. Hotel Lumen, 1 Example Road, Samarkand. Check-in 18 August 2026,
check-out 22 August 2026. Confirmation LUMEN-42, door code 4711, three adults."""


def _lodging_with_a_document(rt):
    from app.extract import reconcile
    from app.model import ExtractedItem
    trip, doc = _itinerary(rt)
    stay, _, _ = _stay_and_visit(rt, trip, doc)
    con = db.connect(rt[2] / "r.sqlite")
    try:
        con.execute("UPDATE documents SET text_cache=? WHERE id=?", (READ, doc))
        con.execute("INSERT OR IGNORE INTO item_documents (item_id, document_id) VALUES (?, ?)", (stay, doc))
        con.commit()
    finally:
        con.close()
    return trip, stay


def _double(monkeypatch, items, error=None, calls=None):
    """The booking reader as a double: what path B returns, with no network."""
    from app.extract import llm
    from app.model import ExtractedItem

    def extract(text, hint=None, job="", two_pass=True):
        if calls is not None:
            calls.append((hint, job))
        return llm.LLMResult([ExtractedItem(k, f, 0.7) for k, f in items], "{}", "test/model", error)
    monkeypatch.setattr(llm, "extract", extract)
    monkeypatch.setenv("HMTRIP_LLM", "ollama")


def test_prepare_answers_the_records_values_and_the_readers_proposals(rt, monkeypatch):
    trip, stay = _lodging_with_a_document(rt)
    _, c, _ = rt
    calls = []
    _double(monkeypatch, [("lodging", {"place_name": "Hotel Lumen Samarkand", "confirmation": "LUMEN-42",
                                       "access_code": "4711", "guests": "3 adults",
                                       "address": "1 Example Road, Samarkand"})], calls=calls)
    before = _count(rt, "item_fields")
    r = c.post(f"/api/hm/records/{stay}/proposal", json={}, headers=A)
    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out) == {"values", "proposals"}
    # What the record holds opens the form; the reader's differing text is beside it; a blank
    # box starts with the reader's value (confirmation was blank, guests was blank).
    assert out["values"]["place"] == "Hotel Lumen" and out["proposals"] == {"place": "Hotel Lumen Samarkand"}
    assert out["values"]["confirmation"] == "LUMEN-42" and out["values"]["guests"] == "3 adults"
    form = {f["key"] for a in _entity(c, "record")["actions"] if a["id"] == "edit-lodging" for f in a["form"]}
    assert set(out["values"]) <= form and set(out["proposals"]) <= form
    assert [h for h, _ in calls] == ["b0.pdf"]
    # Preparing writes nothing: not a field row, not a record.
    assert _count(rt, "item_fields") == before


def test_prepare_checks_access_before_any_model_call_and_names_refusals(rt, monkeypatch):
    trip, stay = _lodging_with_a_document(rt)
    _, c, _ = rt
    calls = []
    _double(monkeypatch, [("lodging", {"place_name": "x"})], calls=calls)
    assert c.post(f"/api/hm/records/{stay}/proposal", json={}).status_code == 401
    assert c.post(f"/api/hm/records/{stay}/proposal", json={}, headers=B).status_code == 404
    assert c.post("/api/hm/records/9999/proposal", json={}, headers=A).status_code == 404
    assert c.post("/api/hm/records/nope/proposal", json={}, headers=A).status_code == 404
    assert c.post(f"/api/hm/records/{stay}/proposal", json={"place": "x"}, headers=A).status_code == 400
    assert c.post(f"/api/hm/records/{stay}/proposal", content=b"not json", headers=A).status_code == 400
    assert calls == []


def test_prepare_is_503_when_the_reader_fails_and_values_alone_when_it_is_off(rt, monkeypatch):
    trip, stay = _lodging_with_a_document(rt)
    _, c, _ = rt
    _double(monkeypatch, [], error="HTTP 500: model unavailable")
    r = c.post(f"/api/hm/records/{stay}/proposal", json={}, headers=A)
    assert r.status_code == 503 and "not available" in r.json()["error"]
    monkeypatch.setenv("HMTRIP_LLM", "")
    off = c.post(f"/api/hm/records/{stay}/proposal", json={}, headers=A)
    assert off.status_code == 200 and off.json()["proposals"] == {} and off.json()["values"]["place"] == "Hotel Lumen"


def test_a_saved_proposal_is_the_ordinary_edit(rt, monkeypatch):
    """Only Save writes: the form's values go to `edit-lodging`, and a failed save is a 400
    naming the key with the record unchanged, so the phone keeps its draft."""
    trip, stay = _lodging_with_a_document(rt)
    _, c, _ = rt
    bad = c.patch(f"/api/hm/records/{stay}/lodging", json={"place": "ok", "starts": "tomorrow"}, headers=A)
    assert bad.status_code == 400 and bad.json()["error"].startswith("starts:")
    assert c.get(f"/api/hm/records/{stay}", headers=A).json()["place"] == "Hotel Lumen"
    good = c.patch(f"/api/hm/records/{stay}/lodging", json={"place": "Hotel Lumen Samarkand"}, headers=A)
    assert good.status_code == 200 and good.json()["place"] == "Hotel Lumen Samarkand"
    assert c.patch(f"/api/hm/records/{stay}/lodging", json={"place": "x"}, headers=B).status_code == 404
