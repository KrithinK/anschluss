import {left, between, whereabouts, trainSpot, esc, fmt, day, ms, mins, span, pct, tone, short, lateTone, icon, ring, odds, verdict, versus, arrival, strip, clock, track, miniweek, week, weekText, dayLine, platform, signal, signalNow, signalText, retime, levels, NETS, WHY, plat, foot, walks} from './parts.js?v=2';
import {drawMap, recolour, moveTrain, probeAt, closeMap, hasMap} from './map.js?v=2';
import {CLAUDE_LAYOUTS} from './trip-layouts-claude.js?v=10';
import {HOME_LAYOUTS} from './home-layouts-claude.js?v=4';
const tripLayout = CLAUDE_LAYOUTS[0], homeLayout = HOME_LAYOUTS[0];

const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
const still = matchMedia('(prefers-reduced-motion:reduce)'), wide = matchMedia('(min-width:1000px)');
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d } catch { return d } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch {} },
  del: k => { try { localStorage.removeItem(k) } catch {} },
};

/* IndexedDB offline cache for followed trip extras (platform, boarding, mobile signal/route, backup trains — never food). Flushed 24h after arrival. */
const DAY_MS = 864e5;
let offDbPromise = null;
function offDb() {
  if (!('indexedDB' in window)) return Promise.resolve(null);
  return offDbPromise ??= new Promise(ok => {
    try {
      const req = indexedDB.open('anschluss-offline', 1);
      req.onupgradeneeded = () => { if (!req.result.objectStoreNames.contains('trips')) req.result.createObjectStore('trips', {keyPath: 'id'}); };
      req.onsuccess = () => ok(req.result);
      req.onerror = () => ok(null);
    } catch { ok(null); }
  });
}
const tripExpiry = legs => (legs?.length ? ms(legs.at(-1).to.sched) : Date.now()) + DAY_MS;
async function offGet(id) {
  const db = await offDb(); if (!db || !id) return null;
  return new Promise(ok => {
    try {
      const req = db.transaction('trips', 'readonly').objectStore('trips').get(id);
      req.onsuccess = () => {
        const v = req.result;
        if (!v || (v.expiresAt && v.expiresAt < Date.now())) { if (v) offDel(id); ok(null); }
        else ok(v);
      };
      req.onerror = () => ok(null);
    } catch { ok(null); }
  });
}
async function offSave(id, legs, patch) {
  const db = await offDb(); if (!db || !id || !legs?.length) return;
  const expiresAt = tripExpiry(legs);
  if (expiresAt < Date.now()) return offDel(id);
  const prev = (await offGet(id)) || {};
  const next = {id, expiresAt, savedAt: Date.now(),
    platform: patch.platform ?? prev.platform ?? null,
    boarding: patch.boarding ?? prev.boarding ?? null,
    route: patch.route ?? prev.route ?? null,
    routeNetwork: patch.route ? (patch.routeNetwork ?? mine.network ?? null) : (prev.routeNetwork ?? null),
    also: patch.also ?? prev.also ?? null};
  return new Promise(ok => {
    try {
      const tx = db.transaction('trips', 'readwrite');
      tx.objectStore('trips').put(next);
      tx.oncomplete = () => ok(true);
      tx.onerror = () => ok(false);
    } catch { ok(false); }
  });
}
async function offDel(id) {
  const db = await offDb(); if (!db || !id) return;
  return new Promise(ok => {
    try {
      const tx = db.transaction('trips', 'readwrite');
      tx.objectStore('trips').delete(id);
      tx.oncomplete = () => ok(true);
      tx.onerror = () => ok(false);
    } catch { ok(false); }
  });
}
async function pruneOffline() {
  const now = Date.now(), alive = new Map();
  for (const t of trips) {
    const exp = tripExpiry(t.legs);
    if (exp >= now) alive.set(t.id, exp);
    else store.del('snap:' + t.id);
  }
  try {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const k = localStorage.key(i);
      if (k?.startsWith('snap:') && !alive.has(k.slice(5))) localStorage.removeItem(k);
    }
  } catch {}
  const db = await offDb(); if (!db) return;
  try {
    const all = await new Promise(ok => {
      const req = db.transaction('trips', 'readonly').objectStore('trips').getAll();
      req.onsuccess = () => ok(req.result || []);
      req.onerror = () => ok([]);
    });
    const stale = all.filter(x => !alive.has(x.id) || (x.expiresAt && x.expiresAt < now));
    if (stale.length) {
      const tx = db.transaction('trips', 'readwrite'), os = tx.objectStore('trips');
      for (const x of stale) os.delete(x.id);
    }
  } catch {}
}
const saveSnap = (id, d) => { if (id && d) store.set('snap:' + id, {...d, _savedAt: Date.now()}); };
let trips = store.get('trips', []);
let places = store.get('places', []);
let routes = store.get('routes', []);
let removed = store.get('removed', {});
let sync = store.get('sync', {key: null, rev: 0, at: 0, dirty: false});
let syncErr = '', syncBusy = false, syncTimer = 0, installPrompt = window.__bip || null, persistDone = false, persistOk = false, swRegErr = '', pwaDiag = '', pwaChecking = false;
const S = {view: '', found: [], query: null, ends: null, sort: 'time', next: null, previous: null, cur: null, timer: 0};
const homeState = {};

navigator.storage?.persisted?.().then(v => { persistOk = v; }).catch(() => {});
addEventListener('beforeinstallprompt', e => {
  e.preventDefault(); window.__bip = installPrompt = e; pwaDiag = '';
  if (S.view === 'settings') drawSettings();
  else if (S.view === 'home') drawHomeMain();
  if (sheet.open && sheet.sync) drawSyncSheet();
});
addEventListener('appinstalled', () => {
  window.__bip = installPrompt = null; pwaDiag = ''; toast('Anschluss installed');
  if (S.view === 'settings') drawSettings();
  else if (S.view === 'home') drawHomeMain();
  if (sheet.open && sheet.sync) drawSyncSheet();
});
const isStandalone = () => matchMedia('(display-mode:standalone)').matches || navigator.standalone === true;
const isIOS = () => /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
function pwaBlock() {
  if (isStandalone()) return '<p class="fine">Installed as an app on this device.</p>';
  const btn = `<button type="button" class="btn main" data-act="install" ${pwaChecking ? 'disabled' : ''}>${icon('download')}${pwaChecking ? 'Checking installability…' : 'Install Anschluss app'}</button>`;
  if (pwaDiag) return `${btn}<div class="pwa-box err" role="alert"><b>Could not open native install prompt</b><pre class="pwa-diag">${esc(pwaDiag)}</pre><button type="button" class="btn" data-act="copy-pwa-diag">${icon('copy')}Copy error details</button></div>`;
  if (installPrompt) return btn;
  if (!isSecureContext) return `${btn}<div class="pwa-box"><b>Install requires HTTPS</b><p>You are currently on <code>${esc(location.origin)}</code>. Tap Install to view details.</p></div>`;
  if (isIOS()) return `${btn}<div class="pwa-box"><b>Install on iPhone / iPad</b><p>Tap Safari’s Share button → <b>Add to Home Screen</b>.</p></div>`;
  return `${btn}<p class="fine">Tap to install, or to see why this browser has not enabled PWA install yet.</p>`;
}
async function diagnosePwa(extraErr = '') {
  const lines = [];
  if (extraErr) lines.push(`Error: ${extraErr}`);
  const issues = [];
  if (!isSecureContext) issues.push('Not a secure (HTTPS) context');
  if (isStandalone()) issues.push('Already running in standalone mode');
  if (isIOS()) issues.push('iOS Safari does not fire beforeinstallprompt (use Share -> Add to Home Screen)');
  if (!installPrompt) issues.push('Browser has not fired beforeinstallprompt');
  if (!('serviceWorker' in navigator)) issues.push('navigator.serviceWorker is unavailable');
  if (swRegErr) issues.push(`SW register failed: ${swRegErr}`);
  let swInfo = 'none', ctrl = navigator.serviceWorker?.controller?.scriptURL || 'none';
  if ('serviceWorker' in navigator) {
    try {
      const regs = await navigator.serviceWorker.getRegistrations();
      swInfo = regs.length ? regs.map(r => `${r.scope} [act:${r.active?.state || '-'}, wait:${r.waiting?.state || '-'}, inst:${r.installing?.state || '-'}]`).join('; ') : '0 registrations';
      if (!regs.length) issues.push('No Service Worker registered');
      else if (ctrl === 'none') issues.push('Page is not yet controlled by Service Worker (try reloading once)');
    } catch (e) { swInfo = `err: ${e}`; issues.push(`getRegistrations failed: ${e}`); }
  }
  let cacheInfo = 'n/a';
  if ('caches' in window) {
    try { cacheInfo = (await caches.keys()).join(', ') || '(empty)'; } catch (e) { cacheInfo = `err: ${e}`; }
  }
  let manInfo = 'n/a';
  try {
    const mr = await fetch('/manifest.webmanifest', {cache: 'no-store'});
    const ct = mr.headers.get('content-type') || '';
    const mj = await mr.json();
    const iconChecks = await Promise.all((mj.icons || []).map(async ic => {
      try {
        const ir = await fetch(ic.src, {cache: 'no-store'});
        return `${ic.src}(${ir.status},${ir.headers.get('content-type') || '?'},${ic.purpose || ''})`;
      } catch (e) { return `${ic.src}(ERR:${e})`; }
    }));
    manInfo = `${mr.status} ct=${ct} display=${mj.display} start=${mj.start_url} icons=[${iconChecks.join(', ')}]`;
    if (!mr.ok) issues.push(`Manifest HTTP ${mr.status}`);
  } catch (e) { manInfo = `ERR: ${e}`; issues.push(`Manifest fetch failed: ${e}`); }
  let related = 'unsupported';
  if (navigator.getInstalledRelatedApps) {
    try { related = JSON.stringify(await navigator.getInstalledRelatedApps()); } catch (e) { related = `err: ${e}`; }
  }
  lines.push(`Issues: ${issues.join(' | ') || 'None detected in JS'}`);
  lines.push(`URL: ${location.href}`);
  lines.push(`secureContext=${isSecureContext} standalone=${isStandalone()} displayMode=${matchMedia('(display-mode:standalone)').matches ? 'standalone' : matchMedia('(display-mode:minimal-ui)').matches ? 'minimal-ui' : 'browser'}`);
  lines.push(`beforeinstallprompt=${installPrompt ? 'fired' : 'not fired'} onbeforeinstallprompt=${'onbeforeinstallprompt' in window}`);
  lines.push(`SW controller=${ctrl}`);
  lines.push(`SW regs=${swInfo}`);
  lines.push(`Caches=${cacheInfo}`);
  lines.push(`Manifest=${manInfo}`);
  lines.push(`InstalledRelatedApps=${related}`);
  lines.push(`UA=${navigator.userAgent}`);
  return lines.join('\n');
}
async function ensurePersist() {
  if (persistDone || !navigator.storage?.persist) return;
  persistDone = true;
  try { persistOk = await navigator.storage.persist(); } catch {}
}

async function api(url, body, signal) {
  let r;
  try { r = await fetch(url, {signal, ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})}); }
  catch (e) { if (e.name === 'AbortError') throw e; throw new Error('No connection to the server. Check your internet and try again.'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Something went wrong. Please try again.');
  return d;
}

/* Choices that stay with you: ticket, mobile network and default sort */
const TICKETS = {any: 'Any ticket', d: 'Deutschland-Ticket'};
const SORTS = {time: 'By time', safe: 'Safest first', fast: 'Fastest first'};
const THEMES = {'': 'Auto', light: 'Light', dark: 'Dark'};
const saved = (key, all, none) => { const v = store.get(key, none); return Object.hasOwn(all, v ?? '') ? v : none; };
const mine = {ticket: saved('ticket', TICKETS, 'any'), network: saved('network', NETS, null), sort: saved('sort', SORTS, 'time')};
const choice = (kind, name, title, all, now) => `<fieldset class="seg fit"><legend class="hide">${title}</legend>${Object.entries(all).map(([v, t]) => `<label><input type="radio" name="${name}" data-${kind} value="${v}" ${now === v ? 'checked' : ''}><span>${esc(t)}</span></label>`).join('')}</fieldset>`;
const ticketPick = () => choice('ticket', 'ticket', 'My ticket', TICKETS, mine.ticket);
const networkPick = key => choice('network', 'network' + key, 'My mobile network', {'': 'All', ...NETS}, mine.network ?? '');
const ticketSay = () => ({d: 'Regional trains, plus the few IC and ICE sections open to it.'})[mine.ticket] ?? '';
let metaInfo = null, currentAddress = null, hereState = '';
const STOP_KINDS = {bus: 'Bus stop', tram: 'Tram stop', subway: 'U-Bahn', ferry: 'Ferry', stop: 'Local stop'};
const HUBS = [
  {id: '8011160', name: 'Berlin Hauptbahnhof'}, {id: '8000261', name: 'München Hbf'},
  {id: '8000105', name: 'Frankfurt (Main) Hbf'}, {id: '8002549', name: 'Hamburg Hbf'},
  {id: '8000207', name: 'Köln Hbf'}, {id: '8000096', name: 'Stuttgart Hbf'},
];
const POPULAR_ROUTES = [
  {from: HUBS[0], to: HUBS[1]}, {from: HUBS[4], to: HUBS[2]}, {from: HUBS[3], to: HUBS[0]},
];
api('/api/meta').then(d => { metaInfo = d; if (S.view === 'home') drawHomeMain(); else if (S.view === 'settings') drawSettings(); }).catch(() => {});

/* ---------- starring and cross-device sync ---------- */
const SYNC_KEY_RE = /^[A-Za-z0-9_-]{16,80}$/;
const routeKey = r => `${r.from.id}>${r.to.id}`;
const cleanPlace = p => ({id: String(p.id), name: String(p.name), ...(p.kind ? {kind: String(p.kind)} : {}), ...(p.label ? {label: String(p.label).slice(0, 40)} : {}), addedAt: +p.addedAt || 0});
const cleanRoute = r => ({from: cleanPlace(r.from), to: cleanPlace(r.to), ...(r.label ? {label: String(r.label).slice(0, 60)} : {}), addedAt: +r.addedAt || 0});
const hasPlace = id => places.some(p => p.id === id);
const hasRoute = (a, b) => Boolean(a && b && routes.some(r => r.from.id === a.id && r.to.id === b.id));
const pruneRemoved = m => {
  const cut = Date.now() - 30 * 864e5;
  return Object.fromEntries(Object.entries(m || {}).filter(([, t]) => Number.isFinite(+t) && +t > cut).sort((a, b) => b[1] - a[1]).slice(0, 200).map(([k, t]) => [k, Math.floor(+t)]));
};
const snapshot = () => ({
  trips: trips.slice(0, 100).map(t => ({id: String(t.id), legs: t.legs.map(slim), updatedAt: +t.updatedAt || 0})),
  places: places.slice(0, 60).map(cleanPlace),
  routes: routes.slice(0, 40).map(cleanRoute),
  recent: store.get('recent', []).slice(0, 5).map(cleanRoute),
  prefs: {ticket: Object.hasOwn(TICKETS, mine.ticket) ? mine.ticket : 'any', network: Object.hasOwn(NETS, mine.network ?? '') ? mine.network : null, theme: ['light', 'dark'].includes(store.get('theme', null)) ? store.get('theme', null) : null, sort: Object.hasOwn(SORTS, mine.sort) ? mine.sort : 'time', updatedAt: +store.get('prefsAt', 0) || 0},
  removed: pruneRemoved(removed),
});
function mergeData(a, b) {
  const rem = pruneRemoved({...a.removed});
  for (const [k, t] of Object.entries(b.removed || {})) rem[k] = Math.max(rem[k] || 0, +t || 0);
  const dead = (k, ts) => (rem[k] || 0) >= (ts || 0) && (rem[k] || 0) > 0;
  const tMap = new Map(), seenLegs = new Set();
  for (const t of [...(a.trips || []), ...(b.trips || [])]) {
    if (!t?.id || !t?.legs?.length) continue;
    const prev = tMap.get(t.id);
    if (!prev || (+t.updatedAt || 0) >= (+prev.updatedAt || 0)) tMap.set(t.id, {id: String(t.id), legs: t.legs.map(slim), updatedAt: +t.updatedAt || 0});
  }
  const mergedTrips = [...tMap.values()].filter(t => !dead('trip:' + t.id, t.updatedAt)).sort((x, y) => (y.updatedAt || 0) - (x.updatedAt || 0)).filter(t => {
    const k = keyOf(t.legs); if (seenLegs.has(k)) return false; seenLegs.add(k); return true;
  }).slice(0, 100);
  const pMap = new Map();
  for (const p of [...(a.places || []), ...(b.places || [])]) {
    if (!p?.id || !p?.name) continue;
    const prev = pMap.get(p.id), cp = cleanPlace(p);
    if (!prev || cp.addedAt > prev.addedAt) pMap.set(cp.id, cp);
    else if (cp.addedAt === prev.addedAt && cp.label && !prev.label) pMap.set(cp.id, {...prev, label: cp.label});
  }
  const mergedPlaces = [...pMap.values()].filter(p => !dead('place:' + p.id, p.addedAt)).sort((x, y) => (y.addedAt || 0) - (x.addedAt || 0)).slice(0, 60);
  const rMap = new Map();
  for (const r of [...(a.routes || []), ...(b.routes || [])]) {
    if (!r?.from?.id || !r?.to?.id) continue;
    const cr = cleanRoute(r), k = routeKey(cr), prev = rMap.get(k);
    if (!prev || cr.addedAt >= prev.addedAt) rMap.set(k, cr);
  }
  const mergedRoutes = [...rMap.values()].filter(r => !dead('route:' + routeKey(r), r.addedAt)).sort((x, y) => (y.addedAt || 0) - (x.addedAt || 0)).slice(0, 40);
  const recMap = new Map();
  for (const r of [...(a.recent || []), ...(b.recent || [])]) {
    if (!r?.from?.id || !r?.to?.id) continue;
    const cr = cleanRoute(r), k = routeKey(cr), prev = recMap.get(k);
    if (!prev || cr.addedAt >= prev.addedAt) recMap.set(k, cr);
  }
  const mergedRecent = [...recMap.values()].sort((x, y) => (y.addedAt || 0) - (x.addedAt || 0)).slice(0, 5);
  const pa = a.prefs || {}, pb = b.prefs || {};
  const prefs = (+pb.updatedAt || 0) >= (+pa.updatedAt || 0) ? pb : pa;
  return {trips: mergedTrips, places: mergedPlaces, routes: mergedRoutes, recent: mergedRecent, prefs: {ticket: Object.hasOwn(TICKETS, prefs.ticket) ? prefs.ticket : 'any', network: Object.hasOwn(NETS, prefs.network ?? '') ? prefs.network : null, theme: ['light', 'dark'].includes(prefs.theme) ? prefs.theme : null, sort: Object.hasOwn(SORTS, prefs.sort) ? prefs.sort : 'time', updatedAt: +prefs.updatedAt || 0}, removed: pruneRemoved(rem)};
}
function applyData(d, redraw = true) {
  trips = (d.trips || []).map(t => ({id: String(t.id), legs: t.legs.map(slim), updatedAt: +t.updatedAt || 0}));
  places = (d.places || []).map(cleanPlace);
  routes = (d.routes || []).map(cleanRoute);
  removed = pruneRemoved(d.removed || {});
  store.set('trips', trips); store.set('places', places); store.set('routes', routes); store.set('removed', removed);
  if (d.recent) store.set('recent', d.recent.slice(0, 5).map(cleanRoute));
  if (d.prefs) {
    mine.ticket = Object.hasOwn(TICKETS, d.prefs.ticket) ? d.prefs.ticket : 'any';
    mine.network = Object.hasOwn(NETS, d.prefs.network ?? '') ? d.prefs.network : null;
    mine.sort = Object.hasOwn(SORTS, d.prefs.sort) ? d.prefs.sort : 'time';
    store.set('ticket', mine.ticket); store.set('network', mine.network); store.set('sort', mine.sort); store.set('prefsAt', +d.prefs.updatedAt || 0);
    if (d.prefs.theme === 'light' || d.prefs.theme === 'dark') { document.documentElement.dataset.theme = d.prefs.theme; store.set('theme', d.prefs.theme); }
    else { delete document.documentElement.dataset.theme; store.del('theme'); }
  }
  if (S.cur) { const kept = trips.find(t => keyOf(t.legs) === keyOf(S.cur.legs)); S.cur.id = kept?.id ?? null; }
  badge(); drawNowBar();
  if (!redraw) return;
  if (S.view === 'home') {
    const r = $(`[data-ticket][value="${mine.ticket}"]`);
    if (r) { r.checked = true; const h = $('[data-hint]'); if (h) h.textContent = ticketSay(); }
    refreshFormFields(); drawHomeMain();
  }
  else if (S.view === 'trips') drawTrips();
  else if (S.view === 'settings') drawSettings();
  else if (S.view === 'results') drawResults();
  else if (S.view === 'trip' && S.cur?.data) drawTrip();
}
function saveSyncMeta() { store.set('sync', sync); if (S.view === 'trips') updateSyncHead(); if (S.view === 'settings') drawSettings(); if (S.view === 'home') drawHomeMain(); if (sheet.open && sheet.sync) drawSyncSheet(); }
function markDirty(prefsChanged = false) {
  store.set('trips', trips); store.set('places', places); store.set('routes', routes); store.set('removed', pruneRemoved(removed));
  if (prefsChanged) store.set('prefsAt', Date.now());
  ensurePersist();
  if (!sync.key) return;
  sync.dirty = true; saveSyncMeta();
  clearTimeout(syncTimer); syncTimer = setTimeout(() => pushSync(), 600);
}
async function syncApi(method, body, key = sync.key) {
  const headers = {};
  if (key) headers['X-Sync-Key'] = key;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let r;
  try { r = await fetch('/api/sync', {method, headers, ...(body !== undefined && {body: JSON.stringify(body)})}); }
  catch { return {ok: false, status: 0, data: {detail: 'Offline — will sync when back online.'}}; }
  const data = await r.json().catch(() => ({}));
  return {ok: r.ok, status: r.status, data};
}
async function pushSync(quiet = true) {
  if (!sync.key || syncBusy) return false;
  syncBusy = true; syncErr = ''; saveSyncMeta();
  try {
    let r = await syncApi('PUT', {rev: Math.max(1, sync.rev || 1), data: snapshot()});
    if (r.status === 409 && r.data?.data) {
      const merged = mergeData(snapshot(), r.data.data);
      applyData(merged);
      sync.rev = r.data.rev;
      r = await syncApi('PUT', {rev: sync.rev, data: merged});
    }
    if (r.ok) {
      sync = {key: sync.key, rev: r.data.rev, at: Date.now(), dirty: false}; syncErr = '';
      saveSyncMeta(); return true;
    }
    syncErr = r.status === 404 ? 'Sync key was deleted on another device.' : r.data?.detail || 'Could not sync right now.';
    if (!quiet) toast(syncErr);
    saveSyncMeta(); return false;
  } finally { syncBusy = false; saveSyncMeta(); }
}
async function pullSync(quiet = true) {
  if (!sync.key || syncBusy) return false;
  if (sync.dirty) return pushSync(quiet);
  syncBusy = true; syncErr = ''; saveSyncMeta();
  try {
    const r = await syncApi('GET');
    if (r.ok) {
      const changed = r.data.rev !== sync.rev;
      sync = {key: sync.key, rev: r.data.rev, at: Date.now(), dirty: false}; syncErr = '';
      if (changed) applyData(r.data.data);
      saveSyncMeta(); return true;
    }
    syncErr = r.status === 404 ? 'Sync key was deleted on another device.' : r.data?.detail || 'Could not reach server.';
    if (!quiet) toast(syncErr);
    saveSyncMeta(); return false;
  } finally { syncBusy = false; saveSyncMeta(); }
}
function parseSyncKey(raw) {
  const s = String(raw || '').trim();
  const m = s.match(/#\/sync\/([A-Za-z0-9_-]{16,80})/);
  const k = m ? m[1] : s;
  return SYNC_KEY_RE.test(k) ? k : null;
}
function syncLink(key = sync.key) { return `${location.origin}${location.pathname}#/sync/${key}`; }
function syncStatusLine() {
  if (!sync.key) return 'Saved on this device only';
  if (syncErr) return syncErr;
  if (syncBusy) return 'Syncing…';
  if (sync.dirty) return 'Changes waiting to sync';
  return sync.at ? `Synced across devices · ${fmt(sync.at)}` : 'Synced across devices';
}
function updateSyncHead() {
  const sub = $('#sync-sub'), btn = $('.sync-btn');
  if (sub) sub.textContent = syncStatusLine();
  if (btn) { btn.classList.toggle('live', !!sync.key); $('span', btn).textContent = sync.key ? (syncBusy || sync.dirty ? 'Syncing…' : 'Synced') : 'Sync'; }
}
addEventListener('online', () => {
  if (sync.key) (sync.dirty ? pushSync() : pullSync());
  if (S.cur) { refresh(); details(); }
  const live = activeTrip(); if (live) { activeFetchedAt = 0; refreshActiveTrip(live.trip); }
  drawNowBar();
});
addEventListener('offline', () => {
  if (S.view === 'trip' && S.cur?.data) drawTrip();
  else if (S.view === 'home') drawHomeMain();
  else if (S.view === 'trips') drawTrips();
  drawNowBar();
});

function togglePlace(p) {
  if (!p?.id || !p?.name) return;
  const idx = places.findIndex(x => x.id === p.id);
  if (idx >= 0) {
    places.splice(idx, 1); removed['place:' + p.id] = Date.now(); markDirty();
    toast(`Unstarred ${p.name}`);
  } else {
    places.unshift(cleanPlace({...p, addedAt: Date.now()}));
    places = places.slice(0, 60); delete removed['place:' + p.id]; markDirty();
    toast(`Starred ${p.name}`, 'Label', () => openPlaceEdit(p.id));
  }
  if (S.view === 'home') { refreshFormFields(); drawHomeMain(); } else if (S.view === 'trips') drawTrips();
}
function toggleRoute(a, b) {
  if (!a?.id || !b?.id) return;
  const k = `${a.id}>${b.id}`, idx = routes.findIndex(r => routeKey(r) === k);
  if (idx >= 0) {
    routes.splice(idx, 1); removed['route:' + k] = Date.now(); markDirty();
    toast('Removed from starred routes');
  } else {
    routes.unshift(cleanRoute({from: a, to: b, addedAt: Date.now()}));
    routes = routes.slice(0, 40); delete removed['route:' + k]; markDirty();
    toast('Route starred');
  }
  if (S.view === 'home') drawHomeMain(); else if (S.view === 'trips') drawTrips(); else if (S.view === 'results') drawResults();
}
function usePlace(p) {
  const target = !picked.from || picked.from.id === p.id ? 'from' : 'to';
  picked[target] = cleanPlace(p);
  if (picked.from && picked.to && picked.from.id === picked.to.id) delete picked[target === 'from' ? 'to' : 'from'];
  refreshFormFields();
  if (picked.from && picked.to) $('#find')?.focus();
  toast(`${target === 'from' ? 'From' : 'To'}: ${p.label || p.name}`);
}

/* ---------- moving between screens ---------- */
const slim = l => { const s = x => ({name: x.name, lat: x.lat, lon: x.lon, stopId: x.stopId, sched: x.sched}); return {tripId: l.tripId, name: l.name, short: l.short, rail: l.rail, walk: l.walk, after: l.after || 0, walkM: l.walkM || 0, afterM: l.afterM || 0, from: s(l.from), to: s(l.to)}; };
const pack = legs => { const s = x => [x.name, +x.lat.toFixed(5), +x.lon.toFixed(5), x.stopId, x.sched];
  return btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(legs.map(l => [l.tripId, l.name, l.short, l.rail ? 1 : 0, l.walk, s(l.from), s(l.to), l.after || 0, l.walkM || 0, l.afterM || 0]))))).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', ''); };
const unpack = t => { const s = x => ({name: String(x[0]), lat: +x[1], lon: +x[2], stopId: x[3], sched: String(x[4])});
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(t.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0)))).map(l => ({tripId: String(l[0]), name: String(l[1]), short: String(l[2]), rail: !!l[3], walk: +l[4], from: s(l[5]), to: s(l[6]), after: +l[7] || 0, walkM: +l[8] || 0, afterM: +l[9] || 0})); };
const go = h => { if (location.hash === h) route(); else location.hash = h; };
const keyOf = legs => legs.map(l => l.short + l.from.sched).join('|');

function route() {
  if (location.pathname.startsWith('/t/') && location.pathname.length > 3) {
    history.replaceState(null, '', '/#/trip/' + location.pathname.slice(3));
  }
  const [, view = '', arg = ''] = location.hash.split('/');
  if (view === 'sync') {
    const key = parseSyncKey(arg);
    history.replaceState(null, '', '#/trips');
    route();
    if (key) openSyncConnect(key); else toast('That sync link is not valid.');
    return;
  }
  const paint = () => {
    const from = S.view;
    clearTimeout(S.timer);
    if (view !== 'trip' && view !== 'demo') { window.speechSynthesis?.cancel?.(); S.cur = null; closeMap(); $('#mapbox').hidden = true; delete document.body.dataset.tripSkin; document.title = 'Anschluss'; }
    if (view && !['', 'home'].includes(view)) delete document.body.dataset.homeSkin;
    S.view = {results: 'results', trips: 'trips', trip: 'trip', demo: 'trip', settings: 'settings'}[view] || 'home';
    document.body.dataset.view = S.view;
    $$('[data-nav]').forEach(a => a.toggleAttribute('aria-current', a.dataset.nav === S.view));
    badge();
    ({home: drawHome, results: drawResults, trips: drawTrips, settings: drawSettings, trip: () => view === 'demo' ? openDemoTrip() : openTrip(arg)})[S.view]();
    drawNowBar();
    if (S.view === 'results' && from === 'trip') scrollTo(0, S.scroll || 0); else scrollTo(0, 0);
  };
  if (document.startViewTransition && !still.matches && S.view) document.startViewTransition(paint); else paint();
}
addEventListener('hashchange', route);
const badge = () => { const n = trips.filter(t => ms(t.legs.at(-1).to.sched) > Date.now() - 36e5).length; $('#count').hidden = !n; $('#count').textContent = n; };

/* ---------- nav settings & theme ---------- */
$('#nav-settings').innerHTML = icon('settings');
function setTheme(v) {
  if (v === 'light' || v === 'dark') { document.documentElement.dataset.theme = v; store.set('theme', v); }
  else { delete document.documentElement.dataset.theme; store.del('theme'); }
  markDirty(true);
  if (hasMap()) showMap();
}

/* ---------- search & full-page place picker modal ---------- */
const picked = store.get('last', {});
let whenMode = 'now', whenValue = '';
const berlinNow = (add = 0) => new Date(Date.now() + add).toLocaleString('sv-SE', {timeZone: 'Europe/Berlin'}).slice(0, 16).replace(' ', 'T');
const berlinClockText = () => new Intl.DateTimeFormat('de-DE', {hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Europe/Berlin'}).format(Date.now()) + ' · German rail time';
const labelOf = p => p && (places.find(x => x.id === p.id)?.label || p.label || '');

const fieldFace = id => {
  const p = picked[id], lbl = labelOf(p);
  return `<span class="flbl">${id === 'from' ? 'From' : 'To'}</span><span class="fval ${p ? '' : 'empty'}">${lbl ? `<em class="ftag">${esc(lbl)}</em>` : ''}<span>${p ? esc(p.name) : 'Station or address'}</span></span>`;
};
function refreshFormFields() {
  for (const id of ['from', 'to']) { const b = $(`[data-pick-field="${id}"]`); if (b) b.innerHTML = fieldFace(id); }
}

const form = () => `<form id="form" autocomplete="off" class="ticket">
  <div class="route">
    ${['from', 'to'].map(id => `<div class="field ${id}"><button type="button" class="field-btn" data-pick-field="${id}" aria-label="${id === 'from' ? 'Choose departure station or address' : 'Choose destination station or address'}">${fieldFace(id)}</button></div>`).join('')}
    <button type="button" id="swap" class="icon" aria-label="Swap the two stations">${icon('swap')}</button><i class="rail" aria-hidden="true"></i>
  </div>
  <fieldset class="seg"><legend class="hide">When</legend>${[['now', 'Leave now'], ['leave', 'Leave at'], ['arrive', 'Arrive by']].map(([v, t]) => `<label><input type="radio" name="mode" value="${v}" ${whenMode === v ? 'checked' : ''}><span>${t}</span></label>`).join('')}</fieldset>
  <div class="fold ${whenMode === 'now' ? '' : 'open'}" id="whenbox"><div><label class="hide" for="when">Date and time</label><input type="datetime-local" id="when" value="${whenValue || berlinNow()}">
    <div class="quick-when"><button type="button" data-qwhen="15">+15 min</button><button type="button" data-qwhen="30">+30 min</button><button type="button" data-qwhen="60">+1 h</button><button type="button" data-qwhen="tom8">Tomorrow 08:00</button></div></div></div>
  ${ticketPick()}<p class="fine hint" data-hint>${ticketSay()}</p>
  <button class="btn main" id="find"><span>Find trains</span>${icon('later')}</button><p class="error" id="formerr" role="alert"></p></form>`;

function buildHomeCtx() {
  const now = Date.now(), live = activeTrip(now);
  const up = trips.filter(t => ms(t.legs.at(-1).to.sched) > now && t.id !== live?.trip.id).sort(byTime);
  const starredSet = new Set(routes.map(routeKey));
  const recent = store.get('recent', []).map((r, i) => ({r, i})).filter(({r}) => r?.from?.id && r?.to?.id && !starredSet.has(routeKey(r)));
  return {
    state: {
      picked, whenMode, whenValue, berlinNow, berlinClock: berlinClockText(),
      currentAddress, hereState, ticket: mine.ticket, network: mine.network,
      metaInfo, installPrompt: !!installPrompt, isStandalone: isStandalone(),
      sync: {key: !!sync.key, status: sync.key ? syncStatusLine() : '', err: syncErr, dirty: sync.dirty},
      homeState,
    },
    data: {live, upcoming: up, routes, places, popular: POPULAR_ROUTES, recent, NETS},
    parts: {
      formHtml: form(), tracksHtml: tracks(), ticketPickHtml: ticketPick(), ticketSay: ticketSay(),
      liveCardHtml: live ? nowTravellingCard(live) : '',
      nextTripCardHtml: up.length ? savedCard(up[0]) : '',
      fieldFace,
    },
    helpers: {esc, icon, ring, fmt, span, short, day, ms, mins, pct, tone, lateTone, labelOf},
  };
}
function drawHome() {
  if (homeLayout) {
    document.body.dataset.homeSkin = homeLayout.id;
    try {
      const ctx = buildHomeCtx();
      const out = homeLayout.render(ctx);
      $('#head').innerHTML = out.headHtml ?? '';
      $('#main').innerHTML = out.mainHtml ?? '';
      wireForm();
      if (ctx.data.live) refreshActiveTrip(ctx.data.live.trip);
      return;
    } catch (err) {
      console.error('Home layout render failed:', homeLayout.id, err);
      delete document.body.dataset.homeSkin;
    }
  }
  $('#head').innerHTML = `<div class="hero"><div class="say1"><div class="live-pill"><i></i><span id="berlin-clock">${berlinClockText()}</span></div><h1>Where to?</h1><p>Live German trains, connection odds &amp; trackside signal.</p></div>${form()}</div>${tracks()}`;
  wireForm();
  drawHomeMain();
}
function drawHomeMain() {
  if (homeLayout) { drawHome(); return; }
  const now = Date.now(), live = activeTrip(now);
  const up = trips.filter(t => ms(t.legs.at(-1).to.sched) > now && t.id !== live?.trip.id).sort(byTime);
  const starredSet = new Set(routes.map(routeKey));
  const recent = store.get('recent', []).map((r, i) => ({r, i})).filter(({r}) => r?.from?.id && r?.to?.id && !starredSet.has(routeKey(r)));
  const placeChip = p => `<button class="chip" data-use-place="${esc(p.id)}">${icon('fav').replace('class="i"', 'class="i fav-i"')}${p.label ? `<span class="tag">${esc(p.label)}</span>` : ''}<span>${esc(p.name)}</span></button>`;
  const routeRow = (r, i) => `<div class="route-card"><button class="rc-go" data-star-route="${i}">${icon('fav').replace('class="i"', 'class="i fav-i"')}<span>${esc(r.from.name)} ${icon('later')} ${esc(r.to.name)}</span></button><div class="rc-acts"><button class="icon" data-rev-route="${i}" aria-label="Search reverse" title="Search reverse">${icon('swap')}</button></div></div>`;
  const popRow = (r, i) => `<div class="route-card"><button class="rc-go" data-pop-route="${i}">${icon('later')}<span>${esc(r.from.name)} ${icon('later')} ${esc(r.to.name)}</span></button></div>`;
  const leftSec = routes.length
    ? `<section><div class="sec-head"><h2>Starred routes</h2><a class="link" href="#/trips">Manage</a></div><div class="route-grid">${routes.slice(0, 6).map(routeRow).join('')}</div></section>`
    : `<section><div class="sec-head"><h2>Popular connections</h2></div><div class="route-grid">${POPULAR_ROUTES.map(popRow).join('')}</div></section>`;
  const hereBody = currentAddress
    ? `<div class="nearby-list"><button class="nearby-item" data-act="start-here"><span>${esc(currentAddress.name)}</span><small>Start here</small></button></div>`
    : `<p class="fine">${esc(hereState || 'Start door-to-door right from your current street address, including bus and tram stops.')}</p>`;
  const rightSec = `<section class="nearby-card"><div class="nearby-head"><h2>${icon('locate')}Current location</h2><button class="btn ${currentAddress ? '' : 'main'}" data-act="use-here">${currentAddress ? 'Refresh' : 'Use address'}</button></div>${hereBody}</section>`;
  const modelSay = metaInfo?.data_until ? `Trained on DB runs up to ${metaInfo.data_until}` : 'Trained on real Deutsche Bahn runs';
  const netSay = mine.network ? `${NETS[mine.network]} coverage map` : 'All 4 German networks combined';
  const pwaCardText = installPrompt ? 'Ready to install on this device — tap to add Anschluss to your home screen.' : sync.key ? syncStatusLine() : 'Turn on account-free sync or install as an app in Settings.';
  const pwaCardBadge = installPrompt ? 'Install ready' : isStandalone() ? 'Installed' : sync.key ? 'Synced' : 'Local';
  const pulse = `<section><h2>Built for real train days</h2><div class="pulse-grid">
    <div class="pulse-card" style="--n:0"><div class="pulse-top"><h3>Connection odds</h3>${ring(.89)}</div><p>${esc(modelSay)}, updated live every minute as delays unfold.</p></div>
    <div class="pulse-card" style="--n:1"><div class="pulse-top"><h3>7-day punctuality</h3><div class="pulse-bars" aria-hidden="true">${[35, 25, 65, 28, 92, 40, 30].map((h, k) => `<i class="${h > 75 ? 'bad' : h > 55 ? 'mid' : ''}" style="height:${h}%;--k:${k}"></i>`).join('')}</div></div><p>See how your exact train actually ran over the past week, plus usual platforms.</p></div>
    <a class="pulse-card" href="#/settings" style="--n:2"><div class="pulse-top"><h3>Track mobile signal</h3><div class="pulse-sig" aria-hidden="true"><i></i><i></i><i class="s2"></i><i class="s1"></i><i class="s0"></i><i></i><i></i></div></div><p>${esc(netSay)} — tunnels & dead zones mapped over time.</p></a>
    <a class="pulse-card" href="#/settings" style="--n:3"><div class="pulse-top"><h3>Sync & offline PWA</h3><span class="pulse-badge"><i class="sync-dot ${installPrompt || sync.key ? (syncErr || sync.dirty ? 'warn' : '') : 'off'}"></i>${pwaCardBadge}</span></div><p>${esc(pwaCardText)}</p></a>
  </div></section>`;
  const installBar = installPrompt && !isStandalone()
    ? `<div class="install-banner"><div class="ib-txt"><b>Install Anschluss app</b><small>Faster launch, full-screen view &amp; stronger offline trip storage.</small></div><div class="ib-acts"><button type="button" class="btn main" data-act="install">${icon('download')}Install</button></div></div>`
    : '';
  $('#main').innerHTML = `<div class="home-dash">`
    + installBar
    + (live ? `<section>${nowTravellingCard(live)}</section>` : '')
    + (up.length ? `<section><h2>${live ? 'Up next' : 'Your next trip'}</h2>${savedCard(up[0])}</section>` : '')
    + `<div class="bento two">${leftSec}${rightSec}</div>`
    + `<section><div class="sec-head"><h2>Starred places</h2>${places.length ? '<a class="link" href="#/trips">Manage</a>' : ''}</div><div class="chips">${places.map(placeChip).join('')}<button class="chip add-chip" data-act="add-place">${icon('plus')}<span>Add place</span></button></div></section>`
    + (recent.length ? `<section><h2>Search again</h2><div class="chips">${recent.map(({r, i}) => `<span class="chip-wrap"><button class="chip" data-recent="${i}">${esc(r.from.name)} ${icon('later')} ${esc(r.to.name)}</button><button class="star-btn" data-star-recent="${i}" aria-label="Star this route">${icon('fav')}</button></span>`).join('')}</div></section>` : '')
    + pulse + '</div>';
  if (live) refreshActiveTrip(live.trip);
}
/* Streamlined ICE trains with overhead catenary, station canopy, animated signal & transferring traveller */
const tracks = () => `<svg class="tracks" viewBox="0 0 1200 190" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  <defs><linearGradient id="ice-beam" x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stop-color="#fff7b8" stop-opacity=".62"/><stop offset="100%" stop-color="#fff7b8" stop-opacity="0"/></linearGradient></defs>
  <g class="masts"><path d="M110 14V176M380 14V176M820 14V176M1090 14V176M96 22H124M366 22H394M806 22H834M1076 22H1104"/></g>
  <g class="catenary"><path d="M-20 26Q45 36 110 26Q245 40 380 26Q600 44 820 26Q955 40 1090 26Q1155 36 1220 26M-20 40H1220M-20 118H1220"/></g>
  <g class="lines"><path d="M-20 66H1220M-20 142H1220M790 66l76 76M220 142l76-76"/><path class="deck" d="M445 104H755"/></g>
  <path class="roof" d="M465 92L482 82H718L735 92Z"/>
  <rect class="sign" x="572" y="96" width="56" height="16" rx="4"/><text class="sign-txt" x="600" y="107.5">Gl. 4 · 5</text>
  <rect class="sig-post" x="786" y="108" width="16" height="30" rx="5"/><circle class="sig-r" cx="794" cy="117" r="3.8"/><circle class="sig-g" cx="794" cy="129" r="3.8"/>
  <g class="t1">
    <polygon fill="url(#ice-beam)" points="14,61 72,51 72,81 14,71"/>
    <path class="ice-body" d="M-282 54H-8C4 54 15 60 15 66C15 72 4 78-8 78H-282C-290 78-295 73-295 66C-295 59-290 54-282 54Z"/>
    <rect class="ice-stripe" x="-290" y="65.5" width="298" height="3.5" rx="1.5"/>
    <g class="ice-win"><rect x="-278" y="57.5" width="26" height="5.5" rx="2"/><rect x="-244" y="57.5" width="26" height="5.5" rx="2"/><rect x="-210" y="57.5" width="26" height="5.5" rx="2"/><rect x="-170" y="57.5" width="26" height="5.5" rx="2"/><rect x="-136" y="57.5" width="26" height="5.5" rx="2"/><rect x="-102" y="57.5" width="26" height="5.5" rx="2"/><rect x="-62" y="57.5" width="26" height="5.5" rx="2"/><path d="M-28 57.5H-8C-1 57.5 4 60 6 63H-28Z"/></g>
  </g>
  <g class="t2">
    <polygon fill="url(#ice-beam)" points="754,137 812,127 812,157 754,147"/>
    <path class="ice-body" d="M458 130H732C744 130 755 136 755 142C755 148 744 154 732 154H458C450 154 445 149 445 142C445 135 450 130 458 130Z"/>
    <rect class="ice-stripe" x="450" y="141.5" width="298" height="3.5" rx="1.5"/>
    <g class="ice-win"><rect x="462" y="133.5" width="26" height="5.5" rx="2"/><rect x="496" y="133.5" width="26" height="5.5" rx="2"/><rect x="530" y="133.5" width="26" height="5.5" rx="2"/><rect x="570" y="133.5" width="26" height="5.5" rx="2"/><rect x="604" y="133.5" width="26" height="5.5" rx="2"/><rect x="638" y="133.5" width="26" height="5.5" rx="2"/><rect x="678" y="133.5" width="26" height="5.5" rx="2"/><path d="M712 133.5H732C739 133.5 744 136 746 139H712Z"/></g>
  </g>
  <circle class="me" cx="600" cy="66" r="8.5"/>
</svg>`;

function wireForm() {
  const sw = $('#swap'), wh = $('#when'), fm = $('#form');
  if (sw) sw.onclick = () => { [picked.from, picked.to] = [picked.to, picked.from]; refreshFormFields(); const svg = sw.querySelector('svg'); if (svg && !still.matches) svg.animate([{rotate: '0deg'}, {rotate: '180deg'}], {duration: 380, easing: 'cubic-bezier(.3,1.4,.5,1)'}); };
  $$('[name=mode]').forEach(r => r.onchange = () => { whenMode = r.value; $('#whenbox')?.classList.toggle('open', whenMode !== 'now'); if (whenMode !== 'now' && !whenValue && wh) wh.value = berlinNow(); });
  if (wh) wh.onchange = e => whenValue = e.target.value;
  if (fm) fm.onsubmit = e => {
    e.preventDefault(); const err = $('#formerr'); if (err) err.textContent = '';
    if (!picked.from || !picked.to) return err && (err.textContent = 'Pick both places first.');
    if (picked.from.id === picked.to.id) return err && (err.textContent = 'Start and destination are the same.');
    search();
  };
}

async function findCurrentAddress(onDone) {
  const report = msg => { if (onDone) onDone(null, msg); else { hereState = msg; drawHomeMain(); } };
  if (!navigator.geolocation || !isSecureContext) {
    return report('Your browser only shares your location on a secure (https) page.');
  }
  if (!onDone) { hereState = 'Finding your current address…'; drawHomeMain(); }
  try {
    const perm = await navigator.permissions?.query?.({name: 'geolocation'});
    if (perm?.state === 'denied') {
      return report('Location is blocked for this site. Tap the tune icon left of the address bar → Permissions → Location → Allow.');
    }
  } catch {}
  const getPos = opts => new Promise((ok, fail) => navigator.geolocation.getCurrentPosition(ok, fail, opts));
  let pos;
  try {
    pos = await getPos({enableHighAccuracy: false, timeout: 15000, maximumAge: 300000});
  } catch (e1) {
    if (e1?.code === 1) {
      return report('Location permission blocked. Tap the tune icon left of the address bar → Permissions → Location → Allow.');
    }
    try {
      pos = await getPos({enableHighAccuracy: true, timeout: 20000, maximumAge: 300000});
    } catch (e2) {
      const err = e2 || e1;
      if (err?.code === 1) return report('Location permission blocked. Tap the tune icon left of the address bar → Permissions → Location → Allow.');
      if (err?.code === 3) return report('Location timed out (weak GPS indoors or on a train). Move near a window or try again.');
      return report(`Location unavailable (${err?.message || 'check Android Location & Battery Saver'}).`);
    }
  }
  try {
    const place = await api(`/api/here?lat=${pos.coords.latitude}&lon=${pos.coords.longitude}`);
    currentAddress = place; hereState = '';
    if (onDone) onDone(place, '');
    else {
      picked.from = cleanPlace(place);
      if (picked.to && picked.to.id === picked.from.id) delete picked.to;
      refreshFormFields();
      if (S.view === 'home') drawHomeMain();
      openPicker('to');
    }
  } catch (e) { report(e.message); }
}

/* Full-page place picker modal: replaces inline dropdown & avoids ugly mobile auto-scroll */
const pickModal = $('#pick-modal');
let pickState = null;
function recentPlaces() {
  const seen = new Set(places.map(p => p.id)), out = [];
  for (const r of store.get('recent', [])) for (const p of [r?.from, r?.to]) {
    if (p?.id && p?.name && !seen.has(p.id)) { seen.add(p.id); out.push(cleanPlace(p)); }
  }
  return out.slice(0, 6);
}
function openPicker(mode) {
  const title = mode === 'from' ? 'Where from?' : mode === 'to' ? 'Where to?' : 'Star a place';
  pickState = {mode, q: '', hits: [], spots: [], hereMsg: '', at: -1, seq: 0, pseq: 0, wait: 0, later: 0, busyS: false, busyP: false, flat: []};
  pickModal.innerHTML = `<div class="pick-head">
    <div class="pick-top"><button type="button" class="icon" data-pick-close aria-label="Close">${icon('back')}</button><h2 id="pick-title">${esc(title)}</h2></div>
    <div class="pick-search">${icon('search')}<input id="pick-q" type="search" placeholder="Search station, bus stop, or address" autocomplete="off" enterkeyhint="search"><button type="button" class="icon" id="pick-clear" hidden aria-label="Clear search">${icon('x')}</button></div>
  </div><div class="pick-body" id="pick-body"></div>`;
  pickModal.showModal();
  const input = $('#pick-q'), clr = $('#pick-clear');
  input.focus();
  drawPickBody();
  input.oninput = () => {
    const st = pickState; if (!st) return;
    st.q = input.value.trim(); clr.hidden = !st.q; clearTimeout(st.wait); clearTimeout(st.later); st.spots = []; st.at = -1; st.busyS = false; st.busyP = false;
    if (st.q.length < 2) { st.hits = []; drawPickBody(); return; }
    const typed = st.q;
    st.busyS = true;
    st.wait = setTimeout(async () => {
      const n = ++st.seq;
      try { const h = await api('/api/stations?q=' + encodeURIComponent(typed)); if (pickState === st && n === st.seq) { st.hits = h; st.busyS = false; if (st.at < 0 && h.length) st.at = 0; drawPickBody(); } }
      catch { if (pickState === st && n === st.seq) { st.busyS = false; drawPickBody(); } }
    }, 100);
    if (typed.length >= 3) {
      st.busyP = true;
      st.later = setTimeout(async () => {
        const n = ++st.pseq;
        try { const p = await api('/api/places?q=' + encodeURIComponent(typed)); if (pickState === st && n === st.pseq && st.q === typed) { st.spots = p; st.busyP = false; if (st.at < 0 && p.length) st.at = 0; drawPickBody(); } }
        catch { if (pickState === st && n === st.pseq) { st.busyP = false; drawPickBody(); } }
      }, 200);
    }
    drawPickBody();
  };
  clr.onclick = () => { input.value = ''; input.dispatchEvent(new Event('input')); input.focus(); };
  input.onkeydown = e => {
    const st = pickState; if (!st) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { if (!st.flat.length) return; st.at = (st.at + (e.key === 'ArrowDown' ? 1 : -1) + st.flat.length) % st.flat.length; drawPickBody(); e.preventDefault(); }
    else if (e.key === 'Enter' && st.flat.length) { choosePicked(st.flat[Math.max(st.at, 0)]); e.preventDefault(); }
  };
}
function drawPickBody() {
  const st = pickState, box = $('#pick-body'); if (!st || !box) return;
  const q = st.q, ql = q.toLowerCase();
  const mark = name => { if (!q) return esc(name); const i = name.toLowerCase().indexOf(ql); return i < 0 ? esc(name) : esc(name.slice(0, i)) + `<b>${esc(name.slice(i, i + q.length))}</b>` + esc(name.slice(i + q.length)); };
  const flat = [], seen = new Set();
  const rowHtml = (p, sub = '') => {
    const idx = flat.length; flat.push(p);
    const starred = hasPlace(p.id), lbl = labelOf(p);
    const ic = starred ? icon('fav').replace('class="i"', 'class="i fav-i"') : STOP_KINDS[p.kind] ? icon('bus') : p.kind ? icon('pin') : icon('stops');
    return `<div class="pick-row" role="option" aria-selected="${idx === st.at}" style="--n:${Math.min(idx, 10)}">
      <button type="button" class="pick-go" data-pick-idx="${idx}">${ic}<span class="txt"><strong>${lbl ? `<em class="lbl">${esc(lbl)}</em>` : ''}<span>${mark(p.name)}</span></strong>${sub ? `<small>${esc(sub)}</small>` : ''}</span></button>
      <button type="button" class="star-btn ${starred ? 'on' : ''}" data-pick-star="${idx}" aria-label="${starred ? 'Unstar' : 'Star'} ${esc(p.name)}">${icon('fav')}</button></div>`;
  };
  let html = '';
  if (q.length < 2) {
    html += `<div class="pick-sec"><button type="button" class="pick-action" data-pick-here>${icon('locate')}<span>Use current location<small>${esc(st.hereMsg || (currentAddress ? currentAddress.name : 'Uses your current street address directly'))}</small></span></button></div>`;
    const favs = places.filter(p => !q || p.name.toLowerCase().includes(ql) || (p.label && p.label.toLowerCase().includes(ql))).filter(x => !seen.has(x.id) && seen.add(x.id));
    if (favs.length) html += `<div class="pick-sec"><h3>Starred places</h3><div class="pick-list">${favs.map(x => rowHtml(x, STOP_KINDS[x.kind] || (x.kind ? 'Address' : ''))).join('')}</div></div>`;
    const recs = recentPlaces().filter(p => !q || p.name.toLowerCase().includes(ql)).filter(x => !seen.has(x.id) && seen.add(x.id));
    if (recs.length) html += `<div class="pick-sec"><h3>Recent</h3><div class="pick-list">${recs.map(x => rowHtml(x, STOP_KINDS[x.kind] || '')).join('')}</div></div>`;
    if (favs.length + recs.length < 3) {
      const hubs = HUBS.filter(x => !seen.has(x.id) && seen.add(x.id));
      html += `<div class="pick-sec"><h3>Major hubs</h3><div class="pick-list">${hubs.map(x => rowHtml(x)).join('')}</div></div>`;
    }
  } else {
    const favs = places.filter(p => p.name.toLowerCase().includes(ql) || (p.label && p.label.toLowerCase().includes(ql))).filter(x => !seen.has(x.id) && seen.add(x.id));
    if (favs.length) html += `<div class="pick-sec"><h3>Starred</h3><div class="pick-list">${favs.map(x => rowHtml(x, STOP_KINDS[x.kind] || (x.kind ? 'Address' : ''))).join('')}</div></div>`;
    const sts = st.hits.filter(x => !seen.has(x.id) && seen.add(x.id));
    const hitNames = new Set(sts.map(x => x.name.toLowerCase()));
    if (sts.length) html += `<div class="pick-sec"><h3>Train stations</h3><div class="pick-list">${sts.map(x => rowHtml(x)).join('')}</div></div>`;
    const localStops = st.spots.filter(x => STOP_KINDS[x.kind] && !hitNames.has(x.name.toLowerCase()) && !seen.has(x.id) && seen.add(x.id));
    if (localStops.length) html += `<div class="pick-sec"><h3>Bus &amp; local stops</h3><div class="pick-list">${localStops.map(x => rowHtml(x, STOP_KINDS[x.kind])).join('')}</div></div>`;
    const addrs = st.spots.filter(x => !STOP_KINDS[x.kind] && !hitNames.has(x.name.toLowerCase()) && !seen.has(x.id) && seen.add(x.id));
    if (addrs.length) html += `<div class="pick-sec"><h3>Addresses &amp; places</h3><div class="pick-list">${addrs.map(x => rowHtml(x, 'Door-to-door')).join('')}</div></div>`;
    if (!flat.length) html = `<p class="note">${st.busyS || st.busyP ? `Searching for “${esc(q)}”…` : `No stations, bus stops, or addresses found for “${esc(q)}”.`}</p>`;
  }
  st.flat = flat;
  box.innerHTML = html;
}
function choosePicked(p) {
  if (!p || !pickState) return;
  const mode = pickState.mode;
  pickModal.close();
  if (mode === 'star') {
    if (!hasPlace(p.id)) {
      places.unshift(cleanPlace({...p, addedAt: Date.now()}));
      places = places.slice(0, 60); delete removed['place:' + p.id]; markDirty();
    }
    if (S.view === 'home') drawHomeMain(); else if (S.view === 'trips') drawTrips();
    openPlaceEdit(p.id);
    return;
  }
  picked[mode] = cleanPlace(p);
  if (picked.from && picked.to && picked.from.id === picked.to.id) delete picked[mode === 'from' ? 'to' : 'from'];
  refreshFormFields();
  if ($('#formerr')) $('#formerr').textContent = '';
}
pickModal.addEventListener('close', () => { if (pickState) { clearTimeout(pickState.wait); clearTimeout(pickState.later); pickState = null; } });
pickModal.onclick = e => {
  if (e.target === pickModal) return pickModal.close();
  const q = s => e.target.closest?.(s); let b;
  if (q('[data-pick-close]')) pickModal.close();
  else if (b = q('[data-pick-idx]')) choosePicked(pickState?.flat[+b.dataset.pickIdx]);
  else if (b = q('[data-pick-star]')) { const item = pickState?.flat[+b.dataset.pickStar]; if (item) { togglePlace(item); drawPickBody(); } }
  else if (q('[data-pick-here]')) {
    if (!pickState) return;
    pickState.hereMsg = 'Finding your current address…'; drawPickBody();
    findCurrentAddress((place, err) => {
      if (!pickState) return;
      if (place) { choosePicked(place); toast(`Using ${place.name}`); }
      else { pickState.hereMsg = err || 'Location is not available.'; drawPickBody(); }
    });
  }
};

let looking = null;
function search() {
  const from = cleanPlace(picked.from), to = cleanPlace(picked.to);
  store.set('last', {from, to});
  store.set('recent', [{from, to, addedAt: Date.now()}, ...store.get('recent', []).filter(r => r.from.id !== from.id || r.to.id !== to.id)].slice(0, 5));
  markDirty();
  const q = new URLSearchParams({from: from.id, to: to.id, arrive: String(whenMode === 'arrive')});
  if (whenMode !== 'now') q.set('when', $('#when')?.value || whenValue || berlinNow());
  Object.assign(S, {query: q, names: [from.name, to.name], ends: [from, to], found: [], next: null, previous: null, sort: mine.sort, error: '', loading: true, scroll: 0, freshKeys: null, cue: null});
  go('#/results'); load();
}
async function load(cursor, side = 'next') {
  looking?.abort(); const ctl = looking = new AbortController(), q = new URLSearchParams(S.query); q.set('ticket', mine.ticket); if (cursor) q.set('cursor', cursor);
  const anchorKey = cursor && side === 'previous' && S.found.length ? keyOf(S.found[0].legs) : null;
  const anchorTop = anchorKey ? $(`[data-trip-key="${CSS.escape(anchorKey)}"]`)?.getBoundingClientRect().top ?? null : null;
  S.loading = true; S.error = '';
  let added = [];
  try {
    const d = await api('/api/search?' + q, null, ctl.signal), seen = new Set(S.found.map(t => keyOf(t.legs)));
    added = d.trips.filter(t => !seen.has(keyOf(t.legs))).sort(byTime);
    S.found.push(...added); S.found.sort(byTime);
    if (!cursor) { S.next = d.next; S.previous = d.previous; S.freshKeys = null; S.cue = null; }
    else {
      S[side] = d[side];
      if (added.length) {
        S.freshKeys = new Set(added.map(t => keyOf(t.legs)));
        S.cue = side === 'previous'
          ? {side, targetKey: keyOf(added.at(-1).legs), more: added.length - 1, edgeKey: keyOf(added[0].legs)}
          : {side, targetKey: keyOf(added[0].legs), more: added.length - 1, edgeKey: keyOf(added.at(-1).legs)};
      } else toast(side === 'previous' ? 'No earlier trains found' : 'No later trains found');
    }
  } catch (e) { if (e.name === 'AbortError') return; S.error = e.message; }
  S.loading = false;
  if (S.view !== 'results') return;
  drawResults();
  if (cursor && added.length && S.sort === 'time') {
    if (side === 'previous' && anchorKey && anchorTop != null) {
      const aEl = $(`[data-trip-key="${CSS.escape(anchorKey)}"]`);
      if (aEl) scrollBy({top: aEl.getBoundingClientRect().top - anchorTop, behavior: 'instant'});
    }
    const targetEl = S.cue && $(`[data-trip-key="${CSS.escape(S.cue.targetKey)}"]`);
    if (targetEl) requestAnimationFrame(() => {
      const pad = side === 'previous' ? 92 : 76;
      const top = Math.max(0, scrollY + targetEl.getBoundingClientRect().top - pad);
      scrollTo({top, behavior: still.matches ? 'auto' : 'smooth'});
    });
  }
}
const byTime = (a, b) => ms(a.legs[0].from.sched) - ms(b.legs[0].from.sched);
const length = t => mins(t.legs.at(-1).to.sched, t.legs[0].from.sched);

function drawResults() {
  if (!S.query) return go('#/');
  const w = S.query.get('when'), starred = S.ends && hasRoute(S.ends[0], S.ends[1]);
  $('#head').innerHTML = `<div class="mini-head"><div class="mh-main"><a class="icon" href="#/" aria-label="Change the search">${icon('back')}</a><div><h1>${esc(S.names[0])} <span class="to">${icon('later')}</span> ${esc(S.names[1])}</h1><p>${S.query.get('arrive') === 'true' ? 'Arrive by' : 'Leave'} ${w ? `${day(w)}, ${w.slice(11, 16)}` : 'now'}</p></div></div>${S.ends ? `<button class="icon mh-act ${starred ? 'fav-on' : ''}" data-act="star-route" aria-label="${starred ? 'Remove starred route' : 'Star this route'}" title="${starred ? 'Remove starred route' : 'Star this route'}">${icon('fav')}</button>` : ''}</div>${S.loading ? '<div class="busy" role="progressbar" aria-label="Looking for trains"><i></i></div>' : ''}`;
  const list = [...S.found].sort(S.sort === 'safe' ? (a, b) => odds(b).rank - odds(a).rank || byTime(a, b) : S.sort === 'fast' ? (a, b) => length(a) - length(b) || byTime(a, b) : byTime);
  const best = list.length > 2 ? Math.max(...list.map(t => odds(t).rank)) : 2, fast = list.length > 2 ? Math.min(...list.map(length)) : 0;
  const fresh = !$('.results'), cue = S.sort === 'time' ? S.cue : null;
  const itemsHtml = list.map((t, i) => {
    const tk = keyOf(t.legs), c = card(t, i, [odds(t).rank === best && 'Safest', length(t) === fast && 'Fastest'].filter(Boolean));
    if (cue && cue.targetKey === tk) {
      if (cue.side === 'previous') {
        const msg = cue.more > 0 ? `↑ ${cue.more} more earlier train${cue.more === 1 ? '' : 's'} above · scroll up` : '↑ Earlier train loaded';
        return `<button type="button" class="page-cue up" data-scroll-key="${esc(cue.edgeKey)}">${msg}</button>${c}`;
      }
      const msg = cue.more > 0 ? `↓ ${cue.more} more later train${cue.more === 1 ? '' : 's'} below · scroll down` : '↓ Later train loaded';
      return `${c}<button type="button" class="page-cue down" data-scroll-key="${esc(cue.edgeKey)}">${msg}</button>`;
    }
    return c;
  }).join('');
  $('#main').innerHTML = `<div class="results ${fresh ? 'fresh' : ''}">
    <div class="mine">${ticketPick()}${mine.ticket === 'any' ? '' : `<p class="fine">${ticketSay()}</p>`}</div>
    ${S.found.length > 1 ? `<fieldset class="seg small"><legend class="hide">Sort by</legend>${[['time', 'By time'], ['safe', 'Safest first'], ['fast', 'Fastest first']].map(([v, t]) => `<label><input type="radio" name="sort" value="${v}" ${S.sort === v ? 'checked' : ''}><span>${t}</span></label>`).join('')}</fieldset>` : ''}
    ${S.error ? `<p class="note" role="alert">${esc(S.error)} <button class="link" data-act="again">Try again</button></p>` : ''}
    ${S.previous && S.found.length && S.sort === 'time' ? '<button class="btn quiet more" data-act="previous">Earlier trains</button>' : ''}
    ${itemsHtml}
    ${S.loading && !S.found.length ? '<div class="ghost"></div><div class="ghost"></div><div class="ghost"></div>' : ''}
    ${!S.loading && !S.error && !S.found.length ? `<p class="note">${mine.ticket === 'any' ? 'No trains found for this time. Try another time.' : `No trains found that a ${TICKETS[mine.ticket]} covers. <button class="link" data-act="anyticket">Show all trains</button>`}</p>${S.next ? '<button class="btn quiet more" data-act="next">Look later</button>' : ''}` : ''}
    ${S.next && S.found.length && S.sort === 'time' ? '<button class="btn quiet more" data-act="next">Later trains</button>' : ''}</div>`;
  $$('[name=sort]').forEach(r => r.onchange = () => { S.sort = r.value; S.cue = null; S.freshKeys = null; const paint = () => drawResults(); document.startViewTransition && !still.matches ? document.startViewTransition(paint) : paint(); });
}
function card(t, i, tags) {
  const a = t.legs[0], b = t.legs.at(-1), o = odds(t), n = t.legs.length - 1, tk = keyOf(t.legs), k = 'c' + tk.replace(/[^a-z0-9]/gi, '').slice(-60);
  const crowd = t.legs.reduce((s, l) => Math.max(s, l.week?.busy ?? 0), 0), shaky = Math.max(...t.legs.map(l => l.cancelRisk ?? 0)) >= .15;
  return `<a class="card trip ${S.freshKeys?.has(tk) ? 'just-added' : ''}" href="#/trip/${pack(t.legs.map(slim))}" data-found="${S.found.indexOf(t)}" data-trip-key="${esc(tk)}" style="--n:${i};view-transition-name:${k}">
    <div class="top"><div class="times">${clock(a.from, 'big')}<i></i>${clock(b.to, 'big')}</div>${verdict(o)}</div>
    ${strip(t)}
    <div class="sub"><span>${mins(a.from.sched, Date.now()) > 0 && mins(a.from.sched, Date.now()) < 90 ? `in ${left(a.from.real)} min` : day(a.from.sched)}, ${span(length(t))}, ${n ? `${n} change${n > 1 ? 's' : ''}` : 'direct'}${plat(a.from) ? ` <span class="plat-inline ${a.from.track || a.from.usual?.plan ? '' : 'usual'}">${a.from.track || a.from.usual?.plan ? '' : 'usually '}Pl. ${esc(plat(a.from))}</span>` : ''}</span><span class="${o.tone}t">${esc(o.say)}</span></div>
    ${walks(t)}
    ${tags.length || a.startsHere || crowd || shaky ? `<div class="tags">${tags.map(x => `<b>${x}</b>`).join('')}${a.startsHere ? '<span>First train starts here</span>' : ''}${crowd ? `<span>${icon('people')}Busy on ${crowd} of 7 days</span>` : ''}${shaky ? '<span>Higher risk of cancellation</span>' : ''}</div>` : ''}</a>`;
}

/* ---------- now travelling (live active trip card & bar) ---------- */
let activeFetchedAt = 0, activeFetchId = '';
function tripSnapshot(t) {
  const last = store.get('snap:' + t.id, null);
  if (last && last.legs?.length === t.legs.length) {
    const fetchedAt = last._savedAt || (last.now ? last.now * 1000 : 0);
    return {d: last, hasSnap: true, savedAt: fetchedAt, isOffline: !navigator.onLine || (fetchedAt > 0 && Date.now() - fetchedAt > 180_000)};
  }
  return {d: {legs: t.legs.map(l => ({...l, from: {...l.from, real: l.from.sched, delay: 0}, to: {...l.to, real: l.to.sched, delay: 0}}))}, hasSnap: false, savedAt: 0, isOffline: !navigator.onLine};
}
function travelInfo(t, now = Date.now()) {
  const {d, hasSnap, savedAt, isOffline} = tripSnapshot(t), L = d.legs, at = s => ms(s.real || s.sched);
  const start = at(L[0].from), end = at(L.at(-1).to);
  if (now > end || start - now > 15 * 6e4) return null;
  const spanMs = Math.max(1, end - start), p = Math.max(0, Math.min(1, (now - start) / spanMs));
  const mode = now < start ? 'soon' : L.some(l => now >= at(l.from) && now < at(l.to)) ? 'live' : 'wait';
  const curIdx = mode === 'soon' ? 0 : Math.max(0, L.findIndex((l, i) => now < at(l.to) || (L[i + 1] && now < at(L[i + 1].from))));
  const cur = L[curIdx] || L[0], nxt = L[curIdx + 1];
  const on = s => s.track ? `Platform ${esc(s.track)}` : s.usual ? `${s.usual.plan ? 'Platform' : 'Usually platform'} ${esc(s.usual.track)}` : '';
  let badge = 'Now travelling', headline = '', whereHtml = '', trainName = short(cur.name), delay = hasSnap ? (cur.from.delay || 0) : null;
  if (mode === 'soon') {
    badge = 'Boarding soon';
    const m = left(start, now);
    headline = `${short(L[0].name)} leaves in ${m ? span(m) : 'moments'}`;
    whereHtml = `${on(L[0].from) ? `<b>${on(L[0].from)}</b> · ` : ''}${esc(L[0].from.name)}`;
  } else if (mode === 'wait' && nxt) {
    badge = 'Changing trains';
    trainName = short(nxt.name);
    delay = hasSnap ? (nxt.from.delay || 0) : null;
    const m = left(at(nxt.from), now);
    headline = `Change to ${short(nxt.name)} in ${m ? span(m) : 'moments'}`;
    whereHtml = `${on(nxt.from) ? `<b>${on(nxt.from)}</b> · ` : ''}${esc(nxt.from.name)}`;
  } else {
    const m = left(at(cur.to), now);
    headline = `${m ? span(m) : 'Arriving'} to ${cur.to.name}`;
    const w = cur.live && !cur.cancelled ? whereabouts(cur, now) : null;
    if (w?.at) whereHtml = `Now at <b>${esc(w.at.name)}</b> <small>· leaves ${fmt(w.dep)}</small>`;
    else if (w?.next) { const nm = left(w.arr, now); whereHtml = `Next stop: <b>${esc(w.next.name)}</b> <small>${nm ? `in ${span(nm)}` : 'any moment'}</small>`; }
    else whereHtml = `On <b>${esc(short(cur.name))}</b>${on(cur.to) ? ` <small>· ${on(cur.to)}</small>` : ''}`;
    if (hasSnap) delay = cur.to.delay ?? cur.from.delay ?? 0;
  }
  const dots = L.slice(1).map((l, i) => {
    const prevEnd = at(L[i].to), nextStart = at(l.from), mid = (prevEnd + nextStart) / 2;
    return {at: Math.max(.04, Math.min(.96, (mid - start) / spanMs)), tone: l.connection ? tone(l.connection.p) : '', done: now >= nextStart};
  });
  return {trip: t, d, hasSnap, savedAt, isOffline, mode, badge, headline, whereHtml, trainName, delay, p, start, end, dots, href: '#/trip/' + pack(t.legs)};
}
function activeTrip(now = Date.now()) {
  let soon = null;
  for (const t of [...trips].sort(byTime)) {
    const info = travelInfo(t, now);
    if (!info) continue;
    if (info.mode !== 'soon') return info;
    if (!soon) soon = info;
  }
  return soon;
}
function nowTravellingCard(info) {
  const a = info.d.legs[0].from, b = info.d.legs.at(-1).to;
  const delayBadge = info.delay == null ? '' : info.delay > 0 ? `<span class="live-delay ${lateTone(info.delay)}">+${info.delay} min</span>` : '<span class="live-delay good">On time</span>';
  const srcBadge = info.isOffline ? `<span class="live-delay mid">${!navigator.onLine ? 'Offline' : 'Saved'}${info.savedAt ? ` · ${fmt(info.savedAt)}` : ''}</span>` : '';
  return `<a class="live-now ${info.mode}" href="${info.href}" data-live-card="${esc(info.trip.id)}" style="--p:${info.p.toFixed(4)}">
    <div class="live-stage" aria-hidden="true">
      <div class="ls-masts"></div>
      <div class="ls-cat"></div>
      <div class="ls-rail">
        <div class="ls-track"><div class="ls-fill"></div></div>
        ${info.dots.map(x => `<i class="live-dot ${x.done ? 'done' : x.tone}" style="left:${(x.at * 100).toFixed(2)}%"></i>`).join('')}
        <div class="ls-train">
          <svg class="ls-ice" viewBox="0 0 140 28" aria-hidden="true">
            <defs><linearGradient id="ls-beam" x1="0" y1="0" x2="1" y2="0"><stop offset="0%" stop-color="#fff7b8" stop-opacity=".78"/><stop offset="100%" stop-color="#fff7b8" stop-opacity="0"/></linearGradient></defs>
            <polygon class="ls-glow" fill="url(#ls-beam)" points="104,9 140,2 140,24 104,19"/>
            <path fill="#fff" d="M10 4H86C96 4 106 10 106 15C106 20 96 24 86 24H10C4 24 1 20 1 14C1 8 4 4 10 4Z"/>
            <rect fill="#EC0016" x="4" y="14.5" width="98" height="3" rx="1.4"/>
            <g fill="#14161a" opacity=".82"><rect x="12" y="7.5" width="16" height="4.8" rx="1.5"/><rect x="32" y="7.5" width="16" height="4.8" rx="1.5"/><rect x="52" y="7.5" width="16" height="4.8" rx="1.5"/><path d="M72 7.5H86C91 7.5 95 9.5 97 12.3H72Z"/></g>
          </svg>
          <span class="ls-lbl" data-ln-loco>${esc(info.trainName.slice(0, 10))}</span>
        </div>
      </div>
      <div class="ls-ends"><span>${esc(a.name)}</span><span>${esc(b.name)}</span></div>
    </div>
    <div class="ln-body">
      <div class="ln-top"><div>
        <div class="ln-meta"><span class="live-tag"><i class="live-beacon ${info.mode}"></i><span>${esc(info.badge)}</span></span>${delayBadge}${srcBadge}</div>
        <h3 data-ln-head>${esc(info.headline)}</h3>
        <p class="ln-sub">${esc(a.name)} ${icon('later')} ${esc(b.name)} · ${fmt(a.real || a.sched)} – ${fmt(b.real || b.sched)}</p>
      </div>${info.hasSnap ? verdict(odds(info.d)) : ''}</div>
      <div class="live-foot"><span class="live-where" data-ln-where>${info.whereHtml}</span><span class="live-cta">Track live ${icon('later')}</span></div>
    </div>
  </a>`;
}
function drawNowBar() {
  const bar = $('#now-bar'); if (!bar) return;
  const info = activeTrip();
  const viewingSame = S.view === 'trip' && S.cur && info && keyOf(S.cur.legs) === keyOf(info.trip.legs);
  if (!info || viewingSame) { bar.hidden = true; bar.innerHTML = ''; bar.dataset.tid = ''; document.body.classList.remove('has-live-bar'); return; }
  bar.hidden = false;
  bar.className = info.mode;
  bar.style.setProperty('--p', info.p.toFixed(4));
  document.body.classList.add('has-live-bar');
  const delayPill = info.isOffline
    ? `<span class="nb-pill mid">${!navigator.onLine ? 'Offline' : 'Saved'}${info.savedAt ? ` · ${fmt(info.savedAt)}` : ''}</span>`
    : info.delay == null ? '' : info.delay > 0 ? `<span class="nb-pill ${lateTone(info.delay)}">+${info.delay} min</span>` : '<span class="nb-pill good">On time</span>';
  if (bar.dataset.tid !== info.trip.id || bar.dataset.mode !== info.mode) {
    bar.dataset.tid = info.trip.id; bar.dataset.mode = info.mode;
    bar.innerHTML = `<span class="nb-track" aria-hidden="true"><i class="nb-prog"></i></span><a href="${info.href}"><span class="nb-left"><i class="live-beacon ${info.mode}"></i><span class="nb-txt"><span class="nb-top"><span class="nb-kicker">${esc(info.badge)}</span><span class="nb-pill" data-nb-train>${esc(info.trainName)}</span><span data-nb-delay>${delayPill}</span></span><b data-nb-head>${esc(info.headline)}</b><small data-nb-where>${info.whereHtml}</small></span></span><span class="nb-go">Live ${icon('later')}</span></a>`;
  } else {
    const h = $('[data-nb-head]', bar), w = $('[data-nb-where]', bar), tr = $('[data-nb-train]', bar), dl = $('[data-nb-delay]', bar);
    if (h && h.textContent !== info.headline) h.textContent = info.headline;
    if (w && w.innerHTML !== info.whereHtml) w.innerHTML = info.whereHtml;
    if (tr && tr.textContent !== info.trainName) tr.textContent = info.trainName;
    if (dl && dl.innerHTML !== delayPill) dl.innerHTML = delayPill;
  }
  refreshActiveTrip(info.trip);
}
function tickActiveTravel() {
  const info = activeTrip();
  drawNowBar();
  const card = $('[data-live-card]');
  if (!card) return;
  if (!info || card.dataset.liveCard !== info.trip.id) {
    if (S.view === 'home') drawHomeMain(); else if (S.view === 'trips') drawTrips();
    return;
  }
  card.style.setProperty('--p', info.p.toFixed(4));
  const h = $('[data-ln-head]', card), w = $('[data-ln-where]', card), l = $('[data-ln-loco]', card);
  if (h && h.textContent !== info.headline) h.textContent = info.headline;
  if (w && w.innerHTML !== info.whereHtml) w.innerHTML = info.whereHtml;
  if (l && l.textContent !== info.trainName.slice(0, 10)) l.textContent = info.trainName.slice(0, 10);
  if (Date.now() - activeFetchedAt > EVERY) refreshActiveTrip(info.trip);
}
async function refreshActiveTrip(t) {
  if (!t || (S.cur && S.cur.id === t.id) || !navigator.onLine) return;
  if (activeFetchId === t.id && Date.now() - activeFetchedAt < EVERY) return;
  activeFetchId = t.id; activeFetchedAt = Date.now();
  try {
    const d = await api('/api/live', {legs: t.legs});
    saveSnap(t.id, d);
    if (S.view === 'home') drawHomeMain(); else if (S.view === 'trips') drawTrips();
    drawNowBar();
    // Pre-cache boarding, platform, signal route & backup trains offline if not cached yet
    const cached = await offGet(t.id);
    if (!cached?.route || !cached?.boarding) {
      const body = {legs: t.legs};
      const [platform, boarding, routeRes, also] = await Promise.all([
        api('/api/platform', body).then(x => x.legs).catch(() => null),
        api('/api/boarding', body).then(x => x.legs).catch(() => null),
        api('/api/route', {legs: t.legs, network: mine.network}).then(x => x.legs).catch(() => null),
        api('/api/also', {legs: t.legs, ticket: mine.ticket}).then(x => x.legs).catch(() => null),
      ]);
      offSave(t.id, t.legs, {platform, boarding, route: routeRes, routeNetwork: mine.network, also});
    }
  } catch {}
}

/* ---------- saved trips ---------- */
function savedCard(t) {
  const a = t.legs[0].from, b = t.legs.at(-1).to, last = store.get('snap:' + t.id, null), wait = left(a.sched), over = ms(b.sched) < Date.now() - 36e5;
  const d = last && last.legs.length === t.legs.length ? last : {legs: t.legs.map((l, i) => ({...l, from: {...l.from, real: l.from.sched}, to: {...l.to, real: l.to.sched}}))};
  return `<article class="card saved ${over ? 'over' : ''}"><a href="#/trip/${pack(t.legs)}"><div class="top"><div><h3>${esc(a.name)} ${icon('later')} ${esc(b.name)}</h3><p>${day(a.sched)}, ${fmt(a.sched)} – ${fmt(b.sched)}${wait > 0 && wait < 1440 ? `. Leaves in ${span(wait)}` : wait <= 0 && !over ? '. Under way' : ''}</p></div>${last && !over ? verdict(odds(last)) : ''}</div>${strip(d, Date.now())}</a>
    <button class="icon bin" data-del="${t.id}" aria-label="Remove this trip">${icon('bin')}</button></article>`;
}
function drawTrips() {
  pruneOffline();
  trips.sort(byTime);
  const live = activeTrip();
  const up = trips.filter(t => ms(t.legs.at(-1).to.sched) > Date.now() - 36e5 && t.id !== live?.trip.id), old = trips.filter(t => !up.includes(t) && t.id !== live?.trip.id).reverse();
  $('#head').innerHTML = `<div class="mini-head"><div class="mh-main"><div><h1>My trips</h1><p id="sync-sub">${esc(syncStatusLine())}</p></div></div><button class="btn sync-btn mh-act ${sync.key ? 'live' : ''}" data-act="sync">${icon('sync')}<span>${sync.key ? (syncBusy || sync.dirty ? 'Syncing…' : 'Synced') : 'Sync'}</span></button></div>`;
  const routeRows = routes.map((r, i) => `<div class="saved-row"><button class="row-go" data-star-route="${i}">${icon('fav')}<span><b>${esc(r.from.name)} ${icon('later')} ${esc(r.to.name)}</b></span></button><div class="row-acts"><button class="icon" data-rev-route="${i}" aria-label="Search in reverse" title="Search in reverse">${icon('swap')}</button><button class="icon" data-del-route="${i}" aria-label="Remove starred route">${icon('bin')}</button></div></div>`).join('');
  const placeRows = places.map(p => `<div class="saved-row"><button class="row-go" data-pick-place="${esc(p.id)}">${icon('fav')}<span><b>${esc(p.label || p.name)}</b>${p.label ? `<small>${esc(p.name)}</small>` : ''}</span></button><div class="row-acts"><button class="icon" data-edit-place="${esc(p.id)}" aria-label="Edit label for ${esc(p.name)}" title="Edit label">${icon('edit')}</button><button class="icon" data-del-place="${esc(p.id)}" aria-label="Remove ${esc(p.name)}">${icon('bin')}</button></div></div>`).join('');
  $('#main').innerHTML = `<div class="saves">`
    + (live ? nowTravellingCard(live) : '')
    + (up.length ? (live ? '<h2>Upcoming trips</h2>' : '') + up.map(savedCard).join('') : live ? '' : '<p class="note">No trips saved yet. Open a trip and choose “Follow this trip”. <a href="#/">Search for trains</a></p>')
    + (routes.length ? `<h2>Starred routes</h2>${routeRows}` : '')
    + (places.length ? `<h2>Starred places</h2>${placeRows}` : '')
    + (old.length ? `<h2>Past trips</h2>${old.map(savedCard).join('')}` : '')
    + '</div>';
  if (live) refreshActiveTrip(live.trip);
}

/* ---------- preferences / settings page ---------- */
function drawSettings() {
  const curTheme = store.get('theme', null) || '';
  const notif = !('Notification' in window) ? 'Not supported in this browser' : Notification.permission === 'granted' ? 'On while a trip page stays open' : Notification.permission === 'denied' ? 'Blocked in browser settings' : 'Off';
  const pwaNote = pwaBlock();
  const syncCard = sync.key ? `
    <div class="sync-status"><i class="sync-dot ${syncErr || sync.dirty ? 'warn' : ''}"></i><span>${esc(syncStatusLine())}</span></div>
    <p class="fine">${persistOk ? 'Browser storage is marked persistent on this device.' : 'Synced to this server under your private key.'}</p>
    <div class="sync-row">
      <button type="button" class="btn main" data-act="sync-copy-link">${icon('copy')}Copy sync link</button>
      ${navigator.share ? `<button type="button" class="btn" data-act="sync-share">${icon('share')}Share link</button>` : ''}
      <button type="button" class="btn" data-act="sync-now" ${syncBusy ? 'disabled' : ''}>${icon('sync')}${syncBusy ? 'Syncing…' : 'Sync now'}</button>
    </div>
    <div class="sync-row">
      <button type="button" class="btn" data-act="sync">Key & server options…</button>
    </div>` : `
    <p class="fine">Save your trips, starred places, routes and preferences under a private random link—no account or email required.</p>
    <div class="sync-row">
      <button type="button" class="btn main" data-act="sync-enable">${icon('sync')}Turn on sync</button>
      <button type="button" class="btn" data-act="sync">Connect existing key…</button>
    </div>`;
  $('#head').innerHTML = `<div class="mini-head"><div class="mh-main"><a class="icon" href="#/" aria-label="Back">${icon('back')}</a><div><h1>Settings</h1><p>Appearance, travel defaults & sync</p></div></div></div>`;
  $('#main').innerHTML = `<div class="settings">
    <section class="set-card" style="--n:0"><h2>Appearance</h2>
      <p class="fine">Choose how Anschluss looks on this device.</p>
      ${choice('theme', 'set-theme', 'Appearance', THEMES, curTheme)}
    </section>
    <section class="set-card" style="--n:1"><h2>Travel defaults</h2>
      <div class="set-row"><div><b>Ticket filter</b><small>${esc(ticketSay() || 'Shows all trains including ICE, IC, regional and FlixTrain.')}</small></div></div>
      ${ticketPick()}
      <div class="set-row"><div><b>Mobile network</b><small>Used for trackside signal maps along your train.</small></div></div>
      ${networkPick('set')}
      <div class="set-row"><div><b>Default results order</b><small>How search results are sorted first.</small></div></div>
      ${choice('defsort', 'set-sort', 'Default results sort', SORTS, mine.sort)}
    </section>
    <section class="set-card" style="--n:2"><h2>Live trip alerts</h2>
      <div class="set-row"><div><b>Browser notifications</b><small>${esc(notif)}</small></div>
        ${'Notification' in window && Notification.permission === 'default' ? `<button type="button" class="btn" data-act="alerts-set">${icon('bell')}Enable alerts</button>` : ''}
      </div>
    </section>
    <section class="set-card" style="--n:3"><h2>Sync & offline backup</h2>
      ${syncCard}
      ${pwaNote}
      <div class="sync-row">
        <button type="button" class="btn" data-act="backup-export">${icon('download')}Export JSON</button>
        <button type="button" class="btn" data-act="backup-import">Import JSON</button>
      </div>
      <input type="file" id="backup-file-set" accept="application/json" hidden>
    </section>
    <section class="set-card" style="--n:4"><h2>Data & model status</h2>
      <dl class="meta-dl">
        <div><dt>Delay data until</dt><dd>${esc(metaInfo?.data_until || '—')}</dd></div>
        <div><dt>Model trained</dt><dd>${esc(metaInfo?.trained_until || '—')}</dd></div>
        <div><dt>Coverage grid</dt><dd>${esc(metaInfo?.coverage || '—')}</dd></div>
        <div><dt>Saved locally</dt><dd>${trips.length} trips · ${places.length} places</dd></div>
      </dl>
      <div class="set-row"><div><b>Recent searches</b><small>Clear your search history without removing saved trips or stars.</small></div>
        <button type="button" class="btn" data-act="clear-recent">Clear history</button>
      </div>
    </section>
  </div>`;
  const bf = $('#backup-file-set');
  if (bf) bf.onchange = () => importBackupFile(bf.files?.[0]);
}

/* ---------- one trip ---------- */
const EVERY = 60000;
function openTrip(arg) {
  let legs; try { legs = unpack(arg); if (!legs.length) throw 0; } catch { $('#head').innerHTML = '<div class="mini-head"><div><h1>This link does not work</h1></div></div>'; $('#main').innerHTML = '<p class="note">The trip link is incomplete. <a href="#/">Search for trains</a></p>'; return; }
  const kept = trips.find(t => keyOf(t.legs) === keyOf(legs)), known = S.found.find(t => keyOf(t.legs) === keyOf(legs));
  const snap = kept && store.get('snap:' + kept.id, null);
  S.cur = {legs, id: kept?.id, data: known || snap || null, stale: !known, fromCache: !known && !!snap, extra: {}, liveLoaded: new Set(), open: new Set(), auto: new Set(), tile: '', first: true, warned: new Set(), layoutState: {}};
  closeMap(); $('#map').innerHTML = '<button class="btn" id="showmap">Show the map</button>'; $('#signal').innerHTML = ''; $('#mapbox').hidden = false;
  document.title = `${legs[0].from.name} to ${legs.at(-1).to.name}`;
  if (S.cur.data) drawTrip(); else { $('#head').innerHTML = `<div class="mini-head"><a class="icon" href="#/" aria-label="Back">${icon('back')}</a><div><h1>${esc(legs[0].from.name)} ${icon('later')} ${esc(legs.at(-1).to.name)}</h1><p>Getting live data…</p></div></div><div class="busy"><i></i></div>`; $('#main').innerHTML = '<div class="ghost"></div><div class="ghost"></div>'; }
  const c = S.cur;
  if (kept) offGet(kept.id).then(cached => {
    if (S.cur !== c || !cached) return;
    let changed = false;
    for (const k of ['platform', 'boarding', 'route', 'also']) {
      if (cached[k] && !c.liveLoaded.has(k)) { c.extra[k] = cached[k]; changed = true; }
    }
    if (changed) {
      c.cachedExtrasAt = cached.savedAt || 0;
      if (c.data) drawTrip();
      if (c.extra.route) { drawSignal(); if (!hasMap() && wide.matches) showMap(); }
    }
  });
  refresh().then(() => { if (S.cur === c) details(); });
}
function openDemoTrip() {
  const now = Date.now(), iso = m => new Date(now + m * 6e4).toISOString();
  const demoDays = [
    {date: '2026-12-23', state: 'ran', delay: 1, planned: '13:51', busy: false, short: false},
    {date: '2026-12-24', state: 'ran', delay: 0, planned: '13:51', busy: false, short: false},
    {date: '2026-12-25', state: 'ran', delay: 3, planned: '13:51', busy: false, short: false},
    {date: '2026-12-26', state: 'ran', delay: 11, planned: '13:51', busy: true, short: false},
    {date: '2026-12-27', state: 'ran', delay: 2, planned: '13:51', busy: false, short: false},
    {date: '2026-12-28', state: 'ran', delay: 0, planned: '13:51', busy: false, short: false},
    {date: '2026-12-29', state: 'ran', delay: 4, planned: '13:51', busy: false, short: false},
  ];
  const rbDays = [
    {date: '2026-12-23', state: 'ran', delay: 0, planned: '15:08', busy: false, short: false},
    {date: '2026-12-24', state: 'ran', delay: 2, planned: '15:08', busy: false, short: false},
    {date: '2026-12-25', state: 'ran', delay: 0, planned: '15:08', busy: false, short: false},
    {date: '2026-12-26', state: 'ran', delay: 7, planned: '15:08', busy: false, short: false},
    {date: '2026-12-27', state: 'ran', delay: 1, planned: '15:08', busy: false, short: false},
    {date: '2026-12-28', state: 'ran', delay: 0, planned: '15:08', busy: false, short: false},
    {date: '2026-12-29', state: 'ran', delay: 1, planned: '15:08', busy: false, short: false},
  ];
  const stop = (name, lat, lon, m, tr) => ({name, lat, lon, stopId: null, sched: iso(m), real: iso(m), delay: 0, track: tr, schedTrack: tr, cancelled: false});
  const mid = (name, m, tr, first = false, end = false) => ({name, passed: false, cancelled: false, arr: first ? {} : {sched: iso(m), real: iso(m), delay: 0, track: tr}, dep: end ? {} : {sched: iso(first ? m : m + 1), real: iso(first ? m : m + 1), delay: 0, track: tr}});
  const legs = [
    {tripId: 'demo-re1', name: 'RE1 (4016)', short: '4016', rail: true, walk: 0, after: 0, walkM: 0, afterM: 0, live: true, fetched: Math.floor(now / 1000), cancelled: false, headsign: 'Nürnberg Hbf', startsHere: true, tickets: ['d'],
      from: stop('München Hbf', 48.1402, 11.5583, 2, '24'), to: stop('Ingolstadt Hbf', 48.7445, 11.4373, 49, '7'),
      stops: [mid('München Hbf', 2, '24', true), mid('Petershausen (Obb)', 24, '3'), mid('Pfaffenhofen (Ilm)', 33, '2'), mid('Rohrbach (Ilm)', 40, '2'), mid('Ingolstadt Hbf', 49, '7', false, true)],
      position: {index: 0, delay: 0, stop: 'München Hbf', started: false}, alerts: [], occupancy: {first: 1, second: 2},
      arrRisk: {median: 1, p90: 6, late6: .14}, depRisk: {median: 0, p90: 2, late6: .03}, cancelRisk: .01,
      week: {days: demoDays, similar: false, runs: 7, ran: 7, onTime: 6, typical: 2, worst: 11, cancelled: 0, busy: 1, short: 0},
      sources: {transitous: {from: {track: '24', schedTrack: '24'}, to: {track: '7', schedTrack: '7'}}, db: {on: false, from: null, to: null}, bahn: {on: true, from: {track: '24', schedTrack: '24', occupancy: {first: 1, second: 2}, messages: []}, to: {track: '7', schedTrack: '7', occupancy: {}, messages: []}}}},
    {tripId: 'demo-rb17', name: 'RB17 (84331)', short: '84331', rail: true, walk: 5, after: 0, walkM: 280, afterM: 0, live: true, fetched: Math.floor(now / 1000), cancelled: false, headsign: 'Regensburg Hbf', startsHere: false, tickets: ['d'],
      from: stop('Ingolstadt Hbf', 48.7445, 11.4373, 63, '5'), to: stop('Regensburg Hbf', 49.0117, 12.0997, 126, '5'),
      stops: [mid('Ingolstadt Hbf', 63, '5', true), mid('Vohburg', 77, '1'), mid('Münchsmünster', 83, '2'), mid('Neustadt (Donau)', 90, '1'), mid('Abensberg', 98, '2'), mid('Saal (Donau)', 108, '1'), mid('Regensburg-Prüfening', 120, '3'), mid('Regensburg Hbf', 126, '5', false, true)],
      position: {index: 0, delay: 0, stop: 'Ingolstadt Hbf', started: false}, alerts: [], occupancy: {first: 1, second: 1},
      connection: {p: .87, gap: 14, walk: 5},
      arrRisk: {median: 1, p90: 6, late6: .12}, depRisk: {median: 0, p90: 3, late6: .04}, cancelRisk: .02,
      week: {days: rbDays, similar: false, runs: 7, ran: 7, onTime: 6, typical: 1, worst: 7, cancelled: 0, busy: 0, short: 0},
      sources: {transitous: {from: {track: null, schedTrack: null}, to: {track: '5', schedTrack: '5'}}, db: {on: false, from: null, to: null}, bahn: {on: true, from: {track: '5', schedTrack: '5', occupancy: {first: 1, second: 1}, messages: []}, to: {track: '5', schedTrack: '5', occupancy: {}, messages: []}}}},
  ];
  const mkRoute = (m0, m1, levelsArr) => {
    const t0 = now / 1000 + m0 * 60, t1 = now / 1000 + m1 * 60, step = (t1 - t0) / levelsArr.length;
    return {network: mine.network, good: levelsArr.filter(x => x >= 2).length / levelsArr.length, abroad: 0, dead: [], weak: [],
      parts: levelsArr.map((level, idx) => ({from: t0 + idx * step, to: t0 + (idx + 1) * step, level, why: level === 0 ? 'tunnel' : '', points: [[11.55, 48.14], [11.43, 48.74]]}))};
  };
  S.cur = {
    demo: true, legs: legs.map(slim), id: null, stale: false, fromCache: false, failed: false,
    data: {legs, ok: .87, arrival: {median: 1, p90: 6}, now: now / 1000, _savedAt: now},
    extra: {
      platform: [
        {startsHere: true, track: '24', inbound: {name: 'RE1', from: 'Nürnberg Hbf', real: iso(-8), delay: 0, tight: false}},
        {startsHere: false, arrival: iso(59), wait: 4, comesFrom: 'Ingolstadt Nord'},
      ],
      boarding: [
        {station: 'Ingolstadt Hbf', track: '7', goal: 'change', part: 'front', off: 'front', saves: 110, end: 'front', turns: [], train: [.08, .92], exits: [{at: .22, kinds: ['stairs']}, {at: .52, kinds: ['lift']}, {at: .82, kinds: ['stairs']}], exit: .82, guess: false},
        {station: 'Regensburg Hbf', track: '5', goal: 'exit', part: 'middle', off: 'middle', saves: 75, end: 'middle', turns: [], train: [.14, .86], exits: [{at: .46, kinds: ['stairs']}, {at: .55, kinds: ['lift']}], exit: .50, guess: false},
      ],
      route: [mkRoute(2, 49, [3, 3, 2, 3, 1, 0, 3, 3, 2, 3]), mkRoute(63, 126, [3, 2, 3, 2, 1, 2, 3, 3, 2, 3])],
      also: [{trips: []}, {trips: []}],
    },
    liveLoaded: new Set(['platform', 'boarding', 'route', 'also']),
    open: new Set(), auto: new Set(), tile: '', first: true, warned: new Set(), layoutState: {},
  };
  closeMap(); $('#mapbox').hidden = true;
  document.title = 'Layout Preview · München Hbf to Regensburg Hbf';
  drawTrip();
}
/* Slower extras arrive one by one; each has its own place on the page */
function details() {
  const c = S.cur, body = {legs: c.legs};
  const get = (name, url) => api(url, body).then(d => {
    if (S.cur !== c) return;
    c.extra[name] = d.legs; c.liveLoaded.add(name);
    if (c.id) offSave(c.id, c.legs, {[name]: d.legs});
    drawTrip();
  }).catch(() => {
    if (S.cur === c && !c.extra[name]) { c.extra[name] = c.legs.map(() => null); drawTrip(); }
  });
  Promise.allSettled([get('platform', '/api/platform'), get('boarding', '/api/boarding'), network(c)]).then(() => { if (S.cur === c) timings(c); });
}
/* The next direct trains between the same two stops */
async function timings(c = S.cur) {
  c.alsoAt = Date.now();
  try {
    const d = await api('/api/also', {legs: c.legs, ticket: mine.ticket});
    if (S.cur === c) { c.extra.also = d.legs; c.liveLoaded.add('also'); if (c.id) offSave(c.id, c.legs, {also: d.legs}); drawTrip(); drawAlso(); }
  } catch {}
}
const nexts = i => (S.cur.extra.also?.[i]?.trips ?? []).filter(t => when(t.legs[0].from) > Date.now() && ms(t.legs[0].from.sched) >= ms(S.cur.data.legs[i].from.sched));
/* Coverage for your own network, or how many networks work when none is picked */
async function network(c = S.cur) {
  const want = mine.network, had = c.extra.route, on = document.activeElement?.name, back = () => on?.startsWith('network') && $(`[name="${on}"]:checked`)?.focus({preventScroll: true}); c.asking = true;
  if (had) { drawTrip(); drawSignal(); back(); }
  let legs, failed; try { legs = (await api('/api/route', {legs: c.legs, network: want})).legs; } catch (e) { failed = e; }
  if (S.cur !== c || mine.network !== want) return;
  c.asking = false;
  if (failed) {
    const fallback = c.extra.route || had;
    c.extra.route = fallback ?? c.legs.map(() => null);
    if (fallback) {
      if (had) toast(failed.message);
      const cachedNet = fallback.find(Boolean)?.network ?? null;
      if (had && cachedNet !== want) { mine.network = cachedNet; store.set('network', mine.network); }
      drawSignal();
    }
    return drawTrip();
  }
  c.extra.route = legs; c.liveLoaded.add('route');
  if (c.id) offSave(c.id, c.legs, {route: legs, routeNetwork: want});
  drawTrip(); drawSignal(); if (had) back();
  if (want && legs.some(r => r && !r.network)) toast(`The ${NETS[want]} map is not available right now, so you see all networks`);
  if (had && hasMap()) recolour(legs); else if (!had && wide.matches) showMap();
}
async function refresh() {
  clearTimeout(S.timer); const c = S.cur; if (!c) return;
  $('#now')?.classList.add('spin');
  try {
    const d = await api('/api/live', {legs: c.legs}); if (S.cur !== c) return;
    const old = c.data; d.legs.forEach((l, i) => { c.legs[i].tripId = l.tripId; l.known = old?.legs[i]?.known; l.stopCount = Math.max(0, l.stops.length - 2); });
    const moved = old && !c.stale && d.legs.some((l, i) => l.from.track !== old.legs[i].from.track || l.to.track !== old.legs[i].to.track);
    if (old && !c.first) warn(old, d);
    Object.assign(c, {data: {...d, _savedAt: Date.now()}, stale: false, fromCache: false, failed: false});
    if (c.id) { const t = trips.find(x => x.id === c.id); if (t) { const changed = JSON.stringify(t.legs) !== JSON.stringify(c.legs); t.legs = c.legs; if (changed) { t.updatedAt = Date.now(); markDirty(); } else store.set('trips', trips); } saveSnap(c.id, c.data); }
    if (moved) for (const [n, u] of [['platform', '/api/platform'], ['boarding', '/api/boarding']]) api(u, {legs: c.legs}).then(x => { if (S.cur === c) { c.extra[n] = x.legs; if (c.id) offSave(c.id, c.legs, {[n]: x.legs}); drawTrip(); } }).catch(() => {});
    else if (!c.first) api('/api/platform', {legs: c.legs}).then(x => { if (S.cur === c) { c.extra.platform = x.legs; if (c.id) offSave(c.id, c.legs, {platform: x.legs}); drawTrip(); } }).catch(() => {});
  } catch (e) {
    if (S.cur !== c) return; c.failed = true;
    if (!c.data) { $('.busy')?.remove(); $('#main').innerHTML = `<p class="note" role="alert">${esc(e.message)} <button class="link" data-act="refresh">Try again</button></p>`; }
  }
  if (S.cur !== c) return;
  if (c.data) drawTrip(); follow();
  if (Date.now() - c.alsoAt > 3e5) timings(c);
  if (c.data && c.extra.route && sigTimes() !== c.sigTimes) { const on = document.activeElement?.closest?.('#signal') && document.activeElement.name; drawSignal(); if (on) $(`#signal [name="${on}"]:checked`)?.focus({preventScroll: true}); }
  S.timer = setTimeout(refresh, c.failed ? 20000 : EVERY);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) { if (S.cur) refresh(); if (sync.key) pullSync(); } });
/* Between two updates the page keeps going by itself, from the latest known times */
const follow = () => moveTrain((S.cur.data?.legs ?? []).map((l, i) => l.cancelled ? null : trainSpot(l, S.cur.extra.route?.[i])).find(Boolean));
const stage = d => d.legs.map(l => [l.from, l.to].filter(s => ms(s.real || s.sched) <= Date.now()).length).join();
const along = l => { const a = ms(l.from.real || l.from.sched), b = ms(l.to.real || l.to.sched); return Math.max(0, Math.min(1, (Date.now() - a) / Math.max(1, b - a))); };
/* The train on the line beside the text. With the list of stops open, every stop gets a mark and the train is between the right two */
function place(e, l) {
  const wire = $('.wire', e); if (!wire || !l) return;
  const rows = $$('.fold.open .mids li', e), w = between(l), top = wire.parentElement.getBoundingClientRect().top + wire.offsetTop, tall = Math.max(1, wire.offsetHeight);
  if (wire.children.length !== rows.length) wire.replaceChildren(...rows.map(() => document.createElement('b')));
  const ys = [0, ...rows.map(r => { const c = $('.when', r).getBoundingClientRect(); return (c.top + c.height / 2 - top) / tall; }), 1];
  rows.forEach((r, k) => { wire.children[k].style.top = `${ys[k + 1] * 100}%`; wire.children[k].className = r.className; });
  e.style.setProperty('--at', rows.length && w ? ys[w.a] + (ys[w.b] - ys[w.a]) * w.part : along(l));
}
/* The same on the signal charts: a mark where the train is now */
const timed = i => retime(S.cur.extra.route?.[i], S.cur.data?.legs[i]);
function mark() {
  if (!S.cur?.data || !S.cur.extra.route) return;
  $$('.sig').forEach(e => {
    const i = +e.dataset.sig, r = timed(i), w = r && !S.cur.data.legs[i].cancelled ? signalNow(r) : null, say = $('.signow', e);
    e.classList.toggle('live', !!w); if (w) e.style.setProperty('--now', w.x);
    if (say.dataset.now !== (w?.text ?? '')) say.innerHTML = say.dataset.now = w?.text ?? '';
  });
}
const placeAll = () => { if (S.cur?.data) $$('#main .leg').forEach((e, i) => { const idx = e.dataset.legIdx != null ? +e.dataset.legIdx : i; place(e, S.cur.data.legs[idx]); }); };
const sizes = new ResizeObserver(placeAll);  // opening and closing the folds moves the stops
/* The stop it is at or heading for, estimated for this very moment */
function enRoute(l) {
  const w = l.live && !l.cancelled ? whereabouts(l) : null; if (!w) return '';
  if (w.at) return `Now at <b>${esc(w.at.name)}</b>, leaves ${fmt(w.dep)}`;
  const m = left(w.arr); return `<b>${esc(w.next.name)}</b> ${m ? `in ${span(m)}` : 'any moment now'}`;
}
setInterval(() => {
  if (document.hidden) return;
  const clk = $('#berlin-clock');
  if (clk) clk.textContent = berlinClockText();
  tickActiveTravel();
  const c = S.cur; if (!c?.data) return;
  if (stage(c.data) !== c.stage) drawTrip(); else {
    headline();
    $$('#main .leg').forEach((e, i) => {
      const l = c.data.legs[i], go = $('.go', e), text = enRoute(l);
      if (go && go.dataset.now !== text) { go.dataset.now = text; go.innerHTML = text; }
      $$('.mids li', e).forEach((x, k) => { const s = l.stops[k + 1]; x.classList.toggle('done', !!l.live && ms(s.dep.real || s.arr.real) <= Date.now()); });
    });
    placeAll();
  }
  follow(); mark(); drawFood(); drawAlso();
}, 1000);

/* What matters right now, in one line */
function phase(d) {
  const now = Date.now(), L = d.legs, at = s => ms(s.real || s.sched), on = s => s.track ? `Platform ${s.track}` : s.usual ? `${s.usual.plan ? 'Platform' : 'Usually platform'} ${s.usual.track}` : 'Platform not known yet';
  const off = L.find(l => l.cancelled); if (off && now < at(L.at(-1).to)) return {big: `${short(off.name)} is cancelled`, sub: 'Pick another train at the change below'};
  if (now < at(L[0].from)) { const m = left(at(L[0].from)); return m > 720 ? {big: `${day(L[0].from.sched)}, ${fmt(L[0].from.sched)}`, sub: `${short(L[0].name)} from ${L[0].from.name}`} : {big: `Leaves in ${span(m)}`, sub: `${short(L[0].name)}. ${on(L[0].from)}${L[0].walk ? `. Start walking by ${fmt(at(L[0].from) / 1000 - L[0].walk * 60)}` : ''}`}; }
  for (let i = 0; i < L.length; i++) {
    if (now < at(L[i].to)) return {big: `${span(left(at(L[i].to)))} to ${L[i].to.name}`, sub: `On ${short(L[i].name)}${L[i].to.track ? `, arriving on platform ${L[i].to.track}` : ''}`};
    if (L[i + 1] && now < at(L[i + 1].from)) return {big: `Change to ${short(L[i + 1].name)}`, sub: `${on(L[i + 1].from)}, leaves in ${span(left(at(L[i + 1].from)))}`};
  }
  return {big: S.cur.failed ? 'You should have arrived' : 'You have arrived', sub: L.at(-1).to.name};
}
function headline() {
  const c = S.cur, d = c.data, p = phase(d), h = $('#phase'); if (!h) return;
  h.textContent = p.big; if (c.phase !== p.big) { const seen = c.phase; c.phase = p.big; if (seen && !still.matches) h.animate([{opacity: 0, translate: '0 .4em'}, {opacity: 1, translate: '0 0'}], {duration: 320, easing: 'cubic-bezier(.2,.8,.2,1)'}); }
  const p2 = $('#phase2'); if (p2) p2.textContent = p.sub;
  const box = $('#bigstrip'); if (!box) return;
  const bar = strip(d, Date.now()), at = bar.match(/class="now" style="left:([\d.]+)%/)?.[1], rest = bar.replace(/<i class="now".*?<\/i>/, ''), pin = $('.now', box);
  if (pin && at && c.bar === rest) pin.style.left = `${at}%`; else { box.innerHTML = bar; c.bar = rest; }
}
/* Everything about a train that is not a time or a station sits in small tiles below the timeline. A tap opens the details */
const wait = (name, label) => ({name, label, value: 'Checking…', dim: true});
const notice = (key, text) => `<button class="notice" data-fold="${key}" aria-expanded="${S.cur.open.has(key)}">${icon('warn')}<span>${text}</span></button>`;

function getOn(l, p) {
  if (!p) return S.cur.extra.platform ? null : wait('platform', 'Train at platform');
  const tile = (value, body, alert) => ({name: 'platform', label: 'Train at platform', value, body: `<p>${body}</p>`, alert});
  if (!p.startsHere) return !p.arrival ? null : p.wait > 1 ? tile(`From ${fmt(p.arrival)}`, `At the platform ${p.wait} min before it leaves. Comes from ${esc(p.comesFrom)}.`) : tile(`At ${fmt(p.arrival)}, be ready`, `Arrives ${fmt(p.arrival)} and leaves within ${p.wait === 1 ? 'a minute' : 'moments'}. Comes from ${esc(p.comesFrom)}.`);
  const n = p.inbound;
  if (!n) return tile('Starts here', p.track ? 'No incoming train found, so we can’t say when the doors open.' : 'We look for its incoming train once the platform is known.');
  return tile(`From about ${fmt(n.real)}`, `Your train starts here. ${esc(short(n.name || 'A train'))}${n.from ? ` from ${esc(n.from)}` : ''} ends at this platform then${n.delay > 0 ? `, now ${n.delay} min late` : ''}, and probably becomes yours.${n.tight ? ' That is tight, so yours may leave late.' : ''}`, n.tight);
}
const usualNote = b => b.guess ? '<p class="fine">Based on the platforms these trains usually have.</p>' : '';
function seat(l, b, run) {
  if (!b) return S.cur.extra.boarding ? null : wait('seat', run ? 'Get off' : 'Board');
  const tile = (label, value, body) => ({name: 'seat', label, value, body});
  if (b.waiting) return tile('Board', 'Not known yet', `<p>We can say where to board once ${esc(b.station)} has a platform.</p>`);
  if (b.same) return tile(run ? 'Get off' : 'Board', 'Anywhere', `<p>Your next train ${b.guess ? 'usually ' : ''}leaves from the same platform, track ${esc(b.next)}.</p>`);
  if (!b.part) return b.exits.length ? tile('Way out', 'Stairs and lifts', `<p>Stairs and lifts at ${esc(b.station)}</p>${platform(b)}`) : null;
  const at = p => p === 'middle' ? 'in the middle' : `at the ${p}`, cap = t => t[0].toUpperCase() + t.slice(1), why = b.goal === 'change' ? 'for the shortest change' : 'to get out fast';
  if (run) return tile('Get off', cap(at(b.off)), `<p>Get off ${at(b.off)} ${why} at ${esc(b.station)}.</p>${platform(b)}<p class="fine">Front means the way the train is moving when it arrives. Trains don’t always stop at the same spot, so take it as a guide.</p>${usualNote(b)}`);
  const turn = b.turns.length ? ` The train changes direction in ${b.turns.map(esc).join(' and ')}, so the ${b.part} becomes the ${b.off} on arrival.` : '';
  return tile('Board', cap(at(b.part)), `<p>Board ${at(b.part)} ${why} at ${esc(b.station)}.</p>${platform(b)}<p class="fine">${b.end ? `Wait at the ${b.end} end of the train.` : ''}${turn} Saves up to about ${b.saves} m of walking. Trains don’t always stop at the same spot, so take it as a guide.</p>${usualNote(b)}`);
}
/* The last seven days, and what they mean for today */
function past(l, w, d) {
  const n = w ? w.ran + w.cancelled : 0, some = d.legs.length > 1, notes = [some ? `${pct(l.arrRisk.late6)}% chance to arrive 6 min late or more. In 9 of 10 cases it is at most ${l.arrRisk.p90} min late.` : '', l.cancelRisk != null ? `About ${pct(l.cancelRisk)}% chance that it is cancelled or skips your stop.` : '', l.known === false ? 'There is little history for this train, so its delay is a rough guess.' : ''].filter(Boolean).join(' ');
  return {name: 'cal', label: 'Last 7 days', value: n ? `${w.onTime} of ${n} on time` : w ? 'No times known' : 'No record', extra: n ? miniweek(w) : '',
    body: `${w ? `<p>${weekText(w)}${w.typical != null ? `, usually ${w.typical > 0 ? `${w.typical} min late` : 'punctual'}` : ''}.</p>${week(w, l.to.name)}` : '<p>No record for this train in the last week.</p>'}${notes ? `<p class="fine">${notes}</p>` : ''}`};
}
function coverage(r, i) {
  if (!r) return S.cur.extra.route ? null : wait('signal', 'Mobile signal');
  const label = `${r.network ? esc(NETS[r.network]) : 'Mobile'} signal`;
  if (r.abroad > .5) return {name: 'signal', label, value: 'No data abroad', body: `<p>${signalText(r)}.</p>`};
  return {name: 'signal', label, value: S.cur.asking ? 'Checking…' : r.good > .985 ? 'Good all the way' : `Good for ${Math.round(r.good * 100)}%`,
    body: `${networkPick(i)}<div class="${S.cur.asking ? 'asking' : ''}"><p>${signalText(r)}.</p>${signal(timed(i), i)}${legend(r)}</div>`};
}
/* Only long-distance trains have seats to reserve */
const reserve = l => /^(ICE?|ECE?|RJX?|TGV|NJ|FLX|EN)(\b|\d)/.test(l.name) ? ' Reserve a seat if you can.' : '';
const OCC = ['no info', 'low', 'medium', 'high', 'very high'];
function occText(o) {
  const lv = Math.max(o?.first || 0, o?.second || 0);
  if (!lv) return '';
  const main = o.second ? `${OCC[o.second]} crowding in 2nd class` : `${OCC[o.first]} crowding in 1st class`;
  return o.first && o.second && o.first !== o.second ? `${main} (1st class: ${OCC[o.first]})` : main;
}
const srcEnd = d => !d ? 'not found' : [d.track ? `platform ${esc(d.track)}` : 'platform not known', d.schedTrack && d.track && d.schedTrack !== d.track ? `(planned ${esc(d.schedTrack)})` : ''].filter(Boolean).join(' ');
function srcLine(label, src, bahn = false) {
  if (!src) return '';
  if (src.on === false) return `<p><b>${label}</b> <span class="fine">not enabled</span></p>`;
  if (!src.from && !src.to) return `<p><b>${label}</b> <span class="fine">no matching train found</span></p>`;
  const extra = [];
  if (bahn) {
    for (const k of ['from', 'to']) {
      const o = src[k]?.occupancy && occText(src[k].occupancy);
      if (o) extra.push(`${k === 'from' ? 'boarding' : 'getting off'}: ${o}`);
    }
    const msgs = [...(src.from?.messages || []), ...(src.to?.messages || [])].filter((x, i, a) => a.indexOf(x) === i);
    if (msgs.length) extra.push(`notices: ${msgs.slice(0, 2).join('; ')}`);
  } else if (src.from?.busy || src.from?.short || src.to?.busy || src.to?.short) extra.push('very busy / coaches missing');
  return `<p><b>${label}</b> <span>board ${srcEnd(src.from)} · get off ${srcEnd(src.to)}</span>${extra.length ? `<br><span class="fine">${esc(extra.join(' · '))}</span>` : ''}</p>`;
}
function sourceFold(l, i) {
  const s = l.sources; if (!s) return '';
  return {name: 'list', label: 'Sources', value: 'Compare', body: `<div class="src">${srcLine('Transitous', s.transitous)}${srcLine('DB Timetables', s.db)}${srcLine('bahn.de', s.bahn, true)}</div>`};
}
function crowd(w, l) {
  const o = occText(l.occupancy), lvl = Math.max(l.occupancy?.first || 0, l.occupancy?.second || 0);
  const tile = (value, body, alert) => ({name: 'people', label: 'Crowding', value, body: `<p>${body}</p>`, alert});
  if (l.busyNow || l.shortNow) return tile(l.busyNow ? 'Very full today' : 'Coaches missing', `${l.busyNow ? 'DB expects this train to be very full today.' : 'Coaches are missing today, so it may be fuller than usual.'}${l.busyNow && l.shortNow ? ' Coaches are missing too.' : ''}${reserve(l)}${o ? ` bahn.de expects ${esc(o)}.` : ''}`, true);
  if (o) return tile(`${OCC[lvl][0].toUpperCase()}${OCC[lvl].slice(1)} today`, `bahn.de expects ${esc(o)}.${lvl >= 3 ? reserve(l) : ''}`, lvl >= 3);
  if (!w) return null;
  const s = w.short ? `Coaches were missing on ${w.short} of the last ${w.runs} runs.` : '';
  if (w.busy) return tile(`Very busy ${w.busy} of ${w.runs} days`, `Reported very busy on ${w.busy} of the last ${w.runs} runs. ${s}${reserve(l)}`, true);
  return s ? tile('May be fuller', s) : tile('None reported', 'No crowding was reported for this train in the last week.');
}
/* Only said when it matters: the ticket you picked does not cover this train, or covers an IC or ICE */
function fits(l) {
  if (mine.ticket === 'any' || !l.tickets || !l.rail) return '';
  if (!l.tickets.includes(mine.ticket)) return `<p class="notice">${icon('warn')}<span><b>Not covered by your ${TICKETS[mine.ticket]}.</b> You need another ticket.</span></p>`;
  return mine.ticket === 'd' && /^(ICE?)\b|^IC\d/.test(l.name) ? `<p class="notice good">${icon('star')}<span><b>Deutschland-Ticket valid here,</b> 2nd class only</span></p>` : '';
}
const legend = r => `<ul class="legend">${[3, 2, 1, 0].map(l => `<li><i class="s${l}"></i>${levels(r.network)[l]}</li>`).join('')}</ul>`;
/* A station name you can tap to find something to eat, as long as it still helps on this trip */
const last = l => Math.max(1, (l.stops?.length ?? 0) - 1), when = s => ms(s.real || s.sched);
function eat(l, i, k) {
  const s = k === 0 ? l.from : k === last(l) ? l.to : l.stops[k], next = S.cur.data.legs[i + 1], until = k === 0 ? when(l.from) : k < last(l) ? when(s.dep) : next ? when(next.from) : 1 / 0;
  return l.cancelled || s.cancelled || until <= Date.now() ? esc(s.name) : `<button class="eat" data-food="${i}:${k}" aria-label="${esc(s.name)}, find food nearby">${esc(s.name)}${icon('food')}</button>`;
}
const riding = l => ms(l.from.real) <= Date.now() && ms(l.to.real) > Date.now();
/* The line shows stations and nothing else: which train, where it is now, and the stops */
function leg(l, i, d, slotHtml = '') {
  const run = riding(l), gone = ms(l.to.real) <= Date.now(), c = S.cur, mids = (l.stops || []).slice(1, -1), key = 'stops' + i, p = l.position;
  if (run && !c.auto.has(i)) { c.auto.add(i); if (mids.length <= 8) c.open.add(key); }  // on board, the next stops matter most
  const open = c.open.has(key), going = run ? enRoute(l) : '', late = p?.delay > 0 ? `<b class="${lateTone(p.delay)}t">${p.delay} min late</b>` : '<b class="goodt">On time</b>';
  const where = l.cancelled ? '<b class="badt">Cancelled</b>' : c.stale && !c.failed ? 'Getting live data…' : l.missing ? 'No live data right now' : !l.live ? 'No live data yet, using past trips'
    : p?.started ? run || gone ? late : `${late}, last seen at ${esc(p.stop)}` : p?.delay > 0 ? `${late} before it starts` : 'Not left its first station yet';
  return `<li class="leg ${l.cancelled ? 'dead' : ''} ${gone ? 'gone' : ''}" data-leg-idx="${i}" style="--n:${i};--at:${along(l)}">
    <div class="stop">${clock(l.from)}<h3>${eat(l, i, 0)}</h3>${track(l.from)}</div>
    <div class="ride"><i class="wire ${run ? 'going' : ''}" aria-hidden="true"></i><div class="body">
      <div class="top"><p class="name"><b>${esc(short(l.name))}</b>${l.headsign ? `<span>to ${esc(l.headsign)}</span>` : ''}</p>${mids.length ? `<button class="toggle" data-fold="${key}" aria-expanded="${open}" aria-controls="${key}">${mids.length} stop${mids.length > 1 ? 's' : ''}${icon('down')}</button>` : ''}</div>
      <p class="where">${where}${going ? ` <span class="go">${going}</span>` : ''}</p>
      ${gone || !nexts(i).length ? '' : `<button class="also" data-also="${i}">${icon('clock')}<span>Also at ${nexts(i).filter(t => !t.legs[0].cancelled).slice(0, 3).map(t => `<b>${fmt(t.legs[0].from.sched)}</b>`).join(', ')}</span>${icon('down')}</button>`}
      ${(l.alerts || []).map((a, k) => notice(`alert${i}-${k}`, esc(a))).join('')}${gone ? '' : fits(l)}
      ${slotHtml}
      ${mids.length ? `<div class="fold ${open ? 'open' : ''}" id="${key}"><div ${open ? '' : 'inert'}><ol class="mids">${mids.map((s, m) => `<li class="${s.passed ? 'done' : ''}"><div class="when">${[['arr', s.arr], ['dep', s.dep]].map(([k, t]) => t.sched || t.real ? `<p><small>${k}</small>${clock({...t, cancelled: s.cancelled})}</p>` : '').join('')}</div><div class="where-at"><span>${eat(l, i, m + 1)}</span>${track(s.dep) || (l.rail ? '<small>Platform not known</small>' : '')}</div></li>`).join('')}</ol></div></div>` : ''}
    </div></div>
    <div class="stop end">${clock(l.to)}<h3>${eat(l, i, last(l))}</h3>${track(l.to)}</div></li>`;
}
function legTiles(d, i) {
  const c = S.cur, x = c.extra, l = d.legs[i];
  if (!l || l.cancelled || ms(l.to.real || l.to.sched) <= Date.now()) return [];
  const run = riding(l);
  return [run ? null : getOn(l, x.platform?.[i]), l.rail ? seat(l, x.boarding?.[i], run) : null, l.rail ? past(l, l.week, d) : null, l.rail ? crowd(l.week, l) : null, coverage(x.route?.[i], i), l.rail && l.sources ? sourceFold(l, i) : null]
    .filter(Boolean)
    .map(t => {
      const key = t.name + i;
      return {...t, key, legIndex: i, open: c.tile === key, body: t.body ? `<div data-leg="${i}">${t.body}</div>` : ''};
    });
}
function extras(d) {
  const sets = d.legs.map((l, i) => {
    const list = legTiles(d, i); if (!list.length) return '';
    const tiles = list.map((t, k) => {
      const cls = `tile ${t.alert ? 'alert' : ''} ${t.dim ? 'dim' : ''} ${k === list.length - 1 && k % 2 === 0 ? 'full' : ''}`, face = `${icon(t.name)}<span><small>${t.label}</small><b>${t.value}</b></span>${t.extra ?? ''}`;
      return t.body ? `<button class="${cls}" data-tile="${t.key}" aria-expanded="${t.open}" aria-controls="tile-${t.key}">${face}</button><div class="panel" id="tile-${t.key}" ${t.open ? '' : 'hidden'}>${t.body}</div>` : `<div class="${cls}">${face}</div>`;
    }).join('');
    return `<div class="set" data-leg="${i}">${d.legs.length > 1 ? `<h3>${esc(short(l.name))} <span>from ${esc(l.from.name)}</span></h3>` : ''}<div class="tiles">${tiles}</div>${l.rail ? '' : '<p class="fine">For buses, trams and the U-Bahn we have no delay history, so the odds assume they run on time.</p>'}</div>`;
  }).join('');
  return sets && `<section class="extras"><h2>Good to know</h2>${sets}</section>`;
}
const hike = (big, small) => `<li class="hike">${icon('walk')}<p><b>${esc(big)}</b><span>${esc(small)}</span></p></li>`;
function change(l, i, d) {
  const c = l.connection, p = d.legs[i - 1], now = Date.now(), done = ms(l.from.real) < now, live = mins(l.from.real || l.from.sched, p.to.real || p.to.sched), b = S.cur.extra.boarding?.[i - 1];
  const say = c.p === 0 ? 'This change does not work any more' : `${live} min to change${live !== c.gap ? ` (planned ${c.gap})` : ''}${b?.same ? ', same platform' : ''}`, moved = l.from.name !== p.to.name;
  const onFoot = b?.same ? '' : `<p class="foot">${icon('walk')}<b>Walk ${foot(c.walk, l.walkM)}</b>${moved ? ` from ${esc(p.to.name)}` : ''}</p>`;
  return `<li class="change ${tone(c.p)}" style="--n:${i}">${ring(c.p)}<div><h3>${done ? 'Changed at' : 'Change at'} ${esc(l.from.name)}</h3><p>${say}</p>${onFoot}</div>
    ${done ? '' : `<div class="pair">${ms(p.from.real || p.from.sched) > now ? `<button class="btn" data-swap="earlier" data-at="${i}">${icon('earlier')}Arrive earlier</button>` : ''}<button class="btn" data-swap="later" data-at="${i}">Leave later${icon('later')}</button><button class="btn" data-food="${i}:0">${icon('food')}Food</button></div>`}</li>`;
}
function drawTrip() {
  const c = S.cur, d = c.data; if (!d) return;
  const o = odds(d), a = d.legs[0].from, b = d.legs.at(-1).to, held = document.activeElement?.dataset, focus = held?.fold ? `[data-fold="${held.fold}"]` : held?.tile ? `[data-tile="${held.tile}"]` : '', eta = t => ms(b.sched) + Math.max(t, 0) * 6e4, over = ms(b.real || b.sched) < Date.now(), n = d.legs.length;
  // Once there is a live delay, the whole page uses that one arrival time. The odds then say how much later it could get.
  const end = arrival(d), live = !over && end.live, latest = eta(end.worst);
  c.stage = stage(d);
  const first = c.first, prev = first ? {} : Object.fromEntries($$('#main [data-v]').map((e, i) => [i, e.dataset.v]));
  const backHref = S.query ? '#/results' : c.id ? '#/trips' : '#/';
  const etaLabel = over ? 'Arrival' : live ? 'Expected arrival' : 'Likely arrival';
  const etaTime = fmt(over || live ? b.real || b.sched : eta(d.arrival.median));
  const worstTime = over ? '' : fmt(latest);
  const tripSpan = span(mins(b.real || b.sched, a.real || a.sched));
  const defaultHead = `<div class="trip-head ${first ? 'fresh' : ''}"><div class="mini-head"><a class="icon" href="${backHref}" aria-label="Back">${icon('back')}</a><p>${esc(a.name)} ${icon('later')} ${esc(b.name)}<br><span>${day(a.sched)}, planned ${fmt(a.sched)} – ${fmt(b.sched)}</span></p></div>
    <div class="lead"><div><h1 id="phase"></h1><p id="phase2"></p></div><div class="oddsbox">${verdict(o, 'big')}<span>${esc(o.say)}<small>${esc(o.what)}</small></span></div></div>
    <div id="bigstrip"></div>
    <dl><div><dt>${etaLabel}</dt><dd>${etaTime}</dd></div>${over ? '' : `<div><dt>9 in 10 chance by</dt><dd>${worstTime}</dd></div>`}<div><dt>Trip time</dt><dd>${tripSpan}</dd></div></dl></div>`;
  const dataAt = d._savedAt || (d.now ? Math.min(...d.legs.map(l => l.fetched ?? d.now)) * 1000 : 0);
  const atText = dataAt ? fmt(dataAt) : '';
  const offline = c.failed || !navigator.onLine;
  const dataBar = offline
    ? `<div class="data-bar offline" role="status"><div class="db-main"><i class="db-dot"></i><div class="db-txt"><b>Offline · Stored data${atText ? ` from ${atText}` : ''}</b><small>Stops, boarding, signal & backup trains are loaded from this device. Retrying automatically.</small></div></div><button type="button" class="btn" data-act="refresh">Retry</button></div>`
    : c.stale
    ? `<div class="data-bar cached" role="status"><div class="db-main"><i class="db-dot"></i><div class="db-txt"><b>Showing stored data${atText ? ` from ${atText}` : ''} · Checking live…</b><small>Updating times and platforms from the server.</small></div></div></div>`
    : `<div class="data-bar" role="status"><div class="db-main"><i class="db-dot"></i><div class="db-txt"><b>Live from internet${atText ? ` · ${atText}` : ''}</b></div></div>${c.id ? '<span class="db-tag">Saved offline · clears 24h after trip</span>' : ''}</div>`;
  const toolsHtml = `<div class="tools"><button class="btn ${c.id ? 'on' : 'main'}" data-act="follow">${icon('star')}<span>${c.id ? 'Following' : 'Follow this trip'}</span></button>
      <button class="btn" data-act="share">${icon('share')}Share</button><button class="btn" data-act="calendar">${icon('cal')}Calendar</button>
      ${'Notification' in window && Notification.permission === 'default' ? `<button class="btn" data-act="alerts">${icon('bell')}Alerts</button>` : ''}</div>`;
  const walkStartHtml = d.legs[0].walk ? hike(`Walk ${foot(d.legs[0].walk, d.legs[0].walkM)} to ${a.name}`, `Start by ${fmt(ms(a.real || a.sched) / 1000 - d.legs[0].walk * 60)}`) : '';
  const walkEndHtml = d.legs.at(-1).after ? hike(`Walk ${foot(d.legs.at(-1).after, d.legs.at(-1).afterM)} from ${b.name}`, `There by about ${fmt(ms(b.real || b.sched) / 1000 + d.legs.at(-1).after * 60)}`) : '';
  const wholeTripHtml = ms(a.real || a.sched) < Date.now() ? '' : `<div class="whole"><h2>Whole trip</h2><div class="pair"><button class="btn" data-swap="earlier" data-at="${n}">${icon('earlier')}Travel earlier</button><button class="btn" data-swap="later" data-at="0">Travel later${icon('later')}</button></div></div>`;
  const stampHtml = `<p class="stamp"><button class="icon" id="now" data-act="refresh" aria-label="Refresh">${icon('refresh')}</button><span>${d.now ? `${c.failed ? '<b class="badt">No connection.</b> Estimated from the live data of' : 'Live data from'} ${new Date(Math.min(...d.legs.map(l => l.fetched ?? d.now)) * 1000).toLocaleTimeString('de-DE')}. ${c.failed ? 'Trying again every 20 seconds.' : 'Updates every minute, estimated in between.'}` : c.failed ? '<b class="badt">Update failed.</b> Trying again every 20 seconds.' : 'Getting live data…'}</span></p>`;
  const extrasHtml = extras(d);
  const chosen = tripLayout;
  let mainBody, headBody = defaultHead;
  if (chosen) {
    document.body.dataset.tripSkin = chosen.id;
    const ctx = {
      d, c,
      hero: {phase: phase(d), odds: o, from: a, to: b, dayLabel: day(a.sched), plannedRange: `${fmt(a.sched)} – ${fmt(b.sched)}`, etaTime, etaLabel, worstTime, tripSpan, stripHtml: strip(d, Date.now()), backHref, over, live},
      legs: d.legs.map((l, i) => ({
        i, leg: l, shortName: short(l.name), running: riding(l), gone: ms(l.to.real || l.to.sched) <= Date.now(),
        tiles: legTiles(d, i),
        legHtml: leg(l, i, d),
        legWithSlot: slotHtml => leg(l, i, d, slotHtml),
        changeHtml: l.connection ? change(l, i, d) : '',
      })),
      parts: {toolsHtml, dataBarHtml: dataBar, walkStartHtml, walkEndHtml, wholeTripHtml, stampHtml, extrasHtml},
      helpers: {esc, icon, fmt, span, short, clock, track, ring, verdict, tone, lateTone, pct, plat, foot},
    };
    try {
      const out = chosen.render(ctx);
      if (typeof out === 'string') mainBody = out;
      else if (out && typeof out === 'object') {
        mainBody = out.mainHtml ?? '';
        headBody = out.hidePoster ? '' : (out.headHtml ?? defaultHead);
      }
    }
    catch (err) { console.error('Layout render failed:', chosen.id, err); delete document.body.dataset.tripSkin; mainBody = `${toolsHtml}${dataBar}<ol class="line-up">${walkStartHtml}${d.legs.map((l, i) => (l.connection ? change(l, i, d) : '') + leg(l, i, d)).join('')}${walkEndHtml}</ol>${extrasHtml}${wholeTripHtml}${stampHtml}`; }
  } else {
    delete document.body.dataset.tripSkin;
    mainBody = `${toolsHtml}${dataBar}<ol class="line-up ${first ? 'fresh' : ''}">${walkStartHtml}${d.legs.map((l, i) => (l.connection ? change(l, i, d) : '') + leg(l, i, d)).join('')}${walkEndHtml}</ol>${extrasHtml}${wholeTripHtml}${stampHtml}`;
  }
  $('#head').innerHTML = headBody;
  headline();
  $('#main').innerHTML = mainBody;
  if (!first && !still.matches) $$('#main [data-v]').forEach((e, i) => { if (prev[i] && prev[i] !== e.dataset.v) e.animate([{translate: '0 -60%', opacity: 0}, {translate: '0 0', opacity: 1}], {duration: 420, easing: 'cubic-bezier(.2,.9,.2,1)'}); });
  if (focus) $(focus)?.focus({preventScroll: true});
  mark();
  sizes.disconnect(); $$('#main .ride').forEach(r => sizes.observe(r)); placeAll();
  c.first = false;
}

/* map and signal over the whole trip */
const sigTimes = () => JSON.stringify(S.cur.extra.route.map((r, i) => r && timed(i).parts.map(p => p.to)));
function drawSignal() {
  const r = (S.cur.extra.route ?? []).filter(Boolean); if (!r.length) { $('#mapbox').hidden = true; return; }
  $('#signal').innerHTML = `<h2>Mobile signal on the way</h2>${networkPick('all')}<div class="${S.cur.asking ? 'asking' : ''}">${legend(r[0])}
    ${S.cur.extra.route.map((x, i) => x && x.abroad <= .5 ? `<h3>${esc(short(S.cur.legs[i].name))}<span>${signalText(x)}</span></h3>${signal(timed(i), i)}` : '').join('')}</div>`;
  S.cur.sigTimes = sigTimes(); mark();
}
async function showMap() {
  const c = S.cur; if (!c?.extra.route) return;
  try { $('#map').classList.remove('on'); $('#map').innerHTML = '<p class="note" role="status">Loading the map…</p>'; await drawMap($('#map'), c.extra.route, c.legs); follow(); } catch (e) { $('#map').classList.remove('on'); $('#map').innerHTML = `<p class="note">${esc(e.message)}</p><button class="btn" id="showmap">Try again</button>`; }
}
function scrub(box, x) {
  const c = S.cur, i = +box.closest('[data-sig]').dataset.sig, r = timed(i), a = r.parts[0].from, b = r.parts.at(-1).to, t = a + Math.max(0, Math.min(1, x)) * (b - a), p = r.parts.find(p => t >= p.from && t <= p.to) ?? r.parts[0];
  const text = `${fmt(t)}: ${p.level < 0 ? 'no data' : levels(r.network)[p.level]}${WHY[p.why] ? ` (${WHY[p.why]})` : ''}`, u = $('u', box);
  u.hidden = false; u.style.left = (t - a) / Math.max(1, b - a) * 100 + '%'; box.dataset.x = (t - a) / Math.max(1, b - a); box.setAttribute('aria-valuenow', Math.round(t - a)); box.setAttribute('aria-valuetext', text);
  $('.sigsay', box.parentElement).textContent = text; probeAt([r], t, trainSpot(c.data?.legs[i], c.extra.route[i], t * 1000));
}
document.addEventListener('pointermove', e => { const b = e.target.closest?.('.sigbox'); if (b) { const r = b.getBoundingClientRect(); scrub(b, (e.clientX - r.left) / r.width); } });
document.addEventListener('pointerdown', e => { const b = e.target.closest?.('.sigbox'); if (b) { const r = b.getBoundingClientRect(); scrub(b, (e.clientX - r.left) / r.width); } });
document.addEventListener('keydown', e => { const b = e.target.closest?.('.sigbox'), k = {ArrowRight: .01, ArrowLeft: -.01}[e.key]; if (b && k) { e.preventDefault(); scrub(b, (+b.dataset.x || 0) + k); } });
const sayDay = e => { const b = e.target.closest?.('[data-day]'); if (!b) return; const d = S.cur.data.legs[+b.closest('[data-leg]').dataset.leg].week.days[b.dataset.day]; $$('.col', b.parentElement).forEach(x => x.classList.toggle('sel', x === b)); $('.say', b.closest('.week')).textContent = dayLine(d); };
document.addEventListener('pointerover', sayDay); document.addEventListener('focusin', sayDay);

/* ---------- swapping trains ---------- */
const sheet = $('#sheet');
async function swap(dir, at) {
  const c = S.cur, n = c.legs.length, whole = dir === 'earlier' ? at === n : at === 0, spot = whole ? '' : c.legs[at].from.name;
  const title = whole ? `Travel ${dir}` : dir === 'earlier' ? `Earlier trains to ${spot}` : `Later trains from ${spot}`;
  const why = whole ? 'Replaces the whole trip.' : dir === 'earlier' ? `Get there sooner and have more time to change. ${short(c.legs[at].name)} and everything after it stays.` : `Take a later train to ${c.legs.at(-1).to.name}. Everything before the change stays.`;
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">${esc(title)}</h2><p>${esc(why)}</p><div class="opts"><div class="busy"><i></i></div><div class="ghost"></div><div class="ghost"></div></div>`;
  sheet.showModal();
  let d; try { d = await api('/api/swap', {legs: c.legs, at, dir, ticket: mine.ticket}); } catch (e) { if (sheet.open) $('.opts', sheet).innerHTML = `<p class="note" role="alert">${esc(e.message)}</p>`; return; }
  if (!sheet.open || S.cur !== c || $('#sheet-title').textContent !== title) return;
  const was = c.data ? odds(c.data) : null;
  $('.opts', sheet).innerHTML = d.options.map((t, i) => { const part = t.legs.slice(...t.changed), o = odds(t), shift = [t.earlier && `Leaves ${span(Math.abs(t.earlier))} ${t.earlier > 0 ? 'earlier' : 'later'}`, t.later ? `arrives ${span(Math.abs(t.later))} ${t.later > 0 ? 'later' : 'earlier'}` : 'same arrival'].filter(Boolean).join(', ');
    return `<button class="opt" data-pick="${i}" style="--n:${i}"><span class="times">${clock(part[0].from, 'big')}<i></i>${clock(part.at(-1).to, 'big')}</span><span class="names">${part.map(l => esc(short(l.name))).join(`, then `)}</span><span class="shift">${shift[0].toUpperCase() + shift.slice(1)}</span>${verdict(o)}<span class="cmp">${versus(o, was)}</span></button>`; }).join('')
    || `<p class="note">No ${dir} trains found on this part${mine.ticket === 'any' ? '' : ` that your ${TICKETS[mine.ticket]} covers`}.</p>`;
  sheet.options = d.options;
}
function pick(t, whole = true) {
  const c = S.cur, old = {legs: c.legs, id: c.id}, legs = t.legs.map(slim);
  sheet.close(); if (whole) S.found.push(t);
  if (c.id) { const s = trips.find(x => x.id === c.id); s.legs = legs; s.updatedAt = Date.now(); store.del('snap:' + c.id); offDel(c.id); markDirty(); }
  history.replaceState(null, '', '#/trip/' + pack(legs)); route();
  toast('Trip changed', 'Undo', () => { if (old.id) { const s = trips.find(x => x.id === old.id); if (s) { s.legs = old.legs; s.updatedAt = Date.now(); store.del('snap:' + old.id); offDel(old.id); markDirty(); } } history.replaceState(null, '', '#/trip/' + pack(old.legs)); route(); });
}
/* All upcoming direct trains for one part of the trip. Picking one changes only that part */
function openAlso(i) {
  const l = S.cur.data.legs[i];
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Also scheduled</h2><p>Direct from ${esc(l.from.name)} to ${esc(l.to.name)}. Tap one to take it instead.</p><div id="also" class="opts"></div>`;
  sheet.also = i; sheet.showModal(); drawAlso();
  if (Date.now() - S.cur.alsoAt > 6e4) timings();
}
function drawAlso() {
  const i = sheet.also, box = $('#also'); if (i == null || !box || !S.cur?.data) return;
  const L = S.cur.data.legs, prev = L[i - 1], next = L[i + 1];
  const html = nexts(i).map((t, k) => {
    const l = t.legs[0], m = left(when(l.from)), ride = mins(l.to.real || l.to.sched, l.from.real || l.from.sched);
    const lost = l.cancelled ? 'Cancelled' : prev && when(l.from) - when(prev.to) < (L[i].connection?.walk ?? 0) * 6e4 ? `Too early after ${esc(short(prev.name))}` : next && when(next.from) - when(l.to) < (next.connection?.walk ?? 0) * 6e4 ? `You would miss ${esc(short(next.name))} at ${fmt(next.from.real || next.from.sched)}` : '';
    return `<button class="opt" data-take="${S.cur.extra.also[i].trips.indexOf(t)}" style="--n:${k}" ${l.cancelled ? 'disabled' : ''}><span class="times">${clock(l.from, 'big')}<i></i>${clock(l.to, 'big')}</span><span class="names">${esc(short(l.name))} ${track(l.from)}</span><span class="shift">${m <= 720 ? `In ${span(m)}, ` : ''}${span(ride)} ride${lost ? `<br><b class="badt">${lost}</b>` : ''}</span>${verdict(odds(t))}</button>`;
  }).join('') || '<p class="note">No more direct trains found.</p>';
  if (box.dataset.now !== html) { box.dataset.now = html; box.innerHTML = html; }
}
function take(k) {
  const c = S.cur, i = sheet.also, old = c.legs[i], l = {...c.extra.also[i].trips[k].legs[0], walk: old.walk, after: old.after, walkM: old.walkM, afterM: old.afterM};
  pick(c.legs.length > 1 ? {legs: c.legs.map((x, j) => j === i ? l : x)} : {...c.extra.also[i].trips[k], legs: [l]}, c.legs.length === 1);
}
/* Food near a stop: how long it takes there and back, and whether your train still works out */
const BUY = {bakery: 4, shop: 5, cafe: 6, meal: 8}, KINDS = {'': 'All', bakery: 'Bakeries', meal: 'Meals', cafe: 'Cafés', shop: 'Shops'}, ONE = {bakery: 'Bakery', meal: 'Takeaway', cafe: 'Café', shop: 'Shop'};
/* What you do at this stop: wait for the first train, change, pass through or arrive */
function pause(i, k) {
  const L = S.cur.data.legs, l = L[i], n = last(l), now = Date.now();
  if (k === n && L[i + 1]) { i++; k = 0; }
  if (k === 0 && i) { const a = L[i - 1].to, b = L[i].from; return {kind: 'change', at: a, back: b, start: Math.max(now, when(a)), dep: when(b), walk: L[i].connection?.walk, track: b.track}; }
  if (k === 0) return {kind: 'start', at: l.from, start: now, dep: when(l.from), track: l.from.track};
  if (k === n) return {kind: 'end', at: l.to, start: Math.max(now, when(l.to))};
  const s = l.stops[k]; return {kind: 'mid', at: {...s.arr, name: s.name}, start: Math.max(now, when(s.arr)), dep: when(s.dep)};
}
const spot = s => ({name: s.name, lat: s.lat, lon: s.lon, stopId: s.stopId ?? null});
async function food(i, k) {
  const c = S.cur, p = pause(i, k), f = {i, k, kind: '', all: false, key: `${i}:${k}`};
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Food near ${esc(p.at.name)}</h2><p id="pause"></p><div id="places" class="opts"><div class="busy"><i></i></div><div class="ghost"></div><div class="ghost"></div></div>`;
  sheet.food = f; sheet.showModal(); drawFood();
  const from = p.kind === 'start' ? Math.max(p.start, p.dep - 18e5) : p.start;  // most people come to the station half an hour before at most
  try {
    const d = await api('/api/food', {at: spot(p.at), back: p.back ? spot(p.back) : null, when: new Date(from).toISOString(), after: p.dep ? new Date(p.dep).toISOString() : null, goal: p.kind === 'end' ? null : spot(c.data.legs.at(-1).to), ticket: mine.ticket});
    if (sheet.food === f && S.cur === c) { Object.assign(f, d); drawFood(); }
  } catch (e) { if (sheet.food === f) $('#places').innerHTML = `<p class="note" role="alert">${esc(e.message)}</p><button class="btn" data-food="${f.key}">Try again</button>`; }
}
/* What going there means for the trip: a note on the place, or a heading shared by all places with the same outcome */
function detour(x, p, f) {
  const need = x.out + BUY[x.kind] * 60 + x.back, ready = p.start + need * 1000, spare = Math.floor((p.dep - ready) / 6e4);
  if (x.open === false) return {head: 'Closed when you get there'};
  if (p.kind === 'end') return {};
  if (spare >= 2) return {note: p.kind === 'start' ? `<b class="goodt">Go by ${fmt((p.dep - need * 1000) / 1000 - 120)}</b> at the latest` : `<b class="${spare >= 5 ? 'good' : 'mid'}t">${spare >= 5 ? 'Fits' : 'Tight'}, ${spare} min to spare</b>`};
  const t = f.later.find(t => ms(t.leave) >= ready && ms(t.dep) > p.dep), end = S.cur.data.legs.at(-1).to, more = t && Math.round((ms(t.arr) - when(end)) / 6e4), lost = p.kind === 'mid' ? '' : 'You would miss your train. ';
  return {head: t ? `${lost}${lost ? 'Next one' : 'Go on'} at ${fmt(t.dep)}: ${more > 0 ? `${span(more)} later` : 'no later'} at ${esc(end.name)}`: `${lost}No train found after that`, sub: t ? `With ${t.names.map(n => esc(short(n))).join(', then ')}${t.track ? ` from platform ${esc(t.track)}` : ''}` : ''};
}
const openText = x => x.open ? x.until ? `open until ${fmt(x.until)}` : 'open' : x.open === false ? x.opens ? `opens ${fmt(x.opens)}` : 'closed' : x.holiday ? 'holiday hours not known' : 'hours not known';
function drawFood() {
  const f = sheet.food; if (!f || !S.cur?.data) return;
  const p = pause(f.i, f.k), free = Math.max(0, Math.floor((p.dep - p.start) / 6e4)), put = (el, html) => { if (el && el.dataset.now !== html) { el.dataset.now = html; el.innerHTML = html; } };
  put($('#pause'), p.kind === 'end' ? `You arrive at ${fmt(p.start / 1000)}.` : p.kind === 'start' ? `Your train leaves at ${fmt(p.dep / 1000)}${p.track ? ` from platform ${esc(p.track)}` : ''}.`
    : p.kind === 'change' ? `You have ${free} min between your trains.${p.walk ? ` Going straight to ${p.track ? `platform ${esc(p.track)}` : 'the next one'} takes about ${p.walk} min.` : ''}` : `Your train stops here ${free ? `for ${free} min` : 'only briefly'}. Getting off for food means taking a later one.`);
  if (!f.places) return;
  const kinds = Object.keys(KINDS).filter(k => !k || f.places.some(x => x.kind === k)), some = f.places.filter(x => !f.kind || x.kind === f.kind).sort((a, b) => (a.open === false) - (b.open === false) || a.out + a.back + BUY[a.kind] * 60 - b.out - b.back - BUY[b.kind] * 60), shown = f.all ? some : some.slice(0, 8);
  let group = '';
  const row = x => { const total = Math.ceil((x.out + x.back) / 60) + BUY[x.kind], go = Math.ceil(x.out / 60), end = p.kind === 'end', {head = '', sub = '', note} = detour(x, p, f), top = head && head !== group ? `<h3 class="fate">${head}${sub ? `<span>${sub}</span>` : ''}</h3>` : ''; group = head;
    return `${top}<a class="opt bite ${x.open === false ? 'shut' : ''}" href="https://www.google.com/maps/dir/?api=1&destination=${x.lat},${x.lon}&travelmode=walking" target="_blank" rel="noopener noreferrer"><span class="what"><b>${esc(x.name || ONE[x.kind])}</b><span>${x.name ? `${ONE[x.kind]}, ` : ''}${openText(x)}</span>${note ? `<span class="so">${note}</span>` : ''}</span><span class="took"><b>${end ? go : total} min</b><small>${end ? 'on foot' : `${go} there, ${Math.ceil(x.back / 60)} back`}</small></span></a>`; };
  put($('#places'), !f.places.length ? '<p class="note">No food places on the map within 15 minutes on foot.</p>' : `${kinds.length > 2 ? `<fieldset class="seg fit"><legend class="hide">Kind of food</legend>${kinds.map(k => `<label><input type="radio" name="foodkind" value="${k}" data-foodkind ${f.kind === k ? 'checked' : ''}><span>${KINDS[k]}</span></label>`).join('')}</fieldset>` : ''}${shown.map(row).join('')}${some.length > shown.length ? `<button class="btn" data-act="allfood">Show ${some.length - shown.length} more</button>` : ''}
    <p class="fine">${p.kind === 'end' ? '' : `Times include ${BUY.bakery} to ${BUY.meal} min to buy, which is a guess. ${f.later.length ? 'If your ticket is only valid on your booked train, you can’t switch to a later one. ' : ''}`}Tap a place for the way there. Places and hours: OpenStreetMap.</p>`);
}
sheet.addEventListener('close', () => { sheet.food = sheet.also = sheet.sync = sheet.placeEdit = null; });
sheet.addEventListener('change', e => { if (e.target.matches('[data-foodkind]')) { sheet.food.kind = e.target.value; sheet.food.all = false; drawFood(); $('[data-foodkind]:checked')?.focus({preventScroll: true}); } });
sheet.onclick = e => { if (e.target === sheet) sheet.close(); };

/* ---------- sync, backup & place label sheets ---------- */
function openPlaceEdit(id) {
  const p = places.find(x => x.id === id); if (!p) return;
  sheet.placeEdit = id;
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Label starred place</h2><p>${esc(p.name)}</p>
    <div class="sync-box"><div class="presets">${['Home', 'Work', 'University', 'Station'].map(x => `<button type="button" class="chip" data-preset="${esc(x)}">${esc(x)}</button>`).join('')}</div>
    <form id="label-form" class="sync-form"><input class="sync-in" id="label-in" maxlength="40" placeholder="Optional label (e.g. Home)" value="${esc(p.label || '')}"><button class="btn main">Save</button></form>
    <div class="sync-row">${p.label ? '<button type="button" class="btn" data-act="clear-label">Clear label</button>' : ''}<button type="button" class="btn danger" data-act="unstar-edit">Remove star</button></div></div>`;
  sheet.showModal();
  $('#label-in')?.focus();
  $('#label-form').onsubmit = e => {
    e.preventDefault();
    const cur = places.find(x => x.id === id); if (!cur) return;
    const v = $('#label-in').value.trim().slice(0, 40);
    if (v) cur.label = v; else delete cur.label;
    cur.addedAt = Date.now(); markDirty(); sheet.close();
    if (S.view === 'home') { refreshFormFields(); drawHomeMain(); } else if (S.view === 'trips') drawTrips();
    toast(v ? `Labelled “${v}”` : 'Label cleared');
  };
}

function openSync() {
  sheet.sync = {showKey: false, confirmDelete: false};
  drawSyncSheet();
  sheet.showModal();
}
function drawSyncSheet() {
  const st = sheet.sync; if (!st) return;
  const pwaNote = pwaBlock();
  const storageLine = persistOk ? 'Browser storage is marked persistent on this device.' : 'Browser storage alone can be cleared by the OS when space is low.';
  const body = st.connect ? `
    <div class="sync-card"><h3>Connect this device?</h3>
      <p class="fine">${st.connect.summary}</p>
      <p class="fine">Any trips or starred places already on this device will be merged with the synced copy.</p>
      <div class="sync-row"><button type="button" class="btn main" data-act="sync-accept">Connect & merge</button><button type="button" class="btn" data-act="close">Cancel</button></div>
    </div>`
    : sync.key ? `
    <div class="sync-card">
      <div class="sync-status"><i class="sync-dot ${syncErr ? 'warn' : sync.dirty ? 'warn' : ''}"></i><span>${esc(syncStatusLine())}</span></div>
      <p class="fine">${esc(storageLine)}</p>
      <div class="sync-row">
        <button type="button" class="btn main" data-act="sync-copy-link">${icon('copy')}Copy sync link</button>
        ${navigator.share ? `<button type="button" class="btn" data-act="sync-share">${icon('share')}Share link</button>` : ''}
      </div>
      <div class="sync-row">
        <button type="button" class="btn" data-act="sync-now" ${syncBusy ? 'disabled' : ''}>${icon('sync')}${syncBusy ? 'Syncing…' : 'Sync now'}</button>
        <button type="button" class="btn" data-act="sync-toggle-key">${st.showKey ? 'Hide key' : 'Show key'}</button>
      </div>
      ${st.showKey ? `<p class="fine">Keep this link private—anyone with it can view or edit your synced trips and starred places.</p><div class="sync-key">${esc(sync.key)}</div><button type="button" class="btn" data-act="sync-copy-key">${icon('copy')}Copy key</button>` : ''}
    </div>
    <div class="sync-card"><h3>Manage this device</h3>
      <div class="sync-row">
        <button type="button" class="btn" data-act="sync-disconnect">Disconnect device</button>
        <button type="button" class="btn danger" data-act="sync-delete">${st.confirmDelete ? 'Confirm server delete' : 'Delete from server'}</button>
      </div>
      <p class="fine">Disconnecting keeps everything on this device. Deleting removes the copy stored on the server.</p>
    </div>` : `
    <div class="sync-card"><h3>Sync without an account</h3>
      <p class="fine">Stores your saved trips, starred places, routes and settings on this server under a private random key—no email or login needed. Open the link on another phone or computer to keep them in sync.</p>
      <p class="fine">${esc(storageLine)}</p>
      <button type="button" class="btn main" data-act="sync-enable">${icon('sync')}Turn on sync</button>
    </div>
    <div class="sync-card"><h3>Already syncing on another device?</h3>
      <form id="sync-connect-form" class="sync-form"><input class="sync-in" id="sync-key-in" placeholder="Paste sync link or key" autocomplete="off"><button class="btn">Connect</button></form>
      <p class="error" id="sync-err" role="alert"></p>
    </div>`;
  const backup = st.connect ? '' : `
    <div class="sync-card"><h3>App & offline backup</h3>
      ${pwaNote}
      <div class="sync-row">
        <button type="button" class="btn" data-act="backup-export">${icon('download')}Export JSON</button>
        <button type="button" class="btn" data-act="backup-import">Import JSON</button>
      </div>
      <input type="file" id="backup-file" accept="application/json" hidden>
    </div>`;
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Sync & backup</h2><p>Keep your trips and starred places safe across devices.</p><div class="sync-box">${body}${backup}</div>`;
  const cf = $('#sync-connect-form');
  if (cf) cf.onsubmit = async e => {
    e.preventDefault();
    const k = parseSyncKey($('#sync-key-in').value);
    if (!k) return $('#sync-err').textContent = 'Please paste a valid sync link or key.';
    $('#sync-err').textContent = '';
    await previewConnect(k, err => { const el = $('#sync-err'); if (el) el.textContent = err; });
  };
  const bf = $('#backup-file');
  if (bf) bf.onchange = () => importBackupFile(bf.files?.[0], true);
}
async function importBackupFile(file, closeSheet = false) {
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    if (!parsed || typeof parsed !== 'object' || (!Array.isArray(parsed.trips) && !Array.isArray(parsed.places) && !Array.isArray(parsed.routes))) throw new Error('Not a valid Anschluss backup file.');
    applyData(mergeData(snapshot(), parsed));
    markDirty(true);
    toast('Backup imported and merged');
    if (closeSheet && sheet.open) sheet.close();
  } catch (e) { toast(e.message || 'Could not read backup file.'); }
}
async function openSyncConnect(key) {
  if (sync.key === key) { await pullSync(false); toast('Already synced with this key'); return; }
  sheet.sync = {showKey: false, confirmDelete: false};
  sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Sync & backup</h2><p>Checking sync key…</p><div class="busy"><i></i></div>`;
  sheet.showModal();
  await previewConnect(key, err => { toast(err); sheet.close(); });
}
async function previewConnect(key, onErr) {
  const r = await syncApi('GET', undefined, key);
  if (!r.ok) return onErr(r.data?.detail || 'Could not find that sync key.');
  const d = r.data.data || {};
  const parts = [];
  if (d.trips?.length) parts.push(`${d.trips.length} trip${d.trips.length === 1 ? '' : 's'}`);
  if (d.places?.length) parts.push(`${d.places.length} starred place${d.places.length === 1 ? '' : 's'}`);
  if (d.routes?.length) parts.push(`${d.routes.length} starred route${d.routes.length === 1 ? '' : 's'}`);
  sheet.sync = {connect: {key, rev: r.data.rev, data: d, summary: parts.length ? `Found ${parts.join(', ')} in this sync vault.` : 'Connected sync vault is currently empty.'}};
  drawSyncSheet();
}
async function acceptConnect() {
  const c = sheet.sync?.connect; if (!c) return;
  const local = snapshot();
  const merged = mergeData(local, c.data);
  sync = {key: c.key, rev: c.rev, at: Date.now(), dirty: false}; syncErr = '';
  applyData(merged);
  ensurePersist();
  const changed = JSON.stringify(merged) !== JSON.stringify(c.data);
  if (changed) await pushSync(false);
  else saveSyncMeta();
  sheet.sync = {showKey: false, confirmDelete: false};
  drawSyncSheet();
  toast('Device connected and synced');
}
async function enableSync() {
  ensurePersist();
  const r = await syncApi('POST', snapshot(), null);
  if (!r.ok) return toast(r.data?.detail || 'Could not turn on sync right now.');
  sync = {key: r.data.key, rev: r.data.rev, at: Date.now(), dirty: false}; syncErr = '';
  saveSyncMeta();
  toast('Sync is on. Copy your link to connect other devices.');
}
function exportBackup() {
  const data = {version: 1, exportedAt: new Date().toISOString(), ...snapshot()};
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}));
  a.download = 'anschluss-backup.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  toast('Backup downloaded');
}

/* ---------- small helpers ---------- */
let toasting;
function toast(text, act, run) {
  const t = $('#toast'); clearTimeout(toasting);
  t.innerHTML = `<span>${esc(text)}</span>${act ? `<button>${esc(act)}</button>` : ''}`; t.classList.add('on');
  if (act) $('button', t).onclick = () => { t.classList.remove('on'); run(); };
  toasting = setTimeout(() => t.classList.remove('on'), act ? 8000 : 4500);
}
function calendar(d) {
  const z = s => new Date(ms(s)).toISOString().replace(/[-:]|\.\d+/g, ''), t = s => String(s).replace(/([,;\\])/g, '\\$1');
  const ev = d.legs.map((l, i) => ['BEGIN:VEVENT', `UID:${z(l.from.sched)}-${i}@anschluss`, `DTSTAMP:${z(new Date().toISOString())}`, `DTSTART:${z(l.from.sched)}`, `DTEND:${z(l.to.sched)}`, `SUMMARY:${t(`${short(l.name)} ${l.from.name} – ${l.to.name}`)}`, `LOCATION:${t(l.from.name + (l.from.track ? `, platform ${l.from.track}` : ''))}`, 'BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:Train', 'TRIGGER:-PT15M', 'END:VALARM', 'END:VEVENT'].join('\r\n'));
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Anschluss//EN', ...ev, 'END:VCALENDAR'].join('\r\n')], {type: 'text/calendar'})); a.download = 'trip.ics'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function warn(old, d) {
  const say = [], once = S.cur.warned;
  d.legs.forEach((l, i) => { const o = old.legs[i]; if (!o) return;
    if (l.cancelled && !o.cancelled) say.push(`${short(l.name)} is cancelled`);
    const part = t => String(t).replace(/\s+[A-Z](\s*-\s*[A-Z])?$/, '');  // '7 D-G' is platform 7
    if (l.from.track && plat(o.from) && part(l.from.track) !== part(plat(o.from))) say.push(`${short(l.name)} ${o.from.track ? 'now leaves' : 'leaves'} from platform ${l.from.track}${o.from.track ? '' : `, not the usual ${o.from.usual.track}`}`);
    if (l.from.delay - o.from.delay >= 5 && ms(l.from.real) > Date.now()) say.push(`${short(l.name)} now leaves ${l.from.delay} min late`);
    if (l.connection && l.connection.p < .5 && o.connection?.p >= .5) say.push(`Your change to ${short(l.name)} is at risk (${pct(l.connection.p)}%)`);
    const m = left(l.to.real); if (ms(l.from.real) < Date.now() && ms(l.to.real) > Date.now() && m <= 6 && !once.has(i)) { once.add(i); say.push(`Get off in ${m} min: ${l.to.name}${l.to.track ? `, platform ${l.to.track}` : ''}`); }
  });
  if (!say.length) return;
  navigator.vibrate?.(120);
  if (document.hidden && 'Notification' in window && Notification.permission === 'granted') navigator.serviceWorker?.ready.then(r => r.showNotification('Your trip', {body: say.join('\n'), icon: 'icon.svg', tag: 'trip'})); else toast(say.join('. '));
}
const acts = {
  close: () => sheet.close(), allfood: () => { sheet.food.all = true; drawFood(); }, refresh, anyticket: () => setTicket('any'), again: () => { S.loading = true; drawResults(); load(); },
  next: e => { e.disabled = true; e.textContent = 'Loading…'; load(S.next, 'next'); }, previous: e => { e.disabled = true; e.textContent = 'Loading…'; load(S.previous, 'previous'); },
  follow: () => { const c = S.cur; if (c.id) { removed['trip:' + c.id] = Date.now(); trips = trips.filter(t => t.id !== c.id); store.del('snap:' + c.id); offDel(c.id); c.id = null; toast('Trip removed'); } else { c.id = Date.now().toString(36); delete removed['trip:' + c.id]; trips.push({id: c.id, legs: c.legs, updatedAt: Date.now()}); if (c.data) saveSnap(c.id, c.data); if (Object.keys(c.extra).length) offSave(c.id, c.legs, {...c.extra, routeNetwork: mine.network}); toast('Saved offline in My trips'); } markDirty(); badge(); drawTrip(); drawNowBar(); },
  share: async () => {
    const c = S.cur, d = c?.data, legs = d?.legs || c?.legs;
    let title = document.title, text = '', url = location.href;
    if (legs?.length) {
      const a = legs[0].from, b = legs.at(-1).to, changes = legs.length - 1;
      const dur = span(mins(b.real || b.sched, a.real || a.sched));
      const chg = changes ? `${changes} change${changes > 1 ? 's' : ''}` : 'direct';
      const pl = s => s.track ? ` (Pl. ${s.track})` : s.usual?.track ? ` (usually Pl. ${s.usual.track})` : '';
      const lines = [
        `🚆 ${a.name} → ${b.name}`,
        `📅 ${day(a.sched)} · ${fmt(a.real || a.sched)} – ${fmt(b.real || b.sched)} (${dur} · ${chg})`,
      ];
      if (d) {
        const o = odds(d);
        if (o.off) lines.push(`❌ ${o.say}`);
        else if (o.p != null) {
          const dot = o.p >= .8 ? '🟢' : o.p >= .5 ? '🟡' : '🔴';
          lines.push(`${dot} ${pct(o.p)}% ${o.what}`);
        } else if (o.late > 0) lines.push(`⏱️ Expected +${o.late} min late`);
      }
      lines.push('');
      legs.forEach((l, i) => {
        if (i > 0) {
          const prev = legs[i - 1], gap = mins(l.from.real || l.from.sched, prev.to.real || prev.to.sched);
          lines.push(`  ↪ ${gap} min change at ${l.from.name}`);
        }
        const late = l.cancelled ? ' · Cancelled' : l.from.delay > 0 ? ` (+${l.from.delay}m)` : '';
        lines.push(`• ${fmt(l.from.real || l.from.sched)} ${l.from.name}${pl(l.from)} → ${fmt(l.to.real || l.to.sched)} ${l.to.name}${pl(l.to)} · ${short(l.name)}${late}`);
      });
      lines.push('', 'Follow live times & platforms:');
      title = `${a.name} → ${b.name}`;
      text = lines.join('\n');
      if (!c.demo && c.legs?.length) url = `${location.origin}/t/${pack(c.legs)}`;
    }
    const full = text ? `${text}\n${url}` : url;
    try {
      if (navigator.share) { await navigator.share(text ? {title, text, url} : {title, url}); return; }
      if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(full); return toast('Route & link copied'); }
      const ta = Object.assign(document.createElement('textarea'), {value: full, readOnly: true});
      ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
      document.body.append(ta); ta.focus({preventScroll: true}); ta.select(); ta.setSelectionRange(0, full.length);
      const ok = document.execCommand('copy'); ta.remove();
      if (ok) return toast('Route & link copied');
      throw new Error('copy failed');
    } catch (e) {
      if (e.name === 'AbortError') return;
      sheet.innerHTML = `<div class="grip"></div><button class="icon close" data-act="close" aria-label="Close">${icon('x')}</button><h2 id="sheet-title">Share trip</h2><p class="fine">Native sharing needs HTTPS. Copy the route and link below:</p><textarea readonly rows="8" style="width:100%;margin-top:10px;padding:10px;border-radius:10px;border:1px solid var(--line);background:var(--sink);color:var(--ink);font:inherit" onclick="this.select()">${esc(full)}</textarea>`;
      sheet.showModal();
    }
  },
  calendar: () => calendar(S.cur.data),
  alerts: async () => { const r = await Notification.requestPermission(); toast(r === 'granted' ? 'Alerts are on while this page stays open' : 'Alerts are off'); drawTrip(); },
  'star-route': () => { if (S.ends) toggleRoute(S.ends[0], S.ends[1]); },
  sync: openSync, 'sync-enable': enableSync, 'sync-accept': acceptConnect,
  'sync-now': async () => { const ok = await (sync.dirty ? pushSync(false) : pullSync(false)); if (ok) toast('Synced'); },
  'sync-toggle-key': () => { if (sheet.sync) { sheet.sync.showKey = !sheet.sync.showKey; drawSyncSheet(); } },
  'sync-copy-link': async () => { try { await navigator.clipboard.writeText(syncLink()); toast('Sync link copied'); } catch { toast('Could not copy. Tap Show key instead.'); } },
  'sync-copy-key': async () => { try { await navigator.clipboard.writeText(sync.key); toast('Sync key copied'); } catch { toast('Select and copy the key manually.'); } },
  'sync-share': async () => { try { await navigator.share({title: 'Anschluss sync link', url: syncLink()}); } catch (e) { if (e.name !== 'AbortError') toast('Could not share link.'); } },
  'sync-disconnect': () => { clearTimeout(syncTimer); sync = {key: null, rev: 0, at: 0, dirty: false}; syncErr = ''; saveSyncMeta(); toast('Disconnected. Data kept on this device.'); },
  'sync-delete': async () => {
    if (!sheet.sync?.confirmDelete) { sheet.sync.confirmDelete = true; drawSyncSheet(); return; }
    const r = await syncApi('DELETE');
    if (r.ok || r.status === 404) { clearTimeout(syncTimer); sync = {key: null, rev: 0, at: 0, dirty: false}; syncErr = ''; saveSyncMeta(); toast('Server copy deleted. Local data kept.'); }
    else toast(r.data?.detail || 'Could not delete from server.');
  },
  'backup-export': exportBackup, 'backup-import': () => ($('#backup-file') || $('#backup-file-set'))?.click(),
  install: async () => {
    if (installPrompt) {
      try {
        await installPrompt.prompt();
        const choice = await installPrompt.userChoice;
        if (choice?.outcome !== 'accepted') pwaDiag = `Install prompt dismissed (${choice?.outcome || 'unknown'}).`;
        else pwaDiag = '';
        window.__bip = installPrompt = null;
      } catch (e) {
        pwaDiag = await diagnosePwa(`prompt() threw: ${e?.message || e}`);
      }
      if (sheet.open && sheet.sync) drawSyncSheet();
      if (S.view === 'settings') drawSettings();
      else if (S.view === 'home') drawHomeMain();
      return;
    }
    pwaChecking = true;
    if (sheet.open && sheet.sync) drawSyncSheet();
    if (S.view === 'settings') drawSettings();
    pwaDiag = await diagnosePwa();
    pwaChecking = false;
    if (sheet.open && sheet.sync) drawSyncSheet();
    if (S.view === 'settings') drawSettings();
  },
  'copy-pwa-diag': async () => { try { await navigator.clipboard.writeText(pwaDiag); toast('Diagnostics copied'); } catch { toast('Select and copy the text above'); } },
  'clear-label': () => { const p = places.find(x => x.id === sheet.placeEdit); if (!p) return; delete p.label; p.addedAt = Date.now(); markDirty(); sheet.close(); if (S.view === 'home') { refreshFormFields(); drawHomeMain(); } else if (S.view === 'trips') drawTrips(); toast('Label cleared'); },
  'unstar-edit': () => { const p = places.find(x => x.id === sheet.placeEdit); sheet.close(); if (p) togglePlace(p); },
  'add-place': () => openPicker('star'),
  'use-here': () => findCurrentAddress(),
  'start-here': () => { if (!currentAddress) return findCurrentAddress(); picked.from = cleanPlace(currentAddress); delete picked.to; refreshFormFields(); openPicker('to'); },
  'alerts-set': async () => { const r = await Notification.requestPermission(); toast(r === 'granted' ? 'Alerts are on while a trip page stays open' : 'Alerts are off'); if (S.view === 'settings') drawSettings(); },
  'clear-recent': () => { store.del('recent'); store.del('last'); delete picked.from; delete picked.to; markDirty(); toast('Search history cleared'); if (S.view === 'settings') drawSettings(); },
};
document.addEventListener('change', e => {
  const t = e.target;
  if (t.dataset.ticket !== undefined) setTicket(t.value);
  else if (t.dataset.network !== undefined) { mine.network = t.value || null; store.set('network', mine.network); markDirty(true); if (S.cur) network(); }
  else if (t.dataset.theme !== undefined) setTheme(t.value);
  else if (t.dataset.defsort !== undefined) { mine.sort = t.value; store.set('sort', mine.sort); markDirty(true); toast(`Default sort: ${SORTS[mine.sort]}`); }
});
function setTicket(v) {
  mine.ticket = v; store.set('ticket', v); markDirty(true);
  if (S.view === 'home') { const h = $('[data-hint]'); if (h) h.textContent = ticketSay(); return; }
  if (S.view === 'settings') { drawSettings(); return; }
  Object.assign(S, {found: [], next: null, previous: null, error: '', loading: true}); drawResults(); $('[data-ticket]:checked')?.focus({preventScroll: true}); load();
}
document.addEventListener('click', e => {
  const q = s => e.target.closest?.(s); let b;
  if (b = q('[data-act]')) acts[b.dataset.act](b);
  else if (b = q('[data-pick-field]')) openPicker(b.dataset.pickField);
  else if (b = q('[data-qwhen]')) {
    const v = b.dataset.qwhen;
    if (v === 'tom8') { const d = new Date(Date.now() + 864e5); whenValue = d.toLocaleString('sv-SE', {timeZone: 'Europe/Berlin'}).slice(0, 10) + 'T08:00'; }
    else whenValue = berlinNow(+v * 6e4);
    const inp = $('#when'); if (inp) inp.value = whenValue;
  }
  else if (b = q('[data-pop-route]')) { const r = POPULAR_ROUTES[+b.dataset.popRoute]; if (r) { picked.from = cleanPlace(r.from); picked.to = cleanPlace(r.to); whenMode = 'now'; search(); } }
  else if (b = q('[data-near-pick]')) { findCurrentAddress(); }
  else if (b = q('[data-fold]')) { const k = b.dataset.fold, open = !S.cur.open.has(k); S.cur.open[open ? 'add' : 'delete'](k); b.setAttribute('aria-expanded', open); const box = document.getElementById(b.getAttribute('aria-controls')); if (box) { box.classList.toggle('open', open); box.firstElementChild.inert = !open; } }
  else if (b = q('[data-tile]')) { const k = b.dataset.tile; S.cur.tile = S.cur.tile === k ? '' : k; $$('[data-tile]').forEach(t => { const on = t.dataset.tile === S.cur.tile, box = t.nextElementSibling; t.setAttribute('aria-expanded', on); if (box) { box.hidden = !on; box.classList.toggle('pop', on); } }); }
  else if (b = q('[data-layout-toggle]')) { const k = b.dataset.layoutToggle; if (S.cur) { S.cur.layoutState[k] = !S.cur.layoutState[k]; drawTrip(); } }
  else if (b = q('[data-home-toggle]')) { const k = b.dataset.homeToggle; homeState[k] = !homeState[k]; drawHome(); }
  else if (b = q('[data-also]')) openAlso(+b.dataset.also);
  else if (b = q('[data-take]')) take(+b.dataset.take);
  else if (b = q('[data-food]')) { if (sheet.open) sheet.close(); setTimeout(() => food(...b.dataset.food.split(':').map(Number))); }
  else if (b = q('[data-swap]')) swap(b.dataset.swap, +b.dataset.at);
  else if (b = q('[data-pick]')) pick(sheet.options[b.dataset.pick]);
  else if (b = q('[data-del]')) { const gone = trips.find(t => t.id === b.dataset.del); if (!gone) return; trips = trips.filter(t => t !== gone); removed['trip:' + gone.id] = Date.now(); store.del('snap:' + gone.id); offDel(gone.id); markDirty(); badge(); const re = () => { if (S.view === 'home') drawHomeMain(); else drawTrips(); drawNowBar(); }; re(); toast('Trip removed', 'Undo', () => { delete removed['trip:' + gone.id]; gone.updatedAt = Date.now(); trips.push(gone); markDirty(); badge(); re(); }); }
  else if (b = q('[data-recent]')) { const r = store.get('recent', [])[b.dataset.recent]; if (r) { picked.from = r.from; picked.to = r.to; whenMode = 'now'; search(); } }
  else if (b = q('[data-star-recent]')) { const r = store.get('recent', [])[b.dataset.starRecent]; if (r) toggleRoute(r.from, r.to); }
  else if (b = q('[data-star-route]')) { const r = routes[b.dataset.starRoute]; if (r) { picked.from = r.from; picked.to = r.to; whenMode = 'now'; search(); } }
  else if (b = q('[data-rev-route]')) { const r = routes[b.dataset.revRoute]; if (r) { picked.from = r.to; picked.to = r.from; whenMode = 'now'; search(); } }
  else if (b = q('[data-del-route]')) { const r = routes[b.dataset.delRoute]; if (r) toggleRoute(r.from, r.to); }
  else if (b = q('[data-use-place]')) { const p = places.find(x => x.id === b.dataset.usePlace); if (p) usePlace(p); }
  else if (b = q('[data-pick-place]')) { const p = places.find(x => x.id === b.dataset.pickPlace); if (p) { picked.from = cleanPlace(p); delete picked.to; go('#/'); } }
  else if (b = q('[data-edit-place]')) openPlaceEdit(b.dataset.editPlace);
  else if (b = q('[data-del-place]')) { const p = places.find(x => x.id === b.dataset.delPlace); if (p) togglePlace(p); }
  else if (b = q('[data-preset]')) { const i = $('#label-in'); if (i) { i.value = b.dataset.preset; i.focus(); } }
  else if (q('#showmap')) { if (S.cur?.extra.route) showMap(); }
  else if (b = q('[data-scroll-key]')) { const el = $(`[data-trip-key="${CSS.escape(b.dataset.scrollKey)}"]`); if (el) el.scrollIntoView({behavior: still.matches ? 'auto' : 'smooth', block: 'center'}); }
  else if (q('[data-found]')) S.scroll = scrollY;
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(e => { swRegErr = String(e); });
pruneOffline();
route();
if (sync.key) (sync.dirty ? pushSync() : pullSync());
