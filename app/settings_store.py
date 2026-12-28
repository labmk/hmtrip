"""Instance settings, pulled from HMC (hmkit contract/spec.md §4 App state, contract 2.0; hmtrip#182).

HMC is the one store: the document
declares `settings` (app/web.py INSTANCE_SETTINGS), HMC's Settings page edits them, and this
module holds the copy `app/hmstate.py` keeps current by a long poll. Nothing here writes a
value and nothing reaches the database: a secret lives in memory only (spec §4, "never in its
database, a log or a backup").

Why no owner flag any more: it existed so a value could be edited here OR in HMC and the two
agree. With one store there is nothing to agree, so every page shows the value and sends the
administrator to HMC.

`get_secret(con, key)` keeps its old name and shape, a string with "" for unset, so the readers
that parse a stored JSON (app/purposes.py, app/home.py) did not change. `con` is unused.

`on_change(fn)` registers `fn(before, after)`, called on the poll thread after a new copy
arrives: what a save on the old admin page did at once (the theme cache, the people rows) now
follows HMC's save. The Places key and the deal feeds are not HMC's any more (app/plugins.py).

`on_first(fn)` registers `fn()`, called once when the first copy arrives. The app serves before
it (hmkit 6.16.2: HMC reads the document from the running app, so waiting for HMC first was a
deadlock, hmtrip 2.42.0), so what needs HMC's values at start, the deals fetcher's first
turn and the people rows (app/accounts.py `sync_people`), runs then rather than at import.
"""
from __future__ import annotations

import json
import os
import sqlite3

from . import hmstate, mount

STATE = None
_hooks: list = []
_first: list = []


class _Pulled(hmstate.AppState):
    def refresh(self, wait=0):
        # Not on the first copy: that is a start, not a change, and a Places key "changing"
        # from nothing would drop every lookup at every restart.
        before, first = dict(self.settings), self.version is None
        changed = super().refresh(wait)
        if changed:
            calls = [(fn, ()) for fn in _first] if first else \
                [(fn, (before, dict(self.settings))) for fn in _hooks]
            if first:
                print(f"[settings] first copy from HMC, {len(self.settings)} key(s)", flush=True)
            for fn, args in calls:
                try:
                    fn(*args)
                except Exception as e:      # a reaction failing must not stop the poll
                    print(f"[settings] hook failed: {e}", flush=True)
        return changed


class Fixed:
    """A copy that never changes: the tests' stand-in for HMC (`use`)."""
    def __init__(self, values: dict, household: list | None = None):
        self.settings, self.people, self.version = dict(values), [], "fixed"
        self.household = list(household or [])

    def stop(self):
        pass


def use(values: dict, household: list | None = None) -> None:
    """Tests only: hold `values` (and the household) as HMC's copy."""
    global STATE
    STATE = Fixed(values, household)


def start() -> None:
    """The first copy and then the long poll, on a thread (hmstate.AppState.start): returns at
    once, every value unset until the copy. Call it after the hooks are registered. Without
    HMTRIP_HMC_URL and HMTRIP_HMC_APP_KEY hmtrip refuses to start: it runs only under HMC."""
    global STATE
    if STATE is not None:
        return
    STATE = _Pulled(os.environ.get("HMTRIP_HMC_URL"), os.environ.get("HMTRIP_HMC_APP_KEY"), mount.NAME)
    STATE.start()


def on_change(fn) -> None:
    _hooks.append(fn)


def on_first(fn) -> None:
    _first.append(fn)


def value(key: str):
    """The typed value HMC holds (its default when nothing is set), None when unset."""
    return STATE.settings.get(key) if STATE is not None else None


def get_secret(con: sqlite3.Connection | None, key: str) -> str:
    """The value as the old settings row held it: "" when unset, a JSON text for an object."""
    v = value(key)
    if v is None:
        return ""
    return json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else str(v)


def changed(before: dict, after: dict, key: str) -> bool:
    return before.get(key) != after.get(key)
