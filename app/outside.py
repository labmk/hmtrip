"""What a rendering read outside the database (app/sync.py): a cached forecast, a map tile.

The database counts its own writes (app/moves.py); a file does not. The caches name each file
they read here, and a walk checks those files instead of rendering again. `again` is for what no
file shows: a forecast that grows old, a tile that did not come and is worth another try.

Nothing is noted unless a rendering is being watched, so a page costs nothing.
"""
from __future__ import annotations

import contextvars
import os
import time
from contextlib import contextmanager

RETRY = 600     # seconds until something that could not be had is tried again

_watching: contextvars.ContextVar["Reading | None"] = contextvars.ContextVar("outside", default=None)


def _mark(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


class Reading:
    def __init__(self):
        self.files: dict[str, tuple[int, int] | None] = {}
        self.until = float("inf")

    def holds(self) -> bool:
        return time.time() < self.until and all(_mark(p) == m for p, m in self.files.items())


@contextmanager
def watch():
    r = Reading()
    token = _watching.set(r)
    try:
        yield r
    finally:
        _watching.reset(token)


def read(path) -> None:
    """This file as it is now. Called before reading it, or right after writing it."""
    r = _watching.get()
    if r is not None:
        r.files[str(path)] = _mark(str(path))


def again(seconds: float = RETRY) -> None:
    """What was read holds no longer than this."""
    r = _watching.get()
    if r is not None:
        r.until = min(r.until, time.time() + seconds)
