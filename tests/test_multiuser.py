"""Identity, language, amenity fields and answering questions.

The thread through all four: a traveller is a person the tool can talk to, not
a string in a seat list.
"""
from __future__ import annotations

import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import accounts, ask, db, i18n, people
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT
from tests import hmc


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    c.post("/trips/new", follow_redirects=False)
    return c


def add(con, kind, **fields):
    return reconcile.store(con, 1, None,
                           [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])[0]


# --- identity -------------------------------------------------------------

def test_a_name_on_a_ticket_makes_no_account(con):
    """No placeholder users (hmtrip#182): a name nobody in HMC owns stays a plain name."""
    item = add(con, TRANSPORT, mode="flight", number="FR1")
    people.attach(con, 1, item, names=["Mr MATTIAS NOVAKOVYANTS"])
    assert con.execute("SELECT count(*) FROM users").fetchone()[0] == 0
    assert con.execute("SELECT user_id FROM persons").fetchone()["user_id"] is None
    assert people.for_item(con, item)[0]["name"] == "MATTIAS NOVAKOVYANTS", \
        "and the title is dropped: it is how Ryanair writes it, not his name"


def test_a_declared_travel_name_links_the_ticket_to_the_account(con):
    """Nothing but a stated alias can bridge "Mr MATTIAS NOVAKOVYANTS" and a
    username like `mattias`."""
    user = accounts.for_person(con, "mattias", "user")
    accounts.set_profile(con, user.id, travel_name="Mattias Novakovyants")
    item = add(con, TRANSPORT, mode="flight", number="FR1")
    people.attach(con, 1, item, names=["NOVAKOVYANTS/MATTIAS MR"])
    linked = con.execute("SELECT user_id FROM persons").fetchone()["user_id"]
    assert linked == user.id


def test_an_hmc_persons_display_name_links_the_ticket_to_them(con):
    """HMC's people are seeded as rows (accounts.sync_people), so a ticket reaches someone who
    has not opened hmtrip yet; a travel name they state wins over the display name."""
    accounts.sync_people(con, [{"handle": "selina", "level": "user", "display": "Selina Hartmannova"}])
    selina = accounts.by_hmc_sub(con, "selina")
    item = add(con, TRANSPORT, mode="flight", number="FR1")
    people.attach(con, 1, item, names=["Mrs SELINA HARTMANNOVA"])
    assert con.execute("SELECT user_id FROM persons").fetchone()["user_id"] == selina.id
    assert con.execute("SELECT count(*) FROM users").fetchone()[0] == 1


# --- language -------------------------------------------------------------

def test_russian_is_a_bundled_language():
    codes = {l["code"] for l in i18n.available()}
    assert {"en", "ru", "de"} <= codes


def test_every_bundled_language_has_every_key_and_placeholder():
    """A missing key falls back to English, so a gap never shows as an error:
    it shows as one English line in a German page, and nobody reports it."""
    import json
    import re
    def load(code):
        return json.loads((i18n.BUNDLED / f"{code}.json").read_text(encoding="utf-8"))["strings"]
    en = load("en")
    slots = lambda s: sorted(re.findall(r"\{(\w+)\}", s))
    for code in ("ru", "de"):
        other = load(code)
        assert set(other) == set(en), code
        assert [k for k in en if slots(en[k]) != slots(other[k])] == [], code


def test_the_answer_is_asked_for_in_the_persons_language():
    from app import ask
    assert ask.ANSWER_IN["de"] == "German" and ask.ANSWER_IN["ru"] == "Russian"


def test_a_missing_key_falls_back_to_english_not_to_blank():
    t = i18n.translator("ru")
    assert t("signOut") == "Выйти"
    assert t("thisKeyDoesNotExist") == "thisKeyDoesNotExist"


def test_a_language_file_can_be_added_without_a_rebuild(tmp_path, monkeypatch):
    """The whole point of files over compiled-in strings: drop de.json in the
    config directory and German appears on the next request."""
    (tmp_path / "de.json").write_text(
        '{"_meta": {"code": "de", "label": "Deutsch"}, "strings": {"signOut": "Abmelden"}}',
        encoding="utf-8")
    monkeypatch.setattr(i18n, "CONFIG_DIR", tmp_path)
    i18n._cache["stamp"] = None
    assert "de" in {l["code"] for l in i18n.available()}
    assert i18n.translator("de")("signOut") == "Abmelden"
    assert i18n.translator("de")("settings") == "Settings", "and falls back for the rest"


def test_the_interface_follows_the_users_language(client):
    client.post("/settings/language", data={"language": "ru"})
    page = client.get("/").text
    assert "Документы" in page and "Выйти" in page
    client.post("/settings/language", data={"language": "en"})
    assert "Documents" in client.get("/").text


def test_a_broken_language_file_does_not_take_the_page_down(tmp_path, monkeypatch):
    (tmp_path / "xx.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(i18n, "CONFIG_DIR", tmp_path)
    i18n._cache["stamp"] = None
    assert i18n.translator("en")("signOut") == "Sign out"


# --- amenity fields -------------------------------------------------------

def test_amenities_are_their_own_fields(con):
    item = add(con, LODGING, place_name="El Marques", washing_machine="yes, in the kitchen",
               air_conditioning="bedrooms only")
    from app.extract import reconcile as rec
    resolved = rec.resolve(con, item)
    assert resolved["washing_machine"]["value"] == "yes, in the kitchen"
    assert resolved["air_conditioning"]["value"] == "bedrooms only"


def test_an_amenity_shows_on_the_card(client):
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "El Marques",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db as dbm
    con = dbm.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"washing_machine": "yes"})
    page = client.get("/?trip=1").text
    assert "Washing machine" in page and ">yes<" in page


def test_luggage_is_a_field_on_a_journey(con):
    item = add(con, TRANSPORT, mode="flight", number="FR1",
               luggage="1 x 20kg checked + 1 cabin bag")
    from app.extract import reconcile as rec
    assert "20kg" in rec.resolve(con, item)["luggage"]["value"]


# --- asking ---------------------------------------------------------------

def spain(con):
    add(con, LODGING, place_name="El Marques", start_local="2026-08-14T15:00:00",
        end_local="2026-08-17T11:00:00", washing_machine="no", address="Calle Uno 1")
    add(con, LODGING, place_name="Salamanca", start_local="2026-08-17T15:00:00",
        end_local="2026-08-21T11:00:00", washing_machine="yes, in the kitchen",
        air_conditioning="yes", access_code="6315")
    add(con, TRANSPORT, mode="flight", number="FR5095", from_name="Nuremberg",
        to_name="Malaga", start_local="2026-08-14T11:45:00",
        luggage="2 x 20kg checked")


def test_an_ordinal_resolves_to_the_handle(con):
    """"The second apartment" is apt2 — handles are already numbered per kind,
    so the ordinal costs nothing."""
    spain(con)
    a = ask.answer(con, 1, "does the second apartment have a washing machine?",
                   today=date(2026, 8, 13))
    assert a.source == "fields"
    assert "yes, in the kitchen" in a.text


def test_a_field_question_never_reaches_the_model(con, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the model was called for a field lookup")
    monkeypatch.setattr(ask, "_model_answer", boom)
    spain(con)
    assert ask.answer(con, 1, "what is my luggage allowance on the flight?",
                      provider="openai", today=date(2026, 8, 13)).source == "fields"


def test_when_is_my_flight_tomorrow(con):
    spain(con)
    a = ask.answer(con, 1, "when is my flight tomorrow?", today=date(2026, 8, 13))
    assert "11:45" in a.text and "FR5095" in a.text


def test_the_question_can_be_asked_in_russian(con):
    spain(con)
    a = ask.answer(con, 1, "есть ли кондиционер во второй квартире?",
                   today=date(2026, 8, 13))
    assert a.source == "fields" and "yes" in a.text


def test_documents_are_searched_when_no_field_answers(con, tmp_path):
    """Second pass: the text of every document is kept, so the passage around
    the question's own words is retrievable without an index."""
    con.execute("INSERT INTO documents(trip_id, sha256, filename, byte_size, "
                "stored_path, text_cache) VALUES(1,'x','villa.pdf',1,'/x',?)",
                ("The villa has a private pool and a barbecue on the terrace.",))
    con.commit()
    a = ask.answer(con, 1, "is there a barbecue?", today=date(2026, 8, 13))
    assert a.source == "documents" and "barbecue" in a.text


def test_nothing_is_invented_when_nothing_is_found(con):
    spain(con)
    a = ask.answer(con, 1, "what is the wifi password?", today=date(2026, 8, 13))
    assert a.text == "" and a.source == "none"


def test_asking_over_http_answers_on_the_trip_page(client):
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "El Marques",
                                       "start_local": "2026-08-14T15:00:00"})
    from app import db as dbm
    con = dbm.connect(os.environ["HMTRIP_DB"])
    item = con.execute("SELECT id FROM items").fetchone()["id"]
    client.post(f"/items/{item}/edit", data={"access_code": "6315"})
    page = client.get("/ask?trip=1&q=what is the door code").text
    assert "6315" in page


def test_the_settings_page_translates_its_trip_list(client):
    """The loop variable in that block used to be `t`, which shadowed the
    translator and handed a sqlite3.Row to every t(...) after it."""
    client.post("/settings/language", data={"language": "ru"})
    page = client.get("/settings").text
    assert "переименовать" in page and "Мои поездки" in page
    client.post("/settings/language", data={"language": "en"})


def test_day_headers_are_translated_without_a_system_locale(client):
    """strftime would need a locale per language installed in the image, and
    would still give "14 Август" where Russian wants "14 августа"."""
    client.post("/items?trip=1", data={"kind": "lodging", "title_field": "X",
                                       "start_local": "2026-08-14T15:00:00"})
    client.post("/settings/language", data={"language": "ru"})
    page = client.get("/?trip=1").text
    assert "августа" in page and "Пя 14" in page
    client.post("/settings/language", data={"language": "en"})
    assert "Fri 14 August" in client.get("/?trip=1").text
