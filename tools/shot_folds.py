"""Screenshot /settings at macOS and iOS sizes, folded and open.

VERIFY BY RENDERING. A fold that renders nothing still returns 200, and the one
workaround that looked right for <details> works in Chromium and does nothing in
WebKit — which is Safari, which is every phone in this house. So both engines
are driven, and visibility is decided by HIT-TESTING (elementFromPoint), not by
getBoundingClientRect, which reports a box for content that is never painted.
"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3400")
OUT  = os.environ.get("SHOT_OUT", "/out")

SIZES = [("macos", 1440, 900), ("macos-small", 1280, 800),
         ("ipad", 820, 1180), ("iphone", 390, 844), ("iphone-mini", 375, 667)]

VISIBLE = """sel => {
  const e = document.querySelector(sel);
  if (!e) return null;
  const r = e.getBoundingClientRect();
  if (r.width === 0 || r.height === 0) return false;
  const x = r.left + r.width/2, y = r.top + Math.min(r.height/2, 10);
  const hit = document.elementFromPoint(x, y);
  return !!(hit && (hit === e || e.contains(hit) || hit.contains(e)));
}"""

async def run(engine, name, w, h, page_path, results):
    problems = []
    async with async_playwright() as pw:
        br = await getattr(pw, engine).launch(
            args=["--no-sandbox"] if engine == "chromium" else [])
        ctx = await br.new_context(viewport={"width": w, "height": h},
                                   device_scale_factor=2 if w < 900 else 1,
                                   is_mobile=w < 900, has_touch=w < 900)
        p = await ctx.new_page()
        await ctx.add_cookies([shot_auth.cookie(BASE)])
        await p.goto(f"{BASE}{page_path}", wait_until="load")
        await p.wait_for_timeout(400)
        if "/_hmc/login" in p.url:
            ck = [c["name"] for c in await ctx.cookies()]
            raise SystemExit(f"login failed for {engine}/{name}{page_path}: cookies={ck}")

        tag = f"{engine}-{name}-{page_path.strip('/')}"
        await p.screenshot(path=f"{OUT}/{tag}-folded.png", full_page=True)

        n_sec = await p.locator("details.foldsec").count()
        open_now = await p.locator("details.foldsec[open]").count()
        # the page must not scroll sideways at any width
        overflow = await p.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        # folded height, then open every section and measure again
        folded_h = await p.evaluate("() => document.body.scrollHeight")
        await p.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
        await p.wait_for_timeout(300)
        open_h = await p.evaluate("() => document.body.scrollHeight")
        await p.screenshot(path=f"{OUT}/{tag}-open.png", full_page=True)

        # a real click on the first closed summary must reveal its body.
        # Scroll back first: the full-page screenshot above leaves the viewport
        # deep in a now-collapsed document, and an element that has to be
        # scrolled to is one Playwright waits on rather than clicks.
        await p.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = false)")
        await p.evaluate("() => window.scrollTo(0, 0)")
        await p.wait_for_timeout(250)
        before = await p.evaluate(VISIBLE, "details.foldsec .fold-body")
        try:
            await p.locator("details.foldsec > summary").first.click(timeout=8000)
        except Exception as exc:
            print("  DEBUG url=", p.url,
                  "sections=", await p.locator("details.foldsec").count(),
                  "summaries=", await p.locator("details.foldsec > summary").count(),
                  "err=", str(exc)[:120])
            raise
        await p.wait_for_timeout(250)
        after = await p.evaluate(VISIBLE, "details.foldsec .fold-body")

        # Every control a finger can reach must clear 44px (--control-h) and
        # every field 16px, or iOS zooms the page on focus. Deliberately hidden
        # inputs are skipped: the drawer and card disclosures are 1px,
        # transparent and pointer-events:none, and are operated through their
        # <label> — counting those as undersized buries the real ones.
        small = await p.evaluate("""() => {
          const bad = [];
          for (const el of document.querySelectorAll('summary, input, select, button')) {
            const cs = getComputedStyle(el);
            // A checkbox is deliberately small inside a large clickable
            // label; measure the thing a finger actually lands on.
            const target = (el.matches('input[type=checkbox], input[type=radio]')
                            && el.closest('label')) || el;
            const r = target.getBoundingClientRect();
            if (r.height === 0 || r.width <= 1 || cs.pointerEvents === 'none'
                || cs.opacity === '0' || cs.visibility === 'hidden') continue;
            const fs = parseFloat(cs.fontSize);
            const where = el.closest('.foldsec') ? 'fold' : 'page';
            const what = (el.tagName + ' ' + (el.className || el.type || '')
                          + ' "' + (el.textContent || el.name || '').trim().slice(0, 18) + '"');
            if (el.matches('input, select, textarea') && fs < 16)
              bad.push(['font<16', where, what, fs]);
            // 43.5 not 44: sub-pixel layout puts a 44px control at 43.99, and
            // reporting that as a defect buries the ones that are really short.
            if (r.height < 43.5) bad.push(['tap<44', where, what, +r.height.toFixed(1)]);
          }
          return bad;
        }""")
        # THE TRAFFIC LIGHT: a word, not only a colour, and three fills.
        # Red and green are the pair a colour-blind reader cannot separate and
        # this app's accent sits beside --danger, so a check that compared hues
        # would be measuring the wrong thing - and would pass a page where all
        # three look alike. Read the state as a NAME and the paint as a triple.
        dots = await p.evaluate("""() => [...document.querySelectorAll('.statedot')]
            .map(d => ({state: d.dataset.state || '',
                        name: (d.getAttribute('aria-label') || '').trim(),
                        paint: [getComputedStyle(d).backgroundColor,
                                getComputedStyle(d).backgroundImage].join('|')}))""")
        for d in dots:
            if not d["state"]:
                problems.append("a state dot carries no data-state")
            if not d["name"]:
                problems.append(f"the {d['state'] or '?'} dot has no accessible name "
                                f"- colour is its only carrier")
        paints = {d["state"]: d["paint"] for d in dots}
        if len(paints) > 1 and len(set(paints.values())) < len(paints):
            problems.append(f"two states are painted identically: {paints}")

        if overflow > 0: problems.append(f"page scrolls sideways by {overflow}px")
        if before is not False: problems.append(f"closed fold body visible ({before})")
        if after is not True: problems.append(f"clicking summary did NOT reveal body ({after})")
        if n_sec < 4: problems.append(f"only {n_sec} sections")
        if open_now != 1: problems.append(f"{open_now} sections start open, want 1")
        if small: problems.append(f"undersized controls ({len(small)}): {small[:4]}")

        # A POST FROM INSIDE A SECTION MUST NOT LOSE YOUR PLACE. Every save
        # redirects with `?open=<section>`, and once a section lives inside
        # another one, opening the child inside a SHUT parent puts it back off
        # the screen - the exact thing `open` being an attribute was chosen to
        # prevent, one level down.
        #
        results.append({"where": tag, "sections": n_sec, "open": open_now,
                        "folded_px": folded_h, "open_px": open_h,
                        "saved": f"{100 - round(100*folded_h/open_h)}%",
                        "problems": problems})
        await ctx.close(); await br.close()

async def main():
    results = []
    for engine in ("chromium", "webkit"):
        for name, w, h in SIZES:
            for path in ("/settings",):
                await run(engine, name, w, h, path, results)
    bad = 0
    for r in results:
        flag = "  !!" if r["problems"] else "    "
        print(f'{flag}{r["where"]:38} {r["sections"]} sec · open {r["open"]} · '
              f'{r["folded_px"]}px folded vs {r["open_px"]}px open ({r["saved"]} shorter)')
        for p in r["problems"]:
            print(f'        - {p}')
            bad += 1
    print(f"\n{len(results)} renders, {bad} problem(s)")
    json.dump(results, open(f"{OUT}/folds.json", "w"), indent=1)
    sys.exit(1 if bad else 0)

asyncio.run(main())
