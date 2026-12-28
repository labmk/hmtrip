"""Base-path mounting (hmkit contract/spec.md §2).

HMC may serve this app under a name prefix instead of at the origin's root, so
every route it declares stays reachable at a name that never collides with
another app on the same shared origin. `HMTRIP_BASE_PATH`, default `/`.
Accepts `/` or `/<name>` matching `^/[a-z][a-z0-9]{1,23}$`; anything else
refuses startup naming the variable — a malformed base is a misconfiguration
that must fail loudly at start, not serve 404s until somebody notices.

`BASE` is `""` for `/` and `/<name>` otherwise, so `url(p) = BASE + p` is
exactly `p` when standalone. **Every root-relative URL the app emits goes
through `url()`** — explicit, not an output rewriter, because a rewriter
misses JS, JSON and headers silently, and `url()` is grep-able so a test can
prove its absence.
"""
from __future__ import annotations

import os
import re
import sys

_PATTERN = re.compile(r"^/[a-z][a-z0-9]{1,23}$")


def _base_path() -> str:
    raw = os.environ.get("HMTRIP_BASE_PATH", "/")
    if raw == "/":
        return ""
    if not _PATTERN.match(raw):
        sys.exit(
            "HMTRIP_BASE_PATH must be \"/\" or \"/<name>\" matching "
            f"^/[a-z][a-z0-9]{{1,23}}$ (hmkit contract/spec.md §2), got {raw!r}"
        )
    return raw


# Computed once at import, like every other environment-read constant here
# (HMTRIP_DB, HMTRIP_STORAGE in web.py) — tests that need a different value
# monkeypatch the environment and `importlib.reload(mount)`.
BASE = _base_path()
# Instance-clean (hmkit contract 2.23, spec.md §2 rule 8): HMC may run this image twice, as
# /hmtrip and /hmtripanna. Everything hmtrip names itself by (the contract's `app`, the token's
# apps entry, hm:// URIs, storage and cache names, its HMC app key) is NAME, never a literal.
NAME = BASE.lstrip("/") or "hmtrip"
# What a person sees for this install, in the web manifest (contract 2.23, `HMTRIP_DISPLAY_NAME`).
DISPLAY = os.environ.get("HMTRIP_DISPLAY_NAME", "").strip() or "HMTrip"


def base() -> str:
    """`BASE`, through a function rather than a bare import — a bare
    `from .mount import BASE` copies today's value and goes stale across a
    test's `importlib.reload(mount)`, where a function stays live because its
    own `__globals__` is this module's (reloaded) namespace."""
    return BASE


def url(p: str) -> str:
    """`BASE + p` for a root-relative `p`.

    Every emitted root-relative URL goes through this: HTML
    href/src/action/formaction, every `RedirectResponse`, `Location` headers,
    the manifest's `start_url`/`scope`/icons, `icon_url`, and the service
    worker's own cached paths and registration.
    """
    assert p.startswith("/"), f"url() takes a root-relative path, got {p!r}"
    return BASE + p


class MountMiddleware:
    """Outermost ASGI middleware; a no-op with BASE empty.

    With a non-empty BASE: `BASE` alone redirects 308 to `BASE/`, and `/`
    302 to `BASE/`; `BASE/...`
    is served with the prefix stripped from `scope["path"]` (and
    `scope["root_path"]` set to `BASE`), so every route underneath sees the
    same path it would standalone; anything else is 404 — HMC is the only
    thing that may put another app's traffic on this origin, and it always
    addresses this app under `BASE`.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not BASE or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path == BASE:
            await _redirect(send, BASE + "/")
            return
        if path == "/":
            # Only the app's own hostname ever sends "/" here: on HMC's origin
            # Traefik gives "/" to HMC. So the LAN break-glass address and the
            # app's own tunnel keep working while mounted. 302, not 308: unenroll takes the base path away again.
            await _redirect(send, BASE + "/", 302)
            return
        if path.startswith(BASE + "/"):
            scope = dict(scope)
            scope["path"] = path[len(BASE):]
            scope["root_path"] = scope.get("root_path", "") + BASE
            await self.app(scope, receive, send)
            return
        await _not_found(send)


async def _redirect(send, location: str, status: int = 308) -> None:
    await send({"type": "http.response.start", "status": status,
               "headers": [(b"location", location.encode())]})
    await send({"type": "http.response.body", "body": b""})


async def _not_found(send) -> None:
    await send({"type": "http.response.start", "status": 404,
               "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"not found"})
