// Stonks status page. Reads Gatus's public v1 JSON API on the same server
// and draws the verdict, notices, parts with 30-day bars, and past
// incidents. No framework, no outside request: every fetch goes to this
// page's own server. Never stalls (P49): every request times out after 8 s,
// at most 4 run at once, a failed refresh keeps the last good data and says
// so, and refreshing pauses while the tab is hidden.
(function () {
  'use strict';

  var TIMEOUT_MS = 8000;
  var MAX_ACTIVE = 4;
  var BOARD_MS = 60 * 1000;
  var HISTORY_MS = 5 * 60 * 1000;
  var LATE_MS = 3 * 60 * 1000;
  var DAYS = 30;
  var INCIDENT_DAYS = 14;
  var WARN_MINUTES = 30;
  var DASH = '\u2013'; // en dash, for an unknown figure
  var SVGNS = 'http://www.w3.org/2000/svg';

  var LINES = {
    rising: 'M7.5 20 12.5 15 16.5 18.5 24.5 11',
    step: 'M7.5 20 12.5 15 18 15 24.5 11',
    broken: 'M7.5 20 12.5 15 16.5 18.5 20.5 14.5 24.5 21',
    gap: 'M7.5 20 12.5 15M16.5 18.5 24.5 11',
  };
  // Pill glyphs on a 12 grid.
  var PILL_GLYPHS = {
    up: 'M1.5 9 4.5 6 6.5 7.5 10.5 3',
    down: 'M1.5 9 4.5 6 6.5 7.5 8.5 5.5 10.5 9.5',
    warn: 'M1.5 9 4.5 6 7 6 10.5 3',
    none: 'M2.5 6H9.5',
  };

  // --- Small helpers ---------------------------------------------------
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function svgEl(tag, attrs) {
    var n = document.createElementNS(SVGNS, tag);
    for (var k in attrs) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    return n;
  }
  function glyph(state, size) {
    var s = svgEl('svg', { viewBox: '0 0 12 12', width: size || 12, height: size || 12, 'aria-hidden': 'true', focusable: 'false' });
    s.appendChild(svgEl('path', { d: PILL_GLYPHS[state] || PILL_GLYPHS.none }));
    return s;
  }
  function pill(state, words) {
    var p = el('span', 'pill');
    p.setAttribute('data-state', state);
    p.appendChild(glyph(state));
    p.appendChild(el('span', null, words));
    return p;
  }
  function num(text, cls) { return el('span', 'num' + (cls ? ' ' + cls : ''), text); }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  // Moves a node only when it is not already in place, so a focused
  // button inside it keeps focus across the minute refresh.
  function placeAt(parent, node, index) {
    if (parent.children[index] !== node) parent.insertBefore(node, parent.children[index] || null);
  }
  function sanitizeKey(s) {
    // Gatus's own key rule (config/key/key.go).
    return String(s).trim().toLowerCase().replace(/[\/_.,\s#+&]/g, '-');
  }
  function ts(v) {
    var t = Date.parse(v);
    return isFinite(t) ? t : NaN;
  }

  // --- Time ------------------------------------------------------------
  var skew = 0; // server clock minus this browser's clock, from the Date header
  function now() { return Date.now() + skew; }
  var fmtTime = safeFormat({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  var fmtDay = safeFormat({ weekday: 'short', day: 'numeric', month: 'short' });
  var fmtDayShort = safeFormat({ day: 'numeric', month: 'short' });
  var fmtDayLong = safeFormat({ weekday: 'long', day: 'numeric', month: 'long' });
  function safeFormat(opts) {
    try { return new Intl.DateTimeFormat(undefined, opts); } catch (e) { return new Intl.DateTimeFormat('en-GB', opts); }
  }
  function time(t) { return isFinite(t) ? fmtTime.format(new Date(t)) : DASH; }
  function zoneLabel() {
    var off = -new Date().getTimezoneOffset();
    var sign = off >= 0 ? '+' : '-';
    off = Math.abs(off);
    var h = String(Math.floor(off / 60)).padStart(2, '0');
    var m = String(off % 60).padStart(2, '0');
    return 'UTC' + sign + h + ':' + m;
  }
  function dayStart(t) { var d = new Date(t); d.setHours(0, 0, 0, 0); return d.getTime(); }
  function addDays(t, n) { var d = new Date(t); d.setDate(d.getDate() + n); return d.getTime(); }
  function minutesText(min) {
    var m = Math.max(1, Math.round(min));
    if (m < 60) return m + ' min';
    var h = Math.floor(m / 60);
    var r = m % 60;
    return h + ' h' + (r ? ' ' + r + ' min' : '');
  }
  function pct(x) {
    if (typeof x !== 'number' || !isFinite(x) || x < 0) return DASH;
    if (x >= 1) return '100%';
    return (Math.floor(x * 10000) / 100).toFixed(2) + '%';
  }

  // --- Fetching: 8 s timeout, at most 4 at once ----------------------
  var active = 0;
  var queue = [];
  function pump() {
    while (active < MAX_ACTIVE && queue.length) {
      var job = queue.shift();
      active++;
      job.run().then(job.ok, job.fail).then(function () { active--; pump(); });
    }
  }
  function limited(run) {
    return new Promise(function (ok, fail) { queue.push({ run: run, ok: ok, fail: fail }); pump(); });
  }
  function getJSON(path) {
    return limited(function () {
      var ctl = typeof AbortController === 'function' ? new AbortController() : null;
      var timer = setTimeout(function () { if (ctl) ctl.abort(); }, TIMEOUT_MS);
      return fetch(path, {
        signal: ctl ? ctl.signal : undefined,
        cache: 'no-store',
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      }).then(function (r) {
        var d = Date.parse(r.headers.get('Date') || '');
        if (isFinite(d)) skew = d - Date.now();
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).finally(function () { clearTimeout(timer); });
    });
  }

  // --- State -----------------------------------------------------------
  var S = {
    spec: null, // parts.json
    statuses: null, // last good /endpoints/statuses
    announcements: null,
    lastOk: NaN,
    failed: false,
    verdict: null,
    cur: null, // this draw's verdict, computed before the rows
    rows: {}, // key -> row record
    hist: {}, // key -> { events, results, u24, u7, u30, rt, at, detailAt }
    near: {}, // group id -> true when near the viewport
    open: null,
    wantOpen: null,
    showOlder: false,
  };
  var defaultSpec = { verdictGroup: 'Status', verdictCheck: 'All systems normal', updatingCheck: 'No update in progress', appGroup: 'Console and API', appParts: ['Web console', 'API'], monitorParts: ['Monitoring'], groups: [], parts: [] };

  function specPart(name) {
    var parts = (S.spec && S.spec.parts) || [];
    for (var i = 0; i < parts.length; i++) if (parts[i].name === name) return parts[i];
    return null;
  }

  // --- Theme button ----------------------------------------------------
  function effectiveTheme() {
    var t = document.documentElement.getAttribute('data-theme');
    if (t === 'dark' || t === 'light') return t;
    if (document.documentElement.classList.contains('dark')) return 'dark';
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  function syncThemeButton() {
    var b = $('theme-btn');
    if (!b) return;
    var eff = effectiveTheme();
    b.setAttribute('data-effective', eff);
    b.setAttribute('aria-label', eff === 'dark' ? 'Use light theme' : 'Use dark theme');
  }
  function initTheme() {
    var b = $('theme-btn');
    if (!b) return;
    syncThemeButton();
    b.addEventListener('click', function () {
      var next = effectiveTheme() === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      document.documentElement.classList.remove('dark');
      document.cookie = 'theme=' + next + '; Path=/; Max-Age=31536000; SameSite=Lax';
      syncThemeButton();
    });
    if (window.matchMedia) {
      var mq = window.matchMedia('(prefers-color-scheme: dark)');
      if (mq.addEventListener) mq.addEventListener('change', syncThemeButton);
    }
  }

  // --- Data shaping ----------------------------------------------------
  function lastResult(st) {
    var rs = (st && st.results) || [];
    var best = null;
    for (var i = 0; i < rs.length; i++) {
      var t = ts(rs[i].timestamp);
      if (isFinite(t) && (!best || t > best.t)) best = { t: t, ok: rs[i].success === true };
    }
    return best;
  }
  function split() {
    var spec = S.spec || defaultSpec;
    var verdict = null;
    var updating = null;
    var parts = [];
    (S.statuses || []).forEach(function (st) {
      if (!st || typeof st.name !== 'string') return;
      if ((st.group || '') === spec.verdictGroup) {
        if (st.name === spec.verdictCheck) verdict = st;
        if (st.name === spec.updatingCheck) updating = st;
        return;
      }
      parts.push(st);
    });
    return { verdict: verdict, updating: updating, parts: parts };
  }

  function isAppPart(st) {
    var spec = S.spec || defaultSpec;
    return st.group === spec.appGroup && (spec.appParts || []).indexOf(st.name) >= 0;
  }
  function appKeys() {
    return split().parts.filter(isAppPart).map(function (st) { return st.key; });
  }
  // The platform monitor's own check: while it fails, the parts the
  // monitor reports on (monitor: true) are unknown, not down.
  function isMonitorProbe(st) {
    var spec = S.spec || defaultSpec;
    return (spec.monitorParts || []).indexOf(st.name) >= 0;
  }
  function monitorKeys() {
    return split().parts.filter(isMonitorProbe).map(function (st) { return st.key; });
  }
  function fromMonitor(st) { return !!(specPart(st.name) || {}).monitor; }
  // Down intervals [start, end] from a part's events, the open one ending now.
  function downIntervals(events) {
    var evs = (events || []).map(function (e) { return { t: ts(e.timestamp), type: e.type }; })
      .filter(function (e) { return isFinite(e.t); })
      .sort(function (a, b) { return a.t - b.t; });
    var out = [];
    var openAt = NaN;
    evs.forEach(function (e) {
      if (e.type === 'UNHEALTHY') { if (!isFinite(openAt)) openAt = e.t; }
      else if (isFinite(openAt)) { out.push([openAt, e.t]); openAt = NaN; }
    });
    if (isFinite(openAt)) out.push([openAt, now()]);
    return out;
  }
  // While the console or API is down, the parts the console's board reports
  // on are unknown, not down: that time never counts as their downtime.
  function appDownIntervals() { return sourceDownIntervals(appKeys()); }
  // The same for the parts the platform monitor reports on.
  function monitorDownIntervals() { return sourceDownIntervals(monitorKeys()); }
  function sourceDownIntervals(keys) {
    var all = [];
    keys.forEach(function (k) {
      var h = S.hist[k];
      if (h && h.events) all = all.concat(downIntervals(h.events));
    });
    // Checks run a minute apart, so a board part fails up to a minute
    // before or after the app's own check does: pad by one check.
    return all.map(function (iv) { return [iv[0] - BOARD_MS, iv[1] + BOARD_MS]; });
  }
  function subtract(intervals, cut) {
    var out = intervals.slice();
    cut.forEach(function (c) {
      var next = [];
      out.forEach(function (iv) {
        if (c[1] <= iv[0] || c[0] >= iv[1]) { next.push(iv); return; }
        if (c[0] > iv[0]) next.push([iv[0], c[0]]);
        if (c[1] < iv[1]) next.push([c[1], iv[1]]);
      });
      out = next;
    });
    return out;
  }

  // --- Verdict banner --------------------------------------------------
  function computeVerdict() {
    var spec = S.spec || defaultSpec;
    if (!S.statuses) {
      if (S.failed) return { id: 'failed', tone: 'neutral', line: LINES.gap, title: 'Checks did not load', sentence: 'The status service did not answer. Trying again in a minute.' };
      return { id: 'loading', tone: 'neutral', line: LINES.rising, title: 'Checking Stonks', sentence: 'The first results arrive within a minute.' };
    }
    var sp = split();
    var newest = NaN;
    var down = [];
    var appDown = false;
    var monitorDown = false;
    var any = false;
    sp.parts.forEach(function (st) {
      var lr = lastResult(st);
      if (lr && !lr.ok && isMonitorProbe(st)) monitorDown = true;
    });
    sp.parts.forEach(function (st) {
      var lr = lastResult(st);
      if (!lr) return;
      any = true;
      if (!(newest >= lr.t)) newest = lr.t;
      if (!lr.ok) {
        // A silent monitor says nothing about the parts it reports on.
        if (monitorDown && fromMonitor(st)) return;
        down.push(st);
        if (isAppPart(st)) appDown = true;
      }
    });
    var late = any && now() - newest > LATE_MS;
    // The updating check fails too when the monitor does not answer: only
    // a monitor that answers can say an update is under way.
    var ur = lastResult(sp.updating);
    var updating = !!(ur && !ur.ok && !monitorDown);
    var flags = { appDown: appDown, monitorDown: monitorDown, updating: updating, late: late, newest: newest };
    function v(o) { for (var k in flags) o[k] = flags[k]; return o; }
    if (!any) return { id: 'loading', tone: 'neutral', line: LINES.rising, title: 'Checking Stonks', sentence: 'The first results arrive within a minute.' };
    if (late) {
      return v({ id: 'late', tone: 'neutral', line: LINES.gap, title: 'Checks are late', sentence: 'The last check ran at ' + time(newest) + '. The parts below show that result.' });
    }
    if (appDown && updating) {
      return v({ id: 'updating', tone: 'warn', line: LINES.step, title: 'Stonks is updating', sentence: 'A new version is being installed, so the console and API are briefly away. Checks continue every minute.' });
    }
    if (appDown) {
      return v({ id: 'app-down', tone: 'down', line: LINES.broken, title: 'Stonks is down', sentence: 'The console and API do not answer, so the parts they report on show no record. Checks continue every minute.' });
    }
    if (down.length) {
      return v({ id: 'partial:' + down.map(function (d) { return d.key; }).join(','), tone: 'down', line: LINES.broken, title: 'Partial outage', down: down });
    }
    var vr = lastResult(sp.verdict);
    if (vr && !vr.ok) {
      return v({ id: 'degraded', tone: 'warn', line: LINES.step, title: 'Stonks is running with reduced service', sentence: 'Every part below passed its last check. Some may be slower or do less.' });
    }
    return v({ id: 'normal', tone: 'up', line: LINES.rising, title: 'All systems normal', sentence: 'Every part passed its last check at ' + time(newest) + '.' });
  }

  function renderBanner() {
    var v = S.cur || computeVerdict();
    var banner = $('banner');
    var sentence = $('banner-sentence');
    var changed = !S.verdict || S.verdict.id !== v.id;
    banner.setAttribute('data-tone', v.tone);
    banner.setAttribute('data-verdict', v.id.split(':')[0]);
    $('banner-line').setAttribute('d', v.line);
    $('banner-title').textContent = v.title;
    clear(sentence);
    if (v.down) {
      sentence.appendChild(document.createTextNode('Down now: '));
      v.down.forEach(function (st, i) {
        if (i) sentence.appendChild(document.createTextNode(', '));
        var a = el('a', null, st.name);
        a.href = '/endpoints/' + encodeURIComponent(st.key);
        a.addEventListener('click', function (e) { e.preventDefault(); openRow(st.key, true); });
        sentence.appendChild(a);
      });
      sentence.appendChild(document.createTextNode('.'));
    } else {
      sentence.textContent = v.sentence;
    }
    if (changed) {
      var text = banner.querySelector('.banner-text');
      text.classList.remove('is-swapping');
      void text.offsetWidth;
      if (S.verdict) text.classList.add('is-swapping');
      // Announce only a change of verdict, never the minute tick.
      if (v.id !== 'loading') $('verdict-live').textContent = v.title + '. ' + sentence.textContent;
    }
    S.verdict = v;
  }

  function renderMeta() {
    var meta = $('meta');
    clear(meta);
    if (isFinite(S.lastOk)) {
      meta.appendChild(document.createTextNode('Updated '));
      meta.appendChild(num(time(S.lastOk)));
      meta.appendChild(document.createTextNode(', times in your time zone ('));
      meta.appendChild(num(zoneLabel()));
      meta.appendChild(document.createTextNode(').'));
    } else {
      meta.textContent = S.failed ? 'No check has loaded yet.' : 'Waiting for the first check.';
    }
    $('foot-zone').textContent = 'Times in your time zone (' + zoneLabel() + ').';
  }

  function renderRefreshNote() {
    var note = $('refresh-note');
    // A failed first load is the banner's own state, so it speaks once.
    if (!S.failed || !isFinite(S.lastOk)) { note.hidden = true; return; }
    note.hidden = false;
    note.textContent = 'Could not refresh. Showing the check from ' + time(S.lastOk) + '. Trying again in a minute.';
  }

  // --- Notices and past incidents --------------------------------------
  var KIND = { outage: 'Outage', warning: 'Warning', information: 'Planned work', operational: 'Resolved', none: 'Notice' };
  function announcementList() {
    return (S.announcements || []).filter(function (a) {
      return a && typeof a.message === 'string' && isFinite(ts(a.timestamp));
    }).sort(function (a, b) { return ts(b.timestamp) - ts(a.timestamp); });
  }
  function renderNotices() {
    var list = announcementList().filter(function (a) { return !a.archived; });
    var sec = $('notices');
    var ol = $('notice-list');
    clear(ol);
    sec.hidden = list.length === 0;
    list.forEach(function (a) {
      var t = ts(a.timestamp);
      var type = KIND[a.type] ? a.type : 'none';
      var li = el('li', 'notice');
      li.setAttribute('data-type', type);
      var head = el('p', 'notice-head');
      head.appendChild(el('span', 'notice-kind', KIND[type]));
      var when = el('span', 'notice-when');
      when.appendChild(num(time(t)));
      when.appendChild(document.createTextNode(' ' + fmtDay.format(new Date(t))));
      head.appendChild(when);
      li.appendChild(head);
      li.appendChild(el('p', 'notice-text', a.message));
      ol.appendChild(li);
    });
  }

  function incidentDay(dayT, items) {
    var row = el('div', 'day');
    row.appendChild(el('h3', null, fmtDayLong.format(new Date(dayT))));
    var box = el('div', 'day-items');
    if (!items.length) box.appendChild(el('p', 'muted-row', 'No incidents.'));
    items.forEach(function (a) {
      var t = ts(a.timestamp);
      var type = KIND[a.type] ? a.type : 'none';
      var it = el('div', 'incident');
      var head = el('p', 'incident-head');
      head.appendChild(el('span', 'incident-kind', KIND[type]));
      var tm = el('span', 'incident-time');
      tm.appendChild(num(time(t)));
      head.appendChild(tm);
      it.appendChild(head);
      it.appendChild(el('p', 'incident-text', a.message));
      box.appendChild(it);
    });
    row.appendChild(box);
    return row;
  }
  function renderHistory() {
    var box = $('history-list');
    clear(box);
    if (!S.announcements) { box.appendChild(el('p', 'muted-row', S.failed && !S.statuses ? 'Past incidents did not load.' : 'Past incidents load with the first check.')); return; }
    var past = announcementList().filter(function (a) { return a.archived; });
    var today = dayStart(now());
    var cutoff = addDays(today, -(INCIDENT_DAYS - 1));
    var recent = past.filter(function (a) { return ts(a.timestamp) >= cutoff; });
    var older = past.filter(function (a) { return ts(a.timestamp) < cutoff; });
    if (!recent.length) {
      var row = el('p', 'empty-row');
      var s = svgEl('svg', { viewBox: '0 0 32 32', width: 22, height: 22, 'aria-hidden': 'true', focusable: 'false' });
      s.appendChild(svgEl('path', { d: LINES.rising }));
      row.appendChild(s);
      row.appendChild(document.createTextNode('No incidents in the last 14 days.'));
      box.appendChild(row);
    } else {
      // Runs of quiet days fold into one muted line, so real entries stand out.
      var quietNewest = NaN, quietOldest = NaN;
      var flush = function () {
        if (!isFinite(quietNewest)) return;
        var text = quietNewest === quietOldest
          ? 'No incidents on ' + fmtDay.format(new Date(quietNewest)) + '.'
          : 'No incidents from ' + fmtDay.format(new Date(quietOldest)) + ' to ' + fmtDay.format(new Date(quietNewest)) + '.';
        box.appendChild(el('p', 'quiet-days', text));
        quietNewest = quietOldest = NaN;
      };
      for (var i = 0; i < INCIDENT_DAYS; i++) {
        var d = addDays(today, -i);
        var next = addDays(d, 1);
        var items = recent.filter(function (a) { var t = ts(a.timestamp); return t >= d && t < next; });
        if (!items.length) {
          if (!isFinite(quietNewest)) quietNewest = d;
          quietOldest = d;
          continue;
        }
        flush();
        box.appendChild(incidentDay(d, items));
      }
      flush();
    }
    if (older.length) {
      if (S.showOlder) {
        var byDay = {};
        var order = [];
        older.forEach(function (a) {
          var d0 = dayStart(ts(a.timestamp));
          if (!byDay[d0]) { byDay[d0] = []; order.push(d0); }
          byDay[d0].push(a);
        });
        order.forEach(function (d0) { box.appendChild(incidentDay(d0, byDay[d0])); });
      } else {
        var btn = el('button', 'btn-secondary', 'Show older incidents');
        btn.type = 'button';
        btn.addEventListener('click', function () { S.showOlder = true; renderHistory(); });
        box.appendChild(btn);
      }
    }
  }

  // --- 30-day bars from events ------------------------------------------
  function dayCells(events, results, exclude) {
    var evs = (events || []).map(function (e) { return { t: ts(e.timestamp), type: e.type }; })
      .filter(function (e) { return isFinite(e.t); })
      .sort(function (a, b) { return a.t - b.t; });
    var end = now();
    var recordStart = evs.length ? evs[0].t : NaN;
    if (!isFinite(recordStart)) {
      var lr = (results || []).map(function (r) { return ts(r.timestamp); }).filter(isFinite).sort();
      if (lr.length) recordStart = lr[0];
    }
    var downs = downIntervals(events);
    if (exclude && exclude.length) downs = subtract(downs, exclude);
    var today = dayStart(end);
    var cells = [];
    for (var i = DAYS - 1; i >= 0; i--) {
      var ds = addDays(today, -i);
      var de = Math.min(addDays(ds, 1), end);
      var cell = { start: ds, today: i === 0, tone: 'none', minutes: 0 };
      if (isFinite(recordStart) && de > recordStart) {
        var from = Math.max(ds, recordStart);
        var ms = 0;
        downs.forEach(function (iv) {
          var a = Math.max(iv[0], from);
          var b = Math.min(iv[1], de);
          if (b > a) ms += b - a;
        });
        cell.minutes = ms / 60000;
        cell.tone = ms <= 0 ? 'up' : cell.minutes < WARN_MINUTES ? 'warn' : 'down';
      }
      cells.push(cell);
    }
    return { cells: cells, recordStart: recordStart };
  }
  function cellTitle(c) {
    var d = fmtDay.format(new Date(c.start));
    if (c.tone === 'none') return d + ', no record';
    if (c.tone === 'up') return d + ', no downtime';
    return d + ', down ' + minutesText(c.minutes);
  }
  function stripSummary(cells) {
    var up = 0, none = 0, bad = [];
    cells.forEach(function (c) { if (c.tone === 'up') up++; else if (c.tone === 'none') none++; else bad.push(c); });
    var parts = [];
    if (up) parts.push(up + (up === 1 ? ' day' : ' days') + ' with no downtime');
    bad.forEach(function (c) { parts.push(fmtDay.format(new Date(c.start)) + ' down ' + minutesText(c.minutes)); });
    if (none) parts.push(none + (none === 1 ? ' day' : ' days') + ' with no record');
    return 'Last 30 days: ' + (parts.length ? parts.join(', ') : 'no record') + '.';
  }
  function emptyStrip(strip) {
    clear(strip);
    for (var i = 0; i < DAYS; i++) {
      var c = el('span', 'cell' + (i === DAYS - 1 ? ' is-today' : ''));
      c.setAttribute('data-tone', 'pending');
      strip.appendChild(c);
    }
    strip.setAttribute('aria-label', 'Last 30 days: loading.');
  }

  // --- Part rows -------------------------------------------------------
  function groupId(g) { return 'group-' + sanitizeKey(g); }
  function buildGroups(parts) {
    var spec = S.spec || defaultSpec;
    var order = (spec.groups || []).slice();
    parts.forEach(function (st) { if (order.indexOf(st.group) < 0) order.push(st.group); });
    var byGroup = {};
    parts.forEach(function (st) { (byGroup[st.group] = byGroup[st.group] || []).push(st); });
    var names = (spec.parts || []).map(function (p) { return p.name; });
    var out = [];
    order.forEach(function (g) {
      var list = byGroup[g];
      if (!list || !list.length) return;
      list.sort(function (a, b) {
        var ia = names.indexOf(a.name), ib = names.indexOf(b.name);
        if (ia < 0) ia = 1e6;
        if (ib < 0) ib = 1e6;
        return ia - ib || a.name.localeCompare(b.name);
      });
      out.push({ name: g, parts: list });
    });
    return out;
  }

  var observer = null;
  function observe(section) {
    if (!('IntersectionObserver' in window)) { S.near[section.id] = true; return; }
    if (!observer) {
      observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) { S.near[e.target.id] = e.isIntersecting; });
        refreshHistories();
      }, { rootMargin: '800px 0px' });
    }
    observer.observe(section);
  }

  function makeRow(st) {
    var key = st.key;
    var sp = specPart(st.name) || {};
    var li = el('li', 'part');
    li.id = 'part-' + key;
    var line = el('div', 'part-line');
    var btn = el('button', 'part-toggle');
    btn.type = 'button';
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-controls', 'details-' + key);
    btn.appendChild(el('span', 'chev'));
    var name = el('span', 'part-name', st.name);
    btn.appendChild(name);
    btn.appendChild(el('span', 'sr-only', ', details'));
    btn.addEventListener('click', function () { toggleRow(key); });
    line.appendChild(btn);
    var pillBox = el('span', 'pill-box');
    line.appendChild(pillBox);
    var up = el('span', 'uptime');
    line.appendChild(up);
    li.appendChild(line);

    var strip = el('div', 'strip');
    strip.setAttribute('role', 'img');
    emptyStrip(strip);
    li.appendChild(strip);
    var axis = el('div', 'strip-axis');
    axis.setAttribute('aria-hidden', 'true');
    axis.appendChild(el('span', null, '30 days ago'));
    axis.appendChild(el('span', null, 'Today'));
    li.appendChild(axis);
    var note = el('p', 'strip-note');
    note.hidden = true;
    li.appendChild(note);

    var details = el('div', 'details');
    details.id = 'details-' + key;
    var inner = el('div', 'details-in');
    var body = el('div', 'details-body');
    inner.appendChild(body);
    details.appendChild(inner);
    li.appendChild(details);

    return { key: key, name: st.name, spec: sp, li: li, btn: btn, pillBox: pillBox, up: up, strip: strip, note: note, details: details, body: body, status: st };
  }

  function renderParts() {
    var sp = split();
    var groups = buildGroups(sp.parts);
    var host = $('parts');
    var seen = {};
    var seenGroups = {};
    groups.forEach(function (g, gi) {
      var id = groupId(g.name);
      var sec = document.getElementById(id);
      if (!sec) {
        sec = el('section', 'section group');
        sec.id = id;
        sec.setAttribute('aria-labelledby', id + '-h');
        var head = el('div', 'section-head');
        var h = el('h2', null, g.name);
        h.id = id + '-h';
        head.appendChild(h);
        head.appendChild(el('span', 'group-pill'));
        sec.appendChild(head);
        sec.appendChild(el('ul', 'rows'));
        observe(sec);
      }
      var ul = sec.querySelector('.rows');
      var downCount = 0, recorded = 0;
      g.parts.forEach(function (st, pi) {
        var r = S.rows[st.key];
        if (!r) r = S.rows[st.key] = makeRow(st);
        r.status = st;
        r.group = id;
        seen[st.key] = true;
        updateRowState(r);
        var lr = lastResult(st);
        if (lr && !unknownNow(r)) { recorded++; if (!lr.ok) downCount++; }
        placeAt(ul, r.li, pi);
      });
      var gp = sec.querySelector('.group-pill');
      clear(gp);
      var cur = S.cur || {};
      if (cur.late && recorded) {
        gp.appendChild(pill('none', 'Checks late'));
      } else if (downCount) {
        var p = pill('down', '');
        p.lastChild.appendChild(num(String(downCount)));
        p.lastChild.appendChild(document.createTextNode(' down'));
        gp.appendChild(p);
      } else if (recorded) gp.appendChild(pill('up', 'All working'));
      else gp.appendChild(pill('none', 'No record'));
      seenGroups[id] = true;
      placeAt(host, sec, gi);
    });
    Object.keys(S.rows).forEach(function (k) {
      if (!seen[k]) { S.rows[k].li.remove(); delete S.rows[k]; }
    });
    Array.prototype.slice.call(host.children).forEach(function (n) {
      if (!seenGroups[n.id]) n.remove();
    });
    if (!groups.length) host.appendChild(el('p', 'muted-row', 'No parts are being checked right now.'));
  }

  // A part the console's board reports on is unknown while the console or
  // API is down: the board cannot answer, so its failure says nothing.
  // The same holds for a part the platform monitor reports on while the
  // monitor itself does not answer.
  function unknownNow(r) {
    if (!r.spec || !S.cur) return false;
    return !!((r.spec.board && S.cur.appDown) || (r.spec.monitor && S.cur.monitorDown));
  }
  function updateRowState(r) {
    var lr = lastResult(r.status);
    var cur = S.cur || {};
    clear(r.pillBox);
    if (!lr) r.pillBox.appendChild(pill('none', 'No record'));
    else if (unknownNow(r)) {
      var u = pill('none', 'No record');
      var why = r.spec.board ? 'the console is down' : 'monitoring is down';
      u.title = 'Unknown while ' + why;
      u.appendChild(el('span', 'sr-only', ', unknown while ' + why));
      r.pillBox.appendChild(u);
    } else if (cur.late) {
      // Stale data must not read as current: neutral, with the time.
      var lp = pill('none', '');
      lp.lastChild.appendChild(document.createTextNode(lr.ok ? 'Working at ' : 'Down at '));
      lp.lastChild.appendChild(num(time(lr.t)));
      r.pillBox.appendChild(lp);
    } else if (lr.ok) r.pillBox.appendChild(pill('up', 'Working'));
    else r.pillBox.appendChild(pill('down', 'Down'));
    var h = S.hist[r.key];
    clear(r.up);
    r.up.appendChild(el('span', 'sr-only', '30-day uptime '));
    r.up.appendChild(num(h ? pct(h.u30) : DASH));
    if (h && h.events) drawStrip(r, h);
    if (S.open === r.key) renderDetails(r);
  }

  function drawStrip(r, h) {
    var exclude = r.spec.board ? appDownIntervals() : r.spec.monitor ? monitorDownIntervals() : null;
    var dc = dayCells(h.events, h.results, exclude);
    h.cells = dc.cells;
    clear(r.strip);
    dc.cells.forEach(function (c) {
      var cell = el('span', 'cell' + (c.today ? ' is-today' : ''));
      cell.setAttribute('data-tone', c.tone);
      cell.title = cellTitle(c);
      r.strip.appendChild(cell);
    });
    r.strip.setAttribute('aria-label', stripSummary(dc.cells));
    var oldest = addDays(dayStart(now()), -(DAYS - 1));
    if (isFinite(dc.recordStart) && dc.recordStart > oldest) {
      r.note.hidden = false;
      r.note.textContent = 'Checks began on ' + fmtDayShort.format(new Date(dc.recordStart)) + '.';
    } else {
      r.note.hidden = true;
    }
  }

  function renderDetails(r) {
    var h = S.hist[r.key] || {};
    var body = r.body;
    clear(body);
    if (r.spec.description) body.appendChild(el('p', null, r.spec.description));
    var lr = lastResult(r.status);
    var lc = el('p', 'last-check');
    if (lr) {
      lc.appendChild(document.createTextNode('Last check '));
      lc.appendChild(num(time(lr.t)));
      lc.appendChild(document.createTextNode(lr.ok ? ', passed.' : ', failed.'));
    } else {
      lc.textContent = 'No check has run yet.';
    }
    body.appendChild(lc);

    var dl = el('dl', 'facts');
    [['Last 24 hours', h.u24], ['7 days', h.u7], ['30 days', h.u30]].forEach(function (f) {
      var d = el('div');
      d.appendChild(el('dt', null, f[0]));
      d.appendChild(el('dd', null, pct(f[1])));
      dl.appendChild(d);
    });
    body.appendChild(dl);

    if (r.spec.responseTime) {
      var rt = el('div', 'rt');
      var lab = el('p');
      lab.appendChild(el('span', 'rt-label', 'Average response, last 24 hours'));
      var avg = el('span', 'rt-avg num', typeof h.rt === 'number' && isFinite(h.rt) ? Math.round(h.rt) + ' ms' : DASH);
      lab.appendChild(avg);
      rt.appendChild(lab);
      var spark = sparkline(h.results);
      if (spark) rt.appendChild(spark);
      body.appendChild(rt);
    }

    var days = (h.cells || []).filter(function (c) { return c.tone === 'warn' || c.tone === 'down'; }).reverse();
    var dd = el('div', 'down-days');
    if (!h.cells) {
      dd.appendChild(el('p', 'muted-row', 'Loading the last 30 days.'));
    } else if (!days.length) {
      dd.appendChild(el('p', null, 'No downtime in 30 days.'));
    } else {
      dd.appendChild(el('p', 'down-days-title', 'Days with downtime'));
      var ul = el('ul');
      days.forEach(function (c) { ul.appendChild(el('li', null, fmtDay.format(new Date(c.start)) + ', down ' + minutesText(c.minutes))); });
      dd.appendChild(ul);
    }
    body.appendChild(dd);
  }

  function sparkline(results) {
    var pts = (results || []).map(function (x) { return { t: ts(x.timestamp), ms: Number(x.duration) / 1e6 }; })
      .filter(function (p) { return isFinite(p.t) && isFinite(p.ms) && p.ms >= 0; })
      .sort(function (a, b) { return a.t - b.t; }).slice(-60);
    if (pts.length < 2) return null;
    var W = 240, H = 40, pad = 2;
    var lo = Infinity, hi = -Infinity;
    pts.forEach(function (p) { lo = Math.min(lo, p.ms); hi = Math.max(hi, p.ms); });
    var span = hi - lo || 1;
    var d = pts.map(function (p, i) {
      var x = pad + (i * (W - 2 * pad)) / (pts.length - 1);
      var y = H - pad - ((p.ms - lo) * (H - 2 * pad)) / span;
      return (i ? 'L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(1);
    }).join('');
    var s = svgEl('svg', { class: 'spark', viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', focusable: 'false',
      'aria-label': 'Response time over the last ' + pts.length + ' checks, ' + Math.round(lo) + ' to ' + Math.round(hi) + ' ms' });
    s.appendChild(svgEl('path', { d: d }));
    return s;
  }

  function setOpen(r, open) {
    r.btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    r.details.classList.toggle('is-open', open);
  }
  function toggleRow(key) {
    if (S.open === key) {
      setOpen(S.rows[key], false);
      S.open = null;
      try { history.replaceState(null, '', '/'); } catch (e) { /* ignore */ }
      return;
    }
    openRow(key, false);
  }
  function openRow(key, scroll) {
    var r = S.rows[key];
    if (!r) { S.wantOpen = key; return; }
    if (S.open && S.rows[S.open]) setOpen(S.rows[S.open], false);
    S.open = key;
    renderDetails(r);
    setOpen(r, true);
    try { history.replaceState(null, '', '/endpoints/' + encodeURIComponent(key)); } catch (e) { /* ignore */ }
    loadHistory(key, true);
    if (scroll) {
      r.li.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      r.btn.focus({ preventScroll: true });
    }
  }

  // --- History per part (5 min, only near the viewport) ----------------
  var loading = {};
  function loadHistory(key, detail) {
    var r = S.rows[key];
    if (!r || loading[key]) return;
    var h = S.hist[key] || (S.hist[key] = {});
    var t = now();
    var needBase = !(h.at > t - HISTORY_MS);
    var needDetail = detail && !(h.detailAt > t - HISTORY_MS);
    if (!needBase && !needDetail) return;
    loading[key] = true;
    var base = '/api/v1/endpoints/' + encodeURIComponent(key);
    var jobs = [];
    if (needBase || needDetail) {
      var size = r.spec.responseTime ? 60 : 1;
      jobs.push(getJSON(base + '/statuses?page=1&pageSize=' + size).then(function (st) {
        h.events = Array.isArray(st.events) ? st.events : [];
        h.results = Array.isArray(st.results) ? st.results : [];
      }));
      jobs.push(getJSON(base + '/uptimes/30d').then(function (v) { h.u30 = Number(v); }));
    }
    if (needDetail) {
      jobs.push(getJSON(base + '/uptimes/24h').then(function (v) { h.u24 = Number(v); }));
      jobs.push(getJSON(base + '/uptimes/7d').then(function (v) { h.u7 = Number(v); }));
      if (r.spec.responseTime) jobs.push(getJSON(base + '/response-times/24h').then(function (v) { h.rt = Number(v); }));
    }
    Promise.allSettled(jobs).then(function (res) {
      var ok = res.every(function (x) { return x.status === 'fulfilled'; });
      if (ok) {
        if (needBase) h.at = now();
        if (needDetail) h.detailAt = now();
      }
      loading[key] = false;
      var row = S.rows[key];
      if (row) updateRowState(row);
      // The app's own downtime shapes every board part's strip.
      if (row && appKeys().indexOf(key) >= 0) {
        Object.keys(S.rows).forEach(function (k) {
          var b = S.rows[k];
          if (b.spec.board && S.hist[k] && S.hist[k].events) updateRowState(b);
        });
      }
      // And the monitor's downtime shapes every part it reports on.
      if (row && monitorKeys().indexOf(key) >= 0) {
        Object.keys(S.rows).forEach(function (k) {
          var b = S.rows[k];
          if (b.spec.monitor && S.hist[k] && S.hist[k].events) updateRowState(b);
        });
      }
    });
  }
  function refreshHistories() {
    if (document.hidden) return;
    var app = appKeys().concat(monitorKeys());
    Object.keys(S.rows).forEach(function (k) {
      var r = S.rows[k];
      if (S.near[r.group] || S.open === k || app.indexOf(k) >= 0) loadHistory(k, S.open === k);
    });
  }

  // --- Main loop -------------------------------------------------------
  var timer = null;
  function refresh() {
    clearTimeout(timer);
    timer = null;
    var board = getJSON('/api/v1/endpoints/statuses?page=1&pageSize=1').then(function (list) {
      if (!Array.isArray(list)) throw new Error('bad statuses');
      S.statuses = list;
      S.lastOk = now();
      S.failed = false;
    });
    var cfg = getJSON('/api/v1/config').then(function (c) {
      S.announcements = c && Array.isArray(c.announcements) ? c.announcements : [];
    });
    Promise.allSettled([board, cfg]).then(function (res) {
      if (res[0].status !== 'fulfilled') S.failed = true;
      draw();
      schedule();
    });
  }
  function draw() {
    try {
      S.cur = computeVerdict();
      renderBanner();
      if (!S.statuses && S.failed) {
        var sk = document.querySelector('#parts .section-head .pill');
        if (sk) sk.textContent = 'Not loaded';
      }
      if (S.statuses) {
        renderParts();
        if (S.wantOpen && S.rows[S.wantOpen]) { var k = S.wantOpen; S.wantOpen = null; openRow(k, true); }
      }
      renderMeta();
      renderRefreshNote();
      renderNotices();
      renderHistory();
      refreshHistories();
    } catch (e) {
      // A drawing bug must never blank the page: keep what is there.
      if (window.console) console.error(e);
    }
  }
  function schedule() {
    clearTimeout(timer);
    if (!document.hidden) timer = setTimeout(refresh, BOARD_MS);
  }
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) { clearTimeout(timer); timer = null; }
    else refresh();
  });

  function start() {
    initTheme();
    renderMeta();
    var m = /^\/endpoints\/([^/]+)\/?$/.exec(location.pathname);
    if (m) { try { S.wantOpen = decodeURIComponent(m[1]); } catch (e) { S.wantOpen = null; } }
    getJSON('/parts.json').then(function (spec) { S.spec = spec; }, function () { S.spec = defaultSpec; })
      .then(refresh);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
