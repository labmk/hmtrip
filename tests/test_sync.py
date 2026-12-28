"""Contract 1.29 §16, the carried copy (app/sync.py, docs/architecture.md, "The carried copy and the outbox"): the walk, tombstones and `revoked`, the stale cursor, and the
outbox's headers on the views actions, checked with the vendored validators."""
from __future__ import annotations

import hashlib
import shutil
import uuid

from app import accounts, db, immich, photocopy, photos, sync
from tests.test_routing import _bearer, hc, rt  # noqa: F401  (fixture)
from tests.test_views import _itinerary, _views

A = _bearer("anna")


def _entities(c):
    return {e["kind"]: e for e in _views(c)["entities"]}


def _walk(c, who=A, since=None, limit=None):
    """Every page of one walk: (as_of, scope, changes)."""
    ents = _entities(c)
    params = {k: v for k, v in (("since", since), ("limit", limit)) if v is not None}
    pages, nexts = [], set()
    while True:
        r = c.get("/api/hm/sync", params=params, headers=who)
        assert r.status_code == 200, r.text
        body = r.json()
        assert hc.sync_page_errors(body, "hmtrip", sync.KINDS, ents,
                                   {c["id"] for c in photocopy.OFFLINE}) == [], body
        pages.append(body)
        if body["next"] is None:
            break
        assert body["next"] not in nexts
        nexts.add(body["next"])
        params["after"] = body["next"]
    assert len({p["as_of"] for p in pages}) == 1 and len({p["scope"] for p in pages}) == 1
    return pages[0]["as_of"], pages[0]["scope"], [ch for p in pages for ch in p["changes"]]


def _con(rt):
    return db.connect(rt[2] / "r.sqlite")


def _uid(rt, name):
    con = _con(rt)
    try:
        return con.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
    finally:
        con.close()


def test_the_document_declares_sync_and_it_is_valid(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["sync"] == {"url": "api/hm/sync", "kinds": ["document", "gap", "note", "pass", "photo", "record", "trip"],
                           "stage": "api/hm/stage", "offline": photocopy.OFFLINE}
    assert hc.sync_doc_errors(doc, _views(c)) == []
    assert c.get("/api/hm/sync").status_code == 401


def test_snapshot_pages_carry_every_item_once_then_since_is_empty(rt):
    trip, doc = _itinerary(rt)
    web, c, tmp = rt
    as_of, scope, changes = _walk(c, limit=2)
    uris = [ch["uri"] for ch in changes]
    assert len(uris) == len(set(uris)) and not any(ch.get("deleted") for ch in changes)
    t = c.get(f"/api/hm/trips/{trip}", headers=A).json()
    assert set(uris) == {f"hm://hmtrip/trip/{trip}", *t["documents"], *t["itinerary"], *t["gaps"],
                         *t["notes"]}
    # The item is the detail path's (the live board aside, module docstring).
    rec = next(ch for ch in changes if ch["uri"] == t["itinerary"][0])
    detail = c.get("/api/hm/records/" + t["itinerary"][0].rsplit("/", 1)[1], headers=A).json()
    assert {k: v for k, v in rec["item"].items() if v is not None} == \
        {k: v for k, v in detail.items() if v is not None}
    # A document's original is a resource, with the stored file's own hash.
    d = next(ch for ch in changes if ch["uri"] == f"hm://hmtrip/document/{doc}")
    con = _con(rt)
    try:
        stored = con.execute("SELECT stored_path FROM documents WHERE id=?", (doc,)).fetchone()[0]
    finally:
        con.close()
    original = d["resources"][0]
    assert original["path"] == f"files/{doc}" and not original["optional"]
    assert original["sha256"] == hashlib.sha256(open(stored, "rb").read()).hexdigest()
    assert c.get(web.url("/" + original["path"]), headers=A).status_code == 200
    # Nothing changed: the next walk from as_of is empty and keeps the scope.
    again, same, nothing = _walk(c, since=as_of)
    assert nothing == [] and again == as_of and same == scope
    # Ben sees none of it, under his own scope.
    _, ben_scope, none = _walk(c, _bearer("ben"))
    assert none == [] and ben_scope != scope


def test_an_edit_and_a_delete_arrive_by_since(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    as_of, _, _ = _walk(c)
    n = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "bring the adapter"}, headers=A)
    note = n.headers["Location"]
    after_note, _, changes = _walk(c, since=as_of)
    by = {ch["uri"]: ch for ch in changes}
    # The note, and the trip that lists it; nothing else moved.
    assert set(by) == {note, f"hm://hmtrip/trip/{trip}"} and by[note]["item"]["body"] == "bring the adapter"
    assert n.headers["ETag"] == f'"{by[note]["rev"]}"'
    nid = note.rsplit("/", 1)[1]
    gone = c.delete(f"/api/hm/notes/{nid}", headers=A)
    assert gone.status_code == 204
    _, _, changes = _walk(c, since=after_note)
    stone = next(ch for ch in changes if ch["uri"] == note)
    assert stone == {"uri": note, "rev": stone["rev"], "deleted": True}
    assert gone.headers["ETag"] == f'"{stone["rev"]}"'
    # A snapshot leaves the tombstone out.
    assert note not in {ch["uri"] for ch in _walk(c)[2]}


def test_unsharing_a_trip_revokes_its_items_and_sharing_brings_them(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    ben = _bearer("ben")
    as_of, scope, _ = _walk(c, ben)
    con = _con(rt)
    try:
        accounts.add_to_trip(con, trip, _uid(rt, "ben"))
        con.commit()
    finally:
        con.close()
    shared, again, changes = _walk(c, ben, since=as_of)
    assert again == scope and f"hm://hmtrip/trip/{trip}" in {ch["uri"] for ch in changes}
    held = {ch["uri"] for ch in changes}
    con = _con(rt)
    try:
        accounts.remove_from_trip(con, trip, _uid(rt, "ben"))
        con.commit()
    finally:
        con.close()
    _, _, changes = _walk(c, ben, since=shared)
    assert {ch["uri"] for ch in changes} == held
    assert all(ch["deleted"] and ch["reason"] == "revoked" for ch in changes)


def test_a_change_during_a_walk_waits_for_the_next(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    first = c.get("/api/hm/sync", params={"limit": 1}, headers=A).json()
    as_of = first["as_of"]
    c.patch(f"/api/hm/trips/{trip}", json={"name": "Renamed mid-walk"}, headers=A)
    rest = []
    after = first["next"]
    while after:
        page = c.get("/api/hm/sync", params={"limit": 1, "after": after}, headers=A).json()
        assert page["as_of"] == as_of
        rest += page["changes"]
        after = page["next"]
    # The trip changed after as_of: it is not on a later page with its new name.
    assert all(ch["item"]["name"] != "Renamed mid-walk" for ch in first["changes"] + rest
               if ch["uri"] == f"hm://hmtrip/trip/{trip}")
    _, _, changes = _walk(c, since=as_of)
    assert next(ch for ch in changes if ch["uri"] == f"hm://hmtrip/trip/{trip}")["item"]["name"] == "Renamed mid-walk"


def test_bad_and_stale_cursors(rt):
    _itinerary(rt)
    web, c, tmp = rt
    as_of, _, _ = _walk(c)
    for params in ({"since": "abc"}, {"limit": "0"}, {"limit": "501"}, {"after": "nope"}):
        assert c.get("/api/hm/sync", params=params, headers=A).status_code == 400, params
    page = c.get("/api/hm/sync", params={"limit": 1}, headers=A).json()
    # Someone else's cursor is not one.
    assert c.get("/api/hm/sync", params={"after": page["next"]}, headers=_bearer("ben")).status_code == 400
    assert c.get("/api/hm/sync", params={"since": str(as_of + 1000)}, headers=A).status_code == 410
    # Tombstones pruned past a cursor: 410, a snapshot still answers.
    con = _con(rt)
    try:
        sync._set_meta(con, "sync_floor", as_of + 1)
        con.commit()
    finally:
        con.close()
    assert c.get("/api/hm/sync", params={"since": str(as_of)}, headers=A).status_code == 410
    assert c.get("/api/hm/sync", params={"after": page["next"]}, headers=A).status_code == 200
    _walk(c)


def test_a_restore_lifts_every_cursor_handed_out_before_it(rt):
    _itinerary(rt)
    _, c, tmp = rt
    as_of, _, _ = _walk(c)
    old = sync.counter_of(str(tmp / "r.sqlite"))
    assert old == as_of
    con = _con(rt)
    try:
        sync.lift(con, old)
    finally:
        con.close()
    assert c.get("/api/hm/sync", params={"since": str(as_of)}, headers=A).status_code == 410
    fresh, _, changes = _walk(c)
    assert changes and _walk(c, since=fresh)[2] == []


def test_a_repeated_operation_is_answered_once(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    key = {**A, "Idempotency-Key": str(uuid.uuid4())}
    one = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "once"}, headers=key)
    two = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "once"}, headers=key)
    assert one.status_code == two.status_code == 200
    assert one.json() == two.json() and one.headers["Location"] == two.headers["Location"]
    assert one.headers["ETag"] == two.headers["ETag"]
    assert len(c.get("/api/hm/notes", params={"q": "once"}, headers=A).json()["items"]) == 1
    # The same key for another request runs nothing.
    other = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "twice"}, headers=key)
    assert other.status_code == 409
    assert c.get("/api/hm/notes", params={"q": "twice"}, headers=A).json()["items"] == []
    # Keys are per person: Ben's same key is his own, and his request is 404.
    assert c.post(f"/api/hm/trips/{trip}/notes", json={"body": "once"},
                  headers={**_bearer("ben"), "Idempotency-Key": key["Idempotency-Key"]}).status_code == 404
    # A create answers the trip; Location names the booking it made.
    b = c.post(f"/api/hm/trips/{trip}/records/wish", json={"place": "Registan at dusk"},
               headers={**A, "Idempotency-Key": str(uuid.uuid4())})
    assert b.status_code == 200 and b.json()["id"] == str(trip)
    rid = b.headers["Location"].removeprefix("hm://hmtrip/record/")
    assert c.get(f"/api/hm/records/{rid}", headers=A).json()["place"] == "Registan at dusk"
    t = c.post("/api/hm/trips", json={"name": "Second trip"}, headers=A)
    assert t.status_code == 201 and t.headers["Location"] == f"hm://hmtrip/trip/{t.json()['id']}"


def test_if_match_refuses_an_edit_from_an_older_copy(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    n = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "v1"}, headers=A)
    nid, rev = n.headers["Location"].rsplit("/", 1)[1], n.headers["ETag"]
    ok = c.patch(f"/api/hm/notes/{nid}", json={"body": "v2"}, headers={**A, "If-Match": rev})
    assert ok.status_code == 200 and ok.headers["ETag"] != rev
    # The same draft base again: 412, the current note, nothing written.
    stale = c.patch(f"/api/hm/notes/{nid}", json={"body": "v3"}, headers={**A, "If-Match": rev})
    assert stale.status_code == 412
    assert stale.json()["current"]["body"] == "v2" and f'"{stale.json()["rev"]}"' == ok.headers["ETag"]
    assert c.get(f"/api/hm/notes/{nid}", headers=A).json()["body"] == "v2"
    for bad in ("3", '"x"', '""', "*"):
        assert c.patch(f"/api/hm/notes/{nid}", json={"body": "v4"},
                       headers={**A, "If-Match": bad}).status_code == 400, bad
    # Access first: Ben's If-Match is 404, not 412.
    assert c.patch(f"/api/hm/notes/{nid}", json={"body": "x"},
                   headers={**_bearer("ben"), "If-Match": rev}).status_code == 404
    # Deleted: 410 with the tombstone, for an edit and for a delete.
    assert c.delete(f"/api/hm/notes/{nid}", headers={**A, "If-Match": ok.headers["ETag"]}).status_code == 204
    for method, body in (("PATCH", {"body": "v5"}), ("DELETE", None)):
        gone = c.request(method, f"/api/hm/notes/{nid}", json=body, headers={**A, "If-Match": ok.headers["ETag"]})
        assert gone.status_code == 410, method
        assert gone.json()["tombstone"]["uri"] == f"hm://hmtrip/note/{nid}" and gone.json()["tombstone"]["deleted"]
    # Without If-Match a write is unconditional, as the web's.
    rec = c.get(f"/api/hm/trips/{trip}", headers=A).json()["itinerary"][0].rsplit("/", 1)[1]
    e = c.patch(f"/api/hm/records/{rec}/transport", json={"coach": "9"}, headers=A)
    assert e.status_code == 200 and e.headers["ETag"]
    assert c.patch(f"/api/hm/records/{rec}/transport", json={"coach": "8"},
                   headers={**A, "If-Match": e.headers["ETag"]}).status_code == 200


# --- the complete copy (hmtrip#137) --------------------------------------------

def _three_pages(tag=b""):
    """An invented three-page booking: blank pages, which poppler still draws."""
    import io

    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=200, height=200)
    w.add_metadata({"/Title": "invented " + tag.decode()})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _last_doc(rt):
    con = _con(rt)
    try:
        return con.execute("SELECT max(id) FROM documents").fetchone()[0]
    finally:
        con.close()


def _changes(c, who=A):
    return {ch["uri"]: ch for ch in _walk(c, who)[2]}


def test_a_three_page_pdf_carries_all_three_rendered_pages(rt):
    import pytest

    from app import pages
    if not pages.available():
        pytest.skip("poppler (pdftoppm/pdfinfo) not installed here")
    from tests.test_routing import _ingest
    web, c, _ = rt
    r = _ingest(c, body=_three_pages(), name="scan.pdf")
    assert r.status_code == 201, r.text
    web._jobs.join()
    did = str(_last_doc(rt))
    d = _changes(c)[f"hm://hmtrip/document/{did}"]
    paths = [x["path"] for x in d["resources"]]
    assert paths == [f"files/{did}", *(f"files/{did}/page/{n}.jpg" for n in (1, 2, 3))]
    assert d["item"]["pages"] == 3 and not any(x["optional"] for x in d["resources"])
    for x in d["resources"]:
        got = c.get(web.url("/" + x["path"]), headers=A)
        assert got.status_code == 200 and hashlib.sha256(got.content).hexdigest() == x["sha256"], x


def test_every_rendered_page_is_a_required_resource(rt, monkeypatch):
    """The loop over pages, without poppler: the count says three, so three are carried."""
    from app import pages
    from tests.test_routing import _ingest
    web, c, tmp = rt
    r = _ingest(c, body=_three_pages(b"b"), name="scan.pdf")
    assert r.status_code == 201, r.text
    web._jobs.join()
    did = _last_doc(rt)

    def fake_render(source, doc_id, n):
        out = tmp / f"p{doc_id}-{n}.jpg"
        out.write_bytes(b"\xff\xd8page %d" % n)
        return out
    monkeypatch.setattr(pages, "count_for", lambda con, d: 3)
    monkeypatch.setattr(pages, "render", fake_render)
    d = _changes(c)[f"hm://hmtrip/document/{did}"]
    assert [x["path"] for x in d["resources"]] == [f"files/{did}", *(f"files/{did}/page/{n}.jpg" for n in (1, 2, 3))]
    assert all(not x["optional"] and x["mime"] in ("application/pdf", "image/jpeg") for x in d["resources"])


def test_the_document_carries_the_text_the_web_search_reads(rt):
    """A search term that is only on page 2 of a scan finds its document from the carried
    copy alone, with no endpoint and no extraction (hmtrip#137)."""
    from tests.test_routing import _ingest
    web, c, _ = rt
    ent = _entities(c)["document"]
    assert {"key": "text", "type": "text", "label": {"en": "Text", "ru": "Текст", "de": "Text"}} in ent["fields"]
    r = _ingest(c, body=_three_pages(b"a"), name="scan.pdf")
    web._jobs.join()
    did = str(_last_doc(rt))
    con = _con(rt)
    try:
        con.execute("UPDATE documents SET text_cache=? WHERE id=?",
                    ("Page one: Hotel Example, 2 nights.\fPage two: late checkin code QUOKKA-77", did))
        con.commit()
    finally:
        con.close()
    item = _changes(c)[f"hm://hmtrip/document/{did}"]["item"]
    assert "QUOKKA-77" in item["text"]
    assert c.get(f"/api/hm/documents/{did}", headers=A).json()["text"] == item["text"]
    # A list row leaves it out, as `pages`; the web's own search matches the same words.
    lst = c.get("/api/hm/documents", params={"q": "quokka-77"}, headers=A).json()
    assert [i["id"] for i in lst["items"]] == [did] and "text" not in lst["items"][0]
    assert hc.item_errors(item, ent) == []


def test_a_document_never_read_is_read_by_the_same_extraction(rt):
    from tests.test_routing import _ingest
    web, c, tmp = rt
    assert _ingest(c, body=_three_pages(b"c"), name="scan.pdf").status_code == 201
    web._jobs.join()
    trip = _trip_of_doc(rt, _last_doc(rt))
    f = tmp / "ferry.txt"
    f.write_text("Tickets for the harbour ferry, row 9\n")
    con = _con(rt)
    try:
        # A row from before ingest kept the text: NULL, not "".
        did = con.execute(
            "INSERT INTO documents(trip_id, sha256, filename, byte_size, stored_path, text_cache) "
            "VALUES(?, ?, 'ferry.txt', ?, ?, NULL)",
            (trip, hashlib.sha256(f.read_bytes()).hexdigest(), f.stat().st_size, str(f))).lastrowid
        con.commit()
    finally:
        con.close()
    assert "harbour ferry" in c.get(f"/api/hm/documents/{did}", headers=A).json()["text"]
    # A GET writes nothing; the walk keeps what it read.
    assert _text_cache(rt, did) is None
    assert "harbour ferry" in _changes(c)[f"hm://hmtrip/document/{did}"]["item"]["text"]
    assert "harbour ferry" in _text_cache(rt, did)


def _text_cache(rt, did):
    con = _con(rt)
    try:
        return con.execute("SELECT text_cache FROM documents WHERE id=?", (did,)).fetchone()[0]
    finally:
        con.close()


def _trip_of_doc(rt, did):
    con = _con(rt)
    try:
        return con.execute("SELECT trip_id FROM documents WHERE id=?", (did,)).fetchone()[0]
    finally:
        con.close()


def test_the_trip_carries_its_kit_and_calendar_as_the_bytes_the_routes_serve(rt):
    # The walk logs and drops a kit it cannot render, so a missing font would surface as a
    # missing resource; ask for the font first so CI's no-font hook (conftest) sees its error.
    from app.export.pdf import find_font
    find_font()
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    t = _changes(c)[f"hm://hmtrip/trip/{trip}"]
    by = {x["path"]: x for x in t["resources"]}
    assert set(by) == {t["item"]["kit"]["path"], t["item"]["calendar"]["path"]}
    kit, cal = by[f"kit?trip={trip}"], by[f"calendar?trip={trip}"]
    assert (kit["mime"], cal["mime"]) == ("application/pdf", "text/calendar")
    assert not kit["optional"] and not cal["optional"]
    for x in (kit, cal):
        got = c.get(web.url("/" + x["path"]), headers=A)
        assert got.status_code == 200
        assert len(got.content) == x["bytes"] and hashlib.sha256(got.content).hexdigest() == x["sha256"], x


def test_the_kit_and_calendar_are_the_same_bytes_until_the_data_changes(rt):
    """No generation time in either, so a walk of an unchanged trip moves no revision
    and a phone does not fetch the kit again for a clock."""
    import time
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    paths = (f"kit?trip={trip}", f"calendar?trip={trip}")
    first = [c.get(web.url("/" + p), headers=A).content for p in paths]
    as_of, _, changes = _walk(c)
    time.sleep(1.1)           # DTSTAMP and "generated" were to the second
    again = [c.get(web.url("/" + p), headers=A).content for p in paths]
    assert first == again and b"DTSTAMP:19700101" not in first[1]
    after, _, moved = _walk(c, since=as_of)
    assert moved == [] and after == as_of
    # A new booking is a change: the calendar and the kit hash anew, with the trip's revision.
    con = _con(rt)
    try:
        from app.extract import reconcile
        from app.model import ExtractedItem
        reconcile.store(con, trip, None, [(ExtractedItem("lodging", {
            "name": "Hotel Example", "start_local": "2026-08-23T15:00:00",
            "end_local": "2026-08-25T11:00:00"}, 1.0).clean(), "human", None)])
        con.commit()
    finally:
        con.close()
    _, _, moved = _walk(c, since=as_of)
    t = next(ch for ch in moved if ch["uri"] == f"hm://hmtrip/trip/{trip}")
    shas = {x["path"]: x["sha256"] for x in t["resources"]}
    assert shas[paths[0]] != hashlib.sha256(first[0]).hexdigest()
    assert shas[paths[1]] != hashlib.sha256(first[1]).hexdigest()


def test_the_kit_is_built_once_per_content(rt, monkeypatch):
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    from app.export import kit
    built = []
    real = kit.build
    monkeypatch.setattr(kit, "build", lambda *a, **k: built.append(a[1]) or real(*a, **k))
    for _ in range(3):
        assert c.get(web.url(f"/kit?trip={trip}"), headers=A).status_code == 200
        _walk(c)
    assert built == [trip]


def test_building_the_kit_twice_gives_the_same_bytes(rt, tmp_path):
    """The cache is an optimisation: a lost cache (a restore, a new container) must
    rebuild the bytes the phone already holds, or every kit would move a revision."""
    import time
    trip, _ = _itinerary(rt)
    from app.export import kit
    con = _con(rt)
    try:
        a = kit.build(con, trip, tmp_path / "a.pdf").read_bytes()
        time.sleep(1.1)
        b = kit.build(con, trip, tmp_path / "b.pdf").read_bytes()
    finally:
        con.close()
    assert a == b and a.startswith(b"%PDF")


def _placed(rt, trip):
    """A booking with coordinates on the trip, so the trip has a map."""
    from app.extract import reconcile
    from app.model import ExtractedItem
    con = _con(rt)
    try:
        reconcile.store(con, trip, None, [(ExtractedItem("transport", {
            "mode": "train", "number": "06021", "start_local": "2026-08-23T11:34:00",
            "end_local": "2026-08-23T14:10:00", "from_name": "Maria Zambrano",
            "to_name": "Atocha", "from_lat": 36.7115, "from_lng": -4.4318,
            "to_lat": 40.4067, "to_lng": -3.6900}, 1.0).clean(), "human", None)])
        con.commit()
    finally:
        con.close()


def test_the_trip_carries_its_map_as_the_bytes_the_route_serves(rt):
    """hmtrip#137: the trip page's map is a required resource, so the carried copy
    draws it with no network; a trip with no place has neither field nor file."""
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    t = _changes(c)[f"hm://hmtrip/trip/{trip}"]
    assert t["item"]["map"] is None
    assert f"map?trip={trip}" not in {x["path"] for x in t["resources"]}
    assert c.get(web.url(f"/map?trip={trip}"), headers=A).status_code == 404
    _placed(rt, trip)
    t = _changes(c)[f"hm://hmtrip/trip/{trip}"]
    assert t["item"]["map"] == f"map?trip={trip}"
    m = {x["path"]: x for x in t["resources"]}[f"map?trip={trip}"]
    assert m["mime"] == "image/svg+xml" and not m["optional"]
    got = c.get(web.url("/" + m["path"]), headers=A)
    assert got.status_code == 200 and got.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in got.headers["content-security-policy"]
    assert len(got.content) == m["bytes"] and hashlib.sha256(got.content).hexdigest() == m["sha256"]
    # A file of its own: an <img> draws an SVG only with its namespace.
    assert got.content.startswith(b'<svg xmlns="http://www.w3.org/2000/svg"')
    # Unchanged, a walk moves nothing.
    as_of, _, _ = _walk(c)
    after, _, moved = _walk(c, since=as_of)
    assert moved == [] and after == as_of


def test_the_map_is_refused_to_a_stranger(rt):
    trip, _ = _itinerary(rt)
    _placed(rt, trip)
    web, c, _ = rt
    assert c.get(web.url(f"/map?trip={trip}"), headers=_bearer("ben")).status_code == 404


# --- photo galleries (app/photocopy.py) ---------------------------------------
def _galleries(rt, monkeypatch, tmp_path):
    """Anna's two trips, a local gallery and an Immich one; Ben is granted the local one."""
    from tests.test_photos import FakeImmich, jpeg_with_exif

    class Remote(FakeImmich):
        def media(self, asset_id, size="thumbnail", byte_range=None):
            Remote.asked.append((asset_id, size))
            return f"{asset_id} {size}".encode(), "image/webp" if size == "thumbnail" else "image/jpeg", {"_status": "200"}
    Remote.asked = []
    from datetime import UTC, datetime
    FakeImmich.store = {"alb1": [
        immich.Asset(a, "IMAGE", f"{a}.jpg", datetime(2026, 8, d, 9, tzinfo=UTC), None, None, 40, 30)
        for a, d in (("a1", 17), ("a2", 18))]}
    monkeypatch.setattr(immich, "Immich", Remote)
    monkeypatch.setattr(photocopy, "CACHE", tmp_path / "kept")
    monkeypatch.setattr(photocopy, "_failed", {})
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "store" / "photos")
    con, anna, ben = _con(rt), _uid(rt, "anna"), _uid(rt, "ben")
    try:
        trips = []
        for name in ("Near", "Far"):
            trips.append(con.execute("INSERT INTO trips(name) VALUES(?)", (name,)).lastrowid)
            con.execute("INSERT INTO trip_users(trip_id, user_id) VALUES(?, ?)", (trips[-1], anna))
        near, far = trips
        con.execute("INSERT INTO trip_users(trip_id, user_id) VALUES(?, ?)", (near, ben))
        photos.start_local(con, near, anna, "Near")
        # CI has no JPEG tools: there the original is carried, and no thumbnail is made.
        beach = jpeg_with_exif() if shutil.which("cjpeg") else b"\xff\xd8\xff\xd9"
        shot, _ = photos.add_upload(con, near, "beach.jpg", beach)
        clip, _ = photos.add_upload(con, near, "walk.mov", b"a film")
        photos.set_key(con, anna, "good-key")
        photos.link(con, far, anna, "alb1", "Far")
        photos.sync(con, far)
        con.commit()
    finally:
        con.close()
    return near, far, shot, clip, Remote


def _fill(rt):
    con = _con(rt)
    try:
        return photocopy.fill(con)
    finally:
        con.close()


def _shots(changes):
    return {ch["uri"].rpartition("/")[2]: ch for ch in changes if "/photo/" in ch["uri"]}


def test_a_gallery_is_carried_and_each_file_is_the_one_named(rt, monkeypatch, tmp_path):
    _, c, _ = rt
    near, far, shot, clip, remote = _galleries(rt, monkeypatch, tmp_path)
    before = _shots(_walk(c)[2])                      # nothing hashed yet: the items arrive, no file is named
    assert set(before) == {f"{near}-{shot}", f"{near}-{clip}", f"{far}-a1", f"{far}-a2"}
    assert all(ch["resources"] == [] for ch in before.values())
    since = _walk(c)[0]
    assert _fill(rt) and _fill(rt) == 0               # made once
    got = _shots(_walk(c, since=str(since))[2])
    assert set(got) == set(before)
    assert [(r["class"], r["at"]) for r in got[f"{far}-a1"]["resources"]] == [
        ("pictures", "2026-08-17T09:00:00Z"), ("thumbnails", "2026-08-17T09:00:00Z")]
    assert [(r["class"], r["at"]) for r in got[f"{near}-{clip}"]["resources"]] == [("originals", None)]
    asked = len(remote.asked)
    for ch in got.values():
        named = {ch["item"]["thumb"], ch["item"]["picture"], ch["item"]["video"], ch["item"]["original"]["path"]}
        for r in ch["resources"]:
            f = c.get("/" + r["path"], headers=A)
            assert f.status_code == 200 and r["path"] in named
            assert hashlib.sha256(f.content).hexdigest() == r["sha256"] and len(f.content) == r["bytes"]
    assert len(remote.asked) == asked                 # the kept copy answers, not Immich


def test_a_photo_leaves_with_its_album_its_trip_and_its_key(rt, monkeypatch, tmp_path):
    _, c, _ = rt
    near, far, shot, clip, remote = _galleries(rt, monkeypatch, tmp_path)
    _fill(rt)
    ben = _bearer("ben")
    held, _, mine = _walk(c, who=ben)
    assert set(_shots(mine)) == {f"{near}-{shot}", f"{near}-{clip}"}      # the other trip never appears
    anna = _walk(c)[0]
    # removed in Immich: the next read of the album takes the photo and its kept files
    remote.store["alb1"].pop()
    con = _con(rt)
    try:
        con.execute("UPDATE trip_albums SET synced_at='2026-01-01 00:00:00' WHERE trip_id=?", (far,))
        con.commit()
    finally:
        con.close()
    _fill(rt)
    assert sorted(p.name.split("-")[0] for p in (tmp_path / "kept" / str(far)).iterdir()) == ["a1", "a1"]
    gone = _shots(_walk(c, since=str(anna))[2])
    assert set(gone) == {f"{far}-a2"} and gone[f"{far}-a2"]["deleted"] and "reason" not in gone[f"{far}-a2"]
    # deleted here, from the copy a phone holds
    rev = _shots(_walk(c)[2])[f"{near}-{shot}"]["rev"]
    url = f"/api/hm/photos/{near}-{shot}"
    assert c.delete(url, headers=A | {"If-Match": f'"{rev + 1}"'}).status_code == 412
    assert c.delete(url, headers=A | {"If-Match": f'"{rev}"'}).status_code == 204
    con = _con(rt)
    try:
        con.execute("DELETE FROM trip_users WHERE trip_id=? AND user_id=?", (near, _uid(rt, "ben")))
        photos.clear_key(con, _uid(rt, "anna"))
        con.commit()
    finally:
        con.close()
    lost = _shots(_walk(c, who=ben, since=str(held))[2])
    assert lost[f"{near}-{clip}"]["reason"] == "revoked" and lost[f"{near}-{shot}"]["deleted"]
    assert _shots(_walk(c)[2])[f"{far}-a1"]["resources"] == []             # no key, no bytes
    assert c.get(f"/photo/a1?trip={far}&size=thumbnail", headers=A).status_code == 503


def test_an_unreachable_library_costs_the_walk_nothing(rt, monkeypatch, tmp_path):
    _, c, _ = rt
    near, far, shot, clip, remote = _galleries(rt, monkeypatch, tmp_path)

    def down(self, *a, **k):
        remote.asked.append(a)
        raise immich.ImmichError("Immich is not reachable")
    monkeypatch.setattr(remote, "media", down)
    _fill(rt)
    _fill(rt)
    assert len(remote.asked) == 1                      # and it is left alone for a while
    got = _shots(_walk(c)[2])
    assert got[f"{far}-a1"]["resources"] == [] and got[f"{near}-{clip}"]["resources"]
