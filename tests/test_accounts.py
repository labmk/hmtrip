"""Accounts: the row behind an HMC person, its level, and trip membership (hmtrip#182)."""
from __future__ import annotations

import pytest

from app import accounts, db


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id,name) VALUES(1,'A'),(2,'B')")
    c.commit()
    return c


# --- roles and membership -------------------------------------------------

def test_a_user_sees_only_trips_they_are_on(con):
    u = accounts.create(con, "selina")
    accounts.add_to_trip(con, 1, u.id)
    assert [t["id"] for t in accounts.trips_for(con, u)] == [1]
    assert accounts.may_access(con, u, 1)
    assert not accounts.may_access(con, u, 2)


def test_an_admin_sees_every_trip_without_being_a_member(con):
    a = accounts.create(con, "boss", role=accounts.ADMIN)
    assert {t["id"] for t in accounts.trips_for(con, a)} == {1, 2}
    assert accounts.may_access(con, a, 2)
    # Administering an instance is not the same as being on the holiday.
    assert con.execute("SELECT count(*) c FROM trip_users").fetchone()["c"] == 0


# --- the person behind HMC's token ----------------------------------------

def test_a_new_person_gets_one_row_and_keeps_it(con):
    a = accounts.for_person(con, "selina", "user")
    b = accounts.for_person(con, "selina", "user")
    assert a.id == b.id and a.hmc_sub == "selina" and a.role == accounts.USER


def test_the_level_follows_hmc_both_ways(con):
    u = accounts.for_person(con, "selina", "user")
    assert not accounts.may_access(con, u, 2)
    u = accounts.for_person(con, "selina", "admin")
    assert u.is_admin and accounts.may_access(con, u, 2)
    assert not accounts.for_person(con, "selina", "user").is_admin


def test_an_account_named_by_its_handle_is_linked_not_duplicated(con):
    """Every account before 2.43 was named by its handle; its trips must stay its own."""
    old = accounts.create(con, "Mattias")
    accounts.add_to_trip(con, 1, old.id)
    acct = accounts.for_person(con, "mattias", "user")
    assert acct.id == old.id and acct.hmc_sub == "mattias"
    assert [t["id"] for t in accounts.trips_for(con, acct)] == [1]


def test_a_handle_taken_by_a_linked_row_gets_its_own_username(con):
    accounts.for_person(con, "alex", "user")
    con.execute("UPDATE users SET hmc_sub='alex-old' WHERE username='alex'")
    other = accounts.for_person(con, "alex", "user")
    assert other.username != "alex" and other.hmc_sub == "alex"


def test_hmc_people_become_rows_with_their_names(con):
    accounts.sync_people(con, [
        {"handle": "selina", "display": "Selina A", "email": None, "level": "user"},
        {"handle": "boss", "display": "", "email": "B@x.test", "level": "admin"},
        {"handle": "off", "display": "Off", "email": None, "level": "none"}])
    rows = {r["hmc_sub"]: r for r in accounts.people_rows(con)}
    assert set(rows) == {"selina", "boss"}
    assert rows["selina"]["display_name"] == "Selina A"
    assert rows["boss"]["role"] == accounts.ADMIN and rows["boss"]["email"] == "b@x.test"


def test_a_ticket_name_links_only_to_an_hmc_person(con):
    """no placeholder accounts for a name on a ticket."""
    accounts.sync_people(con, [{"handle": "selina", "display": "Selina Novakovyan",
                                "email": None, "level": "user"}])
    selina = accounts.by_hmc_sub(con, "selina").id
    assert accounts.link_traveller(con, "MRS SELINA NOVAKOVYAN") == selina
    before = con.execute("SELECT count(*) c FROM users").fetchone()["c"]
    assert accounts.link_traveller(con, "John Stranger") is None
    assert con.execute("SELECT count(*) c FROM users").fetchone()["c"] == before


# --- Telegram -------------------------------------------------------------

def test_a_telegram_sender_is_created_once_and_joined_to_the_trip(con):
    a = accounts.ensure_telegram_user(con, 28231515, "Michael AR", trip_id=1)
    b = accounts.ensure_telegram_user(con, 28231515, "Michael AR", trip_id=1)
    assert a.id == b.id, "a returning sender must not mint a second account"
    assert accounts.may_access(con, a, 1)
    assert a.role == accounts.USER, "auto-created accounts are never admins"


def test_two_telegram_senders_with_the_same_display_name_get_distinct_usernames(con):
    a = accounts.ensure_telegram_user(con, 111, "Alex", trip_id=1)
    b = accounts.ensure_telegram_user(con, 222, "Alex", trip_id=1)
    assert a.username != b.username
