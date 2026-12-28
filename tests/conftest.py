"""Session plumbing so the pre-existing suite needs no literal path touched to
also pass mounted (hmkit contract/spec.md §2): CI runs the
whole suite a second time with `HMTRIP_BASE_PATH=/hmtrip` set for the WHOLE
process. Every `TestClient` request/response pair is rewritten transparently
here — the base is added to an outgoing root-relative path and stripped again
from the `Location` header, `Set-Cookie` `Path=`, and the response body of
whatever comes back — so a test written before mounting existed still sends
"/login" and still reads back "/login" in a redirect, while the app underneath
is genuinely exercised mounted the whole time. A no-op standalone.

**Snapshotted once, at import** — not read live off `app.mount.BASE` — on
purpose: `tests/test_mount.py` deliberately mutates that value mid-session to
exercise a mounted deployment ALONGSIDE the rest of the (standalone) suite in
one pytest invocation, and its own tests build their own "/hmtrip/..."
literals (needing no help from this hook) and check the REAL prefixed
behaviour directly — including the "outside the base is 404" case, where a
DELIBERATELY un-prefixed "/" must reach the app unprefixed. That test opts
out with `extensions={"no_base_prefix": True}`, the one escape hatch every
httpx convenience method already accepts.
"""
import os
import re
import tempfile

import pytest

# No test reaches a tile server or a weather API, and none writes the host's
# /data/tiles, /data/weather or /data/photos. The modules read these at import, so they are set
# here, before a test module imports the app. The 2026-11-02 audit's failing pass
# revision test was a network result: with no writable tile cache a Mac fetched
# the basemap at every build, one dropped tile changed the kit, and a read-only
# walk moved the trip. No deal feed or holiday API either (app/deals.py).
# A test that wants either source turns it on with monkeypatch.
_OFFLINE = tempfile.mkdtemp(prefix="hmtrip-test-")
for _k, _v in (("HMTRIP_TILES", "0"), ("HMTRIP_WEATHER", "0"), ("HMTRIP_DEALS", "0"),
               ("HMTRIP_TILE_CACHE", os.path.join(_OFFLINE, "tiles")),
               ("HMTRIP_PHOTO_CACHE", os.path.join(_OFFLINE, "photos")),
               ("HMTRIP_WEATHER_CACHE", os.path.join(_OFFLINE, "weather"))):
    os.environ[_k] = _v

# hmtrip runs only under HMC and reads its settings from HMC's copy (app/settings_store.py,
# hmtrip#182); the suite holds a fixed stand-in, set before a test module imports the app.
# A test that wants a value calls `settings_store.use({...})` (or the `hmc_settings` fixture).
from app import settings_store as _settings_store  # noqa: E402
from tests import hmc as _hmc  # noqa: E402

# hmtrip#182: HMC's token is the only way in, and the app refuses to start without its keys.
_hmc.install_env()

_settings_store.use({})

import httpx
from starlette.testclient import TestClient as _TestClient

_PROCESS_BASE = os.environ.get("HMTRIP_BASE_PATH", "/")
_PROCESS_BASE = "" if _PROCESS_BASE == "/" else _PROCESS_BASE

_TEXTUAL = ("text/html", "application/json", "application/manifest+json",
           "text/javascript", "application/javascript")

_orig_request = _TestClient.request


def _strip(text: str) -> str:
    # Not inside a contract 1.8 uri: `hm://hmtrip/document/1` names an item,
    # it is not a path under the base, and stripping it made `hm://document/1`.
    return re.sub(r"(?<!:/)" + re.escape(_PROCESS_BASE + "/"), "/", text) if _PROCESS_BASE else text


def _based_request(self, method, url, *args, **kwargs):
    extensions = kwargs.get("extensions") or {}
    # Per-call (extensions={"no_base_prefix": True}) or per-client
    # (client._no_base_prefix = True, for tests/test_mount.py's whole
    # fixture, which manages `app.mount.BASE` itself and wants the REAL
    # mounted request/response, not this proxy's illusion of standalone).
    skip = extensions.get("no_base_prefix") or getattr(self, "_no_base_prefix", False)
    if (not skip and _PROCESS_BASE and isinstance(url, str) and url.startswith("/")
            and url != _PROCESS_BASE and not url.startswith(_PROCESS_BASE + "/")):
        url = _PROCESS_BASE + url
    response = _orig_request(self, method, url, *args, **kwargs)
    if skip or not _PROCESS_BASE:
        return response
    new_headers = []
    for k, v in response.headers.multi_items():
        lk = k.lower()
        if lk == "location":
            v = _strip(v)
        elif lk == "set-cookie":
            v = v.replace(f"Path={_PROCESS_BASE}/", "Path=/")
        new_headers.append((k, v))
    response.headers = httpx.Headers(new_headers)
    ct = (response.headers.get("content-type") or "").split(";")[0].strip()
    if ct in _TEXTUAL and response.content:
        # httpx caches `.text` into `_text` on first read, separately from
        # `_content` — setting only the latter left the cached (unstripped)
        # `.text` behind for anything that reads it after this point, which
        # is every test in the suite.
        stripped = _strip(response.text)
        response._content = stripped.encode(response.encoding or "utf-8")
        response._text = stripped
    return response


_TestClient.request = _based_request


# CI ONLY: the job runs python:3.13-slim, which has no TrueType font, and the
# PDF kit refuses to render without one (app/export/pdf.py find_font). The
# image ships fonts-dejavu-core, and the in-image run is what gates a deploy
# (hmkit guardrails §8c), so in CI a test that failed ONLY because find_font
# found nothing is reported as skipped, not as a pass and not as a failure.
# Opt-in by variable, so a laptop missing the font still fails loudly.
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if (os.environ.get("HMTRIP_CI_NO_FONT") == "1" and rep.when == "call" and rep.failed
            and call.excinfo is not None and call.excinfo.errisinstance(FileNotFoundError)
            and "no embeddable TrueType font" in str(call.excinfo.value)):
        rep.outcome = "skipped"
        rep.longrepr = (str(item.path), item.location[1] or 0,
                        "Skipped: no TrueType font in the CI container (runs in the image)")


@pytest.fixture(autouse=True)
def _fresh_hmc_settings():
    """Every test starts from HMC holding nothing; a test that sets values sets its own."""
    _settings_store.use({})
    yield
    _settings_store.use({})
