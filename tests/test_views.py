"""Contract 1.13 views (hmkit contract/spec.md §13, app/views.py): trips and
documents as a native client reads them, checked with the vendored validators."""
from __future__ import annotations

import time

from app import db
from tests.test_routing import PDF, _bearer, _ingest, hc, rt  # noqa: F401  (fixture)


def _views(c):
    return c.get("/api/hm/views", headers=_bearer("anna")).json()


def _entity(c, kind):
    return next(e for e in _views(c)["entities"] if e["kind"] == kind)


def _seed(rt, n=3):
    web, c, _ = rt
    for i in range(n):
        assert _ingest(c, body=PDF + f"%{i}\n".encode(), name=f"b{i}.pdf").status_code == 201
    web._jobs.join()


def test_document_declares_views_and_they_are_valid(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert doc["contract"] == "2.36" and doc["views"] == "api/hm/views"
    assert hc.views_errors(_views(c), doc) == []


def test_journey_forms_keep_field_keys_and_supply_german_labels(rt):
    _, c, _ = rt
    create = next(a for a in _entity(c, "trip")["actions"] if a["id"] == "book-transport")
    edit = next(a for a in _entity(c, "record")["actions"] if a["id"] == "edit-transport")
    assert create["label"]["de"] == "Fahrt hinzufügen"
    expected = {
        "mode": "Verkehrsart", "number": "Nummer", "from": "Von", "to": "Nach",
        "starts": "Beginn", "ends": "Ende", "coach": "Wagen", "confirmation": "Buchungsnummer",
        "luggage": "Gepäck", "price": "Preis", "remark": "Bemerkung",
    }
    for action in (create, edit):
        assert {field["key"]: field["labels"]["de"] for field in action["form"]} == expected
        assert all(field["labels"]["en"] == field["label"] for field in action["form"])
        assert [field["key"] for field in action["form"] if field["type"] == "datetime"] == ["starts", "ends"]


def test_every_views_route_refuses_a_stranger(rt):
    _, c, _ = rt
    for method, path in (("GET", "views"), ("GET", "work"), ("GET", "trips"), ("GET", "trips/1"),
                         ("PATCH", "trips/1"), ("POST", "trips"), ("GET", "documents"), ("GET", "documents/1"),
                         ("DELETE", "documents/1"), ("GET", "records"), ("GET", "records/1"),
                         ("GET", "gaps"), ("GET", "gaps/1-x"), ("PATCH", "gaps/1-x"),
                         ("POST", "gaps/1-x/connect"), ("POST", "gaps/1-x/stay"), ("POST", "records/1/proposal"),
                         ("GET", "notes"), ("GET", "notes/1"), ("PATCH", "notes/1"),
                         ("DELETE", "notes/1"), ("POST", "trips/1/notes"), ("POST", "records/1/notes"),
                         ("GET", "photos"), ("GET", "photos/1-a"), ("DELETE", "photos/1-a")):
        assert c.request(method, f"/api/hm/{path}").status_code == 401, path


def test_documents_page_newest_first_and_resume(rt):
    _seed(rt)
    _, c, _ = rt
    ent = _entity(c, "document")
    first = c.get("/api/hm/documents", params={"limit": 2}, headers=_bearer("anna")).json()
    assert hc.page_errors(first, ent) == [] and first["next"]
    rest = c.get("/api/hm/documents", params={"limit": 2, "after": first["next"]},
                 headers=_bearer("anna")).json()
    ids = [int(i["id"]) for i in first["items"] + rest["items"]]
    assert ids == sorted(ids, reverse=True) and len(ids) == 3 and rest["next"] is None
    hit = c.get("/api/hm/documents", params={"q": "b1"}, headers=_bearer("anna")).json()
    assert [i["name"] for i in hit["items"]] == ["b1.pdf"]
    assert c.get("/api/hm/documents", params={"after": "x"}, headers=_bearer("anna")).status_code == 400
    assert c.get("/api/hm/documents", params={"limit": "x"}, headers=_bearer("anna")).status_code == 400


def test_document_detail_and_privacy(rt):
    _seed(rt, 1)
    _, c, _ = rt
    ent = _entity(c, "document")
    did = c.get("/api/hm/documents", headers=_bearer("anna")).json()["items"][0]["id"]
    d = c.get(f"/api/hm/documents/{did}", headers=_bearer("anna")).json()
    assert hc.item_errors(d, ent) == [] and d["trip"].startswith("hm://hmtrip/trip/")
    assert d["added"].endswith("Z") and d["bytes"] > 0
    # Ben is on none of Anna's trips: nothing listed, the detail is 404.
    assert c.get("/api/hm/documents", headers=_bearer("ben")).json() == {"items": [], "next": None}
    assert c.get(f"/api/hm/documents/{did}", headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/documents/nope", headers=_bearer("anna")).status_code == 404


def test_delete_a_document_unless_it_backs_a_record(rt):
    _seed(rt, 2)
    web, c, tmp = rt
    a, b = [i["id"] for i in c.get("/api/hm/documents", headers=_bearer("anna")).json()["items"]]
    assert c.delete(f"/api/hm/documents/{a}", headers=_bearer("ben")).status_code == 404
    assert c.delete(f"/api/hm/documents/{a}", headers=_bearer("anna")).status_code == 204
    assert c.get(f"/api/hm/documents/{a}", headers=_bearer("anna")).status_code == 404
    con = db.connect(tmp / "r.sqlite")
    try:
        trip = con.execute("SELECT trip_id FROM documents WHERE id=?", (int(b),)).fetchone()[0]
        item = con.execute("INSERT INTO items(trip_id, kind) VALUES(?, 'lodging')", (trip,)).lastrowid
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)", (item, int(b)))
        con.commit()
    finally:
        con.close()
    assert c.delete(f"/api/hm/documents/{b}", headers=_bearer("anna")).status_code == 403


def test_trips_list_detail_and_edit(rt):
    _seed(rt, 2)
    web, c, tmp = rt
    ent = _entity(c, "trip")
    page = c.get("/api/hm/trips", headers=_bearer("anna")).json()
    assert hc.page_errors(page, ent) == [] and len(page["items"]) == 1 and page["next"] is None
    tid = page["items"][0]["id"]
    t = c.get(f"/api/hm/trips/{tid}", headers=_bearer("anna")).json()
    assert hc.item_errors(t, ent) == [] and len(t["documents"]) == 2
    assert c.get(f"/api/hm/trips/{tid}", headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/trips", params={"q": "zzz"}, headers=_bearer("anna")).json()["items"] == []

    r = c.patch(f"/api/hm/trips/{tid}", json={"name": "  Lisbon  2026 ", "archived": True},
                headers=_bearer("anna"))
    assert r.status_code == 200 and r.json()["name"] == "Lisbon 2026" and r.json()["archived"] is True
    assert hc.item_errors(r.json(), ent) == []
    for bad in ({"name": ""}, {"name": 3}, {"archived": "yes"}, {"colour": "red"}, {}, []):
        assert c.patch(f"/api/hm/trips/{tid}", json=bad, headers=_bearer("anna")).status_code == 400, bad
    assert c.patch(f"/api/hm/trips/{tid}", json={"archived": False},
                   headers=_bearer("ben")).status_code == 404
    # A taken name is refused and nothing else in the request is written.
    con = db.connect(tmp / "r.sqlite")
    try:
        con.execute("INSERT INTO trips(name) VALUES('Taken')")
        con.commit()
    finally:
        con.close()
    r = c.patch(f"/api/hm/trips/{tid}", json={"name": "Taken", "archived": False},
                headers=_bearer("anna"))
    assert r.status_code == 400
    assert c.get(f"/api/hm/trips/{tid}", headers=_bearer("anna")).json()["archived"] is True



def test_start_a_trip_is_the_pages_and_the_starter_is_on_it(rt):
    # contract 1.16 entity action `start` (hmobile#83): 201 and the new trip, which its
    # starter sees and nobody else does; a taken name starts nothing.
    _, c, tmp = rt
    ent = _entity(c, "trip")
    act = next(a for a in ent["actions"] if a["id"] == "start")
    assert (act["method"], act["path"]) == ("POST", "api/hm/trips") and _views(c)["entities"][0]["kind"] == "trip"
    r = c.post("/api/hm/trips", json={"name": "  Vienna  December "}, headers=_bearer("anna"))
    assert r.status_code == 201 and r.json()["name"] == "Vienna December", r.text
    assert hc.item_errors(r.json(), ent) == []
    tid = r.json()["id"]
    assert c.get(f"/api/hm/trips/{tid}", headers=_bearer("anna")).status_code == 200
    assert c.get(f"/api/hm/trips/{tid}", headers=_bearer("ben")).status_code == 404
    r = c.post("/api/hm/trips", json={}, headers=_bearer("anna"))
    assert r.status_code == 201 and r.json()["name"], r.text          # after the month, as the page
    for bad in ({"name": "Vienna December"}, {"name": 3}, {"colour": "red"}, []):
        assert c.post("/api/hm/trips", json=bad, headers=_bearer("anna")).status_code == 400, bad
    con = db.connect(tmp / "r.sqlite")
    try:
        assert con.execute("SELECT COUNT(*) FROM trips WHERE name='Vienna December'").fetchone()[0] == 1
    finally:
        con.close()

# --- the itinerary: records and gaps (custom:hmtrip.itinerary, hmobile#7) ---

def _itinerary(rt):
    """Anna's trip: a timed flight with both zones, a train that does not meet
    it, and four nights with no bed between them (test_gaps_ignore's hole)."""
    from app.extract import reconcile
    from app.model import ExtractedItem
    _seed(rt, 1)
    _, _, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        doc, trip = con.execute("SELECT id, trip_id FROM documents").fetchone()
        reconcile.store(con, trip, doc, [(ExtractedItem("transport", {
            "mode": "flight", "number": "HH492", "start_local": "2026-08-17T14:50:00",
            "end_local": "2026-08-18T00:10:00", "start_tz": "Europe/Berlin",
            "end_tz": "Asia/Tashkent", "from_name": "Frankfurt", "to_name": "Tashkent",
            "confirmation": "ABC123"}, 1.0).clean(), "human", None)])
        reconcile.store(con, trip, None, [(ExtractedItem("transport", {
            "mode": "train", "number": "B", "start_local": "2026-08-22T13:00:00",
            "end_local": "2026-08-22T15:00:00", "from_name": "Samarkand",
            "to_name": "Bukhara"}, 1.0).clean(), "human", None)])
        con.commit()
    finally:
        con.close()
    return trip, doc


def test_the_trip_names_its_itinerary_module_and_both_entities_are_valid(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert hc.views_errors(_views(c), doc) == []
    assert _entity(c, "trip")["layouts"][0] == "custom:hmtrip.itinerary"
    assert {"record", "gap"} <= {e["kind"] for e in _views(c)["entities"]}


def test_the_trip_detail_lists_its_records_in_order_and_its_gaps(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    t = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()
    assert hc.item_errors(t, _entity(c, "trip")) == []
    assert len(t["itinerary"]) == 2 and t["gaps"]
    first = c.get("/api/hm/records/" + t["itinerary"][0].rsplit("/", 1)[1],
                  headers=_bearer("anna")).json()
    assert first["title"].startswith("flight HH492")


def test_a_record_carries_the_ticket_clock_and_the_zone(rt):
    """The wall clock is the ticket's, the duration across zones (HH-492, 6h 20m)."""
    trip, doc = _itinerary(rt)
    _, c, _ = rt
    ent = _entity(c, "record")
    page = c.get("/api/hm/records", headers=_bearer("anna")).json()
    assert hc.page_errors(page, ent) == [] and "documents" not in page["items"][0]
    assert [i["mode"] for i in page["items"]] == ["train", "flight"]
    assert [i["travel_mode"] for i in page["items"]] == ["train", "flight"]
    rid = page["items"][1]["id"]
    r = c.get(f"/api/hm/records/{rid}", headers=_bearer("anna")).json()
    assert hc.item_errors(r, ent) == []
    assert r["clock"] == "14:50 – 00:10+1" and r["duration"] == "6h 20m"
    assert r["day"] == "2026-08-17" and r["starts"] == "2026-08-17T14:50:00+02:00"
    assert r["ends"] == "2026-08-18T00:10:00+05:00" and r["confirmation"] == "ABC123"
    assert r["documents"] == [f"hm://hmtrip/document/{doc}"]
    assert r["trip"] == f"hm://hmtrip/trip/{trip}"
    train = c.get(f"/api/hm/records/{page['items'][0]['id']}", headers=_bearer("anna")).json()
    assert train["starts"] is None and train["clock"] == "13:00 – 15:00"


def test_a_journey_carries_its_distance_and_a_normal_mode():
    """HMCrunchy's travel report : hmtrip owns the places, so it
    states each leg's km; a flight is the arc, the ground the arc times 1.2, km_source says which.
    Frankfurt-Tashkent is about 4,700 km as the crow flies."""
    from app import views

    class E:
        def __init__(self, **f):
            self.kind, self.f = "transport", f
    get = views._value
    views._value = lambda e, k: e.f.get(k)
    try:
        fly = E(mode="flight", from_lat=50.03, from_lng=8.57, to_lat=41.26, to_lng=69.28)
        assert views.leg_km(fly)["km_source"] == "great-circle" and 4600 < views.leg_km(fly)["km"] < 4800
        ground = E(mode="train", from_lat=50.03, from_lng=8.57, to_lat=41.26, to_lng=69.28)
        g = views.leg_km(ground)
        assert g["km_source"] == "great-circle x1.2" and abs(g["km"] - 1.2 * views.leg_km(fly)["km"]) <= 2
        assert views.leg_km(E(mode="car", from_lat=50.0, from_lng=8.5)) == {"km": None, "km_source": None}
    finally:
        views._value = get
    assert [views.mode_of(m) for m in ("Flight", "train", "tram", None)] == ["flight", "train", "other", "other"]


def test_a_record_carries_its_ref_chip_and_its_day_route(rt):
    """hmtrip#127 part 1: the page's ref chip and day header, as text, so a native card
    neither shows the confirmation as the ref nor derives cities from station names."""
    trip, _ = _itinerary(rt)
    _, c, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        refs = {str(r["id"]): r["ref"] for r in con.execute("SELECT id, ref FROM items")}
    finally:
        con.close()
    ent = _entity(c, "record")
    page = c.get("/api/hm/records", headers=_bearer("anna")).json()
    assert hc.page_errors(page, ent) == []
    by_mode = {i["mode"]: i for i in page["items"]}
    assert by_mode["flight"]["route"] == "Frankfurt → Tashkent"
    assert by_mode["train"]["route"] == "Samarkand → Bukhara"
    assert all(refs.values())
    for i in page["items"]:
        assert i["ref"] == (refs[i["id"]] or None) and i["ref"] != i["confirmation"]
    r = c.get(f"/api/hm/records/{by_mode['flight']['id']}", headers=_bearer("anna")).json()
    assert hc.item_errors(r, ent) == [] and r["route"] == "Frankfurt → Tashkent"
    assert r["ref"] == by_mode["flight"]["ref"]


def test_records_page_search_and_privacy(rt):
    _itinerary(rt)
    _, c, _ = rt
    first = c.get("/api/hm/records", params={"limit": 1}, headers=_bearer("anna")).json()
    rest = c.get("/api/hm/records", params={"limit": 1, "after": first["next"]},
                 headers=_bearer("anna")).json()
    assert len(first["items"] + rest["items"]) == 2 and rest["next"] is None
    hit = c.get("/api/hm/records", params={"q": "tashkent"}, headers=_bearer("anna")).json()
    # The search over all apps finds the same booking, for its reader only (hmobile#517).
    rows = c.get("/api/hm/search", params={"q": "tashkent"}, headers=_bearer("anna")).json()["rows"]
    assert hit["items"] and {i["id"] for i in hit["items"]} <= {
        r["from"]["uri"].rsplit("/", 1)[1] for r in rows if "/record/" in r["from"]["uri"]}
    assert c.get("/api/hm/search", params={"q": "tashkent"}, headers=_bearer("ben")).json()["rows"] == []
    assert [i["mode"] for i in hit["items"]] == ["flight"]
    assert c.get("/api/hm/records", params={"after": "x"}, headers=_bearer("anna")).status_code == 400
    assert c.get("/api/hm/records", headers=_bearer("ben")).json() == {"items": [], "next": None}
    assert c.get(f"/api/hm/records/{first['items'][0]['id']}", headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/records/nope", headers=_bearer("anna")).status_code == 404


def test_a_gap_is_ignored_and_restored_through_the_panel(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    ent = _entity(c, "gap")
    listed = c.get("/api/hm/gaps", headers=_bearer("anna")).json()
    assert hc.page_errors(listed, ent) == [] and listed["items"]
    gid = listed["items"][0]["id"]
    g = c.get(f"/api/hm/gaps/{gid}", headers=_bearer("anna")).json()
    assert hc.item_errors(g, ent) == [] and g["ignored"] is False and g["remedy"]
    assert c.patch(f"/api/hm/gaps/{gid}", json={"ignored": True}, headers=_bearer("ben")).status_code == 404
    assert c.patch(f"/api/hm/gaps/{gid}", json={"x": 1}, headers=_bearer("anna")).status_code == 400
    done = c.patch(f"/api/hm/gaps/{gid}", json={"ignored": True}, headers=_bearer("anna"))
    assert done.status_code == 200 and done.json()["ignored"] is True
    # Off the panel's list, still reachable from its trip, and back with one press.
    assert gid not in [i["id"] for i in c.get("/api/hm/gaps", headers=_bearer("anna")).json()["items"]]
    t = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()
    assert f"hm://hmtrip/gap/{gid}" in t["gaps"]
    back = c.patch(f"/api/hm/gaps/{gid}", json={"ignored": False}, headers=_bearer("anna")).json()
    assert back["ignored"] is False
    assert c.get("/api/hm/gaps/nope", headers=_bearer("anna")).status_code == 404


def test_records_and_gaps_resolve_as_routing_uris(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    t = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()
    for uri in (t["itinerary"][0], t["gaps"][0]):
        r = c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna"))
        assert r.status_code == 200 and r.json()["url"] == f"?trip={trip}", uri
        assert c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("ben")).status_code == 404
        assert c.delete("/api/hm/resolve", params={"uri": uri}, headers=_bearer("anna")).status_code == 403
    assert c.get("/api/hm/resolve", params={"uri": "hm://hmtrip/gap/1-zz"},
                 headers=_bearer("anna")).status_code == 404


def _stay_and_visit(rt, trip, doc):
    """A stay with every card row and a second file, a visit with nothing but its
    name: the expanded card shows what the booking says and leaves the rest out."""
    from app.extract import reconcile
    from app.model import ExtractedItem
    _, c, tmp = rt
    stored = tmp / "room.pkpass"
    stored.write_bytes(b"PK\x03\x04pass")
    con = db.connect(tmp / "r.sqlite")
    try:
        second = con.execute(
            "INSERT INTO documents (trip_id, sha256, filename, byte_size, stored_path, kind)"
            " VALUES (?, 'f00d', 'room.pkpass', 8, ?, 'booking')", (trip, str(stored))).lastrowid
        reconcile.store(con, trip, doc, [(ExtractedItem("lodging", {
            "title": "Hotel Lumen", "place_name": "Hotel Lumen", "address": "1 Example Road, Samarkand",
            "lat": 39.65, "lng": 66.96, "start_local": "2026-08-18", "end_local": "2026-08-22",
            "phone": "+998 00 000 0000", "access_code": "4711", "price": "320 EUR",
            "wifi": "yes", "kitchen": "shared"}, 1.0).clean(), "human", None)])
        stay = con.execute("SELECT id FROM items WHERE kind='lodging'").fetchone()[0]
        con.execute("INSERT OR IGNORE INTO item_documents (item_id, document_id) VALUES (?, ?)",
                    (stay, second))
        reconcile.store(con, trip, None, [(ExtractedItem("activity", {
            "title": "Registan", "start_local": "2026-08-19"}, 1.0).clean(), "human", None)])
        visit = con.execute("SELECT id FROM items WHERE kind='activity'").fetchone()[0]
        con.commit()
    finally:
        con.close()
    return stay, visit, second


def test_a_record_detail_is_the_expanded_card_and_its_files(rt):
    """hmtrip#127 part 2: the card's rows as typed fields, absent where the booking
    is silent, and every backing file a `file` (1.25) with the type the route serves."""
    trip, doc = _itinerary(rt)
    stay, visit, second = _stay_and_visit(rt, trip, doc)
    _, c, tmp = rt
    ent = _entity(c, "record")
    con = db.connect(tmp / "r.sqlite")
    before = con.execute("SELECT count(*), total_changes() FROM items").fetchone()[0]
    dump = "\n".join(con.iterdump())
    con.close()
    r = c.get(f"/api/hm/records/{stay}", headers=_bearer("anna")).json()
    assert hc.item_errors(r, ent) == []
    assert r["address"] == "1 Example Road, Samarkand" and r["access_code"] == "4711"
    assert r["phone"] == "+998 00 000 0000" and r["price"] == "320 EUR"
    assert r["wifi"] == "yes" and r["kitchen"] == "shared" and r["washing_machine"] is None
    assert r["where"] == {"lat": 39.65, "lon": 66.96}
    assert r["map"].startswith("https://www.google.com/maps")
    names = {a["name"]: a for a in r["attachments"]}
    assert set(names) == {"b0.pdf", "room.pkpass"}
    assert names["room.pkpass"] == {"path": f"files/{second}", "mime": "application/vnd.apple.pkpass",
                                    "name": "room.pkpass", "bytes": 8}
    assert names["b0.pdf"]["mime"] == "application/pdf"
    # Each file opens on its own, with the token the views use. The path is relative
    # to the base: "/" + path is how the suite says that (conftest adds a mounted base).
    got = c.get("/" + names["room.pkpass"]["path"], headers=_bearer("anna"))
    assert got.status_code == 200 and got.headers["content-type"] == "application/vnd.apple.pkpass"
    assert c.get("/" + names["room.pkpass"]["path"], headers=_bearer("ben")).status_code in (403, 404)
    # The silent booking: no rows invented, no files, no live board far from departure.
    v = c.get(f"/api/hm/records/{visit}", headers=_bearer("anna")).json()
    assert hc.item_errors(v, ent) == []
    for key in ("address", "map", "where", "hours", "phone", "price", "access_code",
                "travellers", "platform", "delay", "cancelled", "live_source"):
        assert v[key] is None, key
    assert v["attachments"] == []
    # The list stays the folded card.
    page = c.get("/api/hm/records", headers=_bearer("anna")).json()
    assert hc.page_errors(page, ent) == []
    assert not {"attachments", "address", "map"} & set(page["items"][0])
    # The document detail names the same original.
    d = c.get(f"/api/hm/documents/{second}", headers=_bearer("anna")).json()
    assert hc.item_errors(d, _entity(c, "document")) == [] and d["file"] == names["room.pkpass"]
    # Reading wrote nothing; a stranger reads nothing.
    assert c.get(f"/api/hm/records/{stay}", headers=_bearer("ben")).status_code == 404
    con = db.connect(tmp / "r.sqlite")
    assert con.execute("SELECT count(*) FROM items").fetchone()[0] == before
    assert "\n".join(con.iterdump()) == dump
    con.close()


def test_a_trip_carries_its_download_row_and_offline_files(rt):
    """hmtrip#127 part 3: the kit, the calendar, the passes and what "Save for
    offline" keeps, each a `file` (1.25) on the route the page's buttons use."""
    trip, doc = _itinerary(rt)
    stay, _, second = _stay_and_visit(rt, trip, doc)
    _, c, _ = rt
    ent = _entity(c, "trip")
    t = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()
    assert hc.item_errors(t, ent) == []
    assert t["kit"]["path"] == f"kit?trip={trip}" and t["kit"]["mime"] == "application/pdf"
    assert t["calendar"] == {"path": f"calendar?trip={trip}", "mime": "text/calendar",
                             "name": t["calendar"]["name"]}
    assert t["calendar"]["name"].endswith(".ics")
    assert [p["path"] for p in t["passes"]] == [f"files/{second}"]
    assert [f["path"] for f in t["offline"]] == [f"kit?trip={trip}", f"files/{doc}", f"files/{second}"]
    # Each fetches with the views' token and answers the declared type; a stranger is refused.
    for f in (t["kit"], t["calendar"], t["passes"][0]):
        got = c.get("/" + f["path"], headers=_bearer("anna"))
        assert got.status_code == 200 and got.headers["content-type"].startswith(f["mime"]), f
        assert c.get("/" + f["path"], headers=_bearer("ben")).status_code == 404
    # The list stays the tab strip; a trip with no pass has no passes.
    lst = c.get("/api/hm/trips", headers=_bearer("anna")).json()
    assert hc.page_errors(lst, ent) == [] and "kit" not in lst["items"][0]
    _, c2, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    con.execute("DELETE FROM item_documents WHERE document_id=?", (second,))
    con.execute("DELETE FROM documents WHERE id=?", (second,))
    con.commit()
    con.close()
    assert c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["passes"] is None


def test_search_within_a_trip_and_the_map(rt):
    """The `trip` field filter (1.16) on records and documents, combined with `q`;
    `where` is on the list with role `geo`, so the trip's map can be drawn."""
    from datetime import date
    from app import trips
    trip, doc = _itinerary(rt)
    _, c, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    anna = con.execute("SELECT id FROM users WHERE username='anna'").fetchone()[0]
    other = trips.start(con, anna, "Elsewhere", date(2026, 9, 1))
    con.commit()
    con.close()
    rec, docs = _entity(c, "record"), _entity(c, "document")
    assert rec["list"]["filters"] == [{"key": "trip"}] == docs["list"]["filters"]
    assert "map" in rec["layouts"]
    assert next(f for f in rec["fields"] if f["key"] == "where")["role"] == "geo"
    assert hc.views_errors(_views(c), c.get("/.well-known/hm-app.json").json()) == []
    page = c.get("/api/hm/records", params={"trip": trip}, headers=_bearer("anna")).json()
    assert hc.page_errors(page, rec) == [] and len(page["items"]) == 2
    assert "where" in page["items"][0]
    hit = c.get("/api/hm/records", params={"trip": trip, "q": "tashkent"}, headers=_bearer("anna")).json()
    assert [i["mode"] for i in hit["items"]] == ["flight"]
    assert c.get("/api/hm/records", params={"trip": other}, headers=_bearer("anna")).json()["items"] == []
    d = c.get("/api/hm/documents", params={"trip": trip}, headers=_bearer("anna")).json()
    assert [i["id"] for i in d["items"]] == [str(doc)]
    assert c.get("/api/hm/documents", params={"trip": other}, headers=_bearer("anna")).json()["items"] == []
    # A trip the reader cannot see is 404, on both lists; an admin sees every trip.
    for path in ("records", "documents"):
        assert c.get(f"/api/hm/{path}", params={"trip": trip}, headers=_bearer("ben")).status_code == 404
        assert c.get(f"/api/hm/{path}", params={"trip": "x"}, headers=_bearer("anna")).status_code == 404
    # The level is HMC's: ben is an admin when his token says so.
    assert len(c.get("/api/hm/records", params={"trip": trip}, headers=_bearer("ben", "admin")).json()["items"]) == 2


def test_a_stay_carries_its_days_weather(rt, monkeypatch):
    """The card's bars as one line a day (ui.weather_days), a typical day marked;
    nothing for a journey, and reading fetches through the page's own cache."""
    from datetime import date
    from app import weather
    trip, doc = _itinerary(rt)
    stay, visit, _ = _stay_and_visit(rt, trip, doc)
    monkeypatch.setattr(weather, "for_trip", lambda con, tid, entries=None, **k: {
        date(2026, 8, 18): weather.Day(date(2026, 8, 18), 21.4, 33.6, 0),
        date(2026, 8, 22): weather.Day(date(2026, 8, 22), 19, 30, 0, typical=True)})
    _, c, _ = rt
    r = c.get(f"/api/hm/records/{stay}", headers=_bearer("anna")).json()
    assert hc.item_errors(r, _entity(c, "record")) == []
    first, last, attribution, summary = r["weather"].split("\n")
    assert first.startswith("Tue 18.08") and first.endswith("21°…34°")
    assert last.startswith("Sat 22.08") and "Typical" in last
    assert attribution == "Weather: Open-Meteo (CC BY 4.0)" and summary
    assert c.get(f"/api/hm/records/{visit}", headers=_bearer("anna")).json()["weather"] is None


def _counts(rt):
    _, _, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        return [con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("notes", "items", "documents")]
    finally:
        con.close()


def test_notes_are_added_edited_and_deleted_as_the_page_does(rt):
    """hmtrip#127 part 4: the trip's and a record's notes, through app/notes.py."""
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    ent = _entity(c, "note")
    assert {a["id"] for a in _entity(c, "trip")["actions"]} >= {"note"}
    assert [a["id"] for a in _entity(c, "record")["actions"]][0] == "note"
    rid = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["itinerary"][0].rsplit("/", 1)[1]
    before = _counts(rt)
    # Reading writes nothing.
    for path in (f"trips/{trip}", f"records/{rid}", "notes", f"notes?trip={trip}"):
        assert c.get(f"/api/hm/{path}", headers=_bearer("anna")).status_code == 200
    assert _counts(rt) == before

    t = c.post(f"/api/hm/trips/{trip}/notes", json={"body": " ask for the terrace "},
               headers=_bearer("anna"))
    assert t.status_code == 200 and len(t.json()["notes"]) == 1
    web._jobs.join()
    r = c.post(f"/api/hm/records/{rid}/notes", json={"body": "the door sticks"},
               headers=_bearer("anna"))
    assert r.status_code == 200 and len(r.json()["notes"]) == 1
    # A record's note is not read for bookings: no item appears from it.
    assert _counts(rt)[1] == before[1]
    tn, rn = t.json()["notes"][0], r.json()["notes"][0]
    assert tn not in r.json()["notes"] and rn not in c.get(
        f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["notes"]

    nid = rn.rsplit("/", 1)[1]
    n = c.get(f"/api/hm/notes/{nid}", headers=_bearer("anna")).json()
    assert hc.item_errors(n, ent) == [] and n["body"] == "the door sticks"
    assert n["record"] == f"hm://hmtrip/record/{rid}" and n["edited"] is None
    page = c.get("/api/hm/notes", params={"record": rid}, headers=_bearer("anna")).json()
    assert hc.page_errors(page, ent) == [] and [i["id"] for i in page["items"]] == [nid]
    assert [i["body"] for i in c.get("/api/hm/notes", params={"q": "TERRACE", "trip": trip},
                                     headers=_bearer("anna")).json()["items"]] == ["ask for the terrace"]
    first = c.get("/api/hm/notes", params={"limit": 1}, headers=_bearer("anna")).json()
    rest = c.get("/api/hm/notes", params={"limit": 1, "after": first["next"]},
                 headers=_bearer("anna")).json()
    assert [i["id"] for i in first["items"] + rest["items"]] == [nid, tn.rsplit("/", 1)[1]]

    done = c.patch(f"/api/hm/notes/{nid}", json={"body": "the door sticks; push"},
                   headers=_bearer("anna"))
    assert done.status_code == 200 and done.json()["body"] == "the door sticks; push"
    assert done.json()["edited"].endswith("Z")
    r = c.get("/api/hm/resolve", params={"uri": rn}, headers=_bearer("anna")).json()
    assert r["url"] == f"?trip={trip}" and r["label"] == "the door sticks; push"
    assert c.delete(f"/api/hm/notes/{nid}", headers=_bearer("anna")).status_code == 204
    assert c.get(f"/api/hm/notes/{nid}", headers=_bearer("anna")).status_code == 404


def test_note_refusals_keep_the_draft_and_write_nothing(rt):
    trip, _ = _itinerary(rt)
    _, c, _ = rt
    rid = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["itinerary"][0].rsplit("/", 1)[1]
    nid = c.post(f"/api/hm/trips/{trip}/notes", json={"body": "kept"},
                 headers=_bearer("anna")).json()["notes"][0].rsplit("/", 1)[1]
    before = _counts(rt)
    for method, path, body, status in (
            ("POST", f"trips/{trip}/notes", {"body": "  "}, 400),
            ("POST", f"trips/{trip}/notes", {"body": "x", "more": 1}, 400),
            ("POST", f"records/{rid}/notes", {"body": 3}, 400),
            ("PATCH", f"notes/{nid}", {"body": ""}, 400),
            ("POST", "trips/999/notes", {"body": "x"}, 404),
            ("POST", "records/999/notes", {"body": "x"}, 404),
            ("PATCH", "notes/999", {"body": "x"}, 404),
            ("DELETE", "notes/999", None, 404)):
        r = c.request(method, f"/api/hm/{path}", json=body, headers=_bearer("anna"))
        assert r.status_code == status, path
        if status == 400:
            assert r.json()["error"].startswith(("body", "only body")), path
    # Someone else's trip, record and note are not there at all.
    for method, path, body in (("POST", f"trips/{trip}/notes", {"body": "x"}),
                               ("POST", f"records/{rid}/notes", {"body": "x"}),
                               ("PATCH", f"notes/{nid}", {"body": "x"}),
                               ("DELETE", f"notes/{nid}", None), ("GET", f"notes/{nid}", None)):
        assert c.request(method, f"/api/hm/{path}", json=body,
                         headers=_bearer("ben")).status_code == 404, path
    assert c.get("/api/hm/notes", params={"trip": trip}, headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/notes", params={"record": rid}, headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/notes", headers=_bearer("ben")).json()["items"] == []
    assert _counts(rt) == before
    assert c.get(f"/api/hm/notes/{nid}", headers=_bearer("anna")).json()["body"] == "kept"


def _gallery(rt, monkeypatch):
    """Anna's trip with a local gallery of two invented files (one dated, with a
    place), and a second trip of hers linked to an Immich album of one asset."""
    from datetime import datetime
    from app import photos
    trip, _ = _itinerary(rt)
    _, c, tmp = rt
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp / "photos")
    con = db.connect(tmp / "r.sqlite")
    try:
        owner = con.execute("SELECT id FROM users WHERE username='anna'").fetchone()[0]
        photos.start_local(con, trip, owner, "Gallery")
        a, _ = photos.add_upload(con, trip, "beach.jpg", b"\xff\xd8\xff invented a",
                                 datetime(2026, 8, 18, 9, 30))
        con.execute("UPDATE album_assets SET lat=36.72, lon=-4.42 WHERE asset_id=?", (a,))
        b, _ = photos.add_upload(con, trip, "clip.mov", b"invented b")
        other = c.post("/api/hm/trips", json={"name": "Other"}, headers=_bearer("anna")).json()["id"]
        photos.link(con, int(other), owner, "album-1", "Shared")
        con.execute("INSERT INTO album_assets(trip_id, asset_id, filename, taken_at) "
                    "VALUES(?,?,?,?)", (int(other), "0b5e-uuid", "x.jpg", "2026-08-19T10:00:00Z"))
        con.commit()
    finally:
        con.close()
    return trip, int(other), a, b


def test_photos_are_the_trips_gallery_through_the_pages_proxy(rt, monkeypatch):
    """hmtrip#127 part 4: the strip, its tiles and the local-only delete."""
    trip, other, a, b = _gallery(rt, monkeypatch)
    _, c, _ = rt
    ent = _entity(c, "photo")
    before = _counts(rt)
    strip = c.get("/api/hm/photos", params={"trip": trip}, headers=_bearer("anna")).json()
    assert hc.page_errors(strip, ent) == []
    # The gallery's order: dated first by day, undated after.
    assert [i["id"] for i in strip["items"]] == [f"{trip}-{a}", f"{trip}-{b}"]
    first = strip["items"][0]
    assert first["day"] == "2026-08-18" and first["where"] == {"lat": 36.72, "lon": -4.42}
    assert c.get("/" + first["thumb"], headers=_bearer("anna")).status_code == 200
    assert c.get("/" + first["thumb"], headers=_bearer("ben")).status_code == 404
    page = c.get("/api/hm/photos", params={"limit": 2}, headers=_bearer("anna")).json()
    rest = c.get("/api/hm/photos", params={"limit": 2, "after": page["next"]},
                 headers=_bearer("anna")).json()
    assert len(page["items"] + rest["items"]) == 3 and rest["next"] is None
    assert c.get("/api/hm/photos", params={"after": "9-x"}, headers=_bearer("anna")).status_code == 400

    clip = c.get(f"/api/hm/photos/{trip}-{b}", headers=_bearer("anna")).json()
    assert hc.item_errors(clip, ent) == [] and clip["video"].endswith("size=video")
    assert clip["original"]["name"] == "clip.mov" and clip["original"]["mime"] == "video/quicktime"
    assert clip["day"] is None and clip["where"] is None
    assert c.get(f"/api/hm/photos/{other}-0b5e-uuid", headers=_bearer("anna")).json()["day"] == "2026-08-19"
    assert _counts(rt) == before

    # Someone else's photo is not there; an Immich asset is not ours to delete.
    assert c.get(f"/api/hm/photos/{trip}-{a}", headers=_bearer("ben")).status_code == 404
    assert c.delete(f"/api/hm/photos/{trip}-{a}", headers=_bearer("ben")).status_code == 404
    assert c.get("/api/hm/photos", params={"trip": trip}, headers=_bearer("ben")).status_code == 404
    assert c.delete(f"/api/hm/photos/{other}-0b5e-uuid", headers=_bearer("anna")).status_code == 403
    assert c.get("/api/hm/photos/nope", headers=_bearer("anna")).status_code == 404
    uri = f"hm://hmtrip/photo/{trip}-{a}"
    assert c.get("/api/hm/resolve", params={"uri": uri},
                 headers=_bearer("anna")).json()["url"] == f"photos/{a}?trip={trip}"
    assert c.get("/api/hm/resolve", params={"uri": uri}, headers=_bearer("ben")).status_code == 404
    assert c.delete(f"/api/hm/photos/{trip}-{a}", headers=_bearer("anna")).status_code == 204
    assert c.get(f"/api/hm/photos/{trip}-{a}", headers=_bearer("anna")).status_code == 404


def _fields(rt, rid):
    _, _, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        return con.execute("SELECT field, value FROM item_fields WHERE item_id=? AND path='human' "
                           "ORDER BY id", (rid,)).fetchall()
    finally:
        con.close()


def test_bookings_are_edited_by_kind_created_and_deleted(rt):
    """hmtrip#127 part 4, contract 1.28: one edit per kind, offered by `when`;
    the form keys are the record's keys, so a prefill round-trips."""
    trip, _ = _itinerary(rt)
    web, c, _ = rt
    rec = _entity(c, "record")
    edits = {a["id"]: a for a in rec["actions"] if a["id"].startswith("edit-")}
    assert set(edits) == {f"edit-{k}" for k in ("transport", "lodging", "activity", "wish", "docref")}
    assert edits["edit-lodging"]["when"] == {"type": ["lodging"]}
    keys = {f["key"] for f in edits["edit-transport"]["form"]}
    assert {"from", "to", "starts", "coach", "remark"} <= keys and "access_code" not in keys
    assert "coach" not in {f["key"] for f in edits["edit-lodging"]["form"]}
    record_keys = {f["key"] for f in rec["fields"]}
    for a in edits.values():
        assert {f["key"] for f in a["form"]} <= record_keys, a["id"]
    assert {a["id"] for a in _entity(c, "trip")["actions"]} >= {"book-lodging", "book-wish"}

    flight = c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["itinerary"][0].rsplit("/", 1)[1]
    r = c.get(f"/api/hm/records/{flight}", headers=_bearer("anna")).json()
    assert r["type"] == "transport" and r["starts"] == "2026-08-17T14:50:00+02:00"
    # The prefill sent back unchanged writes nothing.
    before = _fields(rt, flight)
    same = {f["key"]: r[f["key"]] for f in edits["edit-transport"]["form"] if r.get(f["key"]) is not None}
    assert c.patch(f"/api/hm/records/{flight}/transport", json=same,
                   headers=_bearer("anna")).status_code == 200
    assert _fields(rt, flight) == before
    # A phone in another zone: the moment is written as the departure's own wall clock.
    done = c.patch(f"/api/hm/records/{flight}/transport",
                   json={"coach": "7", "remark": "aisle", "starts": "2026-08-17T13:50:00+01:00",
                         "ends": ""}, headers=_bearer("anna"))
    assert done.status_code == 200, done.text
    assert done.json()["coach"] == "7" and done.json()["remark"] == "aisle"
    assert done.json()["starts"] == "2026-08-17T14:50:00+02:00"
    assert hc.item_errors(done.json(), rec) == []
    assert [f[0] for f in _fields(rt, flight)[len(before):]] == ["coach", "notes"]
    later = c.patch(f"/api/hm/records/{flight}/transport", json={"starts": "2026-08-17T16:05:00+02:00"},
                    headers=_bearer("anna")).json()
    assert later["starts"] == "2026-08-17T16:05:00+02:00" and later["ends"] == r["ends"]

    # Wrong kind, unknown key, bad moment: 400, nothing written.
    n = len(_fields(rt, flight))
    for path, body, word in ((f"records/{flight}/lodging", {"guests": "2"}, "this booking"),
                             (f"records/{flight}/transport", {"access_code": "1"}, "access_code"),
                             (f"records/{flight}/transport", {"starts": "tomorrow"}, "starts"),
                             (f"records/{flight}/transport", {"coach": 7}, "coach")):
        bad = c.patch(f"/api/hm/{path}", json=body, headers=_bearer("anna"))
        assert bad.status_code == 400 and word in bad.json()["error"], path
    assert len(_fields(rt, flight)) == n

    # Create: a stay on the trip, visible on it, editable with the stay's form.
    items = len(c.get(f"/api/hm/trips/{trip}", headers=_bearer("anna")).json()["itinerary"])
    t = c.post(f"/api/hm/trips/{trip}/records/lodging",
               json={"place": "Hotel Invented", "starts": "2026-08-18T15:00:00+05:00",
                     "guests": "2 adults"},
               headers=_bearer("anna"))
    assert t.status_code == 200, t.text
    assert len(t.json()["itinerary"]) == items + 1
    web._jobs.join()
    stay = next(i for i in t.json()["itinerary"]
                if c.get(f"/api/hm/records/{i.rsplit('/', 1)[1]}", headers=_bearer("anna")).json()["type"] == "lodging")
    sid = stay.rsplit("/", 1)[1]
    s = c.get(f"/api/hm/records/{sid}", headers=_bearer("anna")).json()
    assert s["place"] == "Hotel Invented" and s["guests"] == "2 adults"
    for body, status in (({}, 400), ({"place": "  "}, 400), ({"coach": "1"}, 400)):
        assert c.post(f"/api/hm/trips/{trip}/records/lodging", json=body,
                      headers=_bearer("anna")).status_code == status
    assert c.post(f"/api/hm/trips/{trip}/records/boat", json={"place": "x"},
                  headers=_bearer("anna")).status_code == 404

    # Delete, then it is gone; someone else's booking and trip are not there at all.
    for method, path, body in (("PATCH", f"records/{sid}/lodging", {"guests": "1"}),
                               ("DELETE", f"records/{sid}", None),
                               ("POST", f"trips/{trip}/records/wish", {"place": "x"})):
        assert c.request(method, f"/api/hm/{path}", json=body,
                         headers=_bearer("ben")).status_code == 404, path
    assert c.delete(f"/api/hm/records/{sid}", headers=_bearer("anna")).status_code == 204
    assert c.get(f"/api/hm/records/{sid}", headers=_bearer("anna")).status_code == 404
    assert c.delete(f"/api/hm/records/{sid}", headers=_bearer("anna")).status_code == 404


def test_work_strip_is_empty_idle_and_counts_the_batch_while_reading(rt):
    """`<hm-bar work>` polls this: nothing when idle, done/total while jobs are out."""
    import time
    web, c, _ = rt
    assert c.get("/api/hm/work", headers=_bearer("anna")).json() == {"work": []}
    with web._pending_lock:
        web._queued_at.extend([time.monotonic()] * 3)
        web._batch_done = 2
    try:
        got = c.get("/api/hm/work", headers=_bearer("anna")).json()
        assert got == {"work": [{"label": "Reading documents", "done": 2, "total": 5}]}
    finally:
        with web._pending_lock:
            web._queued_at.clear()
            web._batch_done = 0


def test_work_counter_resets_when_the_queue_runs_dry(rt):
    web, c, _ = rt
    for i in range(2):
        assert _ingest(c, body=PDF + f"%w{i}\n".encode(), name=f"w{i}.pdf").status_code == 201
    web._jobs.join()
    for _ in range(100):                    # task_done() comes just after the reset
        if web.work_state() == (0, 0):
            break
        time.sleep(0.05)
    assert web.work_state() == (0, 0) and web._batch_done == 0
    assert c.get("/api/hm/work", headers=_bearer("anna")).json() == {"work": []}


def test_a_form_names_start_and_end_as_the_record_does():
    """hmobile#511: the row said Starts and the form Start."""
    from app import records, views
    declared = next(e for e in views.VIEWS["entities"] if e["kind"] == "record")["fields"]
    words = {f["key"]: f["label"]["en"] for f in declared if f["key"] in ("starts", "ends")}
    for kind in ("lodging", "activity", "transport"):
        form = {f["key"]: f["label"] for f in records.form_for(kind)}
        assert {k: form[k] for k in words} == words
