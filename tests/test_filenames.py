"""Naming a document after what it is."""
from __future__ import annotations

import pytest

from app import db, filenames, people
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'T')")
    c.commit()
    return c


def add(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])[0]


def ref(con, item_id):
    """Whatever handle the item actually got — `apt1` or `hotel1` depending on
    what the record looks like. The scheme is <ref>_<who>, not <guess>_<who>."""
    return con.execute("SELECT ref FROM items WHERE id=?", (item_id,)).fetchone()["ref"]


def attach(con, item_id, name, text=""):
    cur = con.execute(
        "INSERT INTO documents(trip_id, sha256, filename, byte_size, stored_path, "
        "text_cache) VALUES(1,?,?,1,'/x',?) RETURNING id", (name + "s", name, text))
    doc_id = cur.fetchone()[0]
    con.execute("INSERT INTO item_documents(item_id, document_id) VALUES(?,?)",
                (item_id, doc_id))
    con.commit()
    return doc_id


def test_a_boarding_pass_is_named_after_its_passenger(con):
    """Six passes for one flight differ only by who is on them."""
    from app import accounts
    item = add(con, TRANSPORT, mode="flight", number="FR5095",
               start_local="2026-08-14T11:45:00")
    user = accounts.for_person(con, "mattias", "user")
    accounts.set_profile(con, user.id, travel_name="Mattias Novakovyants")
    people.attach(con, 1, item, names=["Mattias Novakovyants"])
    attach(con, item, "1dc13c5e4606cfcc.pkpass", "Mattias Novakovyants FR5095")
    assert filenames.apply(con, 1) == [("1dc13c5e4606cfcc.pkpass",
                                        "flight1_mattias.pkpass")]


def test_a_booking_is_named_after_its_provider(con):
    item = add(con, LODGING, place_name="El Marques", provider="Booking.com",
               start_local="2026-08-14T15:00:00")
    attach(con, item, "Booking #5844877895.pdf")
    assert filenames.apply(con, 1) == [("Booking #5844877895.pdf",
                                        f"{ref(con, item)}_booking.pdf")]


def test_a_pass_type_identifier_yields_the_airline(con):
    item = add(con, TRANSPORT, mode="flight", number="FR1",
               provider="pass.com.ryanair", start_local="2026-08-14T11:45:00")
    attach(con, item, "x.pkpass")
    assert filenames.apply(con, 1)[0][1] == "flight1_ryanair.pkpass"


def test_a_document_naming_the_whole_party_is_not_named_after_one_of_them(con):
    """It would be a guess, and the guess would be wrong five times out of six."""
    item = add(con, TRANSPORT, mode="train", number="06021",
               provider="Renfe", start_local="2026-08-17T11:34:00")
    people.attach(con, 1, item, names=["Ilona Novakovyants", "Mattias Novakovyants"])
    attach(con, item, "ticket.pdf", "Ilona Novakovyants and Mattias Novakovyants")
    assert filenames.apply(con, 1)[0][1] == "train1_renfe.pdf"


def test_an_unattached_document_is_left_alone(con):
    """There is nothing to name it after, and inventing one hides that."""
    con.execute("INSERT INTO documents(trip_id, sha256, filename, byte_size, "
                "stored_path) VALUES(1,'z','mystery.pdf',1,'/x')")
    con.commit()
    assert filenames.apply(con, 1) == []


def test_the_original_name_survives_when_nothing_else_identifies_it(con):
    item = add(con, LODGING, place_name="Somewhere", start_local="2026-08-14T15:00:00")
    attach(con, item, "Villa confirmation.pdf")
    assert filenames.apply(con, 1)[0][1] == f"{ref(con, item)}_villa-confirmation.pdf"


def test_two_documents_that_would_collide_get_a_suffix(con):
    """Silently presenting two documents as one file would hide one of them."""
    item = add(con, LODGING, place_name="El Marques", provider="Booking",
               start_local="2026-08-14T15:00:00")
    attach(con, item, "one.pdf")
    attach(con, item, "two.pdf")
    handle = ref(con, item)
    names = sorted(new for _, new in filenames.apply(con, 1))
    assert names == [f"{handle}_booking-2.pdf", f"{handle}_booking.pdf"]


def test_renaming_is_idempotent(con):
    item = add(con, LODGING, place_name="X", provider="Booking",
               start_local="2026-08-14T15:00:00")
    attach(con, item, "one.pdf")
    filenames.apply(con, 1)
    assert filenames.apply(con, 1) == [], "a second pass must change nothing"


def test_the_stored_file_is_never_moved(con):
    """The path is content-addressed, which is what makes re-uploading the same
    file a no-op. Only the display name changes."""
    item = add(con, LODGING, place_name="X", provider="Booking",
               start_local="2026-08-14T15:00:00")
    doc = attach(con, item, "one.pdf")
    before = con.execute("SELECT stored_path FROM documents WHERE id=?",
                         (doc,)).fetchone()["stored_path"]
    filenames.apply(con, 1)
    after = con.execute("SELECT stored_path FROM documents WHERE id=?",
                        (doc,)).fetchone()["stored_path"]
    assert before == after


def test_a_stay_is_named_after_the_hotel_not_a_guest(con):
    """A ticket belongs to a passenger; a booking belongs to a hotel. Both can
    name a person and only one of them means it."""
    item = add(con, LODGING, place_name="El Marques", provider="Booking.com",
               start_local="2026-08-14T15:00:00")
    people.attach(con, 1, item, names=["Mattias Novakovyants"])
    attach(con, item, "valencia.pdf", "Mattias Novakovyants stays here")
    assert filenames.apply(con, 1)[0][1] == f"{ref(con, item)}_booking.pdf"
