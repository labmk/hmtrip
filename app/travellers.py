"""Travellers: the household-level people HMC is told about (contract 2.8 `people`).

`persons` is one appearance of a human on one trip; a traveller is the human. The same name on
two trips is one traveller, so HMC is asked about a person once, not once per trip, and a
rename or a binding is made once. States, as the contract names them:

    proposed   found on a document, not decided; HMC raises an Attention item for it
    bound      `handle` is a household person (HMC's People), set only by the operator's button
    ignored    the name is no person: it keeps the seat and loses the name, and a later booking
               carrying it is not proposed again

`traveller_key` holds every key a traveller has been known by, not only the current one. Reason:
documents spell a name their own way. A rename, or a merge into another traveller, would
otherwise let the next ticket with the old spelling propose the same human a second time.
"""
from __future__ import annotations

import sqlite3
import time

from . import people

STATES = ("proposed", "bound", "ignored")


def household() -> list[dict]:
    """HMC's household for this app: every enabled person (App state `household`, contract 2.1)."""
    from . import settings_store
    return list(getattr(settings_store.STATE, "household", None) or [])


def _clean(name: str) -> str:
    return " ".join(str(name or "").split())


def by_key(con: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The traveller known by this key, current or earlier."""
    return con.execute("SELECT t.* FROM traveller_key k JOIN traveller t ON t.id=k.traveller_id "
                       "WHERE k.key=?", (key,)).fetchone()


def _bound(con: sqlite3.Connection, handle: str) -> bool:
    return con.execute("SELECT 1 FROM traveller WHERE handle=?", (handle,)).fetchone() is not None


def _household_handle(con: sqlite3.Connection, key: str) -> str | None:
    """The household person whose display name folds to `key`, when nobody holds that handle."""
    for h in household():
        handle = str(h.get("handle") or "").strip()
        display = people.strip_honorific(_clean(h.get("display") or ""))
        if handle and display and people.key_of(display) == key and not _bound(con, handle):
            return handle
    return None


def create(con: sqlite3.Connection, name: str, handle: str | None = None) -> int:
    """A traveller: `proposed`, or `bound` when `handle` is given or the household already names
    this person. Does not commit."""
    clean = _clean(name)
    key = people.key_of(clean)
    handle = handle or _household_handle(con, key)
    tid = con.execute(
        "INSERT INTO traveller(name, key, handle, state, created) VALUES(?,?,?,?,?) RETURNING id",
        (clean, key, handle, "bound" if handle else "proposed", int(time.time()))).fetchone()[0]
    con.execute("INSERT INTO traveller_key(key, traveller_id) VALUES(?,?)", (key, tid))
    return tid


def adopt(con: sqlite3.Connection, person_id: int, name: str) -> int:
    """A person on a trip that has no traveller yet gets one. Returns the person's id."""
    row = con.execute("SELECT traveller_id FROM persons WHERE id=?", (person_id,)).fetchone()
    if row is not None and row["traveller_id"] is None:
        known = by_key(con, people.key_of(name))
        tid = known["id"] if known is not None else create(con, name)
        con.execute("UPDATE persons SET traveller_id=? WHERE id=?", (tid, person_id))
    return person_id


def respell(con: sqlite3.Connection, person_id: int, old: str, tid: int | None, new: str) -> None:
    """A fuller spelling of a name already on the trip ("Mattias" then "Mattias Novakovi").

    The fuller one is remembered as another key of the traveller, so it resolves next time. It
    becomes the name too, but only while nobody has chosen one: a `proposed` traveller still
    carrying the name the documents gave it."""
    if tid is None:
        if len(new) > len(old):
            con.execute("UPDATE persons SET name=? WHERE id=?", (new, person_id))
        return
    key = people.key_of(new)
    holder = by_key(con, key)
    if holder is None:
        con.execute("INSERT INTO traveller_key(key, traveller_id) VALUES(?,?)", (key, tid))
    elif holder["id"] != tid:
        return
    row = con.execute("SELECT name, state FROM traveller WHERE id=?", (tid,)).fetchone()
    if len(new) > len(old) and row["state"] == "proposed" and row["name"] == old:
        rename(con, tid, new)


def _name_error(con: sqlite3.Connection, tid: int, name: str) -> str | None:
    clean = _clean(name)
    if not clean:
        return "name is empty"
    holder = by_key(con, people.key_of(clean))
    if holder is not None and holder["id"] != tid:
        return "name is taken by another person"
    if con.execute("SELECT 1 FROM traveller WHERE name=? AND id!=?", (clean, tid)).fetchone():
        return "name is taken by another person"
    # A trip already holds somebody under that name: renaming would put two of them there.
    if con.execute("SELECT 1 FROM persons p JOIN persons q ON q.trip_id=p.trip_id "
                   "WHERE p.traveller_id=? AND q.name=? AND q.traveller_id IS NOT ?",
                   (tid, clean, tid)).fetchone():
        return "name is taken by another person"
    return None


def rename(con: sqlite3.Connection, tid: int, name: str) -> str | None:
    """The local name; every trip's person follows. An error text, or None. Does not commit."""
    err = _name_error(con, tid, name)
    if err:
        return err
    clean = _clean(name)
    key = people.key_of(clean)
    con.execute("UPDATE traveller SET name=?, key=? WHERE id=?", (clean, key, tid))
    con.execute("INSERT OR IGNORE INTO traveller_key(key, traveller_id) VALUES(?,?)", (key, tid))
    con.execute("UPDATE persons SET name=? WHERE traveller_id=?", (clean, tid))
    return None


def merge(con: sqlite3.Connection, src: int, dst: int) -> None:
    """`src` is the same human as `dst`: its trips, seats and spellings move over, then it is gone."""
    target = con.execute("SELECT name FROM traveller WHERE id=?", (dst,)).fetchone()["name"]
    for p in con.execute("SELECT id, trip_id, user_id FROM persons WHERE traveller_id=?",
                         (src,)).fetchall():
        twin = con.execute("SELECT id, user_id FROM persons WHERE trip_id=? AND traveller_id=?",
                           (p["trip_id"], dst)).fetchone()
        if twin is None:
            con.execute("UPDATE persons SET traveller_id=?, name=? WHERE id=?",
                        (dst, target, p["id"]))
            continue
        items = [r["item_id"] for r in con.execute(
            "SELECT DISTINCT item_id FROM item_persons WHERE person_id=?", (p["id"],))]
        con.execute("UPDATE item_persons SET person_id=? WHERE person_id=?", (twin["id"], p["id"]))
        if twin["user_id"] is None and p["user_id"] is not None:
            con.execute("UPDATE persons SET user_id=? WHERE id=?", (p["user_id"], twin["id"]))
        con.execute("DELETE FROM persons WHERE id=?", (p["id"],))
        for item_id in items:
            people.consolidate(con, item_id)    # the one traveller now twice on an item
    con.execute("UPDATE traveller_key SET traveller_id=? WHERE traveller_id=?", (dst, src))
    con.execute("DELETE FROM traveller WHERE id=?", (src,))


def sync_household(con: sqlite3.Connection) -> None:
    """Every household person is a bound traveller, at every read of App state.

    A traveller already known under the person's display name (a proposed one, or one the
    operator had put aside) binds to it; otherwise a new one is made with the display as its
    local name. A binding is never dropped: a person HMC renames keeps its handle, and the
    local name changes only through `PUT people/<id>`."""
    for h in household():
        handle = str(h.get("handle") or "").strip()
        display = _clean(people.strip_honorific(_clean(h.get("display") or ""))) or handle
        if not handle or not display or _bound(con, handle):
            continue
        known = by_key(con, people.key_of(display))
        if known is None:
            create(con, display, handle)
        elif known["handle"] is None:
            con.execute("UPDATE traveller SET handle=?, state='bound' WHERE id=?",
                        (handle, known["id"]))
        else:
            # Two household people with one display name: the handle tells them apart.
            create(con, f"{display} ({handle})", handle)
    con.commit()


# --- the contract's view ----------------------------------------------------

def _person(row: sqlite3.Row) -> dict:
    return {"id": str(row["id"]), "name": row["name"], "handle": row["handle"],
            "state": row["state"], "count": row["trips"]}


_SELECT = ("SELECT t.*, (SELECT count(DISTINCT trip_id) FROM persons WHERE traveller_id=t.id) "
           "AS trips FROM traveller t")


def listing(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every traveller, household people first made bound. A proposal no trip names any more
    (its trip was deleted) is dropped: nothing is left to decide."""
    sync_household(con)
    con.execute("DELETE FROM traveller WHERE state='proposed' AND NOT EXISTS "
                "(SELECT 1 FROM persons WHERE traveller_id=traveller.id)")
    con.commit()
    return con.execute(_SELECT + " ORDER BY t.name COLLATE NOCASE").fetchall()


def get(con: sqlite3.Connection, ident) -> sqlite3.Row | None:
    try:
        tid = int(str(ident))
    except ValueError:
        return None
    return con.execute(_SELECT + " WHERE t.id=?", (tid,)).fetchone()


def document(con: sqlite3.Connection) -> dict:
    """`GET people`."""
    return {"label": "trips", "people": [_person(r) for r in listing(con)]}


def update(con: sqlite3.Connection, ident, body) -> tuple[int, dict]:
    """`PUT people/<id>` with any of `{name, handle, state}`: (status, body)."""
    sync_household(con)
    row = get(con, ident)
    if row is None:
        return 404, {"error": "no such person"}
    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}
    tid = row["id"]
    handle, state = body.get("handle"), body.get("state")
    heads = {str(h.get("handle") or "").strip() for h in household()}
    if "handle" in body and (not isinstance(handle, str) or handle not in heads):
        return 400, {"error": "handle is not in the household"}
    if "state" in body and state not in STATES:
        return 400, {"error": "state is one of proposed, bound, ignored"}
    if state == "bound" and "handle" not in body and row["handle"] is None:
        return 400, {"error": "bind with a handle"}
    if state == "ignored" and (row["handle"] or "handle" in body):
        return 400, {"error": "a household person is not ignored"}

    survivor = tid
    if "handle" in body:
        other = con.execute("SELECT id FROM traveller WHERE handle=? AND id!=?",
                            (handle, tid)).fetchone()
        survivor = other["id"] if other else tid
    if "name" in body:
        if not isinstance(body["name"], str):
            return 400, {"error": "name is empty"}
        err = _name_error(con, survivor, body["name"])
        if err:
            return 400, {"error": err}

    if "handle" in body:
        if survivor != tid:
            merge(con, tid, survivor)
        else:
            con.execute("UPDATE traveller SET handle=?, state='bound' WHERE id=?", (handle, tid))
    elif state in ("ignored", "proposed") and row["handle"] is None:
        con.execute("UPDATE traveller SET state=? WHERE id=?", (state, tid))
    if "name" in body:
        rename(con, survivor, body["name"])
    con.commit()
    return 200, _person(get(con, survivor))
