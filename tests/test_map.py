"""The map: order, direction, and not stacking four labels on one pixel."""
from __future__ import annotations

import os

import pytest

from app import db, timeline
from app.export import mapview
from app.extract import reconcile
from app.model import ExtractedItem


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    """Never fetch a tile in tests. The layout is what is under test, and a
    suite that talks to openstreetmap.org is a suite that fails on a train."""
    monkeypatch.setenv("HMTRIP_TILES", "0")
    monkeypatch.setattr(mapview, "CACHE", tmp_path / "tiles")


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
    add(con, "transport", mode="flight", number="FR5095",
        start_local="2026-08-14T11:45:00", from_name="Nuremberg", to_name="Malaga",
        from_lat=49.4986, from_lng=11.0669, to_lat=36.6755, to_lng=-4.4915)
    add(con, "lodging", place_name="El Marques", start_local="2026-08-14T15:00:00",
        lat=36.7196, lng=-4.4200)
    add(con, "transport", mode="train", number="06021",
        start_local="2026-08-17T11:34:00", from_name="Maria Zambrano",
        to_name="Atocha", from_lat=36.7115, from_lng=-4.4318,
        to_lat=40.4067, to_lng=-3.6900)
    add(con, "lodging", place_name="Salamanca", start_local="2026-08-17T15:00:00",
        lat=40.4230, lng=-3.6780)


def view(con):
    return mapview.layout(timeline.build(con, 1))


def test_points_in_one_city_become_one_marker(con):
    """Málaga's airport, its station and the apartment between them are 5 km
    apart — on a map that also shows Nuremberg they land on the same pixel."""
    spain(con)
    v = view(con)
    assert len(v.stops) == 3, [s.labels for s in v.stops]
    malaga = [s for s in v.stops if any("Malaga" in l for l in s.labels)][0]
    assert len(malaga.labels) >= 2


def test_no_two_markers_overlap(con):
    spain(con)
    v = view(con)
    import math
    for i, a in enumerate(v.stops):
        for b in v.stops[i + 1:]:
            assert math.hypot(a.x - b.x, a.y - b.y) > mapview.MERGE_PX * 0.9


def test_stops_are_numbered_in_trip_order(con):
    spain(con)
    v = view(con)
    assert [s.order for s in v.stops] == [1, 2, 3]
    assert "Nuremberg" in v.stops[0].label


def test_every_label_carries_its_date(con):
    spain(con)
    for s in view(con).stops:
        assert any(l[:2].isdigit() for l in s.labels), s.labels


def test_labels_do_not_collide_with_each_other_or_a_marker(con):
    spain(con)
    v = view(con)
    boxes = []
    for s in v.stops:
        w = min(len(s.label), 42) * mapview._CHAR_W
        x0 = s.x + s.dx - (w if s.anchor == "end" else 0)
        boxes.append((x0, s.y + s.dy - mapview._LINE_H, x0 + w, s.y + s.dy))
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]
    for box in boxes:
        for s in v.stops:
            marker = (s.x - 13, s.y - 13, s.x + 13, s.y + 13)
            assert (box[2] < marker[0] or marker[2] < box[0]
                    or box[3] < marker[1] or marker[3] < box[1])


def test_legs_run_in_the_direction_of_travel(con):
    spain(con)
    v = view(con)
    flight = v.legs[0]
    assert "Nuremberg" in flight.a.label and "Malaga" in flight.b.label


def test_a_leg_is_trimmed_so_the_arrowhead_is_visible(con):
    """Drawn centre to centre, the arrowhead sits under an 11px disc and the
    map stops being a journey."""
    ax, ay, bx, by = mapview._trim(0, 0, 300, 0, 13.5)
    assert ax == pytest.approx(13.5) and bx == pytest.approx(286.5)


def test_a_very_short_leg_is_left_alone(con):
    assert mapview._trim(0, 0, 10, 0, 13.5) == (0, 0, 10, 0)


def test_the_svg_is_self_contained(con):
    spain(con)
    svg = mapview.svg(view(con))
    assert svg.startswith("<svg") and "</svg>" in svg
    # The namespace is a name, never fetched: it lets the same text be a file of its
    # own (the carried copy's `map?trip=`). Anything else with a scheme would be a fetch.
    body = svg.replace('xmlns="http://www.w3.org/2000/svg"', "", 1)
    assert "http://" not in body and "https://" not in body, \
        "a package that fetches anything fails in aeroplane mode"
    assert "OpenStreetMap" in svg, "attribution is a licence condition"


def test_a_trip_with_no_coordinates_has_no_map(con):
    add(con, "activity", place_name="Somewhere", start_local="2026-08-14T10:00:00")
    assert view(con).empty
    assert mapview.svg(view(con)) == ""


def test_tiles_are_never_fetched_when_disabled(con, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("attempted a network fetch")
    monkeypatch.setattr(mapview.urllib.request, "urlopen", boom)
    spain(con)
    assert mapview.tile_images(view(con)) == []


# --- the household's home (app/home.py, contract 1.35) -------------------------

# Made-up places. Spain's trip above is fitted to Nuremberg..Salamanca, so a point in
# Castile is inside the view and Mocktown-East (60.0, 30.0, nowhere near) is a long way outside.
INSIDE = {"precision": "city", "lat": 38.5, "lon": -4.0, "radius_m": 300000,
          "country": "ES", "city": "Mocktown", "timezone": None}


def with_home(con, **over):
    return mapview.layout(timeline.build(con, 1), home={**INSIDE, **over})


def test_home_is_drawn_when_it_falls_inside_the_view(con):
    spain(con)
    v = with_home(con)
    assert v.home is not None and 0 <= v.home.x <= v.width and 0 <= v.home.y <= v.height
    svg = mapview.svg(v)
    assert 'aria-label="Home"' in svg and "<title>Home</title>" in svg
    assert 'class="hm-home"' in svg


def test_home_never_moves_the_trips_fit(con):
    """The map is fitted to the trip; home is drawn only if it happens to land in it."""
    spain(con)
    plain = view(con)
    far = mapview.layout(timeline.build(con, 1), home={**INSIDE, "lat": 60.0, "lon": 30.0})
    assert far.home is None and "hm-home" not in mapview.svg(far)
    assert (far.zoom, far.origin_px) == (plain.zoom, plain.origin_px)
    assert mapview.svg(far) == mapview.svg(plain)


@pytest.mark.parametrize("loc", [None, {"precision": "none"}])
def test_nothing_is_drawn_for_unset_or_precision_none(con, loc):
    spain(con)
    v = mapview.layout(timeline.build(con, 1), home=loc)
    assert v.home is None and "hm-home" not in mapview.svg(v)


def test_the_radius_is_a_circle_only_when_it_shows(con):
    spain(con)
    big = with_home(con)
    assert big.home.r_px >= mapview.HOME_CIRCLE_MIN_PX
    big_svg = mapview.svg(big)
    # marker disc + the radius circle; the stops add theirs after
    head = big_svg.split('class="hm-home"')[1].split("</g>")[0]
    assert head.count("<circle") == 2 and "fill-opacity" in head
    small = with_home(con, radius_m=300)
    assert small.home.r_px == 0
    assert mapview.svg(small).split('class="hm-home"')[1].split("</g>")[0].count("<circle") == 1


def test_home_adds_no_network_reference(con):
    spain(con)
    body = mapview.svg(with_home(con)).replace('xmlns="http://www.w3.org/2000/svg"', "", 1)
    assert "http://" not in body and "https://" not in body


def test_home_is_drawn_on_the_pdf_map_too(con):
    from app.export import pdf as pdfw
    spain(con)

    def drawn(v):
        doc = pdfw.Pdf(pdfw.Font(pdfw.find_font()))
        page = doc.page(900, 600)
        mapview.draw_pdf(doc, page, v, 0, 0, 1.0, tiles=[])
        return "\n".join(page.ops)

    assert drawn(with_home(con)) != drawn(view(con))
    assert drawn(with_home(con, radius_m=300)) != drawn(view(con))
    assert drawn(mapview.layout(timeline.build(con, 1), home={"precision": "none"})) == drawn(view(con))


def test_the_svg_carries_what_the_zoom_script_needs(con):
    """static/mapzoom.js scales every mark about its own centre and re-trims the arrows;
    it can only do that from these attributes. Without them a zoomed marker grows with
    the ground (the failure this guards: a stop the size of a plate at 8x)."""
    import re
    spain(con)
    svg = mapview.svg(with_home(con))
    assert f'data-zoom-max="{mapview.ZOOM_MAX}"' in svg
    stops = len(view(con).stops)
    assert svg.count('class="hm-stop" data-x=') == stops
    legs = view(con).legs
    assert len(re.findall(r'class="hm-leg" data-ax=', svg)) == len(legs) > 0
    assert 'class="hm-fix" data-x=' in svg and 'class="hm-attr"' in svg
    assert 'vector-effect="non-scaling-stroke"' in svg, "the home radius keeps its outline"

