/* hm connection light — v3 (2026-08-22)
 * CANONICAL COPY: hmkit/ui/netdot.js. Vendored byte-identical; `tools/design-check`
 * compares them. Never edit a vendored copy.
 *
 * Framework-free on purpose. hmtrip emits its scripts from Python strings and hmtree
 * builds with Vite, so a plain ES module with one export is the only thing both can
 * consume. In React, call mount() from an effect and call the returned stop() on
 * cleanup; everywhere else call it once after DOM ready.
 *
 *   import { mount } from './netdot.js'
 *   const stop = mount()                        // defaults are the house behaviour
 *   const stop = mount({ el, ping: '/ping', labels: { offline: '…', rtt: '…' } })
 *
 * Markup it expects — one empty element, nothing inside it:
 *   <div id="netdot" class="netdot" hidden></div>
 *
 * IT BUILDS ITS OWN GLYPH. That is the v2 change, and it is the point: v1 shipped
 * the behaviour and left every app to supply the look, so hmtrip drew a wifi icon
 * plus a dot plus a readout and hmtree drew a bare coloured dot. Both matched the
 * contract, both were "vendored", and they looked nothing like each other on the
 * same phone — which is the exact confusion this file exists to prevent. A shared
 * piece owns its markup and its stylesheet (ui/netdot.css) as well as its
 * behaviour, or the apps diverge in the one dimension nobody is diffing.
 *
 * WHAT IT IS: a wifi glyph that changes COLOUR, crossed out when the link is gone.
 * No dot, no readout — the numbers are in title/aria-label for the once a year
 * somebody wants them. A colour and a familiar shape answer "is it me or the
 * wifi"; "75 ms · 7.7 Mbit/s" is a number nobody acts on and it costs the corner
 * of the screen it sits in.
 *
 * Any extra class on the element (placement, variant) is preserved. PLACEMENT IS
 * THE APP'S — the corner that is free differs per app, and this file must never
 * position itself.
 *
 * WHY IT EXISTS: on hotel wifi and mobile data through a tunnel, "nothing is
 * happening" and "the network is gone" look identical, and the failure that bites —
 * an upload cut at the edge's timeout — is one a person could have predicted from a
 * bad link.
 */

/* House thresholds, shared deliberately: two apps on the same phone reporting the
 * same link differently makes both untrustworthy. Derived from hmtrip's slowest
 * operation — past a second, the edge's ~100s limit starts to matter for a photo
 * upload. Deviate only if this app's slowest operation is materially different, and
 * then record the measurement. See design/webapp.md §6. */
const GOOD = 300;
const FAIR = 1000;

/* 64 KB: too small to measure a fast link accurately, and quite enough to tell a
 * usable one from a crawling one — which is the only question being asked. */
const SAMPLE_BYTES = 65536;
const EVERY = 30000;

/* EVERY PROBE HAS A DEADLINE, and this is the whole reason v3 exists.
 *
 * A network that DROPS packets never rejects. There is no RST, no ICMP, no DNS
 * failure — fetch() simply sits there, so `.catch()` never runs and the light
 * never turns red. On the day a Spanish ISP null-routed the Cloudflare range
 * these apps are published on, the honest report would have been "no link";
 * what the light actually did was keep showing the last good answer, or stay
 * hidden if it had never had one. A status light that cannot report the outage
 * it exists for is worse than no light.
 *
 * 5s: a probe answering in under 300ms on a healthy link is not going to
 * arrive at six. It must also stay well under EVERY, or a stalled probe is
 * still pending when the next one starts and they pile up.
 *
 * The sample gets longer — it is 64 KB, not a ping — but it gets one, because
 * a fire-and-forget request that never settles is a leak every 30 seconds. */
const DEADLINE = 5000;
const SAMPLE_DEADLINE = 15000;

/* AbortController rather than Promise.race: racing leaves the original request
 * running with nobody listening, and on a hung link that is exactly the
 * request you want cancelled. Aborting also makes fetch REJECT, so the
 * existing catch handles it and there is no second failure path to keep in
 * step. */
function fetchWithin(url, ms, opts = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  return fetch(url, { ...opts, signal: ctl.signal })
    .finally(() => clearTimeout(timer));
}

/* Mutually exclusive state classes. Anything else on the element — a placement
 * modifier such as `left`, a size variant — belongs to the app and must survive. */
const STATES = ['good', 'fair', 'poor', 'bad'];

/* The glyph, inline so the module is one file with nothing to fetch — a light
 * that has to load an icon before it can report a bad link has misunderstood its
 * job. Two paths, one shown at a time by ui/netdot.css: the fan, and the fan
 * struck through for "no link at all". `currentColor` is what lets the state
 * class do the colouring in CSS rather than here. */
const WIFI = 'M12 18.5a1.6 1.6 0 1 0 0 3.2 1.6 1.6 0 0 0 0-3.2zm0-4.6c-1.6 0-3 .6-4.1 1.6l1.6 1.6c.7-.6 1.6-1 2.5-1s1.8.4 2.5 1l1.6-1.6a6 6 0 0 0-4.1-1.6zm0-4.6c-2.8 0-5.4 1.1-7.3 2.9l1.6 1.6A8 8 0 0 1 12 11.6c2.2 0 4.2.8 5.7 2.2l1.6-1.6A10.4 10.4 0 0 0 12 9.3zm0-4.6c-4.1 0-7.8 1.6-10.5 4.2l1.6 1.6A12.8 12.8 0 0 1 12 7c3.4 0 6.6 1.3 8.9 3.5l1.6-1.6A14.9 14.9 0 0 0 12 4.7z';
const WIFI_OFF = 'M2.1 3.5 3.5 2.1l18.4 18.4-1.4 1.4-4.2-4.2a1.6 1.6 0 1 1-2.7-1.2l-2-2c-.9.1-1.7.5-2.3 1.1l-1.6-1.6a6 6 0 0 1 2.3-1.4L8.3 9.7a10.4 10.4 0 0 0-3.6 2.1L3.1 10.2c1.2-1.1 2.6-2 4.1-2.6L5.7 6.1c-1.5.7-2.9 1.6-4.1 2.8L0 7.3c1.2-1.2 2.6-2.2 4.1-3L2.1 3.5zm9.9 1.2c4.1 0 7.8 1.6 10.5 4.2l-1.6 1.6A12.8 12.8 0 0 0 12 7c-.6 0-1.2 0-1.8.1L8.6 5.5c1.1-.5 2.2-.8 3.4-.8z';
const svg = (d) =>
  `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">`
  + `<path fill="currentColor" d="${d}"/></svg>`;
const GLYPH = `<span class="net-on">${svg(WIFI)}</span>`
            + `<span class="net-off">${svg(WIFI_OFF)}</span>`;

export function mount(opts = {}) {
  const el = opts.el || document.getElementById('netdot');
  if (!el || typeof fetch !== 'function') return () => {};

  const ping = opts.ping || '/ping';
  // Built here, once, rather than asked of the page: markup that each app writes
  // for itself is markup that drifts, which is what v1 proved.
  if (!el.querySelector('.net-on')) el.innerHTML = GLYPH;
  // Labels come from the app's own translations; the data-* attributes are how a
  // server-rendered page hands them over without a second request.
  const text = {
    offline: opts.labels?.offline || el.dataset.offline || 'offline',
    rtt: opts.labels?.rtt || el.dataset.rtt || 'ping',
  };

  let downlink = null;
  let timer = null;

  const show = (cls, msg) => {
    // Hidden until the first real answer: a permanently grey light claiming to know
    // something is worse than no light, and with JS off this element stays empty.
    el.hidden = false;
    // classList, NOT `el.className = …`. An assignment wipes whatever placement or
    // variant class the app put in its own markup — `netdot left` was correct for
    // one frame and then jumped to the default corner and stayed there, which is
    // the kind of thing you see land correctly, look away, and never catch again.
    // (hmtree, 2026-08-21. `tools/netdot-check.mjs` asserts it.)
    el.classList.remove(...STATES);
    el.classList.add('netdot', cls);
    el.title = msg;
    // The detail lives ONLY here — there is no visible readout — so the
    // accessible name is not optional: without it the glyph is unreachable.
    el.setAttribute('aria-label', msg);
  };

  const sample = () => {
    const start = performance.now();
    fetchWithin(`${ping}?bytes=${SAMPLE_BYTES}&${start}`, SAMPLE_DEADLINE,
                { cache: 'no-store', credentials: 'omit' })
      .then((r) => r.arrayBuffer())
      .then((buf) => {
        const secs = (performance.now() - start) / 1000;
        if (secs > 0) downlink = (buf.byteLength * 8) / 1e6 / secs;
      })
      .catch(() => {});
  };

  const measure = () => {
    if (!navigator.onLine) return show('bad', text.offline);
    const start = performance.now();
    fetchWithin(`${ping}?${start}`, DEADLINE, { cache: 'no-store', credentials: 'omit' })
      .then((r) => { if (!r.ok) throw new Error('bad'); return r.arrayBuffer(); })
      .then(() => {
        const rtt = Math.round(performance.now() - start);
        const cls = rtt < GOOD ? 'good' : rtt < FAIR ? 'fair' : 'poor';
        let msg = `${text.rtt} ${rtt} ms`;
        if (downlink) msg += ` · ${downlink.toFixed(1)} Mbit/s`;
        show(cls, msg);
        if (rtt < FAIR && downlink === null) sample();
      })
      .catch(() => show('bad', text.offline));
  };

  // Cheap on purpose: one small request every 30s while the tab is visible, paused
  // when it is not, plus the events that mean the answer just changed.
  const tick = () => { if (document.visibilityState === 'visible') measure(); };
  const onVis = () => tick();
  window.addEventListener('online', tick);
  window.addEventListener('offline', tick);
  document.addEventListener('visibilitychange', onVis);
  tick();
  timer = setInterval(tick, EVERY);

  return function stop() {
    clearInterval(timer);
    window.removeEventListener('online', tick);
    window.removeEventListener('offline', tick);
    document.removeEventListener('visibilitychange', onVis);
  };
}

/* SERVER SIDE — two requirements, both of which have bitten:
 *
 *  1. `GET /ping` is unauthenticated and content-free, and caps `bytes` at 64 KB.
 *     Unauthenticated because the light must work on the login page; capped because
 *     an uncapped byte parameter is a free amplifier.
 *  2. THE SERVICE WORKER MUST BYPASS IT EXPLICITLY. A cached answer reports a
 *     perfect link with the cable out.
 */
