"""Merging records that are the same booking seen twice.

From live data: one Valencia apartment ingested from a PDF and again from a
screenshot. OCR turned "Oceanográfic" into "Oceanogräfic cono Ay" so the names
differed — but the address and dates were identical, which is what actually
identifies a stay.
"""
from __future__ import annotations

import pytest

from app import db, dedupe, people
from app.extract import reconcile
from app.model import ACTIVITY, LODGING, TRANSPORT, ExtractedItem, normalise_place

ADDRESS = "3 Carrer del Pintor Maella, Camins al Grau, 46023 Valencia, Spain"


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'A')")
    c.commit()
    return c


def store(con, kind, path="machine", **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.9).clean(), path, None)])[0]


# --- normalisation --------------------------------------------------------

def test_the_same_address_written_differently_normalises_equal():
    assert normalise_place("C. Moreno Carbonero, 1, Distrito Centro, 29005 Málaga, Spain") \
        == normalise_place("Calle Moreno Carbonero 1, 29005 Malaga")


def test_different_addresses_do_not_collide():
    assert normalise_place("Gran Via 5, Madrid") != normalise_place("Gran Via 7, Madrid")


# --- dedup at ingest ------------------------------------------------------

def test_an_ocr_garbled_name_no_longer_creates_a_second_stay(con):
    """The exact live failure: same address, same dates, mangled name."""
    a = store(con, LODGING, place_name="Alojamiento junto al Oceanográfic",
              address=ADDRESS, start_local="2026-08-21T16:00:00",
              end_local="2026-08-25T11:00:00")
    b = store(con, LODGING, place_name="Alojamiento junto al Oceanogräfic cono Ay",
              address=ADDRESS, start_local="2026-08-21T16:00:00",
              end_local="2026-08-25T11:00:00")
    assert a == b, "one booking, one record"
    assert con.execute("SELECT count(*) c FROM items").fetchone()["c"] == 1


def test_two_different_stays_at_the_same_address_on_different_dates_stay_apart(con):
    a = store(con, LODGING, place_name="X", address=ADDRESS,
              start_local="2026-08-21T16:00:00")
    b = store(con, LODGING, place_name="X", address=ADDRESS,
              start_local="2027-03-01T16:00:00")
    assert a != b, "returning next year is a different booking"


# --- merging what already exists ------------------------------------------

def legacy_duplicate(con, **fields) -> int:
    """Insert a record the way the OLD dedup key would have left it.

    Written straight to SQL because the current key now collapses these on the
    way in — which is the point of the fix, and means the merge path can only be
    exercised against data created before it.
    """
    import json
    cur = con.execute("INSERT INTO items(trip_id, kind, dedup_key, ref) "
                      "VALUES(1,?,?,?) RETURNING id",
                      (LODGING, f"legacy-{len(fields)}-{fields.get('place_name')}", "legacy1"))
    item_id = cur.fetchone()[0]
    for k, v in fields.items():
        con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                    "VALUES(?,?,?,'llm',0.6)", (item_id, k, json.dumps(v)))
    con.commit()
    return item_id


def test_existing_duplicates_are_found_and_merged(con):
    """Records created before the fix still need collapsing."""
    a = store(con, LODGING, place_name="Alojamiento junto al Oceanográfic",
              address=ADDRESS, start_local="2026-08-21T16:00:00",
              confirmation="6348.184.655")
    b = legacy_duplicate(con, place_name="Alojamiento junto al Oceanogräfic cono Ay",
                         address=ADDRESS, start_local="2026-08-21T16:00:00")
    assert a != b

    merged = dedupe.run(con, 1)
    assert merged, "the pair must be recognised"
    assert con.execute("SELECT count(*) c FROM items").fetchone()["c"] == 1
    # Nothing is lost: the confirmation from one and the garbled name from the
    # other both survive as candidates on the single surviving record.
    values = {r[0] for r in con.execute("SELECT value FROM item_fields WHERE item_id=?", (a,))}
    assert '"6348.184.655"' in values
    assert any("Oceanog" in v for v in values)


def test_merging_does_not_double_the_party(con):
    a = store(con, LODGING, place_name="P", address=ADDRESS,
              start_local="2026-08-21T16:00:00", guests="3 adults, 2 children")
    b = legacy_duplicate(con, place_name="P2", address=ADDRESS,
                         start_local="2026-08-21T16:00:00",
                         guests="3 adults, 2 children")
    people.attach(con, 1, b, party_size=5)
    dedupe.run(con, 1)
    assert len(people.for_item(con, a)) == 5


def test_journeys_and_activities_are_never_merged(con):
    """Only stays, and only on an address: merging a journey on a name alone
    would collapse two different trains between the same two cities."""
    store(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T09:00:00",
          from_name="X", to_name="Y")
    store(con, TRANSPORT, mode="train", number="B", start_local="2026-08-17T18:00:00",
          from_name="X", to_name="Y")
    store(con, ACTIVITY, place_name="Museum", address=ADDRESS,
          start_local="2026-08-18T10:00:00")
    assert dedupe.find(con, 1) == []


def test_a_stay_with_no_address_is_left_alone(con):
    """A name alone is too fragile: two rooms in one hotel would collapse."""
    store(con, LODGING, place_name="Hotel", start_local="2026-08-21T16:00:00")
    legacy_duplicate(con, place_name="Hotel", start_local="2026-08-21T16:00:00")
    assert dedupe.find(con, 1) == []


# --- the timeless duplicate (live: Paris, two museums, one upload) ---------

def _activity(con, trip_id, name, when):
    """One activity record with a resolved name and start, as ingest writes it."""
    from app.model import ExtractedItem
    fields = {"place_name": name, "start_local": when}
    key = ExtractedItem("activity", dict(fields), 1.0).clean().dedup_key()
    cur = con.execute("INSERT INTO items(trip_id, kind, dedup_key) VALUES(?,?,?) "
                      "RETURNING id", (trip_id, "activity", key))
    item_id = cur.fetchone()[0]
    # item_fields.value is JSON, not a bare string — reconcile.resolve() decodes
    # every row, so a plain string here dies inside the code under test.
    import json
    for f, v in fields.items():
        con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                    "VALUES(?,?,?,?,?)", (item_id, f, json.dumps(v), "llm", 0.8))
    con.commit()
    return item_id


def test_a_record_with_no_time_folds_into_the_one_that_has_it(tmp_path):
    """Two readings of one museum ticket disagreed — 11:30 against a bare date —
    so Paris got `musée d'Orsay 11:30` AND `musée d'Orsay 00:00` from a single
    upload. Midnight is what a date with no time becomes: it is not evidence of
    a second visit, it is the same visit read worse."""
    from app import db, dedupe
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    timed = _activity(con, 1, "musée d'Orsay", "2026-08-08T11:30:00")
    _activity(con, 1, "musée d'Orsay", "2026-08-08T00:00:00")
    assert dedupe.run(con, 1)
    rows = con.execute("SELECT id FROM items WHERE trip_id=1").fetchall()
    assert len(rows) == 1, "one visit, one record"
    assert rows[0]["id"] == timed, "the reading that knows the time must survive"


def test_the_timed_record_survives_even_when_it_was_written_second(tmp_path):
    """The two extraction paths finish in whatever order they finish, and the
    lowest id normally wins — so this is the case the ordering rule exists for."""
    from app import db, dedupe
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    _activity(con, 1, "Louvre Museum", "2026-08-10T00:00:00")
    timed = _activity(con, 1, "Louvre Museum", "2026-08-10T11:30:00")
    dedupe.run(con, 1)
    rows = con.execute("SELECT id FROM items WHERE trip_id=1").fetchall()
    assert [r["id"] for r in rows] == [timed]


def test_two_real_visits_on_one_day_are_left_alone(tmp_path):
    """The rule may only fold a record that knows NO time. Two timed visits are
    two visits, and merging them destroys one."""
    from app import db, dedupe
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    _activity(con, 1, "Louvre Museum", "2026-08-10T11:30:00")
    _activity(con, 1, "Louvre Museum", "2026-08-10T15:00:00")
    dedupe.run(con, 1)
    assert len(con.execute("SELECT id FROM items WHERE trip_id=1").fetchall()) == 2


def test_an_ambiguous_timeless_record_is_kept_rather_than_guessed(tmp_path):
    """With two timed visits there is no way to know which the timeless reading
    belongs to. A wrong merge deletes a real record; a visible duplicate can be
    fixed by the reader — the cheaper failure, and the same refusal
    trips.match() makes on an ambiguous date."""
    from app import db, dedupe
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    _activity(con, 1, "Louvre Museum", "2026-08-10T11:30:00")
    _activity(con, 1, "Louvre Museum", "2026-08-10T15:00:00")
    _activity(con, 1, "Louvre Museum", "2026-08-10T00:00:00")
    dedupe.run(con, 1)
    assert len(con.execute("SELECT id FROM items WHERE trip_id=1").fetchall()) == 3


def test_midnight_does_not_win_a_tie_against_a_known_time(tmp_path):
    """The live sting in the tail. The museums merged correctly and the
    surviving record STILL showed 00:00: both candidates were then on one item,
    from the same path with the same confidence, and equal scores let the later
    row win — which is deliberate, so a human's second edit supersedes the
    first. `2026-08-08T00:00:00` is a timestamp, so the date-only guard never
    looked at it."""
    import json
    from app import db
    from app.extract import reconcile
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    con.execute("INSERT INTO items(id, trip_id, kind) VALUES(1, 1, 'activity')")
    for value in ("2026-08-08T11:30:00", "2026-08-08T00:00:00"):
        con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                    "VALUES(1,'start_local',?,'llm',0.6)", (json.dumps(value),))
    con.commit()
    assert reconcile.resolve(con, 1)["start_local"]["value"] == "2026-08-08T11:30:00"


def test_a_person_may_still_set_a_midnight_time(tmp_path):
    """The guard is about machines being less specific than each other. Somebody
    who types 00:00 meant to type it, and an override the override rules
    second-guess is not an override."""
    import json
    from app import db
    from app.extract import reconcile
    con = db.connect(str(tmp_path / "t.sqlite"))
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'France')")
    con.execute("INSERT INTO items(id, trip_id, kind) VALUES(1, 1, 'transport')")
    con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                "VALUES(1,'start_local',?,'llm',0.6)", (json.dumps("2026-08-08T11:30:00"),))
    con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                "VALUES(1,'start_local',?,'human',1.0)", (json.dumps("2026-08-08T00:00:00"),))
    con.commit()
    assert reconcile.resolve(con, 1)["start_local"]["value"] == "2026-08-08T00:00:00"
