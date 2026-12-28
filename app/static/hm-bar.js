/* <hm-bar> — the app switcher of a managed app (2026-09-25)
 * CANONICAL COPY: hmkit/ui/hm-bar.js (+ hm-bar.css). Vendored byte-identical;
 * `tools/design-check` compares them. Never edit a vendored copy.
 *
 *   <link rel="stylesheet" href="hm-bar.css">
 *   <script type="module" src="hm-bar.js"></script>
 *   <hm-bar></hm-bar>                      first thing in <body>
 *   <div class="toolbar" data-hm-bar-slot="icon-btn">   the app's own first controls
 *
 * WITHOUT HMC IT DRAWS NOTHING. It asks HMC for the app list; if nothing answers
 * at /_hmc/ (a local run, a test server) the element hides itself and stops. So an
 * app ships it unconditionally and never needs a flag of its own, which is one flag
 * fewer to drift from the truth (an app runs only under HMC, governance.md).
 *
 * WHY LINKS AND NOT A SHELL: every app is mounted at hmc.<domain>/<app>/ on one
 * origin, so switching is a same-origin navigation and hm-bar.css turns on
 * cross-document View Transitions; the bar holds still while the page under it
 * changes. iframes were rejected by the operator, micro-frontends because they
 * couple every app's release to HMC's (HMC docs/architecture.md, "One origin").
 *
 * TOKEN REFRESH IS HERE. hm_access lives 15 minutes; hm_refresh has Path=/_hmc/
 * so no app backend ever receives it (HMC docs/architecture.md, "Identity"). This element renews the
 * access cookie in the background, which is the only reason a managed app that
 * has been open for an hour still works. Nothing else in an app should call
 * /_hmc/api/refresh.
 *
 * ONE BUTTON, NOT A BAR. Signed in, it draws only the HMC button, with
 * the connection light on its corner, as the first control of the app's own toolbar (the element
 * marked `data-hm-bar-slot`); a page without one gets the button in a row of its own. It was a
 * row of its own above every app (HMC#61, 5.23.0): on a phone that is a second toolbar.
 *
 * THE BUTTON GOES HOME ("in any app clicking on HMC top left shall just
 * bring to the home page, no side panel"). It is a plain link to HMC's home, which already lists
 * the apps, search, upload and settings. From 5.24 to 5.76 it opened a drawer (HMC#61) holding
 * the same rows: a second copy of the home page, one tap further from it, and a panel a person
 * had to close to get anywhere else.
 *
 * INSIDE A NATIVE CLIENT IT DRAWS NOTHING (contract §2). A User-Agent with
 * `HMobile/` means the app's own native bar is the chrome; drawn here too, a person saw two
 * headers. The element stays hidden (no space reserved) but keeps renewing the token, since
 * the web view still needs a live hm_access whoever draws the bar.
 *
 * A FORM POST REFRESHES FIRST WHEN THE TOKEN MAY BE OLD. A phone suspends the 10-minute timer,
 * and a tap right after waking races the visibilitychange refresh, so a draft edited for longer
 * than 15 minutes posted with no hm_access and the app answered "sign in through HMC"
 * (HMCrunchy Publish, 2026-11-12). On a same-origin form submit that no handler of the app
 * already took over, with the last refresh older than REFRESH_MS or never made, the submit is
 * held, the token renewed, and the same form submitted again with the same button. A failed
 * refresh still submits: the app's own signed-out page is the honest answer.
 *
 * /_hmc/ is the ONE root-relative prefix a mounted app may use: it is HMC's, on
 * purpose, and mount-check does not flag it. Built with DOM calls, no innerHTML,
 * no inline style: it must pass the same CSP it asks of the app.
 */
const REFRESH_MS = 10 * 60 * 1000;   // well inside the 15-minute token
// THE WORK STRIP (every app shows its reading progress under the menu
// buttons while reading is actually going on). An app that works in the background names its own
// endpoint, `<hm-bar work="api/hm/work">`, resolved against the page; it answers
// {"work": [{"label", "done", "total"}]} (total null when unknown), an empty list when idle. While
// the list has entries a row of labelled bars sits right under the toolbar holding the HMC button
// (design/style.md, "Work has a visible progress bar"). It is drawn in a native client too, where
// the web view's top is under the native bar. Asked often while work runs, rarely while idle.
const WORK_BUSY_MS = 3000, WORK_IDLE_MS = 20000;
const NATIVE = /\bHMobile\//.test(navigator.userAgent);

class HmBar extends HTMLElement {
  connectedCallback() {
    this.hmc = (this.getAttribute('hmc') || '/_hmc/').replace(/\/?$/, '/');
    this.hidden = true;
    this.last = 0;
    this.load();
    if (this.getAttribute('work')) this.work();
    this.onVis = () => {
      if (document.visibilityState === 'visible' && Date.now() - this.last > REFRESH_MS) this.refresh();
    };
    document.addEventListener('visibilitychange', this.onVis);
    // Bubble phase, so an app handler that called preventDefault (and posts itself) is left alone.
    this.passed = new WeakSet();
    this.onSubmit = e => {
      const form = e.target;
      if (!this.live || this.embedded || e.defaultPrevented || !(form instanceof HTMLFormElement)) return;
      if (this.passed.has(form)) { this.passed.delete(form); return; }
      if (this.last && Date.now() - this.last <= REFRESH_MS) return;
      const to = e.submitter && e.submitter.hasAttribute('formaction') ? e.submitter.formAction : form.action;
      if (new URL(to, location.href).origin !== location.origin) return;
      e.preventDefault();
      const by = e.submitter && e.submitter.form === form ? e.submitter : null;
      // Re-enable the button before submitting again: an app's busy handler (hmarchivist app.js) may have
      // disabled it meanwhile, and a disabled submitter's name=value is left out of the form data, so a
      // form whose action is the pressed button's value posted without it (hmarchivist File again, 2026-11-28).
      this.refresh().finally(() => { this.passed.add(form); if (by) by.disabled = false; form.requestSubmit(by); });
    };
    document.addEventListener('submit', this.onSubmit);
  }
  disconnectedCallback() {
    clearInterval(this.timer);
    clearTimeout(this.workTimer);
    if (this.strip) this.strip.remove();
    document.removeEventListener('visibilitychange', this.onVis);
    document.removeEventListener('submit', this.onSubmit);
    if (this.watch) this.watch.disconnect();
    if (this.replace) window.removeEventListener('resize', this.replace);
    if (this.home) this.home.remove();
  }
  async work() {
    let items = this.items || [];
    if (!document.hidden) {
      try {
        const r = await fetch(new URL(this.getAttribute('work'), document.baseURI), { credentials: 'same-origin', cache: 'no-store' });
        const body = r.ok ? await r.json() : null;
        items = Array.isArray(body?.work) ? body.work : [];
      } catch { items = []; }               // unreachable or not JSON: nothing is shown as running
      this.items = items;
      this.drawWork(items);
    }
    if (this.isConnected) this.workTimer = setTimeout(() => this.work(), items.length ? WORK_BUSY_MS : WORK_IDLE_MS);
  }
  drawWork(items) {
    if (!items.length) { if (this.strip) this.strip.remove(); this.strip = null; return; }
    if (!this.strip) {
      this.strip = document.createElement('div');
      this.strip.className = 'hm-work';
      this.strip.setAttribute('role', 'status');
    }
    // Under the row holding the HMC button; an app that re-renders its header loses the strip,
    // so it is placed again on every answer.
    const slot = document.querySelector('[data-hm-bar-slot]');
    const row = slot ? slot.closest('header') || slot : this;
    if (row.nextElementSibling !== this.strip) row.after(this.strip);
    this.strip.replaceChildren(...items.slice(0, 3).map(w => {
      const line = document.createElement('div');
      line.className = 'hm-work__item';
      const known = Number.isFinite(w.total) && w.total > 0, done = Number.isFinite(w.done) ? w.done : 0;
      const label = document.createElement('span');
      label.textContent = String(w.label || 'Working') + (known ? ` · ${done} / ${w.total}` : done ? ` · ${done}` : '');
      const bar = document.createElement('progress');
      bar.setAttribute('aria-label', label.textContent);
      if (known) { bar.max = w.total; bar.value = Math.min(done, w.total); }
      line.append(label, bar);
      return line;
    }));
  }
  async api(path, opts = {}) {
    return fetch(this.hmc + 'api/' + path, { credentials: 'same-origin', ...opts });
  }
  async load() {
    let r;
    try { r = await this.api('apps'); } catch { return; }            // no HMC: a local run
    if (r.status === 401 && await this.refresh()) r = await this.api('apps');
    if (r.status === 401) return this.render([], false);
    if (!r.ok) return;                                                  // 404 etc: no HMC
    // A 200 that is not JSON is no HMC either: an app whose SPA fallback
    // answers every unknown path with its index.html says 200 to /_hmc/api/apps.
    // Unguarded, r.json() rejected and WebKit took the whole app down with it
    // (hmtree's direct address, 2026-10-14).
    let body;
    try { body = await r.json(); } catch { return; }
    const { apps, me } = body || {};
    if (!Array.isArray(apps)) return;
    this.render(apps, true, me);
    this.live = true;                     // HMC is there: a stale-token submit refreshes first
    this.timer = setInterval(() => this.refresh(), REFRESH_MS);
  }
  async refresh() {
    if (this.embedded) return true;
    try {
      const r = await this.api('refresh', { method: 'POST' });
      this.last = Date.now();
      // A native client's web view holds hm_access only and renews it itself (contract 1.9 §4,
      // hmkit#129): its refresh answers 401 while the page works. HMC is down, or the person
      // signed out, only when `me` fails too; otherwise refresh is the embedder's, so stop.
      if (r.status === 401 && (await this.api('me')).ok) {
        this.embedded = true;
        clearInterval(this.timer);
        this.light('ok');
        return true;
      }
      this.light(r.ok ? 'ok' : 'down');
      return r.ok;
    } catch { this.light('down'); return false; }
  }
  light(state) {
    if (this.dot) {
      this.dot.dataset.state = state;
      this.dot.title = state === 'ok' ? 'HMC connected' : 'HMC unreachable';
    }
  }
  render(apps, signedIn, me) {
    if (NATIVE) return;                   // the native bar is the chrome; stay hidden
    const el = (tag, cls, text) => {
      const e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text) e.textContent = text;
      return e;
    };
    const here = location.pathname;
    this.dot = el('span', 'hm-bar__light');
    this.dot.setAttribute('role', 'status');
    if (signedIn) {
      // One link, the light riding on its corner: HMC's home page (see the header).
      const home = el('a', 'hm-bar__home');
      home.href = this.hmc;
      home.setAttribute('aria-label', 'HMC home');
      home.append(el('span', 'hm-bar__label', 'HMC'), this.dot);
      this.home = home;
      this.replaceChildren();
      this.place();
      // A client-rendered app draws (and may redraw or hide) its toolbar after this runs, and a
      // width change can swap which slot is shown: watch for both, at most once a frame.
      let queued = false;
      this.replace = () => {
        if (queued) return;
        queued = true;
        requestAnimationFrame(() => { queued = false; this.place(); });
      };
      this.watch = new MutationObserver(this.replace);
      this.watch.observe(document.body, { childList: true, subtree: true, attributes: true,
                                          attributeFilter: ['class', 'hidden', 'style'] });
      window.addEventListener('resize', this.replace);
    } else {
      const nav = el('nav', 'hm-bar');
      nav.setAttribute('aria-label', 'HMC');
      const home = el('a', 'hm-bar__home', 'HMC');
      home.href = this.hmc;
      const login = el('a', 'hm-bar__login', 'Sign in');
      login.href = this.hmc + 'login?next=' + encodeURIComponent(here + location.search);
      nav.append(home, login, this.dot);
      this.replaceChildren(nav);
    }
    this.light('ok');
    this.hidden = false;
  }
  // THE BUTTON GOES INTO THE APP'S OWN TOOLBAR. An app marks the element that holds its first
  // controls with `data-hm-bar-slot`; its value is a class list the button takes on, so it looks
  // like the app's other buttons. The element itself stays first in <body>, where mount-check
  // looks for it and where it renews the token whatever the app draws. A page with no slot (a
  // login page, offline.html) gets the button in a row of its own.
  // SEVERAL SLOTS: the first one that is displayed wins, else the first. hmtrip has a top bar on
  // a phone and a side column from 900px, where that bar is display:none (5.24.1).
  place() {
    const home = this.home;
    const slots = [...document.querySelectorAll('[data-hm-bar-slot]')];
    const slot = slots.find(s => s.getClientRects().length) || slots[0];
    if (slot) {
      if (slot.firstElementChild === home) return;
      if (this.took) home.classList.remove(...this.took);   // the last slot's look
      this.took = slot.dataset.hmBarSlot.split(/\s+/).filter(Boolean);
      home.classList.add(...this.took);
      slot.prepend(home);
      this.dataset.slotted = '';
      if (this.row) { this.row.remove(); this.row = null; }
    } else if (!this.row || home.parentNode !== this.row) {
      if (!this.row) {
        this.row = document.createElement('nav');
        this.row.className = 'hm-bar';
        this.row.setAttribute('aria-label', 'HMC');
        this.prepend(this.row);
      }
      if (this.took) { home.classList.remove(...this.took); this.took = null; }
      this.row.append(home);
      delete this.dataset.slotted;
    }
  }
}
if (!customElements.get('hm-bar')) customElements.define('hm-bar', HmBar);
