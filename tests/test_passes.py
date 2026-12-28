"""The `pass` entity (hmtrip#144): the Passes page's cards as ordinary views, so
a native client swipes the same carousel the web draws. Invented passes only: two
passengers on one flight, a train between, a later return, and the two barcodes
that are not drawn. Checked with the vendored validators."""
from __future__ import annotations

import hashlib
import json
import struct
import zipfile
import zlib

from app import db, passcards, sync
from tests.test_routing import _bearer, _ingest, hc, rt  # noqa: F401  (fixture)
from tests.test_views import _entity, _views

A = _bearer("anna")
PKPASS = "application/vnd.apple.pkpass"

# What each invented barcode says; the decoded picture must give it back.
PAYLOADS = {"ada-out": "M1EXAMPLE/ADA  EXAMPLE1 NUEAGP XX 0101 227C",
            "bob-out": "M1EXAMPLE/BOB  EXAMPLE1 NUEAGP XX 0101 228C",
            "train": "TRAIN-TICKET-INVENTED-0042",
            "ada-back": "M1EXAMPLE/ADA  EXAMPLE2 AGPNUE XX 0102 014A"}


def _pass(kind, org, origin, dest, when, passenger, number, seat, code=None,
          barcode_format="PKBarcodeFormatAztec", **extra):
    transit = {"air": "PKTransitTypeAir", "train": "PKTransitTypeTrain"}[kind]
    body = {
        "passTypeIdentifier": "pass.invented", "organizationName": org,
        "description": "boarding_pass", "relevantDate": when + ":00Z",
        "boardingPass": {
            "transitType": transit,
            "headerFields": [{"key": "departTime", "label": "departure_time_label",
                              "ignoresTimeZone": True, "value": when + "Z"}],
            "primaryFields": [{"key": "origin", "value": origin},
                              {"key": "destination", "value": dest}],
            "secondaryFields": [{"key": "seat", "label": "Seat", "value": seat}],
            "auxiliaryFields": [{"key": "passenger", "label": "Passenger", "value": passenger},
                                {"key": "flight", "label": "Flight", "value": number},
                                {"key": "gate", "label": "Gate", "value": "B7"},
                                {"key": "bag", "label": "Bag", "value": "10 kg"}],
            "backFields": [{"key": "recordLocator", "value": "QWE123"}],
        },
    }
    if code is not None:
        body["barcodes"] = [{"format": barcode_format, "message": code,
                             "messageEncoding": "iso-8859-1"}]
    body.update(extra)
    return body


def _bytes(body: dict, tmp, name: str) -> bytes:
    path = tmp / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pass.json", json.dumps(body))
    return path.read_bytes()


def _file(web, c, tmp, name, body):
    r = _ingest(c, body=_bytes(body, tmp, name), name=name, ctype=PKPASS)
    assert r.status_code == 201, r.text
    web._jobs.join()


def _seed(rt):
    """Uploaded in the WRONG order (return first, outbound last): the cards must
    follow the journeys, not the uploads."""
    web, c, tmp = rt
    _file(web, c, tmp, "back.pkpass", _pass("air", "Example Air", "AGP", "NUE",
          "2026-08-21T18:30", "Ada Example", "XX102", "14A", PAYLOADS["ada-back"]))
    _file(web, c, tmp, "train.pkpass", _pass("train", "Example Rail", "Málaga", "Madrid",
          "2026-08-16T09:00", "Ada Example", "T42", "5B", PAYLOADS["train"]))
    _file(web, c, tmp, "bob.pkpass", _pass("air", "Example Air", "NUE", "AGP",
          "2026-08-14T11:45", "Bob Example", "XX101", "28C", PAYLOADS["bob-out"]))
    _file(web, c, tmp, "ada.pkpass", _pass("air", "Example Air", "NUE", "AGP",
          "2026-08-14T11:45", "Ada Example", "XX101", "27C", PAYLOADS["ada-out"]))
    con = db.connect(tmp / "r.sqlite")
    try:
        trip = con.execute("SELECT trip_id FROM documents LIMIT 1").fetchone()[0]
        ids = [r[0] for r in con.execute("SELECT id FROM documents ORDER BY id")]
    finally:
        con.close()
    # Ingest renames a file after what it is; the uploads' order names them here.
    return trip, dict(zip(("back.pkpass", "train.pkpass", "bob.pkpass", "ada.pkpass"), ids))


def _list(c, trip, who=A, **params):
    r = c.get("/api/hm/passes", params={"trip": trip, **params}, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def _decode(png: bytes):
    """A PNG back to its pixel rows, with the standard library only: signature,
    chunk CRCs, 8-bit greyscale, filter type 0."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, head = 8, b"", None
    while pos < len(png):
        size, kind = struct.unpack(">I4s", png[pos:pos + 8])
        data = png[pos + 8:pos + 8 + size]
        assert struct.unpack(">I", png[pos + 8 + size:pos + 12 + size])[0] == zlib.crc32(kind + data)
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", data)
        elif kind == b"IDAT":
            idat += data
        pos += 12 + size
    w, h, depth, ctype, _, _, interlace = head
    assert (depth, ctype, interlace) == (8, 0, 0)
    raw = zlib.decompress(idat)
    assert len(raw) == h * (w + 1)
    rows = []
    for y in range(h):
        line = raw[y * (w + 1):(y + 1) * (w + 1)]
        assert line[0] == 0
        rows.append(list(line[1:]))
    return rows


def _modules(rows):
    """The module matrix a rendered symbol shows: quiet zone cut away, each
    SCALE x SCALE block read once (and required to be uniform)."""
    q, s = passcards.QUIET * passcards.SCALE, passcards.SCALE
    inner = [r[q:len(r) - q] for r in rows[q:len(rows) - q]]
    n = len(inner) // s
    out = []
    for my in range(n):
        line = []
        for mx in range(n):
            block = {inner[my * s + dy][mx * s + dx] for dy in range(s) for dx in range(s)}
            assert len(block) == 1, "a module is a flat block, no antialiasing"
            line.append(1 if block.pop() == 0 else 0)
        out.append(line)
    return out, rows


def _expected(payload: str):
    from aztec_code_generator import AztecCode
    return [[1 if cell else 0 for cell in row]
            for row in AztecCode(payload.encode("iso-8859-1")).matrix]


# --- the declaration ----------------------------------------------------------

def test_the_pass_entity_and_the_trip_ref_are_declared_and_valid(rt):
    _, c, _ = rt
    doc = c.get("/.well-known/hm-app.json").json()
    assert hc.views_errors(_views(c), doc) == []
    ent = _entity(c, "pass")
    keys = [f["key"] for f in ent["fields"]]
    assert keys == ["title", "who", "ref", "icon", "symbol", "format", "message",
                    *[f"field{n}_{p}" for n in range(1, 5) for p in ("label", "value")],
                    "trip", "original"]
    by = {f["key"]: f for f in ent["fields"]}
    assert by["title"]["role"] == "title" and by["who"]["role"] == "subtitle"
    assert by["symbol"]["type"] == "image" and by["original"]["type"] == "file"
    assert by["trip"] == {**by["trip"], "type": "ref", "of": "trip"}
    assert ent["layouts"] == ["custom:hmtrip.passes", "list"]
    assert ent["list"]["filters"] == [{"key": "trip"}] and "actions" not in ent
    trip = _entity(c, "trip")
    assert next(f for f in trip["fields"] if f["key"] == "pass_cards") == {
        **next(f for f in trip["fields"] if f["key"] == "pass_cards"),
        "type": "ref", "of": "pass", "many": True}
    assert "pass" in doc["entities"]


# --- the cards ----------------------------------------------------------------

def test_cards_follow_the_itinerary_and_equal_the_pages_own_calculation(rt):
    trip, docs = _seed(rt)
    web, c, tmp = rt
    items = _list(c, trip)["items"]
    # Outbound (two passengers, in document order), the train, then the return.
    assert [i["id"] for i in items] == [str(docs[n]) for n in
                                        ("bob.pkpass", "ada.pkpass", "train.pkpass", "back.pkpass")]
    t = c.get(f"/api/hm/trips/{trip}", headers=A).json()
    assert t["pass_cards"] == [f"hm://hmtrip/pass/{i['id']}" for i in items]
    assert hc.item_errors(t, _entity(c, "trip")) == []
    # The stored files stay what trip.passes already says.
    assert len(t["passes"]) == 4 and all(f["mime"] == PKPASS for f in t["passes"])
    con = db.connect(tmp / "r.sqlite")
    try:
        cards = passcards.cards(con, trip)
    finally:
        con.close()
    assert [str(k["doc_id"]) for k in cards] == [i["id"] for i in items]
    out, train = items[0], items[2]
    assert hc.page_errors(_list(c, trip), _entity(c, "pass")) == []
    assert out["title"] == cards[0]["title"] == "Example Air — Nuremberg → Málaga"
    assert items[3]["title"] == "Example Air — Málaga → Nuremberg"
    assert "Example Air" in out["title"] and "→" in out["title"]
    assert [i["who"] for i in items] == ["Bob Example", "Ada Example", "Ada Example", "Ada Example"]
    assert "Example Rail" in train["title"] and train["icon"] == "train" and out["icon"] == "flight"
    # The four server-chosen pairs: seat, gate, flight first (passcards._wanted).
    assert (out["field1_label"], out["field1_value"]) == ("Seat", "28C")
    assert [k for k, _ in cards[0]["fields"]] == [out[f"field{n}_label"] for n in range(1, 5)]
    assert [v for _, v in cards[0]["fields"]] == [out[f"field{n}_value"] for n in range(1, 5)]
    assert out["original"] == {"path": f"files/{out['id']}", "mime": PKPASS, "name": out["original"]["name"],
                               "bytes": out["original"]["bytes"]}
    assert out["trip"] == f"hm://hmtrip/trip/{trip}" and out["format"] == "Aztec"
    assert out["message"] is None and out["symbol"] == f"files/{out['id']}/barcode.png"
    # Detail is the same row as the list item.
    for i in items:
        d = c.get(f"/api/hm/passes/{i['id']}", headers=A)
        assert d.status_code == 200 and d.json() == i
        assert hc.item_errors(d.json(), _entity(c, "pass")) == []


def test_pages_resume_and_the_trip_filter_scopes(rt):
    trip, _ = _seed(rt)
    _, c, _ = rt
    every = [i["id"] for i in _list(c, trip)["items"]]
    first = _list(c, trip, limit=3)
    rest = _list(c, trip, limit=3, after=first["next"])
    assert first["next"] and rest["next"] is None
    assert [i["id"] for i in first["items"] + rest["items"]] == every
    assert [i["id"] for i in c.get("/api/hm/passes", headers=A).json()["items"]] == every
    assert c.get("/api/hm/passes", params={"after": "99999"}, headers=A).status_code == 400
    assert c.get("/api/hm/passes", params={"limit": "x"}, headers=A).status_code == 400
    assert c.get("/api/hm/passes", params={"trip": "99"}, headers=A).status_code == 404


def test_authorization_every_route_refuses_a_stranger_and_another_account(rt):
    trip, docs = _seed(rt)
    _, c, _ = rt
    pid = docs["ada.pkpass"]
    for path in ("passes", f"passes/{pid}", f"files/{pid}/barcode.png"):
        assert c.get("/api/hm/" + path if path.startswith("passes") else "/" + path,
                     follow_redirects=False).status_code in (401, 303), path
    ben = _bearer("ben")
    assert c.get("/api/hm/passes", headers=ben).json() == {"items": [], "next": None}
    assert c.get("/api/hm/passes", params={"trip": trip}, headers=ben).status_code == 404
    assert c.get(f"/api/hm/passes/{pid}", headers=ben).status_code == 404
    assert c.get(f"/files/{pid}/barcode.png", headers=ben).status_code == 404
    assert c.get("/api/hm/passes/nope", headers=A).status_code == 404
    assert c.get("/api/hm/passes/999999", headers=A).status_code == 404
    # A document that is not a pass is no pass.
    web, _, tmp = rt
    r = _ingest(c)
    assert r.status_code == 201
    web._jobs.join()
    con = db.connect(tmp / "r.sqlite")
    try:
        pdf = con.execute("SELECT id FROM documents WHERE filename='booking.pdf'").fetchone()[0]
    finally:
        con.close()
    assert c.get(f"/api/hm/passes/{pdf}", headers=A).status_code == 404
    assert c.get(f"/files/{pdf}/barcode.png", headers=A).status_code == 404


def test_reads_write_nothing(rt):
    trip, docs = _seed(rt)
    _, c, tmp = rt

    def snapshot():
        con = db.connect(tmp / "r.sqlite")
        try:
            return (con.execute("PRAGMA data_version").fetchone()[0], con.total_changes,
                    [tuple(r) for r in con.execute("SELECT * FROM documents ORDER BY id")],
                    [tuple(r) for r in con.execute("SELECT * FROM items ORDER BY id")],
                    con.execute("SELECT count(*) FROM feed_events").fetchone()[0])
        finally:
            con.close()
    before = snapshot()
    _list(c, trip)
    c.get(f"/api/hm/trips/{trip}", headers=A)
    c.get(f"/api/hm/passes/{docs['ada.pkpass']}", headers=A)
    assert c.get(f"/files/{docs['ada.pkpass']}/barcode.png", headers=A).status_code == 200
    assert snapshot() == before


# --- the symbol ---------------------------------------------------------------

def test_the_symbol_is_a_png_that_decodes_to_the_exact_payload(rt):
    trip, docs = _seed(rt)
    _, c, _ = rt
    for name, key in (("ada.pkpass", "ada-out"), ("bob.pkpass", "bob-out"),
                      ("train.pkpass", "train"), ("back.pkpass", "ada-back")):
        r = c.get(f"/files/{docs[name]}/barcode.png", headers=A)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert "private" in r.headers["cache-control"]
        rows = _decode(r.content)
        matrix, _ = _modules(rows)
        # No Aztec decoder exists in the test environment, so the picture is read
        # back module by module and compared with the symbol the payload makes.
        assert matrix == _expected(PAYLOADS[key]), name
        # Black modules, white quiet zone, nothing in between.
        assert {p for row in rows for p in row} == {0, 255}
        q = passcards.QUIET * passcards.SCALE
        assert all(p == 255 for p in rows[0]) and all(p == 255 for row in rows for p in row[:q])
        assert len(rows) == len(rows[0]) == (len(matrix) + 2 * passcards.QUIET) * passcards.SCALE


def test_the_png_also_opens_in_an_image_library(rt):
    import io

    import pytest
    pil = pytest.importorskip("PIL.Image")
    trip, docs = _seed(rt)
    _, c, _ = rt
    r = c.get(f"/files/{docs['ada.pkpass']}/barcode.png", headers=A)
    im = pil.open(io.BytesIO(r.content))
    assert im.format == "PNG" and im.mode == "L" and im.size[0] == im.size[1]
    assert list(im.getdata()) == [p for row in _decode(r.content) for p in row]


def test_a_barcode_that_is_not_drawn_says_so_and_never_invents_one(rt):
    web, c, tmp = rt
    _file(web, c, tmp, "qr.pkpass", _pass("air", "Example Air", "NUE", "AGP", "2026-08-14T11:45",
          "Cy Example", "XX101", "29C", "QR-PAYLOAD-INVENTED", barcode_format="PKBarcodeFormatQR"))
    _file(web, c, tmp, "none.pkpass", _pass("air", "Example Air", "NUE", "AGP", "2026-08-14T11:45",
          "Di Example", "XX101", "30C"))
    items = {i["who"]: i for i in c.get("/api/hm/passes", headers=A).json()["items"]}
    qr, none = items["Cy Example"], items["Di Example"]
    assert qr["symbol"] is None and qr["format"] == "QR"
    assert "QR" in qr["message"] and qr["message"].endswith("QR-PAYLOAD-INVENTED")
    assert none["symbol"] is None and none["format"] is None and none["message"]
    assert "QR" not in none["message"] and "INVENTED" not in none["message"]
    for i in (qr, none):
        assert c.get(f"/files/{i['id']}/barcode.png", headers=A).status_code == 404
        assert i["original"]["mime"] == PKPASS
    assert hc.page_errors(c.get("/api/hm/passes", headers=A).json(), _entity(c, "pass")) == []


def test_a_missing_or_invalid_original_is_left_out_as_the_page_does(rt):
    trip, docs = _seed(rt)
    web, c, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        gone = con.execute("SELECT stored_path FROM documents WHERE id=?",
                           (docs["train.pkpass"],)).fetchone()[0]
        broken = con.execute("SELECT stored_path FROM documents WHERE id=?",
                             (docs["bob.pkpass"],)).fetchone()[0]
    finally:
        con.close()
    import os
    os.unlink(gone)
    open(broken, "wb").write(b"not a zip")
    ids = [i["id"] for i in _list(c, trip)["items"]]
    assert ids == [str(docs["ada.pkpass"]), str(docs["back.pkpass"])]
    assert c.get(f"/api/hm/passes/{docs['train.pkpass']}", headers=A).status_code == 404
    assert c.get(f"/api/hm/trips/{trip}", headers=A).json()["pass_cards"] == \
        [f"hm://hmtrip/pass/{i}" for i in ids]


def test_the_web_page_and_the_api_draw_the_same_cards(rt):
    trip, _ = _seed(rt)
    web, c, tmp = rt
    con = db.connect(tmp / "r.sqlite")
    try:
        titles = [k["title"] for k in passcards.cards(con, trip)]
    finally:
        con.close()
    assert [i["title"] for i in _list(c, trip)["items"]] == titles
    # The page is the other caller of the same function: no second copy of it remains.
    assert not hasattr(web, "_pass_cards") and not hasattr(web, "_pass_route")
    page = c.get(web.url(f"/passes?trip={trip}"), headers=A)
    assert page.status_code == 200 and page.text.count('class="pass"') == len(titles)


# --- sync ---------------------------------------------------------------------

def test_sync_carries_each_pass_with_its_symbol_and_original(rt):
    trip, docs = _seed(rt)
    web, c, tmp = rt
    assert "pass" in sync.KINDS
    ents = {e["kind"]: e for e in _views(c)["entities"]}
    page = c.get("/api/hm/sync", headers=A).json()
    assert hc.sync_page_errors(page, "hmtrip", sync.KINDS, ents) == [], page
    changes = {ch["uri"]: ch for ch in page["changes"]}
    t = c.get(f"/api/hm/trips/{trip}", headers=A).json()
    assert set(t["pass_cards"]) <= set(changes)
    for uri in t["pass_cards"]:
        pid = uri.rsplit("/", 1)[1]
        ch = changes[uri]
        assert ch["item"] == c.get(f"/api/hm/passes/{pid}", headers=A).json()
        by_path = {r["path"]: r for r in ch["resources"]}
        assert set(by_path) == {f"files/{pid}/barcode.png", f"files/{pid}"}
        assert all(not r["optional"] for r in ch["resources"])
        for path, res in by_path.items():
            served = c.get(web.url("/" + path), headers=A)
            assert served.status_code == 200
            assert hashlib.sha256(served.content).hexdigest() == res["sha256"], path
            assert len(served.content) == res["bytes"] and served.headers["content-type"] == res["mime"]
        assert by_path[f"files/{pid}/barcode.png"]["mime"] == "image/png"
        assert by_path[f"files/{pid}"]["mime"] == PKPASS
    # Ben holds none of it.
    assert not [ch for ch in c.get("/api/hm/sync", headers=_bearer("ben")).json()["changes"]
                if "/pass/" in ch["uri"]]


def test_repeated_walks_and_a_cold_kit_move_no_revision_and_no_hash(rt, monkeypatch):
    """The 2026-11-02 audit (refs hmtrip#137): the walk after an unchanged one must be
    empty, and so must one after the kit cache is gone, with every required resource
    hashed the same. The map draws from a fixed tile, so the kit carries a basemap."""
    import shutil
    from app.export import kit, mapview, pdf as pdfw
    from tests.test_kit import png_bytes
    pdfw.find_font()     # the walk leaves out a kit it cannot draw; CI's no-font run skips here
    tile = png_bytes(256, 256)
    monkeypatch.setattr(mapview, "fetch_tile", lambda z, x, y, timeout=6.0: tile)
    trip, _ = _seed(rt)
    web, c, tmp = rt

    def walk(since=None):
        params = {"since": since} if since else {}
        return c.get("/api/hm/sync", params=params, headers=A).json()

    def resources(page):
        return {(ch["uri"], ch["rev"], r["path"], r["sha256"], r["bytes"])
                for ch in page["changes"] for r in ch.get("resources", [])}

    first = walk()
    held = resources(first)
    assert any(r[2] == f"kit?trip={trip}" for r in held)
    as_of = first["as_of"]
    for _ in range(3):
        page = walk(as_of)
        assert page["changes"] == [], [ch["uri"] for ch in page["changes"]]
        as_of = page["as_of"]
    shutil.rmtree(kit.cache_dir())
    assert walk(as_of)["changes"] == []
    assert resources(walk()) == held


def test_a_pass_revision_follows_its_digest_and_a_removed_pass_is_a_tombstone(rt):
    trip, docs = _seed(rt)
    web, c, tmp = rt
    page = c.get("/api/hm/sync", headers=A).json()
    as_of = page["as_of"]
    uri = f"hm://hmtrip/pass/{docs['train.pkpass']}"
    rev = next(ch["rev"] for ch in page["changes"] if ch["uri"] == uri)
    # Nothing changed: nothing new.
    assert c.get("/api/hm/sync", params={"since": as_of}, headers=A).json()["changes"] == []
    # Deleting the document that is the pass removes it by tombstone.
    assert c.delete(f"/api/hm/documents/{docs['train.pkpass']}", headers=A).status_code in (204, 403)
    con = db.connect(tmp / "r.sqlite")
    try:
        still = con.execute("SELECT 1 FROM documents WHERE id=?", (docs["train.pkpass"],)).fetchone()
        if still:
            # It backs a record: removing the file from the store is the other way a pass goes.
            import os
            os.unlink(con.execute("SELECT stored_path FROM documents WHERE id=?",
                                  (docs["train.pkpass"],)).fetchone()[0])
    finally:
        con.close()
    later = c.get("/api/hm/sync", params={"since": as_of}, headers=A).json()
    gone = next(ch for ch in later["changes"] if ch["uri"] == uri)
    assert gone["deleted"] is True and gone["rev"] > rev
