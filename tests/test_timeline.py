"""Timeline and gap detection.

The scenario is the real August 2026 trip that specified this tool, rebuilt from
synthetic parts: Málaga → Madrid on the 17th, Madrid → Valencia on the 21st, and
lodging in Málaga for the 14th–17th only. That leaves four nights in Madrid with
no bed and an arrive-Atocha / depart-Chamartín mismatch — neither of which any
tool we tried ever mentioned.
"""
from __future__ import annotations

from datetime import date

import pytest

from app import db, timeline, trips
from app.timeline import Entry
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'August 2026 · Spain')")
    c.commit()
    return c


def add(con, kind, **fields):
    item = ExtractedItem(kind, fields, 0.95).clean()
    return reconcile.store(con, 1, None, [(item, "machine", None)])[0]


def full_trip(con):
    add(con, LODGING, place_name="Apartamentos Sinteticos",
        start_local="2026-08-14T15:00:00", end_local="2026-08-17T11:00:00",
        lat=36.72, lng=-4.42)
    add(con, TRANSPORT, mode="train", number="06021",
        start_local="2026-08-17T11:34:00", end_local="2026-08-17T14:22:00",
        from_name="Málaga-María Zambrano", to_name="Madrid Atocha")
    add(con, TRANSPORT, mode="train", number="06132",
        start_local="2026-08-21T13:30:00", end_local="2026-08-21T15:24:00",
        from_name="Madrid-Chamartín-Clara Campoamor", to_name="Valencia Joaquín Sorolla")


def codes(gs):
    return [g.code for g in gs]


def test_entries_are_ordered_and_have_durations(con):
    full_trip(con)
    entries = timeline.build(con, 1)
    assert [e.kind for e in entries] == [LODGING, TRANSPORT, TRANSPORT]
    assert entries[1].duration.total_seconds() == 2 * 3600 + 48 * 60


def test_four_unaccounted_nights_in_madrid_are_reported(con):
    full_trip(con)
    gs = [g for g in timeline.gaps(timeline.build(con, 1))
          if g.code == "unaccounted_nights"]
    assert len(gs) == 1, "consecutive missing nights must collapse into one gap"
    assert gs[0].starts == date(2026, 8, 17)
    assert gs[0].ends == date(2026, 8, 20)
    assert "4 nights" in gs[0].message
    assert gs[0].remedy      # a warning without a next action is just anxiety


def test_arriving_at_one_station_and_leaving_from_another_is_flagged(con):
    full_trip(con)
    gs = [g for g in timeline.gaps(timeline.build(con, 1))
          if g.code == "location_discontinuity"]
    # Two now, and both are real: getting from the apartment to the station, and
    # crossing Madrid from Atocha to Chamartin. Stays are steps in the chain.
    assert any("Atocha" in g.message and "Chamart" in g.message for g in gs)
    assert any("Apartamentos" in g.message for g in gs)


def test_checkout_night_is_not_counted_as_covered(con):
    """A stay ending on the 17th does not give you a bed on the night of the
    17th — off-by-one here would hide a real missing night."""
    add(con, LODGING, place_name="Hotel", start_local="2026-08-14T15:00:00",
        end_local="2026-08-16T11:00:00")
    add(con, TRANSPORT, mode="train", number="X", start_local="2026-08-17T09:00:00",
        end_local="2026-08-17T10:00:00", from_name="A", to_name="B")
    gs = [g for g in timeline.gaps(timeline.build(con, 1))
          if g.code == "unaccounted_nights"]
    assert gs and gs[0].starts == date(2026, 8, 16)


def test_no_gap_when_lodging_covers_everything(con):
    add(con, LODGING, place_name="Hotel", start_local="2026-08-14T15:00:00",
        end_local="2026-08-16T11:00:00")
    add(con, TRANSPORT, mode="train", number="X", start_local="2026-08-16T09:00:00",
        end_local="2026-08-16T10:00:00", from_name="Hotel", to_name="Hotel")
    assert "unaccounted_nights" not in codes(timeline.gaps(timeline.build(con, 1)))


def test_impossible_connection_is_an_error(con):
    add(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T11:00:00",
        end_local="2026-08-17T15:00:00", from_name="X", to_name="Y")
    add(con, TRANSPORT, mode="flight", number="B", start_local="2026-08-17T14:00:00",
        end_local="2026-08-17T16:00:00", from_name="Y", to_name="Z")
    gs = [g for g in timeline.gaps(timeline.build(con, 1))
          if g.code == "impossible_connection"]
    assert gs and gs[0].severity == "error"


def test_missing_arrival_is_reported_not_guessed(con):
    """Renfe's barcode omits the arrival; inventing a duration would be worse."""
    add(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T11:00:00",
        from_name="X", to_name="Y")
    gs = [g for g in timeline.gaps(timeline.build(con, 1)) if g.code == "no_arrival_time"]
    assert gs and gs[0].severity == "info"
    # "trip1 has no arrival time": the handle is ours, nobody else knows it.
    assert gs[0].message.startswith("train A X → Y has no arrival time")


def test_two_names_for_the_same_station_do_not_raise_a_flag(con):
    add(con, TRANSPORT, mode="train", number="A", start_local="2026-08-17T09:00:00",
        end_local="2026-08-17T10:00:00", from_name="X", to_name="Madrid Atocha")
    add(con, TRANSPORT, mode="train", number="B", start_local="2026-08-17T12:00:00",
        end_local="2026-08-17T13:00:00",
        from_name="Madrid-Puerta de Atocha-Almudena Grandes", to_name="Z")
    assert "location_discontinuity" not in codes(timeline.gaps(timeline.build(con, 1)))


def test_undated_items_stay_on_the_trip(con):
    full_trip(con)
    add(con, "wish", place_name="Museo Sorolla")
    entries = timeline.build(con, 1)
    assert entries[-1].kind == "wish", "undated items sort last, never vanish"


# --- trip identity and assignment ---------------------------------------

def test_trip_is_named_month_year_country():
    assert trips.suggest_name(date(2026, 8, 14), "Spain") == "August 2026 · Spain"
    assert trips.suggest_name(date(2026, 8, 14), None) == "August 2026"


def test_create_is_idempotent_and_commits(con):
    """`RETURNING id` leaves a cursor open; committing before consuming it
    raises 'SQL statements in progress'. Caught only by actually calling it."""
    a = trips.create(con, date(2026, 8, 14), "Spain")
    b = trips.create(con, date(2026, 8, 20), "Spain")   # same month/year/country
    assert a == b, "one trip per month/year/country, not one per document"
    fresh = con.execute("SELECT name FROM trips WHERE id=?", (a,)).fetchone()
    assert fresh["name"] == "August 2026 · Spain"


def test_document_inside_the_span_is_filed_automatically(con):
    full_trip(con)
    m = trips.match(con, date(2026, 8, 19))
    assert m.trip_id == 1 and not m.unfiled


def test_document_just_outside_the_span_is_still_filed(con):
    full_trip(con)
    m = trips.match(con, date(2026, 8, 23))
    assert m.trip_id == 1
    assert m.confidence < 1.0, "within slack, so not a certain match"


def test_far_away_document_goes_to_the_unfiled_tray(con):
    full_trip(con)
    m = trips.match(con, date(2027, 3, 1))
    assert m.unfiled and "no trip" in m.reason


def test_undated_document_goes_to_the_unfiled_tray(con):
    full_trip(con)
    assert trips.match(con, None).unfiled


def test_overlapping_trips_are_never_guessed_between(con):
    """A wrong silent answer here poisons the timeline; the tray is honest."""
    full_trip(con)
    con.execute("INSERT INTO trips(id, name) VALUES(2,'Day trip')")
    con.commit()
    reconcile.store(con, 2, None, [(ExtractedItem(
        TRANSPORT, {"mode": "train", "number": "Z",
                    "start_local": "2026-08-18T09:00:00",
                    "end_local": "2026-08-20T10:00:00"}, 0.9).clean(), "machine", None)])
    m = trips.match(con, date(2026, 8, 19))
    assert m.unfiled and "ambiguous" in m.reason


# --- the trip is ONE chain, stays included -------------------------------

def realistic_flow(con):
    """flight → apartment → train → hotel, the shape a real trip has."""
    add(con, TRANSPORT, mode="flight", number="FR5095",
        start_local="2026-08-14T11:45:00", end_local="2026-08-14T14:50:00",
        from_name="Nuremberg", to_name="Malaga Airport")
    add(con, LODGING, place_name="Apartamentos El Marques",
        start_local="2026-08-14T15:00:00", end_local="2026-08-17T11:00:00")
    add(con, TRANSPORT, mode="train", number="06021",
        start_local="2026-08-17T11:34:00", end_local="2026-08-17T14:22:00",
        from_name="Malaga-Maria Zambrano", to_name="Madrid Atocha")
    add(con, LODGING, place_name="Salamanca District",
        start_local="2026-08-17T15:00:00", end_local="2026-08-21T11:00:00")


def test_a_stay_is_a_step_in_the_chain_not_a_parallel_track(con):
    """The gaps must be flight→apartment and apartment→train, NOT flight→train.

    Checking transport against transport only skipped straight over the stay and
    proposed connecting the flight to a train three days later.
    """
    realistic_flow(con)
    gs = [g for g in timeline.gaps(timeline.build(con, 1))
          if g.code == "location_discontinuity"]
    messages = " | ".join(g.message for g in gs)
    assert "Malaga Airport" in messages and "Apartamentos" in messages
    assert not any("Nuremberg" in g.message and "Zambrano" in g.message for g in gs), \
        "a flight must never be paired with a train across a stay"


def test_a_transfer_out_of_a_stay_lasts_minutes_not_days(con):
    """Regression for a 68-hour taxi on the live timeline."""
    realistic_flow(con)
    entries = timeline.build(con, 1)
    stay = next(e for e in entries if e.kind == LODGING)
    train = next(e for e in entries if e.kind == TRANSPORT
                 and e.start.day == 17 and e.fields.get("number"))
    # A transfer runs from when you LEAVE the stay to when the train departs.
    minutes = (train.time_in - stay.time_out).total_seconds() / 60
    assert 0 <= minutes <= 60, f"{minutes} minutes between checkout and departure"


def test_a_day_trip_from_a_base_is_not_an_impossible_connection(con):
    """A stay overlaps the excursions taken from it; that is normal."""
    add(con, LODGING, place_name="Base", start_local="2026-08-14T15:00:00",
        end_local="2026-08-20T11:00:00")
    add(con, TRANSPORT, mode="train", number="D1", start_local="2026-08-16T09:00:00",
        end_local="2026-08-16T10:00:00", from_name="Base", to_name="Ronda")
    assert "impossible_connection" not in codes(timeline.gaps(timeline.build(con, 1)))


# --- a journey states three things ----------------------------------------

def _journey(mode="flight", start=(11, 45), end=(14, 50), day_out=14):
    from datetime import datetime
    return Entry(item_id=1, kind="transport", ref="flight1",
                 start=datetime(2026, 8, 14, *start),
                 end=datetime(2026, 8, day_out, *end),
                 title="FR5095 Nuremberg → Málaga",
                 fields={"mode": {"value": mode}})


def test_a_journey_shows_departure_and_arrival():
    """A ticket says leaves, takes, lands. Showing two of the three makes the
    reader do the arithmetic standing at an airport."""
    from app.timeline import clock_span
    assert clock_span(_journey()) == "11:45 – 14:50"


def test_an_overnight_journey_says_which_day_it_lands():
    from app.timeline import clock_span
    assert clock_span(_journey(start=(23, 40), end=(6, 15), day_out=15)) \
        == "23:40 – 06:15+1"


def test_a_connector_keeps_its_departure_only():
    """A taxi built to fill the hole between two legs ends when the next thing
    starts. Printing that as an arrival asserts a two-and-a-half-hour cab ride
    nobody booked — the same reason its duration is hidden."""
    from app.timeline import clock_span
    assert clock_span(_journey(mode="taxi", start=(14, 22), end=(16, 52))) == "14:22"


def test_an_activity_says_when_it_ends():
    """hmtrip#232: an end that was typed in is shown, one without a time of day is not."""
    from datetime import datetime
    from app.timeline import clock_span
    def act(said):
        return Entry(item_id=3, kind="activity", ref="act1", start=datetime(2026, 8, 14, 10, 0),
                     end=datetime.fromisoformat(said), title="Museum",
                     fields={"end_local": {"value": said}})
    assert clock_span(act("2026-08-14T12:30")) == "10:00 – 12:30"
    assert clock_span(act("2026-08-15T00:30")) == "10:00 – 00:30+1"
    assert clock_span(act("2026-08-15")) == "10:00"


def test_a_stay_is_unchanged():
    """Stays are measured in nights; a check-out clock beside a check-in one
    reads as a two-hour hotel."""
    from datetime import datetime
    from app.timeline import clock_span
    stay = Entry(item_id=2, kind="lodging", ref="apt1",
                 start=datetime(2026, 8, 14, 15, 0),
                 end=datetime(2026, 8, 17, 11, 0), title="Apartamentos", fields={})
    assert clock_span(stay) == "15:00"


def test_an_arrival_that_is_not_after_departure_is_not_shown():
    """Extraction sometimes yields an end equal to the start, or earlier. That
    is a missing arrival, not a zero-length flight."""
    from app.timeline import clock_span
    assert clock_span(_journey(end=(11, 45))) == "11:45"


def test_the_picture_and_the_text_agree_about_connectors():
    """The rule lived in two places and only one of them had it: the digest
    stopped printing `taxi3 (2h 30m)` in August and the bot's picture went on
    claiming a four-and-a-half-hour taxi to the airport."""
    from app.export import snapshot
    from app import summary
    taxi = _journey(mode="taxi", start=(11, 0), end=(15, 30))
    assert snapshot._duration(taxi) == ""
    assert summary._duration(taxi) == ""
    flight = _journey()
    assert snapshot._duration(flight) == "(3h 05m)"
    assert summary._duration(flight) == " (3h 05m)"


def test_every_renderer_hides_a_connector_duration():
    """It lived in one of four: the digest. The web card said `taxi2 (0h 38m)`,
    the bot's picture and the printed kit said `taxi5 (4h 30m)`."""
    from app import summary
    from app.export import kit, snapshot
    from app.timeline import duration_text
    taxi = _journey(mode="taxi", start=(11, 0), end=(15, 30))
    assert duration_text(taxi) == ""
    assert summary._duration(taxi) == ""
    assert snapshot._duration(taxi) == ""
    assert kit._duration(taxi) == ""
    assert duration_text(_journey()) == "3h 05m"


# --- time zones -----------------------------------------------------------
#
# Reported from the live trip: a nine-hour flight to Tashkent. The clocks say
# nine, the aeroplane takes six and twenty, and the three hours in between are
# Frankfurt (+02) meeting Tashkent (+05).


def _crossing(start, end, out_tz, back_tz, day_out=28, day_in=28):
    from datetime import datetime
    return Entry(item_id=9, kind="transport", ref="flight2",
                 start=datetime(2026, 8, day_in, *start),
                 end=datetime(2026, 8, day_out, *end),
                 title="HH-492 Frankfurt → Tashkent",
                 fields={"mode": {"value": "flight"},
                         "start_tz": {"value": out_tz},
                         "end_tz": {"value": back_tz}})


def test_a_flight_east_is_not_as_long_as_the_clocks_say():
    """The live record: FRA 14:50 → TAS 00:10 next morning, printed as 9h 20m."""
    e = _crossing((14, 50), (0, 10), "Europe/Berlin", "Asia/Tashkent", day_out=29)
    assert timeline.duration_text(e) == "6h 20m"
    # And what it SHOWS is still both wall clocks, with the day it lands.
    assert timeline.clock_span(e) == "14:50 – 00:10+1"


def test_a_flight_west_is_longer_than_the_clocks_say():
    """The return leg, and the more dangerous half: TAS 09:40 → FRA 13:35 read
    3h 55m for nearly seven hours, which is short enough to look plausible."""
    e = _crossing((9, 40), (13, 35), "Asia/Tashkent", "Europe/Berlin", day_out=4, day_in=4)
    assert timeline.duration_text(e) == "6h 55m"


def test_one_zone_missing_leaves_the_arithmetic_alone():
    """Half a conversion is an invented offset. With one side unstated the
    honest answer is the clock difference, which is what every document that
    stays in one country means anyway."""
    e = _crossing((14, 50), (18, 10), "Europe/Berlin", "")
    assert timeline.duration_text(e) == "3h 20m"
    e = _crossing((14, 50), (18, 10), "", "Asia/Tashkent")
    assert timeline.duration_text(e) == "3h 20m"


def test_a_zone_nobody_has_heard_of_is_treated_as_absent():
    """A typo in a field an extractor filled must not put a stack trace on the
    timeline: the duration is worth more than the conversion."""
    e = _crossing((14, 50), (18, 10), "Europe/Berlin", "Mars/Olympus")
    assert timeline.duration_text(e) == "3h 20m"


def test_the_same_zone_still_crosses_its_own_summer_time():
    """Both sides in Berlin, over the spring-forward hour: the clocks say four
    hours and the train is on the rails for three."""
    from datetime import datetime
    e = Entry(item_id=10, kind="transport", ref="train9",
              start=datetime(2026, 3, 29, 1, 0), end=datetime(2026, 3, 29, 5, 0),
              title="night train", fields={"mode": {"value": "train"},
                                           "start_tz": {"value": "Europe/Berlin"},
                                           "end_tz": {"value": "Europe/Berlin"}})
    assert timeline.duration_text(e) == "3h 00m"


def test_every_renderer_crosses_the_zone_too():
    """The connector rule was fixed four times, once per renderer. This one is
    fixed in `Entry.duration`, so the proof is that all four moved together."""
    from app import summary
    from app.export import kit, snapshot
    e = _crossing((14, 50), (0, 10), "Europe/Berlin", "Asia/Tashkent", day_out=29)
    assert summary._duration(e) == " (6h 20m)"
    assert snapshot._duration(e) == "(6h 20m)"
    assert kit._duration(e) == "6h 20m"


# --- live board -----------------------------------------------------------

def test_a_departure_with_no_realtime_and_no_platform_is_not_shown(monkeypatch):
    """The Spanish case, measured: the Renfe and Ouigo feeds answer with the
    timetable, `realTime: false` and `track: null`. The ticket already said
    that, so there is nothing live to show."""
    from app import db, live
    from datetime import datetime, timedelta
    con = db.connect(":memory:")
    db.migrate(con)
    soon = datetime.now() + timedelta(hours=1)
    monkeypatch.setattr(live, "stop_id", lambda con_, name: "es-Ouigo_007154413")
    monkeypatch.setattr(live, "board", lambda stop, when: [{
        "realTime": False, "cancelled": False, "routeShortName": "06021",
        "place": {"scheduledDeparture": soon.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "departure": soon.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "track": None, "scheduledTrack": None}}])
    e = _journey(mode="train")
    e = Entry(1, "transport", "train1", soon, soon + timedelta(hours=2), "iryo",
              {"mode": {"value": "train"}, "from_name": {"value": "Málaga"},
               "number": {"value": "06021"}})
    assert live.for_entry(con, e) is None


def test_a_platform_is_shown_even_when_the_train_is_on_time(monkeypatch):
    from app import db, live
    from datetime import datetime, timedelta
    con = db.connect(":memory:")
    db.migrate(con)
    soon = datetime.now() + timedelta(hours=1)
    monkeypatch.setattr(live, "stop_id", lambda con_, name: "de-nuremberg")
    monkeypatch.setattr(live, "board", lambda stop, when: [{
        "realTime": True, "cancelled": False, "routeShortName": "ICE 622",
        "agencyName": "DB Fernverkehr AG",
        "place": {"scheduledDeparture": soon.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "departure": soon.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "track": "4", "scheduledTrack": "4"}}])
    e = Entry(1, "transport", "train1", soon, soon + timedelta(hours=2), "ICE",
              {"mode": {"value": "train"}, "from_name": {"value": "Nürnberg Hbf"},
               "number": {"value": "622"}})
    found = live.for_entry(con, e)
    assert found and found.track == "4" and found.delay_minutes == 0


def test_a_departure_days_away_is_never_looked_up(monkeypatch):
    """No platform is published a week ahead, nobody is at the station, and the
    service is run by volunteers."""
    from app import db, live
    from datetime import datetime, timedelta
    con = db.connect(":memory:")
    db.migrate(con)
    monkeypatch.setattr(live, "stop_id",
                        lambda *a: pytest.fail("it should not have asked"))
    far = datetime.now() + timedelta(days=6)
    e = Entry(1, "transport", "train1", far, far + timedelta(hours=2), "iryo",
              {"mode": {"value": "train"}, "from_name": {"value": "Málaga"}})
    assert live.for_entry(con, e) is None


def test_a_stay_sorts_at_the_end_of_its_first_day(tmp_path):
    """Live, from the France trip: train3 arrived in Stuttgart at 11:42, the
    Paris apartment said "from 14:00", train4 left Stuttgart at 14:43. Ordered
    by the check-in time the chain read Stuttgart → Paris → Stuttgart and
    reported two location discontinuities on a trip where nothing was wrong.

    A check-in time is a policy, not an arrival."""
    from datetime import datetime
    from app.timeline import Entry, gaps
    from app.model import LODGING, TRANSPORT

    def entry(i, kind, ref, start, end, title, **f):
        return Entry(i, kind, ref, start, end, title,
                     {k: {"value": v} for k, v in f.items()})

    legs = [
        entry(1, TRANSPORT, "train3", datetime(2026, 8, 7, 11, 0),
              datetime(2026, 8, 7, 11, 42), "train IC 2162",
              from_name="Nürnberg Hbf", to_name="Stuttgart Hbf"),
        entry(2, LODGING, "hotel1", datetime(2026, 8, 7, 14, 0),
              datetime(2026, 8, 11, 11, 0), "Suite Sartre",
              place_name="Paris"),
        entry(3, TRANSPORT, "train4", datetime(2026, 8, 7, 14, 43),
              datetime(2026, 8, 7, 19, 0), "train ICE 9572",
              from_name="Stuttgart Hbf", to_name="Paris Est"),
    ]
    ordered = sorted(legs, key=lambda e: e.sort_at)
    assert [e.ref for e in ordered] == ["train3", "train4", "hotel1"]
    assert not [g for g in gaps(ordered) if g.code == "location_discontinuity"]

    # The stated check-in is demoted, not discarded — the card still shows it.
    assert legs[1].start == datetime(2026, 8, 7, 14, 0)


def test_a_journey_without_a_mode_is_named_by_its_route():
    """hmobile#511: it read "transport Bluehaven → Amberport"."""
    from app.timeline import _title
    def named(**f):
        return _title("transport", {k: {"value": v} for k, v in f.items()})
    assert named(from_name="Bluehaven", to_name="Amberport") == "Bluehaven → Amberport"
    assert named(mode="taxi", from_name="Bluehaven", to_name="Amberport") == "taxi Bluehaven → Amberport"
    assert named() == "transport"
