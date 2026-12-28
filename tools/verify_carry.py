"""hmtrip: the carried copy, driven in Chromium and WebKit (docs/architecture.md,
"The carried copy and the outbox", hmkit blocks/sync.md "The story").

After one connected sync, take the app away: start it cold with no network,
browse every trip, follow references, search, open a document's pages. Then a
change made online arrives by itself, and sign-out leaves nothing behind.

Each engine gets its own profile on disk, relaunched between phases, because a
cold start is the thing under test and a page that stayed open proves nothing
about what survived. The network is cut by STOPPING THE ORIGIN between phases,
not by the browser's offline switch: Chromium's offline emulation does not
reach a service worker's fetches, so an "offline" run was answered live by the
server (found 2026-11-01, the first run of this harness).

WEBKIT HERE HAS NO WORKING CACHE STORAGE. In the playwright image's WebKit, a
Cache.add() resolves and keys() stays empty, from the page and from the worker
alike, so the worker has no shell to answer with and the origin-stopped run gets
its plain 503. That is this test browser (probed 2026-11-01), not Safari: the
shell fallback is proven in Chromium, and WebKit's offline phases run with
DIRECT=1 and the origin up, loading /offline itself, which proves what WebKit
can: the copy survives a relaunch in IndexedDB and is drawn from it alone. Its
write phase cuts the network with the browser's switch once /offline is drawn,
with no worker registered: a routed abort did not stop a worker-controlled
page's requests, and the offline writes reached the server. Its two file actions
come first, online with the session cookie taken away so each send waits on a
401: once its switch has been on, this WebKit cannot read a picked file at all,
and its route does not catch a multipart PUT (both probed 2026-11-05).

WEBKIT HERE ALSO CRASHES ON A JS DIALOG (exit 139, persistent context, probed
2026-11-01), so its confirm() is a recording stub; Chromium answers the real one.
And its page stays under the profile's worker, so routing never sees the
create: the lost answer is made in Chromium only.

  MODE=sync     sign in, agree to carry, wait for the first complete copy
  (caller stops the origin)
  MODE=offline  cold start: the trip asked for, its records, the list, search,
                a document's pages, the trip map, the kit and calendar held on
                the device, and the Passes page with each barcode and Wallet
  (caller starts the origin)
  MODE=change   rename the trip online; the copy takes the name by itself
  MODE=hang     (Chromium) a sync request never answered: the walk gives up at
                its deadline, says "Offline", and the next walk syncs
  (caller stops the origin)
  MODE=offline  again: the renamed trip, offline
  (caller starts the origin)
  MODE=write    (step 3c) offline: a note on the trip, a new booking and a note
                on that booking, an edit of an existing booking, a PDF by "Add
                documents" and words plus a PDF by "Tell the AI" (contract 1.33
                staged files); each says "Not sent yet" and the outbox lists six
  (caller starts the origin)
  MODE=send     (Chromium) sign-out asks while the changes wait. The server
                edited that booking first, so the device's edit is a 412; the booking create's answer is lost on the way back
                (route.fetch, then abort), so it is sent twice. Wanted: one
                booking on the server with the note on it, the trip note, the
                device's edit landed over the server's without asking, and
                the outbox empty.
                The first stage PUT's answer is lost too (Chromium): each staged
                file ends attached to exactly one new document of the trip
  MODE=signout  put the name back, sign out: no copy is left on the device

tools/verify_carry.sh runs the sequence for both engines.

The instance must contain (tools/verify_carry.py needs, docs/development.md, "Render
harnesses"): two trips named differently, the second (`TRIP`) with at least two
records one of which matches `TERM`, and a document with rendered pages (an
image built with poppler) whose id is `DOC`. Since hmtrip#137 trip `TRIP`
also needs a record with a place (so it has a map) and a `.pkpass` with a
barcode (so its Passes page has a card).

  SHOT_BASE  SHOT_USER  SHOT_OUT  TRIP=2  SEARCH=Afrosiyob  DOC=1
"""
import asyncio, json, os, re, sys
from playwright.async_api import async_playwright
import shot_auth

BASE = os.environ.get("SHOT_BASE", "http://127.0.0.1:3411")
OUT = os.environ.get("SHOT_OUT", "/out")
TRIP = os.environ.get("TRIP", "2")
TERM = os.environ.get("SEARCH", "Afrosiyob")
DOC = os.environ.get("DOC", "1")
MODE = os.environ.get("MODE", "sync")
DIRECT = os.environ.get("DIRECT") == "1"
ENGINE = os.environ.get("ENGINE", "chromium")
PROFILE = os.environ.get("PROFILE", f"/profile/{ENGINE}")
STATE = f"{OUT}/carry-{ENGINE}.json"
SYNCED = re.compile(r"synced|синхронизировано")
OFFLINE = re.compile(r"Offline, copy from|Нет связи, копия")


# The committed copy, read straight from IndexedDB: does item `uri` carry `name`?
STORED = """async ([uri, name]) => {
  const dbs = (await indexedDB.databases()).filter(d => d.name.includes(':carry:'));
  for (const d of dbs) {
    const db = await new Promise(ok => { const r = indexedDB.open(d.name); r.onsuccess = () => ok(r.result); });
    const v = await new Promise(ok => {
      const r = db.transaction('items').objectStore('items').get(uri);
      r.onsuccess = () => ok(r.result); r.onerror = () => ok(null); });
    db.close();
    if (v && v.item && v.item.name === name) return true;
  }
  return false;
}"""


async def launch(pw, engine, profile, workers="allow"):
    kind = getattr(pw, engine)
    args = ["--no-sandbox"] if engine == "chromium" else []
    ctx = await kind.launch_persistent_context(
        profile, args=args, viewport={"width": 390, "height": 844}, service_workers=workers)
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    return ctx, page


async def status(page):
    return (await page.locator("#carry-status").text_content() or "").strip()


async def wait_synced(page, newer_than=None, ms=40000):
    """The status line says synced, and (when asked) a different time than before."""
    for _ in range(ms // 250):
        s = await status(page)
        if SYNCED.search(s) and s != newer_than:
            return s
        await page.wait_for_timeout(250)
    raise AssertionError(f"never synced; status {await status(page)!r}")


async def view_h1(page):
    await page.wait_for_selector("#carry-view:not([hidden]) h1", timeout=15000)
    return (await page.locator("#carry-view h1").first.text_content()).strip()


async def shot(p, n):
    try:
        await p.screenshot(path=f"{OUT}/carry-{ENGINE}-{n}.png", full_page=True)
    except Exception as exc:   # a closed page must not hide the failure before it
        print(f"  {ENGINE} no screenshot {n}: {str(exc)[:120]}")


async def signed_in(p, where):
    """Chromium's profile in the playwright image comes back from a relaunch
    with no cookies (0 on every later phase, 2026-11-01), WebKit's with its
    session. A copy is per account, not per session, so signing in again is
    the honest repair, and the same account opens the same copy. HMC's token is the only
    way in (hmtrip#182), so "signing in" is a fresh `hm_access` cookie."""
    await p.context.add_cookies([shot_auth.cookie(BASE)])
    await p.goto(where, wait_until="networkidle")


async def sync(p, bad):
    await signed_in(p, BASE + "/login")
    await p.goto(f"{BASE}/?trip={TRIP}", wait_until="networkidle")
    await p.click(".acct>summary")
    await p.click('[data-open="offlinemode"]', timeout=15000)
    await p.check("#carry-keep")
    first = await wait_synced(p)
    await p.evaluate("() => navigator.serviceWorker.ready")
    names = await p.evaluate("""() => [...document.querySelectorAll('.tabs a[href*="?trip="]')]
        .map(a => a.textContent.trim()).filter(Boolean)""")
    name = (await p.locator(".tabs .on").first.text_content()).strip()
    json.dump({"name": name, "expect": name, "names": names}, open(STATE, "w"))
    print(f"  {ENGINE} sync: {first!r}; trip {name!r}")
    await shot(p, "sync")


async def offline(p, bad):
    st = json.load(open(STATE))
    tag = "renamed" if st["expect"] != st["name"] else "offline"
    try:
        where = f"{BASE}/offline?trip={TRIP}" if DIRECT else f"{BASE}/?trip={TRIP}"
        await p.goto(where, wait_until="load", timeout=20000)
        got = await view_h1(p)
        if got != st["expect"]:
            bad.append(f"offline /?trip={TRIP} drew {got!r}, wanted {st['expect']!r}")
        await shot(p, f"{tag}-trip")
        if tag == "renamed":
            print(f"  {ENGINE} offline after the rename: {got!r}")
            return
        recs = p.locator('#carry-view a.hit[href^="#/record/"]')
        n = await recs.count()
        if n < 2:
            bad.append(f"the trip offline lists {n} records")
        await recs.first.click()
        await p.wait_for_selector("#carry-view .carry-kv dt", timeout=5000)
        await shot(p, "offline-record")
        await p.evaluate("() => { location.hash = '#/'; }")
        await p.wait_for_selector("#carry-view .carry-search", timeout=5000)
        listed = await p.locator("#carry-view a.hit").all_text_contents()
        if not all(any(n_ in t for t in listed) for n_ in st["names"]):
            bad.append(f"the trip list offline is {listed!r}, the strip had {st['names']!r}")
        await p.fill("#carry-view .carry-search", TERM)
        await p.wait_for_timeout(300)
        hits = await p.locator("#carry-view a.hit").all_text_contents()
        if not any(TERM in h for h in hits):
            bad.append(f"searching {TERM!r} offline found {hits!r}")
        await shot(p, "offline-search")
        await p.evaluate(f"() => {{ location.hash = '#/document/{DOC}'; }}")
        await p.wait_for_selector("#carry-view img.carry-page", timeout=5000)
        await p.wait_for_function(
            "() => [...document.querySelectorAll('#carry-view img.carry-page')]"
            ".every(i => i.complete && i.naturalWidth > 0)", timeout=5000)
        await shot(p, "offline-document")
        took = await take_away(p, bad)
        print(f"  {ENGINE} offline: trip {got!r}, {n} records, {len(listed)} trips listed, "
              f"search {len(hits)} hits, document pages drawn, {took}")
    except Exception as exc:
        bad.append(f"offline: {str(exc)[:200]}")
        await shot(p, f"{tag}-failed")


# The bytes the device holds for a carried path: its size, 0 when absent.
HELD = """async (path) => {
  const dbs = (await indexedDB.databases()).filter(d => d.name.includes(':carry:'));
  for (const d of dbs) {
    const db = await new Promise(ok => { const r = indexedDB.open(d.name); r.onsuccess = () => ok(r.result); });
    const f = await new Promise(ok => {
      const r = db.transaction('files').objectStore('files').get(path);
      r.onsuccess = () => ok(r.result); r.onerror = () => ok(null); });
    db.close();
    if (f && f.blob) return f.blob.size;
  }
  return 0;
}"""

DRAWN = "(sel) => [...document.querySelectorAll(sel)].length > 0 && " \
        "[...document.querySelectorAll(sel)].every(i => i.complete && i.naturalWidth > 0)"


async def take_away(p, bad):
    """hmtrip#137: the map, the trip's exports and the Passes page, from the device.
    The trip under test has a place and a pass (the docstring's instance)."""
    await p.evaluate(f"() => {{ location.hash = '#/trip/{TRIP}'; }}")
    await p.wait_for_selector("#carry-view .carry-take", timeout=5000)
    try:
        await p.wait_for_function(DRAWN, arg="#carry-view .carry-map img", timeout=5000)
    except Exception:
        bad.append("the trip map is not drawn offline")
    for path in (f"kit?trip={TRIP}", f"calendar?trip={TRIP}", f"map?trip={TRIP}"):
        if not await p.evaluate(HELD, path):
            bad.append(f"{path} is not held on the device")
    links = await p.locator("#carry-view .carry-take a[href]").count()
    if links < 3:
        bad.append(f"the trip offers {links} exports offline, wanted kit, calendar and passes")
    await shot(p, "offline-take")
    # Chromium, the origin down: the page's own Passes URL opens the carried one.
    where = f"{BASE}/offline#/passes/{TRIP}" if DIRECT else f"{BASE}/passes?trip={TRIP}"
    await p.goto(where, wait_until="load", timeout=20000)
    await p.wait_for_selector("#carry-view .passes", timeout=5000)
    cards = await p.locator("#carry-view .pass").count()
    if not cards:
        bad.append("the Passes page offline draws no card")
    try:
        await p.wait_for_function(DRAWN, arg="#carry-view img.pass-code", timeout=5000)
    except Exception:
        bad.append("a pass barcode is not drawn offline")
    wallet = await p.locator("#carry-view .pass a.wallet[href]").count()
    if wallet != cards:
        bad.append(f"{wallet} of {cards} passes offer Wallet offline")
    await shot(p, "offline-passes")
    return f"map drawn, {links} exports, {cards} passes"


async def change(p, bad):
    st = json.load(open(STATE))
    renamed = st["name"] + " (renamed)"
    await signed_in(p, f"{BASE}/?trip={TRIP}")
    r = await p.request.patch(f"{BASE}/api/hm/trips/{TRIP}", data={"name": renamed},
                              headers={"Origin": BASE})
    if r.status != 200:
        bad.append(f"rename answered {r.status}")
    # The status line has minute resolution, so the commit is read from the
    # store itself: the copy's trip carries the new name.
    await p.evaluate("() => window.dispatchEvent(new Event('online'))")
    # Polled with evaluate: wait_for_function takes the Promise an async
    # predicate returns as truthy, and passed on a copy that never changed.
    for _ in range(60):
        if await p.evaluate(STORED, [f"hm://hmtrip/trip/{TRIP}", renamed]) is True:
            print(f"  {ENGINE} change: the copy took {renamed!r}")
            break
        await p.wait_for_timeout(500)
    else:
        bad.append("the rename never reached the stored copy")
    st["expect"] = renamed
    json.dump(st, open(STATE, "w"))


async def hang(p, bad):
    """hmtrip#137: a sync request that is never answered. The walk gives up at its
    deadline and says so, and the next walk runs once the link answers again.
    Routed in the page, which reaches api/ (the worker leaves it alone): Chromium."""
    await signed_in(p, f"{BASE}/?trip={TRIP}")
    # When the page aborts a request this route is holding, the playwright
    # image's Chromium drops the session cookie with it: present at 26 s of the
    # stall, gone at the 30 s deadline, no deletion sent by the server, nothing
    # in carry.js able to touch an HttpOnly cookie (probed 2026-11-05). So the
    # jar is put back before the recovery, without a reload, which would hand
    # the walk a fresh page and hide whether the stalled one let go of its lock.
    jar = await p.context.cookies()
    held = []
    async def stall(route):
        held.append(route)          # never answered: the request hangs
    await p.route("**/api/hm/sync*", stall)
    await p.evaluate("() => window.dispatchEvent(new Event('online'))")
    for _ in range(40):
        if held:
            break
        await p.wait_for_timeout(250)
    if not held:
        bad.append("hang: no walk started")
        return
    t0 = asyncio.get_event_loop().time()
    for _ in range(200):
        if OFFLINE.search(await status(p)):
            break
        await p.wait_for_timeout(250)
    else:
        bad.append(f"hang: the walk never gave up; status {await status(p)!r}")
    waited = asyncio.get_event_loop().time() - t0
    await p.unroute("**/api/hm/sync*")
    for r in held:
        try:
            await r.abort()
        except Exception:
            pass
    gave = await status(p)
    await p.context.add_cookies(jar)
    try:
        async with p.expect_response(lambda r: "/api/hm/sync" in r.url and r.status == 200, timeout=20000):
            await p.evaluate("() => window.dispatchEvent(new Event('online'))")
        await wait_synced(p)
    except Exception as exc:
        bad.append(f"hang: no walk after the link answered again ({str(exc)[:80]}); status {await status(p)!r}")
    await shot(p, "hang-recovered")
    print(f"  {ENGINE} hang: gave up after {waited:.0f}s saying {gave!r}, then {await status(p)!r}")


# The outbox as stored: [state, status] per operation, in send order.
OUTBOX = """async () => {
  const dbs = (await indexedDB.databases()).filter(d => d.name.includes(':carry:'));
  const out = [];
  for (const d of dbs) {
    const db = await new Promise(ok => { const r = indexedDB.open(d.name); r.onsuccess = () => ok(r.result); });
    if (!db.objectStoreNames.contains('outbox')) { db.close(); continue; }
    const all = await new Promise(ok => {
      const r = db.transaction('outbox').objectStore('outbox').getAll();
      r.onsuccess = () => ok(r.result); r.onerror = () => ok([]); });
    db.close();
    all.forEach(o => out.push([o.state, o.error ? o.error.status : null]));
  }
  return out;
}"""

# The staged files the outbox holds: [stage id, name] per file, in send order.
STAGES = """async () => {
  const dbs = (await indexedDB.databases()).filter(d => d.name.includes(':carry:'));
  const out = [];
  for (const d of dbs) {
    const db = await new Promise(ok => { const r = indexedDB.open(d.name); r.onsuccess = () => ok(r.result); });
    if (!db.objectStoreNames.contains('outbox')) { db.close(); continue; }
    const all = await new Promise(ok => {
      const r = db.transaction('outbox').objectStore('outbox').getAll();
      r.onsuccess = () => ok(r.result); r.onerror = () => ok([]); });
    db.close();
    all.forEach(o => (o.stages || []).forEach(st => out.push([st.id, st.name])));
  }
  return out;
}"""


def pdf(path, words):
    """A one-page PDF holding `words`: a fresh run's bytes, so the content-addressed
    store files it as a new document."""
    text = f"BT /F1 18 Tf 72 720 Td ({words}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    open(path, "wb").write(out)
    return path


# An item of the committed copy, as stored.
ITEM = """async (uri) => {
  const dbs = (await indexedDB.databases()).filter(d => d.name.includes(':carry:'));
  for (const d of dbs) {
    const db = await new Promise(ok => { const r = indexedDB.open(d.name); r.onsuccess = () => ok(r.result); });
    const v = await new Promise(ok => {
      const r = db.transaction('items').objectStore('items').get(uri);
      r.onsuccess = () => ok(r.result); r.onerror = () => ok(null); });
    db.close();
    if (v) return v.item;
  }
  return null;
}"""


async def jget(p, path, **params):
    return await (await p.request.get(BASE + path, params=params)).json()


async def act(p, button, values):
    """Click one of the view's action buttons and save its form."""
    await p.locator("#carry-view .carry-actions button", has_text=button).first.click()
    form = p.locator("#carry-view form.carry-form")
    for key, value in values.items():
        box = form.locator(f"[name={key}]") if key != "*" else form.locator("input[type=text]").first
        if await box.get_attribute("type") == "file":
            await box.set_input_files(value)
        else:
            await box.fill(value)
    await form.locator("button[type=submit]").click()
    # The redraw after the store: the form goes and "saved" is said.
    await form.wait_for(state="detached", timeout=5000)
    await p.wait_for_selector("#carry-view .carry-saved", timeout=5000)


async def write(p, bad):
    st = json.load(open(STATE))
    run = str(int(asyncio.get_running_loop().time() * 1000) % 10**8)
    st.update(note=f"Offline note {run}", booked=f"Offline museum {run}",
              booked_note=f"On the new booking {run}", edit=f"OFF-{run}", server=f"SRV-{run}",
              told=f"Dinner at Plov Centre at 19:00 {run}")
    added = pdf(f"{OUT}/added-{ENGINE}-{run}.pdf", f"Added offline {run}")
    told = pdf(f"{OUT}/told-{ENGINE}-{run}.pdf", f"Told offline {run}")
    try:
        where = f"{BASE}/offline?trip={TRIP}" if DIRECT else f"{BASE}/?trip={TRIP}"
        await p.goto(where, wait_until="networkidle", timeout=20000)
        await view_h1(p)

        async def add_files():
            await act(p, "Add documents", {"files": added})
            await act(p, "Tell the AI", {"text": st["told"], "file": told})
            st["stages"] = await p.evaluate(STAGES)
        if DIRECT:
            # The test WebKit fails every read of a picked file once its offline
            # switch has been on, even after it is turned off again ("The I/O
            # read operation failed", probed 2026-11-05); a file on the device is
            # no network read, and Safari has no such switch. So WebKit adds its
            # files first, online but signed out, so every send answers 401 and
            # waits (its route does not catch a multipart PUT, probed the same
            # day: "Add documents" reached the server), then goes offline and
            # gets its session back.
            jar = await p.context.cookies()
            await p.context.clear_cookies()
            await add_files()
            await p.context.set_offline(True)
            await p.context.add_cookies(jar)
            if await p.evaluate("navigator.onLine"):
                bad.append("write: the browser still says it is online")
        await act(p, "Add a note", {"body": st["note"]})
        if st["note"] not in await p.locator("#carry-view").text_content():
            bad.append("the offline note is not drawn on the trip")
        await act(p, "Add an activity", {"place": st["booked"]})
        new = p.locator('#carry-view a.hit[href^="#/record/local:"]', has_text=st["booked"])
        if await new.count() != 1:
            bad.append("the offline booking is not in the itinerary")
        await new.first.click()
        await view_h1(p)
        await act(p, "Add a note", {"body": st["booked_note"]})
        await p.evaluate(f"() => {{ location.hash = '#/trip/{TRIP}'; }}")
        await view_h1(p)
        href = await p.locator('#carry-view a.hit[href^="#/record/"]:not([href*="local:"])').first.get_attribute("href")
        st["record"] = href.rsplit("/", 1)[1]
        item = await p.evaluate(ITEM, f"hm://hmtrip/record/{st['record']}")
        st["type"] = item["type"]
        await p.evaluate(f"() => {{ location.hash = '{href}'; }}")
        await view_h1(p)
        await act(p, "Edit", {"remark": st["edit"]})
        await shot(p, "write-record")
        if not DIRECT:
            await p.evaluate(f"() => {{ location.hash = '#/trip/{TRIP}'; }}")
            await view_h1(p)
            await add_files()
        if ENGINE == "webkit" and await p.evaluate("() => window.__alerted"):
            bad.append(f"write: the page alerted {await p.evaluate('() => window.__alerted')!r}")
        names = sorted(n for _, n in st["stages"])
        if names != sorted([os.path.basename(added), os.path.basename(told)]):
            bad.append(f"the outbox holds the staged files {names!r}")
        await p.evaluate("() => { location.hash = '#/outbox'; }")
        await p.wait_for_selector("#carry-view .carry-op", timeout=5000)
        n = await p.locator("#carry-view .carry-op").count()
        if n != 6:
            bad.append(f"the outbox lists {n} operations, wanted 6")
        listed = await p.locator("#carry-view").text_content()
        if os.path.basename(added) not in listed or os.path.basename(told) not in listed:
            bad.append("the outbox does not name the files it will send")
        await shot(p, "write-outbox")
        print(f"  {ENGINE} write: 6 operations queued offline, record {st['record']} ({st['type']}) edited, "
              f"{len(st['stages'])} files staged on the device")
    except Exception as exc:
        said = await p.evaluate("() => window.__alerted || []") if ENGINE == "webkit" else []
        bad.append(f"write: {str(exc)[:200]} {said!r}")
        await shot(p, "write-failed")
    json.dump(st, open(STATE, "w"))


async def send(p, bad):
    st = json.load(open(STATE))
    # Signed in through the context's request, so no page loads carry.js yet.
    await p.context.add_cookies([shot_auth.cookie(BASE)])
    r = await p.request.patch(f"{BASE}/api/hm/records/{st['record']}/{st['type']}",
                              data={"remark": st["server"]})
    if r.status != 200:
        bad.append(f"the server's own edit answered {r.status}")
    lost = []

    async def lose(route):
        if not lost and route.request.method == "POST":
            lost.append(await route.fetch())   # it lands on the server ...
            await route.abort()                # ... and its answer never arrives
        else:
            await route.continue_()
    await p.route(re.compile(r".*/api/hm/trips/\d+/records/[a-z]+$"), lose)
    lost_put = []

    async def lose_put(route):
        if not lost_put and route.request.method == "PUT":
            lost_put.append(await route.fetch())
            await route.abort()
        else:
            await route.continue_()
    await p.route(re.compile(r".*/api/hm/stage/[0-9a-f-]+$"), lose_put)
    held = [ENGINE == "chromium"]    # nothing is sent until sign-out has been tried

    async def hold(route):
        if held[0] and route.request.method != "GET":
            await route.abort()
        else:
            await route.fallback()
    await p.route(re.compile(r".*/api/hm/.*"), hold)
    docs_before = {d["id"] for d in (await jget(p, "/api/hm/documents", trip=TRIP, limit="200"))["items"]}
    try:
        await p.goto(f"{BASE}/?trip={TRIP}", wait_until="networkidle")
        if "/_hmc/login" in p.url:
            bad.append("send: not signed in")
            return
        if held[0]:
            # Sign-out asks while a change waits; answered no, nothing is wiped.
            asked = []

            async def answer(d):
                asked.append(d.message)
                await d.dismiss()
            p.once("dialog", answer)
            await p.evaluate("() => document.querySelector('form[action$=\"/logout\"]').requestSubmit()")
            await p.wait_for_timeout(1000)
            if not asked or "/_hmc/login" in p.url or len(await p.evaluate(OUTBOX)) != 6:
                bad.append(f"sign-out with changes waiting did not ask first ({asked!r})")
            held[0] = False
        for _ in range(40):
            box = await p.evaluate(OUTBOX)
            if box == []:
                break
            await p.evaluate("() => window.dispatchEvent(new Event('online'))")
            await p.wait_for_timeout(1000)
        else:
            bad.append(f"the outbox never emptied: {box!r}")
        # WebKit's page is controlled by the worker its profile registered in
        # the sync phase, `block` or not, so the route never sees the create:
        # the lost answer is Chromium's step (tests/test_sync.py pins the repeat).
        if ENGINE == "chromium" and len(lost) != 1:
            bad.append(f"the create's answer was lost {len(lost)} times, wanted once")
        got = (await jget(p, "/api/hm/records", trip=TRIP, q=st["booked"]))["items"]
        if len(got) != 1:
            bad.append(f"the server holds {len(got)} bookings named {st['booked']!r}, wanted 1")
        else:
            notes = (await jget(p, "/api/hm/notes", record=got[0]["id"]))["items"]
            if [n["body"] for n in notes] != [st["booked_note"]]:
                bad.append(f"the new booking's notes are {notes!r}")
        tnotes = (await jget(p, "/api/hm/notes", trip=TRIP, q=st["note"]))["items"]
        if len(tnotes) != 1:
            bad.append(f"the trip note is on the server {len(tnotes)} times")
        # Each staged file: attached, to its own new document of the trip, once.
        if ENGINE == "chromium" and len(lost_put) != 1:
            bad.append(f"a stage PUT's answer was lost {len(lost_put)} times, wanted once")
        attached = []
        for sid, name in st["stages"]:
            got = await jget(p, f"/api/hm/stage/{sid}")
            attached.append(got.get("attached"))
            if not got.get("attached"):
                bad.append(f"the stage of {name} is {got!r}, wanted attached")
        docs_after = {d["id"] for d in (await jget(p, "/api/hm/documents", trip=TRIP, limit="200"))["items"]}
        new = docs_after - docs_before
        if len(set(attached)) != len(st["stages"]) or len(new) != len(st["stages"]):
            bad.append(f"stages attached to {attached!r}; new documents of the trip {sorted(new)!r}")
        told = (await jget(p, "/api/hm/notes", trip=TRIP, q=st["told"]))["items"]
        if len(told) != 1:
            bad.append(f"the words told to the AI are on the server {len(told)} times")
        rec = await jget(p, f"/api/hm/records/{st['record']}")
        if rec.get("remark") != st["edit"]:
            bad.append(f"the record's remark is {rec.get('remark')!r}, wanted {st['edit']!r}")
        await shot(p, "send-done")
        print(f"  {ENGINE} send: one booking with its note, the trip note, {len(new)} new documents from "
              f"{len(st['stages'])} staged files (stage answer lost {len(lost_put)}), the edit landed over the server's")
    except Exception as exc:
        bad.append(f"send: {str(exc)[:200]}")
        await shot(p, "send-failed")


async def signout(p, bad):
    st = json.load(open(STATE))
    await signed_in(p, f"{BASE}/?trip={TRIP}")
    await p.request.patch(f"{BASE}/api/hm/trips/{TRIP}", data={"name": st["name"]},
                          headers={"Origin": BASE})
    # Whatever is still waiting may go: this phase is about what is left after.
    p.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
    await p.evaluate("() => { window.__answer = true; }")
    async with p.expect_navigation():
        await p.evaluate("() => document.querySelector('form[action$=\"/logout\"]').requestSubmit()")
    await p.wait_for_timeout(1000)
    left = await p.evaluate("""async () => indexedDB.databases
        ? (await indexedDB.databases()).map(d => d.name).filter(n => n.includes(':carry:'))
        : ['indexedDB.databases() missing']""")
    if left:
        bad.append(f"after sign-out the device still holds {left!r}")
    print(f"  {ENGINE} signout: carried databases left {left!r}")


async def main():
    bad = []
    async with async_playwright() as pw:
        # WebKit's write phase cuts the network with the browser's switch once
        # /offline is drawn, which reaches only a page no worker controls
        # (found 2026-11-01: routed and worker-served, the "offline" writes
        # reached the server).
        blocked = MODE == "write" and DIRECT
        ctx, p = await launch(pw, ENGINE, PROFILE, "block" if blocked else "allow")
        print(f"  {ENGINE} {MODE}: starts with {len(await ctx.cookies())} cookies")
        if ENGINE == "webkit":
            # WebKit in the playwright image segfaults (exit 139) on any JS
            # dialog in a persistent context, answered or not (probed
            # 2026-11-01); Safari does not. So WebKit's confirm() is a stub that
            # records the question and answers `__answer` (no by default); the
            # real dialog is driven in Chromium.
            await ctx.add_init_script(
                "window.__asked = []; window.confirm = m => (window.__asked.push(m), window.__answer === true);"
                "window.__alerted = []; window.alert = m => { window.__alerted.push(m); };")
        await {"sync": sync, "offline": offline, "change": change, "hang": hang, "write": write,
               "send": send, "signout": signout}[MODE](p, bad)
        await ctx.close()
    for b in bad:
        print("  !!", ENGINE, MODE, b)
    sys.exit(1 if bad else 0)

asyncio.run(main())
