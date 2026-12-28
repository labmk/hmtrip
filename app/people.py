"""Travellers, and their attachment to items.

The shape the operator asked for:

    flight1  MAD->BCN, 14 Aug   persons: Mattias (3B), Selina (3C), Leo (3D)
    apt1     Málaga, 14-17 Aug  persons: Mattias, Selina, Leo
    rest1    Casa Paco, 18 Aug  persons: 3   (a number is enough)

So a person is optional at every level. A Renfe ticket yields five seats and no
names at all; a restaurant booking yields a party size and nothing else; only a
flight reliably names anyone. `item_persons` therefore allows a row with a seat
and no person, a person and no seat, or a bare count — and each of those is a
real state rather than a degraded one.

Names are matched loosely against the trip's existing people, because the same
human appears as "MATTIAS NOVAKOVI" on a boarding pass, "Mattias" in a hotel
booking and "matt" in a note. Merging those is the difference between a
timeline that says who is going where and a list of near-duplicate strangers.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata


# Titles a booking system prints and a person does not think of as their name.
# Dropped on the way IN, not only when comparing: "Mr MATTIAS NOVAKOVYANTS" is
# how Ryanair writes it and not how anybody refers to him, and a card listing
# five passengers reads as a passenger manifest rather than as a family.
HONORIFICS = {"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sr", "sra", "srta",
              "herr", "frau", "mme", "mlle", "sig", "sig.ra", "г-н", "г-жа"}


def strip_honorific(name: str) -> str:
    """"Mrs SELINA NOVAKOVYANTS" -> "SELINA NOVAKOVYANTS".

    Only leading and trailing words are considered: a title in the middle of a
    name is not a title, and "SR" at the end of an American passport name means
    senior, which is part of the name — so it is kept when it is the only thing
    that would distinguish two people. In practice that means stripping one
    leading title and nothing else.
    """
    words = str(name or "").split()
    while words and words[0].strip(".,").casefold() in HONORIFICS:
        words.pop(0)
    return " ".join(words) or str(name or "").strip()


def normalise(name: str) -> str:
    """Fold a name to a comparable key.

    Accents are stripped because airlines transliterate; ordering is ignored
    because "NOVAKOVI/MATTIAS" and "Mattias Novakovi" are one person; and
    single-letter fragments are dropped so a middle initial does not prevent a
    match.

    **Tokens are split on non-alphabetic characters, Unicode-aware.** The first
    version split on `[^A-Za-z]`, so a name written in Cyrillic folded to an
    empty key — `find_or_create` then returned None and the traveller was
    dropped from the booking with no error at all. This family's documents
    arrive in Cyrillic often enough that the image ships tesseract-rus.
    """
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    cleaned = "".join(c if c.isalpha() else " " for c in text.lower())
    parts = [p for p in cleaned.split() if len(p) > 1]
    return " ".join(sorted(parts))


def _tokens(name: str) -> set[str]:
    return set(normalise(name).split())


def key_of(name: str) -> str:
    """The comparable key of a name; one whose letters fold to nothing is matched exactly.

    A name that yields no key (a script with no case, a two-character CJK name) is matched
    exactly rather than discarded. Whatever the reason a name cannot be folded, losing a
    traveller off a booking is not an acceptable answer to it. Both sides of a comparison
    must fall back identically, or an unfoldable name would never match itself and every
    mention would create another person.
    """
    folded = " ".join(str(name or "").split())
    return normalise(folded) or folded.casefold()


def find_or_create(con: sqlite3.Connection, trip_id: int, name: str,
                   note: str = "") -> int | None:
    """Resolve a name to a person on this trip, creating one if it is new.

    A person on a trip is one appearance of a household-level traveller
    (app/travellers.py): the same human on two trips is one traveller, and what HMC is
    told about (contract 2.8 `people`). A name the operator has marked as no person
    resolves to nothing, so it never comes back on a later booking.
    """
    from . import travellers
    clean = strip_honorific(" ".join(str(name or "").split()))
    if len(clean) < 2:
        return None

    key = key_of(clean)
    known = travellers.by_key(con, key)
    if known is not None and known["state"] == "ignored":
        return None
    rows = con.execute("SELECT id, name, traveller_id FROM persons WHERE trip_id=?",
                       (trip_id,)).fetchall()
    if known is not None:
        for r in rows:
            if r["traveller_id"] == known["id"]:
                return r["id"]
    else:
        for r in rows:
            if key_of(r["name"]) == key:
                return travellers.adopt(con, r["id"], r["name"])

        # A partial match counts when one name's tokens are contained in the
        # other's: "Mattias" against "Mattias Novakovi" is the same traveller, and
        # creating a second person there would split their seats across two rows.
        mine = _tokens(clean)
        for r in rows:
            theirs = _tokens(r["name"])
            if mine and theirs and (mine <= theirs or theirs <= mine):
                # Prefer the longer, more specific spelling as the stored name.
                travellers.respell(con, r["id"], r["name"], r["traveller_id"], clean)
                return r["id"]

    tid = known["id"] if known is not None else travellers.create(con, clean)
    local = con.execute("SELECT name FROM traveller WHERE id=?", (tid,)).fetchone()["name"]
    # The trip carries the traveller's local name, so a rename reads the same everywhere.
    twin = con.execute("SELECT id FROM persons WHERE trip_id=? AND name=?",
                       (trip_id, local)).fetchone()
    if twin is not None:
        con.execute("UPDATE persons SET traveller_id=? WHERE id=?", (tid, twin["id"]))
        return twin["id"]
    cur = con.execute("INSERT INTO persons(trip_id, name, traveller_id) VALUES(?,?,?) "
                      "RETURNING id", (trip_id, local, tid))
    person_id = cur.fetchone()[0]

    # A name on a ticket links to the hmtrip user it belongs to, when there is one:
    # a stated travel name or an HMC person's name (hmtrip#182).
    # A name that matches nobody stays a plain name; no account is raised for it.
    from . import accounts
    user_id = accounts.link_traveller(con, clean)
    if user_id:
        con.execute("UPDATE persons SET user_id=? WHERE id=?", (user_id, person_id))
        con.commit()
    return person_id


_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def party_from_guests(text: str | None) -> int | None:
    """Read a head count out of a party description.

    Booking sites state the party as prose — "3 adults, 2 children (4 and 6
    years old)" — and that sentence is the ONLY record of who the stay is for.
    Without parsing it a hotel shows zero travellers while the trains show five,
    which reads as a bug in the timeline rather than a difference in what the
    documents said.

    The ages in parentheses are the trap: a naive digit scan reads "4 and 6" as
    four more guests and six more again. Only counts that immediately precede a
    person word are taken.
    """
    if not text:
        return None
    lowered = str(text).lower()
    # Drop parenthesised asides, which is where ages live.
    lowered = re.sub(r"\([^)]*\)", " ", lowered)
    total = 0
    for m in re.finditer(
            r"(\d+|" + "|".join(_COUNT_WORDS) + r")\s*"
            r"(adults?|children|child|kids?|infants?|guests?|people|persons?|pax|travellers?)",
            lowered):
        n = m.group(1)
        total += int(n) if n.isdigit() else _COUNT_WORDS[n]
    return total or None


def attach(con: sqlite3.Connection, trip_id: int, item_id: int,
           seats: list[str] | None = None,
           tickets: list[str] | None = None,
           names: list[str] | None = None,
           party_size: int | None = None) -> int:
    """Record who is on an item. Returns how many traveller rows it now has.

    Seats, tickets and names are zipped positionally when their counts agree —
    which is how the sources present them — and kept as separate unpaired facts
    when they do not. Inventing a pairing that the document did not state would
    put someone in the wrong seat, which is worse than not knowing.
    """
    seats = [s for s in (seats or []) if s]
    tickets = [t for t in (tickets or []) if t]
    names = [n for n in (names or []) if n and str(n).strip()]

    person_ids = [find_or_create(con, trip_id, n) for n in names]
    person_ids = [p for p in person_ids if p]

    def already(seat, ticket, person):
        """NULL-safe existence check.

        The UNIQUE(item_id, seat, ticket_number) index does NOT do this job:
        SQLite treats NULLs as distinct, so two rows with the same seat and no
        ticket both satisfy it and INSERT OR IGNORE inserts a duplicate. That
        made `attach` non-idempotent, and re-running it took a flight from six
        travellers to eleven. `IS` is the null-safe comparison.
        """
        return con.execute(
            "SELECT 1 FROM item_persons WHERE item_id=? AND seat IS ? "
            "AND ticket_number IS ? AND person_id IS ?",
            (item_id, seat, ticket, person)).fetchone() is not None

    def add(seat=None, ticket=None, person=None):
        if not already(seat, ticket, person):
            con.execute("INSERT INTO item_persons(item_id, person_id, seat, ticket_number) "
                        "VALUES(?,?,?,?)", (item_id, person, seat, ticket))

    lengths = {len(x) for x in (seats, tickets, person_ids) if x}
    if len(lengths) == 1 and lengths:
        # Every source agrees on how many travellers there are, which is how a
        # boarding pass or a multi-passenger ticket presents them. Zip.
        n = lengths.pop()
        for i in range(n):
            add(seats[i] if seats else None,
                tickets[i] if tickets else None,
                person_ids[i] if person_ids else None)
    else:
        # Counts disagree — two seats and three names, say. Pairing would put
        # somebody in a seat the document never gave them, so each fact is kept
        # on its own row instead. Everything is still recorded; only the
        # (unavailable) correspondence is missing.
        for i, seat in enumerate(seats):
            add(seat, tickets[i] if i < len(tickets) else None, None)
        for pid in person_ids:
            if not con.execute("SELECT 1 FROM item_persons WHERE item_id=? AND person_id=?",
                               (item_id, pid)).fetchone():
                con.execute("INSERT INTO item_persons(item_id, person_id) VALUES(?,?)",
                            (item_id, pid))

    # A bare head count, with nothing else known: still worth holding, because
    # "table for three" is the entire content of a restaurant booking.
    have = con.execute("SELECT count(*) c FROM item_persons WHERE item_id=?",
                       (item_id,)).fetchone()["c"]
    for _ in range(max(0, (party_size or 0) - have)):
        con.execute("INSERT INTO item_persons(item_id) VALUES(?)", (item_id,))
    # Never shrink: a party of five later stated as three means the booking
    # changed, and silently dropping two travellers is not this function's call.

    # CONSOLIDATE HERE, NOT ONLY AFTER A MERGE (flight2
    # listed `MATTIAS NOVAKOVYANTS`, `MATTIAS NOVAKOVYANTS — seat 27A` and
    # `1 unnamed: seats 27A`). The algorithm was right and had simply never
    # run: its only caller was `dedupe.run()`, so two readings that landed on
    # ONE record — a passenger list with no seats, then a wallet pass with the
    # seat — produced no merge to trigger it and the duplicates stayed. Live
    # data at the time: rows 12 and 95 both person 1, one with the seat, plus
    # an unnamed row holding 27A that row 95 had already claimed.
    #
    # `attach` is the only writer of item_persons, which is what makes this the
    # right layer: a rule enforced at the funnel cannot be forgotten by a new
    # caller, and every previous attempt to hold this invariant at a call site
    # was eventually called from somewhere that did not know about it.
    # BEFORE consolidating, and in that order: distributing turns a list row
    # into a single-seat row, which is what makes it a duplicate consolidate can
    # then merge away. The other way round, consolidate keeps the list row as
    # the "richer" of the two and the seats stay stuck on one person.
    distribute_seats(con, item_id)
    consolidate(con, item_id)

    return con.execute("SELECT count(*) c FROM item_persons WHERE item_id=?",
                       (item_id,)).fetchone()["c"]


def _seat_key(seat: str | None) -> str:
    """Compare seats as the aircraft numbers them, not as the document types
    them: Renfe's ticket says `05A` and its wallet pass says `5A`. Comparing the
    strings left every named passenger shadowed by an "unnamed" copy of their
    own seat."""
    text = str(seat or "").strip().upper()
    return text.lstrip("0") or text


_SEAT_TOKEN = re.compile(r"^[A-Z]?\d{1,3}[A-Z]?$")


def split_seats(value: str | None) -> list[str]:
    """A seat value that is really a LIST, split into its seats. `[]` otherwise.

    Real tickets do this: a family booking under one name arrives with
    `306 307 308 309 311` or `91, 92, 94, 95, 96` in the seat field of a single
    traveller, and that is not one person sitting in five places — it is the
    booking's seats with one passenger named.

    Deliberately strict, and the strictness is the safety: **every** token must
    look like a seat (an optional letter, one to three digits, an optional
    letter) or the whole value is left alone as one opaque seat. Splitting
    something we have merely guessed at would invent seats that no document
    states, which is worse than the duplicate this exists to remove. `12 A`
    therefore stays `12 A`: `A` carries no digit, so the value is not a list.
    """
    parts = [p for p in re.split(r"[,\s]+", str(value or "").strip().upper()) if p]
    if len(parts) < 2 or not all(_SEAT_TOKEN.match(p) for p in parts):
        return []
    return parts


def distribute_seats(con: sqlite3.Connection, item_id: int) -> int:
    """Give each seat in such a list a traveller row of its own.

    Returns how many seats were placed elsewhere.

    **Seats go to UNNAMED rows only.** `attach()` refuses to pair seats with
    names when the counts disagree, for the reason it states — inventing a
    pairing the document did not state puts somebody in the wrong seat — and a
    seat with an unknown occupant is a fact in its own right. The one inference
    made here is the one `attach()` already makes and justifies: when the counts
    agree, zip. The row carrying the list keeps the first seat that nothing else
    holds; the rest fill the seatless rows in order.

    A seat already held by another row on this item is not free, so running
    twice places nothing the second time, and a second reading of the same
    ticket collapses onto the first instead of doubling it.

    **Nothing is ever dropped.** If there are more free seats than seatless rows
    to hold them, unnamed rows are created — a ticket with eight seats is a
    booking for eight, and shrinking that is not this function's call either.
    """
    rows = con.execute(
        "SELECT id, person_id, seat, ticket_number FROM item_persons "
        "WHERE item_id=? ORDER BY id", (item_id,)).fetchall()
    placed, changed = 0, False
    for row in rows:
        seats = split_seats(row["seat"])
        if not seats:
            continue
        # Re-read: an earlier list on the same item may have filled rows since.
        current = con.execute(
            "SELECT id, person_id, seat FROM item_persons WHERE item_id=? "
            "AND id != ? ORDER BY id", (item_id, row["id"])).fetchall()
        taken = {_seat_key(r["seat"]) for r in current
                 if r["seat"] and not split_seats(r["seat"])}
        free = [s for s in seats if _seat_key(s) not in taken]
        mine = next((r["seat"] for r in current
                     if r["person_id"] and r["person_id"] == row["person_id"]
                     and r["seat"] and not split_seats(r["seat"])), None)
        if mine is not None:
            # This traveller's own seat is stated on another row, so once the
            # list has been handed out this row says nothing that row does not
            # — DELETE it rather than rewriting it to the same seat, which the
            # UNIQUE(item_id, seat, ticket_number) index refuses anyway.
            # Nothing here has to guess which seat is theirs.
            free = [s for s in free if _seat_key(s) != _seat_key(mine)]
            drop_list_row = True
        else:
            drop_list_row = False
            con.execute("UPDATE item_persons SET seat=? WHERE id=?",
                        (free.pop(0) if free else None, row["id"]))

        targets = [r["id"] for r in current if not r["seat"] and not r["person_id"]]
        for seat in free:
            if targets:
                con.execute("UPDATE item_persons SET seat=? WHERE id=?",
                            (seat, targets.pop(0)))
            else:
                con.execute("INSERT INTO item_persons(item_id, seat) VALUES(?,?)",
                            (item_id, seat))
            placed += 1
        if drop_list_row:
            con.execute("DELETE FROM item_persons WHERE id=?", (row["id"],))
        changed = True
    if changed:
        con.commit()
    return placed


def consolidate(con: sqlite3.Connection, item_id: int) -> int:
    """One row per named traveller: the richest one wins.

    Merging two records for the same flight brought both readings' traveller
    rows across — the PDF knew the names, the wallet passes knew name *and*
    seat — and the NULL-safe uniqueness check correctly saw (Ilona, no seat) and
    (Ilona, 27C) as different rows. Correct, and useless: the card then listed
    every passenger twice.

    Unnamed rows are left alone. A seat with an unknown occupant is a fact in
    its own right, and there is nothing to compare it to.

    Returns how many rows were removed.
    """
    rows = con.execute(
        "SELECT id, person_id, seat, ticket_number FROM item_persons "
        "WHERE item_id=? AND person_id IS NOT NULL ORDER BY id", (item_id,)).fetchall()
    keep: dict[int, sqlite3.Row] = {}
    drop: list[int] = []

    def richness(r) -> int:
        return (1 if r["seat"] else 0) + (1 if r["ticket_number"] else 0)

    for r in rows:
        held = keep.get(r["person_id"])
        if held is None:
            keep[r["person_id"]] = r
        elif richness(r) > richness(held):
            drop.append(held["id"])
            keep[r["person_id"]] = r
        else:
            drop.append(r["id"])
    # A seat now claimed by a named traveller is no longer an unoccupied seat.
    # The first reading of a flight knew five seats and no names; the wallet
    # passes then named them — leaving both means the card says five passengers
    # and, separately, five mystery seats with the same numbers.
    claimed = {_seat_key(r["seat"]) for r in keep.values() if r["seat"]}
    if claimed:
        for r in con.execute(
                "SELECT id, seat FROM item_persons WHERE item_id=? AND person_id IS NULL",
                (item_id,)).fetchall():
            if r["seat"] and _seat_key(r["seat"]) in claimed:
                drop.append(r["id"])

    for row_id in drop:
        con.execute("DELETE FROM item_persons WHERE id=?", (row_id,))
    if drop:
        con.commit()
    return len(drop)


def for_item(con: sqlite3.Connection, item_id: int) -> list[dict]:
    """Travellers on an item, in a shape the UI and the bot can both render."""
    rows = con.execute(
        # A traveller the operator marked as no person keeps the seat and loses the name:
        # the row stays, so marking it back as a person brings the name back.
        "SELECT ip.seat, ip.ticket_number, "
        "CASE WHEN t.state='ignored' THEN NULL ELSE p.name END AS name, "
        "CASE WHEN t.state='ignored' THEN NULL ELSE p.id END AS person_id "
        "FROM item_persons ip LEFT JOIN persons p ON p.id = ip.person_id "
        "LEFT JOIN traveller t ON t.id = p.traveller_id "
        "WHERE ip.item_id=? ORDER BY COALESCE(CASE WHEN t.state='ignored' THEN NULL ELSE p.name END, "
        "ip.seat, '')", (item_id,)).fetchall()
    return [{"name": r["name"], "seat": r["seat"],
             "ticket_number": r["ticket_number"], "person_id": r["person_id"]}
            for r in rows]


def lines(travellers: list[dict]) -> list[str]:
    """One traveller per line, with their seat beside them rather than woven
    into a sentence.

    `label()` packs everyone onto one line, which is right for a folded card and
    unreadable for a family of five with seats: it produced "Annamaria (27B),
    Annamaria, Ilona, Ilona (27C) … · 10 seats: 26A, 26B, …" — the same people
    twice and a seat list nobody can map back to a person. A list is the shape
    of the data, so it is the shape of the display.

    Unnamed seats come last: a seat with an unknown occupant is a real fact, but
    it is not a person and must not look like one.
    """
    named = [t for t in travellers if t["name"]]
    loose = [t for t in travellers if not t["name"] and t["seat"]]
    out = []
    for t in sorted(named, key=lambda t: str(t["name"])):
        seat = f" — seat {t['seat']}" if t["seat"] else ""
        ticket = f" · ticket {t['ticket_number']}" if t["ticket_number"] else ""
        out.append(f"{t['name']}{seat}{ticket}")
    if loose:
        out.append(f"{len(loose)} unnamed: seats "
                   + ", ".join(str(t["seat"]) for t in loose))
    anonymous = len(travellers) - len(named) - len(loose)
    if anonymous > 0:
        # "5 more travellers" beneath nothing reads as a bug; with names above
        # it, "more" is the whole point.
        word = "more traveller" if out else "traveller"
        out.append(f"{anonymous} {word}{'s' if anonymous > 1 else ''}")
    return out


def label(travellers: list[dict]) -> str:
    """Describe who is on an item, without hiding anything.

    Three real shapes, all of which occur in the live data:
      * names paired with seats      -> "Mattias (3B), Selina (3C)"
      * seats and nobody named       -> "5 travellers · seats 09C, 10C, ..."
      * SOME names, unpaired seats   -> both, because a first version showed only
        the one named passenger and silently dropped five seats from a Ryanair
        booking, which read as a five-seat flight carrying one person.
    """
    if not travellers:
        return ""
    named = [t for t in travellers if t["name"]]
    seats = [t["seat"] for t in travellers if t["seat"]]

    if not named:
        return (f"{len(travellers)} travellers · seats {', '.join(seats)}"
                if seats else f"{len(travellers)} travellers")

    paired = all(t["seat"] for t in named)
    people_part = ", ".join(
        f"{t['name']} ({t['seat']})" if t["seat"] else str(t["name"]) for t in named)
    if paired or not seats:
        return people_part
    # Names and seats both known but not matched to each other. Say so rather
    # than implying a pairing the document never gave.
    return f"{people_part} · {len(seats)} seats: {', '.join(seats)}"


def on_trip(con: sqlite3.Connection, trip_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT p.*, (SELECT count(*) FROM item_persons ip WHERE ip.person_id=p.id) AS items "
        "FROM persons p WHERE p.trip_id=? ORDER BY p.name", (trip_id,)).fetchall()
