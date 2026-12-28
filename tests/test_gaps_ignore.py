"""Warnings somebody has decided to live with.

The tool's two answers to a gap — import the missing document, or say what it
was — both assume the warning is right. Not all of them are: a night in a
friend's spare room has no booking and never will, and a warning that cannot be
answered turns the count into a number nobody reads. That costs the warnings
that ARE real, which is the whole point of the panel.

Asked for on 2026-08-28: "there shall be an ignore button for needs attention."
"""
from __future__ import annotations

import importlib
import os

import pytest
from fastapi.testclient import TestClient

from app import db, timeline
from app.extract import reconcile
from app.model import ExtractedItem
from tests import hmc



@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import web
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    importlib.reload(web)
    return TestClient(web.app, base_url="https://testserver")


def sign_in(client):
    hmc.sign_in(client)
    client.post("/trips/new", follow_redirects=False)
    return client


def con():
    return db.connect(os.environ["HMTRIP_DB"])


def a_trip_with_a_hole(c):
    """Two journeys that do not meet, and four nights with no bed between them."""
    reconcile.store(c, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "A", "start_local": "2026-08-17T11:00:00",
        "end_local": "2026-08-17T14:00:00", "from_name": "Malaga",
        "to_name": "Madrid Atocha"}, 1.0).clean(), "human", None)])
    reconcile.store(c, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "B", "start_local": "2026-08-21T13:00:00",
        "end_local": "2026-08-21T15:00:00", "from_name": "Madrid-Chamartin",
        "to_name": "Valencia"}, 1.0).clean(), "human", None)])


# --- the key ---------------------------------------------------------------

def test_the_key_is_the_fact_and_not_the_sentence():
    """Gaps are computed every time the timeline is drawn, so an ignore has to
    be keyed to what the warning is ABOUT. Not to the wording: a reworded
    warning coming back from the dead for everybody is not a release note
    anybody wants to write."""
    from datetime import date
    from app.timeline import Gap
    a = Gap("unaccounted_nights", "warn", "4 nights with no accommodation",
            "Import the booking.", date(2026, 8, 17), date(2026, 8, 20))
    b = Gap("unaccounted_nights", "warn", "Four nights are unaccounted for",
            "Say where you slept.", date(2026, 8, 17), date(2026, 8, 20))
    assert a.key == b.key
    moved = Gap("unaccounted_nights", "warn", "4 nights with no accommodation",
                "Import the booking.", date(2026, 8, 18), date(2026, 8, 21))
    assert moved.key != a.key, "a hole that moved is a different hole"
    assert Gap("impossible_connection", "error", "x", "y",
               date(2026, 8, 17), date(2026, 8, 20)).key != a.key


def test_the_order_of_the_records_does_not_change_the_key():
    from app.timeline import Gap
    assert Gap("location_discontinuity", "warn", "m", "r", item_ids=[2, 1]).key == \
        Gap("location_discontinuity", "warn", "m", "r", item_ids=[1, 2]).key


# --- the button ------------------------------------------------------------

def test_a_gap_offers_a_third_way_out(client):
    sign_in(client)
    a_trip_with_a_hole(con())
    page = client.get("/?trip=1").text
    assert "/gaps/ignore" in page and ">Ignore<" in page


def test_ignoring_one_takes_it_off_the_list_and_off_the_count(client):
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    before = timeline.gaps(timeline.build(c, 1))
    assert len(before) >= 2
    client.post("/gaps/ignore?trip=1", data={"key": before[0].key})
    after = timeline.gaps_for(c, 1)
    assert len(after) == len(before) - 1
    assert before[0].key not in {g.key for g in after}
    page = client.get("/?trip=1").text
    assert f"<span>{len(after)} to check</span>" in page


def test_what_is_ignored_stays_readable_and_comes_back(client):
    """The risk of an ignore button is that something real goes quiet behind
    it, so the list is shown in full — a count you cannot check is not a
    record — and one press puts it back."""
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    gap = timeline.gaps(timeline.build(c, 1))[0]
    client.post("/gaps/ignore?trip=1", data={"key": gap.key})
    assert "Ignored, 1" in client.get("/?trip=1").text, "the view options lead there"
    page = client.get("/ignored?trip=1").text
    assert "Ignored" in page and "/gaps/restore" in page
    assert gap.message.split("(")[0].strip()[:20] in page, "still readable, not a count"
    client.post("/gaps/restore?trip=1", data={"key": gap.key})
    assert gap.key in {g.key for g in timeline.gaps_for(c, 1)}


def test_the_line_goes_when_nothing_still_needs_an_answer(client):
    """A trip somebody has finished triaging must not keep wearing a warning, and an ignore that cannot be
    undone is a delete: the line goes, the way back stays in the view options."""
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    for gap in timeline.gaps(timeline.build(c, 1)):
        client.post("/gaps/ignore?trip=1", data={"key": gap.key})
    assert timeline.gaps_for(c, 1) == []
    page = client.get("/?trip=1").text
    assert 'id="to-check"' not in page and "/gaps/ignore" not in page
    assert 'href="/ignored?trip=1"' in page, "no route back to the ignored list"


def test_a_warning_stands_in_the_day_it_is_about(client):
    """In the days, before the booking it is about, numbered in the order they stand; the summary line
    names the day of the first."""
    import re
    sign_in(client)
    a_trip_with_a_hole(con())
    page = client.get("/?trip=1").text
    main = page.split("<main")[1]
    assert re.findall(r'id="g(\d+)"', main) == [str(n) for n in range(1, main.count('class="gap') - main.count('class="gap-') + 1)]
    line = main.split('id="to-check"')[1].split("</a>")[0]
    day = re.search(r"<em>([^<]+)", line).group(1)
    before = main.split('id="g1"')[0]
    assert re.findall(r'data-day="([^"]+)"', before)[-1] == day


def test_a_hole_that_moves_is_raised_again(client):
    """"I know about those four nights" is not "I know about whatever is
    missing from now on"."""
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    nights = [g for g in timeline.gaps(timeline.build(c, 1))
              if g.code == "unaccounted_nights"][0]
    client.post("/gaps/ignore?trip=1", data={"key": nights.key})
    assert not [g for g in timeline.gaps_for(c, 1) if g.code == "unaccounted_nights"]
    # The trip grows a leg at the far end: different dates, therefore a
    # different hole.
    reconcile.store(c, 1, None, [(ExtractedItem("transport", {
        "mode": "train", "number": "C", "start_local": "2026-08-25T13:00:00",
        "end_local": "2026-08-25T15:00:00", "from_name": "Valencia",
        "to_name": "Barcelona"}, 1.0).clean(), "human", None)])
    again = [g for g in timeline.gaps_for(c, 1) if g.code == "unaccounted_nights"]
    assert again, "the hole moved and nobody has decided anything about the new one"


# --- every renderer, not just the one you are looking at -------------------

def test_every_renderer_honours_an_ignore(client):
    """This codebase has twice paid for a display rule living in one of four
    renderers — the connector duration, then the timezone conversion. A warning
    that has been put aside but still shouts from the printed kit is the same
    bug with a friendlier face."""
    from app import summary
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    gap = [g for g in timeline.gaps(timeline.build(c, 1))
           if g.code == "unaccounted_nights"][0]
    words = "no accommodation"
    assert words in summary.gaps_text(c, 1)
    assert words in summary.digest(c, 1)
    client.post("/gaps/ignore?trip=1", data={"key": gap.key})
    assert words not in summary.gaps_text(c, 1), "the bot's /gaps still says it"
    assert words not in summary.digest(c, 1), "the digest still says it"
    assert words not in client.get("/?trip=1").text.split("ignored-fold")[0], \
        "the trip page still says it above the fold"


def test_an_ignore_belongs_to_its_trip(client):
    from datetime import date
    from app import trips
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    second = trips.create(c, date(2027, 3, 1), reuse=False)
    gap = timeline.gaps(timeline.build(c, 1))[0]
    client.post("/gaps/ignore?trip=1", data={"key": gap.key})
    assert timeline.ignored_keys(c, second) == set()


def test_a_stranger_cannot_silence_your_warnings(client):
    from app import accounts
    sign_in(client)
    c = con()
    a_trip_with_a_hole(c)
    gap = timeline.gaps(timeline.build(c, 1))[0]
    accounts.for_person(c, "selina", "user")
    hmc.sign_in(client, "selina", "user")
    r = client.post("/gaps/ignore?trip=1", data={"key": gap.key})
    assert r.status_code == 404
    assert gap.key in {g.key for g in timeline.gaps_for(c, 1)}
