/* The carried copy in the browser (docs/architecture.md, "The carried copy and the outbox", hmkit
   blocks/sync.md, contract 1.29 §16).

   Three parts, one file:

   * SYNC. On any signed-in page, walk `api/hm/sync` into IndexedDB, one
     database per account. A walk lands in `next`; only its last page plus every
     non-optional file (sha256 checked) commits it into `items`, in one
     transaction. Until then the previous complete copy is the one shown, and an
     interrupted walk resumes from its stored cursor.
   * OUTBOX. A write made in the carried view is an operation in `outbox`,
     stored before the view says "saved", and sent before every walk as the
     ordinary §13 action with `Idempotency-Key` and `If-Match`. A create names
     a `local:` uri until its `Location` answers; a refusal stays, with its
     draft, until the person chooses. A `file` input (contract 1.33) keeps the
     picked files' bytes and sha256 in its operation; each is PUT to
     `api/hm/stage/<uuid>` before the action, which then names the stage ids.
   * VIEW. On the offline page (the worker serves it under whatever URL failed),
     draw the carried items from the stored views document: the labels, field
     types, refs and actions the native apps read, with the outbox applied on
     top. Never a cached server page: hmkit design/webapp.md section 4 admits a
     structured per-account store, and a URL cache of personal pages is exactly
     what it does not.

   Built with DOM calls and textContent only. Every string in an item is
   somebody's typing; none of it is ever parsed as markup. */
(function () {
  'use strict';
  var BASE = document.documentElement.dataset.base || '';
  var NAME = document.documentElement.dataset.app || 'hmtrip';
  var NS = NAME + ':' + BASE + ':carry';
  var LAST = NS + ':last';
  var EVERY = 5 * 60 * 1000;
  var FRESH = 60 * 1000;          // a page load within a minute of a sync does not walk again
  var RETRY = 10 * 1000, RETRY_MAX = 10 * 60 * 1000;   // network trouble, 429, 5xx: backoff
  var APP = 'hm://' + NAME + '/';

  var WORDS = {
    en: {
      synced: 'On this device, synced {t}', syncing: 'Syncing: {n} items so far',
      files: 'Syncing: {n} files to fetch', missing: '{n} files could not be fetched, will retry',
      never: 'Not on this device yet', offline: 'Offline, copy from {t}',
      signin: 'Sign in again to sync; the copy stays', storage: 'This device refused to store the copy: {e}',
      trips: 'Trips', archived: 'Archived', search: 'Search your trips',
      noHits: 'Nothing matches.', back: 'All trips', open: 'Open',
      itinerary: 'Itinerary', gaps: 'Needs attention', docs: 'Documents', notes: 'Notes',
      notHere: 'This item is not in the copy on this device.', pages: 'Pages',
      offlineHead: 'No connection: your copy from {t}', retry: 'Try the network',
      copyHead: 'Your copy on this device, from {t}',
      network: 'Needs a connection',
      map: 'Map', zoomIn: 'Zoom in', zoomOut: 'Zoom out', resetMap: 'Reset map', passes: 'Boarding passes', wallet: 'Open in Wallet', take: 'Take with you',
      saved: 'Saved on this device; it is sent when there is a connection.',
      notSent: 'Not sent yet', needsYou: 'Not sent: needs you',
      outWaiting: 'Changes waiting to send: {n}', outFailed: 'Changes that could not be sent: {n}',
      outbox: 'Not sent yet', outEmpty: 'Everything has been sent.',
      waiting: 'Waiting for a connection', retryAt: 'Will try again at {t}',
      e410: 'Deleted on the server since you edited it.',
      e403: 'You may not do this.', e404: 'It is no longer there.', eOther: 'Refused: {e}',
      change: 'Change and send again', discard: 'Discard',
      recreate: 'Create it again', save: 'Save', cancel: 'Cancel', again: 'Send again',
      tooBig: '“{x}” is over the {n} MB limit.',
      sureDelete: 'Delete “{x}”? It goes when there is a connection.',
      sureDiscard: 'Discard this change? It was never sent.',
      sureDiscardN: 'Discard this and the {n} changes made on it? None was sent.',
      goes: 'Deleted here; the server deletes it when this is sent.',
      offLost: 'Changes not sent yet: {n}. Turning this off deletes them. Turn it off?',
      outLost: 'Changes not sent yet: {n}. Signing out deletes them. Sign out anyway?'
    },
    ru: {
      synced: 'На этом устройстве, синхронизировано {t}', syncing: 'Синхронизация: {n} записей',
      files: 'Синхронизация: осталось файлов: {n}', missing: 'Не удалось загрузить файлов: {n}, повторю позже',
      never: 'На этом устройстве копии ещё нет', offline: 'Нет связи, копия от {t}',
      signin: 'Войдите снова для синхронизации; копия сохранена', storage: 'Устройство отказалось хранить копию: {e}',
      trips: 'Поездки', archived: 'В архиве', search: 'Поиск по поездкам',
      noHits: 'Ничего не найдено.', back: 'Все поездки', open: 'Открыть',
      itinerary: 'Маршрут', gaps: 'Требует внимания', docs: 'Документы', notes: 'Заметки',
      notHere: 'Этой записи нет в копии на устройстве.', pages: 'Страницы',
      offlineHead: 'Нет связи: ваша копия от {t}', retry: 'Проверить сеть',
      copyHead: 'Ваша копия на устройстве от {t}',
      network: 'Нужна связь',
      map: 'Карта', zoomIn: 'Приблизить', zoomOut: 'Отдалить', resetMap: 'Сбросить карту', passes: 'Посадочные', wallet: 'Открыть в Wallet', take: 'С собой',
      saved: 'Сохранено на устройстве; отправится, когда появится связь.',
      notSent: 'Ещё не отправлено', needsYou: 'Не отправлено: нужно ваше решение',
      outWaiting: 'Изменений ждут отправки: {n}', outFailed: 'Изменений не удалось отправить: {n}',
      outbox: 'Ещё не отправлено', outEmpty: 'Всё отправлено.',
      waiting: 'Ждёт связи', retryAt: 'Повторю в {t}',
      e410: 'На сервере это удалили после вашей правки.',
      e403: 'Вам это не разрешено.', e404: 'Этого больше нет.', eOther: 'Отклонено: {e}',
      change: 'Изменить и отправить снова', discard: 'Отменить',
      recreate: 'Создать заново', save: 'Сохранить', cancel: 'Отмена', again: 'Отправить снова',
      tooBig: '«{x}» больше предела {n} МБ.',
      sureDelete: 'Удалить «{x}»? Удалится, когда появится связь.',
      sureDiscard: 'Отменить это изменение? Оно не было отправлено.',
      sureDiscardN: 'Отменить это и сделанные поверх изменения ({n})? Ничего не отправлено.',
      goes: 'Удалено здесь; на сервере удалится после отправки.',
      offLost: 'Не отправлено изменений: {n}. Выключение их удалит. Выключить?',
      outLost: 'Не отправлено изменений: {n}. Выход их удалит. Всё равно выйти?'
    }
  };
  var lang = 'en';
  function w(key, vars) {
    var s = (WORDS[lang] || WORDS.en)[key] || WORDS.en[key] || key;
    Object.keys(vars || {}).forEach(function (k) { s = s.replace('{' + k + '}', vars[k]); });
    return s;
  }
  function when(ms) {
    try {
      return new Date(ms).toLocaleString(lang, {day: 'numeric', month: 'short',
                                                hour: '2-digit', minute: '2-digit'});
    } catch (e) { return new Date(ms).toISOString(); }
  }
  function store(k, v) {
    try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); }
    catch (e) { return null; }
  }
  function unstore(k) { try { localStorage.removeItem(k); } catch (e) {} }

  // --- IndexedDB, promised -------------------------------------------------
  function dbName(account) { return NS + ':' + account; }
  function open(account) {
    return new Promise(function (ok, fail) {
      // Version 2 (step 3c) adds the outbox; a version 1 copy keeps its items.
      var r = indexedDB.open(dbName(account), 2);
      r.onupgradeneeded = function () {
        var db = r.result;
        ['meta', 'items', 'next', 'files'].forEach(function (s) {
          if (!db.objectStoreNames.contains(s)) db.createObjectStore(s);
        });
        // The key is the send order.
        if (!db.objectStoreNames.contains('outbox')) db.createObjectStore('outbox', {autoIncrement: true});
      };
      r.onsuccess = function () {
        var db = r.result;
        // Another tab's upgrade, or sign-out's delete, must not wait on this one.
        db.onversionchange = function () { db.close(); };
        ok(db);
      };
      r.onerror = function () { fail(r.error); };
      r.onblocked = function () { fail(new Error('blocked')); };
    });
  }
  function done(tx) {
    return new Promise(function (ok, fail) {
      tx.oncomplete = function () { ok(); };
      tx.onerror = tx.onabort = function () { fail(tx.error || new Error('aborted')); };
    });
  }
  function req(r) {
    return new Promise(function (ok, fail) {
      r.onsuccess = function () { ok(r.result); };
      r.onerror = function () { fail(r.error); };
    });
  }
  function get(db, s, k) { return req(db.transaction(s).objectStore(s).get(k)); }
  function all(db, s) {
    return new Promise(function (ok, fail) {
      var out = {}, r = db.transaction(s).objectStore(s).openCursor();
      r.onsuccess = function () {
        var c = r.result;
        if (!c) return ok(out);
        out[c.key] = c.value; c.continue();
      };
      r.onerror = function () { fail(r.error); };
    });
  }
  function keys(db, s) { return req(db.transaction(s).objectStore(s).getAllKeys()); }
  function put(db, s, k, v) {
    var tx = db.transaction(s, 'readwrite'); tx.objectStore(s).put(v, k); return done(tx);
  }
  function wipe(account) {
    return new Promise(function (ok) {
      var r = indexedDB.deleteDatabase(dbName(account));
      r.onsuccess = r.onerror = r.onblocked = function () { ok(); };
    });
  }
  // The outbox in send order, each operation carrying its key.
  function ops(db) {
    return new Promise(function (ok, fail) {
      var out = [], r = db.transaction('outbox').objectStore('outbox').openCursor();
      r.onsuccess = function () {
        var c = r.result;
        if (!c) return ok(out);
        var op = c.value; op.key = c.key; out.push(op); c.continue();
      };
      r.onerror = function () { fail(r.error); };
    });
  }
  function putOp(db, op) {
    var v = Object.assign({}, op); delete v.key;
    return put(db, 'outbox', op.key, v);
  }

  // --- status, in words ----------------------------------------------------
  var statusEl = null;
  function say(text) {
    if (!statusEl) {
      statusEl = document.getElementById('carry-status');
      if (!statusEl) return;
      statusEl.hidden = false;
    }
    var span = statusEl.querySelector('span') || statusEl;
    span.textContent = text;
    statusEl.setAttribute('aria-label', text);
  }
  // Waiting or refused operations, linked to where they can be seen: nothing
  // in the outbox stays there without the person being told.
  function sayOutbox(list) {
    var host = document.getElementById('carry-status');
    if (!host) return;
    var failed = list.filter(function (o) { return o.state === 'failed'; }).length;
    var a = host.querySelector('a.carry-out');
    if (!list.length) { if (a) a.remove(); return; }
    if (!a) { a = el('a', 'carry-out'); a.href = BASE + '/offline#/outbox'; host.appendChild(a); }
    a.textContent = failed ? w('outFailed', {n: failed}) : w('outWaiting', {n: list.length});
    host.hidden = false;
  }

  // --- the walk ------------------------------------------------------------
  function api(path) { return BASE + '/' + path; }
  // A NETWORK THAT DROPS PACKETS NEVER REJECTS (the worker's DEADLINE,
  // docs/architecture.md, "The carried copy and the outbox"). The worker leaves api/ alone, so without this a walk
  // on a hung link never settled, held the account's lock, and no later walk
  // ran until the page was reloaded (hmtrip#137). The deadline covers the body
  // as well as the headers; an abort is a network error, and every request
  // here is safe to repeat (Idempotency-Key, the same stage UUID).
  var ASK = 30 * 1000, CARRY = 120 * 1000;
  function timed(ms, run) {
    var ctl = new AbortController();
    var t = setTimeout(function () { ctl.abort(); }, ms);
    return run(ctl.signal).then(function (v) { clearTimeout(t); return v; },
                                function (e) { clearTimeout(t); throw e; });
  }
  function getJSON(path) {
    return timed(ASK, function (signal) {
      return fetch(api(path), {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: signal})
        .then(function (r) {
          return r.json().catch(function () { return null; })
            .then(function (body) { return {status: r.status, body: body}; });
        });
    // A request that failed or ran out of time is no connection: before this
    // it reached the walk's last handler as a storage refusal and said so.
    }).catch(function (e) { throw e instanceof Stop ? e : new Stop('offline'); });
  }
  function hex(buf) {
    return Array.prototype.map.call(new Uint8Array(buf), function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('');
  }
  function sha256(blob) {
    if (!(self.crypto && crypto.subtle)) return Promise.resolve(null);
    return blob.arrayBuffer().then(function (b) { return crypto.subtle.digest('SHA-256', b); })
      .then(hex);
  }
  function uuid() {
    if (self.crypto && crypto.randomUUID) return crypto.randomUUID();
    var b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    var h = hex(b);
    return [h.slice(0, 8), h.slice(8, 12), h.slice(12, 16), h.slice(16, 20), h.slice(20)].join('-');
  }
  function Stop(kind) { this.kind = kind; }

  function walkOnce(db, walk) {
    var q = [];
    if (walk.since) q.push('since=' + encodeURIComponent(walk.since));
    if (walk.after) q.push('after=' + encodeURIComponent(walk.after));
    return getJSON('api/hm/sync' + (q.length ? '?' + q.join('&') : '')).then(function (r) {
      if (r.status === 401) throw new Stop('signin');
      if (r.status === 410 || r.status === 403 || r.status === 404) throw new Stop('snapshot');
      if (r.status !== 200 || !r.body) throw new Stop('offline');
      var page = r.body;
      if ((walk.scope && page.scope !== walk.scope) || (walk.since && walk.base && page.scope !== walk.base)) {
        throw new Stop('snapshot');
      }
      var tx = db.transaction(['next', 'meta'], 'readwrite');
      page.changes.forEach(function (ch) { tx.objectStore('next').put(ch, ch.uri); });
      walk.scope = page.scope; walk.as_of = page.as_of; walk.after = page.next;
      walk.seen = (walk.seen || 0) + page.changes.length;
      tx.objectStore('meta').put(walk, 'walk');
      return done(tx).then(function () {
        say(w('syncing', {n: walk.seen}));
        return page.next ? walkOnce(db, walk) : walk;
      });
    });
  }

  function fetchFiles(db, walk, items) {
    // Every resource of the copy as it will be after the commit. A photo's (they carry a class)
    // is left to the network: a browser has no budget a person sets.
    var want = {};
    Object.keys(items).forEach(function (u) {
      (items[u].resources || []).forEach(function (r) { if (!r['class']) want[r.path] = r; });
    });
    return all(db, 'files').then(function (have) {
      var todo = Object.keys(want).filter(function (p) {
        return !(have[p] && have[p].sha256 === want[p].sha256);
      });
      var missing = 0, left = todo.length;
      if (left) say(w('files', {n: left}));
      return todo.reduce(function (chain, path) {
        return chain.then(function () {
          return timed(CARRY, function (signal) {
            return fetch(api(path), {credentials: 'same-origin', signal: signal}).then(function (r) {
              if (r.status === 401) throw new Stop('signin');
              if (!r.ok) throw new Error(String(r.status));
              return r.blob();
            });
          }).then(function (blob) {
            return sha256(blob).then(function (sum) {
              if (sum && want[path].sha256 && sum !== want[path].sha256) throw new Error('sha256');
              return put(db, 'files', path, {sha256: want[path].sha256, mime: want[path].mime, blob: blob});
            });
          }).catch(function (e) {
            if (e instanceof Stop) throw e;
            if (!want[path].optional) missing++;
          }).then(function () { left--; if (left) say(w('files', {n: left})); });
        });
      }, Promise.resolve()).then(function () {
        return {missing: missing, want: want, have: have};
      });
    });
  }

  // A snapshot replaces the copy; a `since` walk applies its changes on top.
  function commit(db, walk, changes, views, want) {
    var tx = db.transaction(['items', 'next', 'meta', 'files', 'outbox'], 'readwrite');
    var items = tx.objectStore('items'), meta = tx.objectStore('meta');
    if (!walk.since) items.clear();
    Object.keys(changes).forEach(function (u) {
      if (changes[u].deleted) items.delete(u); else items.put(changes[u], u);
    });
    tx.objectStore('next').clear();
    meta.delete('walk');
    meta.put(views, 'views');
    meta.put({as_of: walk.as_of, scope: walk.scope, at: Date.now()}, 'complete');
    // Files nothing references any more go with the commit.
    var files = tx.objectStore('files');
    var r = files.getAllKeys();
    r.onsuccess = function () {
      r.result.forEach(function (p) { if (!want[p]) files.delete(p); });
    };
    // The revs our own sends took are needed only until the copy has them, and
    // a `local:` uri only while an operation still names it.
    var er = meta.get('etags'), ir = meta.get('ids'), or = tx.objectStore('outbox').getAll();
    or.onsuccess = function () {
      var etags = er.result, ids = ir.result, named = {};
      if (etags) {
        Object.keys(etags).forEach(function (u) {
          var c = changes[u];
          if (c && (c.deleted || c.rev >= etags[u])) delete etags[u];
        });
        meta.put(etags, 'etags');
      }
      if (ids) {
        or.result.forEach(function (o) { named[o.target] = named[o.on] = true; });
        Object.keys(ids).forEach(function (u) { if (!named[u]) delete ids[u]; });
        meta.put(ids, 'ids');
      }
    };
    return done(tx);
  }

  // --- the outbox, sent ----------------------------------------------------
  function isLocal(u) { return !!u && u.indexOf(APP) === 0 && idOf(u).indexOf('local:') === 0; }
  function etagRev(v) { var m = /^(?:W\/)?"(\d+)"$/.exec(v || ''); return m ? +m[1] : null; }

  function sendOne(op, on) {
    var headers = {Accept: 'application/json', 'Idempotency-Key': op.op_id}, body;
    if (op.method !== 'DELETE') {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(op.form || {});
    }
    if (!op.create && !op.attach && op.base_rev != null) headers['If-Match'] = '"' + op.base_rev + '"';
    var path = op.path.replace('{id}', encodeURIComponent(on ? idOf(on) : ''));
    return timed(ASK, function (signal) {
      return fetch(api(path), {method: op.method, credentials: 'same-origin', headers: headers, body: body,
                               signal: signal})
        .then(function (r) {
          return r.text().then(function (t) {
            var b = null;
            try { b = JSON.parse(t); } catch (e) {}
            return {status: r.status, body: b, etag: etagRev(r.headers.get('ETag')),
                    location: r.headers.get('Location')};
          });
        });
    }).catch(function () { return {status: 0}; });
  }

  // A staged file (contract 1.33, app/stage.py): the same UUID and bytes again
  // is the same stage, so a PUT whose answer was lost is simply made again.
  function stageOne(st) {
    var f = new FormData();
    f.append('file', new Blob([st.data], {type: st.mime}), st.name);
    f.append('filename', st.name);
    f.append('sha256', st.sha256);
    return timed(CARRY, function (signal) {
      return fetch(api('api/hm/stage/' + st.id), {method: 'PUT', credentials: 'same-origin',
                                                  headers: {Accept: 'application/json'}, body: f, signal: signal})
        .then(function (r) {
          return r.json().catch(function () { return null; }).then(function (b) { return {status: r.status, body: b}; });
        });
    }).catch(function () { return {status: 0}; });
  }
  // Every file of the operation staged, in order; the first refusal is the
  // operation's answer and the action is not sent.
  function stageAll(db, op) {
    return (op.stages || []).reduce(function (chain, st) {
      return chain.then(function (r) {
        if (r || st.sent) return r;
        return stageOne(st).then(function (a) {
          if (a.status !== 200 && a.status !== 201) return a;
          st.sent = true;
          return putOp(db, op).then(function () { return null; });
        });
      });
    }, Promise.resolve(null));
  }
  function unstage(op) {
    (op.stages || []).forEach(function (st) {
      if (st.sent) fetch(api('api/hm/stage/' + st.id), {method: 'DELETE', credentials: 'same-origin'})
        .catch(function () {});
    });
  }
  // A picked file is read when it is picked (the input's `change`), not at
  // Save: the operation then holds the bytes and not a handle the browser may
  // drop, and the test WebKit cannot read a picked file once its offline switch
  // is on. The bytes are an ArrayBuffer: every IndexedDB stores one.
  var readings = typeof WeakMap === 'function' ? new WeakMap() : null;
  function reading(file) {
    var r = readings && readings.get(file);
    if (!r) {
      r = file.arrayBuffer().then(function (buf) {
        return crypto.subtle.digest('SHA-256', buf).then(function (d) {
          return {buf: buf, sha256: hex(new Uint8Array(d))};
        });
      });
      if (readings) {
        readings.set(file, r);
        r.catch(function () { readings.delete(file); });   // Save reads it again
      }
    }
    return r;
  }
  function stagesOf(files) {
    return Promise.all(files.map(function (file) {
      return reading(file).then(function (got) {
        return {id: uuid(), name: file.name, mime: file.type || 'application/octet-stream',
                bytes: got.buf.byteLength, sha256: got.sha256, data: got.buf, sent: false};
      });
    }));
  }

  // In key order. An operation behind a refused one on the same item, or
  // naming a `local:` item whose create has not answered, waits; a repeat
  // after a lost answer is answered from the server's idempotency store.
  function flush(db) {
    return Promise.all([ops(db), get(db, 'meta', 'ids'), get(db, 'meta', 'etags')]).then(function (m) {
      var list = m[0], ids = m[1] || {}, etags = m[2] || {}, stuck = {}, halt = false, now = Date.now();
      function real(u) { return (u && ids[u]) || u; }
      return list.reduce(function (chain, op, i) {
        return chain.then(function () {
          var t = op.target, on = real(op.on);
          if (halt) return;
          // Kept by an earlier release for the person to choose: sent again as any other.
          if (op.state === 'failed' && op.error.status === 412) {
            op.state = 'queued'; op.error = null; op.op_id = uuid();
          }
          // Files added to an item change none of its fields: a refused one
          // waits for the person and holds nothing else back.
          if (op.attach && op.state === 'failed') return;
          if (op.state === 'failed' || stuck[t] || (op.on && stuck[op.on]) || isLocal(on)) {
            stuck[t] = true; return;
          }
          if (op.next_at && op.next_at > now) { halt = true; return; }
          var base = op.create || op.attach || op.base_rev != null ? Promise.resolve() :
            // Queued behind its own earlier write that never went (discarded):
            // it bases on the copy, never on nothing.
            get(db, 'items', real(t)).then(function (c) {
              op.base_rev = Math.max(c ? c.rev : 0, etags[real(t)] || 0) || null;
            });
          // The latest change wins: a 412 wrote nothing, so the same form goes again
          // over the revision it names, under a new key (the old one repeats the 412).
          function attempt(left) {
            return stageAll(db, op).then(function (refused) {
              return refused || sendOne(op, on);
            }).then(function (r) {
              if (r.status !== 412 || !left || !r.body || typeof r.body.rev !== 'number') return r;
              op.base_rev = r.body.rev; op.after_own = false; op.op_id = uuid();
              return putOp(db, op).then(function () { return attempt(left - 1); });
            });
          }
          return base.then(function () { return attempt(3); }).then(function (r) {
            var s = r.status;
            if (s >= 200 && s < 300) {
              var tx = db.transaction(['outbox', 'meta'], 'readwrite');
              tx.objectStore('outbox').delete(op.key);
              if (op.create && r.location) { ids[t] = r.location; tx.objectStore('meta').put(ids, 'ids'); }
              if (r.etag != null) {
                etags[real(t)] = r.etag; tx.objectStore('meta').put(etags, 'etags');
                // The next operation on this item was made over this one.
                list.slice(i + 1).forEach(function (o) {
                  if (real(o.target) === real(t) && o.after_own && !o.create) {
                    o.base_rev = r.etag; o.after_own = false;
                    var v = Object.assign({}, o); delete v.key;
                    tx.objectStore('outbox').put(v, o.key);
                  }
                });
              }
              return done(tx);
            }
            if (s === 401) throw new Stop('signin');
            if (s === 0) throw new Stop('offline');
            if (s === 429 || s >= 500) {
              op.tries = (op.tries || 0) + 1;
              op.next_at = Date.now() + Math.min(RETRY * Math.pow(2, op.tries - 1), RETRY_MAX);
              halt = true;
              return putOp(db, op);
            }
            // 400, 403, 404, 409, 410, or a 412 three times over: the person decides.
            op.state = 'failed'; op.error = {status: s, body: r.body};
            if (!op.attach) stuck[t] = true;
            return putOp(db, op);
          });
        });
      }, Promise.resolve());
    });
  }

  function sync(account) {
    return open(account).then(function (db) {
      var views, walk, restarted = false;
      function restart() {
        var tx = db.transaction(['next', 'meta'], 'readwrite');
        tx.objectStore('next').clear(); tx.objectStore('meta').delete('walk');
        return done(tx).then(function () { walk = {}; return run(); });
      }
      function run() {
        var p = walk.as_of && !walk.after ? Promise.resolve(walk) : walkOnce(db, walk);
        return p.catch(function (e) {
          if (e instanceof Stop && e.kind === 'snapshot' && !restarted) {
            restarted = true; return restart();
          }
          throw e;
        });
      }
      // The outbox first: the walk after it brings back what the writes made.
      return flush(db).then(function () {
        return Promise.all([get(db, 'meta', 'complete'), get(db, 'meta', 'walk')]);
      }).then(function (m) {
        var complete = m[0];
        walk = m[1] || (complete ? {since: complete.as_of, base: complete.scope} : {});
        return getJSON('api/hm/views');
      }).then(function (r) {
        if (r.status === 401) throw new Stop('signin');
        if (r.status !== 200 || !r.body) throw new Stop('offline');
        views = r.body;
        return run();
      }).then(function () {
        return Promise.all([all(db, 'items'), all(db, 'next')]).then(function (two) {
          var merged = walk.since ? two[0] : {};
          Object.keys(two[1]).forEach(function (u) {
            var ch = two[1][u];
            if (ch.deleted) delete merged[u]; else merged[u] = ch;
          });
          return fetchFiles(db, walk, merged).then(function (f) {
            if (f.missing) { say(w('missing', {n: f.missing})); return null; }
            return commit(db, walk, walk.since ? two[1] : merged, views, f.want).then(function () {
              return get(db, 'meta', 'complete');
            });
          });
        });
      }).then(function (c) {
        if (c) say(w('synced', {t: when(c.at)}));
        return c;
      }, function (e) {
        return get(db, 'meta', 'complete').catch(function () { return null; }).then(function (c) {
          if (e instanceof Stop && e.kind === 'signin') say(w('signin'));
          else if (e instanceof Stop) say(c ? w('offline', {t: when(c.at)}) : w('never'));
          else say(w('storage', {e: e && e.message || e}));
          return null;
        });
      }).then(function (c) {
        return ops(db).then(sayOutbox).catch(function () {}).then(function () { db.close(); return c; });
      });
    }, function (e) { say(w('storage', {e: e && e.message || e})); return null; });
  }

  // A request made while a walk runs is answered by one more walk after it: the
  // running one may have sent its outbox already, and "Send mine over it" then
  // waited for the next trigger (hmtrip#137, once the walk also fetched the map,
  // kit, calendar and passes it outlasted the harness's 15 s).
  var running = null, again = false;
  function syncOnce(account) {
    if (running) {
      if (!again) {
        again = true;
        running = running.then(function () { again = false; running = null; return syncOnce(account); });
      }
      return running;
    }
    var go = function () { return sync(account); };
    var mine = running = (navigator.locks ? navigator.locks.request(NS + ':walk:' + account, go) : go())
      .then(function (r) { if (running === mine) running = null; return r; },
            function () { if (running === mine) running = null; });
    return running;
  }

  // --- Offline mode, one answer per account per device --------------------
  // The switch in the account menu's Offline mode (app/bars.py). Off until a person turns it on: a shared
  // browser must not keep a family's documents because nobody was asked. Turning it off deletes the copy,
  // and asks first while something in it was never sent.
  function consent(account) {
    var k = NS + ':' + account + ':consent';
    var box = document.getElementById('carry-keep'), entry = document.querySelector('[data-open="offlinemode"]');
    var kept = store(k) === 'yes';
    if (!box) return Promise.resolve(kept);
    if (entry) entry.hidden = false;
    box.checked = kept;
    return new Promise(function (ok) {
      box.addEventListener('change', function () {
        if (box.checked) {
          store(k, 'yes');
          if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(function () {});
          ok(true);
          return;
        }
        waiting(account).then(function (n) {
          if (n && !confirm(w('offLost', {n: n}))) { box.checked = true; return; }
          store(k, 'no'); unstore(LAST);
          // A walk may be running on the open copy; a fresh page is the clean end of it.
          wipe(account).then(function () { location.reload(); });
        });
      });
      if (kept) ok(true);
    });
  }

  // --- the offline view ----------------------------------------------------
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function label(x) { return x && typeof x === 'object' ? (x[lang] || x.en || '') : (x || ''); }
  function kindOf(uri) { return uri.slice(APP.length).split('/')[0]; }
  function idOf(uri) { return uri.slice(APP.length).split('/').slice(1).join('/'); }
  function link(uri) { return '#/' + kindOf(uri) + '/' + idOf(uri); }
  // What a create makes. The contract names only the item an action sits on,
  // so hmtrip's own paths say it: `.../notes` a note, `.../records/<type>` a
  // booking, and an entity action (no `{id}`) its entity's kind.
  function makes(a, ent) {
    if (/\/notes$/.test(a.path)) return 'note';
    if (/\/records\/[^/{}]+$/.test(a.path)) return 'record';
    return ent.kind;
  }
  // Contract 1.30: an action whose form holds an input this view cannot draw is
  // not offered: `item` needs a picker. `file` (1.33) is staged first, which
  // needs SubtleCrypto for the sha256, so a page without it (not https) is one.
  var UNDRAWN = self.crypto && crypto.subtle ? ['item'] : ['file', 'item'];
  function fits(a, it) {
    if ((a.form || []).some(function (fd) { return UNDRAWN.indexOf(fd.type) >= 0; })) return false;
    return !a.when || Object.keys(a.when).every(function (k) { return a.when[k].indexOf(it && it[k]) >= 0; });
  }
  function shown(fd, v) {
    if (v === null || v === undefined || v === '') return '';
    if ((fd && fd.type === 'datetime') || /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(v)) {
      return String(v).slice(0, 16).replace('T', ' ');
    }
    if (typeof v === 'boolean') return v ? '✓' : '—';
    return typeof v === 'object' ? JSON.stringify(v) : String(v);
  }

  var viewing = null, viewDb = null;
  function view(account) {
    viewing = account;
    var root = document.getElementById('carry-view');
    if (!root) return Promise.resolve();
    return open(account).then(function (db) {
      if (viewDb) viewDb.close();
      viewDb = db;
      return Promise.all([get(db, 'meta', 'complete'), get(db, 'meta', 'views'), all(db, 'items'),
                          keys(db, 'files'), ops(db), get(db, 'meta', 'ids'),
                          get(db, 'meta', 'etags')]).then(function (m) {
        var complete = m[0], views = m[1], copy = m[2], fileKeys = m[3], list = m[4];
        var ids = m[5] || {}, etags = m[6] || {};
        if (!complete || !views) return;
        var ents = {};
        (views.entities || []).forEach(function (e) { ents[e.kind] = e; });
        var have = {};
        fileKeys.forEach(function (k) { have[k] = true; });
        var none = document.getElementById('carry-none');
        if (none) none.hidden = true;
        root.hidden = false;
        function real(u) { return (u && ids[u]) || u; }

        // The copy with the outbox applied: what the person sees is what they
        // did, marked as not sent, and nothing of it is written into `items`.
        var items = {}, pend = {};
        Object.keys(copy).forEach(function (u) {
          items[u] = {rev: copy[u].rev, resources: copy[u].resources, item: Object.assign({}, copy[u].item)};
        });
        list.forEach(function (op) {
          var t = real(op.target), on = real(op.on);
          var p = pend[t] = pend[t] || {failed: false};
          if (op.state === 'failed') p.failed = true;
          if (op.method === 'DELETE') { if (items[t]) items[t].gone = true; return; }
          if (op.create) {
            var it = Object.assign({}, op.form);
            if (op.makes === 'record') { it.type = op.path.split('/').pop(); it.trip = on; }
            if (op.makes === 'note') { it[kindOf(on)] = on; it.added = new Date(op.at).toISOString(); }
            if (op.makes === 'record' && !it.title) {
              it.title = Object.keys(op.form).map(function (k) { return op.form[k]; })
                .filter(function (v) { return typeof v === 'string' && v; }).slice(0, 2).join(' → ') || label(op.label);
            }
            items[t] = {rev: null, resources: [], item: it, local: true};
            var into = op.makes === 'record' ? 'itinerary' : op.makes === 'note' ? 'notes' : null;
            if (into && on && items[on]) {
              items[on].item[into] = (items[on].item[into] || []).concat([t]);
            }
            return;
          }
          if (items[t] && !op.attach) Object.assign(items[t].item, op.form);
        });

        function item(uri) { return items[uri] && items[uri].item; }
        function here(uri) { return items[uri] && !items[uri].gone; }
        function titleOf(uri) {
          var it = item(uri), e = ents[kindOf(uri)];
          if (!it) return uri;
          var f = e && (e.fields || []).filter(function (f) { return f.role === 'title'; })[0];
          return (f && it[f.key]) || it.name || it.title || uri;
        }
        function openFile(path, a) {
          a.addEventListener('click', function (ev) {
            ev.preventDefault();
            get(db, 'files', path).then(function (f) {
              if (!f) return;
              var u = URL.createObjectURL(f.blob);
              location.assign(u);
            });
          });
        }
        function refLink(uri) {
          var a = el('a', null, titleOf(uri));
          a.href = link(uri);
          return a;
        }
        function head(text) {
          var top = el('p', 'sub');
          // Opened online too, from the status line's "not sent" link.
          top.appendChild(document.createTextNode(
            w(navigator.onLine ? 'copyHead' : 'offlineHead', {t: when(complete.at)}) + ' · '));
          var retry = el('a', null, w('retry'));
          retry.href = BASE + '/';
          top.appendChild(retry);
          if (list.length) {
            var failed = list.filter(function (o) { return o.state === 'failed'; }).length;
            top.appendChild(document.createTextNode(' · '));
            var out = el('a', null, failed ? w('outFailed', {n: failed}) : w('outWaiting', {n: list.length}));
            out.href = '#/outbox';
            top.appendChild(out);
          }
          root.appendChild(top);
          if (text) root.appendChild(el('h1', null, text));
        }
        function back() {
          var a = el('a', null, '← ' + w('back')); a.href = '#/'; root.appendChild(el('p')).appendChild(a);
        }
        function card(uri) {
          var a = el('a', 'hit'), it = item(uri);
          a.href = link(uri);
          a.appendChild(el('strong', null, titleOf(uri)));
          var sub = it && (it.when || it.clock || it.remedy || it.added || it.kind);
          if (sub) a.appendChild(el('div', 'sub', shown(null, sub)));
          if (pend[uri]) a.appendChild(el('div', 'sub carry-pending', w(pend[uri].failed ? 'needsYou' : 'notSent')));
          return a;
        }
        function section(title, uris) {
          uris = (uris || []).filter(here);
          if (!uris.length) return;
          root.appendChild(el('h2', null, title));
          uris.forEach(function (u) { root.appendChild(card(u)); });
        }
        function fields(uri) {
          var it = item(uri), e = ents[kindOf(uri)];
          var dl = el('dl', 'carry-kv');
          ((e && e.fields) || []).forEach(function (f) {
            var v = it[f.key];
            if (v === null || v === undefined || v === '' || f.role === 'title') return;
            if (Array.isArray(v) && !v.length) return;
            // A place is drawn by the map, which needs the network; a picture
            // field is a document's first page, drawn above from the file.
            if (f.type === 'geo' || f.type === 'image' || f.type === 'video') return;
            var dd = el('dd');
            if (f.type === 'ref') {
              (Array.isArray(v) ? v : [v]).forEach(function (u, i) {
                if (i) dd.appendChild(document.createTextNode(', '));
                dd.appendChild(items[u] ? refLink(u) : document.createTextNode(titleOf(u)));
              });
            } else if (f.type === 'file') {
              (Array.isArray(v) ? v : [v]).forEach(function (file) {
                var a = el('a', null, file.name || file.path);
                if (have[file.path]) { a.href = BASE + '/' + file.path; openFile(file.path, a); }
                else a.title = w('network');
                dd.appendChild(a); dd.appendChild(el('br'));
              });
            } else if (f.type === 'uri') {
              var a = el('a', null, v); a.href = v; a.rel = 'noopener'; dd.appendChild(a);
            } else {
              // The ticket's own wall clock, as the trip page prints it: the
              // zone is cut, never converted to the reader's.
              dd.textContent = shown(f, v);
            }
            dl.appendChild(el('dt', null, label(f.label)));
            dl.appendChild(dd);
          });
          root.appendChild(dl);
        }

        // --- writes: a form from the action's own declaration ---------------
        function formFor(a, values, onSave, onCancel) {
          var f = el('form', 'carry-form'), inputs = {};
          (a.form || []).forEach(function (fd) {
            var row = el('label', 'carry-field');
            row.appendChild(el('span', null, label(fd.label)));
            var v = values[fd.key], inp;
            if (fd.type === 'bool') {
              inp = el('input'); inp.type = 'checkbox'; inp.checked = !!v;
            } else if (fd.type === 'file') {
              inp = el('input'); inp.type = 'file'; inp.multiple = !!fd.many;
              if (fd.accepts) inp.accept = fd.accepts.join(',');
              inp.addEventListener('change', function () {
                Array.prototype.forEach.call(this.files || [], function (f) { reading(f).catch(function () {}); });
              });
            } else if (fd.type === 'enum') {
              inp = el('select');
              (fd.choices || []).forEach(function (c) { var o = el('option', null, c); o.value = c; inp.appendChild(o); });
              inp.value = v == null ? '' : v;
            } else {
              inp = el('input');
              inp.type = fd.type === 'datetime' ? 'datetime-local' : fd.type === 'number' ? 'number' : 'text';
              inp.value = v == null ? '' : fd.type === 'datetime' ? String(v).slice(0, 16) : String(v);
            }
            inp.name = fd.key;
            row.appendChild(inp);
            if (fd.help) row.appendChild(el('small', 'sub', label(fd.help)));
            inputs[fd.key] = {fd: fd, inp: inp};
            f.appendChild(row);
          });
          var ok = el('button', 'btn', w('save')), no = el('button', 'btn ghost', w('cancel'));
          ok.type = 'submit'; no.type = 'button';
          no.addEventListener('click', onCancel);
          var row = el('p', 'carry-actions'); row.appendChild(ok); row.appendChild(no);
          f.appendChild(row);
          f.addEventListener('submit', function (ev) {
            ev.preventDefault();
            var out = {};
            Object.keys(inputs).forEach(function (k) {
              var x = inputs[k];
              out[k] = x.fd.type === 'bool' ? x.inp.checked
                : x.fd.type === 'file' ? Array.prototype.slice.call(x.inp.files || [])
                : x.fd.type === 'number' ? (x.inp.value === '' ? null : Number(x.inp.value)) : x.inp.value;
            });
            onSave(out);
          });
          return f;
        }
        // An edit sends the keys the person changed; a create the ones filled in.
        function changed(a, was, vals) {
          var out = {};
          (a.form || []).forEach(function (fd) {
            var before = was[fd.key];
            before = fd.type === 'bool' ? !!before : fd.type === 'datetime' && before ? String(before).slice(0, 16)
              : before == null ? (fd.type === 'number' ? null : '') : before;
            if (vals[fd.key] !== before && String(vals[fd.key]) !== String(before)) out[fd.key] = vals[fd.key];
          });
          return out;
        }
        function filled(a, vals) {
          var out = {};
          (a.form || []).forEach(function (fd) {
            var v = vals[fd.key];
            if (v === '' || v === null || v === undefined || v === false) return;
            if (fd.type === 'file') return;          // named by `withFiles`, once staged
            out[fd.key] = fd.type === 'datetime' ? String(v).slice(0, 16) : v;
          });
          return out;
        }
        // The files of a form's `file` inputs, staged into the operation: the
        // form names each input's stage id (or ids, for `many`).
        function withFiles(a, vals, form) {
          var files = (a.form || []).filter(function (fd) { return fd.type === 'file' && (vals[fd.key] || []).length; });
          if (!files.length) return Promise.resolve(null);
          var big = [];
          files.forEach(function (fd) {
            vals[fd.key].forEach(function (f) { if (fd.max_bytes && f.size > fd.max_bytes) big.push([f, fd]); });
          });
          if (big.length) {
            alert(w('tooBig', {x: big[0][0].name, n: Math.round(big[0][1].max_bytes / 1048576)}));
            return Promise.reject(null);
          }
          var stages = [];
          return files.reduce(function (chain, fd) {
            return chain.then(function () {
              return stagesOf(vals[fd.key]).then(function (got) {
                form[fd.key] = fd.many ? got.map(function (st) { return st.id; }) : got[0].id;
                got.forEach(function (st) { st.key = fd.key; stages.push(st); });
              });
            });
          }, Promise.resolve()).then(function () { return stages; });
        }
        function queue(ent, a, on, form, stages) {
          // An action with a `file` input adds to an item (its documents, a
          // note): nothing the view could draw yet and none of the item's
          // fields, so no `local:` item and no If-Match, files picked or not.
          var attach = (a.form || []).some(function (fd) { return fd.type === 'file'; });
          var create = a.method === 'POST' && !attach;
          var op = {op_id: uuid(), ent: ent.kind, action: a.id, label: a.label, method: a.method,
                    path: a.path, on: on, create: create, form: form || {}, state: 'queued',
                    tries: 0, at: Date.now()};
          if (attach) {
            op.attach = true; op.target = on; op.stages = stages || [];
          } else if (create) {
            op.makes = makes(a, ent);
            op.target = APP + op.makes + '/local:' + uuid();
          } else {
            op.target = on;
            op.was = Object.assign({}, item(on));
            var t = real(on), earlier = list.some(function (o) { return real(o.target) === t; });
            if (earlier || isLocal(t)) op.after_own = true;
            else op.base_rev = Math.max(copy[t] ? copy[t].rev : 0, etags[t] || 0) || null;
          }
          var tx = db.transaction('outbox', 'readwrite');
          tx.objectStore('outbox').add(op);
          return done(tx).then(function () {
            refresh(true, w('saved'));
            kick();
          }, function (e) { alert(w('storage', {e: e && e.message || e})); });
        }
        function actions(uri) {
          var e = ents[kindOf(uri)], it = item(uri);
          if (!e || items[uri].gone) return;
          var acts = (e.actions || []).filter(function (a) { return a.path.indexOf('{id}') >= 0 && fits(a, it); });
          if (!acts.length) return;
          var row = el('p', 'carry-actions'), panel = el('div');
          acts.forEach(function (a) {
            var b = el('button', 'btn ghost', label(a.label));
            b.type = 'button';
            b.addEventListener('click', function () {
              panel.textContent = '';
              if (a.method === 'DELETE') {
                if (confirm(w('sureDelete', {x: titleOf(uri)}))) queue(e, a, uri, null);
                return;
              }
              var create = a.method === 'POST';
              panel.appendChild(formFor(a, create ? {} : it, function (vals) {
                var form = create ? filled(a, vals) : changed(a, it, vals);
                withFiles(a, vals, form).then(function (stages) {
                  if (!Object.keys(form).length) { panel.textContent = ''; return; }
                  queue(e, a, uri, form, stages);
                }, function (err) { if (err) alert(w('storage', {e: err.message || err})); });
              }, function () { panel.textContent = ''; refresh(); }));
            });
            row.appendChild(b);
          });
          root.appendChild(row);
          root.appendChild(panel);
        }

        // --- the outbox, shown ----------------------------------------------
        function stateWords(op) {
          if (op.state !== 'failed') {
            return op.next_at && op.next_at > Date.now() ? w('retryAt', {t: when(op.next_at)}) : w('waiting');
          }
          var s = op.error.status, b = op.error.body || {};
          if (s === 410) return w('e410');
          if (s === 403) return w('e403');
          if (s === 404) return w('e404');
          return w('eOther', {e: b.error || s});
        }
        function draft(box, op) {
          var a = actionOf(op), byKey = {};
          ((a && a.form) || []).forEach(function (fd) { byKey[fd.key] = fd; });
          var ks = Object.keys(op.form || {});
          if (!ks.length) return;
          var dl = el('dl', 'carry-kv');
          ks.forEach(function (k) {
            dl.appendChild(el('dt', null, byKey[k] ? label(byKey[k].label) : k));
            var names = (op.stages || []).filter(function (st) { return st.key === k; })
              .map(function (st) { return st.name; });
            var dd = el('dd', null, names.length ? names.join(', ') : shown(byKey[k], op.form[k]));
            dl.appendChild(dd);
          });
          box.appendChild(dl);
        }
        function actionOf(op) {
          var e = ents[op.ent];
          return e && (e.actions || []).filter(function (a) { return a.id === op.action; })[0];
        }
        function requeue(op, patch) {
          Object.assign(op, patch || {}, {op_id: uuid(), state: 'queued', error: null, tries: 0, next_at: 0});
          return putOp(db, op).then(function () { refresh(true, w('saved')); kick(); });
        }
        function discard(op) {
          // A create takes with it whatever was made on its `local:` item.
          var gone = list.filter(function (o) {
            return o === op || (op.create && (o.on === op.target || o.target === op.target));
          });
          if (!confirm(gone.length > 1 ? w('sureDiscardN', {n: gone.length - 1}) : w('sureDiscard'))) return;
          var tx = db.transaction('outbox', 'readwrite');
          gone.forEach(function (o) { tx.objectStore('outbox').delete(o.key); });
          // Cancel writes no content: a staged copy is deleted, or expires.
          done(tx).then(function () { gone.forEach(unstage); refresh(true); });
        }
        // 410: made again from what this device last knew, with the draft over it.
        function recreation(op) {
          var was = Object.assign({}, op.was || {}, op.form), k = kindOf(op.target), on, a;
          if (k === 'record' && was.type && was.trip && ents.trip) {
            on = was.trip;
            a = (ents.trip.actions || []).filter(function (x) { return x.id === 'book-' + was.type; })[0];
          } else if (k === 'note' && (was.record || was.trip)) {
            on = was.record || was.trip;
            a = ents[kindOf(on)] && (ents[kindOf(on)].actions || []).filter(function (x) { return x.id === 'note'; })[0];
          }
          if (!a) return null;
          return {ent: kindOf(on), action: a.id, label: a.label, method: a.method, path: a.path, on: on,
                  create: true, makes: k, target: APP + k + '/local:' + uuid(), form: filled(a, was),
                  base_rev: null, after_own: false, was: null};
        }
        function outbox() {
          head(w('outbox'));
          back();
          if (!list.length) { root.appendChild(el('p', 'sub', w('outEmpty'))); return; }
          list.forEach(function (op) {
            var box = el('div', 'carry-op' + (op.state === 'failed' ? ' failed' : ''));
            var t = real(op.target);
            var name = el('strong');
            name.appendChild(document.createTextNode(label(op.label) + ': '));
            name.appendChild(items[t] && !items[t].gone ? refLink(t) : document.createTextNode(op.was ? titleOf(t) : t));
            box.appendChild(name);
            box.appendChild(el('div', 'sub', stateWords(op)));
            draft(box, op);
            var row = el('p', 'carry-actions'), panel = el('div');
            function button(text, fn) {
              var b = el('button', 'btn ghost', text); b.type = 'button';
              b.addEventListener('click', fn); row.appendChild(b);
            }
            var s = op.state === 'failed' ? op.error.status : 0, a = actionOf(op);
            if (s === 410) {
              var again = recreation(op);
              if (again) button(w('recreate'), function () { requeue(op, again); });
            }
            if (s && op.attach) {
              // Fresh stage ids: an expired stage is gone and one attached by a
              // lost earlier try is another's. The store files equal bytes once.
              button(w('again'), function () {
                unstage(op);
                var form = Object.assign({}, op.form), stages = op.stages.map(function (st) {
                  return Object.assign({}, st, {id: uuid(), sent: false});
                });
                (a && a.form || []).forEach(function (fd) {
                  if (fd.type !== 'file') return;
                  var mine = stages.filter(function (st) { return st.key === fd.key; }).map(function (st) { return st.id; });
                  if (mine.length) form[fd.key] = fd.many ? mine : mine[0];
                });
                requeue(op, {form: form, stages: stages});
              });
            } else if (s && s !== 410 && a && a.form) {
              button(w('change'), function () {
                panel.textContent = '';
                var was = op.was || {};
                panel.appendChild(formFor(a, Object.assign({}, was, op.form), function (vals) {
                  var form = op.create ? filled(a, vals) : changed(a, was, vals);
                  var patch = {form: form};
                  requeue(op, patch);
                }, function () { panel.textContent = ''; refresh(); }));
              });
            }
            button(w('discard'), function () { discard(op); });
            box.appendChild(row);
            box.appendChild(panel);
            root.appendChild(box);
          });
        }

        function trips() {
          head(w('trips'));
          var start = ents.trip && (ents.trip.actions || []).filter(function (a) { return a.path.indexOf('{id}') < 0; });
          if (start && start.length) {
            var row = el('p', 'carry-actions'), panel = el('div');
            start.forEach(function (a) {
              var b = el('button', 'btn ghost', label(a.label)); b.type = 'button';
              b.addEventListener('click', function () {
                panel.textContent = '';
                panel.appendChild(formFor(a, {}, function (vals) { queue(ents.trip, a, null, filled(a, vals)); },
                                          function () { panel.textContent = ''; refresh(); }));
              });
              row.appendChild(b);
            });
            root.appendChild(row); root.appendChild(panel);
          }
          var box = el('input', 'carry-search');
          box.type = 'search'; box.placeholder = w('search'); box.setAttribute('aria-label', w('search'));
          root.appendChild(box);
          var hitList = el('div');
          root.appendChild(hitList);
          var every = Object.keys(items).filter(function (u) { return kindOf(u) === 'trip' && here(u); })
            .sort(function (a, b) { return String(item(b).start || '').localeCompare(String(item(a).start || '')); });
          function draw(q) {
            hitList.textContent = '';
            if (q) {
              var hits = Object.keys(items).filter(function (u) {
                return here(u) && JSON.stringify(item(u)).toLowerCase().indexOf(q) >= 0;
              }).slice(0, 100);
              if (!hits.length) hitList.appendChild(el('p', 'sub', w('noHits')));
              hits.forEach(function (u) { hitList.appendChild(card(u)); });
              return;
            }
            var live = every.filter(function (u) { return !item(u).archived; });
            var old = every.filter(function (u) { return item(u).archived; });
            live.forEach(function (u) { hitList.appendChild(card(u)); });
            if (old.length) {
              hitList.appendChild(el('h2', null, w('archived')));
              old.forEach(function (u) { hitList.appendChild(card(u)); });
            }
          }
          box.addEventListener('input', function () { draw(box.value.trim().toLowerCase()); });
          draw('');
        }
        function marks(uri) {
          if (items[uri].gone) root.appendChild(el('p', 'sub carry-pending', w('goes')));
          else if (pend[uri]) root.appendChild(el('p', 'sub carry-pending', w(pend[uri].failed ? 'needsYou' : 'notSent')));
        }
        // A carried file drawn as a picture: the blob is the device's, so the
        // map and a barcode draw with no network (CSP img-src blob:).
        function picture(path, cls, alt) {
          var img = el('img', cls);
          img.alt = alt;
          get(db, 'files', path).then(function (f) { if (f) img.src = URL.createObjectURL(f.blob); });
          return img;
        }
        // The trip's map into `box`, zoomable (static/mapzoom.js): the carried file
        // read as text and copied into the page as an inline SVG, because pinch and
        // drag do not reach an <img>. The picture stays the fallback for a script
        // that did not load or a file that is not a map.
        function mapOf(path, box) {
          var Z = window.hmMapZoom;
          if (!Z) { box.appendChild(picture(path, null, w('map'))); return; }
          get(db, 'files', path).then(function (f) {
            return f && f.blob.text ? f.blob.text() : null;
          }).then(function (src) {
            var svg = src && Z.fromText(src);
            if (!svg) { box.appendChild(picture(path, null, w('map'))); return; }
            box.dataset.zoomIn = w('zoomIn'); box.dataset.zoomOut = w('zoomOut');
            box.dataset.zoomReset = w('resetMap');
            box.appendChild(svg);
            svg.setAttribute('aria-label', w('map'));
            Z.attach(svg);
          });
        }
        function fileLink(file, text) {
          var a = el('a', 'btn ghost', text || file.name || file.path);
          if (have[file.path]) { a.href = BASE + '/' + file.path; openFile(file.path, a); }
          else { a.title = w('network'); a.setAttribute('aria-disabled', 'true'); }
          return a;
        }
        // The trip page's download row from the copy: the kit, the calendar
        // and the passes are required resources, so every export it offers is
        // here with no network (hmtrip#137).
        function takeAway(uri, it) {
          var row = el('p', 'carry-actions carry-take');
          var fl = {};
          ((ents.trip && ents.trip.fields) || []).forEach(function (f) { fl[f.key] = label(f.label); });
          if (it.kit) row.appendChild(fileLink(it.kit, fl.kit));
          if (it.calendar) row.appendChild(fileLink(it.calendar, fl.calendar));
          var cards = (it.pass_cards || []).filter(here);
          if (cards.length) {
            var a = el('a', 'btn ghost', w('passes') + ' · ' + cards.length);
            a.href = '#/passes/' + idOf(uri);
            row.appendChild(a);
          }
          if (row.childNodes.length) root.appendChild(row);
        }
        function trip(uri) {
          var it = item(uri);
          head(titleOf(uri));
          if (it.when) root.appendChild(el('p', 'sub', it.when));
          marks(uri);
          back();
          takeAway(uri, it);
          actions(uri);
          if (it.map && have[it.map]) {
            var m = el('div', 'carry-map');
            root.appendChild(m);
            mapOf(it.map, m);
          }
          section(w('gaps'), (it.gaps || []).filter(function (g) { return items[g] && !item(g).ignored; }));
          section(w('itinerary'), it.itinerary);
          section(w('docs'), it.documents);
          section(w('notes'), it.notes);
        }
        // The Passes page from the copy: the same cards, the barcode drawn from
        // its carried PNG, the .pkpass handed to Wallet from the device.
        function passes(uri) {
          var it = item(uri);
          head(titleOf(uri) + ' — ' + w('passes'));
          var a = el('a', null, '← ' + titleOf(uri)); a.href = link(uri);
          root.appendChild(el('p')).appendChild(a);
          var box = el('div', 'passes');
          (it.pass_cards || []).filter(here).forEach(function (p) {
            var c = item(p), card = el('article', 'pass');
            var top = el('header');
            top.appendChild(el('span', 'pass-title', c.title || ''));
            top.appendChild(el('span', 'pass-ref', c.ref || ''));
            card.appendChild(top);
            var code = el('div', 'pass-code-box');
            if (c.symbol && have[c.symbol]) code.appendChild(picture(c.symbol, 'pass-code', label(c.title)));
            else code.appendChild(el('p', 'sub', c.message || w('network')));
            card.appendChild(code);
            card.appendChild(el('div', 'pass-who', c.who || ''));
            var dl = el('dl', 'pass-fields');
            for (var n = 1; n <= 4; n++) {
              if (!c['field' + n + '_label'] && !c['field' + n + '_value']) continue;
              var d = el('div');
              d.appendChild(el('dt', null, c['field' + n + '_label'] || ''));
              d.appendChild(el('dd', null, c['field' + n + '_value'] || ''));
              dl.appendChild(d);
            }
            card.appendChild(dl);
            if (c.original) {
              var wl = fileLink(c.original, w('wallet'));
              wl.className = 'btn wallet';
              card.appendChild(wl);
            }
            box.appendChild(card);
          });
          root.appendChild(box);
        }
        function one(uri) {
          head(titleOf(uri));
          marks(uri);
          back();
          if (kindOf(uri) === 'document') {
            var pages = (items[uri].resources || []).filter(function (r) { return /\/page\/\d+\.jpg$/.test(r.path); });
            pages.forEach(function (r) {
              if (!have[r.path]) return;
              var img = el('img', 'carry-page');
              img.alt = w('pages');
              get(db, 'files', r.path).then(function (f) { if (f) img.src = URL.createObjectURL(f.blob); });
              root.appendChild(img);
            });
          }
          fields(uri);
          actions(uri);
        }
        root.textContent = '';
        if (shownNote) root.appendChild(el('p', 'carry-saved', shownNote)).setAttribute('role', 'status');
        // Any hash is the view's own navigation, `#/` the trip list. Only
        // with none does the URL the worker answered for say what to open.
        var h = location.hash.replace(/^#\/?/, '');
        var target = null;
        var onPasses = false;
        if (h === 'outbox') return outbox();
        if (h.indexOf('passes/') === 0) { onPasses = true; target = APP + 'trip/' + h.slice(7); }
        else if (h) target = real(APP + h);
        else if (!location.hash) {
          var t = new URLSearchParams(location.search).get('trip');
          if (t) target = APP + 'trip/' + t;
          // The worker answers a failed `/passes?trip=` with this page too.
          onPasses = !!t && /\/passes\/?$/.test(location.pathname);
        }
        if (!target) return trips();
        if (!items[target]) { head(); root.appendChild(el('p', 'sub', w('notHere'))); return back(); }
        if (onPasses && kindOf(target) === 'trip') return passes(target);
        if (kindOf(target) === 'trip') return trip(target);
        return one(target);
      });
    }).catch(function () {});
  }
  // Redrawn after a write and after a sync, never under an open form: the
  // person's typing outweighs a fresher copy. "Saved" stays until the person
  // moves on; the sync a save starts redraws at once and must not take it away.
  var shownNote = null;
  function refresh(force, note) {
    var root = document.getElementById('carry-view');
    if (!root || !viewing) return;
    if (!force && root.querySelector('form.carry-form')) return;
    if (note) shownNote = note;
    view(viewing);
  }
  function kick() {
    if (viewing && navigator.onLine) syncOnce(viewing).then(function () { refresh(); });
  }

  // --- sign-out wipes ------------------------------------------------------
  function waiting(account) {
    return open(account).then(function (db) {
      return req(db.transaction('outbox').objectStore('outbox').count())
        .then(function (n) { db.close(); return n; });
    }).catch(function () { return 0; });
  }
  function guardSignOut() {
    var out = document.querySelector('form[action="/_hmc/logout"]');
    if (!out) return;
    out.addEventListener('submit', function (ev) {
      var account = store(LAST);
      if (!account || out.dataset.wiped) return;
      ev.preventDefault();
      var go = function () { out.dataset.wiped = '1'; out.submit(); };
      // Unsent changes are the one thing a wipe loses for good: asked first.
      waiting(account).then(function (n) {
        if (n && !confirm(w('outLost', {n: n}))) return;
        unstore(LAST);
        var t = setTimeout(go, 3000);
        wipe(account).then(function () { clearTimeout(t); go(); });
      });
    });
  }

  // --- start ---------------------------------------------------------------
  function start() {
    if (!('indexedDB' in window)) return;
    guardSignOut();
    var offlinePage = !!document.getElementById('carry-view');
    var known = store(LAST);
    if (offlinePage) {
      // The worker answered from its shell: there is no network to ask whose
      // copy this is, so it is the last account that synced on this device.
      if (store(NS + ':lang') === 'ru') lang = 'ru';
      if (known && store(NS + ':' + known + ':consent') === 'yes') {
        view(known).then(kick);
        window.addEventListener('hashchange', function () { shownNote = null; refresh(true); window.scrollTo(0, 0); });
        window.addEventListener('online', kick);
      }
      return;
    }
    getJSON('carry/who').then(function (r) {
      if (r.status !== 200 || !r.body || !r.body.account) return;
      var account = r.body.account;
      lang = r.body.language === 'ru' ? 'ru' : 'en';
      store(NS + ':lang', lang);
      return consent(account).then(function (yes) {
        if (!yes) return;
        store(LAST, account);
        var run = function () { return syncOnce(account); };
        open(account).then(function (db) {
          return Promise.all([get(db, 'meta', 'complete'), ops(db)]).then(function (m) {
            var c = m[0];
            db.close();
            if (c) say(w('synced', {t: when(c.at)}));
            sayOutbox(m[1]);
            if (!c || Date.now() - c.at > FRESH || m[1].length) run();
          });
        }).catch(function (e) { say(w('storage', {e: e && e.message || e})); });
        window.addEventListener('online', run);
        setInterval(function () { if (document.visibilityState === 'visible') run(); }, EVERY);
      });
    }).catch(function () {});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
