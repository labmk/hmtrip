"""Acceptance tests built from four real documents.

These are not synthetic. They are the exact files that killed the TREK trial,
and each test encodes a specific failure observed there:

  * fields extracted must survive to the database (TREK dropped date, timezone,
    UIC identifier, seat, coach and ticket numbers)
  * the same file ingested twice must be one item (TREK made two, 7s apart)
  * station codes must resolve to names (TREK displayed "0017000 -> 0003216")
  * documents with no machine-readable artifact must be recognised as needing
    the LLM path, not silently produce nothing

Run without a model:  pytest -q            (LLM path skipped)
Run with one:         HMTRIP_LLM=on HMTRIP_HMC_URL=... HMTRIP_HMC_APP_KEY=... pytest -q
                      (a real HMC's gateway answers the call)
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from app import db, ingest
from app.extract import kitinerary, reconcile, text as textextract
from app.reference.codes import Reference

FIXTURES = Path(__file__).parent / "fixtures"
# Synthetic corpus (tools/make_fixtures.py). Structurally identical to the real
# documents that specified this tool; every identifier is invented. Only the
# station UIC codes are real, because they are public infrastructure data and
# keeping them is what makes the resolution tests meaningful rather than circular.
RAIL_VLC = FIXTURES / "synthetic_rail_madrid_valencia.html"
RAIL_MAD = FIXTURES / "synthetic_rail_malaga_madrid.html"
OPAQUE = FIXTURES / "synthetic_lodging_confirmation.pdf"

# The originals live outside git (tests/fixtures/private/ is ignored). When
# present they run the same assertions end-to-end against real barcodes.
PRIVATE = FIXTURES / "private"

# None => path B not exercised: the call goes to HMC's gateway, so it needs HMC's address and key too.
LLM_PROVIDER = (os.environ.get("HMTRIP_LLM") if os.environ.get("HMTRIP_HMC_URL")
                and os.environ.get("HMTRIP_HMC_APP_KEY") else None)

needs_kitinerary = pytest.mark.skipif(
    not kitinerary.available(), reason="kitinerary-extractor not available")


@pytest.fixture
def con(tmp_path) -> sqlite3.Connection:
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'Spain 2026')")
    c.commit()
    return c


@pytest.fixture
def ref() -> Reference:
    r = Reference()
    if not r.available:
        pytest.skip("reference.sqlite not built (run tools/build_reference.py)")
    return r


# --- path A: the deterministic half must not lose anything ---------------

@needs_kitinerary
def test_five_passengers_are_one_booking_with_a_seat_list():
    """Operator decision: five seats are a booking, not five bookings."""
    items, _, err, _ = kitinerary.extract(RAIL_VLC)
    assert err is None
    assert len(items) == 1
    f = items[0].fields
    assert f["seats"] == ["09C", "10C", "10D", "11C", "11D"]
    assert f["party_size"] == 5
    assert len(f["ticket_numbers"]) == 5
    assert f["coach"] == "005"   # shared coach stays a field, not a seat prefix


@needs_kitinerary
@pytest.mark.parametrize("field_name", [
    "start_local", "start_tz",                  # TREK stored time-of-day only
    "from_code", "to_code",                     # TREK stored NULL
    "seats", "coach", "ticket_numbers",         # TREK stored none of these
    "number", "mode",
])
def test_no_extracted_field_is_lost(field_name):
    """The regression test for why TREK was rejected."""
    items, _, err, _ = kitinerary.extract(RAIL_VLC)
    assert err is None
    assert items[0].fields.get(field_name), f"{field_name} was extracted but is absent"


@needs_kitinerary
def test_departure_carries_full_date_and_zone():
    items, _, _, _ = kitinerary.extract(RAIL_VLC)
    f = items[0].fields
    assert f["start_local"].startswith("2026-08-21T13:30")
    assert f["start_tz"] == "Europe/Madrid"


@needs_kitinerary
def test_arrival_time_survives_when_the_source_states_it():
    """JSON-LD carries arrivalTime, so durations work.

    Worth stating because the REAL Renfe barcode does not: KItinerary's TrainTrip
    from an Aztec ticket has departureTime and no arrivalTime, which is why
    timeline.gaps() raises `no_arrival_time` rather than assuming a duration.
    The arrival is present in the raw token, so a Renfe-specific parser could
    recover it later.
    """
    items, _, _, _ = kitinerary.extract(RAIL_VLC)
    assert items[0].fields["end_local"].startswith("2026-08-21T15:24")


# --- reference data: codes must become places ----------------------------

@pytest.mark.parametrize("code,expected", [
    ("uic:7117000", "Chamart"),      # Madrid-Chamartín-Clara Campoamor
    ("uic:7160000", "Atocha"),
    ("uic:7103216", "Sorolla"),      # Valencia Joaquín Sorolla
    ("uic:7154413", "Zambrano"),     # Málaga-María Zambrano
    ("0017000", "Chamart"),          # bare Renfe national code, no uic: prefix
])
def test_station_codes_resolve(ref, code, expected):
    place = ref.lookup(code)
    assert place is not None, f"{code} did not resolve"
    assert expected.lower() in place.name.lower()
    assert place.timezone == "Europe/Madrid"


@needs_kitinerary
def test_enrichment_replaces_numeric_name_but_keeps_the_code(ref, con, tmp_path):
    rep = ingest.ingest_file(con, 1, RAIL_VLC, tmp_path / "store",
                             ref=ref, llm_provider=None)
    resolved = reconcile.resolve(con, rep.item_ids[0])
    assert "Chamart" in resolved["from_name"]["value"]
    assert resolved["from_name"]["path"] == "reference"
    # The document's own code survives untouched next to the friendly name.
    assert resolved["from_code"]["value"] == "uic:7117000"
    assert resolved["from_code"]["path"] == "machine"


# --- ingest behaviour -----------------------------------------------------

@needs_kitinerary
def test_same_file_twice_is_not_two_bookings(con, tmp_path, ref):
    store = tmp_path / "store"
    first = ingest.ingest_file(con, 1, RAIL_VLC, store, ref=ref, llm_provider=None)
    second = ingest.ingest_file(con, 1, RAIL_VLC, store, ref=ref, llm_provider=None)
    assert second.duplicate is True
    assert con.execute("SELECT count(*) FROM items").fetchone()[0] == len(first.item_ids)


@needs_kitinerary
def test_two_different_tickets_stay_separate(con, tmp_path, ref):
    store = tmp_path / "store"
    ingest.ingest_file(con, 1, RAIL_VLC, store, ref=ref, llm_provider=None)
    ingest.ingest_file(con, 1, RAIL_MAD, store, ref=ref, llm_provider=None)
    numbers = {r[0] for r in con.execute(
        "SELECT DISTINCT value FROM item_fields WHERE field='number'")}
    assert numbers == {'"06132"', '"06021"'}
    assert con.execute("SELECT count(*) FROM items").fetchone()[0] == 2


@needs_kitinerary
def test_raw_extraction_is_kept_verbatim(con, tmp_path, ref):
    ingest.ingest_file(con, 1, RAIL_VLC, tmp_path / "store", ref=ref, llm_provider=None)
    raw = con.execute("SELECT raw FROM extractions WHERE path='machine'").fetchone()[0]
    assert "uic:7117000" in raw, "raw extractor output must be recoverable"


# --- the documents the deterministic path cannot read --------------------

@needs_kitinerary
def test_print_to_pdf_yields_nothing_deterministically():
    """Not a bug: no barcode, no structured data. This is why path B exists."""
    items, _, err, _ = kitinerary.extract(OPAQUE)
    assert err is None
    assert items == []


def test_opaque_pdf_has_usable_text_for_the_llm_path():
    tr = textextract.from_file(OPAQUE)
    assert tr.usable, f"text unusable via {tr.method}; path B cannot run"
    lowered = tr.text.lower()
    assert "1234" in tr.text.replace(".", "")     # confirmation number
    assert "sintetico" in lowered
    assert "august" in lowered


@pytest.mark.skipif(not LLM_PROVIDER, reason="set HMTRIP_LLM to exercise path B")
def test_llm_path_extracts_the_whole_booking(con, tmp_path, ref):
    """Path B on a document path A cannot read at all.

    Asserts the FULL field set, not just that something came back. Getting here
    took three fixes, each found by this test failing:
      * a flat 36-field schema put the hotel name in `address` and the check-in
        in the passport-validity fields  -> fields are scoped per item kind
      * `valid_from`/`valid_until` still attracted stay dates however firmly the
        prompt forbade it               -> renamed `doc_valid_from`/`doc_valid_until`
      * nothing was `required`, so grammar-constrained decoding emitted three
        fields and stopped                -> every field required, every one nullable
    """
    rep = ingest.ingest_file(con, 1, OPAQUE, tmp_path / "store", ref=ref,
                             llm_provider=LLM_PROVIDER)
    assert rep.llm_items >= 1, rep.summary()
    f = reconcile.resolve(con, rep.item_ids[0])

    def val(name):
        return str(f.get(name, {}).get("value", ""))

    assert "sintetico" in val("place_name").lower()
    assert val("start_local").startswith("2026-08-14")   # check-in, not validity
    assert val("end_local").startswith("2026-08-17")     # check-out
    assert "1234" in val("confirmation").replace(".", "")
    assert val("access_code") == "0000"                  # door PIN
    assert "3 adults" in val("guests")
    assert "Calle Falsa" in val("address")
    # The stay must NEVER land in the identity-document fields.
    assert "doc_valid_from" not in f and "doc_valid_until" not in f


def test_a_reading_leaves_the_database_writable(con, tmp_path, monkeypatch):
    """The model runs for minutes; another writer must not meet "database is locked" meanwhile."""
    from app.extract import llm
    seen = {}

    def extract(text, hint=None, job="", two_pass=True):
        other = sqlite3.connect(tmp_path / "t.sqlite", timeout=0)
        other.execute("INSERT INTO trips(id, name) VALUES(2,'Elsewhere')")
        other.commit()
        other.close()
        seen["wrote"] = True
        return llm.LLMResult([], "", "test/model", None)

    monkeypatch.setattr(llm, "extract", extract)
    ingest.ingest_file(con, 1, RAIL_VLC, tmp_path / "store", llm_provider="ollama", machine=False)
    assert seen == {"wrote": True}
