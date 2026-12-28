"""The app's menu: hmtrip's administration, drawn by HMC (contract 2.2 §4 Menu, HMC#557).

Under managed only hmtrip keeps its working screens and Settings (the person's own), nothing else.
What the Administration page showed and did is here as `hm-menu/1` nodes HMC draws in Settings ›
Apps › hmtrip: the status, who belongs to which trip, and the recent extractions. HMC's own
settings (the keys, the theme, the home) are its `configuration` node and are not repeated here;
the people and their levels are HMC's People.

Plugins is `place: plugins` (contract 2.12, hmkit blocks/plugins.md): what the app reads from or asks
of a third party is set up here by the household's admin, once, and HMC draws it in the app's card
under that caption. The values are the app's own (app/plugins.py): the Google Places key, sealed and
write-only, and the list of deal feeds. HMC's settings no longer hold them.

Every route takes the governor's token only (web.py `_governor`): HMC has already decided that the
person may act and names them in `X-HM-Actor`, which goes into the log and is never authority.
Reason: an admin page inside the app was a second door into the household's
controls.

The menu is read when HMC opens the app's group, so it is built from the database each time: the
membership form carries one `set` per trip with the people as its choices."""
from __future__ import annotations

import sqlite3
import urllib.error

from . import accounts, deals, gplaces, i18n, plugins, purposes, settings_store

LANGS = ("en", "de", "ru")


def _t(key: str, **kw) -> dict:
    """One i18n key in every language the app speaks."""
    return {lang: i18n.translator(lang)(key, **kw) for lang in LANGS}


def _node(i: str, title: dict, kind: str, **k) -> dict:
    return {"id": i, "title": title, "kind": kind, **k}


def _p(en: str, de: str, ru: str) -> dict:
    return {"en": en, "de": de, "ru": ru}


def _key(trip_id: int) -> str:
    return f"trip_{trip_id}"


def _trips(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute("SELECT id, name, archived FROM trips ORDER BY id DESC").fetchall()


def menu(con: sqlite3.Connection) -> dict:
    """`GET <menu>`: the nodes, with hmtrip's own ids and routes (HMC prefixes and rewrites both)."""
    f = lambda key, label: {"key": key, "label": label}
    people = accounts.people_rows(con)
    choices = [str(u["id"]) for u in people]
    labels = {str(u["id"]): u["display_name"] or u["username"] for u in people}
    en = i18n.translator("en")
    trips = [{"key": _key(r["id"]), "type": "set", "label": r["name"],
              "choices": choices, "choices_labels": labels,
              **({"help": en("archived")} if r["archived"] else {})} for r in _trips(con)]
    return {"children": [
        _plugins(),
        # `place` (contract 2.2): the status facts sit in HMC's Status and deployment. The
        # membership form and the extractions log are the app's own and stay in App specifics.
        _node("status", _t("health"), "facts", place="status", read="api/menu/status", fields=[
            f("version", {"en": "Version", "de": "Version", "ru": "Версия"}),
            f("queue", {"en": "Documents waiting to be read", "de": "Dokumente in der Warteschlange",
                        "ru": "Документы в очереди"}),
            f("storage", {"en": "Documents stored", "de": "Gespeicherte Dokumente",
                          "ru": "Хранится документов"}),
            f("reader", {"en": "Document reader", "de": "Dokumentleser", "ru": "Распознавание"}),
            f("trips", {"en": "Trips", "de": "Reisen", "ru": "Поездки"}),
            f("documents", {"en": "Documents", "de": "Dokumente", "ru": "Документы"}),
            f("items", {"en": "Records", "de": "Einträge", "ru": "Записи"}),
            f("people", {"en": "People", "de": "Personen", "ru": "Люди"}),
            f("places", {"en": "Google Places", "de": "Google Places", "ru": "Google Places"}),
        ]),
        # The whole matrix in one form: what comes back for a trip is its members, so an
        # unticked person is removed. A trip the form did not carry is left alone (web.py).
        _node("membership", _t("tripsAndMembership"), "form", read="api/menu/membership",
              submit={"method": "PUT", "path": "api/menu/membership"}, form=trips),
        _node("extractions", _t("recentExtractions"), "log", read="api/menu/extractions"),
    ]}


def _plugins() -> dict:
    """The household's plugins: the Google Places key (state, Check, the key form) and the deal
    feeds (a list with Add, Edit and Remove)."""
    f = lambda key, label: {"key": key, "label": label}
    p = "api/menu/plugins"
    return _node("plugins", _p("Plugins", "Plugins", "Плагины"), "group", place="plugins", children=[
        _node("plugins/places", _p("Google Places", "Google Places", "Google Places"), "group", children=[
            _node("plugins/places/state", _p("State", "Zustand", "Состояние"), "facts",
                  read=f"{p}/places", fields=[
                      f("key", _p("Key", "Schlüssel", "Ключ")),
                      f("looked", _p("Places looked up", "Nachgeschlagene Orte", "Найдено мест")),
                      f("last", _p("Last lookup", "Letzte Abfrage", "Последний запрос"))],
                  commands=[{"id": "check", "label": _p("Check the key", "Schlüssel prüfen", "Проверить ключ"),
                             "method": "POST", "path": f"{p}/places/check"}]),
            _node("plugins/places/key", _p("API key", "API-Schlüssel", "Ключ API"), "form",
                  read=f"{p}/places/key", submit={"method": "POST", "path": f"{p}/places/key"}, form=[
                      {"key": "key", "type": "secret", "label": "Google Places API key",
                       "help": "Opening hours for places. Never shown again; leave empty to keep the key."},
                      {"key": "remove", "type": "bool", "label": "Remove the stored key", "default": False,
                       "help": "Places are no longer looked up."}]),
        ]),
        _node("plugins/feeds", _p("Deal feeds", "Angebots-Feeds", "Ленты предложений"), "resource",
              list=f"{p}/feeds",
              create={"submit": {"method": "POST", "path": f"{p}/feeds"}, "form": [
                  {"key": "address", "type": "string", "label": "Feed address",
                   "help": "An https RSS feed address. With none listed, Deals is off and nothing is fetched."}]},
              actions=[
                  {"id": "edit", "label": _p("Change", "Ändern", "Изменить"), "method": "POST",
                   "path": f"{p}/feeds/{{id}}/edit",
                   "form": [{"key": "address", "type": "string", "label": "Feed address"}]},
                  {"id": "remove", "label": _p("Remove", "Entfernen", "Удалить"), "method": "POST",
                   "path": f"{p}/feeds/{{id}}/remove",
                   "confirm": {"word": "remove", "label": _p(
                       "The deals it brought stay until they age out.",
                       "Die Angebote bleiben, bis sie veralten.",
                       "Предложения останутся, пока не устареют.")}}]),
    ])


def status(con: sqlite3.Connection, version: str, queued: int, storage_bytes: int) -> dict:
    count = lambda t: con.execute(f"SELECT count(*) c FROM {t}").fetchone()["c"]
    pb = purposes.effective(con, "ai_extract")
    gp = gplaces.summary(con)
    if not gplaces.get_key(con):
        places = "no key"
    elif gp["last"].startswith("error"):
        places = gp["last"][:200]
    else:
        places = f"{gp['hours']} with hours, {gp['places']} places"
    return {"values": {
        "version": version,
        "queue": str(queued),
        "storage": f"{storage_bytes / 1e6:.1f} MB",
        "reader": "none" if pb["backend"] == "none" else f"{pb['backend']}:{pb['model']}",
        "trips": str(count("trips")),
        "documents": str(count("documents")),
        "items": str(count("items")),
        "people": str(len(accounts.people_rows(con))),
        "places": places,
    }}


def membership(con: sqlite3.Connection) -> dict:
    """The form's initial values: per trip, its members among HMC's people."""
    people = {u["id"] for u in accounts.people_rows(con)}
    values = {_key(r["id"]): [] for r in _trips(con)}
    for r in con.execute("SELECT trip_id, user_id FROM trip_users ORDER BY user_id"):
        if _key(r["trip_id"]) in values and r["user_id"] in people:
            values[_key(r["trip_id"])].append(str(r["user_id"]))
    return {"values": values}


def set_membership(con: sqlite3.Connection, body: dict) -> tuple[int, int] | str:
    """Apply the posted form: each `trip_<id>` key is that trip's members among HMC's people.

    A trip with no key is untouched (one created after HMC read the menu), and a row for someone
    who is not one of HMC's people (a Telegram-only sender) is never removed: the form did not show
    it. Answers (added, removed), or the problem in words, with nothing written."""
    people = {u["id"] for u in accounts.people_rows(con)}
    trips = {r["id"] for r in _trips(con)}
    wanted: dict[int, set[int]] = {}
    for k, v in body.items():
        if k == "confirm":
            continue
        tid = k.removeprefix("trip_")
        if not k.startswith("trip_") or not tid.isdigit() or int(tid) not in trips:
            return f"no such trip: {k[:40]}"
        if not isinstance(v, list) or not all(isinstance(x, str) and x.isdigit() for x in v):
            return f"{k}: a list of person ids"
        ids = {int(x) for x in v}
        if ids - people:
            return f"{k}: not one of HMC's people"
        wanted[int(tid)] = ids
    added = removed = 0
    for tid, ids in wanted.items():
        have = {r["user_id"] for r in con.execute(
            "SELECT user_id FROM trip_users WHERE trip_id=?", (tid,))} & people
        for uid in ids - have:
            con.execute("INSERT OR IGNORE INTO trip_users(trip_id, user_id) VALUES(?,?)", (tid, uid))
        for uid in have - ids:
            con.execute("DELETE FROM trip_users WHERE trip_id=? AND user_id=?", (tid, uid))
        added, removed = added + len(ids - have), removed + len(have - ids)
    con.commit()
    return added, removed


def extractions(con: sqlite3.Connection, lines: int) -> dict:
    rows = con.execute("SELECT path, engine, status, duration_ms, created_at FROM extractions "
                       "ORDER BY id DESC LIMIT ?", (lines,)).fetchall()
    return {"lines": [f"{r['created_at']}  {r['status']}  {r['engine']}  "
                      f"{r['duration_ms'] or 0} ms  {r['path']}" for r in rows]}


# --- Plugins -----------------------------------------------------------------------

def places_state(con: sqlite3.Connection) -> dict:
    """Whether a key is stored, and what the lookups did. Never the key, not even its end."""
    gp = gplaces.summary(con)
    if plugins.unreadable(con, plugins.PLACES_KEY):
        key = "stored, but it no longer opens: enter it again"
    else:
        key = "set" if gplaces.get_key(con) else "not set"
    return {"values": {"key": key, "looked": f"{gp['hours']} with hours, {gp['places']} places",
                       "last": gp["last"] or "none yet"}}


def places_key_values() -> dict:
    """The key form's initial values: the remove switch only. A secret never has one."""
    return {"values": {"remove": False}}


def set_places_key(con: sqlite3.Connection, body: dict) -> tuple[bool, str] | str:
    """Apply the key form: a typed key is stored sealed, `remove` drops it, an empty form keeps
    what is stored. Answers (changed, message), or the problem in words with nothing written."""
    key = body.get("key")
    key = key.strip() if isinstance(key, str) else ""
    if body.get("remove") is True:
        if key:
            return "type a key or tick Remove, not both"
        plugins.drop(con, plugins.PLACES_KEY)
        con.commit()
        return True, "The key is removed. Places are no longer looked up."
    if not key:
        return False, "Nothing changed: the stored key is kept."
    if len(key) < 8 or len(key) > 200 or any(c.isspace() for c in key):
        return "that does not look like an API key: a Google key is one word of letters, digits, - and _"
    try:
        plugins.put_secret(con, plugins.PLACES_KEY, key)
    except plugins.Unsealable as e:
        return str(e)
    con.commit()
    return True, "Saved. Places are looked up again."


def check_places(con: sqlite3.Connection, fetch=None) -> tuple[bool, str]:
    """Ask Google for one well-known place with the stored key and say what it answered. The
    answer names the HTTP status or the exception, never the request, which carries the key."""
    key = gplaces.get_key(con)
    if not key:
        return False, "No key is stored."
    try:
        found = (fetch or gplaces.lookup)(key, "Eiffel Tower, Paris", None, None)
    except urllib.error.HTTPError as e:
        return False, f"Google refused the key: HTTP {e.code}"
    except Exception as e:                                  # noqa: BLE001
        return False, f"Google did not answer: {type(e).__name__}"
    if not found:
        return True, "The key works; Google knew no place for the test search."
    name = (found.get("displayName") or {}).get("text") or "a place"
    return True, f"The key works: Google found {name}."


def feeds_list(con: sqlite3.Connection) -> dict:
    return {"items": [
        {"id": str(r["id"]), "title": deals.source_name(r["url"]),
         "facts": {"address": r["url"], "stored": str(con.execute(
             "SELECT count(*) FROM deals WHERE source = ?", (deals.source_name(r["url"]),)).fetchone()[0])}}
        for r in plugins.feeds(con)]}


def _address(body: dict) -> str:
    """The one https address a feed form carries, or ValueError in words."""
    raw = body.get("address")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("type the feed's address")
    urls = deals.parse_feeds(raw)
    if len(urls) != 1:
        raise ValueError("one address at a time")
    return urls[0]


def add_feed(con: sqlite3.Connection, body: dict) -> str:
    """Add the posted address to the list; "" when done, else the problem in words."""
    try:
        plugins.add_feed(con, _address(body))
    except ValueError as e:
        return _feed_problem(e)
    con.commit()
    return ""


def edit_feed(con: sqlite3.Connection, feed_id: int, body: dict) -> str | None:
    """"" when done, the problem in words, None for a feed that is not there."""
    try:
        if not plugins.edit_feed(con, feed_id, _address(body)):
            return None
    except ValueError as e:
        return _feed_problem(e)
    con.commit()
    return ""


def remove_feed(con: sqlite3.Connection, feed_id: int, body: dict) -> str | None:
    if body.get("confirm") != "remove":
        return "type remove to remove the feed"
    if not plugins.remove_feed(con, feed_id):
        return None
    con.commit()
    return ""


def _feed_problem(e: ValueError) -> str:
    """parse_feeds names the offending text; say what is wrong with it in words."""
    msg = str(e)
    return msg if msg.startswith(("at most", "that feed", "type ", "one ")) else \
        f"not an https address: {msg[:80]}"
