"""Render the Deals page (hmtrip#128) at phone and desktop sizes, in both engines.

The instance must have at least one trip and one deal labelled flight or train
(the default filters), or there is no card to check. Asserted on the PAINTED page:
the Deals tab is hit-testable in the strip on a phone and the menu entry on a
desktop, a card's Add button is hit-testable, the search and every filter box are
on screen, and nothing scrolls the page sideways.

  SHOT_BASE=http://127.0.0.1:3411 SHOT_USER=… python3 tools/shot_deals.py
"""
import asyncio, os, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3411")
OUT = os.environ.get("SHOT_OUT", "/out")
SIZES = [("macos", 1440, 900), ("iphone", 390, 844), ("iphone-mini", 375, 667)]

HIT = """(sel) => {
  const el = [...document.querySelectorAll(sel)].find(e => e.getClientRects().length);
  if (!el) return 'absent';
  el.scrollIntoView({block: 'center'});
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !!(hit && (hit === el || el.contains(hit)));
}"""
SIDEWAYS = "() => document.documentElement.scrollWidth - window.innerWidth"


async def run(engine, problems):
    async with async_playwright() as pw:
        br = await getattr(pw, engine).launch()
        # One token per engine, carried into every size's context.
        ctx = await br.new_context()
        await ctx.add_cookies([shot_auth.cookie(BASE)])
        state = await ctx.storage_state()
        for name, w, h in SIZES:
            ctx = await br.new_context(viewport={"width": w, "height": h}, storage_state=state)
            await one(await ctx.new_page(), f"{engine}/{name}", w, engine, name, problems)
        await br.close()


async def one(page, where, w, engine, name, problems):
    await page.goto(f"{BASE}/")
    await page.wait_for_timeout(600)       # WebKit cross-fades between pages
    await page.click(".tools>summary")
    opener = ".tools a[href$='/deals']"
    if await page.evaluate(HIT, opener) is not True:
        problems.append(f"{where}: the Deals opener {opener} is not on screen")
    await page.goto(f"{BASE}/deals")
    await page.wait_for_timeout(600)
    for box in ("q", "school", "flight", "train", "hotel"):
        if await page.evaluate(HIT, f'.dealfilters input[name="{box}"]') is not True:
            problems.append(f"{where}: filter {box} is not on screen")
    if await page.evaluate(HIT, ".deal .card-actions .btn") is not True:
        problems.append(f"{where}: no Add button to tap")
    over = await page.evaluate(SIDEWAYS)
    if over > 0:
        problems.append(f"{where}: the page scrolls {over}px sideways")
    await page.evaluate("window.scrollTo(0, 0)")
    await page.screenshot(path=f"{OUT}/deals-{engine}-{name}.png", full_page=False)


async def main():
    problems = []
    for engine in ("chromium", "webkit"):
        await run(engine, problems)
    print("\n".join(problems) or "deals: all checks pass")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
