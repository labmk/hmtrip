"""Documents stay reachable from the record they produced.

The operator's question: if a wallet pass is provided at import, is it available
next to the record? It must be — the extracted fields are a convenience, but the
pass itself is the thing you show at a gate.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from app import db, ingest
from app.extract import kitinerary, text
from app.reference.codes import Reference

needs_kitinerary = pytest.mark.skipif(
    not kitinerary.available(), reason="kitinerary-extractor not available")


def make_pkpass(path: Path) -> Path:
    pass_json = {
        "formatVersion": 1, "organizationName": "Synthetic Rail",
        "description": "Synthetic ticket", "serialNumber": "SYN1",
        "boardingPass": {
            "transitType": "PKTransitTypeTrain",
            "primaryFields": [{"key": "from", "label": "FROM", "value": "Madrid"},
                              {"key": "to", "label": "TO", "value": "Valencia"}],
            "secondaryFields": [{"key": "seat", "label": "SEAT", "value": "10D"}]}}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("pass.json", json.dumps(pass_json))
        z.writestr("manifest.json", "{}")
    return path


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'A')")
    c.commit()
    return c


def test_a_wallet_pass_is_readable_whatever_the_issuer(tmp_path):
    """KItinerary's 31 pkpass extractors are all vendor-specific, so an unknown
    issuer yields nothing from path A. pass.json is readable regardless."""
    tr = text.from_file(make_pkpass(tmp_path / "t.pkpass"))
    assert tr.usable
    assert "Madrid" in tr.text and "10D" in tr.text


def test_an_imported_document_is_stored_and_kept(con, tmp_path):
    rep = ingest.ingest_file(con, 1, make_pkpass(tmp_path / "t.pkpass"),
                             tmp_path / "store", ref=Reference(), llm_provider=None)
    row = con.execute("SELECT * FROM documents WHERE id=?", (rep.document_id,)).fetchone()
    assert Path(row["stored_path"]).exists(), "the original must survive ingest"
    assert row["filename"] == "t.pkpass"


@needs_kitinerary
def test_a_document_that_produced_a_record_is_linked_to_it(con, tmp_path):
    """This is the operator's actual question: the pass sits next to the record."""
    src = Path(__file__).parent / "fixtures" / "synthetic_rail_madrid_valencia.html"
    rep = ingest.ingest_file(con, 1, src, tmp_path / "store",
                             ref=Reference(), llm_provider=None)
    assert rep.item_ids
    linked = con.execute(
        "SELECT d.filename FROM item_documents i JOIN documents d ON d.id=i.document_id "
        "WHERE i.item_id=?", (rep.item_ids[0],)).fetchall()
    # The stored name is the RENAMED one (`<record>_<who or what>.<ext>`, since
    # :v29). This assertion expected the file's original name and only runs
    # where kitinerary exists, so it went unnoticed on the host for two days.
    assert len(linked) == 1
    name = linked[0]["filename"]
    assert name.startswith("train1_") and name.endswith(".html"), name


def test_an_unrecognised_document_is_not_lost(con, tmp_path):
    """Nothing extracted still means the file is filed and findable, otherwise
    dropping something unusual into the tool makes it silently vanish."""
    odd = tmp_path / "mystery.bin"
    odd.write_bytes(b"\x00\x01not a document\x02")
    rep = ingest.ingest_file(con, 1, odd, tmp_path / "store",
                             ref=Reference(), llm_provider=None)
    assert rep.item_ids == []
    unattached = con.execute(
        "SELECT d.id FROM documents d LEFT JOIN item_documents i ON i.document_id=d.id "
        "WHERE d.trip_id=1 AND i.item_id IS NULL").fetchall()
    assert len(unattached) == 1, "an unattached file must remain visible"
