"""Travellers and record handles.

Both exist because a person has to be able to *talk* about a record — "who is on
train2?", "delete rest1" — and neither a database id nor a bare seat list
supports that.
"""
from __future__ import annotations

import pytest

from app import db, people, refs
from app.extract import reconcile
from app.model import ACTIVITY, LODGING, TRANSPORT, ExtractedItem


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


def store(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.95).clean(), "machine", None)])[0]


# --- handles --------------------------------------------------------------

def test_handles_are_typed_and_numbered_per_prefix(con):
    a = store(con, TRANSPORT, mode="train", number="06021", start_local="2026-08-17T11:34:00")
    b = store(con, TRANSPORT, mode="train", number="06132", start_local="2026-08-21T13:30:00")
    c = store(con, TRANSPORT, mode="flight", number="FR123", start_local="2026-08-14T08:00:00")
    def ref(i):
        return con.execute("SELECT ref FROM items WHERE id=?", (i,)).fetchone()["ref"]
    assert ref(a) == "train1"
    assert ref(b) == "train2"
    assert ref(c) == "flight1", "numbering is per prefix, not per trip"


def test_lodging_is_apt_or_hotel_from_its_own_name(con):
    apt = store(con, LODGING, place_name="Apartamentos Sinteticos",
                start_local="2026-08-14T15:00:00")
    hotel = store(con, LODGING, place_name="Gran Hotel Ejemplo",
                  start_local="2026-08-18T15:00:00")
    def ref(i):
        return con.execute("SELECT ref FROM items WHERE id=?", (i,)).fetchone()["ref"]
    assert ref(apt) == "apt1"
    assert ref(hotel) == "hotel1"


def test_restaurant_is_rest_and_other_activities_are_act(con):
    r = store(con, ACTIVITY, place_name="Restaurante Casa Paco",
              start_local="2026-08-18T21:00:00")
    m = store(con, ACTIVITY, place_name="Museo Sorolla", start_local="2026-08-19T10:00:00")
    def ref(i):
        return con.execute("SELECT ref FROM items WHERE id=?", (i,)).fetchone()["ref"]
    assert ref(r) == "rest1"
    assert ref(m) == "act1"


def test_a_handle_is_never_reused_after_deletion(con):
    """'cancel train2' must not silently hit a different train later."""
    a = store(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T11:00:00")
    b = store(con, TRANSPORT, mode="train", number="B", start_local="2026-08-18T11:00:00")
    assert refs.resolve(con, 1, "train2") == b
    con.execute("DELETE FROM items WHERE id=?", (b,))
    con.commit()
    c = store(con, TRANSPORT, mode="train", number="C", start_local="2026-08-19T11:00:00")
    got = con.execute("SELECT ref FROM items WHERE id=?", (c,)).fetchone()["ref"]
    assert got == "train3", "a freed handle must not come back"


def test_handles_resolve_case_and_space_insensitively(con):
    a = store(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T11:00:00")
    for typed in ("train1", "TRAIN1", " Train 1 "):
        assert refs.resolve(con, 1, typed) == a
    assert refs.resolve(con, 1, "train9") is None


# --- people ---------------------------------------------------------------

def test_seats_without_names_are_still_recorded(con):
    """A Renfe ticket gives five seats and no names; the seats are the fact."""
    item = store(con, TRANSPORT, mode="train", number="06132",
                 start_local="2026-08-21T13:30:00",
                 seats=["09C", "10C", "10D"], ticket_numbers=["t1", "t2", "t3"])
    travellers = people.for_item(con, item)
    assert len(travellers) == 3
    assert {t["seat"] for t in travellers} == {"09C", "10C", "10D"}
    assert all(t["name"] is None for t in travellers)
    assert people.label(travellers).startswith("3 travellers")


def test_named_passengers_are_paired_with_their_seats(con):
    item = store(con, TRANSPORT, mode="flight", number="FR123",
                 start_local="2026-08-14T08:00:00",
                 seats=["3B", "3C"], persons=["Mattias Novakovi", "Selina Novakovi"])
    label = people.label(people.for_item(con, item))
    assert "Mattias Novakovi (3B)" in label
    assert "Selina Novakovi (3C)" in label


def test_people_are_shared_across_items_of_one_trip(con):
    store(con, TRANSPORT, mode="flight", number="FR1", start_local="2026-08-14T08:00:00",
          persons=["Mattias Novakovi"])
    store(con, LODGING, place_name="Hotel", start_local="2026-08-14T15:00:00",
          persons=["Mattias Novakovi"])
    rows = people.on_trip(con, 1)
    assert len(rows) == 1, "the same traveller must not be duplicated per booking"
    assert rows[0]["items"] == 2


def test_the_same_human_spelled_differently_is_one_person(con):
    """Airlines shout surnames; hotels use first names; notes use nicknames."""
    store(con, TRANSPORT, mode="flight", number="FR1", start_local="2026-08-14T08:00:00",
          persons=["NOVAKOVI/MATTIAS"])
    store(con, LODGING, place_name="Hotel", start_local="2026-08-14T15:00:00",
          persons=["Mattias"])
    rows = people.on_trip(con, 1)
    assert len(rows) == 1, [r["name"] for r in rows]
    # The more specific spelling wins, so the timeline shows a full name.
    assert "Novakovi" in rows[0]["name"] or "NOVAKOVI" in rows[0]["name"]


def test_accents_do_not_split_a_person(con):
    assert people.normalise("Selina Novakovi") == people.normalise("Sélina Novakovi")


def test_party_size_alone_is_enough_for_a_restaurant(con):
    """'persons: 3' with no names — the count is the whole booking."""
    item = store(con, ACTIVITY, place_name="Casa Paco",
                 start_local="2026-08-18T21:00:00", party_size=3)
    travellers = people.for_item(con, item)
    assert len(travellers) == 3
    assert people.label(travellers) == "3 travellers"


def test_unpaired_names_still_attach(con):
    """Two seats and three names: pairing would be a guess, so it is not made."""
    item = store(con, TRANSPORT, mode="train", number="X",
                 start_local="2026-08-17T11:00:00",
                 seats=["1A", "1B"], persons=["Ann Example", "Bob Example", "Cy Example"])
    travellers = people.for_item(con, item)
    names = {t["name"] for t in travellers if t["name"]}
    assert names == {"Ann Example", "Bob Example", "Cy Example"}
    seated = [t for t in travellers if t["seat"]]
    assert len(seated) == 2
    assert all(t["name"] is None for t in seated), "no invented seat assignment"


@pytest.mark.parametrize("text,expected", [
    ("3 adults, 2 children (4 and 6 years old)", 5),   # ages must not be counted
    ("1 adult, 3 children (2, 5 and 7 years old)", 4),
    ("two adults, one child", 3),
    ("4 guests", 4),
    ("a lovely stay", None),
    (None, None),
])
def test_party_size_is_read_out_of_guest_prose(text, expected):
    """The parenthesised ages are the trap: a digit scan reads '4 and 6' as ten
    more guests, and the hotel then claims fifteen travellers."""
    assert people.party_from_guests(text) == expected


def test_a_lodging_gets_travellers_from_its_guest_line(con):
    item = store(con, LODGING, place_name="Hotel Ejemplo",
                 start_local="2026-08-14T15:00:00",
                 guests="3 adults, 2 children (4 and 6 years old)")
    assert len(people.for_item(con, item)) == 5


def test_attaching_twice_does_not_inflate_the_party(con):
    """Re-ingesting a document, or re-running a backfill, must be a no-op.

    It was not: UNIQUE(item_id, seat, ticket_number) does not dedupe rows whose
    ticket is NULL, because SQLite treats NULLs as distinct. Re-running took a
    real flight from six travellers to eleven.
    """
    item = store(con, TRANSPORT, mode="flight", number="FR1",
                 start_local="2026-08-14T08:00:00", seats=["1A", "1B", "1C"])
    first = len(people.for_item(con, item))
    for _ in range(3):
        people.attach(con, 1, item, seats=["1A", "1B", "1C"])
    assert len(people.for_item(con, item)) == first == 3


def test_unpaired_names_and_seats_are_both_shown(con):
    """A Ryanair booking names the lead passenger and lists five seats. Showing
    only the name reads as a five-seat flight carrying one person."""
    item = store(con, TRANSPORT, mode="flight", number="FR5095",
                 start_local="2026-08-14T08:00:00",
                 seats=["26A", "26B", "27A"], persons=["Mr Example Person"])
    text = people.label(people.for_item(con, item))
    assert "Example Person" in text
    assert "26A" in text and "3 seats" in text


@pytest.mark.parametrize("mode,expected", [
    ("taxi", "taxi1"), ("tram", "tram1"), ("sub", "metro1"),
    ("metro", "metro1"), ("walk", "walk1"), ("bus", "bus1"),
])
def test_transfer_modes_get_their_own_handles(con, mode, expected):
    """A connecting hop is a step in the chain and deserves a handle that says
    what it was; everything used to fall back to `trip1`."""
    i = store(con, TRANSPORT, mode=mode, number="", start_local="2026-08-17T11:00:00")
    assert con.execute("SELECT ref FROM items WHERE id=?", (i,)).fetchone()["ref"] == expected


def test_a_cyrillic_name_is_not_silently_dropped(con):
    """normalise() split on [^A-Za-z], so a name written in Cyrillic folded to
    an empty key, find_or_create returned None, and the traveller vanished off
    the booking with no error. This family's documents arrive in Cyrillic often
    enough that the image ships tesseract-rus."""
    item = store(con, TRANSPORT, number="06021")
    assert people.attach(con, 1, item, names=["Mr MATTIAS NOVAKOVYANTS",
                                              "Селина Новаковянц"]) == 2
    label = people.label(people.for_item(con, item))
    assert "Селина" in label


def test_the_same_cyrillic_name_resolves_to_one_person(con):
    first = people.find_or_create(con, 1, "Селина Новаковянц")
    assert first == people.find_or_create(con, 1, "СЕЛИНА НОВАКОВЯНЦ")


def test_a_seat_claimed_by_a_named_traveller_stops_being_a_mystery_seat(con):
    """The PDF knew five seats and no names; the wallet passes then named them.
    Keeping both made the card show five passengers plus five unnamed seats
    carrying the same numbers."""
    item = store(con, TRANSPORT, number="FR5095")
    people.attach(con, 1, item, seats=["26A", "26B"])
    people.attach(con, 1, item, names=["Ilona A"], seats=["26A"])
    people.consolidate(con, item)
    rows = people.for_item(con, item)
    assert len(rows) == 2
    assert {(r["name"], r["seat"]) for r in rows} == {("Ilona A", "26A"), (None, "26B")}


def test_travellers_render_one_per_line_with_the_seat_beside_the_name(con):
    item = store(con, TRANSPORT, number="FR1")
    people.attach(con, 1, item, names=["Ilona A", "Mattias A"], seats=["27C", "27A"])
    assert people.lines(people.for_item(con, item)) == [
        "Ilona A — seat 27C", "Mattias A — seat 27A"]


def test_a_zero_padded_seat_is_the_same_seat(con):
    """Renfe's ticket says 05A and its wallet pass says 5A."""
    item = store(con, TRANSPORT, number="06021")
    people.attach(con, 1, item, seats=["05A"])
    people.attach(con, 1, item, names=["Ilona A"], seats=["5A"])
    people.consolidate(con, item)
    assert people.lines(people.for_item(con, item)) == ["Ilona A — seat 5A"]


def test_a_title_is_not_part_of_a_name(con):
    """"Mr MATTIAS NOVAKOVYANTS" is how Ryanair writes it and not how anyone
    refers to him; a card of five passengers should read as a family."""
    assert people.strip_honorific("Mr MATTIAS NOVAKOVYANTS") == "MATTIAS NOVAKOVYANTS"
    assert people.strip_honorific("Mrs. Selina Hartmannova") == "Selina Hartmannova"
    assert people.strip_honorific("Ilona Novakovyants") == "Ilona Novakovyants"


def test_a_name_that_is_only_a_title_is_left_alone(con):
    """Stripping it to nothing would lose the traveller entirely."""
    assert people.strip_honorific("Mr") == "Mr"


def test_the_same_person_with_and_without_a_title_is_one_person(con):
    item = store(con, TRANSPORT, number="FR1")
    people.attach(con, 1, item, names=["Mr MATTIAS NOVAKOVYANTS"])
    people.attach(con, 1, item, names=["MATTIAS NOVAKOVYANTS"])
    people.consolidate(con, item)
    assert len(people.for_item(con, item)) == 1


def test_attaching_consolidates_without_waiting_for_a_merge(con):
    """The live flight2, exactly as the operator found it on 2026-08-29:

        MATTIAS NOVAKOVYANTS
        MATTIAS NOVAKOVYANTS — seat 27A
        1 unnamed: seats 27A

    `consolidate()` handles all three of those and had simply never run on this
    record: its only caller was `dedupe.run()`, so two readings that landed on
    ONE item — a passenger list with no seats, then the wallet pass with the
    seat — produced no merge and therefore no consolidation. Nothing below
    calls it; `attach` has to.
    """
    item = store(con, TRANSPORT, number="FR5095")
    people.attach(con, 1, item, seats=["27A"])                       # the PDF
    people.attach(con, 1, item, names=["MATTIAS NOVAKOVYANTS"])      # the list
    people.attach(con, 1, item, names=["MATTIAS NOVAKOVYANTS"], seats=["27A"])
    assert people.lines(people.for_item(con, item)) == \
        ["MATTIAS NOVAKOVYANTS — seat 27A"]


# --- a seat list is not one person's seat ---------------------------------

def test_a_seat_list_is_split_only_when_every_token_is_a_seat():
    from app import people as pp
    assert pp.split_seats("306 307 308 309 311") == ["306", "307", "308", "309", "311"]
    assert pp.split_seats("91, 92, 94, 95, 96") == ["91", "92", "94", "95", "96"]
    assert pp.split_seats("27A 27B") == ["27A", "27B"]
    # Left alone: one seat, and anything with a token that is not seat-shaped.
    assert pp.split_seats("27A") == []
    assert pp.split_seats("12 A") == [], "no digit in the second token"
    assert pp.split_seats("coach 4 seat 12") == []
    assert pp.split_seats("") == [] and pp.split_seats(None) == []


def test_the_travellers_seat_is_kept_and_the_rest_are_distributed(con):
    """Live `train1` on trip 2, exactly as it stood on 2026-08-29: the ticket's
    whole seat list on one traveller, beside that traveller's own single seat
    from another reading, and four unnamed rows with nothing."""
    item = store(con, TRANSPORT, number="2KXHXH48")
    people.attach(con, 1, item, names=["Mattias Novakovyants"], seats=["306"],
                  tickets=["2KXHXH48"], party_size=5)
    con.execute("INSERT INTO item_persons(item_id, person_id, seat, ticket_number) "
                "SELECT ?, id, '306 307 308 309 311', '2KXHXH48' FROM persons "
                "WHERE trip_id=1", (item,))
    con.commit()
    people.distribute_seats(con, item)
    people.consolidate(con, item)
    rows = people.for_item(con, item)
    assert len(rows) == 5, [dict(r) for r in rows]
    assert sorted(r["seat"] for r in rows) == ["306", "307", "308", "309", "311"]
    named = [r for r in rows if r["name"]]
    assert len(named) == 1 and named[0]["seat"] == "306", \
        "his own stated seat, never a guessed one"


def test_with_no_stated_seat_the_counts_zip(con):
    """Live `train4`: no single-seat row anywhere, so the only inference left is
    the one `attach()` already makes when the counts agree — zip."""
    item = store(con, TRANSPORT, number="AF48G45X")
    people.attach(con, 1, item, names=["Mattias Novakovyants"],
                  seats=["91, 92, 94, 95, 96"], party_size=5)
    rows = people.for_item(con, item)
    assert sorted(r["seat"] for r in rows) == ["91", "92", "94", "95", "96"]
    assert sum(1 for r in rows if r["name"]) == 1


def test_a_second_reading_of_the_same_list_adds_nothing(con):
    """The same ticket read twice, punctuated differently — which is how it
    reached the live database."""
    item = store(con, TRANSPORT, number="AF48G45X")
    people.attach(con, 1, item, names=["Mattias Novakovyants"],
                  seats=["91, 92, 94, 95, 96"], party_size=5)
    people.attach(con, 1, item, names=["Mattias Novakovyants"],
                  seats=["91 92 94 95 96"])
    rows = people.for_item(con, item)
    assert len(rows) == 5, [dict(r) for r in rows]
    assert sorted(r["seat"] for r in rows) == ["91", "92", "94", "95", "96"]


def test_more_seats_than_travellers_grows_the_party(con):
    """A ticket with eight seats is a booking for eight. Dropping the ones that
    do not fit is the failure this codebase is built against."""
    item = store(con, TRANSPORT, number="X1")
    people.attach(con, 1, item, names=["Ilona A"], seats=["1 2 3 4"])
    rows = people.for_item(con, item)
    assert sorted(r["seat"] for r in rows) == ["1", "2", "3", "4"]
    assert len(rows) == 4


def test_a_single_seat_is_never_touched(con):
    item = store(con, TRANSPORT, number="X2")
    people.attach(con, 1, item, names=["Ilona A"], seats=["27C"], party_size=2)
    assert people.distribute_seats(con, item) == 0
    assert [r["seat"] for r in people.for_item(con, item) if r["name"]] == ["27C"]
