"""HTTP interface.

Server-rendered HTML, no client framework. The product is "throw files in, read
a timeline", which is a few forms and a list — a build pipeline and a hydration
story would cost more than they return, and this has to work on a phone with one
bar of signal.

Every route authenticates itself. That is forced by topology rather than taste:
WAN arrives through the cloudflared sidecar straight to localhost and never
traverses Traefik, so middleware configured there would guard the LAN half while
leaving the internet-facing half open.

Uploads are queued to a worker. A burst of twenty files at ten seconds each
would otherwise hold a connection open for three minutes and time out behind the
proxy.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import mimetypes
import os
import queue
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from urllib.parse import parse_qsl, quote
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               PlainTextResponse, RedirectResponse, Response)
from starlette.requests import ClientDisconnect


from . import (accounts, bars, db, deals, feed, filenames, gplaces, home, i18n, immich, ingest, metrics,
               mount, plugins, purposes, settings_store, sso,
               notes as notes_mod, pages, passcards, people, photocopy, photos, records, refs,
               routing, snapshots, stage, sync, timeline, travellers, trips, ui, views, weather)
from . import hmstate
from . import trip_page
from . import widgets
from . import menu
from .extract import reconcile
from .german import german
from .mount import url
from .model import FIELDS, KINDS, ExtractedItem
from .reference.codes import Reference
from . import config
from .config import refuse_moved, STORED

# Before anything reads the environment: a moved variable still set stops the
# container here, naming where the setting went (app/config.py, hmtrip#82).
refuse_moved()

DB_PATH = os.environ.get("HMTRIP_DB", "data/hmtrip.sqlite")
STORAGE = Path(os.environ.get("HMTRIP_STORAGE", "storage"))

# HMC SSO (hmkit contract/spec.md §3). HMC's token is the only way in (hmtrip#182),
# so without its keys hmtrip refuses to start rather than admit nobody silently.
HMC_JWKS, HMC_AUD = sso.load_config()
if HMC_JWKS is None:
    raise RuntimeError("hmtrip runs only under HMC: HMTRIP_HMC_JWKS and HMTRIP_HMC_AUD are required")
MANAGED_BY = sso.load_managed_by(jwks=HMC_JWKS)

app = FastAPI(title="HMTrip", docs_url=None, redoc_url=None, openapi_url=None)

# The mount gate's CSP (hmkit contract/spec.md §2): no unsafe-inline, no
# unsafe-eval, no wildcard origin, object-src none. Checked against the
# templates before writing this list — nothing here loads an external origin
# from the BROWSER: map tiles are fetched server-side and embedded as base64
# (app/export/mapview.py), Google Maps/Immich links are plain <a href>
# navigations a CSP does not govern, and every photo is proxied through this
# app's own origin (app/web.py "photos" section). So the strict default is
# the whole list, with no per-app addition.
CSP = ("default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; "
      "frame-ancestors 'self'; form-action 'self'; style-src 'self' 'unsafe-inline'; "
      "img-src 'self' data: blob:; connect-src 'self'; worker-src 'self'; frame-src 'self'")


@app.middleware("http")
async def _csp(request: Request, call_next):
    response = await call_next(request)
    if (response.headers.get("content-type") or "").startswith("text/html"):
        response.headers["Content-Security-Policy"] = CSP
    return response


# A reload of this module (the test suite reloads it per test) starts a new worker
# on a new queue, so the old one is told to stop: two workers resolving the same
# globals wrote to one database at once ("database is locked", CI runs 246, 255).
if "_jobs" in globals():
    _jobs.put(None)
_jobs: "queue.Queue[tuple]" = queue.Queue()
# HOW MANY JOBS ARE STILL OUT, PER TRIP. `_jobs.unfinished_tasks` is one number
# for the whole instance, which cannot answer the only question the page asks —
# "is MY upload done" — and would keep one trip's page reloading because another
# trip is busy. Guarded by a lock because the web thread increments it and the
# worker thread decrements it.
_pending: dict[int, int] = {}
_pending_lock = threading.Lock()
# WHEN each outstanding job was queued, oldest first. A depth on its own cannot
# tell a busy minute from a wedged worker, which is the thing worth alerting on:
# three jobs that arrived a second ago is health, one that arrived an hour ago
# is not. The queue is FIFO with a single worker, so the head of this list is
# always the job being waited on. `time.monotonic`, never the wall clock — a
# clock step would report a queue stuck since before the machine booted.
_queued_at: list[float] = []
# JOBS FINISHED SINCE THE QUEUE LAST RAN DRY: the "done" half of the progress bar
# under the toolbar (`GET /api/hm/work`). Depth alone only counts down, so a bar
# built from it would have no total; done + depth is the batch as the person saw it
# grow. Per process and in memory like the queue itself: a restart drops the queue,
# and the counter with it. Guarded by `_pending_lock`.
_batch_done = 0


def _queue(kind: str, trip_id: int, payload) -> None:
    """The only way to enqueue. Counting anywhere else drifts by definition."""
    with _pending_lock:
        _pending[trip_id] = _pending.get(trip_id, 0) + 1
        _queued_at.append(time.monotonic())
    _jobs.put((kind, trip_id, payload))


def work_state() -> tuple[int, int]:
    """(done, total) of the batch being read; total is 0 when the queue is idle."""
    with _pending_lock:
        depth = len(_queued_at)
        return (_batch_done, _batch_done + depth) if depth else (0, 0)


def queue_state() -> tuple[int, float]:
    """Depth, and the age in seconds of the oldest job still waiting."""
    with _pending_lock:
        return len(_queued_at), metrics.age_of(_queued_at[0] if _queued_at else None)


def pending_for(trip_id: int) -> int:
    with _pending_lock:
        return _pending.get(trip_id, 0)


def _con() -> sqlite3.Connection:
    """A connection per call: sqlite3 objects are not thread-safe and the worker
    runs on its own. WAL makes concurrent readers plus one writer cheap."""
    return db.connect(DB_PATH)


# --- background ingest ---------------------------------------------------

def _worker(jobs: "queue.Queue[tuple]") -> None:
    """One per process, bound to its own queue; `None` on it stops it (the reload above)."""
    while True:
        job = jobs.get()
        if job is None:
            return
        kind, trip_id, payload = job
        try:
            con = _con()
            ref = Reference()
            # Asked per job, not at import: HMC may push a new model any time.
            prov = purposes.provider(con, "ai_extract")[0]
            if kind in ("file", "aifile"):
                # (path, account id) since 1.8 routing: the uploader is kept on
                # the document and the addition is a line of the feed (app/feed.py).
                path, uid = payload if isinstance(payload, tuple) else (payload, None)
                who = accounts.get(con, uid) if uid else None
                ingest.ingest_file(con, trip_id, Path(path), STORAGE,
                                   ref=ref, llm_provider=prov,
                                   machine=(kind == "file"), added_by=uid,
                                   via="ui" if who else None,
                                   person=feed.person(who) if who else None)
                Path(path).unlink(missing_ok=True)
            elif kind == "read":
                # A document app/routing.py or a staged file's action already
                # stored: only the reading. `machine` False is "Tell the AI"'s file.
                doc_id, path, name, *machine = payload
                # Undone before its turn came: nothing left to read.
                if con.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
                    ingest.read(con, trip_id, doc_id, name, Path(path), ref=ref,
                                llm_provider=prov,
                                machine=machine[0] if machine else True)
            else:
                # The note row already exists — the page saved it before
                # queueing — so the worker only extracts from it.
                text, note_id = payload if isinstance(payload, tuple) else (payload, None)
                ingest.ingest_note(con, trip_id, text, llm_provider=prov,
                                   ref=ref, note_id=note_id)
            # A new place gets its hours now rather than tonight. Without a
            # key this returns before touching anything.
            try:
                gplaces.refresh(con, trip_id=trip_id)
            except Exception as e:                                  # noqa: BLE001
                print(f"[gplaces] {type(e).__name__}: {e}", flush=True)
            con.close()
        except Exception as e:  # a poisoned file must not kill the worker
            print(f"[ingest] {kind} failed: {type(e).__name__}: {e}", flush=True)
        finally:
            global _batch_done
            with _pending_lock:
                if _queued_at:
                    _queued_at.pop(0)
                _batch_done += 1
                if not _queued_at:
                    _batch_done = 0         # dry: the next upload starts a new bar
                left = _pending.get(trip_id, 1) - 1
                if left > 0:
                    _pending[trip_id] = left
                else:
                    _pending.pop(trip_id, None)
            jobs.task_done()


threading.Thread(target=_worker, args=(_jobs,), daemon=True, name="ingest").start()

# Nightly housekeeping for the galleries: warm the thumbnails of active trips
# and sweep copies left by an older pipeline. Not load-bearing — copies are
# made on demand and carry their version — but it keeps the first view after a
# change off the phone's critical path. Started here, in the web container
# only, so the telegram container does not run a second copy of it.
if os.environ.get("HMTRIP_MAINTENANCE", "1") != "0":
    from . import maintenance as _maintenance

    _maintenance.start(_con, log=lambda m: print(m, flush=True))

# The Deals page's feeds (hmtrip#128): fetched now and every three hours, in the
# web container only. Off in the test suite, which reaches no network.
DEALS_ON = os.environ.get("HMTRIP_DEALS", "1") != "0"
if DEALS_ON:
    deals.start(_con, log=lambda m: print(m, flush=True))




def _temp_on_disk() -> str:
    """tempfile's directory -> `<storage>/.tmp`, emptied (hmkit guardrails.md, HMC#259).

    The pod's /tmp is a memory-backed emptyDir charged to the 1 GiB limit, and Starlette
    spools every multipart upload there past 1 MB, as `portability.build` writes the
    export: a few 100 MB documents at once, or one export, sat in memory. Leftovers
    are cleared at start, because a killed process leaves its files behind; the export
    skips the directory.

    BY AGE, NOT ALL OF IT: this runs at import, so any process that imports the module
    (a `podman exec ... from app import web` beside the running server) would otherwise
    delete the server's uploads in flight. Nothing in flight is an hour old."""
    d = STORAGE / ".tmp"
    d.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - 3600
    for entry in d.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        except OSError:
            pass
    tempfile.tempdir = str(d)
    return str(d)


_temp_on_disk()


# --- auth helpers ---------------------------------------------------------

def _q(text: str) -> str:
    """Percent-encode a flash message for a redirect URL.

    Not decoration: these carry Immich's own error text, which contains spaces,
    `&` and colons. An unencoded `&` truncates the message at the first
    ampersand and silently invents a query parameter.
    """
    from urllib.parse import quote
    return quote(str(text or ""), safe="")


def _client_ip(request: Request) -> str:
    """Real client address.

    X-Forwarded-For is trusted because both paths in front of this app set it —
    cloudflared for WAN, Traefik on the LAN — and nothing else can reach the
    port. Without it every ban would apply to the proxy and lock out everyone at
    once.
    """
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _hmc_token_claims(request: Request) -> dict | None:
    """The claims of a currently valid `hm-access` token on this request, or `None`.
    Header over cookie (hmkit contract/spec.md §3)."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.startswith("Bearer ") else request.cookies.get("hm_access")
    if not token:
        return None
    verdict, claims = sso.verify(token, HMC_JWKS, HMC_AUD, int(time.time()))
    return claims if verdict == "valid" else None


def _account(request: Request):
    """The person on this request, from HMC's token only (hmtrip#182, contract 2.0).

    The level is the token's `apps` claim, read every request, so a level changed in HMC is the
    level here at the next token refresh; `users.role` follows it. No entry for hmtrip is no
    account: `_guard` answers that 403. HMC's own token (`sub: "hmc"`) is nobody here."""
    claims = _hmc_token_claims(request)
    if claims is None or claims.get("sub") == sso.GOVERNOR_SUB:
        return None
    level = hmstate.level(claims, mount.NAME)
    if level is None:
        return None
    con = _con()
    try:
        return accounts.for_person(con, claims["sub"], level)
    finally:
        con.close()


def _signed_out(request: Request) -> Response:
    """No valid token: a page goes to HMC's sign-in and comes back; a form post answers a page
    saying the session ran out, with the way back (spec §3: the token lives 15 minutes and a
    phone suspends <hm-bar>'s refresh, so a long-filled form posts without one)."""
    here = url(request.scope["path"])
    if request.method in ("GET", "HEAD"):
        if request.url.query:
            here += "?" + request.url.query
        return RedirectResponse("/_hmc/login?next=" + quote(here, safe="/"), 303)
    back = request.headers.get("referer") or url("/")
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        "<title>HMTrip</title><p>Your session ran out before the form was sent.</p>"
        f"<p><a href=\"/_hmc/login?next={escape(quote(back, safe='/:?=&'))}\">Sign in again</a>"
        f" · <a href=\"{escape(back)}\">Back to the page</a></p>", status_code=401)


REGRANT = "hm_regrant"


def _refused(request: Request) -> Response:
    """A valid token without hmtrip: sign in once more, then 403 (hmkit governance.md, hmkit#540).

    The `apps` claim is as old as `hm_access` (15 min), so a grant made in HMC after it was minted
    is not in it. A page GET drops the token and goes through `/_hmc/login`, which mints one with
    the current grants; the `hm_regrant` marker makes a second refusal the 403, never a loop. A
    bearer call or a post keeps the plain 403."""
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    bearer = request.headers.get("authorization", "").startswith("Bearer ")
    if request.method in ("GET", "HEAD") and not bearer and REGRANT not in request.cookies:
        here = url(request.scope["path"]) + ("?" + request.url.query if request.url.query else "")
        resp = RedirectResponse("/_hmc/login?next=" + quote(here, safe="/"), 303)
        resp.set_cookie(REGRANT, "1", max_age=60, path=url("/"), httponly=True, secure=secure, samesite="lax")
        resp.delete_cookie("hm_access", path="/", secure=secure, httponly=True, samesite="lax")
        return resp
    resp = PlainTextResponse(f"HMC has not given you access to {mount.DISPLAY}", 403)
    resp.delete_cookie(REGRANT, path=url("/"), secure=secure, httponly=True, samesite="lax")
    return resp


def _guard(request: Request):
    acct = _account(request)
    if acct:
        return acct, None
    if _hmc_token_claims(request) is not None:
        return None, _refused(request)
    return None, _signed_out(request)


def _trip_or_none(con, account, trip_id: int):
    row = con.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone()
    if row is None or not accounts.may_access(con, account, trip_id):
        return None
    return row


def _require_trip(request: Request, trip: int):
    account, redirect = _guard(request)
    if redirect:
        return None, None, redirect
    con = _con()
    if _trip_or_none(con, account, trip) is None:
        con.close()
        return None, None, PlainTextResponse("no such trip", 404)
    return account, con, None


# --- installable app ------------------------------------------------------
#
# What a PWA needs and what it cannot have here, decided once:
#
# * HTTPS, a manifest, icons and a service worker — all satisfiable, and below.
# * **iOS has no Web Share Target.** Sharing a PDF from Mail *into* an installed
#   web app is impossible on iPhone, and that is the main way documents arrive.
#   The Telegram bot stays the sharing path; the PWA is for reading and editing.
# * **No background sync on iOS**, so an upload happens while the app is open or
#   not at all. Queuing one for later would be a promise the platform cannot
#   keep.
# * **Cached pages are not the offline plan.** Safari evicts script-writable
#   storage, and these pages are per-account anyway. **The PDF kit is the thing
#   you actually carry**; the cache is a courtesy for a flaky signal.

@app.get("/manifest.webmanifest")
def manifest(request: Request) -> Response:
    account = _account(request)
    t = i18n.translator(account.language if account else None)
    return Response(json.dumps({
        # HMTrip, capitalised, in the manifest AND the title AND the wordmark:
        # it is what the family calls the app out loud and what appears under
        # the icon. `short_name` survives iOS's ~12-character truncation.
        # The product name is NOT translated — a brand that changes per
        # Accept-Language is not a brand.
        "name": mount.DISPLAY,
        "short_name": mount.DISPLAY,
        "description": t("askHint"),
        "start_url": url("/"),
        "scope": url("/"),
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#1a5fb4",
        "lang": t.code,
        # Hashed filenames: iOS caches a home-screen icon BY URL and never
        # lets go, so a stable name means the old artwork survives every
        # re-install. Same fix as hmtree.
        "icons": [
            {"src": ui.icon_url(192), "sizes": "192x192", "type": "image/png",
             "purpose": "any"},
            {"src": ui.icon_url(512), "sizes": "512x512", "type": "image/png",
             "purpose": "any maskable"},
        ],
    }), media_type="application/manifest+json",
        # The manifest itself must not be cached, or a new icon URL inside it
        # is never seen.
        headers={"Cache-Control": "no-cache"})


@app.get("/icon-{size}.{stamp}.png")
def icon_png(size: int, stamp: str) -> Response:
    """The icon, at a URL that changes when the picture does.

    The hash is not checked against the request: serving the current icon from
    a stale URL is strictly better than a 404 on a home screen. It exists to
    make the URL move, which is the only thing iOS pays attention to.
    """
    from . import icon
    if size not in (180, 192, 512):
        return PlainTextResponse("not found", 404)
    return Response(icon.png(size), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/icon-{size}.png")
def icon_png_legacy(size: int) -> Response:
    """The unhashed name, kept working but never cached — an install made
    before the hashes existed still has this URL baked into it."""
    from . import icon
    if size not in (180, 192, 512):
        return PlainTextResponse("not found", 404)
    return Response(icon.png(size), media_type="image/png",
                    headers={"Cache-Control": "no-cache"})


@app.get("/offline")
def offline_page(request: Request) -> HTMLResponse:
    """What you see with no signal and nothing cached.

    It exists because the alternative is what iOS actually showed in aeroplane
    mode: *"FetchEvent.respondWith received an error: TypeError: Load failed"*.
    A worker that rethrows hands Safari a stack trace where a person needed a
    sentence.
    """
    account = _account(request)
    t = i18n.translator(account.language if account else None)
    # Served by the worker under whatever URL failed, so static/carry.js can
    # open the trip it named from the carried copy. The sentence stays for a
    # device with no copy yet, and with JavaScript off.
    head = (f'<header class="top"><div class="toprow"><div class="lead"><a class="b hmc hmc0" href="{url("/")}">HMC</a></div>'
            f'<div class="name"><h1>HMTrip</h1><p>{t("offlineWord")}</p></div></div></header>')
    return HTMLResponse(ui.page("HMTrip — offline", f"""{head}<main>
      <div id="carry-view" hidden></div>
      <div id="carry-none">
      <h2>{t("offlineTitle")}</h2>
      <p class="sub">{t("offlineBody")}</p>
      <p><a class="btn" href="{url('/')}">{t("offlineRetry")}</a></p>
      </div>
    </main>""", with_js=False))


@app.get("/sw.js")
def service_worker() -> Response:
    """Network-first for pages, with a real answer when the network is gone.

    Each rule is the fix for something that actually happened:

    * **Never rethrow.** Every path resolves to a Response: the cached shell
      asset, then the offline page, then a plain 503. Rethrowing is what put a
      TypeError on the screen in aeroplane mode.
    * **A deadline on every fetch.** A network that drops packets never
      rejects; without one the fallbacks below never run.
    * **The shell only, never a person's page.** Cache Storage holds the
      offline page, the mark and the scripts and styles it needs. A page is
      not cached as it is read any more (hmtrip#40's exception, retired in
      2.27.0): the carried copy (static/carry.js, IndexedDB per account,
      docs/architecture.md, "The carried copy and the outbox") is what opens with no signal, which is what
      hmkit design/webapp.md section 4 allows and a URL cache is not. The
      generation moved to v4, so the activate sweep below deletes every page
      an older worker cached.
    * **Any navigation that fails gets the offline page**, served under the
      URL that was asked for, so the carried view can open the trip it names.
    """
    body = """
// __BASE__ is HMC's mount prefix (app/mount.py), or '' standalone — baked in
// at serve time since a worker has no <html data-base> to read.
const BASE = '__BASE__';
const CACHE = '__APP__:v4';
const OFFLINE = BASE + '/offline';
// The top-left mark is on screen at all times, so it is in the shell: without
// it the one control always visible renders as a broken image offline.
const MARK = '__MARK__';
// What the offline page needs to draw the carried copy. Never a person's data:
// that lives in IndexedDB per account (static/carry.js), not under a URL here.
const SHELL = [OFFLINE, MARK, BASE + '/static/app.js', BASE + '/static/carry.js',
               BASE + '/static/mapzoom.js', BASE + '/static/boot.js', BASE + '/static/netdot.js',
               BASE + '/static/hm-bar.js'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).catch(()=>{}));
  self.skipWaiting();
});
self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    // Mounted, the origin is everybody's (hmkit contract/spec.md §2): only
    // OUR OWN generations are swept, never another app's cache by guessing it
    // is stale because its name does not match this one. v3 and older held
    // trip pages; this is where they go.
    for (const k of await caches.keys()) {
      if (k.startsWith('__APP__:') && k !== CACHE) await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

/* A NETWORK THAT DROPS PACKETS NEVER REJECTS. No RST, no ICMP, no DNS failure —
   fetch() simply never settles, so the catch below never runs, respondWith never
   resolves, and the browser shows a blank page for as long as the reader is
   willing to look at it. (2026-08-22, on a connection whose ISP null-routes the
   Cloudflare range this app is published on.)

   AbortController rather than Promise.race: racing leaves the original request
   running with nobody listening — on a hung link, exactly the one worth
   cancelling — and aborting makes fetch REJECT, so the catch already written
   stays the only failure path. Rule: hmkit design/webapp.md section 5. */
const DEADLINE = 6000;
function fetchWithin(req, ms) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  return fetch(req, {signal: ctl.signal}).finally(() => clearTimeout(timer));
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // The connection probe must never come from here. A cached answer would
  // make the light read "good" with no network at all, which is worse than
  // having no light: the one question it exists to answer would be the one it
  // gets wrong. The sync walk and the files it fetches are the carried copy's
  // own business: a cached answer there would be a copy of a copy.
  if (url.pathname === BASE + '/ping') return;
  if (url.pathname.startsWith(BASE + '/api/')) return;
  const shell = SHELL.includes(url.pathname);

  e.respondWith((async () => {
    try {
      const fresh = await fetchWithin(req, DEADLINE);
      // The shell is refreshed as it is read, so the offline page draws with
      // the scripts of the version that is running.
      if (fresh.ok && shell) {
        const cache = await caches.open(CACHE);
        cache.put(url.pathname, fresh.clone());
      }
      return fresh;
    } catch (err) {
      if (shell) {
        const hit = await caches.match(url.pathname);
        if (hit) return hit;
      }
      if (req.mode === 'navigate'
          || (req.headers.get('accept') || '').includes('text/html')) {
        const page = await caches.match(OFFLINE);
        if (page) return page;
      }
      // Still a Response, never a throw: a rejected respondWith is what put
      // "TypeError: Load failed" on the screen instead of a sentence.
      return new Response('offline', {status: 503,
        headers: {'Content-Type': 'text/plain'}});
    }
  })());
});
"""
    body = body.replace("__BASE__", mount.BASE).replace("__APP__", mount.NAME).replace("__MARK__", ui.icon_url(192))
    return Response(body, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"})


@app.get("/static/netdot.js")
def netdot_js() -> Response:
    """The connection light's behaviour, vendored byte-identical from hmkit.

    Served as a file rather than inlined with the rest of the script because it
    is an ES module — a plain `<script>` tag chokes on `export` — and because a
    vendored copy that gets edited on its way into a page is not vendored at
    all. `hmkit/tools/design-check` compares it against the canonical file.
    """
    body = (Path(__file__).parent / "static" / "netdot.js").read_text(encoding="utf-8")
    return Response(body, media_type="text/javascript",
                    headers={"Cache-Control": "public, max-age=300"})


@app.get("/static/hm-bar.js")
def hm_bar_js() -> Response:
    """HMC's app switcher, vendored byte-identical from hmkit (see ui.HM_BAR_CSS)."""
    body = (Path(__file__).parent / "static" / "hm-bar.js").read_text(encoding="utf-8")
    return Response(body, media_type="text/javascript",
                    headers={"Cache-Control": "public, max-age=300"})


@app.get("/static/app.js")
def app_js() -> Response:
    """`ui.PWA_JS` + `ui.JS` + the confirm delegate + the bars, served rather than inlined
    (mount gate: no inline `<script>`, hmkit contract/spec.md §2). One file for
    every page — see `ui.page()`'s docstring for why `with_js` no longer
    changes what loads."""
    return Response(ui.PWA_JS + ui.JS + ui.CONFIRM_JS + ui.BARS_JS, media_type="text/javascript",
                    headers={"Cache-Control": "no-cache"})


@app.get("/static/boot.js")
def boot_js() -> Response:
    """Bootstraps the vendored connection-light module. Its own file for the
    same CSP reason as app.js — an inline `type="module"` script is still an
    inline script."""
    body = ("import { mount } from './netdot.js';\n"
            "var base = document.documentElement.dataset.base || '';\n"
            "mount({ ping: base + '/ping' });\n")
    return Response(body, media_type="text/javascript",
                    headers={"Cache-Control": "no-cache"})


@app.get("/ping")
def ping(bytes: int = 0) -> Response:
    """A deliberately tiny answer, for measuring the link from the page.

    Unauthenticated and content-free on purpose: it says nothing about the
    trip, and a probe that needed a session could not run on the login screen
    where a bad connection is just as worth knowing about.

    `bytes` returns that many zeros, capped hard. It is enough to estimate
    throughput on a phone and small enough to be useless as an amplifier —
    the cap is the whole reason the parameter is safe to expose.
    """
    size = max(0, min(int(bytes or 0), 64 * 1024))
    return Response(b"0" * size, media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate",
                             "Timing-Allow-Origin": "*"})


def _version() -> str:
    """The VERSION file at the repository root is the source of truth, and the
    deployed image tag is that number with the dots taken out — 0.8.1 ships as
    `hmtrip:v081`, and `:v80` was 0.8.0. One number, so the tag on the running
    container and the string inside the image cannot disagree about which
    build this is (hmkit guardrails.md §8b).

    The env var still wins, for a scratch instance that wants to say so."""
    env = os.environ.get("HMTRIP_VERSION")
    if env:
        return env
    for path in (Path("/app/VERSION"), Path(__file__).resolve().parent.parent / "VERSION"):
        try:
            v = path.read_text(encoding="utf-8").strip()
            if v:
                return v
        except OSError:
            pass
    return "0.0.0"


VERSION = _version()


@app.get("/version")
def version() -> dict:
    """Unauthenticated, like `/health` and `/ping` beside it: a version you can
    only read while signed in is one you cannot quote when the thing that is
    broken is signing in."""
    return {"version": VERSION}


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": VERSION}


@app.get("/.well-known/hm-app.json")
def contract() -> Response:
    """The hm-app/1 contract (hmkit contract/spec.md §1), unauthenticated like
    `/health` beside it — HMC reads this before it has any credential for the
    app at all. Every path in it is relative to the base path, no leading
    slash: HMC builds `<base>/<path>` itself, and the same document is
    therefore correct whether this app answers at `/` or at `/hmtrip/`."""
    from . import icon
    return JSONResponse({
        # Contract 2.2 (menu `place`; 2.0 was HMC#527): HMC speaks one major. The document carries no
        # `admin.schema`, `admin.config` or `admin.users`; HMC stores every instance
        # value and the app pulls it (app/settings_store.py, `settings`), and the
        # Administration page is HMC's to draw (app/menu.py, `menu`). No `bots`:
        # the Telegram poller was retired 2026-08-22 (operator), and a declared bot
        # would put controls on HMC's page that drive nothing.
        # Routing (spec §11, app/routing.py) carries `ingest.scan` (the phone's Home
        # Screen scan offers only apps that declare one); `observability` (§12) is what
        # HMC's dashboard draws; `views` (§13, app/views.py) is how a native client
        # draws trips and documents; `sync` (§16, app/sync.py) is the carried copy and
        # its `stage`; the `location` setting `home` (app/home.py) is drawn on every map.
        "contract": "2.29",
        # contract 2.11: HMC adds `birth_date` to each household entry of App state.
        "profile": ["birth_date"],
        "app": mount.NAME,
        "name": "HMTrip",
        "version": VERSION,
        "base_path": mount.BASE or "/",
        # hashed (hmkit 6.02.2): HMC's tile and the phone cache the icon by URL,
        # so a redrawn icon only shows once its path moves. Relative to the base.
        "icon": f"icon-192.{icon.digest(192)}.png",
        "health": "health",
        "managed_by": MANAGED_BY,
        "anonymous": False,
        "sso": {"accepts": "hm-access/1"},
        "settings": INSTANCE_SETTINGS,
        # No `admin.users` or `admin.access` (hmtrip#182): HMC's token carries the level.
        "admin": {"backup": "api/admin/hmc/backup"},
        "menu": "api/menu",
        # Container paths (spec §8), the one place an absolute path is right.
        # Snapshots lie inside data, as hmtree's. No `config`: this app has no
        # runtime config tree. The documents volume `/storage` is not a
        # `storage` key (the schema closes it at data/config/snapshots); it is
        # a deploy-label volume, which HMC keeps at <root>/data/hmtrip/storage
        # and backs up with the rest of the app directory (§9).
        "storage": {"data": "/data", "snapshots": "/data/backups"},
        # 2.19: the models are called through HMC's gateway (app/hmai.py); the app holds no key.
        "ai": {"purposes": [purposes.PURPOSES[k]["purpose"] for k in purposes.KEYS], "gateway": True},
        # 1.8 §11: HMC's upload point, its search box and its receipts.
        **routing.declaration(MAX_UPLOAD_BYTES),
        "observability": {"metrics": "metrics", "series": OBS_SERIES},
        "views": "api/hm/views",
        # 2.8 §11: the travellers named on trips, proposed to HMC's Persons page.
        "people": "api/hm/people",
        # 2.22 §11 (app/widgets.py): the next trip and its next legs, for HMC's widget feed.
        "widgets": "api/hm/widgets",
        # 1.29 §16 (app/sync.py): the kinds a phone carries whole, offline.
        **sync.declaration(),
    })


# Contract 1.10 §12: the families worth a panel; the meaning is the panel's title.
OBS_SERIES = [{"name": n, "meaning": m} for n, m in (
    ("hmtrip_build_info", "Running version"),
    ("hmtrip_trips_total", "Trips"),
    ("hmtrip_items_total", "Records"),
    ("hmtrip_documents_total", "Documents"),
    ("hmtrip_photos_total", "Photographs"),
    ("hmtrip_users_total", "Accounts"),
    ("hmtrip_storage_bytes", "Documents stored"),
    ("hmtrip_queue_depth", "Documents waiting to be read"),
    ("hmtrip_queue_oldest_seconds", "Oldest job in the queue"),
    ("hmtrip_extractions_total", "Extractions by engine and outcome"),
)]


# --- routing, contract 1.8 (hmkit contract/spec.md §11, app/routing.py) ----
#
# HMC is the only caller. JSON in and out, §5's errors. The person's routes
# take the same identity every page does (`_account`); events take only the
# governor's token.

def _hm_error(status: int, message: str) -> Response:
    return JSONResponse({"error": message}, status_code=status)


def _routing_person(request: Request):
    acct = _account(request)
    if acct:
        return acct, None
    if _hmc_token_claims(request) is not None:
        return None, _hm_error(403, f"HMC has not given you access to {mount.DISPLAY}")
    return None, _hm_error(401, "sign in required")


@app.post("/api/hm/ingest")
async def hm_ingest(request: Request) -> Response:
    import hashlib
    account, err = _routing_person(request)
    if err:
        return err
    if not (request.headers.get("content-type") or "").lower().startswith("multipart/form-data"):
        return _hm_error(415, "multipart/form-data expected")
    form = await request.form()
    upload_file = form.get("file")
    if not hasattr(upload_file, "read"):
        return _hm_error(400, "file is required")
    hint = form.get("hint") or None
    if hint is not None and hint not in routing.HINTS:
        return _hm_error(400, "hint must be one of " + ", ".join(routing.HINTS))
    data = await upload_file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        return _hm_error(413, "over max_bytes")
    digest = hashlib.sha256(data).hexdigest()
    want = str(form.get("sha256") or "").strip()
    if want and want != digest:
        return _hm_error(400, "sha256 does not match the bytes")
    name = Path(str(form.get("filename") or upload_file.filename or "document")).name or "document"
    ctype = (upload_file.content_type or "").split(";", 1)[0].strip().lower()
    if ctype in ("", "application/octet-stream"):
        ctype = routing.sniff(data[:32], name)
    if not routing.accepted(ctype):
        return _hm_error(415, f"not accepted here: {ctype}")
    if ctype == "text/plain":
        if not routing.plain_text(data):
            return _hm_error(415, "text/plain: not readable UTF-8 text")
        # The suffix decides how the original is read and served: text stays text, so a part
        # named `x.html` is never served back as HTML on this origin.
        if Path(name).suffix.lower() != ".txt":
            name += ".txt"
    if not Path(name).suffix:
        # The extractors read the suffix; a share sheet's "document" has none.
        name += (".pkpass" if ctype.endswith("pkpass") else mimetypes.guess_extension(ctype) or "")
    con = _con()
    try:
        # Checked before the duplicate, so a refused `into` answers the same either way;
        # a duplicate stays where it is filed (contract 1.26).
        into = form.get("into")
        st, named = routing.into_trip(con, account, str(into) if into is not None else None)
        if st != 200:
            return _hm_error(st, "into: not this app's trip uri" if st == 400 else "into: no such trip")
        row = con.execute("SELECT id, filename FROM documents WHERE sha256=?", (digest,)).fetchone()
        if row:
            return JSONResponse({"from": routing.from_("document", row["id"], row["filename"]),
                                 "duplicate": True})
        trip_id = named or routing.target_trip(con, account)
        tmp = Path(tempfile.mkdtemp(prefix="hmtrip-hm-")) / name
        try:
            tmp.write_bytes(data)
            doc_id, _dup, stored = ingest.store(con, trip_id, tmp, STORAGE, added_by=account.id,
                                                via="ingest", person=feed.person(account))
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)
        _queue("read", trip_id, (doc_id, str(stored), name))
        return JSONResponse({"from": routing.from_("document", doc_id, name), "duplicate": False},
                            status_code=201)
    finally:
        con.close()


@app.get("/api/hm/resolve")
def hm_resolve(request: Request, uri: str = "") -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    parsed = routing.parse(uri)
    if parsed is None:
        return _hm_error(400, "not an hm://hmtrip/ uri")
    con = _con()
    try:
        row = routing.find(con, account, *parsed)
        if row is None:
            return _hm_error(404, "not found")
        return JSONResponse(routing.resolved(parsed[0], row))
    finally:
        con.close()


@app.delete("/api/hm/resolve")
def hm_unresolve(request: Request, uri: str = "") -> Response:
    """HMC's undo. Only a document, and only one that backs no record: the
    rule of web.delete_file, so undo never strands a booking's evidence."""
    account, err = _routing_person(request)
    if err:
        return err
    parsed = routing.parse(uri)
    if parsed is None:
        return _hm_error(400, "not an hm://hmtrip/ uri")
    con = _con()
    try:
        row = routing.find(con, account, *parsed)
        if row is None:
            return _hm_error(404, "not found")
        if parsed[0] != "document" or routing.used(con, row["id"]):
            return _hm_error(403, "this is part of an itinerary; remove the record in HMTrip")
        stored = ingest.forget(con, row["id"], via="ingest", person=feed.person(account))
        if stored:
            pages.forget(Path(stored), row["id"])
            try:
                Path(stored).unlink(missing_ok=True)
            except OSError:
                pass
        return Response(status_code=204)
    finally:
        con.close()


@app.get("/api/hm/search")
def hm_search(request: Request, q: str = "", limit: int = 20) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    q = q.strip()
    if not q:
        return _hm_error(400, "q is required")
    con = _con()
    try:
        return JSONResponse({"rows": routing.search(con, account, q, max(1, min(limit, 50))),
                             "partial": False})
    finally:
        con.close()


# --- views, contract 1.13 (hmkit contract/spec.md §13, app/views.py) -------
#
# The person's routes, the same identity as routing's. Ids are strings in the
# route so a non-number is 404, not FastAPI's 422.

# --- the carried copy, contract 1.29 (spec §16, app/sync.py) ----------------
#
# `_synced` wraps every §13 action: `Idempotency-Key` answers a repeat from
# `sync_ops` without running it, `If-Match` refuses an edit made from an older
# copy (412 with the current item, 410 with the tombstone), and the answer
# carries the `ETag` the item took and, for a create, its `Location`. Only
# around the route: the views functions are the web's own, unchanged.

def _synced(kind: str | None = None, param: str | None = None):
    """`kind`/`param`: the item the action edits or deletes, named by the path
    parameter `param`; None for a create, whose item comes from `sync.created`."""
    import functools
    from starlette.concurrency import run_in_threadpool

    def wrap(fn):
        @functools.wraps(fn)
        async def run(request: Request, **kw) -> Response:
            account, err = _routing_person(request)
            if err:
                return err
            raw = await request.body()
            # The CSRF guard of spec §7: the carried view (static/carry.js) sends
            # these with the hm_access cookie, and a cross-site form cannot set
            # this type unpreflighted.
            if raw and not (request.headers.get("content-type") or "").lower() \
                    .startswith("application/json"):
                return _hm_error(415, "expected application/json")
            op = request.headers.get("idempotency-key")
            if op is not None and not (0 < len(op) <= 200 and op.isprintable()):
                return _hm_error(400, "malformed Idempotency-Key")
            match = request.headers.get("if-match")
            want = None
            carried = kind in sync.KINDS
            if match is not None and carried:
                m = match.strip()
                if not (len(m) > 2 and m[0] == m[-1] == '"' and m[1:-1].isdigit()):
                    return _hm_error(400, 'If-Match: a quoted revision, "<rev>"')
                want = int(m[1:-1])
            asked = hashlib.sha256(b"\n".join(
                (request.method.encode(), request.url.path.encode(),
                 request.url.query.encode(), raw))).hexdigest()
            uri = f"hm://{sync.APP}/{kind}/{kw[param]}" if carried and param else None

            def before() -> tuple[Response | None, bool]:
                """(an answer that ends here, whether to keep it under the key)."""
                con = _con()
                try:
                    if op is not None:
                        done = sync.op_get(con, account.id, op)
                        if done is not None:
                            if done["request_sha"] != asked:
                                return _hm_error(409, "this Idempotency-Key was used for another request"), False
                            return Response(done["body"], status_code=done["status"],
                                            headers=json.loads(done["headers"])), False
                    if want is None or uri is None:
                        return None, False
                    rev, seen = sync.observe(con, account, uri)
                    if seen is None:
                        gone = sync.tombstone(con, account.id, uri)
                        # Access first: an item the person may not see stays 404.
                        if gone is None or gone.get("reason") == "revoked":
                            return None, False
                        return JSONResponse({"error": "this item was deleted", "tombstone": gone},
                                            status_code=410), True
                    if rev != want:
                        return JSONResponse({"error": "this item changed since the draft was made",
                                             "rev": rev, "current": seen[0]}, status_code=412), True
                    return None, False
                finally:
                    con.close()

            def after(resp: Response, made: dict) -> None:
                con = _con()
                try:
                    target = made.get("uri") if param is None else uri
                    if resp.status_code < 300 and target is not None:
                        rev, _ = sync.observe(con, account, target)
                        if rev is not None:
                            resp.headers["ETag"] = f'"{rev}"'
                        if param is None:
                            resp.headers["Location"] = target
                    if op is not None and resp.status_code < 500:
                        keep = {k: v for k, v in resp.headers.items()
                                if k.lower() in ("content-type", "etag", "location")}
                        sync.op_put(con, account.id, op, asked, resp.status_code, keep, resp.body)
                finally:
                    con.close()

            early, keep = await run_in_threadpool(before)
            if early is not None:
                if keep:
                    await run_in_threadpool(after, early, {})
                return early
            made = sync.holder()
            resp = await fn(request, **kw) if inspect.iscoroutinefunction(fn) \
                else await run_in_threadpool(fn, request, **kw)
            await run_in_threadpool(after, resp, made)
            return resp
        return run
    return wrap


@app.get("/api/hm/sync")
def hm_sync(request: Request, since: str | None = None, after: str | None = None,
            limit: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        st, out = sync.walk(con, account, since, after, limit)
        if after is None:   # a photo whose file is not kept yet is made for the next walk
            photocopy.wake(_con)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


# --- staged files, contract 1.33 (spec §16 "Staged files", app/stage.py) -----

@app.put("/api/hm/stage/{uid}")
async def hm_stage_put(request: Request, uid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not (request.headers.get("content-type") or "").lower().startswith("multipart/form-data"):
        return _hm_error(415, "expected multipart/form-data")
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > stage.MAX_BYTES + 65536:
        return _hm_error(413, "over the upload limit")
    try:
        form = await request.form()
    except ClientDisconnect:
        return _hm_error(400, "upload interrupted")
    f = form.get("file")
    if not hasattr(f, "read"):
        return _hm_error(400, "no file")
    data = await f.read()
    if len(data) > stage.MAX_BYTES:
        return _hm_error(413, "over the upload limit")
    name = Path(str(form.get("filename") or f.filename or uid)).name or uid
    mime = (f.content_type or "").split(";", 1)[0].strip().lower()
    if mime in ("", "application/octet-stream"):
        mime = routing.sniff(data[:32], name)
    if not Path(name).suffix:
        # The readers go by the suffix, as `ingest`'s share-sheet file.
        name += (".pkpass" if mime.endswith("pkpass") else mimetypes.guess_extension(mime) or "")
    sha = form.get("sha256")
    con = _con()
    try:
        st, out = stage.put(con, STORAGE, account.id, uid, data,
                            sha if isinstance(sha, str) else None, mime, name)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/stage/{uid}")
def hm_stage_get(request: Request, uid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        st, out = stage.get(con, account.id, uid)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.delete("/api/hm/stage/{uid}")
def hm_stage_delete(request: Request, uid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        st, out = stage.delete(con, account.id, uid)
        return Response(status_code=204) if out is None else JSONResponse(out, status_code=st)
    finally:
        con.close()


def _attach(con, account, trip_id: int, rows: list) -> list[tuple[int, bool, Path, str]]:
    """Store each staged file as a document of the trip and mark its stage, in
    the caller's transaction: (document id, already here, stored path, name).
    The store is content-addressed, so a file already filed is that document."""
    out = []
    for row in rows:
        tmp = Path(tempfile.mkdtemp(prefix="hmtrip-stage-"))
        try:
            src = tmp / row["name"]
            src.symlink_to(row["path"])
            doc_id, dup, stored = ingest.store(con, trip_id, src, STORAGE, added_by=account.id,
                                               via="ui", person=feed.person(account), commit=False)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        stage.mark(con, row, f"hm://{sync.APP}/document/{doc_id}")
        out.append((doc_id, dup, stored, row["name"]))
    return out


def _stage_refusal(st: int, bad: dict) -> Response:
    """400/409/410 `{error, stage}` (spec §13 `file` input): nothing written."""
    return JSONResponse(bad, status_code=st)


@app.get("/carry/who")
def carry_who(request: Request) -> Response:
    """Whose carried copy this page may open (static/carry.js). The database is
    named by the account, so another account on the same browser never opens
    the first one's (hmkit blocks/sync.md, "Storage is scoped"). A separate
    answer rather than an attribute on every page: `ui.page` does not know the
    request, and this is one small read per page load, online only."""
    account = _account(request)
    if account is None:
        return JSONResponse({"error": "sign in required"}, status_code=401,
                            headers={"Cache-Control": "no-store"})
    return JSONResponse({"account": str(account.id), "language": account.language or "en"},
                        headers={"Cache-Control": "no-store"})


@app.get("/static/mapzoom.js")
def mapzoom_js() -> Response:
    """Pinch, drag and wheel on the trip map (static/mapzoom.js). A shell asset of
    the worker too, so the carried copy's map zooms with no signal."""
    body = (Path(__file__).parent / "static" / "mapzoom.js").read_text(encoding="utf-8")
    return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/static/carry.js")
def carry_js() -> Response:
    """The carried copy in the browser: the sync walk into IndexedDB, and the
    offline view drawn from it (docs/architecture.md, "The carried copy and the outbox")."""
    body = (Path(__file__).parent / "static" / "carry.js").read_text(encoding="utf-8")
    return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/api/hm/views")
def hm_views(request: Request) -> Response:
    account, err = _routing_person(request)
    return err or JSONResponse(german(views.VIEWS))


@app.get("/api/hm/widgets")
def hm_widgets(request: Request) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    lang = (request.headers.get("accept-language") or "").split(",")[0].split(";")[0].split("-")[0].strip()
    con = _con()
    try:
        return JSONResponse(widgets.cards(con, account, lang or account.language))
    finally:
        con.close()


@app.get("/api/hm/work")
def hm_work(request: Request) -> Response:
    """What `<hm-bar work=...>` polls: the reading in progress, an empty list when idle."""
    account, err = _routing_person(request)
    if err:
        return err
    done, total = work_state()
    if not total:
        return JSONResponse({"work": []})
    t = i18n.translator(account.language)
    return JSONResponse({"work": [{"label": t("workReading"), "done": done, "total": total}]})


@app.get("/api/hm/trips")
def hm_trips(request: Request, q: str = "") -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(views.trip_list(con, account, q))
    finally:
        con.close()


@app.get("/api/hm/trips/{tid}")
def hm_trip(request: Request, tid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.trip_item(con, account, int(tid)) if tid.isdigit() else None
        return JSONResponse(it) if it else _hm_error(404, "no such trip")
    finally:
        con.close()


@app.patch("/api/hm/trips/{tid}")
@_synced("trip", "tid")
async def hm_trip_edit(request: Request, tid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not tid.isdigit():
        return _hm_error(404, "no such trip")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.trip_edit(con, account, int(tid), body)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.post("/api/hm/trips")
@_synced()
async def hm_trip_start(request: Request) -> Response:
    """Start a trip (views entity action `start`, contract 1.16, hmobile#83): 201, the trip."""
    account, err = _routing_person(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.trip_start(con, account, body, date.today())
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/records")
def hm_records(request: Request, after: str | None = None, limit: str = "50",
               q: str = "", trip: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not limit.isdigit():
        return _hm_error(400, "malformed limit")
    con = _con()
    try:
        st, out = views.record_page(con, account, after, int(limit), q, trip)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/records/{rid}")
def hm_record(request: Request, rid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.record_item(con, account, int(rid), _con) if rid.isdigit() else None
        return JSONResponse(it) if it else _hm_error(404, "no such record")
    finally:
        con.close()


@app.get("/api/hm/gaps")
def hm_gaps(request: Request) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(views.gap_list(con, account))
    finally:
        con.close()


@app.post("/api/hm/gaps/{gid}/connect")
@_synced("gap", "gid")
async def hm_gap_connect(request: Request, gid: str) -> Response:
    """`connect`: 200, the fresh trip (the panel's /gaps/connect, records.connect)."""
    return await _hm_gap_remedy(request, gid, views.gap_connect)


@app.post("/api/hm/gaps/{gid}/stay")
@_synced("gap", "gid")
async def hm_gap_stay(request: Request, gid: str) -> Response:
    """`stay`: 200, the fresh trip (the panel's /gaps/stay, records.add_stay)."""
    return await _hm_gap_remedy(request, gid, views.gap_stay)


async def _hm_gap_remedy(request: Request, gid: str, fn) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = fn(con, account, gid, body)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/gaps/{gid}")
def hm_gap(request: Request, gid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.gap_item(con, account, gid)
        return JSONResponse(it) if it else _hm_error(404, "no such gap")
    finally:
        con.close()


@app.patch("/api/hm/gaps/{gid}")
@_synced("gap", "gid")
async def hm_gap_edit(request: Request, gid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.gap_edit(con, account, gid, body)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/documents")
def hm_documents(request: Request, after: str | None = None, limit: str = "50",
                 q: str = "", trip: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not limit.isdigit():
        return _hm_error(400, "malformed limit")
    con = _con()
    try:
        st, out = views.doc_page(con, account, after, int(limit), q, trip)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/documents/{did}")
def hm_document(request: Request, did: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.doc_item(con, account, int(did)) if did.isdigit() else None
        return JSONResponse(it) if it else _hm_error(404, "no such document")
    finally:
        con.close()


@app.delete("/api/hm/documents/{did}")
@_synced("document", "did")
def hm_document_delete(request: Request, did: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not did.isdigit():
        return _hm_error(404, "no such document")
    con = _con()
    try:
        st, out = views.doc_delete(con, account, int(did))
        return Response(status_code=204) if st == 204 else JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/passes")
def hm_passes(request: Request, after: str | None = None, limit: str = "50",
              trip: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not limit.isdigit():
        return _hm_error(400, "malformed limit")
    con = _con()
    try:
        st, out = views.pass_page(con, account, after, int(limit), trip)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/passes/{pid}")
def hm_pass(request: Request, pid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.pass_item(con, account, pid)
        return JSONResponse(it) if it else _hm_error(404, "no such pass")
    finally:
        con.close()


@app.get("/api/hm/photos")
def hm_photos(request: Request, after: str | None = None, limit: str = "50",
              trip: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not limit.isdigit():
        return _hm_error(400, "malformed limit")
    con = _con()
    try:
        st, out = views.photo_page(con, account, after, int(limit), trip)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/photos/{pid}")
def hm_photo(request: Request, pid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.photo_item(con, account, pid)
        return JSONResponse(it) if it else _hm_error(404, "no such photo")
    finally:
        con.close()


@app.delete("/api/hm/photos/{pid}")
@_synced("photo", "pid")
def hm_photo_delete(request: Request, pid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        st, out = views.photo_delete(con, account, pid)
        return Response(status_code=204) if st == 204 else JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/notes")
def hm_notes(request: Request, after: str | None = None, limit: str = "50", q: str = "",
             trip: str | None = None, record: str | None = None) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not limit.isdigit():
        return _hm_error(400, "malformed limit")
    con = _con()
    try:
        st, out = views.note_page(con, account, after, int(limit), q, trip, record)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.get("/api/hm/notes/{nid}")
def hm_note(request: Request, nid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    con = _con()
    try:
        it = views.note_item(con, account, int(nid)) if nid.isdigit() else None
        return JSONResponse(it) if it else _hm_error(404, "no such note")
    finally:
        con.close()


@app.patch("/api/hm/notes/{nid}")
@_synced("note", "nid")
async def hm_note_edit(request: Request, nid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not nid.isdigit():
        return _hm_error(404, "no such note")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.note_edit(con, account, int(nid), body)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.delete("/api/hm/notes/{nid}")
@_synced("note", "nid")
def hm_note_delete(request: Request, nid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not nid.isdigit():
        return _hm_error(404, "no such note")
    con = _con()
    try:
        st, out = views.note_delete(con, account, int(nid))
        return Response(status_code=204) if st == 204 else JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.patch("/api/hm/records/{rid}/{kind}")
@_synced("record", "rid")
async def hm_record_edit(request: Request, rid: str, kind: str) -> Response:
    """`edit-<kind>` (contract 1.28 `when`): 200, the fresh record."""
    account, err = _routing_person(request)
    if err:
        return err
    if not rid.isdigit():
        return _hm_error(404, "no such record")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.record_edit(con, account, int(rid), kind, body, _con)
        if st == 200:
            _places_soon(con)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.post("/api/hm/records/{rid}/proposal")
async def hm_record_proposal(request: Request, rid: str) -> Response:
    """`prepare` of `edit-<kind>` (contract 1.17): `{values, proposals}`, writing nothing.
    The model call runs off the event loop, after the access check."""
    from starlette.concurrency import run_in_threadpool
    account, err = _routing_person(request)
    if err:
        return err
    if not rid.isdigit():
        return _hm_error(404, "no such record")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")

    def run() -> Response:
        con = _con()
        try:
            st, out = views.record_proposal(con, account, int(rid), body)
            return JSONResponse(out, status_code=st)
        finally:
            con.close()
    return await run_in_threadpool(run)


@app.delete("/api/hm/records/{rid}")
@_synced("record", "rid")
def hm_record_delete(request: Request, rid: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not rid.isdigit():
        return _hm_error(404, "no such record")
    con = _con()
    try:
        st, out = views.record_delete(con, account, int(rid))
        return Response(status_code=204) if st == 204 else JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.post("/api/hm/trips/{tid}/records/{kind}")
@_synced()
async def hm_record_create(request: Request, tid: str, kind: str) -> Response:
    """The trip's `book-<kind>`: 200, the fresh trip."""
    account, err = _routing_person(request)
    if err:
        return err
    if not tid.isdigit():
        return _hm_error(404, "no such trip")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        st, out = views.record_create(con, account, int(tid), kind, body)
        if st == 200:
            _places_soon(con)
        return JSONResponse(out, status_code=st)
    finally:
        con.close()


@app.post("/api/hm/trips/{tid}/notes")
@_synced()
async def hm_trip_note(request: Request, tid: str) -> Response:
    """The trip's "Add a note" (views item action `note`): 200, the fresh trip."""
    return await _hm_add_note(request, "trip", tid)


@app.post("/api/hm/records/{rid}/notes")
@_synced()
async def hm_record_note(request: Request, rid: str) -> Response:
    """A record card's "Add a note": 200, the fresh record."""
    return await _hm_add_note(request, "record", rid)


@app.post("/api/hm/trips/{tid}/documents")
@_synced()
async def hm_trip_documents(request: Request, tid: str) -> Response:
    """The trip's "Add documents" (views ADD_DOCS): every staged file becomes a
    document of the trip in one write, then each is read as an upload is. 200,
    the fresh trip; `Location` the first document."""
    account, err = _routing_person(request)
    if err:
        return err
    if not tid.isdigit():
        return _hm_error(404, "no such trip")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    ids = body.get("files") if isinstance(body, dict) and set(body) == {"files"} else None
    if not (isinstance(ids, list) and ids and all(isinstance(x, str) for x in ids)
            and len({x.lower() for x in ids}) == len(ids)):
        return _hm_error(400, "files: a non-empty list of distinct stage ids")
    con = _con()
    try:
        if views.note_target(con, account, "trip", int(tid)) is None:
            return _hm_error(404, "no such trip")
        st, bad, rows = stage.take(con, account.id, ids, routing.ATTACH, stage.MAX_BYTES)
        if st != 200:
            return _stage_refusal(st, bad)
        try:
            docs = _attach(con, account, int(tid), rows)
            con.commit()
        except Exception:
            con.rollback()
            raise
        for row in rows:
            stage.release(row)
        for doc_id, dup, stored, name in docs:
            if not dup:
                _queue("read", int(tid), (doc_id, str(stored), name))
        sync.created("document", docs[0][0])
        return JSONResponse(views.trip_item(con, account, int(tid)))
    finally:
        con.close()


@app.post("/api/hm/trips/{tid}/ai")
@_synced()
async def hm_trip_ai(request: Request, tid: str) -> Response:
    """The trip's "Tell the AI" (views TELL_AI), the page's /ai as an action:
    the text is a note at once and read for bookings, the file is a document
    of the trip read by the model only. Both in one write; one may be absent,
    not both. 200, the fresh trip; `Location` the note, else the document."""
    account, err = _routing_person(request)
    if err:
        return err
    if not tid.isdigit():
        return _hm_error(404, "no such trip")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    if not isinstance(body, dict) or not set(body) <= {"text", "file"}:
        return _hm_error(400, "only text and file")
    text, fid = body.get("text"), body.get("file")
    if not isinstance(text, (str, type(None))) or not isinstance(fid, (str, type(None))):
        return _hm_error(400, "text: a string; file: a stage id")
    text = " ".join((text or "").split())
    if not text and not fid:
        return _hm_error(400, "text or file: at least one")
    con = _con()
    try:
        if views.note_target(con, account, "trip", int(tid)) is None:
            return _hm_error(404, "no such trip")
        st, bad, rows = stage.take(con, account.id, [fid] if fid else [], routing.ATTACH,
                                   stage.MAX_BYTES)
        if st != 200:
            return _stage_refusal(st, bad)
        try:
            docs = _attach(con, account, int(tid), rows)
            note_id = notes_mod.add(con, int(tid), text, commit=False) if text else None
            con.commit()
        except Exception:
            con.rollback()
            raise
        for row in rows:
            stage.release(row)
        if note_id is not None:
            _queue("note", int(tid), (text, note_id))
            sync.created("note", note_id)
        else:
            sync.created("document", docs[0][0])
        for doc_id, dup, stored, name in docs:
            if not dup:
                _queue("read", int(tid), (doc_id, str(stored), name, False))
        return JSONResponse(views.trip_item(con, account, int(tid)))
    finally:
        con.close()


async def _hm_add_note(request: Request, kind: str, id_: str) -> Response:
    account, err = _routing_person(request)
    if err:
        return err
    if not id_.isdigit():
        return _hm_error(404, f"no such {kind}")
    try:
        body = await request.json()
    except ValueError:
        return _hm_error(400, "a JSON object expected")
    con = _con()
    try:
        target = views.note_target(con, account, kind, int(id_))
        if target is None:
            return _hm_error(404, f"no such {kind}")
        text, bad = views.note_body(body)
        if bad:
            return _hm_error(400, bad)
        _file_note(con, target[0], text, target[1])
        it = (views.trip_item(con, account, target[0]) if kind == "trip"
              else views.record_item(con, account, int(id_), _con))
        return JSONResponse(it)
    finally:
        con.close()


@app.get("/api/hm/events")
def hm_events(request: Request, after: str | None = None, limit: int = 200) -> Response:
    claims = _hmc_token_claims(request)
    if claims is None:
        return _hm_error(403 if _account(request) else 401, "the governor's route")
    if claims.get("sub") != sso.GOVERNOR_SUB:
        return _hm_error(403, "the governor's route")
    con = _con()
    try:
        status, body = routing.events(con, after, max(1, min(limit, 1000)))
        if status == 400:
            return _hm_error(400, "not a cursor this app issued")
        if status == 410:
            return _hm_error(410, "older than the events kept; read again without after")
        return JSONResponse(body)
    finally:
        con.close()


# --- people, contract 2.8 (hmkit contract/spec.md §11 `people`, app/travellers.py) ----
#
# HMC's own token only, like the menu: HMC reads the travellers named on trips, shows them on its
# Persons page and answers the operator's buttons with a PUT. A traveller belongs to no trip's
# members, so no person's token is a way in.

@app.get("/api/hm/people")
def hm_people(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(travellers.document(con))
    finally:
        con.close()


@app.put("/api/hm/people/{ident}")
async def hm_people_put(request: Request, ident: str) -> Response:
    err = _governor(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = None
    con = _con()
    try:
        status, out = travellers.update(con, ident, body)
        if status == 200:
            print(f"[people] {ident} by {_actor(request)}: {sorted(body)}", flush=True)
        return JSONResponse(out, status_code=status)
    finally:
        con.close()


# --- metrics --------------------------------------------------------------
#
# WHAT THIS ENDPOINT GIVES AWAY, and why the gate is not `_client_ip()`.
# It reports how many trips and travellers exist, how much storage is used and
# how often sign-ins fail. That is fine for a Prometheus on the LAN and not fine
# on the open internet — and this app is published through a tunnel, so the
# internet reaches it.
#
# `_client_ip()` returns the LEFTMOST `X-Forwarded-For` entry, which is right
# for banning (it is the address Cloudflare says the request came from) and
# WRONG for an authorisation gate: a caller can send their own X-Forwarded-For
# header, and Cloudflare APPENDS to it rather than replacing it. `X-Forwarded-For:
# 127.0.0.1` from anywhere on the internet would have opened this route.
#
# So the gate reads EVERY address the request carries — `CF-Connecting-IP`,
# every entry in the chain, and the socket peer — and admits the caller only if
# none of them is globally routable. An attacker can add entries; they cannot
# remove the real one the edge appends. `is_global` is also the right question:
# `is_private` looks equivalent and is not, being false for the documentation
# ranges, so a gate built on it would admit anything from a reserved block.
METRICS_TOKEN = os.environ.get("HMTRIP_METRICS_TOKEN", "")


def _metrics_allowed(request: Request) -> bool:
    import hmac
    import ipaddress
    seen = []
    if request.client:
        seen.append(request.client.host)
    seen.append(request.headers.get("cf-connecting-ip", ""))
    seen += request.headers.get("x-forwarded-for", "").split(",")
    local = True
    for raw in seen:
        try:
            addr = ipaddress.ip_address(raw.strip())
        except ValueError:
            continue          # a header we cannot parse decides nothing
        if addr.is_global:
            local = False
            break
    # A request that arrived through the tunnel carries CF-Connecting-IP, which
    # Cloudflare sets itself and a client cannot forge. Its presence alone means
    # WAN, whatever the addresses say.
    if request.headers.get("cf-connecting-ip"):
        local = False
    if local:
        return True
    if METRICS_TOKEN:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        # Constant time: a secret compared on a public endpoint.
        return bool(token) and hmac.compare_digest(token, METRICS_TOKEN)
    return False


@app.get("/metrics")
def metrics_route(request: Request) -> Response:
    """Prometheus text format, for a private caller.

    404 rather than 401 when refused: an authentication prompt confirms there is
    a metrics endpoint here worth coming back for.
    """
    if not _metrics_allowed(request):
        return PlainTextResponse("not found", 404)
    depth, oldest = queue_state()
    con = _con()
    try:
        body = metrics.render(con, STORAGE, VERSION,
                              queue_depth=depth, queue_oldest=oldest)
    finally:
        con.close()
    # `version=0.0.4` is the content type Prometheus expects; without it the
    # scrape still works and a browser downloads the file instead of showing it.
    return PlainTextResponse(
        body, media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"})


# --- trip view ------------------------------------------------------------

@app.get("/")
def index(request: Request, trip: int | None = None, msg: str = "", attention: int = 0,
          view: str = "timeline", kind: str = "", day: str = "", order: str = "") -> Response:
    """The open trip, in the section `view` names (app/trip_page.py)."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        visible = accounts.trips_for(con, account)
        # An explicitly requested trip is answered before the empty-list case,
        # so the answer does not depend on how many OTHER trips you happen to
        # have. Otherwise a user with none got a friendly 200 for someone else's
        # trip while a user with one got 404 for the same request.
        if trip is not None and _trip_or_none(con, account, trip) is None:
            return PlainTextResponse("no such trip", 404)
        # NO ACTIVE TRIP IS A SCREEN, NOT A FALLBACK. Asked for on 2026-08-29
        # for the case that produces it most often — archiving the last one —
        # and it replaces two worse behaviours that were already here: an
        # admin with no trips had one CREATED FOR THEM, silently, named after
        # the month, by a GET; and an account whose trips were all archived
        # landed on the most recent archived one, greyed out, as if that were
        # still where they lived.
        #
        # An archived trip asked for BY NAME still opens: you go there to read
        # it or to bring it back. This is only about where you land when you
        # have not said.
        active = [r for r in visible if not r["archived"]]
        if trip is None and not active:
            # The flash comes with it: this screen is usually arrived at by
            # archiving the last trip, and "Trip archived" is the confirmation
            # that used to be the greyed-out page itself.
            t = i18n.translator(account.language)
            head = bars.bars(visible, 0, account, t,
                             options=bars.menu("opts", "options", t("viewOptions"),
                                               bars.link(t("archivedTrips"), url("/archived")))
                             if visible else "")
            return HTMLResponse(ui.page("HMTrip", head + ui.start_screen(
                account, t, archived_count=len(visible), msg=msg)))
        if trip is None:
            # The next trip first, as in the strip.
            active = bars.in_order(active, trip_page.spans_of(con, active), date.today())
        trip_id = trip or active[0]["id"]
        row = _trip_or_none(con, account, trip_id)
        if row is None:
            return PlainTextResponse("no such trip", 404)

        if attention:
            # A link from before the warnings stood in their days (a push, a bookmark) opens the first one.
            return RedirectResponse(bars.section_url(trip_id, extra=(f"&msg={_q(msg)}" if msg else "") + "#g1"), 303)
        section = view if view in dict(bars.SECTIONS) else "timeline"
        return HTMLResponse(trip_page.render(
            con, _con, account, visible, row, section=section, kind=kind, day=day, order=order, msg=msg,
            pending=pending_for(trip_id)))
    finally:
        con.close()


@app.get("/pending")
def pending_route(request: Request, trip: int) -> Response:
    """How many documents of this trip are still being read.

    Exists because the answer arrives LATER than the page: an upload returns as
    soon as the bytes are stored, extraction runs on a worker thread, and the
    page said "4 items · 3 processing…" for as long as you were willing to look
    at it. Nothing was broken and nothing said so.

    Deliberately tiny and deliberately uncached — it is a liveness question, so
    a cached answer is a wrong answer (the same reason `/ping` is excluded from
    the service worker).
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    con.close()
    return JSONResponse({"pending": pending_for(trip)},
                        headers={"Cache-Control": "no-store"})


@app.get("/search")
def search_route(request: Request, trip: int, q: str = "") -> Response:
    """Look something up in this trip: its bookings, the text inside its files, its notes.

    A GET, so a search is a URL that can be kept or sent; the field in the bars asks for the same page as
    the person types (static/bars.js). No model is involved. `/ask` is the other job.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        row = _trip_or_none(con, account, trip)
        return HTMLResponse(trip_page.render(con, _con, account, accounts.trips_for(con, account), row, q=q))
    finally:
        con.close()


@app.get("/ask")
def ask_route(request: Request, trip: int, q: str = "") -> Response:
    """Ask the model a question about the trip: a page of its own, from Tools.

    Not the search field: it is a round trip to a model that can be fluently wrong, which is the wrong
    default for "which file said Málaga".
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        from . import ask as ask_mod
        t = i18n.translator(account.language)
        name = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()["name"]
        text = ""
        if q.strip():
            found = ask_mod.answer(con, trip, q, provider=purposes.provider(con, "ai_ask")[0], lang=t.code)
            text = found.text or t("noAnswer")
            if found.refs and found.source != "fields":
                text = f"{text}\n\n{t('askedAbout', refs=', '.join(found.refs))}"
        head = bars.bars(accounts.trips_for(con, account), trip, account, t, back=url(f"/?trip={trip}"),
                         title=t("askAi"), context=name)
        body = (f'<main><form method="get" action="{url("/ask")}" class="row askrow">'
                f'<input type="hidden" name="trip" value="{trip}">'
                f'<input type="text" name="q" value="{escape(q)}" placeholder="{escape(t("askPlaceholder"))}" '
                f'aria-label="{escape(t("askAi"))}"><button>{escape(t("ask"))}</button></form>'
                f'<p class="sub">{escape(t("askHint"))}</p>'
                + (f'<div class="answer">{escape(text)}</div>' if text else "") + "</main>")
        return HTMLResponse(ui.page(f"{name} — {t('askAi')}", head + body, cls="sub-page"))
    finally:
        con.close()


@app.get("/archived")
def archived_trips(request: Request) -> Response:
    """The trips put away, from the view options. Each opens as it was."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        t = i18n.translator(account.language)
        visible = accounts.trips_for(con, account)
        away = [r for r in visible if r["archived"]]
        spans = trip_page.spans_of(con, away)
        rows = "".join(ui.file_row(url(f"/?trip={r['id']}"), "archive", r["name"],
                                   _years(t, spans[r["id"]])) for r in bars.in_order(away, spans, date.today()))
        body = f'<main><div class="rows">{rows}</div>' if rows else f'<main><p class="empty">{escape(t("noneArchived"))}</p>'
        return HTMLResponse(ui.page(f"HMTrip — {t('archivedTrips')}",
                                    bars.bars(visible, 0, account, t, back=url("/"), title=t("archivedTrips"))
                                    + body + "</main>", cls="sub-page"))
    finally:
        con.close()


def _years(t, span) -> str:
    return "" if span is None else f"{bars.day_span(t, *span)}" + (
        f" {span[1].year}" if span[0].year == span[1].year else "")


@app.get("/ignored")
def ignored_warnings(request: Request, trip: int) -> Response:
    """The warnings somebody decided to live with, in full, each with the way back: what an Ignore button
    hides must stay findable."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        name = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()["name"]
        _gaps, ignored = timeline.split_gaps(con, trip, timeline.build(con, trip))
        blocks = "".join(ui.ignored_block(g, trip, t) for g in ignored)
        return HTMLResponse(ui.page(
            f"{name} — {t('ignoredGaps')}",
            bars.bars(accounts.trips_for(con, account), trip, account, t, back=url(f"/?trip={trip}"),
                      title=t("ignoredGaps"), context=name)
            + f'<main><p class="sub">{escape(t("ignoredHint"))}</p>{blocks}</main>', cls="sub-page"))
    finally:
        con.close()


# --- writes ---------------------------------------------------------------

# Documents go up the same way photographs do: one request per file, real
# progress, and the "already here" answer BEFORE the bytes. The photo path
# learned this from a phone on hotel wifi (the edge refuses a body over 100 MB
# and cuts anything slower than ~100s) and the document path never did, so the
# older of the two buttons on the same page was the worse one.
MAX_UPLOAD_BYTES = stage.MAX_BYTES


@app.post("/upload")
async def upload(request: Request, trip: int) -> Response:
    """Take documents. JSON per file when asked, a redirect for the plain form."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    wants_json = "application/json" in (request.headers.get("accept") or "")
    try:
        t = i18n.translator(account.language)
        form = await request.form()
        files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
        queued, problem = 0, ""
        for upload_file in files:
            data = await upload_file.read()
            if len(data) > MAX_UPLOAD_BYTES:
                problem = t("photoTooBig", name=upload_file.filename,
                            mb=len(data) // (1 << 20))
                break
            tmp = Path(tempfile.mkdtemp(prefix="hmtrip-")) / Path(upload_file.filename).name
            tmp.write_bytes(data)
            _queue("file", trip, (str(tmp), account.id))
            queued += 1
        msg = problem or t("filesQueued", n=queued)
        if wants_json:
            return JSONResponse({"ok": not problem, "added": queued,
                                 "duplicate": 0, "error": problem},
                                status_code=200 if not problem else 400)
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(msg)}"), 303)
    except ClientDisconnect:
        if wants_json:
            return JSONResponse({"ok": False, "added": 0, "duplicate": 0,
                                 "error": "upload interrupted"}, status_code=408)
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('uploadInterrupted'))}"), 303)
    finally:
        con.close()


@app.post("/documents/known")
async def documents_known(request: Request, trip: int) -> Response:
    """Which of these documents does the trip already hold?

    The store is content-addressed, so this is one index lookup per digest —
    and it means a re-drop of the same folder says "already here" instead of
    sending it all again over a phone's uplink.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        payload = await request.json()
        files = [f for f in (payload.get("files") or []) if isinstance(f, dict)][:500]
        digests = {str(f.get("sha256") or ""): i for i, f in enumerate(files)}
        digests.pop("", None)
        if not digests:
            return JSONResponse({"known": []})
        marks = ",".join("?" * len(digests))
        rows = con.execute(
            f"SELECT sha256 FROM documents WHERE trip_id=? AND sha256 IN ({marks})",
            (trip, *digests)).fetchall()
        return JSONResponse({"known": sorted(digests[r["sha256"]] for r in rows)})
    finally:
        con.close()


@app.post("/ai")
async def ai_note(request: Request, trip: int) -> Response:
    """Tell the app where you are going, in your own words, with anything you have.

    The other two ways in are shaped by the document: `+✈️🚝🏨` takes a booking
    and reads it deterministically first, and a note is a note. This one is for
    what neither covers — "we are in Lisbon 3–7 October, staying at my sister's"
    plus a photograph of a handwritten address — so the text and the file are
    ONE submission and both go straight to the model.

    `machine=False` on the file: kitinerary has nothing to say about a snapshot
    of a chat, and running it anyway costs a subprocess and files an `empty`
    extraction that reads like a failure in the log. Values still enter as path
    `llm`, so precedence is unchanged and a barcode reading of the same booking
    later still outranks them.

    The text is stored as a note the moment it arrives, exactly like /note: a
    person's sentence must not depend on a model finishing, or being reachable.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        form = await request.form()
        text = " ".join(str(form.get("text") or "").split())
        upload_file = form.get("file")
        has_file = bool(getattr(upload_file, "filename", ""))
        if not text and not has_file:
            return RedirectResponse(url(f"/?trip={trip}"), 303)

        queued = 0
        if text:
            note_id = notes_mod.add(con, trip, text)
            _queue("note", trip, (text, note_id))
            queued += 1
        if has_file:
            data = await upload_file.read()
            if len(data) > MAX_UPLOAD_BYTES:
                return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('photoTooBig', name=upload_file.filename, mb=len(data) // (1 << 20)))}"),
                    303)
            tmp = Path(tempfile.mkdtemp(prefix="hmtrip-")) / Path(upload_file.filename).name
            tmp.write_bytes(data)
            _queue("aifile", trip, (str(tmp), account.id))
            queued += 1
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('aiQueued', n=queued))}"), 303)
    finally:
        con.close()


def _file_note(con, trip: int, text: str, item: int | None) -> int:
    """The one way a note is written, from the page and from the views API.

    A note attached to a record is about that record, not a booking waiting to
    be discovered: running an extractor over it would file "the door sticks"
    as an item. A trip-wide one is read for bookings afterwards.
    """
    note_id = notes_mod.add(con, trip, text, item)
    sync.created("note", note_id)
    if item is None:
        _queue("note", trip, (text, note_id))
    return note_id


@app.post("/note")
def note(request: Request, trip: int, body: str = Form(""),
         item: int = Form(0)) -> Response:
    """Write a note. It is saved NOW and read for bookings afterwards.

    It used to be queued and only appear once an extractor had finished with
    it, which made typing "the door sticks" feel like submitting a form to an
    office. A note is a note; the extraction is a bonus.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        text = body.strip()
        if not text:
            return RedirectResponse(url(f"/?trip={trip}"), 303)
        if item and con.execute("SELECT 1 FROM items WHERE id=? AND trip_id=?",
                                (item, trip)).fetchone() is None:
            return PlainTextResponse("not found", 404)
        _file_note(con, trip, text, item or None)
    finally:
        con.close()
    return RedirectResponse(url(f"/?trip={trip}&msg={t('noteSaved')}"), 303)


@app.post("/notes/{note_id}")
def note_edit(request: Request, note_id: int, trip: int = Form(...),
              body: str = Form(""), delete: str = Form("")) -> Response:
    """Rewrite or remove a note. An emptied box deletes it."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        row = notes_mod.get(con, note_id)
        if row is None or row["trip_id"] != trip:
            return PlainTextResponse("not found", 404)
        t = i18n.translator(account.language)
        if delete:
            notes_mod.delete(con, note_id)
            return RedirectResponse(url(f"/?trip={trip}&msg={t('noteDeleted')}"), 303)
        notes_mod.edit(con, note_id, body)
        return RedirectResponse(url(f"/?trip={trip}&msg={t('noteSaved')}"), 303)
    finally:
        con.close()


@app.post("/items")
def add_item(request: Request, trip: int, kind: str = Form("activity"),
             title_field: str = Form(""), start_local: str = Form(""),
             end_local: str = Form(""), persons: str = Form("")) -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        if kind not in KINDS:
            return PlainTextResponse("unknown kind", 400)
        fields = {"place_name" if kind != "transport" else "number": title_field}
        if start_local.strip():
            fields["start_local"] = start_local.strip()
        if end_local.strip():
            fields["end_local"] = end_local.strip()
        names = [p.strip() for p in persons.split(",") if p.strip()]
        if names:
            fields["persons"] = names
        records.create(con, trip, kind, fields)
        _places_soon(con)
        return RedirectResponse(url(f"/?trip={trip}&msg=Added"), 303)
    finally:
        con.close()


# The edit form's fields per kind, shared with the phone API (records.py).
EDITABLE = records.EDITABLE


@app.get("/items/{item_id}/edit")
def edit_item_form(request: Request, item_id: int) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if row is None or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        resolved = reconcile.resolve(con, item_id)
        conflicts = reconcile.conflicts(con, item_id)

        t = i18n.translator(account.language)
        fields_html = []
        for name in EDITABLE.get(row["kind"], EDITABLE["activity"]):
            spec = FIELDS.get(name, {})
            current = resolved.get(name, {})
            value = "" if current.get("value") is None else str(current["value"])
            source = current.get("path", "")
            note = f' <span class="dim">from {escape(source)}</span>' if source else ""
            # Where the paths disagreed, show the alternatives: this is the one
            # place a person can settle it, and hiding it wastes the provenance
            # the whole storage model exists to keep.
            if name in conflicts:
                others = ", ".join(
                    f"{escape(str(c['value']))} ({escape(c['path'])})"
                    for c in conflicts[name] if str(c["value"]) != value)
                if others:
                    note += f' <span class="dim">· also seen: {others}</span>'
            fields_html.append(
                f'<p><label>{escape(name.replace("_", " "))}{note}<br>'
                + ui.field_input(name, value,
                                 placeholder=str(spec.get("desc", ""))[:60])
                + '</label></p>')

        travellers = ", ".join(t["name"] for t in people.for_item(con, item_id) if t["name"])
        body = f"""{bars.bars(accounts.trips_for(con, account), row["trip_id"], account, t,
                              back=url(f"/?trip={row['trip_id']}#i{item_id}"), title=t("editTitle"),
                              context=row["ref"] or "")}<main>
        <p class="sub">Your change wins over anything the extractors found, and
        survives a re-import.</p>
        <form method="post" action="{url(f'/items/{item_id}/edit')}">
        {''.join(fields_html)}
        <p><label>who <span class="dim">comma separated</span><br>
        <input type="text" name="_persons" value="{escape(travellers)}"></label></p>
        <button>Save</button>
        <a href="{url(f'/?trip={row['trip_id']}')}" style="margin-left:.8rem">Cancel</a>
        </form></main>"""
        return HTMLResponse(ui.page("HMTrip — edit", body))
    finally:
        con.close()


@app.post("/items/{item_id}/edit")
async def edit_item_save(request: Request, item_id: int) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if row is None or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        form = await request.form()
        names = [n.strip() for n in str(form.get("_persons", "")).split(",") if n.strip()]
        changed, renamed = records.edit(
            con, item_id, {n: form[n] for n in EDITABLE.get(row["kind"], EDITABLE["activity"])
                           if n in form}, names)
        _places_soon(con)
        t = i18n.translator(account.language)
        handle = renamed or row["ref"] or ""
        note = t("saved", ref=handle, n=changed)
        if renamed:
            note = t("renamedTo", old=row["ref"] or "", new=renamed)
        return RedirectResponse(url(f"/?trip={row['trip_id']}&msg={note}"), 303)
    finally:
        con.close()


@app.post("/items/{item_id}/delete")
def delete_item(request: Request, item_id: int) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT trip_id, ref FROM items WHERE id=?", (item_id,)).fetchone()
        if row is None or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        records.delete(con, item_id)
        return RedirectResponse(url(f"/?trip={row['trip_id']}&msg=Deleted {row['ref'] or ''}"), 303)
    finally:
        con.close()


@app.post("/gaps/connect")
def connect_gap(request: Request, trip: int, from_item: int = Form(...),
                to_item: int = Form(...), mode: str = Form("")) -> Response:
    """Fill a break in the journey with whatever the person says it was.

    Deliberately dumb: it takes the arrival of one leg and the departure of the
    next and records the stated mode between them. No routing and no guessing —
    every change here is human-driven, and the tool's job is to notice the hole
    rather than to fill it on its own.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        # The phone's `connect` action calls the same function (views.gap_connect).
        records.connect(con, trip, from_item, to_item, mode)
        return RedirectResponse(url(f"/?trip={trip}&msg=Connected"), 303)
    finally:
        con.close()


@app.post("/gaps/ignore")
def ignore_gap(request: Request, trip: int, key: str = Form(...)) -> Response:
    """Decide to live with a warning.

    The third answer, beside "import the document" and "say what it was", and
    the only honest one for a hole that is not a mistake: a night in a friend's
    spare room has no booking and never will. Without it the count only ever
    goes up, and a warning nobody can answer teaches people to ignore the
    whole panel — which costs the warnings that ARE real.

    Keyed to the fact rather than to a row (`timeline.Gap.key`), so a gap whose
    dates change is a different gap and comes back.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        timeline.ignore(con, trip, key.strip())
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('gapIgnored'))}"), 303)
    finally:
        con.close()


@app.post("/gaps/restore")
def restore_gap(request: Request, trip: int, key: str = Form(...)) -> Response:
    """Take it back off the pile. No confirmation: it only ever shows something."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        timeline.restore(con, trip, key.strip())
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('gapRestored'))}#g1"), 303)
    finally:
        con.close()


@app.post("/gaps/stay")
def add_stay(request: Request, trip: int, start: str = Form(""), end: str = Form(""),
             place: str = Form("")) -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        records.add_stay(con, trip, start, end, place)
        return RedirectResponse(url(f"/?trip={trip}&msg=Stay added"), 303)
    finally:
        con.close()


@app.post("/people/{ident}")
def people_edit(request: Request, ident: str, name: str = Form(None),
                handle: str = Form(None), state: str = Form(None)) -> Response:
    """The Persons fold's forms: a local name, Same as, Not a person and its undo.

    One route, the fields that were sent. It is the contract's `PUT people/<id>` (app/travellers.py)
    from a page, administrators only; adding to the household is HMC's page, linked from the fold."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    if not account.is_admin:
        return PlainTextResponse("administrators only", 403)
    body = {k: v.strip() for k, v in (("name", name), ("handle", handle), ("state", state))
            if v is not None and (k == "name" or v.strip())}
    t = i18n.translator(account.language)
    con = _con()
    try:
        status, out = travellers.update(con, ident, body) if body else (200, {})
    finally:
        con.close()
    note = t("peopleSaved") if status == 200 else t("peopleRefused") + ": " + str(out.get("error"))
    return RedirectResponse(url(f"/settings?open=people&msg={_q(note)}"), 303)


# --- trips ----------------------------------------------------------------

def _set_archived(request: Request, trip_id: int, archived: bool, back: str) -> Response:
    account, con, err = _require_trip(request, trip_id)
    if err:
        return err
    try:
        trips.set_archived(con, trip_id, archived)
        word = "archived" if archived else "un-archived"
        if not archived:
            # It just came back. You are looking at it for a reason.
            return RedirectResponse(url(f"/?trip={trip_id}&msg=Trip {word}"), 303)
        # ARCHIVING MOVES YOU ON. It used to leave you
        # on the trip you had just put away, greyed out, on the theory that
        # seeing it greyed out was the confirmation. But archiving is the last
        # thing you do to a trip, so that left the app parked on the one trip
        # nothing more will happen to — and the next document you file goes to
        # a different one. The flash message is the confirmation; the screen
        # should be wherever you actually are now.
        #
        # `trips_for` orders archived last and newest first, so the first row
        # that is still active IS the next one. With none left the trip page
        # would fall back to the archived list, which is the state the start
        # screen exists for.
        nxt = next((r["id"] for r in accounts.trips_for(con, account)
                    if not r["archived"]), None)
        if nxt is None:
            return RedirectResponse(url(f"/?msg=Trip {word}"), 303)
        return RedirectResponse(url(f"/?trip={nxt}&msg=Trip {word}"), 303)
    finally:
        con.close()


@app.post("/trips/{trip_id}/archive")
def archive_trip(request: Request, trip_id: int, back: str = Form("")) -> Response:
    return _set_archived(request, trip_id, True, back)


@app.post("/trips/{trip_id}/unarchive")
def unarchive_trip(request: Request, trip_id: int, back: str = Form("")) -> Response:
    return _set_archived(request, trip_id, False, back)


@app.get("/trips/{trip_id}/delete")
def delete_trip_confirm(request: Request, trip_id: int) -> Response:
    """The question before a trip is deleted, as a page of its own.

    A page rather than a dialog in the settings list: it says what will be
    lost, in numbers, and it works with JavaScript off (hmtrip#100).
    """
    account, con, err = _require_trip(request, trip_id)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        n = lambda q: con.execute(q, (trip_id,)).fetchone()[0]  # noqa: E731
        explains = t("deleteTripExplains",
                     items=n("SELECT count(*) FROM items WHERE trip_id=?"),
                     files=n("SELECT count(*) FROM documents WHERE trip_id=?"),
                     photos=n("SELECT count(*) FROM album_assets "
                              "WHERE trip_id=? AND stored_path IS NOT NULL"))
        body = f"""{bars.bars(accounts.trips_for(con, account), trip_id, account, t,
                              back=url(f"/?trip={trip_id}"), title=t("deleteTrip"), context=row["name"])}<main>
        <h2>{escape(t("deleteTripQuestion", name=row["name"]))}</h2>
        <p class="sub">{escape(explains)}</p>
        <div class="bar">
        <form method="post" action="{url(f"/trips/{trip_id}/delete")}">
        <button class="ghost danger">{escape(t("deleteTrip"))}</button></form>
        <a class="btn ghost" href="{url(f"/?trip={trip_id}")}">{escape(t("cancel"))}</a>
        </div></main>"""
        return HTMLResponse(ui.page(f"HMTrip — {t('deleteTrip')}",
                                    body, cls="sub-page"))
    finally:
        con.close()


@app.post("/trips/{trip_id}/delete")
def delete_trip(request: Request, trip_id: int) -> Response:
    """Delete a trip with its documents, notes, records and local photos
    (`trips.delete`). Whoever may archive a trip may delete it: a trip has
    members, not an owner, and archive is the same "this trip is over"."""
    account, con, err = _require_trip(request, trip_id)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        trips.delete(con, trip_id, photos.PHOTOS_DIR, via="ui", person=feed.person(account))
        return RedirectResponse(url(f"/settings?open=trips&msg={_q(t('tripDeleted'))}"), 303)
    finally:
        con.close()


@app.post("/trips/new")
def new_trip(request: Request, name: str = Form("")) -> Response:
    """Start a trip.

    There was no way to do this. A trip appeared by itself the first time an
    administrator opened the app with none, named after the month, and after
    that the only trips that could exist were the ones already there — so a
    household with "August 2026 Spain" could not begin "December 2026 Vienna"
    at all. Found by the operator asking how to create one.

    The creator is added to it, because a trip nobody is on is invisible to
    everybody including whoever just made it.
    """
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        t = i18n.translator(account.language)
        trip_id = trips.start(con, account.id, name, date.today())
        if trip_id is None:
            return RedirectResponse(url(f"/settings?open=trips&msg={_q(t('nameTaken'))}"), 303)
        return RedirectResponse(url(f"/?trip={trip_id}&msg={_q(t('tripCreated'))}"), 303)
    finally:
        con.close()


@app.get("/deals")
def deals_page(request: Request, msg: str = "") -> Response:
    """The Deals page (hmtrip#128): offers from the travel feeds, filtered by the
    model's labels and the household's school holidays and airports."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        t = i18n.translator(settings_store.value("language") or account.language)
        filters = deals.filters_from(request.query_params, deals.saved_filters(con, account.id))
        if request.query_params.get("f"):
            deals.remember(con, account.id, filters)
        on = deals.enabled(con)
        rows = deals.listing(con, account.id, filters, deals.household_day(con),
                             fetch_holidays=DEALS_ON and on) if on else []
        where = deals.context(con)
        body = (bars.bars(accounts.trips_for(con, account), 0, account, t, back=url("/"), title=t("deals"))
                + ui.deals_main(rows, filters, where, t, msg=msg, on=on,
                                admin=account.is_admin,
                                shown=deals.shown(request.query_params.get("n"))))
        return HTMLResponse(ui.page("HMTrip — " + t("deals"), body, cls="sub-page"))
    finally:
        con.close()


@app.post("/deals/{deal_id}/dismiss")
def deal_dismiss(request: Request, deal_id: int, back: str = Form("")) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        if not deals.dismiss(con, account.id, deal_id):
            return PlainTextResponse("no such deal", 404)
        return RedirectResponse(url("/deals" + _deals_back(back)), 303)
    finally:
        con.close()


def _deals_back(back: str) -> str:
    """The filter query the person came from, so acting on one deal does not
    reset what they had ticked. Re-built from the page's own keys, so nothing
    else rides along in the redirect."""
    params = dict(parse_qsl(back.lstrip("?")))
    return "?" + deals.query(deals.filters_from(params), deals.shown(params.get("n"))) if params.get("f") else ""


def _month(value: str) -> date | None:
    try:
        return date.fromisoformat(f"{value[:7]}-01") if value else None
    except ValueError:
        return None


@app.get("/deals/{deal_id}/add")
def deal_add_form(request: Request, deal_id: int, back: str = "") -> Response:
    """What the deal does not say: the month and the country of the trip it
    goes into, asked with what the model found already filled in."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = deals.get(con, deal_id)
        if not row:
            return PlainTextResponse("no such deal", 404)
        t = i18n.translator(account.language)
        body = (bars.bars(accounts.trips_for(con, account), 0, account, t, back=url("/deals"), title=t("dealAdd"))
                + ui.deal_add_main(row, t, back=_deals_back(back)))
        return HTMLResponse(ui.page("HMTrip — " + t("dealAdd"), body, cls="sub-page"))
    finally:
        con.close()


@app.post("/deals/{deal_id}/add")
def deal_add(request: Request, deal_id: int, month: str = Form(""),
             country: str = Form(""), back: str = Form("")) -> Response:
    """Into the trip of the deal's month and country, started when there is
    none. A month or country missing asks for it instead of guessing."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = deals.get(con, deal_id)
        if not row:
            return PlainTextResponse("no such deal", 404)
        when = _month(month) or _month(row["start"] or "")
        where = " ".join(country.split()) or (row["country"] or "")
        if not when or not where:
            return RedirectResponse(
                url(f"/deals/{deal_id}/add?back={_q(_deals_back(back))}"), 303)
        trip_id = deals.add(con, account.id, deal_id, when, where)
        t = i18n.translator(account.language)
        return RedirectResponse(url(f"/?trip={trip_id}&msg={_q(t('dealAdded'))}"), 303)
    finally:
        con.close()


@app.post("/trips/{trip_id}/rename")
def rename_trip(request: Request, trip_id: int, name: str = Form(""),
                back: str = Form("")) -> Response:
    account, con, err = _require_trip(request, trip_id)
    if err:
        return err
    try:
        ok = trips.rename(con, trip_id, name)
        # Names are unique because `trips.create()` looks a trip up by name
        # before making one — a clash would make the next import ambiguous.
        msg = "trip renamed" if ok else "that name is empty or already taken"
        if back == "settings":
            return RedirectResponse(url(f"/settings?open=trips&msg={msg}"), 303)
        return RedirectResponse(url(f"/?trip={trip_id}&msg={msg}"), 303)
    finally:
        con.close()


# --- files ----------------------------------------------------------------

@app.get("/files/{doc_id}")
def original(request: Request, doc_id: int) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        if not Path(row["stored_path"]).exists():
            return PlainTextResponse("not found", 404)
        name = row["filename"]
        # A wallet pass gets its real media type, so iOS offers "Add to Apple
        # Wallet" from the timeline instead of downloading an opaque zip.
        if name.lower().endswith(".pkpass"):
            return FileResponse(row["stored_path"], filename=name,
                                media_type="application/vnd.apple.pkpass")
        return FileResponse(row["stored_path"], filename=name)
    finally:
        con.close()


@app.get("/files/{doc_id}/view")
def view_file(request: Request, doc_id: int) -> Response:
    """A document read INSIDE the app, with the way back still on screen.

    The report: *"there is no back button when opening a PDF from the app. One
    can swipe back, but it's not very intuitive."* Correct, and unfixable by
    styling — the browser's PDF viewer takes the whole screen, and an installed
    PWA has no address bar to escape it with. The only fix is to not leave: the
    pages are rendered to pictures and shown in one of our own pages, which has
    the top bar, the drawer and a real `href` Back link (hmkit design/webapp.md
    — Back is an `href`, never `history.back()`, so it works from a shared URL
    and with JavaScript off).

    Back goes to the RECORD, not to the top of the trip. A document is opened
    from a card, and coming back to a page of forty records scrolled to the top
    is a second way of losing your place. `#i<item>` lands on it and `:target`
    colours it, which is the same machinery a search hit uses.
    """
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        trip_id = row["trip_id"]
        t = i18n.translator(account.language)
        trip = con.execute("SELECT name FROM trips WHERE id=?", (trip_id,)).fetchone()
        item = con.execute("SELECT item_id FROM item_documents WHERE document_id=? "
                           "ORDER BY item_id LIMIT 1", (doc_id,)).fetchone()
        back = url(f"/?trip={trip_id}") + (f"#i{item['item_id']}" if item else "")
        stored = Path(row["stored_path"])
        note = ""
        if not stored.exists():
            count, note = 0, t("documentMissing")
        else:
            count = pages.count_for(con, row)
        body = [bars.bars(accounts.trips_for(con, account), trip_id, account, t,
                          back=back, title=row["filename"], context=trip["name"]),
                "<main>",
                ui.document_view(doc_id, row["filename"], count, t, note=note),
                "</main>"]
        return HTMLResponse(ui.page(row["filename"],
                                    "".join(body), cls="sub-page"))
    finally:
        con.close()


@app.get("/files/{doc_id}/barcode.png")
def pass_barcode(request: Request, doc_id: int) -> Response:
    """A wallet pass's barcode as a PNG (hmtrip#144): the `symbol` of a `pass`.

    A raster, because the phone's image loader cannot decode the page's SVG,
    and an authenticated route of its own like the page images, because the
    pass belongs to its trip's people. Black modules on white with the quiet
    zone drawn in (`passcards.png`); 404 for a document that is not a pass or
    whose symbology is not drawn, never a code made up for it.
    """
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row or not accounts.may_access(con, account, row["trip_id"]) \
                or not row["filename"].lower().endswith(".pkpass"):
            return PlainTextResponse("not found", 404)
        made = passcards.symbol(Path(row["stored_path"]))
        if made is None:
            return PlainTextResponse("not found", 404)
        return Response(made, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=86400"})
    finally:
        con.close()


@app.get("/files/{doc_id}/page/{page}.jpg")
def file_page(request: Request, doc_id: int, page: int) -> Response:
    """One rendered page. Made on demand, kept, and named with its version.

    `immutable`: the URL carries the document, the page and — through
    `pages.VERSION` in the cached filename — how the pixels were made, so the
    only way this bytes change is a redeploy that changes the version, and a
    conditional request for every page of every document read twice is a round
    trip nobody needs on a hotel wifi.
    """
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        row = con.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row or not accounts.may_access(con, account, row["trip_id"]):
            return PlainTextResponse("not found", 404)
        made = pages.render(Path(row["stored_path"]), doc_id, page)
        if made is None:
            return PlainTextResponse("not found", 404)
        return FileResponse(made, media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=31536000, immutable"})
    finally:
        con.close()


# --- photos ---------------------------------------------------------------
#
# The gallery is an Immich album seen through hmtrip, and the reasoning behind
# that split lives in `app/immich.py`. Two rules bind these routes:
#
# * **Every byte is proxied.** Immich is LAN-only and stays that way, so a
#   phone abroad cannot fetch a thumbnail directly — hmtrip is the only party
#   that reaches both sides. That makes hmtrip a photo CDN for the duration of
#   a page, which is why nothing here is cached by the service worker and why
#   the trip page shows a strip rather than the whole album.
# * **Authorisation is album membership**, not "the owner's key can fetch it"
#   (`photos.may_serve`). Anything else turns one leaked trip id into a read
#   proxy over the entire library.
#
# Photos are deliberately absent from the PDF kit and from the offline copy.
# They are memories, not documents you need at a border, and putting a hundred
# of them in the kit would push the artefact you actually carry past what a
# phone will open.

@app.get("/photos")
def gallery(request: Request, trip: int, msg: str = "") -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute("SELECT * FROM trips WHERE id=?", (trip,)).fetchone()
        album = photos.album_of(con, trip)
        body = [bars.bars(accounts.trips_for(con, account), trip, account, t,
                          back=url(f"/?trip={trip}#photos"), title=t("photos"), context=row["name"]),
                "<main>"]
        if msg:
            body.append(f'<div class="flash">{escape(msg)}</div>')
        if album is None:
            body.append(_album_setup(con, account, trip, t))
        else:
            groups = photos.by_day(con, trip)
            bar = ['<div class="bar">',
                   f'<label class="btn" for="photoup">{t("addPhotos")}</label>']
            if not album.is_local:
                bar.append(
                    f'<form method="post" action="{url(f"/photos/sync?trip={trip}")}" class="inline">'
                    f'<button class="ghost">{t("refreshPhotos")}</button></form>'
                    f'<a class="btn ghost" href="{escape(photos.web_base(con, album))}'
                    f'/albums/{escape(album.album_id)}" rel="noreferrer">'
                    f'{t("openInImmich")}</a>'
                    f'<form method="post" action="{url(f"/photos/unlink?trip={trip}")}" class="inline">'
                    f'<button class="ghost">{t("unlinkAlbum")}</button></form>')
            bar.append("</div>")
            body.append("".join(bar))
            # No inline onchange: with JavaScript the uploader takes over and
            # sends one file per request. Without it, the form still posts the
            # selection the old way — that path is a laptop on the LAN, where
            # neither the edge's body limit nor its timeout exists.
            body.append(
                f'<form method="post" action="{url(f"/photos/upload?trip={trip}")}" '
                f'enctype="multipart/form-data" id="photoform" data-trip="{trip}" '
                f'data-busy="{escape(t("uploadingPhoto"))}" '
                f'data-queued="{escape(t("upQueued"))}" '
                f'data-checking="{escape(t("upChecking"))}" '
                f'data-waiting="{escape(t("upWaiting"))}" '
                f'data-done="{escape(t("upDone"))}" '
                f'data-already="{escape(t("upAlready"))}" '
                f'data-failed-short="{escape(t("upFailed"))}" '
                f'data-interrupted="{escape(t("upInterrupted"))}" '
                f'data-of="{escape(t("upOf"))}">'
                '<input type="file" name="files" id="photoup" multiple '
                'accept="image/*,video/*" '
                'style="position:absolute;width:1px;height:1px;opacity:0;'
                'pointer-events:none">'
                f'<button class="ghost" id="photo-submit">{t("upload")}</button>'
                "</form>"
                '<div class="up-panel" id="upload-panel" hidden>'
                '<div class="up-head" id="upload-head"></div>'
                '<div id="upload-list"></div></div>')
            if album.is_local:
                mb = photos.local_bytes(con, trip) / (1 << 20)
                body.append(f'<p class="sub">{t("localAlbumIs", mb=f"{mb:.0f}")}</p>')
            else:
                body.append(f'<p class="sub">'
                            f'{t("albumIs", name=escape(album.album_name))}'
                            f'{" · " + t("immichLanOnly")}</p>')
            if groups:
                body.append(ui.gallery_grid(groups, trip, t))
            else:
                body.append(f'<p class="sub">{t("noPhotosYet")}</p>')
        body.append("</main>")
        return HTMLResponse(ui.page(f"{row['name']} — {t('photos')}",
                                    "".join(body)))
    finally:
        con.close()


def _album_setup(con, account, trip_id: int, t) -> str:
    """Choose where this trip's photos live. Shown until a trip has a gallery.

    **Local first, and it needs nothing.** hmtrip has to work on its own; an
    integration that is the only way to have a gallery is a dependency wearing
    a feature's clothes — and that argument is the reason retiring the Immich
    half in 2026-08 cost nothing: local was never the fallback, it was always
    the default.
    """
    # IMMICH IS RETIRED (2026-08-22, operator's call) — the code stays, the
    # way in does not. Nothing was using it: no account held a key and the one
    # album on the box is kind='local' with 117 assets, so removing the offer
    # takes nothing away from anybody. Everything below the source choice is
    # unchanged and still handles both kinds, which is what makes this
    # reversible: put the section back and linking works again.
    local = (f'<h2>{t("localGallery")}</h2>'
             f'<p class="sub">{t("localGalleryHint")}</p>'
             f'<form method="post" action="{url(f"/photos/local?trip={trip_id}")}">'
             f'<button>{t("useLocalGallery")}</button></form>')
    return local


@app.post("/photos/local")
def photos_local(request: Request, trip: int) -> Response:
    """Keep this trip's photos in hmtrip itself. Nothing to connect."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()
        photos.start_local(con, trip, account.id, row["name"])
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(t('localGalleryOn'))}"), 303)
    finally:
        con.close()


@app.post("/photos/{asset_id}/delete")
def photo_delete(request: Request, asset_id: str, trip: int = Form(...)) -> Response:
    """Delete one photo — local galleries only.

    An Immich asset is not ours to delete, and the key is deliberately scoped
    so hmtrip could not do it even by mistake.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        ok = photos.delete_local(con, trip, asset_id)
        msg = t("photoDeleted") if ok else t("photoNotDeletable")
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(msg)}"), 303)
    finally:
        con.close()


@app.get("/photos/{asset_id}")
def photo_page(request: Request, asset_id: str, trip: int) -> Response:
    """One photo at its own URL, with its neighbours a tap away."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        album = photos.album_of(con, trip)
        rows = photos.assets(con, trip)
        index = next((i for i, r in enumerate(rows) if r["asset_id"] == asset_id), None)
        if index is None:
            return PlainTextResponse("not found", 404)
        prev_id = rows[index - 1]["asset_id"] if index > 0 else None
        next_id = rows[index + 1]["asset_id"] if index + 1 < len(rows) else None
        body = (bars.bars(accounts.trips_for(con, account), trip, account, t,
                          back=url(f"/photos?trip={trip}"), title=t("photos"),
                          context=f"{index + 1} / {len(rows)}")
                + "<main>"
                + ui.photo_viewer(rows[index], trip, prev_id, next_id, t,
                                  deletable=bool(album and album.is_local))
                + "</main>")
        return HTMLResponse(ui.page(str(rows[index]["filename"] or "photo"),
                                    body))
    finally:
        con.close()


@app.get("/photo/{asset_id}")
def photo_media(request: Request, asset_id: str, trip: int,
                size: str = "thumbnail") -> Response:
    """The proxy. Immich is not reachable from the phone; hmtrip is.

    `size` is validated against a fixed set rather than passed through: it goes
    into a URL on another service, and an unchecked value there is a request
    forgery with our key on it.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        if size not in ("thumbnail", "preview", "fullsize", "original", "video"):
            return PlainTextResponse("bad size", 400)
        if not photos.may_serve(con, trip, asset_id):
            # Not in this trip's album (or the album has not been synced since
            # it was removed). No bytes, and deliberately the same answer as a
            # nonexistent asset.
            return PlainTextResponse("not found", 404)
        album = photos.album_of(con, trip)
        if album is not None and album.is_local:
            found = photos.local_file(con, trip, asset_id, size)
            if found is None:
                return PlainTextResponse("not found", 404)
            path, ctype = found
            # FileResponse, not a read into memory: it handles Range itself, so
            # a video seeks and a 40 MB original never sits in the app's heap.
            row = con.execute("SELECT filename FROM album_assets WHERE trip_id=? "
                              "AND asset_id=?", (trip, asset_id)).fetchone()
            name = (row["filename"] if row and row["filename"] else path.name)
            return FileResponse(
                path, media_type=ctype,
                filename=name if size == "original" else None,
                headers={"Cache-Control": "private, max-age=86400"})
        client = photos.client_for(con, album.owner_id) if album else None
        if client is None:
            return PlainTextResponse("no photo credentials", 503)
        kept = photocopy.held(con, trip, asset_id, size)
        if kept is not None:
            return FileResponse(kept[0], media_type=kept[1],
                                headers={"Cache-Control": "private, max-age=86400"})
        try:
            data, ctype, extra = client.media(
                asset_id, size, request.headers.get("range"))
        except immich.ImmichError as e:
            return PlainTextResponse(str(e), 502)
        status = int(extra.pop("_status", "200") or 200)
        headers = dict(extra)
        # Private, but cacheable by the browser that fetched it: thumbnails are
        # immutable per asset id and re-fetching them over a hotel wifi for
        # every scroll is the difference between a gallery and a slideshow.
        headers["Cache-Control"] = "private, max-age=86400"
        if size == "original":
            row = con.execute("SELECT filename FROM album_assets WHERE trip_id=? "
                              "AND asset_id=?", (trip, asset_id)).fetchone()
            name = (row["filename"] if row and row["filename"] else asset_id)
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        return Response(content=data, media_type=ctype, status_code=status,
                        headers=headers)
    finally:
        con.close()


@app.post("/photos/create")
def photos_create(request: Request, trip: int, name: str = Form("")) -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()
        try:
            photos.create_for_trip(con, trip, account.id, name.strip() or row["name"])
            msg = t("albumCreated")
        except immich.ImmichError as e:
            msg = str(e)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(msg)}"), 303)
    finally:
        con.close()


@app.post("/photos/link")
def photos_link(request: Request, trip: int, album_id: str = Form("")) -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        client = photos.client_for(con, account.id)
        if client is None:
            return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(t('noImmichKey'))}"), 303)
        try:
            name = next((a["name"] for a in client.albums()
                         if a["id"] == album_id), album_id)
            photos.link(con, trip, account.id, album_id, name)
            photos.sync(con, trip)
            photocopy.wake(_con)
            msg = t("albumLinked")
        except immich.ImmichError as e:
            msg = str(e)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(msg)}"), 303)
    finally:
        con.close()


@app.post("/photos/unlink")
def photos_unlink(request: Request, trip: int) -> Response:
    """Forget the album here. The album and every photo in it stay in Immich."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        photos.unlink(con, trip)
        t = i18n.translator(account.language)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(t('albumUnlinked'))}"), 303)
    finally:
        con.close()


@app.post("/photos/sync")
def photos_sync(request: Request, trip: int) -> Response:
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        try:
            n = photos.sync(con, trip)
            photocopy.wake(_con)
            msg = t("photosSynced", n=n)
        except immich.ImmichError as e:
            msg = str(e)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(msg)}"), 303)
    finally:
        con.close()


# One request per photo, not one request per selection. Measured through the
# real edge on 2026-08-15, after three failed attempts from a phone:
#
#   120 MB in one POST -> **413 from Cloudflare in 1.2s**. The free plan caps a
#   request body at 100 MB, and nineteen photos and videos is past that before
#   anyone has done anything wrong.
#   30 MB in one POST  -> the edge cut the connection partway through, and the
#   app saw `starlette.requests.ClientDisconnect` while still reading the body.
#   cloudflared logged "Incoming request ended abruptly: context canceled".
#   Cloudflare gives a request ~100 seconds, and a phone's uplink does not move
#   25 MB in 100 seconds on hotel wifi.
#
# So the browser sends each file as its own request, in sequence. Every request
# is then one photo — small enough for the body limit and quick enough for the
# timeout — and nineteen photos where the fourth fails still uploads the other
# eighteen and says which one did not. The plain multi-file form remains for
# the no-JavaScript path, where it is a laptop on the LAN and none of the above
# applies.

# Bigger than any phone photograph and comfortably under Cloudflare's 100 MB.
# Rejected here with a sentence, because the edge's own 413 arrives as a blank
# failure with nothing to read.
MAX_PHOTO_BYTES = 90 * 1024 * 1024


@app.post("/photos/known")
async def photos_known(request: Request, trip: int) -> Response:
    """Which of these files does the trip already have?

    The uploader asks before it sends, so a second attempt after a failed batch
    — which is exactly what happens on a phone — costs one hash per file
    instead of re-sending everything, and the person sees "already there"
    rather than watching megabytes go up for nothing.

    Two digests per file because the two stores name things differently: a
    local asset IS its SHA-256, and Immich indexes on SHA-1. The rules live in
    `photos.already_here`, including the part where an Immich duplicate is
    added to the album rather than merely skipped.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        payload = await request.json()
        files = [f for f in (payload.get("files") or []) if isinstance(f, dict)][:500]
        return JSONResponse({"known": photos.already_here(con, trip, files)})
    finally:
        con.close()


@app.post("/photos/upload")
async def photos_upload(request: Request, trip: int) -> Response:
    """Add photographs to the trip's gallery, one request at a time.

    Answers JSON when the caller asks for it (the sequential uploader) and a
    redirect otherwise (the plain form), so both paths share one implementation
    and there is no second place for the rules to drift.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    wants_json = "application/json" in (request.headers.get("accept") or "")
    try:
        t = i18n.translator(account.language)
        form = await request.form()
        files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
        added = dupes = 0
        problem = ""
        for upload in files:
            data = await upload.read()
            if len(data) > MAX_PHOTO_BYTES:
                problem = t("photoTooBig", name=upload.filename,
                            mb=len(data) // (1 << 20))
                break
            try:
                _, duplicate = photos.add_upload(con, trip, upload.filename, data)
                dupes += 1 if duplicate else 0
                added += 0 if duplicate else 1
            except immich.ImmichError as e:
                problem = str(e)
                break
        if added:
            photocopy.wake(_con)
        msg = problem or t("photosAdded", n=added, dup=dupes)
        if wants_json:
            return JSONResponse({"ok": not problem, "added": added,
                                 "duplicate": dupes, "error": problem},
                                status_code=200 if not problem else 400)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q(msg)}"), 303)
    except ClientDisconnect:
        # The upload was cut off mid-body — the edge's timeout, or the phone
        # walking out of range. Nothing was stored; say so rather than let the
        # traceback be the answer.
        if wants_json:
            return JSONResponse({"ok": False, "added": 0, "duplicate": 0,
                                 "error": "upload interrupted"}, status_code=408)
        return RedirectResponse(url(f"/photos?trip={trip}&msg={_q('Upload interrupted')}"),
                                303)
    finally:
        con.close()


@app.get("/passes")
def passes(request: Request, trip: int) -> Response:
    """Every wallet pass on the trip, one screen each, swipeable.

    Apple Wallet is where a pass belongs, and this does not try to replace it —
    the button on each card hands the original `.pkpass` back to iOS. What it
    adds is the thing Wallet cannot: **all of them together, in trip order,
    with the family's names on them**, so a parent at a gate scrolls through
    five boarding passes instead of hunting through one phone's Wallet per
    person.

    The barcode is redrawn from the pass's own payload as vector squares — the
    same code the printed kit uses, and verified there against the real corpus.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()
        cards = passcards.cards(con, trip)
        body = [bars.bars(accounts.trips_for(con, account), trip, account, t,
                          back=bars.section_url(trip, "docs"), title=t("passes"), context=row["name"]),
                "<main>"]
        if cards:
            body.append(f'<p class="sub">{t("passesHint", n=len(cards))}</p>')
            body.append('<div class="passes">'
                        + "".join(ui.pass_card(c, t) for c in cards) + "</div>")
        else:
            body.append(f'<p class="sub">{t("noPassesYet")}</p>')
        body.append("</main>")
        return HTMLResponse(ui.page(f"{row['name']} — {t('passes')}",
                                    "".join(body)))
    finally:
        con.close()


# `trip` is Form(0), not Form(...), so that AUTH runs before validation. With a
# required field FastAPI answers an anonymous POST with 422 — which is a
# perfectly good way to tell a stranger that the route exists.
@app.post("/files/{doc_id}/reprocess")
def reprocess_file(request: Request, doc_id: int, trip: int = Form(0)) -> Response:
    """Run a file through extraction again.

    For the files that produced nothing: an extractor gets fixed, a model was
    down, OCR was fed a better scan. Refused for a file that DID produce
    records — re-running it would mean deleting those first, and this is not
    the place to lose an itinerary.

    The stored bytes stay where they are. The pipeline is content-addressed, so
    it recognises the file it already has; only the reading is redone.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute(
            "SELECT d.id, d.stored_path, d.filename, count(i.item_id) AS used "
            "FROM documents d LEFT JOIN item_documents i ON i.document_id = d.id "
            "WHERE d.id=? AND d.trip_id=? GROUP BY d.id", (doc_id, trip)).fetchone()
        if row is None:
            return PlainTextResponse("not found", 404)
        if row["used"]:
            return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('reprocessRefused'))}"), 303)
        source = Path(row["stored_path"])
        if not source.exists():
            return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('fileMissing'))}"), 303)
        # A copy under the ORIGINAL name: the extractors read the filename, and
        # the stored one is a digest.
        scratch = Path(tempfile.mkdtemp(prefix="hmtrip-redo-")) / row["filename"]
        shutil.copy2(source, scratch)
        ingest.forget(con, doc_id, via="ui", person=feed.person(account))
        _queue("file", trip, (str(scratch), account.id))
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('reprocessQueued'))}"), 303)
    finally:
        con.close()


@app.post("/files/{doc_id}/delete")
def delete_file(request: Request, doc_id: int, trip: int = Form(0)) -> Response:
    """Throw away a file that produced nothing.

    Refused for one that backs a record: deleting it there would leave a
    booking citing a document that no longer exists, and the way to remove
    those is to delete the record.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        t = i18n.translator(account.language)
        row = con.execute(
            "SELECT d.id, d.stored_path, count(i.item_id) AS used FROM documents d "
            "LEFT JOIN item_documents i ON i.document_id = d.id "
            "WHERE d.id=? AND d.trip_id=? GROUP BY d.id", (doc_id, trip)).fetchone()
        if row is None:
            return PlainTextResponse("not found", 404)
        if row["used"]:
            return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('deleteRefused'))}"), 303)
        stored = ingest.forget(con, doc_id, via="ui", person=feed.person(account))
        if stored:
            # The pictures of it go too. A directory of renderings of a file
            # nobody has any more is litter that outlives every trace of what
            # it was.
            pages.forget(Path(stored), doc_id)
            # The row is gone either way; a file left behind is litter, not a
            # loss, so a failure here is not worth an error page.
            try:
                Path(stored).unlink(missing_ok=True)
            except OSError:
                pass
        return RedirectResponse(url(f"/?trip={trip}&msg={_q(t('fileDeleted'))}"), 303)
    finally:
        con.close()


@app.get("/kit")
def download_kit(request: Request, trip: int) -> Response:
    """The printable one-file kit.

    The one artefact to carry: iOS opens a PDF from Files without argument,
    including every original document and every wallet barcode behind it.
    """
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        from .export import kit
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()
        safe = "".join(c if c.isalnum() else "-" for c in row["name"])
        # The kit built once per content and kept, the file the carried copy hashes
        # (export/kit.cached); the name the download row declares is the response's.
        return FileResponse(kit.cached(con, trip), filename=f"{safe}-kit.pdf",
                            media_type="application/pdf")
    finally:
        con.close()


# The zip package is gone (2026-08-15). It was a folder of files with a
# nested index.html, which is the shape iOS handles worst: the page opens
# blank and the documents inside it will not open at all. Everything it
# carried now has a better home — the timeline, the originals and the
# barcodes are in the PDF kit, and the two things a PDF genuinely cannot be
# are served as themselves below.

@app.get("/calendar")
def download_calendar(request: Request, trip: int) -> Response:
    """trip.ics — the one thing a PDF cannot be: a calendar you can import."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        from .export import calendar as ics
        row = con.execute("SELECT name FROM trips WHERE id=?", (trip,)).fetchone()
        safe = "".join(c if c.isalnum() else "-" for c in row["name"])
        body = ics.body(con, trip)
        return Response(body, media_type="text/calendar",
                        headers={"Content-Disposition":
                                 f'attachment; filename="{safe}.ics"'})
    finally:
        con.close()


@app.get("/map")
def trip_map(request: Request, trip: int, kind: str = "", day: str = "",
             w: int = 0, h: int = 0, foot: int = 0) -> Response:
    """The trip page's map as a file of its own, the `map` field of the trip and a
    required resource of the carried copy (hmtrip#137): an SVG with its tiles inside,
    so it draws with no network. 404 when nothing on the trip has a place.

    Served with a CSP of its own: the middleware's applies to HTML, and an SVG
    opened as a document runs script like one. This one carries none, and the
    header keeps it that way if a label ever slips through unescaped."""
    account, con, err = _require_trip(request, trip)
    if err:
        return err
    try:
        from .export import mapview
        # `w` and `h`: planned for the box it is drawn in, in CSS pixels; without them the carried
        # copy's picture, tiles inside. A sized one gets its ground from `/tile`. Bounded.
        size = {}
        if w and h:
            size = {"width": min(max(w, 280), 2000), "height": min(max(h, 280), 1600), "foot": min(max(foot, 0), 120),
                    "live": True}
        drawn = mapview.trip_svg(trip_page.filtered(timeline.build(con, trip), kind, day), home.load(con), **size)
        if not drawn:
            return Response("no map", status_code=404, media_type="text/plain")
        return Response(drawn.encode(), media_type="image/svg+xml",
                        headers={"Content-Security-Policy":
                                 "default-src 'none'; img-src data:; style-src 'unsafe-inline'"})
    finally:
        con.close()


@app.get("/tile/{z}/{x}/{y}")
def map_tile(request: Request, z: int, x: int, y: int) -> Response:
    """One piece of the trip page's basemap (static/mapzoom.js), from the disk cache or fetched
    by this server, so the reader's browser talks to nobody else."""
    account, err = _guard(request)
    if err:
        return err
    from .export import mapview
    if not (0 <= z <= mapview.TILE_ZOOM_MAX and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        return Response("no such tile", status_code=404, media_type="text/plain")
    data = mapview.fetch_tile(z, x, y)
    if not data:
        return Response("no tile", status_code=404, media_type="text/plain", headers={"Cache-Control": "no-store"})
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


# The KML export was removed on 2026-08-15, at the operator's request and on
# their own use of it: the file needs a map app that opens KML, which nobody
# here had installed, and the map that gets looked at is the one drawn on the
# trip page and in the kit. A download that nobody opens is not a feature, it
# is a button in the way of the ones that matter.



def _fold_open(section: str, name: str, *, default: bool = False) -> str:
    """`` open`` for the <details> that should be unfolded, else "".

    Settings and administration are stacks of folds (hmkit blocks/settings.md
    "The fold"). A POST lands back here through a 303, so without this the page
    would reopen collapsed and the section you were working in would be gone —
    every save would cost you the scroll and two taps. `open` being an ATTRIBUTE
    rather than CSS state is the whole reason <details> was chosen over the
    checkbox disclosure used elsewhere in this file.

    NOT named `open`: that is the builtin, and shadowing it inside a page
    renderer is the same class of bug as rebinding `t` over the translator,
    which this file has paid for twice.

    A PARENT OPENS FOR ITS CHILDREN. Once Access control holds Users, a POST
    from inside Users redirects with `?open=users`, and opening that subfold
    inside a SHUT parent puts it back off the screen - which is the exact thing
    this function exists to prevent, one level down. The mapping is a table, not
    a name repeated at each call site: after a merge, a section id is no longer
    the id of the thing inside it (hmkit blocks/settings.md).
    """
    if section in _FOLD_PARENT.get(name, ()):
        return " open"
    return " open" if section == name or (not section and default) else ""


# parent fold -> the sections it now contains.
_FOLD_PARENT = {"access": ("users", "membership"), "plugins": ("gplaces",)}


def _dot(state: str, label: str) -> str:
    """A traffic light for a fold's summary: `absent`, `ready` or `live`.

    THREE STATES, NOT TWO, because "not working" has two causes that need
    different actions: nothing configured is your turn, configured but not in
    use is pick it. And the state is a WORD first and a colour second - red and
    green are the pair a colour-blind reader cannot separate, and this app's
    accent sits beside `--danger`, which has already cost this file one control
    that relied on colour alone. So the dot differs in FILL as well as hue, it
    carries the word on `title` and `aria-label`, and `data-state` lets a check
    read the state without comparing pixels. The summary prints the word too:
    the dot is never the only carrier. hmkit blocks/ui.md.
    """
    return (f'<span class="statedot dot-{state}" data-state="{state}" '
            f'title="{escape(label)}" aria-label="{escape(label)}"></span>')


def _ai_state(con: sqlite3.Connection, t) -> tuple[str, str]:
    """Is path B switched on, and which provider the household chose for it.

    The state is the held `text.extract` purpose (HMTRIP_LLM until HMC holds it): `absent` when
    it is off, else `live` with the provider's name. There is no "ready, needs a key" any more:
    the app holds no provider key, HMC does, and a provider whose key HMC lacks answers the call
    with an error that the reading's own log names. The name says what was chosen, not that the
    call worked; a person checks that in HMC's Settings, AI tokens.

    THE TRANSLATOR IS AN ARGUMENT, not a global. `t` is bound per request here -
    it has to be, since it carries the reader's language - and reaching for it
    from module scope is a NameError raised only when the page is rendered. The
    first version of this function did exactly that and returned a 500 for every
    signed-in reader; a render harness caught it and nothing else could have.
    """
    provider = purposes.provider(con, "ai_extract")[0]
    if not provider:
        return "absent", t("off")
    return "live", str(provider)


def _fold_section(section: str, known: tuple[str, ...]) -> str:
    """An `?open=` value the page does not have is the same as none.

    Otherwise a stale bookmark or a renamed section opens the page with every
    fold shut and nothing to say why — the one state the pattern must never
    produce, since a collapsed page with no default reads as an empty one.
    """
    return section if section in known else ""


# --- about (everyone, signed in or not) ----------------------------------

# Shown because their licences ask for it (THIRD-PARTY.md); map pictures carry their own line.
SOURCES = ", ".join(f'<a href="{href}">{name}</a>{licence}' for name, licence, href in (
    ("trainline-eu/stations", " (ODbL 1.0)", "https://github.com/trainline-eu/stations"),
    ("OurAirports", "", "https://ourairports.com/data/"),
    ("Open-Meteo", " (CC BY 4.0)", "https://open-meteo.com"),
    ("OpenHolidays", " (ODbL 1.0)", "https://www.openholidaysapi.org"),
    ("Transitous", "", "https://transitous.org/sources/"),
    ("OpenStreetMap", " (ODbL 1.0)", "https://www.openstreetmap.org/copyright")))


@app.get("/about")
def about(request: Request) -> Response:
    """What this is, which version is running, and whether it runs installed.

    hmkit design/webapp.md §7c: reachable without an account, because the version
    is the one fact a report needs and a version you can only read signed in is
    the one you cannot quote when signing in is what is broken. It is rendered
    with the version and no-store, and the page's script asks `/version` again
    (`about-version`) so a copy held by the service worker cannot show a stale
    number. Installed-or-browser is only knowable in the browser, so that row is
    rendered hidden and filled by the script.
    """
    account = _account(request)
    t = i18n.translator(account.language if account else None)
    con = _con()
    try:
        trips_ = accounts.trips_for(con, account) if account else []
        bar = bars.bars(trips_, 0, account, t, back=url("/"), title=t("about")) if account else ""
    finally:
        con.close()
    body = f"""{bar}<main>
        {"" if account else f"<h1>{t("about")}</h1>"}
        <dl>
          <dt>{t("aboutApp")}</dt><dd>HMTrip</dd>
          <dt>{t("aboutVersion")}</dt><dd id="about-version">{escape(VERSION)}</dd>
          <dt id="about-mode-row" hidden>{t("aboutOpenedAs")}</dt>
          <dd id="about-mode" hidden data-installed="{escape(t("aboutInstalled"))}"
              data-browser="{escape(t("aboutBrowser"))}"></dd>
        </dl>
        <p class="sub">{t("aboutHelp")}</p>
        <p class="sub">{t("aboutSources")}: {SOURCES}</p>
        </main>"""
    return HTMLResponse(ui.page("HMTrip — about", body, cls="sub-page"),
                        headers={"Cache-Control": "no-store"})


# --- settings (any signed-in user) ---------------------------------------

@app.get("/settings")
def settings(request: Request, msg: str = "",
             section: str = Query("", alias="open")) -> Response:
    """Every user's own page: travel name, language, trips. The credential is HMC's."""
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        t = i18n.translator(account.language)
        # HMC's, shown not edited (hmtrip#182).
        my_email = con.execute("SELECT email FROM users WHERE id=?",
                               (account.id,)).fetchone()["email"] or ""
        email_field = f'<p class="sub">{t("emailSignIn")}: {escape(my_email) or "—"}</p>'
        my_trips = accounts.trips_for(con, account)
        # Stacked blocks rather than a table: three columns squeezed into a
        # 390px phone put the name field, the count and the verb on top of each
        # other with the buttons wrapping mid-word.
        #
        # The loop variable is `row`, never `t`: `t` is the translator, and
        # rebinding it here handed a sqlite3.Row to every t(...) below.
        trip_rows = ""
        for row in my_trips:
            arch = bool(row["archived"])
            n = con.execute("SELECT count(*) c FROM items WHERE trip_id=?",
                            (row["id"],)).fetchone()["c"]
            trip_rows += (
                '<div class="trip-row">'
                f'<form method="post" action="{url(f"/trips/{row["id"]}/rename")}" class="inline">'
                '<input type="hidden" name="back" value="settings">'
                f'<input type="text" name="name" value="{escape(row["name"])}" '
                f'aria-label="{t("rename")}">'
                f'<button class="link">{t("rename")}</button></form>'
                '<div class="trip-meta">'
                f'<span>{t("itemsCount", n=n)}'
                f'{" · " + t("archivedTag") if arch else ""}</span>'
                f'<a href="{url(f"/?trip={row["id"]}")}">{t("open")}</a>'
                f'<a href="{url(f"/trips/{row["id"]}/delete")}">{t("delete")}</a>'
                "</div></div>")
        trip_rows = trip_rows or f'<p class="sub">{t("noTripsYet")}</p>'

        ai_state, ai_word = _ai_state(con, t)

        langs = "".join(
            f'<option value="{l["code"]}"'
            f'{" selected" if l["code"] == t.code else ""}>{escape(l["label"])}</option>'
            for l in i18n.available())
        # Section order is canonical (hmkit ui/settings.html): identity,
        # language, SECURITY, connected services, then this app's own list.
        # Security sits third because every account must reach its own
        # two-factor without an administrator — the rule this app paid for.
        #
        # Each is a fold. Closed, the page is an index of what can be changed
        # and what it is set to right now, which fits a phone; open, it is the
        # one thing you came for. That is why every summary carries its current
        # value — a fold that hides the answer makes you open all of them.
        trip_n = len(my_trips)
        # Asking the model lives HERE now, not over the timeline. It is a round
        # trip to a third party that can be fluently wrong, which is the wrong
        # default for looking something up — search does that, from the
        # documents, without leaving the box. One form per trip, because the
        # question is always about a particular one.
        if my_trips:
            ai_block = "".join(
                f'<form method="get" action="{url("/ask")}" class="row">'
                f'<input type="hidden" name="trip" value="{r["id"]}">'
                f'<input type="text" name="q" '
                f'placeholder="{escape(t("askPlaceholder"))}" '
                f'aria-label="{escape(r["name"])}">'
                f'<button class="ghost">{escape(r["name"])}</button></form>'
                for r in my_trips)
        else:
            ai_block = f'<p class="sub">{t("noTripsYet")}</p>'
        # "services" is gone with the Immich connection — it was the only
        # connected service. _fold_section treats an unknown value as absent,
        # so an old ?open=services bookmark falls back to the default rather
        # than opening a page with everything shut.
        section = _fold_section(section, ("profile", "language", "ai", "trips", "people"))
        # The translator carries a code, not a label — the human name of the
        # language lives in i18n.available().
        lang_label = next((l["label"] for l in i18n.available()
                           if l["code"] == t.code), t.code)
        # The passphrase, second factor and passkeys are HMC's (hmtrip#182). This page
        # is the account menu's Account, so its FIRST line is the way to HMC's
        # account (hmkit blocks/ui.md "Behind the account button"); the Security
        # fold that only said "managed by HMC" is this line now.
        # The travellers are the household's, not one trip's, and HMC decides who they are:
        # only an administrator edits them (the people HMC's Persons page lists too).
        persons_fold = (ui.people_section(travellers.listing(con), travellers.household(), t,
                                          opened=section == "people")
                        if account.is_admin else "")
        body = f"""{bars.bars(accounts.trips_for(con, account), 0, account, t,
                              back=url("/"), title=t("account"))}<main>
        <p class="sub hmc-account"><a href="/_hmc/account">{t("hmcAccountLink")}</a></p>
        {'<div class="flash">' + escape(msg) + '</div>' if msg else ''}

        <details class="foldsec"{_fold_open(section, "profile", default=True)}>
          <summary>{t("profile")}
            <span class="fold-sub">{escape(account.travel_name or account.username)}
              · {escape(account.role)}</span></summary>
          <div class="fold-body">
            <dl><dt>{t("user")}</dt><dd>{escape(account.username)}</dd>
            <dt>{t("role")}</dt><dd>{escape(account.role)}</dd></dl>
            <form method="post" action="{url('/settings/profile')}">
              <label for="travel-name">{t("myTravelName")}</label>
              <p class="sub">{t("myTravelNameHint")}</p>
              <div class="row">
                <input type="text" id="travel-name" name="travel_name" placeholder="{t("myTravelName")}"
                       value="{escape(account.travel_name or "")}">
                <input type="text" name="social" placeholder="{t("socialUsername")}"
                       value="{escape(account.social or "")}"></div>
              <p class="sub">{t("socialHint")}</p>
              {email_field}
              <button>{t("save")}</button>
            </form>
          </div>
        </details>

        <details class="foldsec"{_fold_open(section, "language")}>
          <summary>{t("language")}
            <span class="fold-sub">{escape(lang_label)}</span></summary>
          <div class="fold-body">
            <p class="sub">{t("languageHint")}</p>
            <form method="post" action="{url('/settings/language')}" class="row">
              <select name="language" aria-label="{t("language")}">{langs}</select>
              <button>{t("useLanguage")}</button>
            </form>
          </div>
        </details>

        <details class="foldsec"{_fold_open(section, "ai")}>
          <summary>{_dot(ai_state, ai_word)}{t("aiSupport")}
            <span class="fold-sub">{escape(ai_word)}</span>
          </summary>
          <div class="fold-body">
            <p class="sub">{t("aiSupportHint")}</p>
            {ai_block}
          </div>
        </details>

        <details class="foldsec"{_fold_open(section, "trips")}>
          <summary>{t("myTrips")}
            <span class="fold-n">{trip_n}</span></summary>
          <div class="fold-body">
            <p class="sub">{t("archivingHint")}</p>
            <div class="triplist">{trip_rows}</div>
            <form method="post" action="{url('/trips/new')}" class="row">
              <input type="text" name="name" placeholder="{t("newTripName")}"
                     aria-label="{t("newTripName")}">
              <button class="ghost">{t("newTrip")}</button>
            </form>
            <p class="sub">{t("newTripHint")}</p>
          </div>
        </details>
        {persons_fold}
        </main>"""
        return HTMLResponse(ui.page("HMTrip — account",
                                    body, cls="sub-page"))
    finally:
        con.close()


# The Immich connection was RETIRED 2026-08-22 (operator's call). What went is
# the way IN — the settings section and the two routes behind it; what stayed is
# everything that would make it work again: app/immich.py, the sealed-key columns
# on `users`, and the `kind` split in app/photos.py that still handles both local
# and Immich albums. Nothing was in use: no account held a key, and the single
# album on the box is kind='local'.
#
# To bring it back: restore the "Connected services" fold in settings(), the
# settings_immich/settings_immich_off routes, and the Immich half of
# _gallery_chooser(). Nothing else has to change.

@app.post("/settings/language")
def settings_language(request: Request, language: str = Form("")) -> Response:
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        codes = {l["code"] for l in i18n.available()}
        if language in codes:
            accounts.set_profile(con, account.id, language=language)
        return RedirectResponse(url(f"/settings?open=language&msg={i18n.translator(language)('languageChanged')}"), 303)
    finally:
        con.close()


@app.post("/settings/profile")
def settings_profile(request: Request, travel_name: str = Form(""),
                     social: str = Form("")) -> Response:
    """The alias that links a printed passenger name to this account.

    Asked for here rather than inferred: only the person can say that the
    "Mr MATTIAS NOVAKOVYANTS" on a boarding pass is them.
    """
    account, redirect = _guard(request)
    if redirect:
        return redirect
    con = _con()
    try:
        t = i18n.translator(account.language)
        accounts.set_profile(con, account.id, travel_name=travel_name, social=social)
        return RedirectResponse(url(f"/settings?open=profile&msg={t('profileSaved')}"), 303)
    finally:
        con.close()


# Instance settings are held by HMC (app/settings_store.py). HMC also holds the
# model keys, and HMTrip calls those models through HMC's gateway (app/hmai.py).
INSTANCE_SETTINGS = [
    {"key": "timezone", "layer": "instance", "type": "string", "ref": "hm/timezone", "label": "Time zone"},
    {"key": "language", "layer": "instance", "type": "string", "ref": "hm/language", "label": "Language"},
    # the household's home, pushed by HMC through the ref `hm/location`
    # (hmkit contract/spec.md §6, 1.35). No default (null until pushed) and no
    # control on this app's own page: the admin page shows it read-only, the maps
    # draw it (app/home.py, app/export/mapview.py).
    {"key": home.KEY, "layer": "instance", "type": "location", "ref": home.REF,
     "label": "Home", "group": "look",
     "help": "Where the household lives, from HMC. Drawn on the map."},
    # hmtrip#128: where the Deals page looks from. Empty is "derive it from the
    # home" (app/deals.py): the nearest scheduled airport's state, the scheduled
    # airports within 200 km. Set only for a household that knows better.
    {"key": deals.STATE_KEY, "layer": "instance", "type": "string", "default": "",
     "label": "School holidays state", "group": "deals",
     "help": "ISO 3166-2 code, e.g. DE-BY; empty derives it from the home"},
    {"key": deals.AIRPORTS_KEY, "layer": "instance", "type": "string", "default": "",
     "label": "Home airports", "group": "deals",
     "help": "IATA codes, comma separated; empty derives them from the home"},
] + [{**setting, "layer": "instance", "group": "weather"} for setting in weather.SETTINGS] + [
    purposes.schema_entry(k) for k in purposes.KEYS
]

# --- admin.backup (hmkit contract/spec.md §8, HMC#145) --------
#
# HMC calls POST, then runs zerobyte over /data/hmtrip, in that order; the
# snapshot itself is app/snapshots.py. There is no restore route by design:
# HMC puts the app directory back before the first start.

def _governor(request: Request) -> Response | None:
    """None for HMC's own token (`sub: "hmc"`), else the refusal.

    The menu routes and admin.backup take nothing else: an admin's own token is refused, since HMC
    has already decided who may act and names them in `X-HM-Actor` (contract 2.0 §4 Menu)."""
    claims = _hmc_token_claims(request)
    if claims is None:
        return JSONResponse({"error": "sign in required"}, status_code=401)
    if claims.get("sub") != sso.GOVERNOR_SUB:
        return JSONResponse({"error": "forbidden"}, status_code=403)
    return None


@app.get("/api/admin/hmc/backup")
def admin_backup_list(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    return JSONResponse({"keep": snapshots.keep(), "snapshots": snapshots.listing()})


@app.post("/api/admin/hmc/backup")
def admin_backup_take(request: Request) -> Response:
    """201 only once the archive is complete on disk (written aside, fsynced,
    renamed): HMC starts zerobyte on this response."""
    err = _governor(request)
    if err:
        return err
    if not request.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"error": "expected application/json"}, status_code=415)
    try:
        snap = snapshots.create("hmc", VERSION)
    except snapshots.Busy:
        return JSONResponse({"error": "a snapshot is already being written"}, status_code=409)
    except (OSError, sqlite3.Error):
        return JSONResponse({"error": "the snapshot could not be written"}, status_code=500)
    return JSONResponse(snap, status_code=201)


@app.get("/api/admin/hmc/backup/{snap_id}")
def admin_backup_get(snap_id: str, request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    path = snapshots.path_of(snap_id)
    if path is None:
        return JSONResponse({"error": "no such snapshot"}, status_code=404)
    return FileResponse(path, filename=snap_id, media_type="application/octet-stream")


# --- the app's menu, contract 2.0 §4 Menu (app/menu.py, HMC#557) ------------
#
# The Administration page is gone: HMC draws these nodes in Settings › Apps › hmtrip.

def _actor(request: Request) -> str:
    return request.headers.get("x-hm-actor", "?")[:64]


@app.get("/api/menu")
def menu_nodes(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(menu.menu(con))
    finally:
        con.close()


@app.get("/api/menu/status")
def menu_status(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    stored = (sum(f.stat().st_size for f in STORAGE.glob("*") if f.is_file())
              if STORAGE.exists() else 0)
    con = _con()
    try:
        return JSONResponse(menu.status(con, VERSION, _jobs.unfinished_tasks, stored))
    finally:
        con.close()


@app.get("/api/menu/membership")
def menu_membership(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(menu.membership(con))
    finally:
        con.close()


@app.put("/api/menu/membership")
async def menu_membership_set(request: Request) -> Response:
    """The whole form at once: per trip it carries, the members (app/menu.py set_membership)."""
    err = _governor(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "expected a JSON object"}, status_code=400)
    con = _con()
    try:
        done = menu.set_membership(con, body)
    finally:
        con.close()
    if isinstance(done, str):
        return JSONResponse({"error": done}, status_code=400)
    added, removed = done
    print(f"[menu] membership by {_actor(request)}: {added} added, {removed} removed", flush=True)
    return JSONResponse({"ok": True, "message": f"{added} added, {removed} removed"})


@app.get("/api/menu/extractions")
def menu_extractions(request: Request, lines: int = Query(50, ge=1, le=500)) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(menu.extractions(con, lines))
    finally:
        con.close()


async def _menu_body(request: Request) -> dict | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _plugin_answer(request: Request, what: str, problem: str, message: str = "Saved.") -> Response:
    """The reply of a Plugins write: the problem in words (400), or ok with the message. The body
    is never logged, since the key form carries a secret; the log says who did what."""
    if problem:
        return JSONResponse({"error": problem}, status_code=400)
    print(f"[menu] {what} by {_actor(request)}", flush=True)
    return JSONResponse({"ok": True, "message": message})


@app.get("/api/menu/plugins/places")
def menu_places(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(menu.places_state(con))
    finally:
        con.close()


@app.post("/api/menu/plugins/places/check")
def menu_places_check(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        ok, message = menu.check_places(con)
    finally:
        con.close()
    return JSONResponse({"ok": True, "message": message} if ok else {"error": message},
                        status_code=200 if ok else 400)


@app.get("/api/menu/plugins/places/key")
def menu_places_key(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    return JSONResponse(menu.places_key_values())


@app.post("/api/menu/plugins/places/key")
async def menu_places_key_set(request: Request) -> Response:
    """The key form: write-only. A new key (or a removed one) makes every lookup stale, so the
    cache goes and the places are looked up again with the new key."""
    err = _governor(request)
    if err:
        return err
    body = await _menu_body(request)
    if body is None:
        return JSONResponse({"error": "expected a JSON object"}, status_code=400)
    con = _con()
    try:
        done = menu.set_places_key(con, body)
        looked_up = False
        if not isinstance(done, str) and done[0]:
            con.execute("DELETE FROM place_info")
            con.commit()
            looked_up = bool(gplaces.get_key(con))
    finally:
        con.close()
    if isinstance(done, str):
        return _plugin_answer(request, "places key", done)
    if looked_up:
        _start_gplaces_refresh()
    return _plugin_answer(request, "places key" if done[0] else "places key unchanged", "", done[1])


@app.get("/api/menu/plugins/feeds")
def menu_feeds(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    con = _con()
    try:
        return JSONResponse(menu.feeds_list(con))
    finally:
        con.close()


@app.post("/api/menu/plugins/feeds")
async def menu_feeds_add(request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    body = await _menu_body(request)
    if body is None:
        return JSONResponse({"error": "expected a JSON object"}, status_code=400)
    con = _con()
    try:
        done = menu.add_feed(con, body)
    finally:
        con.close()
    if not done and DEALS_ON:
        deals.wake()        # a new feed is fetched now, not at the next three-hour turn
    return _plugin_answer(request, "feed add", done, "Feed added. It is fetched within a minute.")


@app.post("/api/menu/plugins/feeds/{feed_id}/{what}")
async def menu_feed(feed_id: int, what: str, request: Request) -> Response:
    err = _governor(request)
    if err:
        return err
    if what not in ("edit", "remove"):
        return JSONResponse({"error": "not found"}, status_code=404)
    body = await _menu_body(request)
    if body is None:
        return JSONResponse({"error": "expected a JSON object"}, status_code=400)
    con = _con()
    try:
        done = (menu.edit_feed if what == "edit" else menu.remove_feed)(con, feed_id, body)
    finally:
        con.close()
    if done is None:
        return JSONResponse({"error": "no such feed"}, status_code=404)
    if not done and what == "edit" and DEALS_ON:
        deals.wake()
    return _plugin_answer(request, f"feed {feed_id} {what}", done,
                          "Saved." if what == "edit" else "Feed removed.")


def _places_soon(con: sqlite3.Connection) -> None:
    """A booking typed in by hand gets its hours and its point now rather than tonight."""
    if gplaces.get_key(con):
        _start_gplaces_refresh()


def _start_gplaces_refresh() -> None:
    """A new key (or a fresh push from HMC) is a new account's view of the
    world: look every place up again in the background, same as the admin
    form's own save."""
    def _run():
        c = _con()
        try:
            gplaces.refresh(c, log=lambda m: print(m, flush=True))
        except Exception as e:                                      # noqa: BLE001
            print(f"[gplaces] {type(e).__name__}: {e}", flush=True)
        finally:
            c.close()
    threading.Thread(target=_run, daemon=True, name="gplaces").start()


# /admin/totp and /admin/totp/confirm were REMOVED 2026-08-22, with the
# "Two-factor" section of the administration page that reached them. They were a
# second copy of /settings/totp — same _guard, same begin_totp, same totp_uri —
# and two things were wrong with that, both of them rules. A control over YOUR
# OWN account does not belong on the instance page (hmkit blocks/admin.md opens
# with exactly this bug, in this app). And a security path implemented twice is
# a security path where one copy is eventually wrong: this one had already
# drifted, losing the "sign-in is unchanged until you confirm" wording and the
# cancel link. Every account reaches its own two-factor at /settings.


# --- no export, snapshot or import here (2.44.0) ---------------------------
#
# Backups are HMC's: Backup, its schedule and Back up now sit on the app's page
# there, and the migrate path (back up, remove, install, import) puts the app
# directory back before the first start. An app's own Admin holds no copy of
# what HMC owns , so the
# `/admin/export`, `/admin/import` and `/admin/snapshot` routes went with their
# forms. HMC calls none of them. What it does call is /api/admin/hmc/backup
# above, and that stays. `app/portability.py` stays too: a snapshot is its
# index-only export, and `python -m app.snapshots` still takes one standalone.


# --- HMC's settings, contract 2.0 (hmtrip#182, app/settings_store.py) ------------
#
# What a save on the old admin page did at once now follows a new copy from HMC. The
# Places key and the feed list are not HMC's any more: the menu's Plugins routes above
# do what a new key (every place looked up again) and a new feed (fetched now) need.

settings_store.on_change(lambda before, after: _people_rows())


def _people_rows() -> None:
    """A row for every person HMC lists, at the first copy and every change (hmtrip#182)."""
    if settings_store.STATE is None:
        return
    con = _con()
    try:
        accounts.sync_people(con, settings_store.STATE.people)
        # Contract 2.8: every household person is a traveller, bound, at every read of state.
        travellers.sync_household(con)
    finally:
        con.close()


def _deals_first_turn() -> None:
    if DEALS_ON:
        deals.wake()        # its turn at start found no feeds: the copy was not here yet


# hmtrip#182 (contract 2.0, spec.md §4 App state): the copy arrives on a thread after the
# app serves (hmkit 6.16.2), so the hooks are registered first. The tests hold a stand-in
# (tests/conftest.py) and start() leaves it alone.
settings_store.on_first(_people_rows)
settings_store.on_first(_deals_first_turn)
settings_store.start()


# --- the mount gate itself (hmkit contract/spec.md §2) ---------------------
#
# Wrapped LAST, after every route above is registered on the FastAPI instance,
# and reassigns the name uvicorn imports (`app.web:app`): a request is
# stripped of its base path — or refused a 404 outside it — before FastAPI's
# own routing ever sees it. A no-op with HMTRIP_BASE_PATH unset.
#
# `fastapi_app` keeps the un-wrapped instance reachable for anything that
# needs FastAPI's own introspection (`.routes` — tests/test_web.py checks
# every rendered form action resolves to a real route) rather than an opaque
# ASGI callable.
from . import api_v1

api_v1.install(app)
fastapi_app = app
app = mount.MountMiddleware(app)
