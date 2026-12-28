"""The forecast strip: where the trip is each day, and how the bar is scaled."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from app import db, timeline, ui, weather
from app.extract import reconcile
from app.model import ExtractedItem, LODGING, TRANSPORT


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No network in tests. The layout is what is under test, and a suite that
    calls open-meteo is a suite that fails on a train."""
    monkeypatch.setenv("HMTRIP_WEATHER", "0")
    monkeypatch.setattr(weather, "CACHE", tmp_path / "wx")


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    c.execute("INSERT INTO trips(id, name) VALUES(1,'T')")
    c.commit()
    return c


def add(con, kind, **fields):
    reconcile.store(con, 1, None,
                    [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])


def spain(con):
    add(con, TRANSPORT, mode="flight", number="FR1", start_local="2026-08-14T11:45:00",
        end_local="2026-08-14T14:50:00", from_lat=49.49, from_lng=11.06,
        to_lat=36.67, to_lng=-4.49)
    add(con, LODGING, place_name="El Marques", start_local="2026-08-14T15:00:00",
        end_local="2026-08-17T11:00:00", lat=36.71, lng=-4.42)
    add(con, LODGING, place_name="Salamanca", start_local="2026-08-17T15:00:00",
        end_local="2026-08-19T11:00:00", lat=40.42, lng=-3.67)


def test_each_day_takes_the_place_you_sleep(con):
    """The bar under Tuesday is the weather in Madrid because that is where
    Tuesday is — nobody picks a city."""
    spain(con)
    places = weather.places_by_day(timeline.build(con, 1))
    assert places[date(2026, 8, 15)] == (36.71, -4.42)
    assert places[date(2026, 8, 18)] == (40.42, -3.67)


def test_a_day_with_no_record_inherits_the_one_before(con):
    """A trip is continuous even when its records are not."""
    add(con, LODGING, place_name="Stay", start_local="2026-08-14T15:00:00",
        end_local="2026-08-16T11:00:00", lat=36.7, lng=-4.4)
    add(con, TRANSPORT, mode="train", number="X", start_local="2026-08-19T09:00:00",
        from_lat=40.0, from_lng=-3.0, to_lat=39.0, to_lng=-0.3)
    places = weather.places_by_day(timeline.build(con, 1))
    assert places[date(2026, 8, 17)] == (36.7, -4.4)


def test_the_bar_is_scaled_to_the_whole_trip_not_to_itself(con):
    """Scaling each bar to its own range would make a 24–31° day and a 15–34°
    day look identical, which is the comparison the strip exists to make."""
    forecast = {
        date(2026, 8, 14): weather.Day(date(2026, 8, 14), 24, 31),
        date(2026, 8, 15): weather.Day(date(2026, 8, 15), 15, 34),
    }
    lo, hi = weather.span(forecast)
    assert (lo, hi) == (15, 34)
    cool = ui.weather_bar(date(2026, 8, 14), forecast, lo, hi)
    warm = ui.weather_bar(date(2026, 8, 15), forecast, lo, hi)
    assert "left:47.4%" in cool and "width:36.8%" in cool
    assert "left:0.0%" in warm and "width:100.0%" in warm


def test_the_colour_follows_the_temperature(con):
    assert weather.colour(5) != weather.colour(35)
    assert weather.colour(-40) == weather.SCALE[0][1], "clamped at both ends"
    assert weather.colour(60) == weather.SCALE[-1][1]


def test_climatology_is_drawn_differently_from_a_forecast(con):
    """"What August is usually like" and "what next Tuesday will be" must not
    read the same."""
    day = date(2026, 8, 14)
    typical = {day: weather.Day(day, 20, 30, typical=True)}
    html = ui.weather_bar(day, typical, 20, 30)
    assert "typical" in html


def test_a_day_with_no_weather_renders_nothing(con):
    assert ui.weather_bar(date(2026, 8, 14), {}, 0, 1) == ""


def test_nothing_is_fetched_when_the_network_is_refused(con):
    spain(con)
    got = weather.for_trip(con, 1, timeline.build(con, 1),
                           today=date(2026, 8, 13), block=True)
    assert got == {}, "and the page still renders"


def test_a_cached_forecast_is_used_without_a_request(con, tmp_path):
    """Whatever is cached is drawn immediately; the refresh happens behind the
    page, because a trip page that waits on an API fails in a hotel lobby."""
    start = date(2026, 8, 14)
    key = f"f_36.71_-4.42_{start}_{start + timedelta(days=1)}"
    (tmp_path / "wx").mkdir(parents=True, exist_ok=True)
    (tmp_path / "wx" / f"{key}.json").write_text(json.dumps({"daily": {
        "time": [start.isoformat()], "temperature_2m_max": [31.0],
        "temperature_2m_min": [24.0], "weather_code": [0]}}))
    got = weather.days(36.71, -4.42, start, start + timedelta(days=1),
                       today=start, block=False)
    assert got[start].tmax == 31.0 and got[start].icon == "☀️"


def test_the_past_needs_no_forecast(con):
    spain(con)
    got = weather.for_trip(con, 1, timeline.build(con, 1),
                           today=date(2027, 1, 1), block=True)
    assert got == {}


def test_a_stay_shows_a_bar_for_every_day_you_are_there(con):
    """Four nights in Málaga showed one bar, because the day headers only cover
    days that have a record — and a stay is exactly the stretch where nothing is
    scheduled."""
    from app.model import LODGING as L
    entry = timeline.Entry(1, L, "apt1",
                           __import__("datetime").datetime(2026, 8, 14, 15, 0),
                           __import__("datetime").datetime(2026, 8, 17, 11, 0),
                           "El Marques", {})
    forecast = {date(2026, 8, d): weather.Day(date(2026, 8, d), 20 + d, 30 + d)
                for d in (14, 15, 16, 17)}
    html = ui.weather_days(entry, forecast, 20, 47)
    assert html.count('class="wx-fill"') == 4, "check-in to check-out inclusive"
    assert "Fri" in html and "Mon" in html


def test_a_journey_gets_no_daily_strip(con):
    from app.model import TRANSPORT as T
    entry = timeline.Entry(1, T, "train1",
                           __import__("datetime").datetime(2026, 8, 17, 11, 0),
                           __import__("datetime").datetime(2026, 8, 17, 14, 0),
                           "train", {})
    assert ui.weather_days(entry, {date(2026, 8, 17): weather.Day(
        date(2026, 8, 17), 20, 30)}, 20, 30) == ""


def test_the_live_shape_is_four_bars_in_malaga_and_five_in_madrid(con):
    """Check-in to check-out inclusive, which is how many days you are actually
    in the city — 14→17 Aug is four, 17→21 is five."""
    from datetime import datetime
    from app.model import LODGING as L
    forecast = {date(2026, 8, d): weather.Day(date(2026, 8, d), 22, 32)
                for d in range(14, 26)}
    malaga = timeline.Entry(1, L, "apt1", datetime(2026, 8, 14, 15),
                            datetime(2026, 8, 17, 11), "El Marques", {})
    madrid = timeline.Entry(2, L, "apt2", datetime(2026, 8, 17, 15),
                            datetime(2026, 8, 21, 11), "Salamanca", {})
    assert ui.weather_days(malaga, forecast, 22, 32).count("wx-fill") == 4
    assert ui.weather_days(madrid, forecast, 22, 32).count("wx-fill") == 5
