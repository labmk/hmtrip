"""Reading a document without leaving the app.

The report that produced this file: *"there is no back button when opening a
PDF from the app. One can swipe back, but it's not very intuitive."* True, and
nothing about the link could have fixed it — the moment a PDF is handed to the
browser, the browser's viewer owns the screen, and an installed PWA has no
address bar to get out of it with. So the pages are drawn as pictures inside a
page of ours, which still has the top bar and a real `href` Back link.

The rendering half needs poppler, which lives in the image and not on a
developer machine — the same split as the kitinerary and `cjpeg` tests. What is
asserted on the host is everything that decides WHERE a tap goes and WHAT the
page offers when it cannot draw.
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import pages
from tests import hmc

FIXTURES = Path(__file__).parent / "fixtures"

needs_poppler = pytest.mark.skipif(
    not pages.available(), reason="poppler (pdftoppm/pdfinfo) not installed here")


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import web
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    importlib.reload(web)
    return TestClient(web.app, base_url="https://testserver")


def sign_in(client, username="hmadmin"):
    hmc.sign_in(client, username)
    client.post("/trips/new", follow_redirects=False)
    return client


def store(client, name="booking.pdf", data=None):
    """Put one document on trip 1 and return its id, without the queue."""
    from app import web
    con = web._con()
    try:
        path = Path(os.environ["HMTRIP_STORAGE"])
        path.mkdir(parents=True, exist_ok=True)
        blob = data if data is not None else (FIXTURES / "synthetic_lodging_confirmation.pdf").read_bytes()
        stored = path / name
        stored.write_bytes(blob)
        cur = con.execute(
            "INSERT INTO documents(trip_id, sha256, filename, byte_size, stored_path) "
            "VALUES(1,?,?,?,?) RETURNING id",
            (name + str(len(blob)), name, len(blob), str(stored)))
        doc_id = cur.fetchone()[0]
        con.commit()
        return doc_id
    finally:
        con.close()


# --- where a tap goes ------------------------------------------------------

def test_a_pdf_opens_in_the_app_and_a_wallet_pass_does_not():
    """A `.pkpass` handed to iOS offers "Add to Apple Wallet". A page of ours
    in front of that would charge a tap for nothing, so the rule is per format
    and lives in ONE function — three places link to documents."""
    from app import mount, ui
    assert ui.doc_href(7, "booking.pdf") == mount.url("/files/7/view")
    assert ui.doc_href(7, "SHOT.JPEG") == mount.url("/files/7/view")
    assert ui.doc_href(7, "boarding.pkpass") == mount.url("/files/7")
    assert ui.doc_href(7, "itinerary.docx") == mount.url("/files/7")


def test_the_card_links_to_the_viewer(client):
    sign_in(client)
    from app import web
    doc = store(client)
    con = web._con()
    try:
        item = con.execute(
            "INSERT INTO items(trip_id, kind, ref) VALUES(1,'lodging','apt1') "
            "RETURNING id").fetchone()[0]
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                    (item, doc))
        con.commit()
    finally:
        con.close()
    page = client.get("/?trip=1").text
    assert f'href="/files/{doc}/view"' in page


# --- the way back ----------------------------------------------------------

def test_the_viewer_has_a_real_back_link_to_the_record(client):
    """`href`, never history.back(): it has to work from a shared URL, with
    JavaScript off, and after a reload — and it lands on the CARD, because
    coming back to the top of a forty-record trip is a second way of losing
    your place."""
    from app import web
    sign_in(client)
    doc = store(client)
    con = web._con()
    try:
        item = con.execute(
            "INSERT INTO items(trip_id, kind, ref) VALUES(1,'lodging','apt1') "
            "RETURNING id").fetchone()[0]
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                    (item, doc))
        con.commit()
    finally:
        con.close()
    page = client.get(f"/files/{doc}/view").text
    assert f'class="b back" href="/?trip=1#i{item}"' in page
    assert "history.back" not in page


def test_a_document_belonging_to_no_record_goes_back_to_the_trip(client):
    sign_in(client)
    doc = store(client)
    page = client.get(f"/files/{doc}/view").text
    assert 'class="b back" href="/?trip=1"' in page


def test_the_original_is_always_one_tap_away(client):
    """The pictures are for reading. A ticket that has to be scanned, or a file
    somebody wants to forward, still needs the file itself."""
    sign_in(client)
    doc = store(client)
    assert f'href="/files/{doc}"' in client.get(f"/files/{doc}/view").text


# --- what it draws ---------------------------------------------------------

@needs_poppler
def test_a_pdf_is_drawn_page_by_page(client):
    sign_in(client)
    doc = store(client)
    page = client.get(f"/files/{doc}/view").text
    assert f'src="/files/{doc}/page/1.jpg"' in page
    r = client.get(f"/files/{doc}/page/1.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content[:2] == b"\xff\xd8", "a JPEG, not an error page with a 200"
    assert len(r.content) > 5000, "a page of a booking, not a blank strip"
    assert "immutable" in r.headers["cache-control"]


@needs_poppler
def test_the_page_count_is_asked_once_and_remembered(client):
    """`pdfinfo` is a process, and the trip page needs the number for every
    document it lists."""
    from app import web
    sign_in(client)
    doc = store(client)
    client.get(f"/files/{doc}/view")
    con = web._con()
    try:
        assert con.execute("SELECT page_count FROM documents WHERE id=?",
                           (doc,)).fetchone()[0] >= 1
    finally:
        con.close()


@needs_poppler
def test_the_offline_copy_carries_the_pictures_as_well_as_the_file(client):
    """A viewer whose pictures are missing with no signal is a blank screen
    where a booking should be — and it fails in exactly the situation the
    offline copy exists for. The carried copy (2.27.0) takes both from the
    sync walk's resources, none of them optional."""
    sign_in(client)
    doc = store(client)
    changes = client.get("/api/hm/sync").json()["changes"]
    res = next(c for c in changes if c["uri"] == f"hm://hmtrip/document/{doc}")["resources"]
    paths = {r["path"]: r for r in res}
    # The original AND the pictures: one is what you hand over at a gate, the
    # other is what you read on the way there.
    assert f"files/{doc}" in paths
    assert f"files/{doc}/page/1.jpg" in paths
    assert not any(r["optional"] for r in res)


@needs_poppler
def test_deleting_a_document_takes_its_pictures_with_it(client):
    from app import web
    sign_in(client)
    doc = store(client)
    client.get(f"/files/{doc}/page/1.jpg")
    con = web._con()
    try:
        stored = Path(con.execute("SELECT stored_path FROM documents WHERE id=?",
                                  (doc,)).fetchone()[0])
    finally:
        con.close()
    assert pages.cache_path(stored, doc, 1).exists()
    client.post(f"/files/{doc}/delete", data={"trip": 1}, follow_redirects=False)
    assert not pages.cache_path(stored, doc, 1).exists()


def test_a_format_this_app_cannot_draw_says_so(client):
    """The kit's rule: silent omission is the failure this codebase is built
    against. A panel that names the problem and offers the file."""
    sign_in(client)
    doc = store(client, "insurance.docx", b"PK\x03\x04 not really a document")
    page = client.get(f"/files/{doc}/view").text
    assert "cantshow" in page
    assert f'href="/files/{doc}"' in page
    assert "<img" not in page.split("<main")[-1]  # the chrome carries the mark (1.6.0)


def test_a_missing_file_is_not_a_broken_picture(client):
    """The row can outlive the file — a mount that was not ready, a restore in
    progress. Saying so beats a page of grey boxes."""
    from app import web
    sign_in(client)
    doc = store(client)
    con = web._con()
    try:
        Path(con.execute("SELECT stored_path FROM documents WHERE id=?",
                         (doc,)).fetchone()[0]).unlink()
    finally:
        con.close()
    page = client.get(f"/files/{doc}/view").text
    assert "cantshow" in page and "<img" not in page.split("<main")[-1]  # the chrome carries the mark (1.6.0)


# --- access ----------------------------------------------------------------

def test_the_viewer_and_the_pages_refuse_a_stranger(client):
    """Every route authenticates itself: WAN reaches this app through the
    tunnel, which never passes Traefik."""
    from app import accounts, web
    sign_in(client)
    doc = store(client)
    con = web._con()
    try:
        accounts.for_person(con, "selina", "user")
    finally:
        con.close()
    hmc.sign_out(client)
    for path in (f"/files/{doc}/view", f"/files/{doc}/page/1.jpg"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and "/_hmc/login" in r.headers["location"], path
    hmc.sign_in(client, "selina", "user")
    for path in (f"/files/{doc}/view", f"/files/{doc}/page/1.jpg"):
        assert client.get(path).status_code == 404, path


def _blank_pdf(width_pt: int, height_pt: int) -> bytes:
    """One empty page of the given size, written by hand: no PDF library is a test dependency."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] >>" % (width_pt, height_pt)]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)


def _jpeg_size(data: bytes) -> tuple[int, int]:
    i = 2
    while i < len(data):
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xC3:
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    raise ValueError("no frame header")


@needs_poppler
def test_a_phone_scan_page_is_drawn_within_the_side(tmp_path):
    """A phone's scan declares one point per camera pixel (2026-11-28: 2720 x 3627 pt)."""
    src = tmp_path / "scan.pdf"
    src.write_bytes(_blank_pdf(2720, 3627))
    out = pages.render(src, 1, 1)
    assert out is not None and max(_jpeg_size(out.read_bytes())) <= pages.SIDE
