"""hmtrip: the white-screen bug: a network that HANGS, not one that is offline.

This is the test that would have caught it, and the reason nothing did. An
OFFLINE test passes against a worker with the bug — `navigator.onLine` false
makes fetch reject at once, the catch runs, the cached shell is served. A
network that DROPS packets never rejects, so `fetch()` never settles,
`respondWith()` never resolves, and the browser shows a blank page forever.

Reproduced by PAUSING the app's container between the two phases: the socket
still accepts, the request is never answered. That is the real shape of an
ISP null-route, and it is below the service worker where it belongs — routing
the request in the browser would leave open whether the worker ever ran.

Two phases share a browser profile on disk, because the cache is the thing
under test and a fresh context would have none.

  MODE=warm  visit, install the worker, cache the shell
  (caller pauses the container)
  MODE=hang  reload; the shell must come back from cache before BUDGET

`--trips` is gone (2.27.0): it proved the page cache answered about the trip
asked for, and there is no page cache any more. The carried copy's version of
that check is tools/verify_carry.py, which opens the trip a failed URL named.
"""
import asyncio, os, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3401")
MODE = os.environ.get("MODE", "warm")
PROFILE = os.environ.get("PROFILE", "/profile")
OUT = os.environ.get("SHOT_OUT", "/out")
BUDGET = 15000          # the worker's deadline is 6s; this is generous

async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            PROFILE, args=["--no-sandbox"], viewport={"width": 390, "height": 844})
        p = ctx.pages[0] if ctx.pages else await ctx.new_page()
        if MODE == "warm":
            await ctx.add_cookies([shot_auth.cookie(BASE)])
            await p.goto(BASE + "/", wait_until="networkidle")
            await p.wait_for_selector('.shell', timeout=25000)
            await p.evaluate("() => navigator.serviceWorker.ready")
            await p.wait_for_timeout(2000)
            # The shell, not a page: 2.27.0's worker caches the offline page and
            # its scripts only, and the carried copy holds the trips.
            ok = await p.evaluate("""async () => {
                for (const k of await caches.keys())
                    for (const r of await (await caches.open(k)).keys())
                        if (new URL(r.url).pathname.endsWith('/offline')) return true;
                return false; }""")
            print(f"  warm: controlled={await p.evaluate('() => !!navigator.serviceWorker.controller')}"
                  f" shell_cached={ok}")
            await ctx.close()
            sys.exit(0 if ok else 1)

        # MODE=hang — the origin is frozen; nothing it is asked will ever answer
        bad = []
        try:
            await p.goto(BASE, wait_until="commit", timeout=BUDGET)
            await p.wait_for_selector(".shell, .offline, main", timeout=BUDGET)
        except Exception as exc:
            bad.append(f"still blank after {BUDGET}ms: {str(exc)[:70]}")
        painted = await p.evaluate("""() => ({
            nodes: document.body ? document.body.querySelectorAll('*').length : 0,
            text: (document.body ? document.body.innerText : '').trim().slice(0, 60) })""")
        if painted["nodes"] < 5:
            bad.append(f"painted {painted['nodes']} nodes — white screen")
        await p.screenshot(path=f"{OUT}/hang.png")
        print(f"  hang: {painted['nodes']} nodes, {painted['text']!r}")

        for b in bad:
            print("  !!", b)
        await ctx.close()
        sys.exit(1 if bad else 0)

asyncio.run(main())
