"""HTTP interface.

The assertions that matter here are about *access*: this app is reachable from
the internet through the tunnel, and the tunnel bypasses Traefik entirely, so
nothing upstream is protecting it. Every route must refuse an unauthenticated
caller on its own.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.ui import ICONS
from fastapi.testclient import TestClient

from tests import hmc


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    # https:// on purpose: HMC's `hm_access` cookie is Secure, so an http test client
    # silently drops it and every authenticated test fails in a way that looks
    # like broken routing. Every real path here is HTTPS anyway — Traefik on the
    # LAN, Cloudflare over WAN.
    client = TestClient(web.app, base_url="https://testserver")
    jobs = web._jobs
    try:
        yield client
    finally:
        # A queued upload must finish before the next test reloads the app with another database.
        jobs.join()
        client.close()


def body(page: str) -> str:
    """The page without its stylesheet.

    tokens.css, netdot.css and tabs.css are INLINED into every page, and
    tabs.css documents its own markup contract in a comment — so a test that
    greps the raw HTML for `class="tabs"` matches the stylesheet and passes on
    a page that renders no strip at all. Two of these tests did exactly that
    before this helper existed. Anything asserting about the RENDERED page must
    look past <style>.
    """
    return page.split("</style>")[-1]


def sign_in(client, username="hmadmin", level="admin"):
    hmc.sign_in(client, username, level)
    # A TRIP IS STARTED, NOT CONJURED. Opening the app used to create one for
    # an admin who had none — silently, named after the month, on a GET. Since
    # 2026-08-29 an account with no active trip gets the start screen and its
    # one button, so a test that wants a trip presses it.
    client.post("/trips/new", follow_redirects=False)
    return client


# --- access control -------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("get", "/"), ("get", "/calendar?trip=1"), ("get", "/map?trip=1"), ("get", "/tile/3/4/2"), ("get", "/files/1"),
    ("post", "/upload?trip=1"), ("post", "/note?trip=1"),
    ("post", "/items?trip=1"), ("post", "/items/1/delete"),
    # The photo surface is internet-facing like everything else here, and the
    # proxy is the one route that speaks to another service with a stored key.
    ("get", "/photos?trip=1"), ("get", "/photos/some-asset?trip=1"),
    ("get", "/photo/some-asset?trip=1"),
    ("post", "/photos/upload?trip=1"), ("post", "/photos/sync?trip=1"),
    ("post", "/photos/link?trip=1"), ("post", "/photos/unlink?trip=1"),
    # /settings/immich went with the retired connection (2026-08-22). The
    # /photos/link and /photos/unlink routes STAY in this list: they are the
    # album plumbing, kept working so the feature can be picked up again, and
    # an unreachable route that still exists must still refuse a stranger.
])
def test_every_route_refuses_an_anonymous_caller(client, method, path):
    r = getattr(client, method)(path, follow_redirects=False)
    if method == "get":
        assert r.status_code == 303 and "/_hmc/login" in r.headers["location"], path
    else:
        assert r.status_code == 401 and "/_hmc/login" in r.text, path


def test_a_token_without_an_hmtrip_entry_signs_in_once_more_then_is_refused(client):
    """A token older than the grant goes back to HMC once; only a second refusal is the 403."""
    hmc.sign_in(client, "outsider", None)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/_hmc/login?next=")
    cookies = r.headers.get_list("set-cookie")
    assert any(c.startswith("hm_regrant=1") for c in cookies)
    assert any(c.startswith("hm_access=") and "Max-Age=0" in c for c in cookies)
    hmc.sign_in(client, "outsider", None)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 403 and "HMC has not given you access to HMTrip" in r.text
    assert "hm_regrant" not in client.cookies


def test_a_stale_token_comes_back_with_the_grant(client):
    hmc.sign_in(client, "outsider", None)
    assert client.get("/", follow_redirects=False).status_code == 303
    hmc.sign_in(client, "outsider", "user")
    assert client.get("/", follow_redirects=False).status_code == 200


def test_a_bearer_call_without_an_hmtrip_entry_keeps_the_403(client):
    r = client.get("/", headers={"Authorization": "Bearer " + hmc.token("outsider", None)}, follow_redirects=False)
    assert r.status_code == 403


def test_the_level_is_read_on_every_request(client):
    sign_in(client)                       # admin creates trip 1
    hmc.sign_in(client, "selina", "user")
    assert client.get("/?trip=1", follow_redirects=False).status_code == 404
    hmc.sign_in(client, "selina", "admin")
    assert client.get("/?trip=1", follow_redirects=False).status_code == 200


def test_writing_to_a_missing_trip_is_404_not_500(client):
    """An unhandled foreign-key error would be a 500 on an internet-facing
    endpoint, which is both noisy and informative to whoever poked it."""
    sign_in(client)
    for path in ("/note?trip=999", "/items?trip=999", "/upload?trip=999"):
        assert client.post(path, data={"body": "x", "kind": "activity"}).status_code == 404
    assert client.get("/package?trip=999").status_code == 404


def test_health_is_open_because_the_prober_needs_it(client):
    """It carries the version too: a probe that already runs every minute is
    the cheapest place to learn WHICH build answered."""
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"] == Path("VERSION").read_text().strip()


# --- behaviour ------------------------------------------------------------

def test_first_visit_creates_a_trip_and_renders(client):
    sign_in(client)
    r = client.get("/")
    assert r.status_code == 200
    # The document picker is a <label for="up">: it works with no script.
    assert 'for="up"' in r.text
    assert 'class="top"' in r.text and 'class="pill"' in r.text, "the shared header and the sections"


def test_manual_add_outranks_extractors(client):
    """A human correction must stick, not be re-won by the next re-extract."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "activity",
                                       "title_field": "Museo Sorolla",
                                       "start_local": "2026-08-19T10:00:00"})
    page = client.get("/?trip=1").text
    assert "Museo Sorolla" in page

    from app import db
    from app.extract import reconcile
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    assert reconcile.resolve(con, item)["place_name"]["path"] == "human"


def test_a_note_is_saved_immediately_not_queued(client):
    """Typing "the door sticks" used to feel like submitting a form to an
    office: the note only appeared once an extractor had finished with it."""
    sign_in(client)
    r = client.post("/note?trip=1", data={"body": "dinner on the 18th"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "dinner on the 18th" in client.get("/?trip=1&view=docs").text


def test_upload_queues_and_returns_immediately(client, tmp_path):
    sign_in(client)
    src = Path(__file__).parent / "fixtures" / "synthetic_lodging_confirmation.pdf"
    r = client.post("/upload?trip=1", files={"files": ("t.pdf", src.read_bytes(),
                                                       "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303 and "queued" in r.headers["location"]


def test_the_calendar_is_served_as_itself(client):
    """The zip is gone and so is the KML. What is left is the one thing a PDF
    cannot be, as a single file the calendar app opens directly."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "X",
                                       "start_local": "2026-08-19T10:00:00"})
    ics = client.get("/calendar?trip=1")
    assert ics.status_code == 200 and ics.text.startswith("BEGIN:VCALENDAR")
    assert "attachment" in ics.headers.get("content-disposition", "")


def test_removing_an_item_takes_it_off_the_timeline(client):
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "Gone",
                                       "start_local": "2026-08-19T10:00:00"})
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/delete")
    assert "Gone" not in client.get("/?trip=1").text


# --- panels, roles and gap actions ----------------------------------------

def test_the_sections_and_menus_work_without_js(client):
    """Links and <details>, no script: Timeline, Map and Documents each have a URL, and the way they are
    marked is the page's, not a script's."""
    sign_in(client)
    for query, on in (("", "Timeline"), ("&view=map", "Map"), ("&view=docs", "Documents")):
        page = body(client.get(f"/?trip=1{query}").text)
        pill = page.split('class="pill"')[1].split("</nav>")[0]
        assert [w for w in ("Timeline", "Map", "Documents") if f">{w}</a>" in pill] == ["Timeline", "Map", "Documents"]
        assert f'aria-current="page">{on}</a>' in pill
        assert '<details class="hdr-menu acct">' in page and "<dialog" in page


def test_viewport_and_ios_affordances_are_present(client):
    sign_in(client)
    page = client.get("/").text
    assert "viewport-fit=cover" in page          # content clears the notch
    assert "color-scheme" in page                 # honours dark mode
    assert 'name="viewport"' in page


def test_needs_attention_is_absent_when_nothing_is_wrong(client):
    sign_in(client)
    page = client.get("/").text
    assert 'id="to-check"' not in page, "a line that says nothing is wrong is noise"


def test_needs_attention_appears_with_an_action_when_there_is_a_gap(client):
    sign_in(client)
    from app import db
    from app.extract import reconcile
    from app.model import ExtractedItem
    con = db.connect(os.environ["HMTRIP_DB"])
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "A", "start_local": "2026-08-17T11:00:00",
        "end_local": "2026-08-17T14:00:00", "from_name": "X",
        "to_name": "Madrid Atocha"}, 1.0).clean(), "human", None)])
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "B", "start_local": "2026-08-21T13:00:00",
        "end_local": "2026-08-21T15:00:00", "from_name": "Madrid-Chamartin",
        "to_name": "Valencia"}, 1.0).clean(), "human", None)])
    page = client.get("/?trip=1").text
    assert 'id="to-check"' in page and 'id="g1"' in page
    # The operator's requirement: propose connecting the two points and let the
    # person type what it was.
    assert "/gaps/connect" in page
    assert "taxi" in page


def test_connecting_a_gap_creates_a_record_from_what_the_person_typed(client):
    sign_in(client)
    from app import db, people
    from app.extract import reconcile
    from app.model import ExtractedItem
    con = db.connect(os.environ["HMTRIP_DB"])
    a = reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "A", "start_local": "2026-08-17T11:00:00",
        "end_local": "2026-08-17T14:00:00", "to_name": "Madrid Atocha"},
        1.0).clean(), "human", None)])[0]
    b = reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "B", "start_local": "2026-08-17T16:00:00",
        "from_name": "Madrid-Chamartin"}, 1.0).clean(), "human", None)])[0]
    client.post("/gaps/connect?trip=1",
                data={"from_item": a, "to_item": b, "mode": "taxi"})
    modes = {r[0] for r in con.execute(
        "SELECT value FROM item_fields WHERE field='mode'")}
    assert '"taxi"' in modes


def test_a_user_cannot_see_a_trip_they_are_not_on(client):
    sign_in(client)                       # admin creates trip 1
    from app import accounts, db
    con = db.connect(os.environ["HMTRIP_DB"])
    accounts.for_person(con, "selina", "user")
    hmc.sign_in(client, "selina", "user")
    assert client.get("/?trip=1").status_code == 404
    # The start screen, not somebody else's trip. It says the same thing the
    # old bare page did — "ask whoever runs this" — and now also carries the
    # button, because any account may start a trip of its own.
    page = client.get("/").text
    assert "No trip on the go" in page
    assert "ask whoever runs this" in page
    assert 'data-open="newtrip"' in page


def test_a_wallet_pass_is_served_so_ios_offers_wallet(client, tmp_path):
    sign_in(client)
    from app import db, ingest
    from app.reference.codes import Reference
    import json, zipfile
    pk = tmp_path / "boarding.pkpass"
    with zipfile.ZipFile(pk, "w") as z:
        z.writestr("pass.json", json.dumps({"description": "x", "organizationName": "y"}))
    con = db.connect(os.environ["HMTRIP_DB"])
    rep = ingest.ingest_file(con, 1, pk, tmp_path / "store", ref=Reference(),
                             llm_provider=None)
    r = client.get(f"/files/{rep.document_id}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.apple.pkpass"


# --- settings, available to every user ------------------------------------

def test_any_user_can_reach_their_own_settings(client):
    """A family member reaches /settings, titled Account; its first line is HMC's account."""
    hmc.sign_in(client, "selina", "user")
    page = client.get("/settings")
    assert page.status_code == 200
    main = body(page.text).split("<main>")[1]
    assert "<h1>Account</h1>" in page.text.split("<main>")[0]
    assert main.index("/_hmc/account") < main.index("<details")
    assert "HMC account (name, passkeys, passphrase)" in main


def test_cards_carry_a_type_icon_and_a_category_class(client):
    """Colour and icon separate travel from staying without reading the title."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Hotel X",
                                       "start_local": "2026-08-14T15:00:00"})
    client.post("/items?trip=1", data={"kind": "transport", "title_field": "T1",
                                       "start_local": "2026-08-15T09:00:00"})
    page = client.get("/?trip=1").text
    assert 'class="item k-lodging"' in page
    assert 'class="item k-transport"' in page
    assert "<svg class=\"ico\"" in page
    assert "http" not in page.split("<style>")[1].split("</style>")[0], \
        "icons must be inline, not fetched"


# --- editing --------------------------------------------------------------

def test_a_record_can_be_edited_and_the_change_wins(client):
    """A human correction must outrank the extractors and survive re-import."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Wrong Name",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db
    from app.extract import reconcile
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]

    form = client.get(f"/items/{item}/edit")
    assert form.status_code == 200 and "Wrong Name" in form.text

    r = client.post(f"/items/{item}/edit",
                    data={"place_name": "Correct Name", "address": "Calle Uno 1",
                          "start_local": "2026-08-14T15:00:00"},
                    follow_redirects=False)
    assert r.status_code == 303
    resolved = reconcile.resolve(con, item)
    assert resolved["place_name"]["value"] == "Correct Name"
    assert resolved["place_name"]["path"] == "human"


def test_editing_does_not_destroy_what_the_extractor_said(client):
    """The old value stays inspectable — that is the point of per-field rows."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Original",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"place_name": "Replaced"})
    values = {r[0] for r in con.execute(
        "SELECT value FROM item_fields WHERE item_id=? AND field='place_name'", (item,))}
    assert '"Original"' in values and '"Replaced"' in values


def test_a_user_cannot_edit_a_record_on_a_trip_they_cannot_see(client):
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Private",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import accounts, db
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    accounts.for_person(con, "selina", "user")
    hmc.sign_in(client, "selina", "user")
    assert client.get(f"/items/{item}/edit").status_code == 404
    assert client.post(f"/items/{item}/edit", data={"place_name": "x"}).status_code == 404


def test_a_card_folds_by_its_own_header(client):
    """No "details" link and no "less": the header IS the control, and the
    checkbox has to come BEFORE it or no sibling selector can reach it.

    The folded card carries the header and nothing else — a confirmation
    number under every record was a second line of grey text nobody read at a
    glance, and the place it belongs is inside the fold, where it already is.
    """
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Hotel",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import web
    item = web._con().execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"place_name": "Hotel",
                                             "confirmation": "V8MZCF"})
    page = client.get("/?trip=1").text
    assert 'class="more-label"' not in page and ">details<" not in page
    card = page[page.index('class="item '):]
    card = card[:card.index("</h3>")]
    assert card.index('class="more"') < card.index("<h3>"), "checkbox first"
    assert '<label class="hd" for="m' in card
    assert "V8MZCF" not in card, "the confirmation number is inside the fold"
    assert "V8MZCF" in page, "and still on the card"
    assert 'class="detail"' in page
    assert 'class="flow"' in page, "the spine wraps each day's cards"


def test_starting_a_trip_creates_one_instead_of_renaming_the_current_one(client):
    """The default trip is named after the month, and `trips.create()` reuses a
    trip by name — which is right when a document arrives for that month and
    wrong when a person presses "Start a trip". Before the fix the second trip
    in one month returned the first trip's id, renamed it, and redirected to
    it: the household's current trip quietly became the new one."""
    from app import db, trips
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    before = con.execute("SELECT name FROM trips WHERE id=1").fetchone()["name"]
    r = client.post("/trips/new", data={"name": "Vienna"}, follow_redirects=False)
    assert r.status_code == 303
    rows = con.execute("SELECT id, name FROM trips ORDER BY id").fetchall()
    assert len(rows) == 2, "a second trip must exist"
    assert rows[0]["name"] == before, "and the first must be untouched"
    assert rows[1]["name"] == "Vienna"
    # The ingest path keeps reusing, which is the whole reason create() does it.
    from datetime import date
    assert trips.create(con, date.today(), None) == 1

# --- the page notices when processing finishes ----------------------------

def test_pending_is_counted_per_trip_not_per_instance(client):
    """One number for the whole instance cannot answer "is MY upload done", and
    would keep one trip's page reloading because another trip is busy."""
    from app import web
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"})
    web._pending.clear()
    web._pending[1] = 2
    assert client.get("/pending?trip=1").json() == {"pending": 2}
    assert client.get("/pending?trip=2").json() == {"pending": 0}
    web._pending.clear()


def test_pending_is_never_cached(client):
    """A liveness answer that can be served from a cache is a wrong answer —
    the same reason /ping is excluded from the service worker."""
    sign_in(client)
    r = client.get("/pending?trip=1")
    assert r.headers["cache-control"] == "no-store"


def test_pending_refuses_a_trip_you_are_not_on(client):
    sign_in(client)
    assert client.get("/pending?trip=999").status_code in (403, 404)


def test_processing_offers_a_plain_refresh_link(client):
    """With JavaScript off the poller does not exist, so the only way to find
    out is a link — and while a big PDF is being read it is the honest offer."""
    from app import web
    sign_in(client)
    web._pending[1] = 1
    try:
        page = body(client.get("/?trip=1").text)
        assert 'id="status" data-trip="1"' in page
        assert 'href="/?trip=1">↻ refresh</a>' in page
    finally:
        web._pending.clear()
    # …and it is absent when there is nothing to wait for.
    assert "↻ refresh" not in body(client.get("/?trip=1").text)


# --- the action row is glyphs now -----------------------------------------

def test_every_icon_button_still_says_what_it_is(client):
    """An icon-only control that says nothing to a screen reader is not a shorter label, it is no label."""
    import re
    sign_in(client)
    with_places(client)
    for query in ("", "&view=map", "&view=docs"):
        head = body(client.get(f"/?trip=1{query}").text).split("</header>")[0]
        for tag in re.findall(r'<(?:summary|a|button|label)[^>]*class="b[ "][^>]*>', head):
            assert "aria-label=" in tag, tag


def test_archiving_is_a_trip_tool_and_still_asks(client):
    """Nothing is deleted and one tap puts it back, but the trip drops out of trips.match(), so the next
    boarding pass files somewhere else. Tools opens the dialog, which says so and holds the plain form."""
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    tools = page.split(" tools corner")[1].split("</details>")[0]
    assert 'data-open="thistrip"' in tools
    dialog = page.split('id="thistrip"')[1].split("</dialog>")[0]
    assert 'action="/trips/1/archive"' in dialog and "takes no new documents" in dialog
    assert page.count('action="/trips/1/archive"') == 1


def test_unarchive_keeps_its_word(client):
    """Two identical boxes distinguished by colour alone would be the one pair
    in that row you could confuse — and un-archiving only puts something back."""
    sign_in(client)
    client.post("/trips/1/archive")
    page = body(client.get("/?trip=1").text)
    assert "Un-archive" in page


def with_places(client, trip=1):
    """A record carrying coordinates, so the trip actually has a map.

    Typed records have no coordinates, so a hand-made trip has no map at all —
    which is exactly the case the globe must not appear for, and the reason
    these two tests have to build one on purpose.
    """
    import json as _json
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    cur = con.execute("INSERT INTO items(trip_id, kind, dedup_key) "
                      "VALUES(?,?,?) RETURNING id", (trip, "lodging", "m|places"))
    item = cur.fetchone()[0]
    for f, v in (("place_name", "Málaga"), ("lat", 36.72), ("lng", -4.42),
                 ("start_local", "2026-08-14T15:00:00")):
        con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                    "VALUES(?,?,?,?,?)", (item, f, _json.dumps(v), "human", 1.0))
    con.commit()
    return item


def test_a_trip_with_no_coordinates_gets_no_globe(client):
    """A button that toggles nothing is worse than no button — it looks like a
    broken one. Found by rendering: the harness trip is typed by hand."""
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    assert "data-src=" not in page
    page = body(client.get("/?trip=1&view=map").text)
    assert "data-src=" not in page and "No booking has a place" in page


def test_the_map_is_a_section_and_stands_beside_the_days(client):
    """A section of its own, and on a wide window the pane beside the Timeline. The picture is asked for
    in the size of its box; with no script the plain one stands there."""
    sign_in(client)
    with_places(client)
    own = body(client.get("/?trip=1&view=map").text)
    assert 'data-src="/map?trip=1"' in own and '<noscript><img src="/map?trip=1"' in own
    assert '<body class="onmap"' in own and "data-fit" in own.split("</header>")[0]
    beside = body(client.get("/?trip=1").text)
    assert 'class="page two"' in beside and 'data-src="/map?trip=1"' in beside


def test_the_map_is_planned_for_the_box_it_is_drawn_in(client):
    sign_in(client)
    with_places(client)
    assert 'viewBox="0 0 880 470"' in client.get("/map?trip=1").text
    assert 'viewBox="0 0 390 700"' in client.get("/map?trip=1&w=390&h=700&foot=76").text
    assert 'viewBox="0 0 2000 1600"' in client.get("/map?trip=1&w=99999&h=99999").text, "bounded"
    # One day or one kind of booking, from the view options.
    # A sized map embeds no tiles, however many its box takes: it says where it lies, and the
    # script asks /tile. The carried copy's has no such thing.
    assert ' data-z="' in client.get("/map?trip=1&w=1425&h=822").text
    assert ' data-z="' not in client.get("/map?trip=1").text
    assert client.get("/map?trip=1&day=2026-08-14").status_code == 200
    assert client.get("/map?trip=1&day=2026-08-15").status_code == 404, "nothing that day"


# --- +🤖: words and whatever you have -------------------------------------

def test_the_ai_form_takes_text_and_a_file_in_one_submission(client, tmp_path,
                                                             monkeypatch):
    """The two ways in are one decision — "what have I got" — so the sentence
    and the photograph of the address go together, not through two features.

    The queue is watched at the door rather than counted afterwards: the worker
    is a live thread, so `pending_for()` races it — this test passed alone and
    failed in the suite until it stopped asking a moving number."""
    from app import web
    queued = []
    monkeypatch.setattr(web, "_queue", lambda kind, trip, payload: queued.append(kind))
    sign_in(client)
    r = client.post("/ai?trip=1",
                    data={"text": "We're in Lisbon 3-7 October, at my sister's"},
                    files={"file": ("address.jpg", b"\xff\xd8\xff\xe0 not really a jpeg",
                                    "image/jpeg")},
                    follow_redirects=False)
    assert r.status_code == 303
    # `aifile`, not `file`: the model path only. A booking goes the other way.
    assert queued == ["note", "aifile"]


def test_the_text_is_a_note_the_moment_it_arrives(client):
    """A person's sentence must not depend on a model finishing, or being
    reachable. Same rule as /note, and the reason it exists."""
    from app import db, notes as notes_mod, web
    sign_in(client)
    client.post("/ai?trip=1", data={"text": "staying at my sister's"},
                follow_redirects=False)
    con = db.connect(os.environ["HMTRIP_DB"])
    assert any("sister" in n["body"] for n in notes_mod.for_trip(con, 1))


def test_an_empty_ai_submission_does_nothing(client, monkeypatch):
    from app import web
    queued = []
    monkeypatch.setattr(web, "_queue", lambda *a: queued.append(a))
    sign_in(client)
    r = client.post("/ai?trip=1", data={"text": "   "}, follow_redirects=False)
    assert r.status_code == 303
    assert queued == []


def test_the_ai_file_skips_the_deterministic_reader(tmp_path):
    """kitinerary has nothing to say about a photograph of a handwritten
    address, and running it anyway files an `empty` extraction that reads like
    a failure in the log."""
    from app import db, ingest
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'Lisbon')")
    src = tmp_path / "note.txt"
    src.write_text("a handwritten address")
    rep = ingest.ingest_file(con, 1, src, tmp_path / "store",
                             llm_provider=None, machine=False)
    rows = con.execute("SELECT path FROM extractions WHERE document_id=?",
                       (rep.document_id,)).fetchall()
    assert not [r for r in rows if r["path"] == "machine"]


def test_the_booking_picker_still_runs_both_paths(tmp_path):
    from app import db, ingest
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'Lisbon')")
    src = tmp_path / "booking.txt"
    src.write_text("a booking")
    rep = ingest.ingest_file(con, 1, src, tmp_path / "store", llm_provider=None)
    rows = con.execute("SELECT path FROM extractions WHERE document_id=?",
                       (rep.document_id,)).fetchall()
    assert [r for r in rows if r["path"] == "machine"]


def test_a_new_trip_says_what_to_do_next(client):
    """A new trip is the one screen where somebody has no idea what to do: it says so, with the buttons."""
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    empty = page.split('class="nothing"')[1].split("</div>")[0]
    assert 'for="up"' in empty and 'data-open="ai"' in empty


def test_start_a_trip_is_in_tools_and_opens_one_dialog(client):
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    assert 'data-open="newtrip"' in page.split(" tools corner")[1].split("</details>")[0]
    assert page.count('id="newtrip"') == 1, "one dialog, whoever opens it"


# --- search results lead somewhere ----------------------------------------

def test_a_search_hit_is_a_link_to_the_highlighted_record(client):
    """A result you cannot act on is a quotation. Finding "Prado, 10:00" is
    only useful if you are looking at that record a moment later."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "Prado",
                                       "start_local": "2026-08-14T10:00:00"})
    page = body(client.get("/search?trip=1&q=Prado").text)
    assert '<a class="frow" href="/?trip=1#i1"' in page
    # …and the card it lands on carries that id, or the link goes nowhere.
    assert 'id="i1"' in body(client.get("/?trip=1").text)


def test_the_highlight_is_css_only(client):
    """:target, so no JavaScript is involved, the highlight survives a reload,
    and the URL can be sent to somebody. scroll-margin-top comes with it: the
    header is sticky, so an anchor flush to the top of the viewport lands
    underneath it and the one record you were sent to is the one hidden."""
    sign_in(client)
    css = client.get("/?trip=1").text.split("</style>")[0]
    assert ".item:target" in css
    assert "scroll-margin-top" in css


def test_the_page_does_not_count_what_it_is_showing(client):
    """The timeline is directly below, so "3 items" counted the thing you are
    looking at — the same reason the count came off the tab. What stays is the
    state that is NOT on the page: documents still being read."""
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    assert "items</p>" not in page and "0 items" not in page


# --- the trip tab strip ---------------------------------------------------
# hmkit blocks/ui.md, "One project per tab". Switching trips was two taps and a
# menu; it is one tap now, and these are the four rules that make it a tab strip
# rather than a second menu.

def test_one_trip_gets_no_strip_and_is_named_under_the_apps_name(client):
    """With nothing to switch to, a strip is the trip's name in a control that does nothing."""
    sign_in(client)
    client.get("/")
    client.post("/trips/1/rename", data={"name": "Vienna"})
    page = body(client.get("/").text)
    assert 'class="tabs"' not in page
    assert "Vienna" in page.split('id="context"')[1].split("</p>")[0]


def test_the_trip_coming_next_stands_first_and_opens_first(client):
    """Under way or next first, then the later ones, then those with no dates, the past last."""
    import re
    from datetime import date, timedelta
    sign_in(client)
    client.get("/")
    ids = [1]
    for name in ("Later", "Next", "Past"):
        client.post("/trips/new", data={"name": name})
        ids.append(ids[-1] + 1)
    for trip, away in ((2, 60), (3, 5), (4, -90)):
        client.post(f"/items?trip={trip}", data={"kind": "activity", "title_field": "X",
                    "start_local": f"{date.today() + timedelta(days=away)}T10:00:00"})
    page = body(client.get("/").text)
    strip = page.split('class="tabs"')[1].split("</nav>")[0]
    assert re.findall(r'href="/\?trip=(\d)"', strip) == ["3", "2", "1", "4"]
    assert 'data-place="hmtrip:3:timeline:"' in page, "and it is the one that opens"


def test_a_trip_under_way_shows_today_and_has_the_next_departure_open(client):
    from datetime import date, timedelta
    sign_in(client)
    client.get("/")
    for away, name in ((-2, "Out"), (3, "Back")):
        client.post("/items?trip=1", data={"kind": "transport", "title_field": name,
                    "start_local": f"{date.today() + timedelta(days=away)}T10:00:00"})
    page = body(client.get("/?trip=1").text)
    assert page.count('id="today"') == 1 and 'class="act" href="#today"' in page
    assert page.count("checked>") == 1
    assert "checked" in page.split('id="i2"')[1][:300], "the one still to leave, not the one gone"
    # A trip that is not under way has neither.
    client.post("/trips/new", data={"name": "Later"})
    client.post("/items?trip=2", data={"kind": "transport", "title_field": "Z",
                "start_local": f"{date.today() + timedelta(days=30)}T10:00:00"})
    page = body(client.get("/?trip=2").text)
    assert 'id="today"' not in page and "checked>" not in page and 'class="act"' not in page


def test_the_view_options_leave_in_one_kind(client):
    sign_in(client)
    client.get("/")
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Casa", "start_local": "2026-08-14T15:00"})
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "Prado", "start_local": "2026-08-15T10:00"})
    page = body(client.get("/?trip=1&kind=stays").text)
    assert "Casa" in page and "Prado" not in page
    assert 'class="dot"' in page.split("</header>")[0], "an option that hides something says so"
    assert 'class="dot"' not in body(client.get("/?trip=1").text).split("</header>")[0]


def test_a_file_is_found_by_its_name(client):
    from app import db
    sign_in(client)
    client.get("/")
    con = db.connect(os.environ["HMTRIP_DB"])
    con.execute("INSERT INTO documents(trip_id, sha256, filename, byte_size, stored_path) "
                "VALUES(1,'s','scan-0412.jpg',4,'x')")
    con.commit()
    page = body(client.get("/search?trip=1&q=0412").text)
    assert "<h2>Files</h2>" in page and "scan-0412.jpg" in page


def test_search_finds_bookings_files_and_notes_in_groups(client):
    sign_in(client)
    client.get("/")
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "Prado museum",
                                       "start_local": "2026-08-14T10:00:00"})
    client.post("/note?trip=1", data={"body": "The museum is closed on Mondays"})
    page = body(client.get("/search?trip=1&q=museum").text)
    assert page.index("<h2>Bookings</h2>") < page.index("<h2>Notes</h2>")
    assert 'href="/?trip=1&amp;view=docs#n1"' in page
    assert 'id="n1"' in body(client.get("/?trip=1&view=docs").text), "and the note is there to land on"


def test_a_second_trip_brings_the_tab_strip_with_counts(client):
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"})
    page = body(client.get("/?trip=1").text)
    assert 'class="tabs"' in page
    assert 'class="lbl">Vienna<' in page
    # The current trip is marked, and marked as current for a screen reader too.
    assert 'href="/?trip=1" class="on" aria-current="page"' in page
    # NO count per tab: the page already prints "9 items" under the title, and
    # the same number twice on one screen is noise that costs strip width.
    assert '<span class="n">' not in page


def test_the_tabs_are_links_so_switching_works_without_js(client):
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"})
    strip = body(client.get("/?trip=1").text).split('class="tabs"')[1].split("</nav>")[0]
    assert strip.count("<a href=\"/?trip=") == 2, "every trip tab is a URL, not a script"
    assert "<button" not in strip


def test_an_archived_trip_leaves_the_strip_but_stays_reachable(client):
    """A tab strip is the working set. Something finished two years ago may not
    compete for width on a phone — but it must stay reachable."""
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"})
    client.post("/trips/new", data={"name": "Lisbon"})
    client.post("/trips/2/archive")
    page = body(client.get("/?trip=1").text)
    strip = page.split('class="tabs"')[1].split("</nav>")[0]
    assert "Vienna" not in strip
    assert "Lisbon" in strip
    assert 'href="/archived"' in page, "from the view options"
    assert '<a class="frow" href="/?trip=2"' in body(client.get("/archived").text)


def test_settings_and_admin_carry_no_tab_strip(client):
    """A tab that navigates away from the page it sits on is not a tab."""
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"})
    assert 'class="tabs"' not in body(client.get("/settings").text)
    assert 'class="tabs"' not in body(client.get("/admin").text)


# --- the header: account menu, trip tools, About (contract 2.2 step 7) ------

def _acct_items(page: str) -> list[str]:
    """The visible words of the account menu's items, in order."""
    import re
    menu = body(page).split('class="hdr-menu acct"')[1].split("</details>")[0]
    return [re.sub(r"<[^>]+>", "", m).strip()
            for m in re.findall(r'<(?:a|button)[^>]*role="menuitem"[^>]*>(.*?)</(?:a|button)>', menu, re.S)]


def test_the_account_menu_is_the_same_rows_in_order_on_every_kind_of_page(client):
    """hmkit design/maui.md P5: Account, Offline mode (hidden until a script can keep a copy), About, App settings (admins), Reload, Sign out and nothing
    else. It is a <details>, so it opens with JavaScript off, and Reload is rendered hidden.
    App settings (7.04.0) is HMC's page for hmtrip, which HMC opens to its admins only."""
    sign_in(client)
    for path in ("/", "/?trip=1", "/settings", "/about", "/deals"):
        page = client.get(path).text
        assert _acct_items(page) == ["Account", "Offline mode", "About", "App settings", "Reload", "Sign out"], path
        assert 'href="/_hmc/registry/hmtrip"' in page, path
        menu = body(page).split('class="hdr-menu acct"')[1].split("</details>")[0]
        assert 'aria-haspopup="menu"' in menu and 'role="menu"' in menu, path
        assert "data-reload hidden" in menu, "Reload needs JavaScript, so it starts hidden"
        assert 'href="/settings"' in menu and 'href="/about"' in menu
        assert 'action="/_hmc/logout"' in menu


def test_a_member_is_not_offered_app_settings(client):
    sign_in(client, "member", "user")
    client.get("/")
    assert _acct_items(client.get("/").text) == ["Account", "Offline mode", "About", "Reload", "Sign out"]


def test_the_account_menu_is_the_last_thing_in_the_header(client):
    sign_in(client)
    row = body(client.get("/?trip=1").text).split('class="toprow"')[1].split("</header>")[0]
    order = [row.index(x) for x in ('class="name"', 'class="pill"', "findbtn", "opts", "tools", "hdr-menu acct")]
    assert order == sorted(order)


def test_the_wrench_is_only_on_a_trips_own_pages(client):
    sign_in(client)
    assert " tools corner" in client.get("/?trip=1").text
    for path in ("/settings", "/about", "/deals"):
        assert "tools corner" not in client.get(path).text, path
    client.post("/trips/1/archive")
    tools = body(client.get("/?trip=1").text).split('<dialog id="thistrip"')[1].split("</dialog>")[0]
    assert 'action="/trips/1/unarchive"' in tools and "Un-archive" in tools


def test_about_is_public_no_store_and_names_the_version(client):
    from app import web
    r = client.get("/about")          # signed out: no menu, still answers
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    assert web.VERSION in r.text and "HMTrip" in r.text
    # licence conditions: ODbL and CC BY data is named where a person sees it
    assert "trainline-eu/stations</a> (ODbL 1.0)" in r.text and "Open-Meteo</a> (CC BY 4.0)" in r.text
    assert 'class="hdr-menu acct"' not in r.text
    # installed-or-browser is only known to the page's script, so that row starts hidden
    assert 'id="about-mode" hidden' in r.text


def test_the_new_menu_strings_exist_in_every_language():
    import json
    from pathlib import Path
    keys = ("account", "accountMenu", "about", "reload", "hmcAccountLink", "tripTools",
            "archiveTrip", "aboutApp", "aboutVersion", "aboutOpenedAs", "aboutInstalled",
            "aboutBrowser", "aboutHelp", "aboutSources")
    for f in sorted((Path(__file__).parent.parent / "app" / "i18n").glob("*.json")):
        strings = json.loads(f.read_text(encoding="utf-8"))["strings"]
        assert all(strings.get(k) for k in keys), f.name


# --- menu, archiving and notes --------------------------------------------

def test_deals_is_in_tools(client):
    sign_in(client)
    assert 'href="/deals"' in client.get("/").text.split("tools corner")[1].split("</details>")[0]


def test_archiving_greys_a_trip_out_and_moves_it_to_archived(client):
    sign_in(client)
    r = client.post("/trips/1/archive", follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/?trip=1").text
    assert "archived" in page.split('id="context"')[1].split("</p>")[0], "the header says so"
    assert '<main class="archived">' in page
    assert "Un-archive" in page, "and offer the way back"

    client.post("/trips/1/unarchive")
    page = client.get("/?trip=1").text
    assert '<main class="archived">' not in page


def test_an_archived_trip_stops_competing_for_new_documents(client):
    """The point of archiving: a document dated inside a finished trip must not
    silently join it."""
    from datetime import date
    from app import db, trips
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Old hotel",
                                       "start_local": "2025-06-10T15:00:00",
                                       "end_local": "2025-06-14T11:00:00"})
    assert trips.match(con, date(2025, 6, 12)).trip_id == 1
    trips.set_archived(con, 1, True)
    assert trips.match(con, date(2025, 6, 12)).unfiled


def test_a_trip_can_be_renamed_and_names_stay_unique(client):
    from app import db, trips
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    assert client.post("/trips/1/rename", data={"name": "June 2025 · Portugal"},
                       follow_redirects=False).status_code == 303
    assert con.execute("SELECT name FROM trips WHERE id=1").fetchone()[0] \
        == "June 2025 · Portugal"
    second = trips.create(con, __import__("datetime").date(2027, 9, 3), "Italy")
    assert not trips.rename(con, second, "June 2025 · Portugal"), \
        "a duplicate name would make the next import ambiguous"


def test_settings_lists_my_trips_with_rename_and_archive(client):
    sign_in(client)
    page = client.get("/settings").text
    assert "My trips" in page
    assert 'action="/trips/1/rename"' in page
    # archive is the trip's tool now (ui.trip_tools), not a row of this page
    assert 'action="/trips/1/archive"' not in body(page)


def test_a_user_cannot_archive_a_trip_they_cannot_see(client):
    from app import accounts, db
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    accounts.for_person(con, "selina", "user")
    hmc.sign_in(client, "selina", "user")
    assert client.post("/trips/1/archive").status_code == 404
    assert client.post("/trips/1/rename", data={"name": "mine now"}).status_code == 404


def test_note_line_breaks_survive_to_the_page(client):
    """A note is typed prose; collapsing its line breaks ran a three-line
    address into one."""
    from app import db
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    con.execute("INSERT INTO notes(trip_id, body) VALUES(1,?)",
                ("Casa Paco\nCalle Puerta Cerrada 11\n21:00, table for 5",))
    con.commit()
    page = client.get("/?trip=1&view=docs").text
    assert "Calle Puerta Cerrada 11\n21:00" in page, "the newline must be preserved"
    assert "white-space:pre-wrap" in page, "and rendered as a line break"


def test_a_stay_is_measured_in_nights_not_hours(client):
    """"(68h 00m)" on an apartment is unreadable, and looks exactly like the
    transfer bug that once put a 68-hour taxi on this timeline."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Apartamento",
                                       "start_local": "2026-08-14T15:00:00",
                                       "end_local": "2026-08-17T11:00:00"})
    page = client.get("/?trip=1").text
    assert "3 nights" in page and "68h" not in page


def test_hidden_inputs_cannot_swallow_a_tap(client):
    """The invisible 1px file input is absolutely positioned, so it paints over
    whatever follows it — on iOS a tap meant for "show map" opened the Photos /
    Take Photo / Choose Files sheet."""
    sign_in(client)
    page = client.get("/").text
    upload = page[page.index('id="up"'):page.index('id="up"') + 260]
    assert "pointer-events:none" in upload
    assert ".more{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}" in page


def test_a_note_can_be_rewritten(client):
    sign_in(client)
    client.post("/note?trip=1", data={"body": "code is 1234"})
    from app import db, notes
    con = db.connect(os.environ["HMTRIP_DB"])
    note_id = notes.for_trip(con, 1)[0]["id"]
    client.post(f"/notes/{note_id}", data={"trip": 1, "body": "code is 4321"})
    page = client.get("/?trip=1&view=docs").text
    assert "code is 4321" in page and "code is 1234" not in page


def test_emptying_a_note_deletes_it(client):
    """That is what an emptied box means."""
    sign_in(client)
    client.post("/note?trip=1", data={"body": "temporary"})
    from app import db, notes
    con = db.connect(os.environ["HMTRIP_DB"])
    note_id = notes.for_trip(con, 1)[0]["id"]
    client.post(f"/notes/{note_id}", data={"trip": 1, "body": "   "})
    assert notes.for_trip(con, 1) == []


def test_a_note_can_be_attached_to_a_record(client):
    """"The door sticks, lift it" belongs on the apartment, not in a pile."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Apt",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db, notes
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post("/note?trip=1", data={"body": "door sticks, lift it", "item": item})
    assert [n["body"] for n in notes.for_item(con, item)] == ["door sticks, lift it"]
    assert notes.for_trip(con, 1) == [], "and not in the trip-wide list"
    assert "door sticks, lift it" in client.get("/?trip=1").text


def test_a_note_on_a_record_is_not_fed_to_an_extractor(client):
    """Otherwise "the door sticks" is filed as a booking."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "Apt",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db, web
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    before = web._jobs.qsize()
    client.post("/note?trip=1", data={"body": "door sticks", "item": item})
    assert web._jobs.qsize() == before


def test_a_note_belonging_to_another_trip_is_not_editable(client):
    from app import db, notes, trips
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    other = trips.create(con, __import__("datetime").date(2027, 5, 1), "Elsewhere")
    note_id = notes.add(con, other, "not yours")
    assert client.post(f"/notes/{note_id}",
                       data={"trip": 1, "body": "x"}).status_code == 404


def test_changing_a_taxi_to_a_tram_renames_the_record(client):
    """A tram called taxi3 is a lie the timeline, the kit and the bot repeat."""
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "transport", "title_field": "T",
                                       "start_local": "2026-08-14T12:00:00"})
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"mode": "taxi"})
    assert con.execute("SELECT ref FROM items WHERE id=?", (item,)).fetchone()[0] == "taxi1"
    client.post(f"/items/{item}/edit", data={"mode": "tram"})
    assert con.execute("SELECT ref FROM items WHERE id=?", (item,)).fetchone()[0] == "tram1"


def test_a_retyped_record_does_not_recycle_its_old_handle(client):
    """"Cancel taxi1" must not become dangerous because a record was retyped."""
    sign_in(client)
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    # Different service numbers: a numbered service is identified by number and
    # day, so two records sharing "T" on one date are deliberately one record.
    for hour, number in ((12, "T1"), (15, "T2")):
        client.post("/items?trip=1", data={"kind": "transport", "title_field": number,
                                           "start_local": f"2026-08-14T{hour}:00:00"})
    ids = [r["id"] for r in con.execute("SELECT id FROM items ORDER BY id")]
    client.post(f"/items/{ids[0]}/edit", data={"mode": "taxi"})
    client.post(f"/items/{ids[0]}/edit", data={"mode": "tram"})
    client.post(f"/items/{ids[1]}/edit", data={"mode": "taxi"})
    refs = [r["ref"] for r in con.execute("SELECT ref FROM items ORDER BY id")]
    assert refs == ["tram1", "taxi2"], refs


def test_the_day_header_says_where_the_day_takes_you(client):
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "transport",
                                       "title_field": "FR1",
                                       "start_local": "2026-08-14T11:45:00"})
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"from_name": "Nuremberg Airport",
                                             "to_name": "Málaga-Costa del Sol Airport"})
    page = client.get("/?trip=1").text
    assert '<span class="route">Nuremberg → Málaga</span>' in page


# --- photos ---------------------------------------------------------------
#
# The gallery is an Immich album seen through hmtrip. These tests never touch
# Immich; they pin the behaviour that is ours — what the proxy will serve, and
# what stays out of the artefacts people carry.

def _fake_immich(monkeypatch, web):
    """A stand-in for the Immich client, wired into the app module under test."""
    from datetime import datetime, timezone
    from app import immich

    class Fake:
        def __init__(self, key, base=""):
            self.key = key

        def whoami(self):
            return "mattias@example.invalid"

        def albums(self):
            return [{"id": "alb1", "name": "Spain 2026", "count": 1}]

        def create_album(self, name):
            return {"id": "alb1", "name": name, "count": 0}

        def album(self, album_id):
            return "Spain 2026", [immich.Asset(
                "a1", "IMAGE", "beach.jpg",
                datetime(2026, 8, 17, 9, 0, tzinfo=timezone.utc),
                36.7, -4.4, 4032, 3024)]

        def add_to_album(self, album_id, ids):
            return len(ids)

        def upload(self, filename, data, taken_at=None):
            return "a1", False

        def media(self, asset_id, size="thumbnail", byte_range=None):
            return b"JPEGBYTES", "image/jpeg", {"_status": "200"}

    monkeypatch.setattr(immich, "Immich", Fake)


def _link_album(client, monkeypatch):
    from app import photos, web
    _fake_immich(monkeypatch, web)
    con = web._con()
    try:
        user = con.execute("SELECT id FROM users WHERE username='hmadmin'").fetchone()["id"]
        photos.set_key(con, user, "key")
        photos.link(con, 1, user, "alb1", "Spain 2026")
        photos.sync(con, 1)
    finally:
        con.close()


def test_the_proxy_refuses_an_asset_that_is_not_in_the_trips_album(client, monkeypatch):
    """The authorisation rule, from the outside. Without it, one trip id turns
    hmtrip into a read proxy over the whole photo library."""
    sign_in(client)
    _link_album(client, monkeypatch)
    assert client.get("/photo/a1?trip=1").status_code == 200
    assert client.get("/photo/some-other-asset?trip=1").status_code == 404


def test_the_proxy_rejects_a_size_it_does_not_know(client, monkeypatch):
    """`size` is interpolated into a URL on another service, with our key on the
    request. An unchecked value there is a request forgery."""
    sign_in(client)
    _link_album(client, monkeypatch)
    assert client.get("/photo/a1?trip=1&size=../../users/me").status_code == 400
    assert client.get("/photo/a1?trip=1&size=preview").status_code == 200


def test_the_gallery_renders_and_the_trip_page_links_to_it(client, monkeypatch):
    sign_in(client)
    _link_album(client, monkeypatch)
    page = client.get("/photos?trip=1")
    assert page.status_code == 200
    assert "/photo/a1?trip=1" in page.text, "thumbnails come through the proxy"
    assert "17" in page.text, "grouped under the day it was taken"
    assert "/photos?trip=1" in client.get("/?trip=1").text


def test_photos_reach_the_offline_copy_and_no_file_of_theirs_is_required(client, monkeypatch):
    """An album is unbounded and the phone's storage is not: the photo's item is carried, its
    files fall into a class the person budgets, and the browser leaves them to the network."""
    from app import photocopy, web
    sign_in(client)
    _link_album(client, monkeypatch)
    con = web._con()
    try:
        photocopy.fill(con)
    finally:
        con.close()
    sync = client.get("/api/hm/sync").json()
    files = [r for c in sync["changes"] if "/photo/" in c["uri"] for r in c["resources"]]
    assert files and all(r["optional"] and r["class"] for r in files)
    assert "if (!r['class']) want[r.path] = r;" in client.get("/static/carry.js").text


def test_photos_are_not_in_the_pdf_kit(client, monkeypatch, tmp_path):
    """Photos are memories, not documents you need at a border — and a hundred
    of them would push the kit past what a phone will open."""
    import sqlite3
    from app import web
    from app.export import kit
    sign_in(client)
    _link_album(client, monkeypatch)
    con = web._con()
    try:
        out = kit.build(con, 1, tmp_path / "kit.pdf")
    finally:
        con.close()
    from pypdf import PdfReader
    text = "\n".join(p.extract_text() for p in PdfReader(str(out)).pages)
    assert "beach.jpg" not in text


def test_a_local_gallery_is_created_and_uploaded_to_from_the_ui(client, tmp_path,
                                                                monkeypatch):
    """The path a person actually takes: open Photos, choose hmtrip's own
    storage, tap "Add photos", pick a file. No Immich anywhere in it."""
    from app import photos
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    sign_in(client)

    setup = client.get("/photos?trip=1")
    assert "Keep photos in HMTrip" in setup.text
    assert client.post("/photos/local?trip=1",
                       follow_redirects=False).status_code == 303

    page = client.get("/photos?trip=1")
    # The upload control is a label bound to a file input, so the button is a
    # button and the input stays invisible. Both halves must be on the page.
    assert 'for="photoup"' in page.text and 'id="photoup"' in page.text
    assert 'name="files"' in page.text and 'accept="image/*' in page.text

    png = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
           + bytes.fromhex("0000000100000001080200000090774053")
           + b"\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01"
           + bytes.fromhex("0d0a2db4") + b"\x00\x00\x00\x00IEND\xaeB`\x82")
    r = client.post("/photos/upload?trip=1", files={"files": ("beach.png", png,
                                                             "image/png")},
                    follow_redirects=False)
    assert r.status_code == 303
    grid = client.get("/photos?trip=1")
    assert "/photo/" in grid.text, "the uploaded photo is in the grid"


def test_a_local_photo_serves_and_deletes_through_the_web(client, tmp_path,
                                                          monkeypatch):
    from app import photos, web
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    sign_in(client)
    client.post("/photos/local?trip=1")
    con = web._con()
    try:
        asset, _ = photos.add_upload(con, 1, "note.txt", b"not really a photo")
    finally:
        con.close()
    assert client.get(f"/photo/{asset}?trip=1").status_code == 200
    assert client.get(f"/photo/{asset}?trip=1&size=original").status_code == 200
    assert client.post(f"/photos/{asset}/delete", data={"trip": 1},
                       follow_redirects=False).status_code == 303
    assert client.get(f"/photo/{asset}?trip=1").status_code == 404


def test_archiving_asks_before_it_happens(client):
    """Not destructive, but it changes where the next imported document lands —
    a mis-tap on a phone should not do that silently."""
    sign_in(client)
    page = client.get("/?trip=1")
    assert 'data-open="thistrip"' in page.text
    # The question and the real form are one dialog, so the no-JS path still
    # asks and still works.
    dialog = page.text.split('<dialog id="thistrip"')[1].split("</dialog>")[0]
    assert 'action="/trips/1/archive"' in dialog and "Close" in dialog
    client.post("/trips/1/archive")
    back = client.get("/?trip=1")
    assert 'action="/trips/1/archive"' not in back.text
    assert 'action="/trips/1/unarchive"' in back.text


def test_photos_are_reachable_from_the_end_of_the_days(client):
    """The strip is the way in, so it renders on a trip that has bookings and no photograph yet: that is
    exactly the one that needs the link."""
    sign_in(client)
    client.get("/")
    client.post("/items?trip=1", data={"kind": "activity", "title_field": "Prado", "start_local": "2026-08-14T10:00"})
    page = body(client.get("/").text)
    assert "/photos?trip=" not in page.split("</header>")[0]
    assert page.index("Prado") < page.index("/photos?trip=")


def test_the_uploader_can_ask_what_is_already_there(client, tmp_path, monkeypatch):
    """A second attempt after a failed batch — which is what happens on a phone
    — should cost one hash per file, not the bytes all over again."""
    import hashlib
    from app import photos, web
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    sign_in(client)
    client.post("/photos/local?trip=1")
    data = b"pretend this is a photograph"
    digest = hashlib.sha256(data).hexdigest()[:32]
    con = web._con()
    try:
        photos.add_upload(con, 1, "beach.jpg", data)
    finally:
        con.close()
    r = client.post("/photos/known?trip=1",
                    json={"files": [{"sha256": digest}, {"sha256": "0" * 32}]})
    assert r.status_code == 200
    assert r.json() == {"known": [0]}, "by index, and only the one it has"


def test_an_immich_duplicate_joins_the_album_instead_of_being_skipped(client,
                                                                     monkeypatch):
    """`bulk-upload-check` answers for the whole Immich account, not for this
    album. Treating that as "skip" would mean a photo the account already has
    never joins the trip — so it is added by id, costing no upload."""
    from app import immich
    sign_in(client)
    _link_album(client, monkeypatch)
    joined = []

    def bulk_check(self, checksums):
        return {checksums[0]: "existing-asset"} if checksums else {}

    def add_to_album(self, album_id, ids):
        joined.extend(ids)
        return len(ids)

    monkeypatch.setattr(immich.Immich, "bulk_check", bulk_check, raising=False)
    monkeypatch.setattr(immich.Immich, "add_to_album", add_to_album, raising=False)
    r = client.post("/photos/known?trip=1",
                    json={"files": [{"sha1": "b" * 40, "sha256": "a" * 32}]})
    assert r.json() == {"known": [0]}
    assert joined == ["existing-asset"], "the album gets it without the bytes"


def test_every_page_offers_a_way_back(client, tmp_path, monkeypatch):
    """Not through the menu, and not history.back() — a real link, so it works
    with JavaScript off and from a shared URL with no history behind it."""
    from app import photos, web
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    sign_in(client)
    client.post("/photos/local?trip=1")
    con = web._con()
    try:
        asset, _ = photos.add_upload(con, 1, "beach.jpg", b"bytes")
    finally:
        con.close()
    for path, expected in (("/photos?trip=1", 'href="/?trip=1#photos"'),
                           (f"/photos/{asset}?trip=1", 'href="/photos?trip=1"'),
                           ("/settings", 'href="/"')):
        page = client.get(path)
        bar = page.text.split('class="toprow"')[1].split("</header>")[0]
        assert 'class="b back"' in bar and expected in bar, path


def test_the_ping_endpoint_is_tiny_and_capped(client):
    """It measures the link from the page. Unauthenticated because a bad
    connection on the login screen is worth knowing about too — and content
    free, so it says nothing about anybody's trip."""
    r = client.get("/ping")
    assert r.status_code == 200 and r.content == b""
    assert "no-store" in r.headers.get("cache-control", "")
    sized = client.get("/ping?bytes=4096")
    assert len(sized.content) == 4096
    # The cap is what makes an unauthenticated size parameter safe to expose.
    assert len(client.get("/ping?bytes=99999999").content) == 64 * 1024
    assert len(client.get("/ping?bytes=-5").content) == 0


# --- the pass viewer ------------------------------------------------------

def _pkpass(tmp_path, name="boarding.pkpass", passenger="MATTIAS NOVAKOVYANTS"):
    import json as _json
    import zipfile as _zip
    p = tmp_path / name
    with _zip.ZipFile(p, "w") as z:
        z.writestr("pass.json", _json.dumps({
            "organizationName": "Ryanair",
            "barcodes": [{"format": "PKBarcodeFormatAztec",
                          "message": "M1NOVAKOVYANTS/MATTIAS E8UOMEV NUEAGP",
                          "messageEncoding": "UTF-8"}],
            "boardingPass": {"transitType": "PKTransitTypeAir",
                             "auxiliaryFields": [
                                 {"key": "passenger", "label": "passenger",
                                  "value": passenger},
                                 {"key": "seat", "label": "seat", "value": "27B"}]},
        }))
        z.writestr("en.lproj/pass.strings", '"passenger" = "Passenger";\n'
                                            '"seat" = "Seat";\n')
    return p


def _attach(client, tmp_path, path):
    from app import web
    con = web._con()
    try:
        con.execute("INSERT INTO documents(trip_id, filename, sha256, byte_size, "
                    "stored_path, kind) VALUES(1, ?, ?, ?, ?, 'wallet')",
                    (path.name, path.name, path.stat().st_size, str(path)))
        con.commit()
        return con.execute("SELECT id FROM documents ORDER BY id DESC").fetchone()["id"]
    finally:
        con.close()


def test_a_pass_is_named_by_what_it_is_for(client, tmp_path):
    """Nineteen cards titled "Flight — Ryanair" are nineteen cards you have to
    open to tell apart. The route comes from the RECORD, so six passes for one
    journey agree with each other and with the timeline."""
    sign_in(client)
    doc = _attach(client, tmp_path, _pkpass(tmp_path))
    from app import web
    con = web._con()
    try:
        con.execute("INSERT INTO items(id, trip_id, kind, ref) "
                    "VALUES(9, 1, 'transport', 'train1')")
        # `value` is JSON in this table, not text — a plain string here reads
        # back as a decode error two layers away in reconcile.
        import json as _json
        for field, value in (("from_name", "Málaga-María Zambrano"),
                             ("to_name", "Madrid-Puerta de Atocha")):
            con.execute("INSERT INTO item_fields(item_id, field, value, path) "
                        "VALUES(9, ?, ?, 'human')", (field, _json.dumps(value)))
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(9, ?)",
                    (doc,))
        con.commit()
    finally:
        con.close()
    page = client.get("/passes?trip=1")
    assert "Málaga → Madrid" in page.text
    # The route is in the title, so the four field slots go to what the title
    # cannot say.
    card = page.text.split('class="pass"')[1]
    assert "Seat" in card and "27B" in card


def test_a_pass_is_shown_with_its_barcode_drawn(client, tmp_path):
    """The symbol is the point: redrawn from the pass's own payload as vector
    squares, so it stays sharp on a phone held under a scanner."""
    sign_in(client)
    _attach(client, tmp_path, _pkpass(tmp_path))
    page = client.get("/passes?trip=1")
    assert page.status_code == 200
    # The kind is a glyph, not a word: "Flight" spent a third of a phone's
    # width saying what the icon shows at a glance.
    assert "Ryanair" in page.text and "Flight —" not in page.text
    assert ICONS["flight"][:40] in page.text
    assert "MATTIAS NOVAKOVYANTS" in page.text
    assert "<svg" in page.text and "crispEdges" in page.text
    assert page.text.count("<rect") > 50, "the matrix is drawn as modules"


def test_every_pass_offers_the_original_to_wallet(client, tmp_path):
    """hmtrip does not try to be Wallet: the button hands the untouched
    .pkpass back to iOS, which is what makes Add to Apple Wallet appear."""
    sign_in(client)
    doc_id = _attach(client, tmp_path, _pkpass(tmp_path))
    page = client.get("/passes?trip=1")
    assert f'href="/files/{doc_id}"' in page.text
    served = client.get(f"/files/{doc_id}")
    assert served.headers["content-type"] == "application/vnd.apple.pkpass"


def test_a_pass_is_part_of_the_offline_copy(client, tmp_path):
    """A gate is exactly where the signal goes. The carried copy (2.27.0)
    keeps the .pkpass itself, which opens in Wallet with no network."""
    sign_in(client)
    doc_id = _attach(client, tmp_path, _pkpass(tmp_path))
    changes = client.get("/api/hm/sync").json()["changes"]
    res = next(c for c in changes if c["uri"] == f"hm://hmtrip/document/{doc_id}")["resources"]
    assert [r["path"] for r in res if not r["optional"]][:1] == [f"files/{doc_id}"]


def test_a_trip_with_no_passes_does_not_advertise_them(client):
    sign_in(client)
    assert "/passes?trip=1" not in client.get("/?trip=1").text


def test_the_card_leads_with_what_is_asked_at_a_gate(client, tmp_path):
    """Seat before route: the card already says where the flight goes, and the
    question in a queue is where to sit."""
    sign_in(client)
    _attach(client, tmp_path, _pkpass(tmp_path))
    page = client.get("/passes?trip=1")
    seat = page.text.index("Seat")
    passenger = page.text.index("MATTIAS NOVAKOVYANTS")
    assert passenger < seat, "the traveller is above the fields"
    assert "27B" in page.text


# --- live departures ------------------------------------------------------

def test_a_live_platform_is_shown_on_the_record(client, monkeypatch):
    """Above the fold, because a platform is what somebody needs while walking
    into a station."""
    from datetime import datetime, timedelta
    from app import live as live_mod, web
    sign_in(client)
    client.post("/items?trip=1", data={"kind": "transport", "title_field": "ICE 622",
                                       "start_local": (datetime.now() + timedelta(
                                           hours=2)).strftime("%Y-%m-%dT%H:%M:%S")})
    info = live_mod.Live(track="4", scheduled=datetime.now(),
                         actual=datetime.now() + timedelta(minutes=6),
                         cancelled=False, source="DB Fernverkehr AG")
    monkeypatch.setattr(live_mod, "for_entries",
                        lambda factory, entries, **k: {e.item_id: info
                                                       for e in entries})
    page = client.get("/?trip=1")
    assert "Platform 4" in page.text and "6 min late" in page.text
    assert "DB Fernverkehr AG" in page.text


def test_nothing_live_shows_nothing(client, monkeypatch):
    """Spain publishes the timetable and not the board. No spinner, no
    "unknown", no yesterday's platform."""
    from app import live as live_mod
    sign_in(client)
    monkeypatch.setattr(live_mod, "for_entries", lambda *a, **k: {})
    page = client.get("/?trip=1")
    assert "Platform" not in page.text and "class=\"live" not in page.text


def test_a_second_trip_can_be_started(client):
    """There was no way to. A trip appeared by itself the first time an admin
    opened the app with none, and after that the only trips that could exist
    were the ones already there — so a household with one trip could not begin
    the next."""
    sign_in(client)
    before = client.get("/settings").text
    assert "Start a trip" in before, "the control exists where trips are managed"
    r = client.post("/trips/new", data={"name": "December 2026 Vienna"},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/settings")
    assert "December 2026 Vienna" in page.text
    # And the person who made it can see it: a trip nobody is on is invisible
    # to everybody, including whoever just created it.
    assert "December 2026 Vienna" in client.get("/").text


def test_an_unnamed_trip_is_named_after_the_month(client):
    sign_in(client)
    client.post("/trips/new", data={"name": "  "})
    from datetime import date
    assert date.today().strftime("%B %Y") in client.get("/settings").text


def test_documents_upload_one_request_per_file_with_a_stated_limit(client):
    """The document button was the older of the two on the page and the worse
    one: whole selection in a single post, no progress, no "already here", and
    the size limit discovered at the end."""
    sign_in(client)
    page = client.get("/?trip=1").text
    assert 'id="upform"' in page and 'data-known="/documents/known"' in page
    assert 'id="up-panel"' in page, "the per-file panel is on the page"
    # The "Up to 90 MB per file" line was removed on the operator's request.
    # The LIMIT is not: it is still enforced server-side, which is the half that
    # matters, and this asserts the two have not been confused for each other.
    assert "MB per file" not in page, "the size line was removed from the page"
    from app import web
    assert web.MAX_UPLOAD_BYTES == 90 * 1024 * 1024, "…but the limit still applies"

    r = client.post("/upload?trip=1", headers={"Accept": "application/json"},
                    files={"files": ("ticket.pdf", b"%PDF-1.4 fake", "application/pdf")})
    assert r.status_code == 200 and r.json()["added"] == 1


def test_a_document_already_here_is_answered_before_the_bytes(client, tmp_path):
    """Content-addressed, so it is one index lookup — and it means re-dropping
    the same folder says so instead of sending it all again."""
    import hashlib
    from app import web
    sign_in(client)
    data = b"%PDF-1.4 already filed"
    digest = hashlib.sha256(data).hexdigest()
    con = web._con()
    try:
        con.execute("INSERT INTO documents(trip_id, filename, sha256, byte_size, "
                    "stored_path, kind) VALUES(1,'t.pdf',?,?, '/tmp/t.pdf','booking')",
                    (digest, len(data)))
        con.commit()
    finally:
        con.close()
    r = client.post("/documents/known?trip=1",
                    json={"files": [{"sha256": digest}, {"sha256": "0" * 64}]})
    assert r.json() == {"known": [0]}


def test_the_app_is_called_HMTrip(client):
    """The name the family says out loud, and what sits under the icon."""
    import json as _json
    sign_in(client)
    man = _json.loads(client.get("/manifest.webmanifest").text)
    assert man["name"] == "HMTrip" and man["short_name"] == "HMTrip"
    assert "no-cache" in client.get("/manifest.webmanifest").headers["cache-control"]


# --- the buttons on unrecognised files, exercised as a person would ---------
#
# These shipped once as markup with no endpoints behind them: the forms were on
# the page, `{"detail":"Not Found"}` came back, and the whole suite stayed green
# because nothing POSTed to them. Rendering a control is not evidence that it
# works.

def _loose_file(client, tmp_path, name="act2_a.pdf", body=b"%PDF-1.4 unreadable"):
    from app import web
    path = tmp_path / name
    path.write_bytes(body)
    con = web._con()
    try:
        con.execute("INSERT INTO documents(trip_id, filename, sha256, byte_size, "
                    "stored_path, kind) VALUES(1,?,?,?,?,'booking')",
                    (name, name, len(body), str(path)))
        con.commit()
        return con.execute("SELECT id FROM documents ORDER BY id DESC").fetchone()["id"]
    finally:
        con.close()


def test_an_unrecognised_file_can_be_read_again(client, tmp_path, monkeypatch):
    from pathlib import Path as _P
    from app import web
    sign_in(client)
    doc = _loose_file(client, tmp_path)
    page = client.get("/?trip=1&view=docs")
    assert f'action="/files/{doc}/reprocess"' in page.text

    # The worker is held back so the assertions describe what the ROUTE did.
    # Letting it run also makes the row id come back: SQLite reuses the highest
    # rowid once the row holding it is deleted, so the re-ingested document
    # lands on the same id and "still there" and "done and redone" look alike.
    queued = []
    monkeypatch.setattr(web._jobs, "put", lambda job: queued.append(job))

    r = client.post(f"/files/{doc}/reprocess", data={"trip": 1},
                    follow_redirects=False)
    assert r.status_code == 303, r.text

    con = web._con()
    try:
        assert con.execute("SELECT count(*) c FROM documents WHERE id=?",
                           (doc,)).fetchone()["c"] == 0, "the old reading is gone"
    finally:
        con.close()
    assert len(queued) == 1 and queued[0][0] == "file"
    # Queued under its own name, because the extractors read the filename and
    # the stored copy is named by digest.
    assert _P(queued[0][2][0]).name == "act2_a.pdf"
    assert _P(queued[0][2][0]).exists(), "and the bytes are there to read"


def test_an_unrecognised_file_can_be_deleted(client, tmp_path):
    from pathlib import Path as _P
    sign_in(client)
    doc = _loose_file(client, tmp_path, name="act2_b.pdf")
    stored = client.get("/?trip=1&view=docs")
    assert f'action="/files/{doc}/delete"' in stored.text
    r = client.post(f"/files/{doc}/delete", data={"trip": 1}, follow_redirects=False)
    assert r.status_code == 303
    assert not (tmp_path / "act2_b.pdf").exists(), "the original goes with the row"


def test_a_file_that_backs_a_record_is_refused_by_both(client, tmp_path):
    """Re-reading would mean deleting an itinerary first; deleting would leave
    a booking citing a document that is not there."""
    from app import web
    sign_in(client)
    doc = _loose_file(client, tmp_path, name="ticket.pdf")
    con = web._con()
    try:
        con.execute("INSERT INTO items(id, trip_id, kind, ref) "
                    "VALUES(77, 1, 'activity', 'act2')")
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(77, ?)",
                    (doc,))
        con.commit()
    finally:
        con.close()
    for verb in ("reprocess", "delete"):
        r = client.post(f"/files/{doc}/{verb}", data={"trip": 1},
                        follow_redirects=False)
        assert r.status_code == 303 and "msg=" in r.headers["location"], verb
    con = web._con()
    try:
        assert con.execute("SELECT count(*) c FROM documents WHERE id=?",
                           (doc,)).fetchone()["c"] == 1, "still there"
    finally:
        con.close()


def test_every_form_on_the_trip_page_has_an_endpoint(client, tmp_path):
    """The check that would have caught it: every action a rendered form points
    at must resolve to a route."""
    import re
    from app import web
    sign_in(client)
    _loose_file(client, tmp_path, name="act2_c.pdf")
    page = client.get("/?trip=1").text
    actions = {a.split("?")[0] for a in re.findall(r'action="([^"]+)"', page)}
    routes = [r for r in web.fastapi_app.routes if hasattr(r, "path_regex")]
    for action in actions - {"/_hmc/logout"}:       # sign-out is HMC's route, not ours
        assert any(r.path_regex.match(action) for r in routes), action


def test_the_file_actions_do_not_confirm_they_exist_to_a_stranger(client):
    """A required form field makes FastAPI answer 422 before authentication —
    which tells an anonymous caller the route is real. Auth first."""
    for verb in ("reprocess", "delete"):
        r = client.post(f"/files/1/{verb}", follow_redirects=False)
        assert r.status_code == 401 and "/_hmc/login" in r.text, verb


def test_a_note_is_saved_by_a_button_not_by_hope(client):
    """There is no autosave and there never was — the save control was a text
    link beside "delete", which is how a typed note leaves with the page."""
    sign_in(client)
    page = client.get("/?trip=1&view=docs").text
    assert 'class="ghost save"' in page, "a real button, not a link"
    assert 'class="unsaved"' in page, "and it says when something is unsaved"


def test_every_note_box_has_a_stretch_corner(client):
    """iOS Safari draws no resize handle at all, so a note could be made bigger
    on a desktop and not on the phone it was written on."""
    sign_in(client)
    page = client.get("/?trip=1").text
    # Counted against NOTE boxes, not against every textarea on the page: the
    # +🤖 form has one too, and a grip on it would promise a resize that the
    # dialog cannot give.
    assert page.count('class="grip"') == page.count('<span class="grow"><textarea'), \
        "one grip per note box"
    assert "resize:none" in page, "the native handle is off, ours is the one"


# --- archiving moves you on -------------------------------------------------
#
# "When archived UI shall switch to the next active or (in case no more active
# available) empty itself and present a starting screen with a button to create
# a trip."

def _start_trip(client, name):
    r = client.post("/trips/new", data={"name": name}, follow_redirects=False)
    return int(r.headers["location"].split("trip=")[1].split("&")[0])


def test_archiving_lands_on_the_next_active_trip(client):
    """Archiving is the last thing you do to a trip, so staying on it parked
    the app on the one trip nothing more will happen to."""
    sign_in(client)
    first = _start_trip(client, "Spain")
    second = _start_trip(client, "Vienna")
    r = client.post(f"/trips/{second}/archive", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith(f"/?trip={first}")
    assert "archived" in r.headers["location"]


def test_un_archiving_stays_on_the_trip_it_brought_back(client):
    sign_in(client)
    trip = _start_trip(client, "Spain")
    client.post(f"/trips/{trip}/archive", follow_redirects=False)
    r = client.post(f"/trips/{trip}/unarchive", follow_redirects=False)
    assert r.headers["location"].startswith(f"/?trip={trip}")


def test_archiving_the_last_one_empties_the_app(client):
    """No active trip is a SCREEN, not a fallback to the most recent archived
    one — which is what the app did, greyed out, as if that were still where
    you lived."""
    from app import web
    sign_in(client)
    trip = _start_trip(client, "Spain")
    # every other trip archived too, so nothing active is left
    for row in web._con().execute("SELECT id FROM trips WHERE id!=?", (trip,)):
        client.post(f"/trips/{row['id']}/archive", follow_redirects=False)
    r = client.post(f"/trips/{trip}/archive", follow_redirects=False)
    assert r.headers["location"].startswith("/?msg="), r.headers["location"]
    landed = body(client.get(r.headers["location"]).text)
    assert "archived" in landed, "the flash is the confirmation the old page was"
    page = body(client.get("/").text)
    assert "No trip on the go" in page
    assert 'data-open="newtrip"' in page, "and a button to start one"
    assert 'class="item ' not in page, "no records from a trip you archived"


def test_the_start_screen_says_the_archived_ones_are_not_lost(client):
    """"You have nothing" is wrong and alarming when in fact you have four
    finished trips. The way to them is here."""
    from app import web
    sign_in(client)
    trip = _start_trip(client, "Spain")
    for row in web._con().execute("SELECT id FROM trips").fetchall():
        client.post(f"/trips/{row['id']}/archive", follow_redirects=False)
    page = body(client.get("/").text)
    assert "archived" in page.lower()
    assert 'href="/archived"' in page.split("<main")[1]
    assert "Spain" in client.get("/archived").text


def test_an_archived_trip_asked_for_by_name_still_opens(client):
    """You go there to read it, or to bring it back. The start screen is only
    about where you land when you have not said."""
    sign_in(client)
    trip = _start_trip(client, "Spain")
    client.post(f"/trips/{trip}/archive", follow_redirects=False)
    page = client.get(f"/?trip={trip}").text
    assert "No trip on the go" not in body(page)
    assert "/unarchive" in page


def test_opening_the_app_does_not_invent_a_trip(client):
    """It used to: an admin with no trips had one created for them, silently,
    named after the month, by a GET."""
    from app import web
    hmc.sign_in(client)
    page = body(client.get("/").text)
    assert "No trip on the go" in page
    assert web._con().execute("SELECT count(*) FROM trips").fetchone()[0] == 0
    client.post("/trips/new", data={"name": "Vienna"}, follow_redirects=False)
    assert web._con().execute("SELECT count(*) FROM trips").fetchone()[0] == 1


# --- the row of icons is a grid; a row of buttons is not ------------------

def test_a_dialogs_buttons_are_an_ordinary_row(client):
    """Buttons that carry a word are as wide as the word. A cell grid once pinned them to one square."""
    sign_in(client)
    page = body(client.get("/?trip=1").text)
    assert "bar cells" not in page
    for name in ("newtrip", "ai", "byhand", "thistrip"):
        after = page.split(f'<dialog id="{name}"', 1)[1].split("</dialog>", 1)[0]
        assert 'class="bar">' in after, name


# --- a document in a record ----------------------------------------------

def test_each_file_in_a_record_is_its_own_row(client, tmp_path):
    """"let's mark the file in the record more visible —
    either open button near to each file and each file is a new line, or each
    file is in a box frame." Both: a bordered row per file, with the mark that
    says it opens at the end of it.
    """
    from app import db
    from app.extract import reconcile
    from app.model import ExtractedItem
    sign_in(client)
    con = db.connect(os.environ["HMTRIP_DB"])
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "flight", "number": "FR5095",
        "start_local": "2026-08-24T18:20:00",
        "from_name": "Valencia", "to_name": "Nuremberg"}, 1.0).clean(),
        "human", None)])
    item = con.execute("SELECT id FROM items WHERE trip_id=1").fetchone()["id"]
    for n, name in enumerate(("flight2_mattias.pkpass", "flight2_booking.pdf")):
        doc_id = con.execute(
            "INSERT INTO documents(trip_id, sha256, filename, media_type, "
            "byte_size, stored_path) VALUES(?,?,?,?,?,?) RETURNING id",
            (1, f"sha{n}", name, "application/octet-stream", 4,
             str(tmp_path / name))).fetchone()[0]
        con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                    (item, doc_id))
    con.commit()

    page = body(client.get("/?trip=1").text)
    files = page.split('<div class="files">', 1)[1].split("</div>", 1)[0]
    assert files.count('class="file"') == 2, "one row per file"
    assert files.count('class="chev"') == 2, "each says that it opens"
    assert "flight2_mattias.pkpass" in files and "flight2_booking.pdf" in files
    # A .pkpass is handed to iOS and a PDF opens in the viewer: different
    # outcomes, so different glyphs.
    assert ICONS["wallet"] in files and ICONS["pdf"] in files


def test_a_sub_page_has_no_tab_strip(client, tmp_path):
    """opening a document showed "two menu bars, one
    listing trip name and Menu, the other only trip name."

    The Back link in the top bar already carries the trip's name on every
    sub-page, so the strip repeated it one line lower — and a tab there does not
    switch what the page is about, it abandons the document you opened. Same
    argument that has always kept tabs off /settings and /admin, and it is
    decided once, in `bars.bars()`, from `back`.
    """
    from app import db
    from app.extract import reconcile
    from app.model import ExtractedItem
    sign_in(client)
    client.post("/trips/new", data={"name": "Vienna"}, follow_redirects=False)
    con = db.connect(os.environ["HMTRIP_DB"])
    reconcile.store(con, 1, None, [(ExtractedItem("transport", {
        "mode": "flight", "number": "FR1", "start_local": "2026-08-24T18:20:00",
        "from_name": "Valencia", "to_name": "Nuremberg"}, 1.0).clean(),
        "human", None)])
    item = con.execute("SELECT id FROM items WHERE trip_id=1").fetchone()["id"]
    doc = con.execute(
        "INSERT INTO documents(trip_id, sha256, filename, media_type, byte_size, "
        "stored_path) VALUES(1,'s','b.pdf','application/pdf',4,?) RETURNING id",
        (str(tmp_path / "b.pdf"),)).fetchone()[0]
    con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                (item, doc))
    con.commit()

    # Two trips, so the strip is drawn at all — below two it never is.
    assert 'class="tabs"' in body(client.get("/?trip=1").text), \
        "the trip page itself keeps its tabs"
    for path in (f"/files/{doc}/view", "/photos?trip=1", "/passes?trip=1",
                 f"/items/{item}/edit"):
        page = body(client.get(path).text)
        assert 'class="tabs"' not in page, path
        assert 'class="b back"' in page, f"{path} lost its way back"


def test_a_trip_can_be_deleted_with_its_files_and_photos(client, tmp_path, monkeypatch):
    """hmtrip#100: there was no way to delete a trip, governed or standalone.
    The rows cascade from `trips`; the original, its rendered pages and the
    local photo folder have to be removed by hand, and the trip id must not
    come back for the next trip (it is `hm://hmtrip/trip/<id>`)."""
    from app import photos, web
    monkeypatch.setattr(photos, "PHOTOS_DIR", tmp_path / "photos")
    sign_in(client)
    doc = _loose_file(client, tmp_path, name="gone.pdf")
    cache = tmp_path / ".cache"
    cache.mkdir()
    (cache / f"doc{doc}-p1-v1.jpg").write_bytes(b"page")
    client.post("/photos/local?trip=1")
    con = web._con()
    try:
        photos.add_upload(con, 1, "beach.txt", b"not really a photo")
    finally:
        con.close()
    assert (tmp_path / "photos" / "1").is_dir()

    settings = client.get("/settings")
    assert 'href="/trips/1/delete"' in settings.text
    ask = client.get("/trips/1/delete")
    assert ask.status_code == 200
    assert 'action="/trips/1/delete"' in ask.text and "1 file(s)" in ask.text

    r = client.post("/trips/1/delete", follow_redirects=False)
    assert r.status_code == 303
    con = web._con()
    try:
        for table in ("trips", "documents", "album_assets", "trip_users"):
            assert con.execute(f"SELECT count(*) FROM {table} WHERE "
                               f"{'id' if table == 'trips' else 'trip_id'}=1").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM feed_events WHERE type='removed' AND uri=?",
                           (f"hm://hmtrip/document/{doc}",)).fetchone()[0] == 1
    finally:
        con.close()
    assert not (tmp_path / "gone.pdf").exists()
    assert not (cache / f"doc{doc}-p1-v1.jpg").exists()
    assert not (tmp_path / "photos" / "1").exists()

    r = client.post("/trips/new", data={"name": "Next"}, follow_redirects=False)
    assert "trip=1&" not in r.headers["location"], "a deleted trip's id came back"


def test_a_trip_you_are_not_on_cannot_be_deleted(client):
    sign_in(client)
    assert client.post("/trips/999/delete", follow_redirects=False).status_code == 404
    assert client.get("/trips/999/delete").status_code == 404


def test_temporary_files_go_to_disk_not_tmpfs(client, tmp_path, monkeypatch):
    """hmkit guardrails.md: Starlette spools an upload into tempfile's directory, which in
    the pod is a memory-backed /tmp charged to the limit."""
    import tempfile
    from app import portability, web
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    (web.STORAGE / ".tmp").mkdir(parents=True, exist_ok=True)
    old = web.STORAGE / ".tmp" / "left-by-a-kill"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    live = web.STORAGE / ".tmp" / "upload-in-flight"
    live.write_bytes(b"x")
    d = web._temp_on_disk()
    assert tempfile.gettempdir() == d == str(web.STORAGE / ".tmp")
    assert not old.exists(), "a leftover from a killed process goes"
    assert live.exists(), "another process importing web must not delete a live upload"
    (web.STORAGE / ".tmp" / "spooling").write_bytes(b"x")
    monkeypatch.setattr(portability, "storage_dir", lambda: str(web.STORAGE))
    assert not any(".tmp" in arc for _, arc in portability.media_files())


def test_the_map_zooms_and_its_script_is_a_shell_asset(client):
    """Pinch/drag/Ctrl+wheel on the trip map (static/mapzoom.js). The page names the
    buttons (the script has no translator), loads the script, and the worker caches
    it, so the carried copy's map zooms with no signal."""
    sign_in(client)
    with_places(client)
    page = client.get("/?trip=1&view=map").text
    assert "data-fit" in page and 'data-zoom-in="Zoom in"' in page
    assert 'src="/static/mapzoom.js"' in page
    js = client.get("/static/mapzoom.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert "ctrlKey || e.metaKey" in js.text, "a plain wheel must stay the page's"
    assert "/static/mapzoom.js" in client.get("/sw.js").text


def test_a_map_tile_is_served_from_the_cache_and_only_inside_the_grid(client, monkeypatch, tmp_path):
    from app.export import mapview
    sign_in(client)
    monkeypatch.setenv("HMTRIP_TILES", "0")      # nothing is fetched here
    monkeypatch.setattr(mapview, "CACHE", tmp_path / "tiles")
    kept = tmp_path / "tiles" / "3" / "4" / "2.png"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"\x89PNG tile")
    got = client.get("/tile/3/4/2")
    assert got.status_code == 200 and got.content == b"\x89PNG tile" and got.headers["content-type"] == "image/png"
    for off in ("3/4/3", "3/8/0", "3/0/-1", "20/0/0", "-1/0/0"):
        assert client.get(f"/tile/{off}").status_code == 404, off
