"""The folded card, and reading a document without leaving the app.

Two changes are checked here and neither could be checked by reading the HTML
back. **The card folds by its own header** — there is no "details" link any
more — and a `<label>` that toggles a checkbox is exactly the kind of thing
that renders, returns 200 and does nothing, because one selector out of place
breaks the sibling chain. **A document opens inside the app**, and "the page is
there" is not the question: the question is whether a picture of it was
PAINTED, which a DOM node cannot answer (hmkit blocks/testing.md — a canvas is
not a picture and a DOM node is not a pixel).

Visibility is decided by hit-testing, never by getBoundingClientRect: a
`display:none` ancestor still reports a box for content nobody can see.

Both engines. WebKit is Safari, which is every phone in this house — and WebKit
drops a `Secure` cookie on `http://127.0.0.1`; the `hm_access` cookie set by shot_auth is not
Secure, so it holds in both. The instance under test trusts shot_auth's key (`shot_auth.py env`).
"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3411")
OUT = os.environ.get("SHOT_OUT", "/out")
SIZES = [("iphone", 390, 844), ("iphone-mini", 375, 667), ("ipad", 820, 1180),
         ("laptop", 1280, 800), ("macos", 1440, 900)]

# The one visibility oracle both engines agree on — AND IT IS VIEWPORT-RELATIVE.
# `elementFromPoint` answers about the visible window, so anything below the
# fold hit-tests as invisible even though it is painted and perfectly real.
# That produced two "the card is folded on a roomy screen" failures at
# 1280x800 and none at 1440x900, for a card that was open in both: the map is
# open by default on a wide screen, and 800px of window put the first record
# past the bottom edge. Scroll it into view first, then ask.
VISIBLE = """sel => {
  const e = document.querySelector(sel);
  if (!e) return null;
  const r0 = e.getBoundingClientRect();
  if (r0.width === 0 || r0.height === 0) return false;
  if (r0.top < 0 || r0.bottom > innerHeight) {
    e.scrollIntoView({block: 'center'});
  }
  const r = e.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + Math.min(r.height / 2, 10);
  const hit = document.elementFromPoint(x, y);
  return !!(hit && (hit === e || e.contains(hit) || hit.contains(e)));
}"""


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
        await p.goto(f"{BASE}/?trip=1", wait_until="load")
        await p.wait_for_timeout(300)
        if "/_hmc/login" in p.url:
            raise SystemExit(f"login failed for {engine}/{name}")
        tag = f"{engine}-{name}"
        phone = w < 700

        # --- the card ------------------------------------------------------
        await p.screenshot(path=f"{OUT}/cards-{tag}-folded.png", full_page=True)
        if await p.locator(".more-label").count():
            problems.append("the details/less link is still drawn")
        head = await p.evaluate("""() => {
          const l = document.querySelector('.item .hd');
          if (!l) return null;
          const r = l.getBoundingClientRect();
          return {h: r.height, w: r.width, cursor: getComputedStyle(l).cursor,
                  events: getComputedStyle(l).pointerEvents};
        }""")
        if head is None:
            problems.append("no card header to tap")
        else:
            # THE HEADER IS A CONTROL AT EVERY WIDTH (2026-08-28). It was inert
            # above 700px, which is not what "folds work by clicking on them"
            # means — a laptop reader wants a long trip compact too.
            if head["events"] == "none":
                problems.append(f"the header cannot be clicked at {w}px")
            if phone and head["h"] < 43.5:
                problems.append(f"the header is {head['h']:.0f}px tall — not a tap target")

        # The DEFAULT differs by width and the toggle does not: dense on a
        # phone, open where there is room. Same trick the map has always used.
        opened = await p.evaluate(VISIBLE, ".item .detail")
        if phone and opened:
            problems.append("the card is unfolded before anybody asked")
        if not phone and not opened:
            problems.append("the card is folded on a roomy screen")

        if head:
            await p.locator(".item .hd").first.click()
            await p.wait_for_timeout(200)
            flipped = await p.evaluate(VISIBLE, ".item .detail")
            if flipped == opened:
                problems.append(f"clicking the header did nothing at {w}px")
            await p.screenshot(path=f"{OUT}/cards-{tag}-toggled.png", full_page=True)
            # The chevron has to agree with the state, or it is decoration.
            turn = await p.evaluate("""() => {
              const a = getComputedStyle(document.querySelector('.item .hd'), '::after');
              return a.transform;
            }""")
            await p.locator(".item .hd").first.click()
            await p.wait_for_timeout(200)
            if await p.evaluate(VISIBLE, ".item .detail") != opened:
                problems.append(f"clicking again did not put it back at {w}px")
            back = await p.evaluate("""() => {
              const a = getComputedStyle(document.querySelector('.item .hd'), '::after');
              return a.transform;
            }""")
            if turn == back:
                problems.append("the chevron points the same way open and closed")

        # Nothing but the header above the fold: a confirmation number under
        # every record was the report.
        if phone and head:
            leaked = await p.evaluate("""() => {
              const card = document.querySelector('.item');
              if (!card) return [];
              return [...card.children]
                .filter(el => el.tagName !== 'H3' && el.tagName !== 'INPUT'
                              && !el.classList.contains('detail'))
                .map(el => el.className || el.tagName);
            }""")
            for cls in leaked:
                if "live" not in cls and "wx" not in cls and "weather" not in cls:
                    problems.append(f"something other than the header is above the fold: {cls}")

        overflow = await p.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if overflow > 0:
            problems.append(f"the page scrolls sideways by {overflow}px")

        # --- ignoring a warning ---------------------------------------------
        # Each stands in its day with its answers on it; the line on top counts them.
        count = p.locator("main .flow > .gap")
        shown = await count.count()
        if shown:
            await p.click("#to-check")
            await p.wait_for_timeout(300)
            await p.screenshot(path=f"{OUT}/warnings-{tag}.png")
            here = p.url.split("#")[0]
            if not await p.evaluate(VISIBLE, "#g1 .gap-ignore button"):
                problems.append("no way to ignore a warning")
            await p.locator("#g1 .gap-ignore button").click()
            await p.wait_for_load_state("load")
            await p.wait_for_timeout(300)
            if await count.count() != shown - 1:
                problems.append(f"ignoring left {await count.count()} warnings, expected {shown - 1}")
            if shown == 1 and await p.locator("#to-check").count():
                problems.append("nothing needs an answer and the line is still drawn")
            # An ignore that cannot be read again or undone is a delete with a friendlier name.
            await p.click(".opts>summary")
            await p.click(".opts a[href*='/ignored']")
            await p.wait_for_load_state("load")
            await p.screenshot(path=f"{OUT}/ignored-{tag}.png", full_page=True)
            await p.locator('form[action*="restore"] button').first.click()
            await p.wait_for_load_state("load")
            await p.wait_for_timeout(300)
            if await count.count() != shown:
                problems.append("bringing it back did not bring it back")
            await p.goto(here)
        else:
            problems.append("no warnings on the trip under test — nothing to ignore")

        # --- the document viewer -------------------------------------------
        href = await p.evaluate(
            "() => { const a = document.querySelector('a[href*=\\\"/view\\\"]');"
            " return a ? a.getAttribute('href') : null; }")
        if not href:
            problems.append("no document links to a viewer")
        else:
            await p.goto(f"{BASE}{href}", wait_until="load")
            await p.wait_for_timeout(900)
            await p.screenshot(path=f"{OUT}/doc-{tag}.png", full_page=True)
            back = await p.evaluate("""() => {
              const a = document.querySelector('a.back');
              if (!a) return null;
              const r = a.getBoundingClientRect();
              return {href: a.getAttribute('href'), h: r.height, w: r.width};
            }""")
            if not back:
                problems.append("THE VIEWER HAS NO BACK LINK — the whole point")
            else:
                if not back["href"] or back["href"].startswith("javascript"):
                    problems.append(f"the back link is not a real href: {back['href']}")
                if not await p.evaluate(VISIBLE, "a.back"):
                    problems.append("the back link is in the page but not on the screen")
            # A DOM NODE IS NOT A PIXEL. naturalWidth is the only thing that
            # says the picture arrived and decoded; a broken <img> has a box.
            drawn = await p.evaluate("""() => {
              const imgs = [...document.querySelectorAll('.pages img')];
              return imgs.map(i => [i.naturalWidth, i.naturalHeight,
                                    i.getBoundingClientRect().width]);
            }""")
            if not drawn:
                problems.append("the viewer drew no pages at all")
            for n, (nw, nh, box) in enumerate(drawn, 1):
                if nw < 400 or nh < 400:
                    problems.append(f"page {n} did not decode ({nw}x{nh})")
                if box < 100:
                    problems.append(f"page {n} is {box:.0f}px wide on screen")
            # Back must actually go back.
            if back and back.get("href"):
                await p.locator("a.back").first.click()
                await p.wait_for_load_state("load")
                if "/files/" in p.url:
                    problems.append("the back link did not leave the document")

        results.append({"where": tag, "pages": len(drawn) if href else 0,
                        "problems": problems})
        await ctx.close(); await br.close()


async def main():
    results = []
    for engine in ("chromium", "webkit"):
        for name, w, h in SIZES:
            await run(engine, name, w, h, results)
    bad = 0
    for r in results:
        flag = "  !!" if r["problems"] else "    "
        print(f'{flag}{r["where"]:22} {r["pages"]} page(s) drawn')
        for problem in r["problems"]:
            print(f"        - {problem}"); bad += 1
    print(f"\n{len(results)} renders, {bad} problem(s)")
    json.dump(results, open(f"{OUT}/cards.json", "w"), indent=1)
    sys.exit(1 if bad else 0)

asyncio.run(main())
