"""The carried copy in the web app (docs/architecture.md, "The carried copy and the outbox", hmkit
blocks/sync.md): who a copy belongs to, what the script promises, and where the
page shows its state. The browser half is tools/verify_carry.py."""
from __future__ import annotations

from tests.test_pwa import client  # noqa: F401  (fixture)
from tests import hmc


def _in(client):
    hmc.sign_in(client)


def test_who_needs_a_session_and_is_never_cached(client):
    r = client.get("/carry/who")
    assert r.status_code == 401
    assert r.headers["cache-control"] == "no-store"


def test_who_names_the_account_the_copy_is_kept_under(client):
    _in(client)
    r = client.get("/carry/who")
    assert r.status_code == 200
    body = r.json()
    assert body["account"].isdigit() and body["language"] in ("en", "ru")
    assert r.headers["cache-control"] == "no-store"


def test_every_page_loads_the_script(client):
    _in(client)
    client.post("/trips/new", follow_redirects=False)
    for path in ("/", "/offline"):
        assert 'src="/static/carry.js"' in client.get(path).text, path


def test_the_trip_page_shows_state_not_a_button(client):
    """The "Offline copy" button asked for something that now happens by
    itself; what is left is to say what is true. Hidden until the script fills
    it, so with JavaScript off it claims nothing."""
    _in(client)
    client.post("/trips/new", follow_redirects=False)
    page = client.get("/").text
    assert 'id="save-offline"' not in page
    dialog = page.split('<dialog id="offlinemode"')[1].split("</dialog>")[0]
    assert '<p id="carry-status" class="carry-status" role="status" hidden' in dialog
    assert 'id="carry-keep"' in dialog and "checked" not in dialog, "off until a person turns it on"


def test_the_view_never_parses_an_item_as_markup(client):
    js = client.get("/static/carry.js").text
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js


# --- step 3c: the outbox ------------------------------------------------------

def test_an_action_body_must_say_json(client):
    """The carried view drives the §13 actions with the session cookie, so a
    cross-site form must not be able to: only a preflighted request can send
    `application/json` (spec §7's CSRF guard)."""
    _in(client)
    r = client.post("/api/hm/trips", content=b'{"name": "Forged"}',
                    headers={"Content-Type": "text/plain"})
    assert r.status_code == 415
    assert client.get("/api/hm/trips").json()["items"] == []
    r = client.post("/api/hm/trips", json={"name": "Lisbon"}, headers={"Idempotency-Key": "op-1"})
    assert r.status_code == 201 and r.headers["location"].startswith("hm://hmtrip/trip/")
    tid = r.headers["location"].rsplit("/", 1)[1]
    assert client.delete(f"/api/hm/trips/{tid}").status_code != 415, "no body, nothing to forge"

