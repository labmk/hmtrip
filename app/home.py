"""The household's home, as HMC pushes it (hmkit contract/spec.md §6, 1.35).

One instance setting, `home`, type `location`, ref `hm/location`. Its value is a
Location object: `{"precision": "none"}` or a point with the radius the true place
may lie within. The app only ever DRAWS it (app/export/mapview.py) and shows it
read-only on the admin page; there is no text box for it, because the postcode and
address never leave HMC - an app learns how close, not what was typed.

Stored in the same `settings` table as every other instance setting, so the one
owner-per-setting machinery (app/settings_store.py) carries it: the value is the
JSON text, sealed like the rest. Unset until HMC pushes.

`errors` is a local copy of vendor/hmkit/tools/hmcontract.py `location_errors`: that
file is a gate tool pinned for CI, not something the running image imports, and the
rules are five lines. tests/test_hmc_settings.py checks the two agree.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3

from . import settings_store

KEY = "home"
REF = "hm/location"

PRECISIONS = ("none", "country", "city", "postcode", "address")
_FIELDS = ("precision", "lat", "lon", "radius_m", "country", "region", "city", "timezone")


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def errors(val, at: str = "home") -> list[str]:
    """Why `val` is not a Location (spec §6), [] when it is."""
    if not isinstance(val, dict):
        return [f"{at}: a location value is an object"]
    errs = [f"{at}: unknown field {k!r}" for k in val if k not in _FIELDS]
    p = val.get("precision")
    if p not in PRECISIONS:
        return errs + [f"{at}: precision {p!r} is not one of {', '.join(PRECISIONS)}"]
    if p == "none":
        return errs + [f"{at}: precision none carries no {k}" for k in val if k != "precision"]
    if not (_num(val.get("lat")) and -90 <= val["lat"] <= 90):
        errs.append(f"{at}: lat is a number in -90..90")
    if not (_num(val.get("lon")) and -180 <= val["lon"] <= 180):
        errs.append(f"{at}: lon is a number in -180..180")
    if not (_num(val.get("radius_m")) and val["radius_m"] > 0):
        errs.append(f"{at}: radius_m is a positive number")
    if not (isinstance(val.get("country"), str) and re.fullmatch(r"[A-Z]{2}", val["country"])):
        errs.append(f"{at}: country is an ISO 3166 code")
    if val.get("region") is not None and not (
            isinstance(val["region"], str) and re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", val["region"])
            and val["region"][:2] == val.get("country")):
        errs.append(f"{at}: region is an ISO 3166-2 code of the country")
    for k in ("city", "timezone"):
        if val.get(k) is not None and not isinstance(val[k], str):
            errs.append(f"{at}: {k} is a string")
    return errs


def load(con: sqlite3.Connection) -> dict | None:
    """The stored Location, None when HMC has not pushed one (or the row is not a
    valid one: a map must not fail over a damaged setting)."""
    raw = settings_store.get_secret(con, KEY)
    if not raw:
        return None
    try:
        val = json.loads(raw)
    except ValueError:
        return None
    return val if not errors(val) else None


def point(val: dict | None) -> tuple[float, float, float] | None:
    """(lat, lon, radius_m) to draw, None when there is nothing to draw: unset, or
    precision none."""
    if not val or val.get("precision") == "none":
        return None
    return float(val["lat"]), float(val["lon"]), float(val["radius_m"])


def summary(val: dict | None) -> str:
    """A line for the admin page: the city (or the country) and how close, never more
    than the Location carries."""
    if not val or val.get("precision") == "none":
        return ""
    place = val.get("city") or val["country"]
    km = max(1, round(val["radius_m"] / 1000))
    return f"{place} ({val['country']}), ±{km} km"


def read(path=None) -> dict | None:
    """The stored Location from the app's database, for code with no connection of its
    own (the map renderers). One SELECT; any failure is 'no home'."""
    from . import config, db
    try:
        con = db.connect(path or config.get("db"))
    except Exception:
        return None
    try:
        return load(con)
    except Exception:
        return None
    finally:
        con.close()
