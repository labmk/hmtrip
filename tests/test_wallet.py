"""Wallet passes, and the midnight-flight bug they exposed.

Six real Ryanair boarding passes were sent to the bot and arrived filed as
departing at 00:00 — which then reported the *correct* records around them as
broken. Three separate defects had to line up for that, and each gets its own
test here, because each would have produced the same symptom alone.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from app import db, timeline
from app.extract import reconcile, wallet
from app.model import ExtractedItem, TRANSPORT


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


def boarding_pass(tmp_path, name="pass.pkpass", **over) -> Path:
    """A Ryanair-shaped pass, field for field as the real ones are written."""
    body = {
        "passTypeIdentifier": "pass.com.ryanair",
        "organizationName": "Ryanair",
        "description": "boarding_pass",
        # A real instant with a real zone: 11:45 in Nuremberg is 09:45 UTC.
        "relevantDate": "2026-08-14T09:45:00Z",
        "boardingPass": {
            "transitType": "PKTransitTypeAir",
            "headerFields": [
                {"key": "departTime", "label": "departure_time_label",
                 "ignoresTimeZone": True, "value": "2026-08-14T11:45Z"},
                {"key": "departDate", "label": "departure_date_label",
                 "ignoresTimeZone": True, "value": "2026-08-14T11:45Z"},
            ],
            "primaryFields": [
                {"key": "origin", "value": "NUE"},
                {"key": "destination", "value": "AGP"},
            ],
            "secondaryFields": [{"key": "seat", "value": "27C"}],
            "auxiliaryFields": [
                {"key": "passenger", "value": "Ilona Novakovyants"},
                {"key": "flight", "value": "FR5095"},
            ],
            "backFields": [{"key": "recordLocator", "value": "W3JITG"}],
        },
    }
    body.update(over)
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pass.json", json.dumps(body))
    return path


# --- reading the pass -----------------------------------------------------

def test_the_departure_time_is_read_not_just_the_date(tmp_path):
    """kitinerary returns `departureDay` for this pass and nothing finer, while
    the pass itself states 11:45 in plain JSON."""
    items = wallet.read(boarding_pass(tmp_path))
    assert len(items) == 1
    assert items[0].fields["start_local"] == "2026-08-14T11:45:00"


def test_the_trailing_Z_is_not_treated_as_utc(tmp_path):
    """Wallet writes local wall time with a Z and `ignoresTimeZone: true`.
    Reading it as UTC moves a European summer departure by two hours — an error
    nobody notices until the gate closes."""
    items = wallet.read(boarding_pass(tmp_path))
    assert items[0].fields["start_local"].endswith("T11:45:00")
    assert "09:45" not in items[0].fields["start_local"]


def test_flight_number_seat_pnr_and_passenger_come_through(tmp_path):
    f = wallet.read(boarding_pass(tmp_path))[0].fields
    assert f["number"] == "FR5095"
    assert f["seat"] == "27C"
    assert f["confirmation"] == "W3JITG"
    assert f["persons"] == ["Ilona Novakovyants"]
    assert f["mode"] == "flight"


def test_bare_iata_codes_become_codes_not_place_names(tmp_path):
    """Otherwise the timeline reads "NUE → AGP" forever: the reference table
    can name an airport from a code, not from a three-letter place name."""
    f = wallet.read(boarding_pass(tmp_path))[0].fields
    assert f["from_code"] == "iata:NUE" and f["to_code"] == "iata:AGP"
    assert "from_name" not in f and "to_name" not in f


def test_a_pass_that_is_not_a_journey_is_left_alone(tmp_path):
    """Event tickets and store cards are passes too; guessing a kind from them
    is path B's job, not this one's."""
    path = tmp_path / "card.pkpass"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pass.json", json.dumps(
            {"organizationName": "Cafe", "storeCard": {"primaryFields": []}}))
    assert wallet.read(path) == []


def test_a_broken_pass_yields_nothing_rather_than_raising(tmp_path):
    path = tmp_path / "junk.pkpass"
    path.write_bytes(b"not a zip at all")
    assert wallet.read(path) == []


# --- precedence -----------------------------------------------------------

def add(con, item, path):
    return reconcile.store(con, 1, None, [(item.clean(), path, None)])[0]


def test_a_date_only_value_never_displaces_a_timestamp(con):
    """THE BUG. Machine outranks llm, so kitinerary's bare `departureDay` beat
    the model's 11:45 and the flight was filed at midnight."""
    good = ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR5095",
                                     "start_local": "2026-08-14T11:45:00"}, 0.9)
    item = add(con, good, "llm")
    con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                "VALUES(?,?,?,'machine',0.95)", (item, "start_local", '"2026-08-14"'))
    con.commit()
    assert reconcile.resolve(con, item)["start_local"]["value"] == "2026-08-14T11:45:00"


def test_a_higher_path_still_wins_when_it_names_a_different_day(con):
    """Specificity only settles ties about the same day. A machine reading of a
    different date is a genuine disagreement, and rank decides those."""
    item = add(con, ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR1",
                                              "start_local": "2026-08-14T11:45:00"}, 0.9),
               "llm")
    con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                "VALUES(?,?,?,'machine',0.95)", (item, "start_local", '"2026-08-19"'))
    con.commit()
    assert reconcile.resolve(con, item)["start_local"]["value"] == "2026-08-19"


def test_a_human_correction_still_outranks_everything(con):
    item = add(con, ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR1",
                                              "start_local": "2026-08-14T11:45:00"}, 0.9),
               "machine")
    con.execute("INSERT INTO item_fields(item_id, field, value, path, confidence) "
                "VALUES(?,?,?,'human',1.0)", (item, "start_local", '"2026-08-14"'))
    con.commit()
    assert reconcile.resolve(con, item)["start_local"]["value"] == "2026-08-14"


# --- identity -------------------------------------------------------------

def test_two_readings_of_one_flight_are_one_record(con):
    """The wallet pass says 11:45 and kitinerary says only the date; a flight
    number flies once a day, so both describe the same journey."""
    a = ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR5095",
                                  "start_local": "2026-08-14T11:45:00"}, 0.95)
    b = ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR5095",
                                  "start_local": "2026-08-14"}, 0.95)
    assert a.clean().dedup_key() == b.clean().dedup_key()


def test_two_transfers_on_one_afternoon_stay_separate(con):
    """A taxi has no service number, so the day cannot identify it — collapsing
    to the date would merge two rides into one."""
    a = ExtractedItem(TRANSPORT, {"mode": "taxi", "start_local": "2026-08-21T11:00:00"}, 0.9)
    b = ExtractedItem(TRANSPORT, {"mode": "taxi", "start_local": "2026-08-21T15:24:00"}, 0.9)
    assert a.clean().dedup_key() != b.clean().dedup_key()


def test_the_whole_chain_files_one_flight_at_the_right_time(con, tmp_path):
    """End to end: the pass and a coarser reading of the same flight land on one
    record that departs at 11:45, not midnight."""
    passes = wallet.read(boarding_pass(tmp_path))
    coarse = ExtractedItem(TRANSPORT, {"mode": "flight", "number": "FR5095",
                                       "start_local": "2026-08-14"}, 0.95)
    ids = reconcile.store(con, 1, None,
                          [(passes[0], "machine", None), (coarse.clean(), "machine", None)])
    assert len(set(ids)) == 1
    entries = timeline.build(con, 1)
    assert len(entries) == 1
    assert entries[0].start.strftime("%H:%M") == "11:45"


def test_merging_two_readings_does_not_double_the_passengers(con):
    """The PDF knew the names, the wallet passes knew name and seat. Both rows
    are legitimately distinct and legitimately one person."""
    from app import dedupe, people
    a = reconcile.store(con, 1, None, [(ExtractedItem(
        TRANSPORT, {"mode": "flight", "number": "FR5095",
                    "start_local": "2026-08-14T11:45:00"}, 0.9).clean(), "llm", None)])[0]
    people.attach(con, 1, a, names=["Ilona Novakovyants", "Mattias Novakovyants"])
    b = reconcile.store(con, 1, None, [(ExtractedItem(
        TRANSPORT, {"mode": "flight", "number": "FR5095",
                    "start_local": "2026-08-14"}, 0.95).clean(), "machine", None)])[0]
    if a != b:                       # only if the keys did not already collapse
        people.attach(con, 1, b, names=["Ilona Novakovyants"], seats=["27C"])
        dedupe.merge(con, a, b)
    people.consolidate(con, a)
    names = [t["name"] for t in people.for_item(con, a)]
    assert sorted(names) == ["Ilona Novakovyants", "Mattias Novakovyants"]


def test_consolidate_keeps_the_row_that_knows_the_seat(con):
    from app import people
    item = reconcile.store(con, 1, None, [(ExtractedItem(
        TRANSPORT, {"mode": "flight", "number": "FR1"}, 0.9).clean(), "llm", None)])[0]
    people.attach(con, 1, item, names=["Ilona Novakovyants"])
    people.attach(con, 1, item, names=["Ilona Novakovyants"], seats=["27C"])
    people.consolidate(con, item)
    rows = people.for_item(con, item)
    assert len(rows) == 1 and rows[0]["seat"] == "27C"


def test_an_accent_is_not_a_different_city(con):
    """The reference table says "Málaga-Costa del Sol Airport" and the transfer
    a person typed says "Malaga" — one city, and the mismatch raised a
    discontinuity between a flight and the taxi meeting it."""
    from app.timeline import _differs
    assert not _differs("Málaga-Costa del Sol Airport", "Malaga")
    assert _differs("Madrid Atocha", "Madrid-Chamartín-Clara Campoamor")
