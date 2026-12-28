/* The trip map, zoomable (hmtrip 2.36.0): pinch, drag, Ctrl/Cmd+wheel, double tap, and a
   small set of buttons. Plain script, no library, no inline code (CSP script-src
   'self'). Loaded on every page; does nothing where there is no map.

   HOW. The map is an SVG (app/export/mapview.py) and zooming rewrites its
   `viewBox`: a smaller box is a closer view. Pointer Events carry every input, so
   one code path serves a finger, a pen and a mouse. With JavaScript off none of
   this runs and the map is the picture it always was.

   THE GROUND. The carried copy's tiles are one fitted zoom, embedded in the file, so
   they only enlarge (it has no network to fetch finer ones). The trip page's map
   carries data-z, data-ox, data-oy instead (its zoom and origin in the tile grid),
   and ground() asks the app's own tile route for what is in view.

   WHAT STAYS PUT. The marks - stops, labels, arrows, home, attribution - carry
   their own centre in data-* attributes and are scaled by 1/zoom about it, so
   they keep their size on screen while the ground under them grows.

   LIMITS. Never out past the fitted view (zoom 1) and in to data-zoom-max (8).
   With embedded tiles the view is clamped inside the fitted box, since there is no
   ground past it. The trip page's map moves at every zoom, up to one box past each
   edge, so the trip stays within reach.
   A pointer that moved under 6 px is a tap; more is a drag, and the click that
   follows a drag is swallowed. `touch-action: none` is on the map only (class
   hm-zoom, set here), so the page still scrolls from anywhere else.

   The carried copy has the SVG as a file, not markup, and draws it with
   hmMapZoom.fromText(): an allow-list copy built with DOM calls, never parsed
   into the page as markup (carry.js's rule for everything it shows). */
(function () {
  'use strict';
  var SVGNS = 'http://www.w3.org/2000/svg';
  var TAP = 6;           // px: under this a pointer is still a tap
  var DOUBLE_MS = 350;   // two taps this close are a double tap
  var LEG_PAD = 13.5;    // mapview._trim's pad, so a zoomed arrow still stops short of its marker

  function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

  // The tiles in view, under the marks. A few requests at a time: the server may be fetching
  // each from outside. The old zoom's tiles stay until the new ones are there.
  var AT_ONCE = 6, TILE_Z = 19;
  function ground(svg, path) {
    var z0 = Number(svg.getAttribute('data-z'));
    var ox = Number(svg.getAttribute('data-ox')), oy = Number(svg.getAttribute('data-oy'));
    var g = document.createElementNS(SVGNS, 'g'), have = {}, want = {}, queue = [], busy = 0;
    g.setAttribute('class', 'hm-ground');
    svg.insertBefore(g, svg.querySelector('rect').nextSibling);

    function next() {
      while (busy < AT_ONCE && queue.length) {
        var t = queue.shift();
        if (want[t.key] && !(t.key in have)) load(t);
      }
      if (busy) return;
      Object.keys(have).forEach(function (key) {
        if (!want[key]) { if (have[key]) have[key].remove(); delete have[key]; }
      });
    }
    function load(t) {
      var img = document.createElementNS(SVGNS, 'image');
      var done = function (ok) {
        busy--;
        // A tile that did not come is not asked for again until it has left the view.
        if (!ok) { img.remove(); have[t.key] = null; }
        next();
      };
      have[t.key] = img; busy++;
      img.setAttribute('x', t.x * t.size - ox); img.setAttribute('y', t.y * t.size - oy);
      // A hair wider than its cell, or the page shows through between two tiles.
      img.setAttribute('width', t.size * 1.002); img.setAttribute('height', t.size * 1.002);
      img.addEventListener('load', function () { done(true); });
      img.addEventListener('error', function () { done(false); });
      img.setAttribute('href', path + '/' + t.z + '/' + t.col + '/' + t.y);
      g.appendChild(img);
    }
    return function (view, k) {
      var z = clamp(Math.round(z0 + Math.log(k) / Math.LN2), 0, TILE_Z);
      var n = Math.pow(2, z), size = 256 * Math.pow(2, z0 - z);
      var cx = ox + view.x + view.w / 2, cy = oy + view.y + view.h / 2;
      want = {}; queue = [];
      for (var x = Math.floor((ox + view.x) / size); x * size < ox + view.x + view.w; x++) {
        for (var y = Math.max(0, Math.floor((oy + view.y) / size)); y < n && y * size < oy + view.y + view.h; y++) {
          var key = z + '/' + x + '/' + y;
          want[key] = 1;
          if (!(key in have)) {
            queue.push({ key: key, z: z, x: x, y: y, col: ((x % n) + n) % n, size: size,
                         far: Math.hypot((x + 0.5) * size - cx, (y + 0.5) * size - cy) });
          }
        }
      }
      queue.sort(function (a, b) { return a.far - b.far; });
      next();
    };
  }

  function attach(svg, labels) {
    if (!svg || svg.hmZoom) return;
    var vb = (svg.getAttribute('viewBox') || '').split(/\s+/).map(Number);
    if (vb.length !== 4 || vb.some(isNaN) || !(vb[2] > 0) || !(vb[3] > 0)) return;
    var base = { w: vb[2], h: vb[3] };
    var view = { x: vb[0], y: vb[1], w: base.w, h: base.h };
    var max = Number(svg.getAttribute('data-zoom-max')) || 8;
    var host = svg.parentNode;
    var text = labels || (host && host.dataset) || {};
    var stops = [].slice.call(svg.querySelectorAll('.hm-stop, .hm-fix'));
    var legs = [].slice.call(svg.querySelectorAll('.hm-leg'));
    var attr = svg.querySelector('.hm-attr');
    var roam = svg.hasAttribute('data-z');
    var tiles = roam && host && host.dataset.tiles ? ground(svg, host.dataset.tiles) : null;
    legs.forEach(function (l) { l.hmDash = l.getAttribute('stroke-dasharray'); });

    function zoom() { return base.w / view.w; }

    function marks() {
      var k = zoom(), inv = 1 / k;
      stops.forEach(function (g) {
        var x = Number(g.getAttribute('data-x')), y = Number(g.getAttribute('data-y'));
        g.setAttribute('transform', 'translate(' + (x * (1 - inv)) + ' ' + (y * (1 - inv)) + ') scale(' + inv + ')');
      });
      legs.forEach(function (l) {
        var ax = +l.getAttribute('data-ax'), ay = +l.getAttribute('data-ay');
        var bx = +l.getAttribute('data-bx'), by = +l.getAttribute('data-by');
        var dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1, pad = LEG_PAD * inv;
        if (len > pad * 2.2) {
          ax += dx / len * pad; ay += dy / len * pad; bx -= dx / len * pad; by -= dy / len * pad;
        }
        l.setAttribute('x1', ax); l.setAttribute('y1', ay);
        l.setAttribute('x2', bx); l.setAttribute('y2', by);
        // The arrowhead is sized in stroke widths, so thinning the line shrinks it with it.
        l.setAttribute('stroke-width', 2.5 * inv);
        if (l.hmDash) l.setAttribute('stroke-dasharray', l.hmDash.split(/[\s,]+/).map(function (d) { return d * inv; }).join(' '));
      });
      // Pinned to the view's lower left corner, at the same size as unzoomed.
      if (attr) attr.setAttribute('transform', 'translate(' + view.x + ' ' + view.y + ') scale(' + inv + ')');
    }

    function apply() {
      view.w = clamp(view.w, base.w / max, base.w);
      view.h = view.w * base.h / base.w;
      var mx = roam ? base.w : 0, my = roam ? base.h : 0;
      view.x = clamp(view.x, -mx, base.w + mx - view.w);
      view.y = clamp(view.y, -my, base.h + my - view.h);
      svg.setAttribute('viewBox', view.x + ' ' + view.y + ' ' + view.w + ' ' + view.h);
      marks();
      if (tiles) tiles(view, zoom());
    }

    // Zoom to `k`, keeping the map point that is under client (cx, cy) under it.
    function zoomAt(k, cx, cy) {
      var r = svg.getBoundingClientRect();
      if (!r.width || !r.height) return;
      var px = (cx - r.left) / r.width, py = (cy - r.top) / r.height;
      var mx = view.x + px * view.w, my = view.y + py * view.h;
      var w = base.w / clamp(k, 1, max);
      view.w = w; view.h = w * base.h / base.w;
      view.x = mx - px * view.w; view.y = my - py * view.h;
      apply();
    }
    function centre() { var r = svg.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }
    function step(f) { var c = centre(); zoomAt(zoom() * f, c[0], c[1]); }
    function reset() { view.x = 0; view.y = 0; view.w = base.w; view.h = base.h; apply(); }

    // --- pointers ---------------------------------------------------------
    var ptrs = {}, n = 0, g = null, moved = false, swallow = false, lastTap = null;

    function pts() { return Object.keys(ptrs).map(function (k) { return ptrs[k]; }); }
    function baseline() {
      var p = pts();
      g = { x: view.x, y: view.y, w: view.w, h: view.h, f: { x: view.x, y: view.y, w: view.w, h: view.h } };
      if (p.length === 1) { g.px = p[0].x; g.py = p[0].y; }
      else if (p.length > 1) {
        g.px = (p[0].x + p[1].x) / 2; g.py = (p[0].y + p[1].y) / 2;
        g.d = Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y) || 1;
        g.k = zoom();
      }
    }
    function capture(id) { try { svg.setPointerCapture(id); } catch (e) { /* gone already */ } }

    svg.addEventListener('pointerdown', function (e) {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (n === 0) { moved = false; swallow = false; }
      if (!ptrs[e.pointerId]) n++;
      ptrs[e.pointerId] = { x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, type: e.pointerType };
      if (n >= 2) { moved = true; Object.keys(ptrs).forEach(capture); }
      baseline();
    });
    svg.addEventListener('pointermove', function (e) {
      var p = ptrs[e.pointerId];
      if (!p) return;
      p.x = e.clientX; p.y = e.clientY;
      var r = svg.getBoundingClientRect();
      if (!r.width) return;
      if (n === 1) {
        if (!moved && Math.hypot(p.x - p.sx, p.y - p.sy) > TAP) { moved = true; capture(e.pointerId); }
        if (!moved) return;
        view.x = g.x - (p.x - g.px) * g.w / r.width;
        view.y = g.y - (p.y - g.py) * g.h / r.height;
        apply();
      } else if (n >= 2) {
        var q = pts(), mx = (q[0].x + q[1].x) / 2, my = (q[0].y + q[1].y) / 2;
        var d = Math.hypot(q[0].x - q[1].x, q[0].y - q[1].y) || 1;
        // The point under the fingers' start midpoint follows their midpoint.
        var px0 = (g.px - r.left) / r.width, py0 = (g.py - r.top) / r.height;
        var ox = g.f.x + px0 * g.f.w, oy = g.f.y + py0 * g.f.h;
        var w = base.w / clamp(g.k * d / g.d, 1, max);
        var px = (mx - r.left) / r.width, py = (my - r.top) / r.height;
        view.w = w; view.h = w * base.h / base.w;
        view.x = ox - px * view.w; view.y = oy - py * view.h;
        apply();
      }
    });
    function end(e) {
      var p = ptrs[e.pointerId];
      if (!p) return;
      delete ptrs[e.pointerId]; n--;
      if (n > 0) { baseline(); return; }
      if (moved) { swallow = true; lastTap = null; return; }
      // A touch or pen tap; a mouse double click arrives as `dblclick` below.
      if (e.type === 'pointerup' && p.type !== 'mouse') {
        var now = Date.now();
        if (lastTap && now - lastTap.t < DOUBLE_MS && Math.hypot(p.x - lastTap.x, p.y - lastTap.y) < 30) {
          zoomAt(zoom() * 2, p.x, p.y); lastTap = null; swallow = true;
        } else lastTap = { t: now, x: p.x, y: p.y };
      }
    }
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
    // A drag ends in a click on whatever is under the finger; it was not one.
    svg.addEventListener('click', function (e) {
      if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); }
    }, true);
    svg.addEventListener('dblclick', function (e) {
      e.preventDefault();
      zoomAt(zoom() * 2, e.clientX, e.clientY);
    });
    svg.addEventListener('wheel', function (e) {
      // ONLY WITH CTRL OR META. A plain wheel belongs to the page: the map is a
      // large part of a phone-sized or laptop screen, and a wheel that zoomed it
      // would trap the scroll of anyone passing over it. Ctrl/Cmd+wheel is also
      // what a trackpad pinch sends, so that gesture zooms with no extra code.
      if (!(e.ctrlKey || e.metaKey)) return;
      var dy = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 100 : 1);
      e.preventDefault();
      zoomAt(zoom() * Math.exp(-dy * 0.01), e.clientX, e.clientY);
    }, { passive: false });
    // dragstart would start an image drag on a mouse press over a tile.
    svg.addEventListener('dragstart', function (e) { e.preventDefault(); });
    svg.classList.add('hm-zoom');

    // --- buttons ----------------------------------------------------------
    var bar = document.createElement('div');
    bar.className = 'hm-mapctl';
    function button(sign, label, fn, cls) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'ghost ' + cls;
      b.textContent = sign;
      b.title = label; b.setAttribute('aria-label', label);
      b.addEventListener('click', fn);
      bar.appendChild(b);
    }
    button('+', text.zoomIn || 'Zoom in', function () { step(2); }, 'hm-zin');
    button('−', text.zoomOut || 'Zoom out', function () { step(0.5); }, 'hm-zout');
    // The trip page has a button of its own for this (app/trip_page.py, data-fit).
    if (!(host && host.dataset.src)) button('↺', text.zoomReset || 'Reset map', reset, 'hm-zreset');
    if (host) { host.classList.add('hm-mapbox'); host.appendChild(bar); }
    svg.hmZoom = { reset: reset, step: step };
    apply();
  }

  // The carried copy's file as an element: only the shapes the map is drawn with,
  // only data: images, no script, no handler. Null when it is not a map.
  var TAGS = { svg: 1, rect: 1, image: 1, defs: 1, marker: 1, path: 1, g: 1, title: 1,
               circle: 1, polygon: 1, line: 1, text: 1 };
  function fromText(src) {
    var doc;
    try { doc = new DOMParser().parseFromString(src, 'image/svg+xml'); } catch (e) { return null; }
    var root = doc.documentElement;
    if (!root || root.localName !== 'svg' || doc.getElementsByTagName('parsererror').length) return null;
    function copy(node) {
      if (node.nodeType === 3) return document.createTextNode(node.nodeValue);
      if (node.nodeType !== 1 || !TAGS[node.localName]) return null;
      var out = document.createElementNS(SVGNS, node.localName);
      [].slice.call(node.attributes).forEach(function (a) {
        var name = a.name;
        if (/^on/i.test(name) || /^xmlns/.test(name)) return;
        if ((name === 'href' || name === 'xlink:href') && !/^data:image\//i.test(a.value)) return;
        if (name.indexOf(':') < 0 || name === 'xlink:href') out.setAttribute(name, a.value);
      });
      [].slice.call(node.childNodes).forEach(function (c) { var k = copy(c); if (k) out.appendChild(k); });
      return out;
    }
    return copy(root);
  }

  function auto() {
    [].slice.call(document.querySelectorAll('svg.hm-map[data-zoom-max]')).forEach(function (s) { attach(s); });
  }
  window.hmMapZoom = { attach: attach, fromText: fromText, auto: auto };
  auto();
})();
