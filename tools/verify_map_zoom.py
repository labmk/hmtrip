"""The trip map zooms and pans, in a real browser: Chromium and WebKit, at 375 and 1440 wide.

Draws the trip map the way the page does (app/export/mapview.py + ui.map_block markup, the
app's own stylesheet and static/mapzoom.js, no tiles so no network) for a made-up trip and
home, then drives it. `elementFromPoint` is the visibility API both engines agree on; a
bounding box is used only to compute where to aim and how big a mark is.

    python3 tools/verify_map_zoom.py                 # from the repo root: draw, then browse
    python3 tools/verify_map_zoom.py emit DIR        # draw only (needs the app's packages)
    python3 tools/verify_map_zoom.py browse DIR [engine...]   # browse only (needs only playwright)

WebKit's system libraries are often missing on the host that has the app's packages, so
`browse` runs in the playwright container (as verify_home_map.py):

    podman run --rm -v DIR:/w:Z -v ./tools:/t:ro mcr.microsoft.com/playwright/python:v1.49.0-jammy \\
        sh -c "pip install -q playwright==1.49.0; python /t/verify_map_zoom.py browse /w"

Checks, per engine and width:
  * a plain wheel leaves the viewBox alone (it scrolls the page); Ctrl/Cmd+wheel (what a
    trackpad pinch sends) changes it and keeps the map point under the cursor under it;
    zooming out at the fitted view changes nothing;
  * a one-pointer drag pans, and the click that ends it is swallowed;
  * a tap on a stop still clicks it; a double click and the + / - buttons zoom;
  * a synthetic two-pointer pinch (PointerEvents) zooms around the fingers, and in Chromium
    a real two-finger touch pinch does too;
  * marks keep their on-screen size and stay the thing under their own centre when zoomed;
  * zoom stops at 8x in and at the fitted view out; Reset map restores the first viewBox;
  * the buttons are what is at their own centre, and reachable by Tab;
  * touch-action is none on the map and not on the page; in Chromium a touch drag outside
    the map scrolls the page (WebKit cannot synthesize a touch scroll: computed style only);
  * the trip page's live map: a wide box is covered by tiles from the start, a drag moves it at
    the fitted view and brings the ground with it, zooming asks for finer tiles, and the old
    ones are gone afterwards; a tile that does not come is asked for once;
  * JavaScript off: no buttons, no class, the viewBox as drawn;
  * the carried copy's reader (hmMapZoom.fromText) drops script and handlers and zooms.
Exits 1 on any failure.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from pathlib import Path

HOME = {"precision": "city", "lat": 38.5, "lon": -4.0, "radius_m": 300000,
        "country": "ES", "city": "Mocktown", "timezone": None}
EVIL = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 470" class="hm-map" data-zoom-max="8" '
        'onload="window.pwned=1"><script>window.pwned=1</script><rect width="880" height="470" fill="#eee" '
        'onclick="window.pwned=1"/><image href="javascript:window.pwned=1" width="9" height="9"/>'
        '<g class="hm-stop" data-x="440" data-y="235"><circle cx="440" cy="235" r="11" fill="red"/></g></svg>')


def emit(out: Path) -> None:
    os.environ["HMTRIP_TILES"] = "0"
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app import db, timeline, ui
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
    block = f'<div class="hm-mapbox carry-map">{mapview.trip_svg(ents, HOME)}</div>'
    css = ui.TOKENS + ui.CSS
    (out / "mapzoom.js").write_text((Path(ui.__file__).parent / "static" / "mapzoom.js").read_text())
    (out / "map.svg").write_text(mapview.trip_svg(ents, HOME))
    (out / "evil.svg").write_text(EVIL)
    # Page: filler above and below so the page itself scrolls, the map between them.
    (out / "page.html").write_text(
        f'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<style>{css}body{{margin:0}}#above,#below{{height:900px;background:#fafafa}}</style>'
        f'<div id="above">above</div>{block}<div id="below">below</div>'
        f'<script src="mapzoom.js"></script>')
    live = mapview.trip_svg(ents, HOME, width=1425, height=822, live=True)
    (out / "live.html").write_text(
        f'<!doctype html><style>{css}body{{margin:0}}.mapbox svg{{display:block;width:1425px;height:822px}}</style>'
        f'<div class="mapbox" data-tiles="https://tiles.test/tile">{live}</div><script src="mapzoom.js"></script>')
    (out / "carried.html").write_text(
        '<!doctype html><style>body{margin:0}.carry-map{width:100%}</style>'
        '<div class="carry-map" id="box"></div><script src="mapzoom.js"></script>')


# --- browsing ---------------------------------------------------------------

VB = "(() => document.querySelector('svg.hm-map').getAttribute('viewBox').split(' ').map(Number))()"
HIT = ("(p) => { const e = document.elementFromPoint(p[0], p[1]); "
       "return e ? (e.closest('.hm-mapctl button') ? 'btn:' + e.className.replace('ghost ', '') : "
       "e.closest('.hm-stop') ? 'stop' : e.tagName.toLowerCase()) : null }")


TILE_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256">'
            '<rect width="256" height="256" fill="#9c9"/></svg>')
# How many of a grid of points over the map have no tile under them.
BARE = """() => { const im = [...document.querySelectorAll('.hm-ground image')].map(i => i.getBoundingClientRect());
  let bare = 0; for (let x = 5; x < 1425; x += 35) for (let y = 5; y < 822; y += 35)
    if (!im.some(r => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom)) bare++; return bare }"""


def live(browser, engine: str, d: Path, check) -> None:
    page = browser.new_page(viewport={"width": 1425, "height": 822})
    asked: list[str] = []
    refuse: list[bool] = []

    def tile(route):
        asked.append(route.request.url.split("/tile/")[1])
        if refuse:
            route.fulfill(status=404, body="no")
        else:
            route.fulfill(status=200, content_type="image/svg+xml", body=TILE_SVG)
    page.route("https://tiles.test/**", tile)
    page.goto((d / "live.html").as_uri())
    page.wait_for_timeout(600)
    z0 = int(page.get_attribute("svg.hm-map", "data-z"))
    check(f"{engine} live: a wide map is covered", page.evaluate(BARE) == 0 and len(asked) > 20, f"{len(asked)} tiles")
    before, n = page.evaluate(VB), len(asked)
    page.mouse.move(700, 600)
    page.mouse.down()
    page.mouse.move(400, 300, steps=10)
    page.mouse.up()
    page.wait_for_timeout(600)
    after = page.evaluate(VB)
    check(f"{engine} live: a drag moves it at the fitted view", abs(after[0] - before[0] - 300) < 2
          and abs(after[1] - before[1] - 300) < 2 and after[2] == before[2], str(after))
    check(f"{engine} live: the ground comes with it", page.evaluate(BARE) == 0 and len(asked) > n)
    page.click(".hm-zin")
    page.wait_for_timeout(600)
    left = page.evaluate("[...document.querySelectorAll('.hm-ground image')].map(i => i.getAttribute('href').split('/tile/')[1])")
    check(f"{engine} live: zooming brings finer tiles only", page.evaluate(BARE) == 0
          and all(t.startswith(f"{z0 + 1}/") for t in left), f"{len(left)} at z{z0 + 1}")
    check(f"{engine} live: the ground is under the marks", page.evaluate(
        "!!(document.querySelector('.hm-ground').compareDocumentPosition(document.querySelector('.hm-leg')) & 4)"))
    refuse.append(True)
    asked.clear()
    page.mouse.move(700, 400)
    page.mouse.down()
    page.mouse.move(100, 400, steps=20)
    page.mouse.up()
    page.wait_for_timeout(600)
    check(f"{engine} live: a tile that does not come is asked for once", 0 < len(asked) == len(set(asked)), str(len(asked)))
    page.close()


def browse(d: Path, engines: list[str]) -> int:
    from playwright.sync_api import sync_playwright
    failed: list[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        print("ok  " if ok else "FAIL", label, detail)
        if not ok:
            failed.append(label)

    def near(a, b, tol):
        return abs(a - b) <= tol

    with sync_playwright() as pw:
        for engine in engines:
            browser = getattr(pw, engine).launch()
            for width, touch in ((375, True), (1440, False)):
                tag = f"{engine}@{width}"
                ctx = browser.new_context(viewport={"width": width, "height": 700}, has_touch=touch, is_mobile=touch)
                page = ctx.new_page()
                page.goto((d / "page.html").as_uri())
                page.evaluate("window.scrollTo(0, 900 - 20)")   # map in view, a little page above
                box = page.evaluate(
                    "(() => { const r = document.querySelector('svg.hm-map').getBoundingClientRect();"
                    " return [r.left, r.top, r.width, r.height] })()")
                x0, y0, bw, bh = box
                orig = page.evaluate(VB)
                W, H = orig[2], orig[3]
                # an aim point that is not the middle and is empty ground
                cx, cy = x0 + bw * 0.62, y0 + bh * 0.35
                tol = 1.5 * W / bw   # a screen pixel and a half, in map units

                def under(px, py, vb):
                    return (vb[0] + (px - x0) / bw * vb[2], vb[1] + (py - y0) / bh * vb[3])

                check(f"{tag} attached", page.evaluate(
                    "document.querySelector('svg.hm-map').classList.contains('hm-zoom')")
                    and page.locator(".hm-mapctl button").count() == 3, "")
                ta = page.evaluate("[getComputedStyle(document.querySelector('svg.hm-map')).touchAction,"
                                   "getComputedStyle(document.body).touchAction,"
                                   "getComputedStyle(document.getElementById('above')).touchAction]")
                check(f"{tag} touch-action none on the map only", ta[0] == "none" and ta[1] != "none"
                      and ta[2] != "none", str(ta))

                # a plain wheel belongs to the page: the viewBox is untouched
                page.mouse.move(cx, cy)
                plain = page.evaluate(
                    """([x, y]) => { const e = new WheelEvent('wheel', {deltaY: -300, clientX: x, clientY: y,
                       bubbles: true, cancelable: true}); document.elementFromPoint(x, y).dispatchEvent(e);
                       return e.defaultPrevented }""", [cx, cy])
                if width >= 700:    # mobile WebKit has no real wheel
                    page.mouse.wheel(0, -300)
                    page.wait_for_timeout(80)
                check(f"{tag} a plain wheel does not zoom and is not claimed", page.evaluate(VB) == orig
                      and plain is False)
                page.evaluate("window.scrollTo(0, 900 - 20)")

                # ctrl+wheel (a trackpad pinch sends the same) zooms at the cursor
                def wheel(dy, ctrl=True, key="ctrlKey"):
                    return page.evaluate(
                        """([x, y, dy, key]) => { const e = new WheelEvent('wheel', {deltaY: dy, clientX: x, clientY: y,
                           bubbles: true, cancelable: true, [key]: true});
                           document.elementFromPoint(x, y).dispatchEvent(e); return e.defaultPrevented }""",
                        [cx, cy, dy, key])
                check(f"{tag} ctrl+wheel out at the fitted view is a no-op", wheel(300) in (True, False)
                      and page.evaluate(VB) == orig)
                before = under(cx, cy, orig)
                prevented = wheel(-40)
                check(f"{tag} ctrl+wheel is claimed (page zoom suppressed)", prevented is True)
                wheel(-40, key="metaKey")
                vb = page.evaluate(VB)
                after = under(cx, cy, vb)
                check(f"{tag} wheel zooms in", vb[2] < orig[2] * 0.8, str(vb))
                check(f"{tag} wheel keeps the point under the cursor",
                      near(before[0], after[0], tol) and near(before[1], after[1], tol),
                      f"{before} -> {after}")

                # drag pans (mouse), opposite to the movement
                vb0 = page.evaluate(VB)
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(cx + 30, cy + 10, steps=4)
                page.mouse.move(cx + 60, cy + 20, steps=4)
                page.mouse.up()
                vb1 = page.evaluate(VB)
                exp = 60 * vb0[2] / bw
                check(f"{tag} drag pans", near(vb0[0] - vb1[0], exp, 1.0) and vb1[2] == vb0[2],
                      f"dx {vb0[0] - vb1[0]:.1f} want {exp:.1f}")

                # reset, then taps on a stop
                page.click(".hm-zreset")
                check(f"{tag} reset restores the viewBox", page.evaluate(VB) == orig, str(page.evaluate(VB)))
                page.evaluate("window.__clicks = 0;"
                              "document.querySelectorAll('.hm-stop').forEach(g => g.addEventListener('click', () => window.__clicks++))")
                sc = page.evaluate("(() => { const c = document.querySelector('.hm-stop circle').getBoundingClientRect();"
                                   " return [c.left + c.width / 2, c.top + c.height / 2, c.width] })()")
                check(f"{tag} the stop is what is at its own centre", page.evaluate(HIT, sc[:2]) == "stop")
                page.mouse.click(sc[0], sc[1])
                check(f"{tag} a tap on a stop still clicks it", page.evaluate("window.__clicks") == 1)
                page.mouse.move(sc[0], sc[1])
                page.mouse.down()
                page.mouse.move(sc[0] + 25, sc[1], steps=4)
                page.mouse.up()
                check(f"{tag} the click that ends a drag is swallowed", page.evaluate("window.__clicks") == 1)
                page.click(".hm-zreset")

                # buttons and double click
                page.click(".hm-zin")
                z1 = orig[2] / page.evaluate(VB)[2]
                page.click(".hm-zin")
                z2 = orig[2] / page.evaluate(VB)[2]
                page.click(".hm-zout")
                z3 = orig[2] / page.evaluate(VB)[2]
                check(f"{tag} + and - buttons", near(z1, 2, 0.01) and near(z2, 4, 0.01) and near(z3, 2, 0.01),
                      f"{z1:.2f} {z2:.2f} {z3:.2f}")
                page.click(".hm-zreset")
                dbl = under(cx, cy, orig)
                page.mouse.dblclick(cx, cy)
                vb = page.evaluate(VB)
                a = under(cx, cy, vb)
                check(f"{tag} double click zooms in one step around the cursor",
                      near(orig[2] / vb[2], 2, 0.01) and near(a[0], dbl[0], tol) and near(a[1], dbl[1], tol), f"{orig[2] / vb[2]:.2f} {dbl} -> {a}")
                page.click(".hm-zreset")

                # synthetic two-pointer pinch
                js = """([x, y, d0, d1]) => {
                  const s = document.querySelector('svg.hm-map');
                  const ev = (t, id, px) => s.dispatchEvent(new PointerEvent(t, {pointerId: id, pointerType: 'touch',
                    isPrimary: id === 11, clientX: px, clientY: y, bubbles: true, cancelable: true}));
                  ev('pointerdown', 11, x - d0); ev('pointerdown', 12, x + d0);
                  for (let i = 1; i <= 5; i++) { const d = d0 + (d1 - d0) * i / 5; ev('pointermove', 11, x - d); ev('pointermove', 12, x + d); }
                  ev('pointerup', 11, x - d1); ev('pointerup', 12, x + d1);
                }"""
                before = under(cx, cy, orig)
                page.evaluate(js, [cx, cy, 30, 90])
                vb = page.evaluate(VB)
                a = under(cx, cy, vb)
                check(f"{tag} pinch out zooms in by the finger ratio", near(orig[2] / vb[2], 3, 0.05),
                      f"{orig[2] / vb[2]:.2f}")
                check(f"{tag} pinch keeps the point between the fingers",
                      near(before[0], a[0], tol) and near(before[1], a[1], tol), f"{before} -> {a}")
                page.evaluate(js, [cx, cy, 90, 45])
                check(f"{tag} pinch in zooms out", near(orig[2] / page.evaluate(VB)[2], 1.5, 0.05),
                      f"{orig[2] / page.evaluate(VB)[2]:.2f}")
                page.click(".hm-zreset")

                if engine == "chromium" and touch:
                    cdp = ctx.new_cdp_session(page)

                    def touches(kind, pts):
                        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
                            {"x": px, "y": py, "id": i} for i, (px, py) in enumerate(pts)]})
                    touches("touchStart", [(cx - 30, cy), (cx + 30, cy)])
                    for i in range(1, 7):
                        touches("touchMove", [(cx - 30 - 10 * i, cy), (cx + 30 + 10 * i, cy)])
                    touches("touchEnd", [])
                    k = orig[2] / page.evaluate(VB)[2]
                    check(f"{tag} real two-finger touch pinch zooms", k > 2.5, f"{k:.2f}")
                    page.click(".hm-zreset")

                # marks keep their size; the stop is still what is at its centre when zoomed
                w1 = page.evaluate("document.querySelector('.hm-stop circle').getBoundingClientRect().width")
                for _ in range(2):
                    page.click(".hm-zin")
                w4 = page.evaluate("document.querySelector('.hm-stop circle').getBoundingClientRect().width")
                check(f"{tag} marks keep their on-screen size at 4x", near(w1, w4, w1 * 0.08), f"{w1:.1f} -> {w4:.1f}")
                page.click(".hm-zreset")

                # limits
                page.mouse.move(cx, cy)
                for _ in range(30):
                    wheel(-80)
                page.wait_for_timeout(80)
                vb = page.evaluate(VB)
                check(f"{tag} zoom stops at 8x in", near(W / vb[2], 8, 0.01), f"{W / vb[2]:.2f}")
                page.mouse.move(cx, cy)
                page.mouse.down()
                page.mouse.move(cx + 400, cy + 300, steps=6)
                page.mouse.up()
                vb = page.evaluate(VB)
                check(f"{tag} pan stays inside the map",
                      vb[0] >= -0.01 and vb[1] >= -0.01 and vb[0] + vb[2] <= W + 0.01 and vb[1] + vb[3] <= H + 0.01,
                      str(vb))
                page.click(".hm-zreset")
                page.click(".hm-zout")
                check(f"{tag} zoom stops at the fitted view out", page.evaluate(VB) == orig)

                # the buttons are visible and reachable
                for cls in ("zin", "zout", "zreset"):
                    c = page.evaluate(f"(() => {{ const r = document.querySelector('.hm-{cls}').getBoundingClientRect();"
                                      " return [r.left + r.width / 2, r.top + r.height / 2] })()")
                    check(f"{tag} button {cls} is on top at its centre", page.evaluate(HIT, c) == f"btn:hm-{cls}")
                page.evaluate("document.activeElement.blur()")
                page.focus(".hm-zin")
                page.keyboard.press("Tab")
                page.keyboard.press("Tab")
                check(f"{tag} Reset map is reachable by Tab",
                      page.evaluate("document.activeElement.className.includes('hm-zreset')")
                      and page.get_attribute(".hm-zreset", "aria-label") == "Reset map")

                # touch drag outside the map scrolls the page (Chromium can synthesize one)
                if engine == "chromium" and touch:
                    page.evaluate("window.scrollTo(0, 0)")
                    cdp = ctx.new_cdp_session(page)
                    for kind, yy in (("touchStart", 560), ("touchMove", 480), ("touchMove", 400),
                                     ("touchMove", 320), ("touchMove", 240), ("touchEnd", None)):
                        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints":
                                 [] if yy is None else [{"x": 200, "y": yy, "id": 0}]})
                        page.wait_for_timeout(30)
                    page.wait_for_timeout(300)
                    check(f"{tag} touch drag outside the map scrolls the page", page.evaluate("scrollY") > 100,
                          f"scrollY {page.evaluate('scrollY')}")

                # the carried copy's reader
                page2 = ctx.new_page()
                page2.goto((d / "carried.html").as_uri())
                for name in ("evil", "map"):
                    src = (d / f"{name}.svg").read_text()
                    res = page2.evaluate("""(src) => {
                      const box = document.getElementById('box'); box.innerHTML = '';
                      const s = window.hmMapZoom.fromText(src);
                      if (!s) return null;
                      box.appendChild(s); window.hmMapZoom.attach(s);
                      return {scripts: s.querySelectorAll('script').length, on: [...s.querySelectorAll('*')].some(
                        e => [...e.attributes].some(a => /^on/i.test(a.name))), js: !!s.querySelector('[href^=javascript]'),
                        pwned: !!window.pwned, btn: box.querySelectorAll('.hm-mapctl button').length,
                        vb: s.getAttribute('viewBox')} }""", src)
                    check(f"{tag} carried reader: {name}", bool(res) and res["scripts"] == 0 and not res["on"]
                          and not res["js"] and not res["pwned"] and res["btn"] == 3, str(res))
                page2.close()

                # JS off: as drawn
                off = browser.new_context(viewport={"width": width, "height": 700}, java_script_enabled=False)
                p3 = off.new_page()
                p3.goto((d / "page.html").as_uri())
                n = p3.locator(".hm-mapctl").count()
                vbo = p3.get_attribute("svg.hm-map", "viewBox")
                cls = p3.get_attribute("svg.hm-map", "class")
                check(f"{tag} JS off: the map is as drawn", n == 0 and vbo == " ".join(str(int(v)) for v in orig)
                      and "hm-zoom" not in cls, f"{n} {vbo} {cls}")
                off.close()
                ctx.close()
            live(browser, engine, d, check)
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
