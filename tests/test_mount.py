"""Mounting under a base path (hmkit contract/spec.md §2).

The rest of the suite runs standalone (`HMTRIP_BASE_PATH` unset, `mount.url()`
the identity function), so this file is the only place that proves the base
actually moves every emitted URL — CI runs the whole suite a second time with
`HMTRIP_BASE_PATH=/hmtrip` as the standalone-vs-mounted check (`hmkit
guardrails.md`); this file additionally crawls a live mounted client so a
broken base shows up here without a second full run.

**`app.mount.BASE` is process-global**, computed once at import from the
environment, and every fixture here MUTATES it (`importlib.reload(mount)`) to
exercise a mounted deployment alongside a standalone suite in one pytest
process. Left dirty, that leaks into every test file that runs afterwards and
only reloads `web` (which just re-reads whatever `mount.BASE` already is) —
so every fixture below restores env and reloads `mount` again in a `finally`,
never relying on `monkeypatch`'s own (later, unordered-with-this) teardown to
do it.
"""
from __future__ import annotations

import importlib
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests import hmc

BASE = "/hmtrip"


def _set_base(monkeypatch, value):
    from app import mount, web
    if value is None:
        monkeypatch.delenv("HMTRIP_BASE_PATH", raising=False)
    else:
        monkeypatch.setenv("HMTRIP_BASE_PATH", value)
    importlib.reload(mount)
    importlib.reload(web)


@pytest.fixture
def client(tmp_path, monkeypatch):
    prior = os.environ.get("HMTRIP_BASE_PATH")
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    _set_base(monkeypatch, BASE)
    from app import web
    try:
        c = TestClient(web.app, base_url="https://testserver")
        # This whole file manages app.mount.BASE itself and asserts the REAL
        # mounted wire behaviour — tests/conftest.py's transparent base
        # rewriting exists for every OTHER file and must not also apply here.
        c._no_base_prefix = True
        yield c
    finally:
        _set_base(monkeypatch, prior)


def sign_in(client):
    hmc.sign_in(client)
    client.post(f"{BASE}/trips/new", follow_redirects=False)
    return client


def test_the_base_alone_redirects_to_the_base_with_a_slash(client):
    r = client.get(BASE, follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == BASE + "/"


def test_the_root_redirects_into_the_base(client):
    # Only the app's own hostname sends "/" here (HMC's Traefik keeps "/"),
    # so the break-glass address and the app's own tunnel keep working.
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == BASE + "/"


def test_outside_the_base_is_404(client):
    for path in ("/health", "/settings", "/static/app.js"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 404, path


def test_the_contract_reports_the_base(client):
    r = client.get(f"{BASE}/.well-known/hm-app.json")
    assert r.status_code == 200
    doc = r.json()
    assert doc["base_path"] == BASE
    assert doc["health"] == "health" and not doc["health"].startswith("/")
    # hmkit 6.02.2: the icon path moves with the drawing, and it is served under the base
    assert doc["icon"].startswith("icon-192.") and doc["icon"] != "icon-192.png"
    assert client.get(f"{BASE}/{doc['icon']}").status_code == 200


def test_health_icon_and_contract_answer_under_the_base(client):
    assert client.get(f"{BASE}/health").status_code == 200
    assert client.get(f"{BASE}/icon-192.png").status_code == 200


def test_signing_in_comes_back_under_the_base(client):
    """HMC's `hm_access` cookie is the whole session; the way back after HMC's sign-in is the page's
    mounted address, which is where the app answers."""
    r = client.get(f"{BASE}/settings?x=1", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/_hmc/login?next={BASE}/settings%3Fx%3D1"


ATTR_RE = re.compile(r'(?:href|src|action|formaction)="([^"]*)"')
PAGES = (f"{BASE}/", f"{BASE}/settings", f"{BASE}/offline")


def test_every_page_a_signed_in_admin_reaches_stays_under_the_base(client):
    """No href|src|action="/ that does not start with BASE/ (or /_hmc/).

    Scanned past </style>, like `body()` in test_web.py: the inlined
    stylesheet documents its OWN markup contract in a comment, complete with
    an unprefixed example href, and a naive scan matches the documentation
    rather than anything rendered."""
    sign_in(client)
    for path in PAGES:
        r = client.get(path)
        assert r.status_code == 200, path
        rendered = r.text.split("</style>")[-1]
        for v in ATTR_RE.findall(rendered):
            if v.startswith("/"):
                assert v.startswith(BASE + "/") or v.startswith("/_hmc/") or v == BASE, \
                    f"{path}: root-relative {v!r} escapes the base"


def test_every_html_response_carries_the_csp_with_no_inline_script_or_handlers(client):
    sign_in(client)
    for path in PAGES:
        r = client.get(path)
        csp = r.headers.get("content-security-policy", "")
        script_src = csp.split("script-src", 1)[1].split(";", 1)[0]
        assert "'self'" in script_src
        assert "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in script_src
        assert "object-src 'none'" in csp
        for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", r.text, re.S):
            attrs, body = m.groups()
            if "src=" not in attrs:
                assert body.strip() == "", f"{path}: inline <script> body"
        assert not re.search(r'\son[a-z]+="', r.text), f"{path}: inline on*= handler"


def test_static_files_are_served_under_the_base(client):
    sign_in(client)
    for name in ("app.js", "boot.js", "netdot.js"):
        r = client.get(f"{BASE}/static/{name}")
        assert r.status_code == 200, name


def test_service_worker_is_served_and_scoped_under_the_base(client):
    sign_in(client)
    r = client.get(f"{BASE}/sw.js")
    assert r.status_code == 200
    assert f"BASE = '{BASE}'" in r.text
    page = client.get(f"{BASE}/settings").text
    assert f"src=\"{BASE}/static/app.js\"" in page


def test_a_malformed_base_path_refuses_startup(monkeypatch):
    from app import mount
    prior = os.environ.get("HMTRIP_BASE_PATH")
    monkeypatch.setenv("HMTRIP_BASE_PATH", "not-a-valid-base")
    try:
        with pytest.raises(SystemExit):
            importlib.reload(mount)
    finally:
        _set_base(monkeypatch, prior)


def test_a_second_install_names_itself_by_its_base(tmp_path):
    """Instance-clean (hmkit contract 2.23, spec.md §2 rule 8): run as /hmtripanna, every name
    hmtrip gives itself is hmtripanna, and the web manifest shows HMTRIP_DISPLAY_NAME. A fresh
    interpreter: feed, routing and sync read the name once, at import."""
    import subprocess
    import sys
    code = (
        "from app import feed, mount, routing, sync, views\n"
        "assert (mount.NAME, feed.APP, sync.APP) == ('hmtripanna',) * 3\n"
        "assert {l for e in views.VIEWS['entities'] for l in e['layouts'] if l.startswith('custom:')}"
        " == {'custom:hmtripanna.itinerary', 'custom:hmtripanna.passes'}\n"
        "assert mount.DISPLAY == 'HMTrip · Anna'\n"
        "assert routing.URI.match('hm://hmtripanna/trip/1') and not routing.URI.match('hm://hmtrip/trip/1')\n")
    env = {**os.environ, "HMTRIP_BASE_PATH": "/hmtripanna", "HMTRIP_DISPLAY_NAME": "HMTrip · Anna"}
    r = subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(__file__).resolve().parents[1],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
