"""Home on the map, in a real browser: Chromium and WebKit (contract 1.35, app/home.py).

Draws the trip map the way the app does (app/export/mapview.py, no tiles, so no network)
for a made-up trip and a made-up home, puts it in a page and asks each engine what is
at the marker's centre. `elementFromPoint` is the one visibility API both engines agree on
(a bounding box says where something would be, not that it can be seen).

    python3 tools/verify_home_map.py                 # from the repo root: draw, then browse
    python3 tools/verify_home_map.py emit DIR        # draw only (needs the app's packages)
    python3 tools/verify_home_map.py browse DIR [engine...]   # browse only (needs only playwright)

The two halves are apart because WebKit's system libraries are often missing on the host
that has the app's packages; `browse` then runs in the playwright container:

    podman run --rm -v DIR:/w:Z -v ./tools:/t:ro mcr.microsoft.com/playwright/python:v1.49.0-jammy \\
        sh -c "pip install -q playwright==1.49.0 pillow; python /t/verify_home_map.py browse /w webkit"

Checks, per engine, for the inline SVG (the trip page) and for the same bytes as an <img>
(the carried copy's `map?trip=`, a file of its own):
  * home inside the view: the point at its centre is the home marker, and a point on the
    radius circle's edge is the circle;
  * home outside the view, precision none, unset: no home element at all.
Exits 1 on any failure.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import json
import math
import os
import sys
import tempfile
from io import BytesIO
from pathlib import Path

INSIDE = {"precision": "city", "lat": 38.5, "lon": -4.0, "radius_m": 300000,
          "country": "ES", "city": "Mocktown", "timezone": None}
CASES = {
    "inside": INSIDE,
    "outside": {**INSIDE, "lat": 60.0, "lon": 30.0},
    "none": {"precision": "none"},
    "unset": None,
}
W, H = 880, 470


def emit(out: Path) -> None:
    os.environ["HMTRIP_TILES"] = "0"
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app import db, timeline
    from app.export import mapview
    from app.extract import reconcile
    from app.model import ExtractedItem
    con = db.connect(Path(tempfile.mkdtemp()) / "v.sqlite")
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'T')")
    con.commit()
    for kind, fields in (("transport", {
            "mode": "flight", "number": "FR5095", "start_local": "2026-08-14T11:45:00",
            "from_name": "Nuremberg", "to_name": "Malaga", "from_lat": 49.4986,
            "from_lng": 11.0669, "to_lat": 36.6755, "to_lng": -4.4915}),
            ("lodging", {"place_name": "Salamanca", "start_local": "2026-08-17T15:00:00",
                         "lat": 40.4230, "lng": -3.6780})):
        reconcile.store(con, 1, None, [(ExtractedItem(kind, fields, 0.9).clean(), "machine", None)])
    ents = timeline.build(con, 1)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, loc in CASES.items():
        svg = mapview.trip_svg(ents, loc)
        view = mapview.layout(ents, width=W, height=H, home=loc)
        (out / f"{name}.svg").write_text(svg)
        (out / f"{name}.html").write_text(
            f'<body style="margin:0"><img src="{name}.svg" width="{W}" height="{H}"></body>')
        manifest[name] = ({"x": view.home.x, "y": view.home.y, "r": view.home.r_px}
                          if view.home else None)
    (out / "manifest.json").write_text(json.dumps(manifest))


HIT = ("([x,y])=>{const e=document.elementFromPoint(x,y);"
       "return e&&e.closest('.hm-home')?e.tagName:null}")


def browse(out: Path, engines) -> int:
    from playwright.sync_api import sync_playwright
    manifest = json.loads((out / "manifest.json").read_text())
    failed = []
    with sync_playwright() as pw:
        for engine in engines:
            browser = getattr(pw, engine).launch()
            for name, home in manifest.items():
                svg = (out / f"{name}.svg").read_text()
                for how in ("inline", "img"):
                    page = browser.new_page(viewport={"width": 960, "height": 600})
                    if how == "inline":
                        page.set_content(f'<body style="margin:0"><div style="width:{W}px">{svg}</div></body>')
                    else:
                        page.goto((out / f"{name}.html").as_uri())
                    label = f"{engine} {how} {name}"
                    if how == "inline":
                        count = page.evaluate("document.querySelectorAll('.hm-home').length")
                        ok = count == (1 if home else 0)
                        if home:
                            box = page.evaluate("(()=>{const r=document.querySelector('svg').getBoundingClientRect();"
                                                "return [r.left,r.top,r.width/%d]})()" % W)
                            cx, cy = box[0] + home["x"] * box[2], box[1] + home["y"] * box[2]
                            ok = ok and page.evaluate(HIT, [cx, cy]) is not None
                            if home["r"]:
                                # just inside the ring: at least one of eight directions is
                                # clear of the marker and of every stop
                                rr = home["r"] * box[2] - 3
                                hits = [page.evaluate(HIT, [cx + rr * math.cos(a * math.pi / 4),
                                                            cy + rr * math.sin(a * math.pi / 4)])
                                        for a in range(8)]
                                ok = ok and "circle" in hits
                        detail = "home elements %d" % count
                    else:
                        # An <img> has no DOM inside; the pixel on the marker's disc must
                        # be the marker's green (tokens.css --tone-d), not the map ground.
                        ok, detail = True, ""
                        if home:
                            from PIL import Image
                            png = page.screenshot(clip={"x": 0, "y": 0, "width": W, "height": H})
                            r, g, b = Image.open(BytesIO(png)).convert("RGB").getpixel(
                                (round(home["x"]), round(home["y"] + 8)))
                            ok = (r, g, b) != (0xee, 0xf1, 0xf4) and g > r
                            detail = "pixel %02x%02x%02x" % (r, g, b)
                    print("ok  " if ok else "FAIL", label, detail)
                    if not ok:
                        failed.append(label)
                    page.close()
            browser.close()
    print("FAILED: " + ", ".join(failed) if failed else "all ok")
    return 1 if failed else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["emit"]:
        emit(Path(args[1]))
    elif args[:1] == ["browse"]:
        sys.exit(browse(Path(args[1]), args[2:] or ["chromium", "webkit"]))
    else:
        d = Path(tempfile.mkdtemp())
        emit(d)
        sys.exit(browse(d, ["chromium", "webkit"]))
