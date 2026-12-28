"""Where you land when there is no trip on the go.

Two ways to arrive and they must be the same place: a fresh install, and
archiving the last trip you had. This drives the whole lifecycle in a browser —
start screen, press the button, get a trip, archive it, land on the next one,
archive that one, land back on the start screen — because every step of it is a
redirect deciding where a person ends up, and a redirect is exactly the kind of
thing that is right in a unit test and wrong on a phone.

Wants a FRESH instance (no trips). Run it against its own container.
"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3412")
OUT = os.environ.get("SHOT_OUT", "/out")
SIZES = [("iphone", 390, 844), ("macos", 1440, 900)]

# elementFromPoint is viewport-relative: scroll first, then hit-test.
# (hmkit blocks/testing.md — it reported a painted card invisible at 1280x800.)
VISIBLE = """sel => {
  const e = document.querySelector(sel);
  if (!e) return null;
  const r0 = e.getBoundingClientRect();
  if (r0.width === 0 || r0.height === 0) return false;
  if (r0.top < 0 || r0.bottom > innerHeight) e.scrollIntoView({block: 'center'});
  const r = e.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2,
                                        r.top + Math.min(r.height / 2, 10));
  return !!(hit && (hit === e || e.contains(hit) || hit.contains(e)));
}"""


# A BUTTON WITH A WORD ON IT IS NOT A SQUARE ("Start a
# trip - both buttons are square, no text fit"). The cell grid — every control
# one 44px tap-target square, `padding:0` — was written against `.bar`, the
# generic row of buttons, so every word-labelled button in a dialog was pinned
# to one cell and its label wrapped inside it. That does not overflow, it grows
# DOWNWARDS: the tell is a button one cell wide and several cells tall, which
# is what this measures. Nothing here reads CSS; it reads the painted boxes.
BUTTONS = """sel => [...document.querySelectorAll(sel)].map(b => {
  const r = b.getBoundingClientRect();
  return {text: b.textContent.trim().slice(0, 24), w: r.width, h: r.height};
})"""


def squashed(buttons, where):
    """A control carrying more than a glyph must be wider than one cell and no
    taller than one row."""
    out = []
    for b in buttons:
        if len(b["text"]) < 3:
            continue  # a glyph legitimately gets one square
        if b["w"] < 60:
            out.append(f'{where}: "{b["text"]}" is {b["w"]:.0f}px wide '
                       f"— one cell, the text cannot fit")
        elif b["h"] > 62:
            out.append(f'{where}: "{b["text"]}" is {b["h"]:.0f}px tall '
                       f"— its label has wrapped inside it")
    return out


async def run(engine, name, w, h, results):
    problems = []
    async with async_playwright() as pw:
        br = await getattr(pw, engine).launch(
            args=["--no-sandbox"] if engine == "chromium" else [])
        ctx = await br.new_context(viewport={"width": w, "height": h},
                                   device_scale_factor=2 if w < 900 else 1,
                                   is_mobile=w < 900, has_touch=w < 900)
        p = await ctx.new_page()
        await ctx.add_cookies([shot_auth.cookie(BASE)])
        tag = f"{engine}-{name}"

        # Each run must START from "no active trip", and the run before it left
        # two. Archive whatever is active rather than reaching into the
        # database: the harness should only ever do what a person can do.
        await p.goto(f"{BASE}/", wait_until="load")
        while await p.locator("details.tools").count():
            await p.locator("details.tools > summary").click()
            await p.locator('details.tools [data-open="archive"]').click()
            await p.wait_for_timeout(150)
            await p.locator("#archive form button").first.click()
            await p.wait_for_load_state("load")
            await p.wait_for_timeout(200)

        # --- 1. a fresh install asks; it does not invent a trip -------------
        await p.goto(f"{BASE}/", wait_until="load")
        await p.wait_for_timeout(250)
        await p.screenshot(path=f"{OUT}/start-{tag}-fresh.png", full_page=True)
        if not await p.evaluate(VISIBLE, "main.start"):
            problems.append("no start screen on an account with no trip")
        btn = await p.evaluate("""() => {
          const b = document.querySelector('main.start [data-open="newtrip"]');
          if (!b) return null;
          const r = b.getBoundingClientRect();
          return {h: r.height, w: r.width, text: b.textContent.trim()};
        }""")
        if not btn:
            problems.append("THE START SCREEN HAS NO BUTTON — the whole point")
        elif btn["h"] < 43.5:
            problems.append(f'the button is {btn["h"]:.0f}px tall — not a tap target')
        if await p.locator(".item").count():
            problems.append("records on a screen that says there is no trip")

        # --- 2. the button starts a trip ------------------------------------
        if btn:
            await p.locator('main.start [data-open="newtrip"]').click()
            await p.wait_for_timeout(250)
            if not await p.evaluate(VISIBLE, "#newtrip"):
                problems.append("the button does not open the new-trip dialog")
            await p.screenshot(path=f"{OUT}/start-{tag}-dialog.png")
            problems += squashed(
                await p.evaluate(BUTTONS, "#newtrip button"), "new-trip dialog")
            # UNIQUE PER RUN. Trip names are unique across the instance and an
            # archived trip keeps its own, so re-using "Spain" in the second
            # run silently leaves the trip named after the month — which reads
            # exactly like a broken redirect. The harness must not create a
            # collision it will then diagnose.
            await p.fill('#newtrip input[name="name"]', f"Spain {tag}")
            await p.click('#newtrip form button.btn')
            await p.wait_for_load_state("load")
            await p.wait_for_timeout(250)
            if "trip=" not in p.url:
                problems.append(f"starting a trip did not open one: {p.url}")
            if await p.locator("main.start").count():
                problems.append("still on the start screen after starting a trip")

        # --- 3. archiving moves you on --------------------------------------
        await p.goto(f"{BASE}/", wait_until="load")
        first = p.url
        # a second trip, from the menu this time
        await p.evaluate("""NAME => {
          const f = document.createElement('form');
          f.method = 'post'; f.action = '/trips/new';
          const i = document.createElement('input');
          i.name = 'name'; i.value = NAME; f.appendChild(i);
          document.body.appendChild(f); f.submit();
        }""", f"Vienna {tag}")
        await p.wait_for_load_state("load")
        await p.wait_for_timeout(250)
        second = p.url
        if second == first:
            problems.append("the second trip did not open")
        await p.locator("details.tools > summary").click()
        await p.locator('details.tools [data-open="archive"]').click()
        await p.wait_for_timeout(200)
        # Its confirm button is inside a <form>, so only Cancel was a direct
        # child of the row — one square button here against two in the other
        # dialog, which is exactly how the operator described it.
        problems += squashed(
            await p.evaluate(BUTTONS, "#archive button"), "archive dialog")
        await p.locator('#archive form button').first.click()
        await p.wait_for_load_state("load")
        await p.wait_for_timeout(250)
        await p.screenshot(path=f"{OUT}/start-{tag}-after-archive.png", full_page=True)
        title = await p.evaluate("() => (document.querySelector('main h1')||{}).textContent")
        if await p.locator("main.start").count():
            problems.append("archiving one of two trips emptied the app")
        elif f"Vienna {tag}" in (title or ""):
            problems.append("archiving left you on the trip you archived")
        elif f"Spain {tag}" not in (title or ""):
            problems.append(f"archiving landed on {title!r}, not the next active trip")

        # --- 4. archiving the last one empties it ---------------------------
        await p.locator("details.tools > summary").click()
        await p.locator('details.tools [data-open="archive"]').click()
        await p.wait_for_timeout(200)
        await p.locator('#archive form button').first.click()
        await p.wait_for_load_state("load")
        await p.wait_for_timeout(250)
        await p.screenshot(path=f"{OUT}/start-{tag}-empty.png", full_page=True)
        if not await p.evaluate(VISIBLE, "main.start"):
            problems.append("archiving the last trip did not empty the app")
        if not await p.evaluate(VISIBLE, 'main.start [data-open="newtrip"]'):
            problems.append("no way to start another one")
        await p.goto(f"{BASE}/archived")
        away = await p.locator("main").inner_text()
        for gone in (f"Spain {tag}", f"Vienna {tag}"):
            if gone not in away:
                problems.append(f"{gone} is not under Archived trips: archived is not deleted")
        if await p.locator(".tabs").count():
            problems.append("a tab strip on a screen with no trip to switch to")

        results.append({"where": tag, "problems": problems})
        await ctx.close(); await br.close()


async def main():
    results = []
    for engine in ("chromium", "webkit"):
        for name, w, h in SIZES:
            await run(engine, name, w, h, results)
    bad = 0
    for r in results:
        flag = "  !!" if r["problems"] else "    "
        print(f'{flag}{r["where"]}')
        for problem in r["problems"]:
            print(f"        - {problem}"); bad += 1
    print(f"\n{len(results)} runs, {bad} problem(s)")
    json.dump(results, open(f"{OUT}/start.json", "w"), indent=1)
    sys.exit(1 if bad else 0)

asyncio.run(main())
