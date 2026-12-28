"""Installability, and the parts of it that must not misbehave.

The interesting assertions are about the service worker's restraint: a cached
timeline shown to somebody standing at a gate is worse than no app at all.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from tests import hmc



def _rel(u: str) -> str:
    """`ui.icon_url()` is a direct Python call, so it always carries the REAL
    `app.mount.BASE` — unlike the HTTP responses in this file, which
    tests/conftest.py strips transparently for CI's whole-process
    `HMTRIP_BASE_PATH=/hmtrip` run. Strip it here too, so a comparison between
    the two is meaningful in both configurations."""
    from app import mount
    return u[len(mount.BASE):] if mount.BASE and u.startswith(mount.BASE) else u


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    return TestClient(web.app, base_url="https://testserver")


def test_the_manifest_is_served_and_installable(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200
    data = json.loads(r.text)
    assert data["display"] == "standalone" and data["start_url"] == "/"
    assert {i["sizes"] for i in data["icons"]} == {"192x192", "512x512"}


def test_the_icons_are_real_pngs(client):
    from app import icon
    for size in (180, 192, 512):
        r = client.get(f"/icon-{size}.{icon.digest(size)}.png")
        assert r.status_code == 200
        assert r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(f"/icon-999.{icon.digest(192)}.png").status_code == 404


def test_the_icon_url_carries_a_content_hash(client):
    """iOS caches a home-screen icon BY URL and never lets go — a stable name
    means every re-install brings back the old artwork. hmtree hit this first."""
    from app import icon, ui
    url = ui.icon_url(192)
    assert icon.digest(192) in url
    hmc.sign_in(client)
    page = client.get("/").text
    assert _rel(ui.icon_url(180)) in page
    manifest = json.loads(client.get("/manifest.webmanifest").text)
    assert all(icon.digest(int(i["sizes"].split("x")[0])) in i["src"]
               for i in manifest["icons"])


def test_changing_the_artwork_changes_the_url(client, monkeypatch):
    from app import icon
    before = icon.digest(192)
    icon._cache.clear()
    icon._digests.clear()
    monkeypatch.setattr(icon, "BG", (10, 10, 10))
    assert icon.digest(192) != before
    icon._cache.clear()
    icon._digests.clear()


def test_the_manifest_is_not_cached(client):
    """A cached manifest is a cached icon URL, which is the bug one level up."""
    assert "no-cache" in client.get("/manifest.webmanifest").headers["cache-control"]


def test_the_hashed_icon_is_immutable(client):
    from app import icon
    headers = client.get(f"/icon-192.{icon.digest(192)}.png").headers
    assert "immutable" in headers["cache-control"]


def test_the_old_unhashed_name_still_answers_but_is_never_cached(client):
    """An install made before the hashes existed has that URL baked in."""
    r = client.get("/icon-192.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert "no-cache" in r.headers["cache-control"]


def test_the_page_advertises_the_manifest_and_an_apple_icon(client):
    """iOS ignores the manifest's icons entirely and reads apple-touch-icon."""
    hmc.sign_in(client)
    page = client.get("/").text
    assert 'rel="manifest"' in page
    assert 'rel="apple-touch-icon"' in page
    assert 'name="theme-color"' in page


def code(sw: str) -> str:
    """The worker without its prose.

    The comments explain what the worker no longer does, so they contain the
    words, and an assertion that greps the served file would match the
    explanation and pass on a worker that still does it."""
    import re
    sw = re.sub(r"/\*.*?\*/", "", sw, flags=re.S)
    return "\n".join(l for l in sw.splitlines() if not l.strip().startswith("//"))


def test_the_worker_caches_the_shell_and_never_a_page(client):
    """hmkit design/webapp.md section 4: the carried copy is a structured
    per-account store, never a URL cache of personal responses. The page cache
    (hmtrip#40) is retired; the only thing stored is the shell the offline view
    is drawn with, by path, and only when it is one of the shell's paths."""
    sw = code(client.get("/sw.js").text)
    assert "const SHELL = [" in sw and "/static/carry.js" in sw
    assert "cache.put(url.pathname, fresh.clone())" in sw
    assert sw.count("cache.put(") == 1, "nothing else enters the cache"
    assert "if (fresh.ok && shell)" in sw
    assert "'precache'" not in sw and "ignoreSearch" not in sw


def test_the_worker_leaves_the_api_alone(client):
    """The sync walk and its files are the carried copy's business; a cached
    answer there would be a copy of a copy."""
    sw = code(client.get("/sw.js").text)
    assert "url.pathname.startsWith(BASE + '/api/')) return;" in sw


def test_the_offline_page_exists_and_says_what_to_do(client):
    """iOS showed "FetchEvent.respondWith received an error: TypeError: Load
    failed" — a stack trace where a person needed a sentence. The sentence is
    for a device with no copy yet; the carried view mounts above it."""
    r = client.get("/offline")
    assert r.status_code == 200
    assert "PDF kit" in r.text or "PDF-пакет" in r.text
    assert 'id="carry-view" hidden' in r.text and 'id="carry-none"' in r.text
    assert 'src="/static/carry.js"' in r.text


def test_a_failed_navigation_gets_the_offline_page(client):
    sw = code(client.get("/sw.js").text)
    assert "req.mode === 'navigate'" in sw
    assert "caches.match(OFFLINE)" in sw


def test_the_service_worker_is_network_first(client):
    """Cache-first would show a stale shell after an upgrade.

    And network-first with no DEADLINE is network-only: a dropped-packet network
    never rejects, so the cache fallback below is never reached and the page
    stays blank. Both halves are asserted, because the first one passed happily
    while the second was missing."""
    sw = client.get("/sw.js").text
    assert sw.index("await fetchWithin(req") < sw.index("caches.match(url.pathname)"), \
        "the network is tried before the cache"
    assert "AbortController" in sw and "setTimeout" in sw, \
        "…and it gives up, or a hung link never reaches the cache at all"


def test_the_top_left_is_the_way_back_to_hmc(client):
    """hmkit design/maui.md P1: HMC's mark on a page of the app, Back on a page below one."""
    hmc.sign_in(client)
    client.post("/trips/new", follow_redirects=False)
    row = client.get("/").text.split('class="toprow">')[1]
    assert row.startswith('<div class="lead" data-hm-bar-slot="b hmc"><a class="b hmc hmc0" href="/_hmc/"')
    row = client.get("/settings").text.split('class="toprow">')[1]
    assert row.startswith('<a class="b back" href="')


def test_the_mark_is_in_the_offline_shell(client):
    from app import ui
    assert _rel(ui.icon_url(192)) in client.get("/sw.js").text
