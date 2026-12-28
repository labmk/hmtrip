"""Day routes, map links and phone links."""
from __future__ import annotations

import pytest

from app import db, places, timeline, ui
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


@pytest.mark.parametrize("name,expected", [
    ("Málaga-Costa del Sol Airport", "Málaga"),
    ("Nuremberg Airport", "Nuremberg"),
    ("Madrid Atocha", "Madrid"),
    ("Madrid-Chamartín-Clara Campoamor", "Madrid"),
    ("Valencia Joaquín Sorolla", "Valencia"),
    ("Salamanca District – Retiro Park & Movistar Arena", "Salamanca"),
    ("Frankfurt (Main) Hbf", "Frankfurt"),
])
def test_a_place_reduces_to_its_city(name, expected):
    assert places.short(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("New York Penn Station", "New York"),
    ("San Sebastián Donostia", "San Sebastián"),
    ("Los Angeles Union", "Los Angeles"),
])
def test_a_two_word_city_is_not_cut_in_half(name, expected):
    """Cutting after the first word turns New York into New."""
    assert places.short(name) == expected


def test_a_day_route_is_where_it_starts_and_where_it_ends(con):
    add(con, TRANSPORT, mode="flight", number="FR1", from_name="Nuremberg Airport",
        to_name="Málaga-Costa del Sol Airport", start_local="2026-08-14T11:45:00",
        end_local="2026-08-14T14:50:00")
    add(con, TRANSPORT, mode="taxi", from_name="Málaga-Costa del Sol Airport",
        to_name="Apartamentos El Marqués", start_local="2026-08-14T14:50:00")
    assert places.day_route(timeline.build(con, 1)) == ("Nuremberg", "Apartamentos")


def test_a_stay_takes_its_city_from_the_address(con):
    """A property name is marketing; the address ends with the city."""
    add(con, LODGING, place_name="Salamanca District – Retiro Park",
        address="Calle de Fernán González, 18, 28009 Madrid, Spain",
        start_local="2026-08-17T15:00:00")
    assert places.day_route(timeline.build(con, 1)) == ("Madrid", "Madrid")




def test_a_phone_number_is_dialable(con):
    add(con, LODGING, place_name="X", phone="+34 647 77 17 30",
        start_local="2026-08-14T15:00:00")
    html = ui.item(timeline.build(con, 1)[0], "apt1", [], [])
    assert 'href="tel:+34647771730"' in html


def test_a_taxi_from_an_apartment_uses_the_apartments_city(con):
    """The Madrid flat is called "Salamanca District – Retiro Park", and a taxi
    leaving it says it departs from that — which reduces to Salamanca, a
    different city entirely. The stay knows its own address."""
    add(con, LODGING, place_name="Salamanca District – Retiro Park & Movistar Arena",
        address="Calle de Fernán González, 18, 28009 Madrid, Spain",
        start_local="2026-08-17T15:00:00", end_local="2026-08-21T11:00:00")
    add(con, TRANSPORT, mode="taxi",
        from_name="Salamanca District – Retiro Park & Movistar Arena",
        to_name="Madrid-Chamartín-Clara Campoamor",
        start_local="2026-08-21T11:00:00")
    entries = timeline.build(con, 1)
    day = [e for e in entries if e.start.date().day == 21]
    assert places.day_route(day, entries) == ("Madrid", "Madrid")


@pytest.mark.parametrize("address,expected", [
    ("Calle Marqués de Larios 4, Málaga", "Málaga"),
    ("C. Moreno Carbonero, 1, Distrito Centro, 29005 Málaga, Spain", "Málaga"),
    ("Calle de Fernán González, 18, 28009 Madrid, Spain", "Madrid"),
    ("Carrer del Pintor Maella, Camins al Grau, 46023 Valencia, Spain", "Valencia"),
])
def test_the_city_is_found_wherever_the_address_puts_it(con, address, expected):
    """Taking a fixed position gets it wrong both ways: some addresses end with
    the city and some end with the country. The first version read the street
    as the city."""
    item = add(con, LODGING, place_name="X", address=address,
               start_local="2026-08-14T15:00:00")
    assert places._city_of(timeline.build(con, 1)[0]) == expected


# --- a station named but not coded ----------------------------------------

def test_a_station_is_found_by_its_printed_name(tmp_path):
    """The live France trip: Deutsche Bahn tickets carry `Nürnberg Hbf` and no
    UIC code, so every German leg was stored with no coordinates and the map
    drew Paris and nothing else — with no hint that half the trip was missing.
    """
    from app.reference.codes import Reference
    ref = Reference()
    if not ref.available:
        import pytest
        pytest.skip("no reference database")
    place = ref.by_name("Nürnberg Hbf")
    assert place and round(place.lat, 2) == 49.45 and round(place.lng, 2) == 11.08


def test_one_located_row_among_unlocated_duplicates_still_resolves(tmp_path):
    """`Stuttgart Hbf` is three rows in this data — one with coordinates, two
    without. That is the case that has to work."""
    from app.reference.codes import Reference
    ref = Reference()
    if not ref.available:
        import pytest
        pytest.skip("no reference database")
    place = ref.by_name("Stuttgart Hbf")
    assert place and round(place.lat, 2) == 48.78


def test_an_ambiguous_name_is_refused(tmp_path):
    """Two stations of the same name in different places is exactly the case
    that must not be guessed — a point in the wrong country is worse on a map
    than no point at all."""
    from app.reference.codes import Reference
    ref = Reference()
    if not ref.available:
        import pytest
        pytest.skip("no reference database")
    assert ref.by_name("Hauptbahnhof") is None
    assert ref.by_name("") is None


def test_the_name_lookup_only_adds_coordinates(tmp_path):
    """It never renames: the printed name is what the traveller reads on the
    departure board."""
    from app.reference.codes import Reference, enrich
    ref = Reference()
    if not ref.available:
        import pytest
        pytest.skip("no reference database")
    out = enrich({"from_name": "Nürnberg Hbf", "to_name": "Stuttgart Hbf"}, ref)
    assert "from_name" not in out and "to_name" not in out
    assert out["from_lat"] and out["to_lat"]
