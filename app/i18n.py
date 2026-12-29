"""Interface translations, loaded from files rather than compiled in.

Same mechanism as hmtree, deliberately: an operator who has learned one of these
should not have to learn the other. Two directories are scanned —

* ``app/i18n/``        — the languages shipped with the project.
* ``HMTRIP_I18N_DIR``  — a mounted directory (default ``/config/i18n``).

Drop ``de.json`` in the second one and German appears in Settings on the next
request: no rebuild, no code change. A file there overrides a bundled one of the
same code, so a deployment can fix a translation without forking anything.

**Missing keys fall back to English rather than to nothing.** A half-finished
translation then reads as mixed language, which is usable; blank labels are not.

The bot and the web UI share this table. A traveller who set Russian in the web
UI gets Russian from the bot too, because the language lives on the account, not
on the surface they happened to use.
"""
from __future__ import annotations

import glob
import json
import os
import threading
from pathlib import Path

BUNDLED = Path(__file__).parent / "i18n"
CONFIG_DIR = Path(os.environ.get("HMTRIP_I18N_DIR", "/config/i18n"))
FALLBACK = "en"

_lock = threading.Lock()
_cache: dict = {"stamp": None, "langs": None}


def _files() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for directory in (BUNDLED, CONFIG_DIR):
        if not directory.is_dir():
            continue
        for path in sorted(glob.glob(str(directory / "*.json"))):
            code = Path(path).stem
            if code.startswith("_"):        # _template.json and friends
                continue
            out[code] = Path(path)          # config wins: scanned second
    return out


def _stamp(files: dict[str, Path]):
    try:
        return tuple(sorted((c, p.stat().st_mtime) for c, p in files.items()))
    except OSError:
        return None


def _load() -> dict[str, dict]:
    files = _files()
    stamp = _stamp(files)
    with _lock:
        if _cache["langs"] is not None and _cache["stamp"] == stamp:
            return _cache["langs"]
        langs: dict[str, dict] = {}
        for code, path in files.items():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                meta = data.get("_meta") or {}
                langs[code] = {
                    "code": code,
                    "label": meta.get("label") or code,
                    # Empty values are dropped so they fall back rather than
                    # rendering as an empty label.
                    "strings": {k: v for k, v in (data.get("strings") or {}).items() if v},
                    "source": "config" if str(path).startswith(str(CONFIG_DIR)) else "bundled",
                }
            except Exception as e:                     # noqa: BLE001
                # A broken file must not take the interface down with it.
                langs[code] = {"code": code, "label": f"{code} (broken: {e})",
                               "strings": {}, "source": "error"}
        _cache["langs"], _cache["stamp"] = langs, stamp
        return langs


def available() -> list[dict]:
    return [{"code": v["code"], "label": v["label"], "source": v["source"],
             "coverage": len(v["strings"])}
            for v in sorted(_load().values(), key=lambda x: x["code"])]


def strings(code: str | None) -> dict[str, str]:
    langs = _load()
    base = dict((langs.get(FALLBACK) or {}).get("strings") or {})
    if code and code != FALLBACK and code in langs:
        base.update(langs[code]["strings"])
    return base


class T:
    """A translator bound to one language.

    Callable so call sites read as `t("upload")`, and forgiving: an unknown key
    returns the key itself rather than raising. A missing translation should
    look wrong on screen, not take the page down — and the key is usually
    legible enough to say what was meant.
    """

    __slots__ = ("code", "_s")

    def __init__(self, code: str | None):
        self.code = code if code in _load() else FALLBACK
        self._s = strings(self.code)

    def __call__(self, key: str, **kwargs) -> str:
        text = self._s.get(key, key)
        if kwargs:
            try:
                return text.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                # A translator who mangled a placeholder gets their text
                # unformatted, not a 500.
                return text
        return text


def translator(code: str | None) -> T:
    return T(code)


def calendar_date(t: T, when) -> str:
    """A date without its weekday, in the reader's language."""
    return t("calendarDate", d=when.day, month=t(f"month{when.month}"), year=when.year)


def long_date(t: T, when) -> str:
    """"Friday 14 August 2026", in the reader's language.

    `strftime` would need a system locale installed per language and would still
    give the wrong grammatical case in Russian ("14 Август" instead of "14
    августа"). The names live in the language file like everything else, so a
    translator can fix them without touching code.
    """
    days = [t(f"day{i}") for i in range(7)]
    months = [t(f"month{i}") for i in range(1, 13)]
    return t("longDate", day=days[when.weekday()], d=when.day,
             month=months[when.month - 1], year=when.year)
