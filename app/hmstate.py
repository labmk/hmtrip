"""hmstate: an app's settings and people, pulled from HMC (contract 2.1, spec.md §4 App state).

Vendored into every app beside hmtoken.py, stdlib only. HMC is the one store: the app holds the
state in memory, never in its database, and HMC answers a held request the moment it changes.

    state = hmstate.from_env("HMTRIP", "hmtrip")   # HMTRIP_HMC_URL, HMTRIP_HMC_APP_KEY
    state.start()                                  # returns at once; fetches, then long-polls
    state.ready.wait(5)                            # optional: the first copy, if HMC answers
    state.get("units")                             # a value; a secret's too, in memory only
    hmstate.level(claims, "hmtrip")                # "user", "admin" or None (answer 403)
    state.sync_boards.get(sub)                     # the photo app only (1.66): a person's board

Why pull, not push: a pushed copy needs an
owner flag, a read-only page, a 409 on the app's own route and a release path, all to keep two
stores agreeing. With one store there is nothing to agree. Why a long poll, not a header on each
request: HMC is not in the request path (Traefik routes `/<app>` to the app directly).

Why `start` does not wait for the first copy: HMC reads the document
from the running app at every Update, and answers `app/state` only for an app whose document
declares `settings`. An app that waited for HMC before serving was never read, so HMC kept its
old document and answered 401 for ever: a deadlock, and silent. Until the first copy every value
is unset; each new failure is logged once.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request

WAIT = 50
RETRY = 5


def level(claims, app):
    """The person's level in `app` from the token's `apps` claim, or None."""
    apps = claims.get("apps")
    lv = apps.get(app) if isinstance(apps, dict) else None
    return lv if lv in ("user", "admin") else None


class AppState:
    def __init__(self, url, key, app, wait=WAIT, timeout=10):
        if not url or not key:
            raise RuntimeError(f"{app}: HMC URL and app key are required; the app runs only under HMC")
        self.url, self.key, self.app = url.rstrip("/") + "/_hmc/api/app/", key, app
        self.wait, self.timeout = wait, timeout
        self.version, self.settings, self.people = None, {}, []
        self.household = []                 # 2.1: every person, sign_in false for a child
        self.sync_boards = {}               # 1.66, `photo_sync` apps only: {sub: board}
        self.siblings = []                  # 2.24, `file` apps only: [{app, label}], Send to targets
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.ready = threading.Event()      # set once the first copy is held
        self._said = None

    def _call(self, method, path, etag=None, timeout=None):
        req = urllib.request.Request(self.url + path, method=method)
        req.add_header("Authorization", "Bearer " + self.key)
        if etag: req.add_header("If-None-Match", f'"{etag}"')
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, None

    def refresh(self, wait=0):
        """Fetch if HMC holds another version; with `wait`, HMC holds the request up to that many
        seconds for a change. True when the copy changed; raises when HMC answers neither 200 nor
        304, so a caller can keep the copy it has."""
        path = f"state?wait={wait}" if wait and self.version else "state"
        st, body = self._call("GET", path, etag=self.version, timeout=self.timeout + (wait or 0))
        if st == 304: return False
        if st != 200: raise RuntimeError(f"app/state answered {st}")
        with self._lock:
            self.version, self.settings, self.people = body["version"], body["settings"], body["people"]
            self.sync_boards = body.get("sync_boards") or {}
            self.household = body.get("household") or []
            self.siblings = body.get("siblings") or []
        return True

    def get(self, key, default=None):
        v = self.settings.get(key)
        return default if v is None else v

    def start(self):
        """A daemon thread takes the first copy, retrying, then keeps one long poll open. Returns
        at once: the app serves its document meanwhile, which is how HMC learns it pulls."""
        threading.Thread(target=self._loop, name="hmstate", daemon=True).start()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.refresh(self.wait)
                self.ready.set()
                self._said = None
            except (OSError, RuntimeError) as e:   # keep the copy; HMC away is not a reason to stop
                if str(e) != self._said:
                    self._said = str(e)
                    print(f"[hmstate] {self.app}: {e}; retrying every {RETRY} s", flush=True)
                self._stop.wait(RETRY)

    def stop(self):
        self._stop.set()


def from_env(prefix, app, **kw):
    return AppState(os.environ.get(f"{prefix}_HMC_URL"), os.environ.get(f"{prefix}_HMC_APP_KEY"), app, **kw)
