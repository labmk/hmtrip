"""Accounts and trip membership. Who may open hmtrip, and at which level, is HMC's.

hmtrip#182 part 2 (contract 2.0, hmkit contract/spec.md §3 and §4 App state): the `apps` claim
in HMC's token names the level, `user` or `admin`, and a token without an entry for hmtrip is
refused. hmtrip keeps no credential. What stays here is a `users` row per person, because trips,
memberships, deals and Immich keys are keyed by `users.id`, and `role` is rewritten from HMC's
level whenever the two differ, so the copy never decides anything.

Two roles: `admin` and `user`. Membership of a trip is a separate relation, so an admin is not
implicitly on every trip's itinerary, and a family member can be on two trips without being able
to touch a third.

Telegram senders still get a row, attached to the trip whose chat they wrote in: the bound chat is
the gate, and the row never signs in to anything.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

ADMIN = "admin"
USER = "user"


@dataclass
class Account:
    id: int
    username: str
    role: str
    telegram_id: int | None
    language: str | None = None
    travel_name: str | None = None
    social: str | None = None
    hmc_sub: str | None = None
    display_name: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN


def _row_to_account(row: sqlite3.Row) -> Account:
    return Account(row["id"], row["username"], row["role"], row["telegram_id"],
                   row["language"], row["travel_name"], row["social"], row["hmc_sub"],
                   row["display_name"])


def get(con: sqlite3.Connection, user_id: int) -> Account | None:
    row = con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _row_to_account(row) if row else None


def by_telegram(con: sqlite3.Connection, telegram_id: int) -> Account | None:
    row = con.execute("SELECT * FROM users WHERE telegram_id=?", (telegram_id,)).fetchone()
    return _row_to_account(row) if row else None


def by_hmc_sub(con: sqlite3.Connection, sub: str) -> Account | None:
    if not sub:
        return None
    row = con.execute("SELECT * FROM users WHERE hmc_sub=?", (sub,)).fetchone()
    return _row_to_account(row) if row else None


def _free_username(con: sqlite3.Connection, base: str) -> str:
    base = base or "person"
    name, n = base, 1
    while con.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
        n += 1
        name = f"{base}{n}"
    return name


def for_person(con: sqlite3.Connection, sub: str, level: str,
               display: str | None = None, email: str | None = None) -> Account:
    """The row behind HMC person `sub` at `level`: found by `hmc_sub`, else an unlinked row whose
    username is the handle is linked once (every account made before 2.43 was named by its
    handle when HMC governed it), else a new row. Role, display name and email follow HMC."""
    row = con.execute("SELECT * FROM users WHERE hmc_sub=?", (sub,)).fetchone()
    if row is None:
        row = con.execute("SELECT * FROM users WHERE hmc_sub IS NULL AND lower(username)=lower(?)",
                          (sub,)).fetchone()
        if row is not None:
            con.execute("UPDATE users SET hmc_sub=? WHERE id=?", (sub, row["id"]))
    if row is None:
        row = con.execute("INSERT INTO users(username, role, hmc_sub) VALUES(?,?,?) RETURNING *",
                          (_free_username(con, sub), USER, sub)).fetchone()
    role = ADMIN if level == ADMIN else USER
    sets = {"role": role}
    if display is not None:
        sets["display_name"] = display or None
    if email is not None:
        sets["email"] = (email or "").strip().lower() or None
    if any(row[k] != v for k, v in sets.items()):
        con.execute(f"UPDATE users SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                    (*sets.values(), row["id"]))
    con.commit()
    return get(con, row["id"])


def sync_people(con: sqlite3.Connection, people: list[dict]) -> None:
    """A row for every person HMC lists for hmtrip (app/state `people`), so a share list and a
    name on a ticket reach someone who has not opened hmtrip yet."""
    for p in people or []:
        handle = str(p.get("handle") or "").strip()
        if handle and p.get("level") in (ADMIN, USER):
            for_person(con, handle, p["level"], p.get("display") or "", p.get("email") or "")


def create(con: sqlite3.Connection, username: str, role: str = USER,
           telegram_id: int | None = None) -> Account:
    cur = con.execute("INSERT INTO users(username, role, telegram_id) VALUES(?,?,?) RETURNING id",
                      (str(username).strip(), role if role in (ADMIN, USER) else USER,
                       telegram_id))
    user_id = cur.fetchone()[0]
    con.commit()
    return get(con, user_id)


def list_all(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT u.*, (SELECT count(*) FROM trip_users tu WHERE tu.user_id=u.id) AS trips "
        "FROM users u ORDER BY u.username").fetchall()


def people_rows(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """The rows a trip can be shared with: HMC's people, not Telegram-only senders."""
    return con.execute("SELECT * FROM users WHERE hmc_sub IS NOT NULL ORDER BY "
                       "coalesce(display_name, username) COLLATE NOCASE").fetchall()


# --- identity: the person behind a name on a ticket -----------------------

def set_profile(con: sqlite3.Connection, user_id: int, *, travel_name: str | None = None,
                social: str | None = None, language: str | None = None,
                email: str | None = None) -> None:
    sets, args = [], []
    from . import people
    if email is not None:
        email = email.strip().lower()
    for column, value in (("travel_name", travel_name), ("social", social),
                          ("language", language), ("email", email)):
        if value is not None:
            text = str(value).strip()
            if column == "travel_name":
                # Stored without the title, so it matches a ticket printed
                # either way and reads as a name in the interface.
                text = people.strip_honorific(text)
            sets.append(f"{column}=?")
            args.append(text or None)
    if not sets:
        return
    args.append(user_id)
    con.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", args)
    con.commit()


def by_travel_name(con: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """The account whose stated ticket name matches this one.

    Folded through the same comparison `persons` uses, so "NOVAKOVYANTS/MATTIAS"
    on a Renfe ticket and "Mr MATTIAS NOVAKOVYANTS" on a boarding pass both
    reach the account that declared "Mattias Novakovyants". Nothing but a stated
    alias can bridge a printed passenger name and a username like `mattias` —
    which is why the alias is asked for when an account is created.
    """
    mine = _name_tokens(name)
    if not mine:
        return None
    for row in con.execute(
            "SELECT * FROM users WHERE travel_name IS NOT NULL"
    ).fetchall():
        theirs = _name_tokens(row["travel_name"])
        if not theirs:
            continue
        if mine == theirs:
            return row
        # Containment covers "Mattias Novakovyants" against "MATTIAS
        # NOVAKOVYANTS SR", but only when the shorter side names two things.
        # A single token is usually the surname, and a family shares one — so
        # matching on it would hand one person's account to their brother.
        smaller = mine if len(mine) <= len(theirs) else theirs
        if len(smaller) >= 2 and (mine <= theirs or theirs <= mine):
            return row
    return None


def _name_tokens(name: str) -> set[str]:
    from . import people
    return {t for t in people.normalise(name).split()
            if t not in people.HONORIFICS}


def link_traveller(con: sqlite3.Connection, name: str) -> int | None:
    """The user a name printed on a ticket belongs to, or None (only HMC's
    people, no placeholder accounts). A stated travel name first, then an HMC person's display
    name or handle by the same comparison; a name that matches nobody stays a plain name."""
    from . import people
    clean = people.strip_honorific(" ".join(str(name or "").split()))
    if len(clean) < 3:
        return None
    existing = by_travel_name(con, clean)
    if existing:
        return existing["id"]
    key = people.normalise(clean)
    if not key:
        return None
    for row in people_rows(con):
        for known in (row["display_name"], row["username"]):
            if known and people.normalise(known) == key:
                return row["id"]
    return None


# --- trip membership ------------------------------------------------------

def add_to_trip(con: sqlite3.Connection, trip_id: int, user_id: int) -> None:
    con.execute("INSERT OR IGNORE INTO trip_users(trip_id, user_id) VALUES(?,?)",
                (trip_id, user_id))
    con.commit()


def remove_from_trip(con: sqlite3.Connection, trip_id: int, user_id: int) -> None:
    con.execute("DELETE FROM trip_users WHERE trip_id=? AND user_id=?", (trip_id, user_id))
    con.commit()


# How many records a trip holds, carried on every row this returns so that the
# tab strip can label a trip without a query per tab. It is the same number the
# trip page prints under its title (16 items = 16 timeline entries on the live
# trip) — two places showing different totals for one trip is the kind of thing
# nobody reports and everybody stops trusting.
_ITEM_COUNT = "(SELECT COUNT(*) FROM items WHERE items.trip_id = t.id) AS items"


def trips_for(con: sqlite3.Connection, account: Account) -> list[sqlite3.Row]:
    """Trips this account may see.

    An admin sees everything — administering an instance you cannot look at is
    not a coherent job. A user sees only what they were added to.

    Archived last, so the first row is always a live trip: the trip view opens
    on `visible[0]` when none is named, and landing on a trip that finished two
    years ago is not a useful default.
    """
    if account.is_admin:
        return con.execute(
            f"SELECT t.*, {_ITEM_COUNT} FROM trips t "
            "ORDER BY t.archived, t.id DESC").fetchall()
    return con.execute(
        f"SELECT t.*, {_ITEM_COUNT} FROM trips t JOIN trip_users tu ON tu.trip_id=t.id "
        "WHERE tu.user_id=? ORDER BY t.archived, t.id DESC", (account.id,)).fetchall()


def may_access(con: sqlite3.Connection, account: Account, trip_id: int) -> bool:
    if account.is_admin:
        return True
    return con.execute("SELECT 1 FROM trip_users WHERE trip_id=? AND user_id=?",
                       (trip_id, account.id)).fetchone() is not None


def ensure_telegram_user(con: sqlite3.Connection, telegram_id: int, display: str,
                         trip_id: int | None) -> Account:
    """Find or create the account behind a Telegram sender, and put them on the trip.

    Auto-creation is safe **only because the chat is the gate**: the bot already
    refuses chats it has no trip mapping for, so reaching this function means an
    operator deliberately bound that chat. Creating accounts from arbitrary
    senders would let anyone who finds the bot mint themselves one.
    """
    existing = by_telegram(con, telegram_id)
    if existing is None:
        base = "".join(c for c in str(display or "").lower() if c.isalnum()) or "tg"
        username = base
        n = 1
        while con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            n += 1
            username = f"{base}{n}"
        existing = create(con, username, role=USER, telegram_id=telegram_id)
    if trip_id:
        add_to_trip(con, trip_id, existing.id)
    return existing
