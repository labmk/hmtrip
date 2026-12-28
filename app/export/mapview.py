"""The map: one layout, three renderers, and a real basemap.

The old map was an SVG of dots. It had no direction, no dates, labels stacked on
top of each other in a city where four things happen, and no basemap at all — so
"Madrid" was a dot 200 pixels from another dot, and you could not tell which way
the trip ran.

What changed:

* **Stops are numbered and arrowed.** A trip is a sequence; an undirected line
  between two points is not a trip, it is a pair of points.
* **Co-located points collapse.** Four records at one address are one marker
  carrying four labels, because pushing overlapping labels apart is a losing
  game once the points are genuinely the same place.
* **Tiles are fetched server-side and embedded.** This is the part that reverses
  an earlier decision, and deliberately: the objection was that tiles for a
  region are tens of megabytes, which is true of a *routable offline map at
  every zoom* and false of one overview at one zoom. A dozen tiles is a few
  hundred kilobytes, so the kit and the bot's picture carry a real basemap and
  still fit in a messenger.
* **The server fetches them, not the reader.** Nobody's browser talks to
  openstreetmap.org, the tiles are cached on disk, and the embedded copy works
  in aeroplane mode — which is the state the kit exists for.

One `layout()` produces geometry; the SVG and PDF renderers only draw it, so the
web page, the printable kit and the bot's picture cannot disagree about where
anything is.

**The web map zooms and pans** (static/mapzoom.js, hmtrip 2.36.0) by rewriting
the SVG's `viewBox`; the PDF and the bot's picture stay still. The carried copy's
basemap is the ONE fitted zoom of the tiles embedded above, so zooming in enlarges
those pixels: it has no network to ask for finer ones. The trip page's map is `live`:
it embeds no tiles, says where it lies in the tile grid, and the script asks this
app's `tile` route for the ground in view. Everything the layout drew as a mark (stops, labels, arrows,
home, attribution) therefore carries its own centre in `data-*` attributes, and the
script scales it by the inverse of the zoom about that centre, so a marker keeps its
size on screen while the ground under it grows.
"""
from __future__ import annotations

import base64
import math
import os
import urllib.request
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from .. import home as homeloc, outside
from ..model import LODGING, TRANSPORT
from ..timeline import Entry

TILE = 256
MAX_ZOOM = 16
# The finest tiles there are: MAX_ZOOM enlarged by ZOOM_MAX, and where the tile server ends.
TILE_ZOOM_MAX = 19
# Kept small on purpose: this is an overview, not an atlas. 4x4 tiles at 256px
# is a 1024px image, which is enough to recognise a coastline and cheap enough
# to embed in something you send over a messenger.
MAX_TILES = 20

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
# OSM's tile policy requires a real identifying User-Agent and forbids bulk
# downloading. A trip's overview is a dozen tiles, cached on disk afterwards, so
# a rebuild of the same package fetches nothing.
USER_AGENT = "hmtrip/1.0 (self-hosted family travel tool)"
ATTRIBUTION = "© OpenStreetMap contributors"
# Deepest the script (static/mapzoom.js) zooms in, as a multiple of the fitted view.
ZOOM_MAX = 8

CACHE = Path(os.environ.get("HMTRIP_TILE_CACHE", "/data/tiles"))

COLOURS = {
    TRANSPORT: "#1a5fb4",
    LODGING: "#a6570f",
    "activity": "#6b3fa0",
    "wish": "#5a6270",
}


# The household's home (app/home.py, contract 1.35) is the one place on the map that
# is not part of a trip, so it takes the one tone no stop uses: --tone-d of
# app/static/tokens.css (documents, records). The map is drawn as a file of its own
# and into a PDF, where a CSS variable does not resolve, hence the value and not var().
HOME_COLOUR = "#337a5b"
# The marker is 11px across its half; a circle that does not reach past it is the
# marker's own shadow and says nothing more, so the radius is drawn only from here.
HOME_CIRCLE_MIN_PX = 14.0
HOME_R = 11.0
HOME_LABEL = "Home"
# The house inside the disc, in the marker's own units (centre 0,0).
HOME_GLYPH = [(-6.5, -0.5), (0, -6.5), (6.5, -0.5), (4.5, -0.5), (4.5, 5.5),
              (-4.5, 5.5), (-4.5, -0.5)]


@dataclass
class Home:
    """Where the household lives, placed on this view. `r_px` is the radius the true
    place may be from the point, at this zoom; 0 when it is too small to draw."""
    x: float
    y: float
    r_px: float = 0.0


@dataclass
class Stop:
    """One place on the map, with everything that happens there."""
    lat: float
    lng: float
    x: float = 0.0
    y: float = 0.0
    order: int = 0
    labels: list[str] = field(default_factory=list)
    kind: str = TRANSPORT
    # Where the caption sits relative to the marker, decided once in layout so
    # every renderer puts it in the same place.
    dx: float = 15.0
    dy: float = 4.0
    anchor: str = "start"

    @property
    def label(self) -> str:
        """The first thing that happens here, and a count of the rest.

        Joining two labels and cutting at 42 characters produced "14 Aug
        Málaga-Costa del Sol Airport · 14 A" — a caption whose second half is
        a fragment. One name plus "+2" says the same thing and fits.
        """
        first = self.labels[0] if self.labels else ""
        extra = len(self.labels) - 1
        return f"{first[:38]} +{extra}" if extra > 0 else first[:42]


@dataclass
class Leg:
    a: Stop
    b: Stop
    kind: str = TRANSPORT


@dataclass
class View:
    width: int
    height: int
    stops: list[Stop]
    legs: list[Leg]
    zoom: int = 0
    origin_px: tuple[float, float] = (0.0, 0.0)
    tiles: list[tuple[int, int, int, float, float]] = field(default_factory=list)
    # Only when it falls inside this view: the map is fitted to the trip and never
    # stretched to reach home.
    home: Home | None = None

    @property
    def empty(self) -> bool:
        return len(self.stops) < 1


# --- projection -----------------------------------------------------------


# Moved here when the KML export was dropped (2026-08-15): this is map
# geometry, and it only ever lived in the KML module because that was the
# first thing to need it.
def points(e: Entry) -> list[tuple[str, float, float]]:
    """Every located point an entry contributes.

    A journey contributes two — its ends. Emitting only the departure would put
    the arrival city nowhere on the map, which is precisely the information you
    want when you land somewhere you have never been.
    """
    def v(name):
        return e.fields.get(name, {}).get("value")
    out = []
    if e.kind == TRANSPORT:
        if v("from_lat") is not None and v("from_lng") is not None:
            out.append((f"{v('from_name') or 'Departure'} (departure)",
                        v("from_lat"), v("from_lng")))
        if v("to_lat") is not None and v("to_lng") is not None:
            out.append((f"{v('to_name') or 'Arrival'} (arrival)",
                        v("to_lat"), v("to_lng")))
    elif v("lat") is not None and v("lng") is not None:
        out.append((v("place_name") or e.title, v("lat"), v("lng")))
    return out

def _project(lat: float, lng: float, zoom: int) -> tuple[float, float]:
    """Web Mercator, in pixels at this zoom — the same maths the tiles use."""
    n = TILE * (2 ** zoom)
    x = (lng + 180.0) / 360.0 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


# Markers closer than this on screen are one marker. **In pixels, not degrees**
# — that is the whole fix. Málaga's airport, its station and the apartment
# between them are 5 km apart, so a degree-based threshold kept them as three
# stops; on a map zoomed out far enough to also show Nuremberg they landed
# within two pixels of each other and the labels sat in a pile.
MERGE_PX = 34


def _place_home(location: dict | None, zoom: int, origin: tuple[float, float],
                width: int, height: int) -> Home | None:
    """Home on this view, None when unset, precision none, or outside the box."""
    pt = homeloc.point(location)
    if pt is None:
        return None
    lat, lon, radius_m = pt
    px, py = _project(lat, lon, zoom)
    x, y = px - origin[0], py - origin[1]
    if not (0 <= x <= width and 0 <= y <= height):
        return None
    # Metres per pixel of a 256px-tile Web Mercator map at this latitude and zoom.
    mpp = 40075016.686 * math.cos(math.radians(lat)) / (TILE * 2 ** zoom)
    r_px = radius_m / mpp if mpp > 0 else 0.0
    return Home(x, y, r_px if r_px >= HOME_CIRCLE_MIN_PX else 0.0)


def layout(entries: list[Entry], width: int = 900, height: int = 560,
           home: dict | None = None, foot: int = 0) -> View:
    """Geometry only: where each stop sits, in trip order, and what links them.
    `foot`: this much at the bottom is covered by controls, so the stops are fitted above it.
    `home` is the stored Location (app/home.py), drawn if it lies inside the view."""
    raw: list[tuple[str, float, float, str]] = []
    for e in entries:
        for label, lat, lng in points(e):
            when = e.start.strftime("%d %b") if e.start else ""
            name = str(label).split(" (")[0]
            raw.append((f"{when} {name}".strip() if when else name,
                        float(lat), float(lng), e.kind))
    if not raw:
        return View(width, height, [], [])

    # Zoom, cluster, repeat. Merging markers shrinks the extent, which allows a
    # closer zoom, which can separate markers that had merged — two rounds
    # settle it and a third would only oscillate.
    zoom, origin = _fit_zoom([(p[1], p[2]) for p in raw], width, height - foot)
    for _ in range(2):
        stops, owner = _cluster(raw, zoom, origin)
        new_zoom, new_origin = _fit_zoom([(s.lat, s.lng) for s in stops],
                                         width, height - foot)
        if new_zoom == zoom:
            break
        zoom, origin = new_zoom, new_origin
    stops, owner = _cluster(raw, zoom, origin)

    for i, s in enumerate(stops, start=1):
        s.order = i
        px, py = _project(s.lat, s.lng, zoom)
        s.x, s.y = px - origin[0], py - origin[1]

    legs: list[Leg] = []
    index = 0
    for e in entries:
        pts = points(e)
        if len(pts) == 2 and e.kind == TRANSPORT:
            a, b = owner[index], owner[index + 1]
            if a is not b:
                legs.append(Leg(a, b, e.kind))
        index += len(pts)
    # Consecutive stops with no journey between them are still a sequence: a
    # walk from the station to the hotel is a real move, and the line is what
    # makes the map read in order rather than as scattered pins.
    for a, b in zip(stops, stops[1:]):
        if not any((l.a is a and l.b is b) or (l.a is b and l.b is a) for l in legs):
            legs.append(Leg(a, b, "implied"))

    view = View(width, height, stops, legs, zoom=zoom, origin_px=origin,
                home=_place_home(home, zoom, origin, width, height))
    _place_labels(view)
    _plan_tiles(view)
    return view


# Rough text metrics. Exact ones would need the font, and the point of this is
# only to stop two captions occupying the same rectangle.
_CHAR_W = 6.4
_LINE_H = 15.0


def _place_labels(view: View) -> None:
    """Nudge captions until they stop sitting on top of each other.

    Markers merge when they are in the same place; captions still collide when
    two *different* places are close, which is what put "17 Aug Atocha" across
    "21 Aug Sorolla" on the first render. Each caption tries its natural spot to
    the right of the marker, then steps above and below it, and flips to the
    left near the right-hand edge rather than running off the map.
    """
    # The markers themselves are obstacles, not just the other captions: the
    # first version routed "17 Aug Atocha" straight across the pin for Valencia.
    taken: list[tuple[float, float, float, float]] = [
        (s.x - 13, s.y - 13, s.x + 13, s.y + 13) for s in view.stops]

    def overlaps(box) -> bool:
        x0, y0, x1, y1 = box
        return any(not (x1 < b[0] or b[2] < x0 or y1 < b[1] or b[3] < y0)
                   for b in taken)

    for s in sorted(view.stops, key=lambda s: s.order):
        w = min(len(s.label), 42) * _CHAR_W
        flip = s.x + 15 + w > view.width - 8
        for dy in (4, -14, 22, -30, 38, -46, 54):
            dx = -15 if flip else 15
            x0 = s.x + dx - (w if flip else 0)
            box = (x0, s.y + dy - _LINE_H, x0 + w, s.y + dy)
            if not overlaps(box):
                s.dx, s.dy = dx, dy
                s.anchor = "end" if flip else "start"
                taken.append(box)
                break
        else:
            s.dx, s.dy = (-15 if flip else 15), 4
            s.anchor = "end" if flip else "start"


def _cluster(raw, zoom: int, origin: tuple[float, float]):
    """Fold points that would land on top of each other into one marker."""
    stops: list[Stop] = []
    owner: list[Stop] = []
    for label, lat, lng, kind in raw:
        px, py = _project(lat, lng, zoom)
        x, y = px - origin[0], py - origin[1]
        for s in stops:
            if math.hypot(s.x - x, s.y - y) <= MERGE_PX:
                if label not in s.labels:
                    s.labels.append(label)
                if kind == LODGING:
                    s.kind = kind          # a bed outranks passing through
                owner.append(s)
                break
        else:
            s = Stop(lat=lat, lng=lng, x=x, y=y, labels=[label], kind=kind)
            stops.append(s)
            owner.append(s)
    return stops, owner


def _fit_zoom(points, width: int, height: int) -> tuple[int, tuple[float, float]]:
    """Closest zoom at which every point fits, with room for labels."""
    pad = 80
    for zoom in range(MAX_ZOOM, -1, -1):
        pts = [_project(lat, lng, zoom) for lat, lng in points]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if (max(xs) - min(xs) <= width - 2 * pad
                and max(ys) - min(ys) <= height - 2 * pad):
            return zoom, ((max(xs) + min(xs)) / 2 - width / 2,
                          (max(ys) + min(ys)) / 2 - height / 2)
    return 0, (0.0, 0.0)


def _plan_tiles(view: View) -> None:
    ox, oy = view.origin_px
    x0, y0 = int(ox // TILE), int(oy // TILE)
    x1, y1 = int((ox + view.width) // TILE), int((oy + view.height) // TILE)
    span = 2 ** view.zoom
    tiles = []
    for tx in range(x0, x1 + 1):
        for ty in range(y0, y1 + 1):
            if not (0 <= ty < span):
                continue
            tiles.append((view.zoom, tx % span, ty,
                          tx * TILE - ox, ty * TILE - oy))
    view.tiles = tiles if len(tiles) <= MAX_TILES else []


# --- tiles ----------------------------------------------------------------

def tiles_on() -> bool:
    return os.environ.get("HMTRIP_TILES", "1") != "0"


def fetch_tile(z: int, x: int, y: int, timeout: float = 6.0) -> bytes | None:
    """One basemap tile, from disk if we have it.

    Network failure is not an error here: a map with no basemap is still a map,
    and a package build must never hang on someone else's CDN.
    """
    path = CACHE / str(z) / str(x) / f"{y}.png"
    outside.read(path)
    if path.exists():
        try:
            return path.read_bytes()
        except OSError:
            pass
    if not tiles_on():
        return None
    req = urllib.request.Request(TILE_URL.format(z=z, x=x, y=y),
                                 headers={"User-Agent": USER_AGENT})
    outside.again()
    data = None
    # One retry: a single dropped tile leaves a white square in the middle of
    # the map, which looks like a bug in the map rather than a blip on the wire.
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            break
        except Exception:
            if attempt:
                return None
    if not data.startswith(b"\x89PNG"):
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        outside.read(path)
    except OSError:
        pass                      # cache is an optimisation, not a requirement
    return data


@lru_cache(maxsize=64)
def _tile_image(data: bytes):
    """A tile as a PDF embeds it. Kept, because decoding one takes 100 ms and the kit's key
    draws the same dozen each time it is asked."""
    from . import pdf as pdfw
    return pdfw.png(data, "Tile")


def tile_images(view: View) -> list[tuple[bytes, float, float]]:
    out = []
    for z, x, y, px, py in view.tiles:
        data = fetch_tile(z, x, y)
        if data:
            out.append((data, px, py))
    return out


def _trim(ax: float, ay: float, bx: float, by: float, pad: float):
    """Shorten a segment at both ends so the markers do not swallow it."""
    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    if length <= pad * 2.2:
        return ax, ay, bx, by
    return ax + ux * pad, ay + uy * pad, bx - ux * pad, by - uy * pad


# --- SVG ------------------------------------------------------------------

def svg(view: View, *, basemap: bool = True, dark_text: str = "#111", foot: int = 0,
        live: bool = False) -> str:
    """Self-contained SVG: tiles inline as data URIs, so it works offline. `live`: no tiles, but
    the place in the tile grid, for the script to fill the ground as it moves."""
    if view.empty:
        return ""
    from html import escape
    # The namespace makes the same text a file of its own: the carried copy
    # draws the map from `map?trip=` as an <img>, which needs it (hmtrip#137).
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {view.width} {view.height}" '
             f'class="hm-map" role="img" aria-label="Trip map" data-zoom-max="{ZOOM_MAX}"'
             + (f' data-z="{view.zoom}" data-ox="{view.origin_px[0]:.1f}" data-oy="{view.origin_px[1]:.1f}"'
                if live else "") + ">"]
    if live:
        # As far as the script lets the view move: one picture past each edge.
        parts.append(f'<rect x="{-view.width}" y="{-view.height}" width="{3 * view.width}" '
                     f'height="{3 * view.height}" fill="#eef1f4"/>')
    else:
        parts.append(f'<rect width="{view.width}" height="{view.height}" fill="#eef1f4"/>')
    if basemap and not live:
        for data, px, py in tile_images(view):
            b64 = base64.b64encode(data).decode("ascii")
            parts.append(f'<image x="{px:.1f}" y="{py:.1f}" width="{TILE}" '
                         f'height="{TILE}" href="data:image/png;base64,{b64}"/>')
    # An arrowhead per leg, drawn as a marker so it inherits the line colour.
    parts.append('<defs><marker id="hm-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
                 'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
                 '<path d="M0 0 L10 5 L0 10 z" fill="#1a5fb4"/></marker></defs>')
    if view.home:
        h = view.home
        # Under the trip's own marks: a stop on top of home hides it, not the reverse.
        glyph = " ".join(f"{h.x + gx:.1f},{h.y + gy:.1f}" for gx, gy in HOME_GLYPH)
        parts.append(f'<g class="hm-home" role="img" aria-label="{HOME_LABEL}">'
                     f'<title>{HOME_LABEL}</title>')
        if h.r_px:
            # The radius is ground (it grows with the zoom); only its outline keeps its width.
            parts.append(f'<circle cx="{h.x:.1f}" cy="{h.y:.1f}" r="{h.r_px:.1f}" '
                         f'fill="{HOME_COLOUR}" fill-opacity="0.16" stroke="{HOME_COLOUR}" '
                         f'stroke-opacity="0.65" stroke-width="1.5" '
                         f'vector-effect="non-scaling-stroke"/>')
        parts.append(f'<g class="hm-fix" data-x="{h.x:.1f}" data-y="{h.y:.1f}">'
                     f'<circle cx="{h.x:.1f}" cy="{h.y:.1f}" r="{HOME_R}" fill="{HOME_COLOUR}" '
                     f'stroke="#fff" stroke-width="2.5"/>'
                     f'<polygon points="{glyph}" fill="#fff"/></g></g>')
    for leg in view.legs:
        dash = ' stroke-dasharray="4 4"' if leg.kind == "implied" else ""
        # Stop short of the marker at each end. Drawn centre to centre, the
        # arrowhead lands underneath an 11px disc and the map loses the one
        # thing that made it a journey rather than a scatter of pins.
        ax, ay, bx, by = _trim(leg.a.x, leg.a.y, leg.b.x, leg.b.y, 13.5)
        parts.append(
            f'<line class="hm-leg" data-ax="{leg.a.x:.1f}" data-ay="{leg.a.y:.1f}" '
            f'data-bx="{leg.b.x:.1f}" data-by="{leg.b.y:.1f}" x1="{ax:.1f}" y1="{ay:.1f}" '
            f'x2="{bx:.1f}" y2="{by:.1f}" stroke="#1a5fb4" stroke-width="2.5"{dash} '
            f'marker-end="url(#hm-arrow)" opacity="0.85"/>')
    for s in view.stops:
        colour = COLOURS.get(s.kind, "#5a6270")
        parts.append(f'<g class="hm-stop" data-x="{s.x:.1f}" data-y="{s.y:.1f}">')
        parts.append(f'<circle cx="{s.x:.1f}" cy="{s.y:.1f}" r="11" fill="{colour}" '
                     f'stroke="#fff" stroke-width="2.5"/>')
        parts.append(f'<text x="{s.x:.1f}" y="{s.y + 4:.1f}" font-size="11.5" '
                     f'font-weight="700" fill="#fff" text-anchor="middle">{s.order}</text>')
        label = escape(s.label[:42])
        # A halo behind the text: labels sit over map detail, and white-on-map
        # or black-on-map alone is unreadable half the time.
        for stroke in (f'stroke="#fff" stroke-width="3.5" stroke-linejoin="round"',
                       f'fill="{dark_text}"'):
            parts.append(f'<text x="{s.x + s.dx:.1f}" y="{s.y + s.dy:.1f}" '
                         f'font-size="12.5" text-anchor="{s.anchor}" '
                         f'{stroke} paint-order="stroke">{label}</text>')
        parts.append("</g>")
    parts.append(f'<text class="hm-attr" x="6" y="{view.height - 6 - foot}" font-size="10" fill="#333" '
                 f'opacity="0.8">{ATTRIBUTION}</text>')
    parts.append("</svg>")
    return "".join(parts)


def trip_svg(entries, home: dict | None = None, *, width: int = 880, height: int = 470, foot: int = 0,
             live: bool = False) -> str:
    """The trip page's map, "" when nothing on it has a place. One function for
    the page, the `map` route and the carried copy, so the bytes a walk hashes are
    the bytes the route answers - which is why every caller reads `home` the same way
    (`home.load(con)`)."""
    return svg(layout(entries, width=width, height=height, home=home, foot=foot), foot=foot, live=live)


# --- PDF ------------------------------------------------------------------

def png_bytes(entries, width: int = 900, height: int = 560,
              home: dict | None = None) -> bytes | None:
    """The map as a PNG, for anywhere that cannot take an SVG — Telegram above
    all, which will not preview one.

    Rendered by drawing a one-page PDF and handing it to poppler, rather than by
    writing a rasteriser. Text is the reason: `pdftoppm` already knows how to
    fill glyph outlines from the embedded font, and doing that here would be a
    font engine written to put four station names on a picture.
    """
    import subprocess
    import tempfile
    from . import pdf as pdfw
    view = layout(entries, width=width, height=height, home=home)
    if view.empty:
        return None
    try:
        doc = pdfw.Pdf(pdfw.Font(pdfw.find_font()))
    except FileNotFoundError:
        return None
    page = doc.page(width, height)
    draw_pdf(doc, page, view, 0, 0, 1.0)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "map.pdf"
        src.write_bytes(doc.to_bytes())
        try:
            subprocess.run(["pdftoppm", "-png", "-r", "110", "-singlefile",
                            str(src), str(Path(tmp) / "out")],
                           capture_output=True, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError):
            return None
        out = Path(tmp) / "out.png"
        return out.read_bytes() if out.exists() else None


def _circle_path(cx: float, cy: float, r: float) -> str:
    """A circle as four Beziers, in PDF page units (y up)."""
    k = 0.5523 * r
    return (f"{cx - r:.2f} {cy:.2f} m "
            f"{cx - r:.2f} {cy + k:.2f} {cx - k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx + k:.2f} {cy + r:.2f} {cx + r:.2f} {cy + k:.2f} {cx + r:.2f} {cy:.2f} c "
            f"{cx + r:.2f} {cy - k:.2f} {cx + k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx - k:.2f} {cy - r:.2f} {cx - r:.2f} {cy - k:.2f} {cx - r:.2f} {cy:.2f} c")


def _draw_home_pdf(page, view: View, ox: float, oy: float, scale: float) -> None:
    """Home on the PDF map. The pdf writer has no transparency, so the radius is a
    ring (clipped to the map's box) where the SVG has a tinted disc."""
    h = view.home
    r, g, b = (int(HOME_COLOUR[i:i + 2], 16) / 255 for i in (1, 3, 5))
    x, y = ox + h.x * scale, page.height - (oy + h.y * scale)
    if h.r_px:
        page.ops.append(f"q {ox:.2f} {page.height - oy - view.height * scale:.2f} "
                        f"{view.width * scale:.2f} {view.height * scale:.2f} re W n "
                        f"{r:.3f} {g:.3f} {b:.3f} RG 1 w {_circle_path(x, y, h.r_px * scale)} S Q")
    rr = HOME_R * scale * 0.65
    page.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg 1 1 1 RG 1.2 w {_circle_path(x, y, rr)} B")
    k = rr / HOME_R
    pts = [(x + gx * k, y - gy * k) for gx, gy in HOME_GLYPH]
    path = " ".join(f"{px:.2f} {py:.2f} {'m' if i == 0 else 'l'}" for i, (px, py) in enumerate(pts))
    page.ops.append(f"1 1 1 rg {path} f")


def draw_pdf(doc, page, view: View, ox: float, oy: float, scale: float,
             tiles: list | None = None) -> None:
    """Draw the same layout onto a PDF page, tiles included: `tiles` is a
    `tile_images` reading taken once by a caller that draws the map more than once."""
    from . import pdf as pdfw
    if view.empty:
        return
    # Clip to the map's box. The tile grid always overhangs the view — that is
    # how tiles work — and SVG clips it for free via the viewBox while PDF
    # happily paints Morocco across the margin and into the itinerary.
    page.ops.append(f"q {ox:.2f} {page.height - oy - view.height * scale:.2f} "
                    f"{view.width * scale:.2f} {view.height * scale:.2f} re W n")
    for i, (data, px, py) in enumerate(tile_images(view) if tiles is None else tiles):
        img = _tile_image(data)
        if img is None:
            continue
        img = replace(img, name=f"Tile{i}")
        doc.place(page, img, ox + px * scale, oy + py * scale,
                  TILE * scale, TILE * scale)
    page.ops.append("Q")
    if view.home:
        _draw_home_pdf(page, view, ox, oy, scale)
    for leg in view.legs:
        ax, ay, bx, by = _trim(leg.a.x, leg.a.y, leg.b.x, leg.b.y, 13.5)
        page.ops.append(
            f"0.10 0.37 0.71 RG 1.6 w {ox + ax * scale:.2f} "
            f"{page.height - (oy + ay * scale):.2f} m "
            f"{ox + bx * scale:.2f} "
            f"{page.height - (oy + by * scale):.2f} l S")
    for s in view.stops:
        x, y = ox + s.x * scale, oy + s.y * scale
        r = 7 * scale
        page.ops.append(
            f"0.10 0.37 0.71 rg {x - r:.2f} {page.height - y:.2f} m "
            f"{x - r:.2f} {page.height - y + r * 1.1:.2f} "
            f"{x + r:.2f} {page.height - y + r * 1.1:.2f} "
            f"{x + r:.2f} {page.height - y:.2f} c "
            f"{x + r:.2f} {page.height - y - r * 1.1:.2f} "
            f"{x - r:.2f} {page.height - y - r * 1.1:.2f} "
            f"{x - r:.2f} {page.height - y:.2f} c f")
        doc.text(page, x - 2.5, y + 3, str(s.order), 8, grey=1.0)
        # The caption keeps the offset layout chose, so the PDF and the SVG do
        # not disagree about which pin a name belongs to.
        label = s.label[:42]
        lx = x + s.dx * scale
        tw = doc.font.measure(label, 8.5)
        if s.anchor == "end":
            lx -= tw
        # A white plate under the caption. The SVG uses a stroke halo, which PDF
        # can only do by stroking the glyphs — and a caption over map detail is
        # unreadable without something behind it.
        ly = y + s.dy * scale
        page.ops.append(f"1 1 1 rg {lx - 1.5:.2f} {page.height - ly - 2:.2f} "
                        f"{tw + 3:.2f} 10 re f")
        doc.text(page, lx, ly, label, 8.5, grey=0.15)
    doc.text(page, ox + 2, oy + view.height * scale - 3, ATTRIBUTION, 7, grey=0.45)
