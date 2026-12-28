import {left, between, whereabouts, trainSpot, esc, fmt, day, ms, mins, span, pct, tone, short, lateTone, icon, ring, odds, verdict, versus, arrival, strip, clock, track, miniweek, week, weekText, dayLine, platform, signal, signalNow, signalText, retime, levels, NETS, WHY, plat, foot, walks} from './parts.js?v=2';
import {drawMap, recolour, moveTrain, probeAt, closeMap, hasMap} from './map.js?v=2';

const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
const still = matchMedia('(prefers-reduced-motion:reduce)'), wide = matchMedia('(min-width:1000px)');
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d } catch { return d } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch {} },
  del: k => { try { localStorage.removeItem(k) } catch {} },
};
let trips = store.get('trips', []);
const S = {view: '', found: [], query: null, sort: 'time', next: null, previous: null, cur: null, timer: 0};

async function api(url, body, signal) {
  let r;
  try { r = await fetch(url, {signal, ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})}); }
  catch (e) { if (e.name === 'AbortError') throw e; throw new Error('No connection to the server. Check your internet and try again.'); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Something went wrong. Please try again.');
  return d;
}

/* Two choices that stay with you: your ticket and your mobile network */
const TICKETS = {any: 'Any ticket', db: 'DB ticket', d: 'Deutschland-Ticket'};
const saved = (key, all, none) => { const v = store.get(key, none); return Object.hasOwn(all, v ?? '') ? v : none; };
const mine = {ticket: saved('ticket', TICKETS, 'any'), network: saved('network', NETS, null)};
const choice = (kind, name, title, all, now) => `<fieldset class="seg fit"><legend class="hide">${title}</legend>${Object.entries(all).map(([v, t]) => `<label><input type="radio" name="${name}" data-${kind} value="${v}" ${now === v ? 'checked' : ''}><span>${esc(t)}</span></label>`).join('')}</fieldset>`;
const ticketPick = () => choice('ticket', 'ticket', 'My ticket', TICKETS, mine.ticket);
const networkPick = key => choice('network', 'network' + key, 'My mobile network', {'': 'All', ...NETS}, mine.network ?? '');
const ticketSay = () => ({db: 'Leaves out FlixTrain and other companies with their own tickets.', d: 'Regional trains, plus the few IC and ICE sections open to it.'})[mine.ticket] ?? '';

/* ---------- moving between screens ---------- */
const slim = l => { const s = x => ({name: x.name, lat: x.lat, lon: x.lon, stopId: x.stopId, sched: x.sched}); return {tripId: l.tripId, name: l.name, short: l.short, rail: l.rail, walk: l.walk, after: l.after || 0, walkM: l.walkM || 0, afterM: l.afterM || 0, from: s(l.from), to: s(l.to)}; };
const pack = legs => { const s = x => [x.name, +x.lat.toFixed(5), +x.lon.toFixed(5), x.stopId, x.sched];
  return btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(legs.map(l => [l.tripId, l.name, l.short, l.rail ? 1 : 0, l.walk, s(l.from), s(l.to), l.after || 0, l.walkM || 0, l.afterM || 0]))))).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', ''); };
const unpack = t => { const s = x => ({name: String(x[0]), lat: +x[1], lon: +x[2], stopId: x[3], sched: String(x[4])});
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(t.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0)))).map(l => ({tripId: String(l[0]), name: String(l[1]), short: String(l[2]), rail: !!l[3], walk: +l[4], from: s(l[5]), to: s(l[6]), after: +l[7] || 0, walkM: +l[8] || 0, afterM: +l[9] || 0})); };
const go = h => { if (location.hash === h) route(); else location.hash = h; };
const keyOf = legs => legs.map(l => l.short + l.from.sched).join('|');

function route() {
  const [, view = '', arg = ''] = location.hash.split('/');
  const paint = () => {
    const from = S.view;
    clearTimeout(S.timer);
    if (view !== 'trip') { S.cur = null; closeMap(); $('#mapbox').hidden = true; document.title = 'Anschluss'; }
    S.view = {results: 'results', trips: 'trips', trip: 'trip'}[view] || 'home';
    document.body.dataset.view = S.view;
    $$('[data-nav]').forEach(a => a.toggleAttribute('aria-current', a.dataset.nav === (S.view === 'trips' ? 'trips' : S.view === 'home' ? 'home' : '')));
    badge();
    ({home: drawHome, results: drawResults, trips: drawTrips, trip: () => openTrip(arg)})[S.view]();
    if (S.view === 'results' && from === 'trip') scrollTo(0, S.scroll || 0); else scrollTo(0, 0);
  };
  if (document.startViewTransition && !still.matches && S.view) document.startViewTransition(paint); else paint();
}
addEventListener('hashchange', route);
const badge = () => { const n = trips.filter(t => ms(t.legs.at(-1).to.sched) > Date.now() - 36e5).length; $('#count').hidden = !n; $('#count').textContent = n; };

/* ---------- theme ---------- */
$('#theme').innerHTML = icon('theme');
$('#theme').onclick = () => { const d = getComputedStyle(document.documentElement).colorScheme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = d; store.set('theme', d); if (hasMap()) showMap(); };

/* ---------- search ---------- */
const picked = store.get('last', {});
let whenMode = 'now', whenValue = '';
const berlinNow = (add = 0) => new Date(Date.now() + add).toLocaleString('sv-SE', {timeZone: 'Europe/Berlin'}).slice(0, 16).replace(' ', 'T');

const form = () => `<form id="form" autocomplete="off" class="ticket">
  <div class="route">
    ${['from', 'to'].map(id => `<div class="field ${id}"><label for="${id}">${id === 'from' ? 'From' : 'To'}</label><input id="${id}" placeholder="Station or address" role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="list-${id}" value="${esc(picked[id]?.name)}" enterkeyhint="${id === 'from' ? 'next' : 'search'}">
      ${id === 'from' ? `<button type="button" class="icon" id="near" aria-label="Use the station nearest to me">${icon('pin')}</button>` : ''}<ul class="list" id="list-${id}" role="listbox" hidden></ul></div>`).join('')}
    <button type="button" id="swap" class="icon" aria-label="Swap the two stations">${icon('swap')}</button><i class="rail" aria-hidden="true"></i>
  </div>
  <fieldset class="seg"><legend class="hide">When</legend>${[['now', 'Leave now'], ['leave', 'Leave at'], ['arrive', 'Arrive by']].map(([v, t]) => `<label><input type="radio" name="mode" value="${v}" ${whenMode === v ? 'checked' : ''}><span>${t}</span></label>`).join('')}</fieldset>
  <div class="fold ${whenMode === 'now' ? '' : 'open'}" id="whenbox"><div><label class="hide" for="when">Date and time</label><input type="datetime-local" id="when" value="${whenValue || berlinNow()}"></div></div>
  ${ticketPick()}<p class="fine hint" data-hint>${ticketSay()}</p>
  <button class="btn main" id="find"><span>Find trains</span></button><p class="error" id="formerr" role="alert"></p></form>`;

function drawHome() {
  $('#head').innerHTML = `<div class="hero"><div class="say1"><h1><span>Will you</span> <span>make the</span> <span class="wide">connection?</span></h1><p>Odds for every change, based on how German trains really ran. Then live, minute by minute.</p></div>${form()}</div>${tracks()}`;
  wireForm();
  const up = trips.filter(t => ms(t.legs.at(-1).to.sched) > Date.now()).sort(byTime), recent = store.get('recent', []);
  $('#main').innerHTML = (up.length ? `<section><h2>Your next trip</h2>${savedCard(up[0])}</section>` : '')
    + (recent.length ? `<section><h2>Search again</h2><div class="chips">${recent.map((r, i) => `<button class="chip" data-recent="${i}">${esc(r.from.name)} ${icon('later')} ${esc(r.to.name)}</button>`).join('')}</div></section>` : '');
}
/* Two trains and one traveller changing between them, over and over */
const tracks = () => `<svg class="tracks" viewBox="0 0 1200 170" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><g class="lines"><path d="M-20 50H1220M-20 120H1220M760 50l70 70M250 120l70-70"/><path class="deck" d="M470 85H730"/></g>
  <g class="t1"><rect x="-262" y="37" width="250" height="26" rx="13"/><path d="M-240 50h196" /></g><g class="t2"><rect x="475" y="107" width="250" height="26" rx="13"/><path d="M497 120h196"/></g><circle class="me" cx="600" cy="50" r="9"/></svg>`;

function wireForm() {
  picker('from'); picker('to');
  $('#swap').onclick = () => { [picked.from, picked.to] = [picked.to, picked.from]; for (const id of ['from', 'to']) { $('#' + id).value = picked[id]?.name ?? ''; } if (!still.matches) $('#swap svg').animate([{rotate: '0deg'}, {rotate: '180deg'}], {duration: 380, easing: 'cubic-bezier(.3,1.4,.5,1)'}); };
  $('#near').onclick = () => {
    const say = t => $('#formerr').textContent = t;
    if (!navigator.geolocation || !isSecureContext) return say('Your browser only shares the location on a secure (https) page.');
    say('Looking for the nearest station…');
    navigator.geolocation.getCurrentPosition(async p => {
      try { const [s] = await api(`/api/nearest?lat=${p.coords.latitude}&lon=${p.coords.longitude}`); if (!s) return say('No station near you in Germany.'); picked.from = s; $('#from').value = s.name; say(''); } catch (e) { say(e.message); }
    }, () => say('Your location is not available. Please type the station.'), {timeout: 9000, maximumAge: 12e4});
  };
  $$('[name=mode]').forEach(r => r.onchange = () => { whenMode = r.value; $('#whenbox').classList.toggle('open', whenMode !== 'now'); if (whenMode !== 'now' && !whenValue) $('#when').value = berlinNow(); });
  $('#when').onchange = e => whenValue = e.target.value;
  $('#form').onsubmit = async e => {
    e.preventDefault(); $('#formerr').textContent = '';
    for (const id of ['from', 'to']) if (!picked[id] && $('#' + id).value.trim().length > 1) {
      const typed = encodeURIComponent($('#' + id).value.trim()), [hit] = await api('/api/stations?q=' + typed).then(h => h.length ? h : api('/api/places?q=' + typed)).catch(() => []);
      if (hit) { picked[id] = hit; $('#' + id).value = hit.name; }
    }
    if (!picked.from || !picked.to) return $('#formerr').textContent = 'Pick both places from the list.';
    if (picked.from.id === picked.to.id) return $('#formerr').textContent = 'Start and destination are the same.';
    search();
  };
}
/* Phones: the keyboard covers the lower half of the page without the page knowing. So the field you type in moves to the top,
   and its suggestions only get the space that is left above the keyboard (visualViewport is the part you really see) */
const touch = matchMedia('(pointer:coarse)'), eye = window.visualViewport;
const fitList = list => { const seen = eye ? eye.offsetTop + eye.height : innerHeight; list.style.maxHeight = touch.matches ? `${Math.max(120, seen - list.getBoundingClientRect().top - 10)}px` : ''; };
function makeRoom(input, list) {
  if (touch.matches && document.activeElement === input) { const gap = input.closest('.field').getBoundingClientRect().top - (eye?.offsetTop ?? 0) - 10; if (Math.abs(gap) > 4) scrollBy({top: gap, behavior: 'instant'}); }
  fitList(list);
}
function picker(id) {
  const input = $('#' + id), list = $('#list-' + id), room = () => makeRoom(input, list);
  let hits = [], spots = [], at = -1, wait, later, seq = 0;
  const all = () => [...hits, ...spots];
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); at = -1; };
  const choose = s => { picked[id] = s; input.value = s.name; close(); if (id === 'from' && !picked.to) $('#to').focus(); };
  const mark = (name, q) => { const i = name.toLowerCase().indexOf(q.toLowerCase()); return i < 0 ? esc(name) : esc(name.slice(0, i)) + `<b>${esc(name.slice(i, i + q.length))}</b>` + esc(name.slice(i + q.length)); };
  const draw = () => {
    list.innerHTML = all().map((s, i) => `<li role="option" id="${id}-${i}" aria-selected="${i === at}" data-i="${i}" class="${s.kind ? 'spot' : ''}" style="--n:${i}">${s.kind ? icon('pin') : ''}<span>${mark(s.name, input.value.trim())}</span></li>`).join('');
    list.hidden = !all().length; room(); input.setAttribute('aria-expanded', String(!!all().length)); if (at >= 0) input.setAttribute('aria-activedescendant', `${id}-${at}`);
  };
  input.onfocus = () => { input.select(); if (touch.matches) { document.body.classList.add('typing'); room(); eye?.addEventListener('resize', room); eye?.addEventListener('scroll', limit); } };
  const limit = () => fitList(list);
  input.oninput = () => {
    delete picked[id]; clearTimeout(wait); clearTimeout(later); spots = [];
    const typed = input.value.trim(), mineNow = () => !picked[id] && input.isConnected && input.value.trim() === typed;
    if (typed.length < 2) return close();
    // Addresses come from an outside service, so only ask once the typing pauses and it does not look like a station
    if (typed.length >= 5) later = setTimeout(async () => { if (hits[0]?.name.toLowerCase() === typed.toLowerCase()) return; try { const p = await api('/api/places?q=' + encodeURIComponent(typed)); if (mineNow()) { spots = p.filter(x => !hits.some(h => h.name === x.name)); hits = hits.slice(0, p.length ? 5 : 8); if (at < 0) at = 0; draw(); } } catch {} }, 450);
    wait = setTimeout(async () => { const n = ++seq; try { const h = await api('/api/stations?q=' + encodeURIComponent(input.value.trim())); if (n === seq && !picked[id] && input.isConnected) { hits = h; at = 0; draw(); } } catch {} }, 110);
  };
  input.onkeydown = e => {
    if (list.hidden) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { const n = all().length; at = (at + (e.key === 'ArrowDown' ? 1 : -1) + n) % n; draw(); e.preventDefault(); }
    if (e.key === 'Enter') { choose(all()[Math.max(at, 0)]); e.preventDefault(); }
    if (e.key === 'Escape') close();
  };
  input.onblur = () => { eye?.removeEventListener('resize', room); eye?.removeEventListener('scroll', limit);
    setTimeout(() => { close(); if (!document.activeElement?.closest('.field')) document.body.classList.remove('typing'); }, 150); };
  list.onmousedown = e => { const li = e.target.closest('li'); if (li) { e.preventDefault(); choose(all()[li.dataset.i]); } };
}

let looking = null;
function search() {
  store.set('last', {from: picked.from, to: picked.to});
  store.set('recent', [{from: picked.from, to: picked.to}, ...store.get('recent', []).filter(r => r.from.id !== picked.from.id || r.to.id !== picked.to.id)].slice(0, 5));
  const q = new URLSearchParams({from: picked.from.id, to: picked.to.id, arrive: String(whenMode === 'arrive')});
  if (whenMode !== 'now') q.set('when', $('#when')?.value || whenValue || berlinNow());
  Object.assign(S, {query: q, names: [picked.from.name, picked.to.name], found: [], next: null, previous: null, sort: 'time', error: '', loading: true, scroll: 0});
  go('#/results'); load();
}
async function load(cursor, side = 'next') {
  looking?.abort(); const ctl = looking = new AbortController(), q = new URLSearchParams(S.query); q.set('ticket', mine.ticket); if (cursor) q.set('cursor', cursor);
  S.loading = true; S.error = '';
  try {
    const d = await api('/api/search?' + q, null, ctl.signal), seen = new Set(S.found.map(t => keyOf(t.legs)));
    S.found.push(...d.trips.filter(t => !seen.has(keyOf(t.legs)))); S.found.sort(byTime);
    if (!cursor) { S.next = d.next; S.previous = d.previous; } else S[side] = d[side];
  } catch (e) { if (e.name === 'AbortError') return; S.error = e.message; }
  S.loading = false; if (S.view === 'results') drawResults();
}
const byTime = (a, b) => ms(a.legs[0].from.sched) - ms(b.legs[0].from.sched);
const length = t => mins(t.legs.at(-1).to.sched, t.legs[0].from.sched);

function drawResults() {
  if (!S.query) return go('#/');
  const w = S.query.get('when');
  $('#head').innerHTML = `<div class="mini-head"><a class="icon" href="#/" aria-label="Change the search">${icon('back')}</a><div><h1>${esc(S.names[0])} <span class="to">${icon('later')}</span> ${esc(S.names[1])}</h1><p>${S.query.get('arrive') === 'true' ? 'Arrive by' : 'Leave'} ${w ? `${day(w)}, ${w.slice(11, 16)}` : 'now'}</p></div></div>${S.loading ? '<div class="busy" role="progressbar" aria-label="Looking for trains"><i></i></div>' : ''}`;
  const list = [...S.found].sort(S.sort === 'safe' ? (a, b) => odds(b).rank - odds(a).rank || byTime(a, b) : S.sort === 'fast' ? (a, b) => length(a) - length(b) || byTime(a, b) : byTime);
  const best = list.length > 2 ? Math.max(...list.map(t => odds(t).rank)) : 2, fast = list.length > 2 ? Math.min(...list.map(length)) : 0;
  const fresh = !$('.results');
  $('#main').innerHTML = `<div class="results ${fresh ? 'fresh' : ''}">
    <div class="mine">${ticketPick()}${mine.ticket === 'any' ? '' : `<p class="fine">${ticketSay()}</p>`}</div>
    ${S.found.length > 1 ? `<fieldset class="seg small"><legend class="hide">Sort by</legend>${[['time', 'By time'], ['safe', 'Safest first'], ['fast', 'Fastest first']].map(([v, t]) => `<label><input type="radio" name="sort" value="${v}" ${S.sort === v ? 'checked' : ''}><span>${t}</span></label>`).join('')}</fieldset>` : ''}
    ${S.error ? `<p class="note" role="alert">${esc(S.error)} <button class="link" data-act="again">Try again</button></p>` : ''}
    ${S.previous && S.found.length && S.sort === 'time' ? '<button class="btn quiet more" data-act="previous">Earlier trains</button>' : ''}
    ${list.map((t, i) => card(t, i, [odds(t).rank === best && 'Safest', length(t) === fast && 'Fastest'].filter(Boolean))).join('')}
    ${S.loading && !S.found.length ? '<div class="ghost"></div><div class="ghost"></div><div class="ghost"></div>' : ''}
    ${!S.loading && !S.error && !S.found.length ? `<p class="note">${mine.ticket === 'any' ? 'No trains found for this time. Try another time.' : `No trains found that a ${TICKETS[mine.ticket]} covers. <button class="link" data-act="anyticket">Show all trains</button>`}</p>${S.next ? '<button class="btn quiet more" data-act="next">Look later</button>' : ''}` : ''}
    ${S.next && S.found.length && S.sort === 'time' ? '<button class="btn quiet more" data-act="next">Later trains</button>' : ''}</div>`;
  $$('[name=sort]').forEach(r => r.onchange = () => { S.sort = r.value; const paint = () => drawResults(); document.startViewTransition && !still.matches ? document.startViewTransition(paint) : paint(); });
}
function card(t, i, tags) {
  const a = t.legs[0], b = t.legs.at(-1), o = odds(t), n = t.legs.length - 1, k = 'c' + keyOf(t.legs).replace(/[^a-z0-9]/gi, '').slice(-60);
  const crowd = t.legs.reduce((s, l) => Math.max(s, l.week?.busy ?? 0), 0), shaky = Math.max(...t.legs.map(l => l.cancelRisk ?? 0)) >= .15;
  return `<a class="card trip" href="#/trip/${pack(t.legs.map(slim))}" data-found="${S.found.indexOf(t)}" style="--n:${i};view-transition-name:${k}">
    <div class="top"><div class="times">${clock(a.from, 'big')}<i></i>${clock(b.to, 'big')}</div>${verdict(o)}</div>
    ${strip(t)}
    <div class="sub"><span>${mins(a.from.sched, Date.now()) > 0 && mins(a.from.sched, Date.now()) < 90 ? `in ${left(a.from.real)} min` : day(a.from.sched)}, ${span(length(t))}, ${n ? `${n} change${n > 1 ? 's' : ''}` : 'direct'}${plat(a.from) ? `, ${a.from.track || a.from.usual.plan ? '' : 'usually '}platform ${esc(plat(a.from))}` : ''}</span><span class="${o.tone}t">${esc(o.say)}</span></div>
    ${walks(t)}
    ${tags.length || a.startsHere || crowd || shaky ? `<div class="tags">${tags.map(x => `<b>${x}</b>`).join('')}${a.startsHere ? '<span>First train starts here</span>' : ''}${crowd ? `<span>${icon('people')}Busy on ${crowd} of 7 days</span>` : ''}${shaky ? '<span>Higher risk of cancellation</span>' : ''}</div>` : ''}</a>`;
}

/* ---------- saved trips ---------- */
function savedCard(t) {
  const a = t.legs[0].from, b = t.legs.at(-1).to, last = store.get('snap:' + t.id, null), wait = left(a.sched), over = ms(b.sched) < Date.now() - 36e5;
  const d = last && last.legs.length === t.legs.length ? last : {legs: t.legs.map((l, i) => ({...l, from: {...l.from, real: l.from.sched}, to: {...l.to, real: l.to.sched}}))};
  return `<article class="card saved ${over ? 'over' : ''}"><a href="#/trip/${pack(t.legs)}"><div class="top"><div><h3>${esc(a.name)} ${icon('later')} ${esc(b.name)}</h3><p>${day(a.sched)}, ${fmt(a.sched)} – ${fmt(b.sched)}${wait > 0 && wait < 1440 ? `. Leaves in ${span(wait)}` : wait <= 0 && !over ? '. Under way' : ''}</p></div>${last && !over ? verdict(odds(last)) : ''}</div>${strip(d, Date.now())}</a>
    <button class="icon bin" data-del="${t.id}" aria-label="Remove this trip">${icon('bin')}</button></article>`;
}
function drawTrips() {
  trips.sort(byTime);
  const up = trips.filter(t => ms(t.legs.at(-1).to.sched) > Date.now() - 36e5), old = trips.filter(t => !up.includes(t)).reverse();
  $('#head').innerHTML = '<div class="mini-head"><div><h1>My trips</h1><p>Saved on this device only</p></div></div>';
  $('#main').innerHTML = `<div class="saves">${up.map(savedCard).join('') || '<p class="note">No trips saved yet. Open a trip and choose “Follow this trip”. <a href="#/">Search for trains</a></p>'}${old.length ? `<h2>Past trips</h2>${old.map(savedCard).join('')}` : ''}</div>`;
}

/* ---------- one trip ---------- */
const EVERY = 60000;
function openTrip(arg) {
  let legs; try { legs = unpack(arg); if (!legs.length) throw 0; } catch { $('#head').innerHTML = '<div class="mini-head"><div><h1>This link does not work</h1></div></div>'; $('#main').innerHTML = '<p class="note">The trip link is incomplete. <a href="#/">Search for trains</a></p>'; return; }
  const kept = trips.find(t => keyOf(t.legs) === keyOf(legs)), known = S.found.find(t => keyOf(t.legs) === keyOf(legs));
  S.cur = {legs, id: kept?.id, data: known || (kept && store.get('snap:' + kept.id, null)) || null, stale: !known, extra: {}, open: new Set(), auto: new Set(), tile: '', first: true, warned: new Set()};
  closeMap(); $('#map').innerHTML = '<button class="btn" id="showmap">Show the map</button>'; $('#signal').innerHTML = ''; $('#mapbox').hidden = false;
  document.title = `${legs[0].from.name} to ${legs.at(-1).to.name}`;
  if (S.cur.data) drawTrip(); else { $('#head').innerHTML = `<div class="mini-head"><a class="icon" href="#/" aria-label="Back">${icon('back')}</a><div><h1>${esc(legs[0].from.name)} ${icon('later')} ${esc(legs.at(-1).to.name)}</h1><p>Getting live data…</p></div></div><div class="busy"><i></i></div>`; $('#main').innerHTML = '<div class="ghost"></div><div class="ghost"></div>'; }
  refresh(); details();
}
/* Slower extras arrive one by one; each has its own place on the page */
function details() {
  const c = S.cur, body = {legs: c.legs};
  const get = (name, url) => api(url, body).then(d => { if (S.cur !== c) return; c.extra[name] = d.legs; drawTrip(); }).catch(() => { if (S.cur === c) { c.extra[name] = c.legs.map(() => null); drawTrip(); } });
  get('platform', '/api/platform'); get('boarding', '/api/boarding'); network(c); timings(c);
}
/* The next direct trains between the same two stops */
async function timings(c = S.cur) {
  c.alsoAt = Date.now();
  try { const d = await api('/api/also', {legs: c.legs, ticket: mine.ticket}); if (S.cur === c) { c.extra.also = d.legs; drawTrip(); drawAlso(); } } catch {}
}
const nexts = i => (S.cur.extra.also?.[i]?.trips ?? []).filter(t => when(t.legs[0].from) > Date.now() && ms(t.legs[0].from.sched) >= ms(S.cur.data.legs[i].from.sched));
/* Coverage for your own network, or how many networks work when none is picked */
async function network(c = S.cur) {
  const want = mine.network, had = c.extra.route, on = document.activeElement?.name, back = () => on?.startsWith('network') && $(`[name="${on}"]:checked`)?.focus({preventScroll: true}); c.asking = true;
  if (had) { drawTrip(); drawSignal(); back(); }
  let legs, failed; try { legs = (await api('/api/route', {legs: c.legs, network: want})).legs; } catch (e) { failed = e; }
  if (S.cur !== c || mine.network !== want) return;
  c.asking = false;
  if (failed) { c.extra.route = had ?? c.legs.map(() => null); if (had) { toast(failed.message); mine.network = had.find(Boolean)?.network ?? null; store.set('network', mine.network); drawSignal(); } return drawTrip(); }
  c.extra.route = legs; drawTrip(); drawSignal(); if (had) back();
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
    Object.assign(c, {data: d, stale: false, failed: false});
    if (c.id) { const t = trips.find(x => x.id === c.id); if (t) { t.legs = c.legs; store.set('trips', trips); } store.set('snap:' + c.id, d); }
    if (moved) for (const [n, u] of [['platform', '/api/platform'], ['boarding', '/api/boarding']]) api(u, {legs: c.legs}).then(x => { if (S.cur === c) { c.extra[n] = x.legs; drawTrip(); } }).catch(() => {});
    else if (!c.first) api('/api/platform', {legs: c.legs}).then(x => { if (S.cur === c) { c.extra.platform = x.legs; drawTrip(); } }).catch(() => {});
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
document.addEventListener('visibilitychange', () => { if (!document.hidden && S.cur) refresh(); });
/* Between two updates the page keeps going by itself, from the latest known times */
const follow = () => moveTrain((S.cur.data?.legs ?? []).map((l, i) => l.cancelled ? null : trainSpot(l, S.cur.extra.route?.[i])).find(Boolean));
const stage = d => d.legs.map(l => [l.from, l.to].filter(s => ms(s.real || s.sched) <= Date.now()).length).join();
const along = l => { const a = ms(l.from.real || l.from.sched), b = ms(l.to.real || l.to.sched); return Math.max(0, Math.min(1, (Date.now() - a) / Math.max(1, b - a))); };
/* The train on the line beside the text. With the list of stops open, every stop gets a mark and the train is between the right two */
function place(e, l) {
  const wire = $('.wire', e), rows = $$('.fold.open .mids li', e), w = between(l), top = wire.parentElement.getBoundingClientRect().top + wire.offsetTop, tall = Math.max(1, wire.offsetHeight);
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
const placeAll = () => { if (S.cur?.data) $$('#main .leg').forEach((e, i) => place(e, S.cur.data.legs[i])); };
const sizes = new ResizeObserver(placeAll);  // opening and closing the folds moves the stops
/* The stop it is at or heading for, estimated for this very moment */
function enRoute(l) {
  const w = l.live && !l.cancelled ? whereabouts(l) : null; if (!w) return '';
  if (w.at) return `Now at <b>${esc(w.at.name)}</b>, leaves ${fmt(w.dep)}`;
  const m = left(w.arr); return `<b>${esc(w.next.name)}</b> ${m ? `in ${span(m)}` : 'any moment now'}`;
}
setInterval(() => {
  const c = S.cur; if (!c?.data || document.hidden) return;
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
  $('#phase2').textContent = p.sub;
  const box = $('#bigstrip'), bar = strip(d, Date.now()), at = bar.match(/class="now" style="left:([\d.]+)%/)?.[1], rest = bar.replace(/<i class="now".*?<\/i>/, ''), pin = $('.now', box);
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
function crowd(w, l) {
  const tile = (value, body, alert) => ({name: 'people', label: 'Crowding', value, body: `<p>${body}</p>`, alert});
  if (l.busyNow || l.shortNow) return tile(l.busyNow ? 'Very full today' : 'Coaches missing', `${l.busyNow ? 'DB expects this train to be very full today.' : 'Coaches are missing today, so it may be fuller than usual.'}${l.busyNow && l.shortNow ? ' Coaches are missing too.' : ''}${reserve(l)}`, true);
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
function leg(l, i, d) {
  const run = riding(l), gone = ms(l.to.real) <= Date.now(), c = S.cur, mids = (l.stops || []).slice(1, -1), key = 'stops' + i, p = l.position;
  if (run && !c.auto.has(i)) { c.auto.add(i); if (mids.length <= 8) c.open.add(key); }  // on board, the next stops matter most
  const open = c.open.has(key), going = run ? enRoute(l) : '', late = p?.delay > 0 ? `<b class="${lateTone(p.delay)}t">${p.delay} min late</b>` : '<b class="goodt">On time</b>';
  const where = l.cancelled ? '<b class="badt">Cancelled</b>' : c.stale && !c.failed ? 'Getting live data…' : l.missing ? 'No live data right now' : !l.live ? 'No live data yet, using past trips'
    : p?.started ? run || gone ? late : `${late}, last seen at ${esc(p.stop)}` : p?.delay > 0 ? `${late} before it starts` : 'Not left its first station yet';
  return `<li class="leg ${l.cancelled ? 'dead' : ''} ${gone ? 'gone' : ''}" style="--n:${i};--at:${along(l)}">
    <div class="stop">${clock(l.from)}<h3>${eat(l, i, 0)}</h3>${track(l.from)}</div>
    <div class="ride"><i class="wire ${run ? 'going' : ''}" aria-hidden="true"></i><div class="body">
      <div class="top"><p class="name"><b>${esc(short(l.name))}</b>${l.headsign ? `<span>to ${esc(l.headsign)}</span>` : ''}</p>${mids.length ? `<button class="toggle" data-fold="${key}" aria-expanded="${open}" aria-controls="${key}">${mids.length} stop${mids.length > 1 ? 's' : ''}${icon('down')}</button>` : ''}</div>
      <p class="where">${where}${going ? ` <span class="go">${going}</span>` : ''}</p>
      ${gone || !nexts(i).length ? '' : `<button class="also" data-also="${i}">${icon('clock')}<span>Also at ${nexts(i).filter(t => !t.legs[0].cancelled).slice(0, 3).map(t => `<b>${fmt(t.legs[0].from.sched)}</b>`).join(', ')}</span>${icon('down')}</button>`}
      ${(l.alerts || []).map((a, k) => notice(`alert${i}-${k}`, esc(a))).join('')}${gone ? '' : fits(l)}
      ${mids.length ? `<div class="fold ${open ? 'open' : ''}" id="${key}"><div ${open ? '' : 'inert'}><ol class="mids">${mids.map((s, m) => `<li class="${s.passed ? 'done' : ''}"><div class="when">${[['arr', s.arr], ['dep', s.dep]].map(([k, t]) => t.sched || t.real ? `<p><small>${k}</small>${clock({...t, cancelled: s.cancelled})}</p>` : '').join('')}</div><div class="where-at"><span>${eat(l, i, m + 1)}</span>${track(s.dep) || (l.rail ? '<small>Platform not known</small>' : '')}</div></li>`).join('')}</ol></div></div>` : ''}
    </div></div>
    <div class="stop end">${clock(l.to)}<h3>${eat(l, i, last(l))}</h3>${track(l.to)}</div></li>`;
}
function extras(d) {
  const c = S.cur, x = c.extra;
  const sets = d.legs.map((l, i) => {
    if (l.cancelled || ms(l.to.real || l.to.sched) <= Date.now()) return '';
    const run = riding(l), list = [run ? null : getOn(l, x.platform?.[i]), l.rail ? seat(l, x.boarding?.[i], run) : null, l.rail ? past(l, l.week, d) : null, l.rail ? crowd(l.week, l) : null, coverage(x.route?.[i], i)].filter(Boolean);
    const tiles = list.map((t, k) => {
      const key = t.name + i, open = c.tile === key, cls = `tile ${t.alert ? 'alert' : ''} ${t.dim ? 'dim' : ''} ${k === list.length - 1 && k % 2 === 0 ? 'full' : ''}`, face = `${icon(t.name)}<span><small>${t.label}</small><b>${t.value}</b></span>${t.extra ?? ''}`;
      return t.body ? `<button class="${cls}" data-tile="${key}" aria-expanded="${open}" aria-controls="tile-${key}">${face}</button><div class="panel" id="tile-${key}" ${open ? '' : 'hidden'}>${t.body}</div>` : `<div class="${cls}">${face}</div>`;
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
  $('#head').innerHTML = `<div class="trip-head ${first ? 'fresh' : ''}"><div class="mini-head"><a class="icon" href="${S.query ? '#/results' : c.id ? '#/trips' : '#/'}" aria-label="Back">${icon('back')}</a><p>${esc(a.name)} ${icon('later')} ${esc(b.name)}<br><span>${day(a.sched)}, planned ${fmt(a.sched)} – ${fmt(b.sched)}</span></p></div>
    <div class="lead"><div><h1 id="phase"></h1><p id="phase2"></p></div><div class="oddsbox">${verdict(o, 'big')}<span>${esc(o.say)}<small>${esc(o.what)}</small></span></div></div>
    <div id="bigstrip"></div>
    <dl><div><dt>${over ? 'Arrival' : live ? 'Expected arrival' : 'Likely arrival'}</dt><dd>${fmt(over || live ? b.real || b.sched : eta(d.arrival.median))}</dd></div>${over ? '' : `<div><dt>9 in 10 chance by</dt><dd>${fmt(latest)}</dd></div>`}<div><dt>Trip time</dt><dd>${span(mins(b.real || b.sched, a.real || a.sched))}</dd></div></dl></div>`;
  headline();
  $('#main').innerHTML = `<div class="tools"><button class="btn ${c.id ? 'on' : 'main'}" data-act="follow">${icon('star')}<span>${c.id ? 'Following' : 'Follow this trip'}</span></button>
      <button class="btn" data-act="share">${icon('share')}Share</button><button class="btn" data-act="calendar">${icon('cal')}Calendar</button>
      ${'Notification' in window && Notification.permission === 'default' ? `<button class="btn" data-act="alerts">${icon('bell')}Alerts</button>` : ''}</div>
    <ol class="line-up ${first ? 'fresh' : ''}">${d.legs[0].walk ? hike(`Walk ${foot(d.legs[0].walk, d.legs[0].walkM)} to ${a.name}`, `Start by ${fmt(ms(a.real || a.sched) / 1000 - d.legs[0].walk * 60)}`) : ''}${d.legs.map((l, i) => (l.connection ? change(l, i, d) : '') + leg(l, i, d)).join('')}${d.legs.at(-1).after ? hike(`Walk ${foot(d.legs.at(-1).after, d.legs.at(-1).afterM)} from ${b.name}`, `There by about ${fmt(ms(b.real || b.sched) / 1000 + d.legs.at(-1).after * 60)}`) : ''}</ol>
    ${extras(d)}
    ${ms(a.real || a.sched) < Date.now() ? '' : `<div class="whole"><h2>Whole trip</h2><div class="pair"><button class="btn" data-swap="earlier" data-at="${n}">${icon('earlier')}Travel earlier</button><button class="btn" data-swap="later" data-at="0">Travel later${icon('later')}</button></div></div>`}
    <p class="stamp"><button class="icon" id="now" data-act="refresh" aria-label="Refresh">${icon('refresh')}</button><span>${d.now ? `${c.failed ? '<b class="badt">No connection.</b> Estimated from the live data of' : 'Live data from'} ${new Date(Math.min(...d.legs.map(l => l.fetched ?? d.now)) * 1000).toLocaleTimeString('de-DE')}. ${c.failed ? 'Trying again every 20 seconds.' : 'Updates every minute, estimated in between.'}` : c.failed ? '<b class="badt">Update failed.</b> Trying again every 20 seconds.' : 'Getting live data…'}</span></p>`;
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
  if (c.id) { const s = trips.find(x => x.id === c.id); s.legs = legs; store.set('trips', trips); store.del('snap:' + c.id); }
  history.replaceState(null, '', '#/trip/' + pack(legs)); route();
  toast('Trip changed', 'Undo', () => { if (old.id) { const s = trips.find(x => x.id === old.id); if (s) { s.legs = old.legs; store.set('trips', trips); } } history.replaceState(null, '', '#/trip/' + pack(old.legs)); route(); });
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
sheet.addEventListener('close', () => { sheet.food = sheet.also = null; });
sheet.addEventListener('change', e => { if (e.target.matches('[data-foodkind]')) { sheet.food.kind = e.target.value; sheet.food.all = false; drawFood(); $('[data-foodkind]:checked')?.focus({preventScroll: true}); } });
sheet.onclick = e => { if (e.target === sheet) sheet.close(); };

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
  follow: () => { const c = S.cur; if (c.id) { trips = trips.filter(t => t.id !== c.id); store.del('snap:' + c.id); c.id = null; toast('Trip removed'); } else { c.id = Date.now().toString(36); trips.push({id: c.id, legs: c.legs}); if (c.data) store.set('snap:' + c.id, c.data); toast('Saved in My trips'); } store.set('trips', trips); badge(); drawTrip(); },
  share: async () => { const url = location.href, title = document.title; try { if (navigator.share) await navigator.share({title, url}); else { await navigator.clipboard.writeText(url); toast('Link copied'); } } catch (e) { if (e.name !== 'AbortError') toast('Could not share. Copy the address of this page instead.'); } },
  calendar: () => calendar(S.cur.data), alerts: async () => { const r = await Notification.requestPermission(); toast(r === 'granted' ? 'Alerts are on while this page stays open' : 'Alerts are off'); drawTrip(); },
};
document.addEventListener('change', e => {
  const t = e.target;
  if (t.dataset.ticket !== undefined) setTicket(t.value);
  else if (t.dataset.network !== undefined) { mine.network = t.value || null; store.set('network', mine.network); if (S.cur) network(); }
});
function setTicket(v) {
  mine.ticket = v; store.set('ticket', v);
  if (S.view === 'home') { $('[data-hint]').textContent = ticketSay(); return; }
  Object.assign(S, {found: [], next: null, previous: null, error: '', loading: true}); drawResults(); $('[data-ticket]:checked')?.focus({preventScroll: true}); load();
}
document.addEventListener('click', e => {
  const q = s => e.target.closest?.(s); let b;
  if (b = q('[data-act]')) acts[b.dataset.act](b);
  else if (b = q('[data-fold]')) { const k = b.dataset.fold, open = !S.cur.open.has(k); S.cur.open[open ? 'add' : 'delete'](k); b.setAttribute('aria-expanded', open); const box = document.getElementById(b.getAttribute('aria-controls')); if (box) { box.classList.toggle('open', open); box.firstElementChild.inert = !open; } }
  else if (b = q('[data-tile]')) { const k = b.dataset.tile; S.cur.tile = S.cur.tile === k ? '' : k; $$('[data-tile]').forEach(t => { const on = t.dataset.tile === S.cur.tile, box = t.nextElementSibling; t.setAttribute('aria-expanded', on); box.hidden = !on; box.classList.toggle('pop', on); }); }
  else if (b = q('[data-also]')) openAlso(+b.dataset.also);
  else if (b = q('[data-take]')) take(+b.dataset.take);
  else if (b = q('[data-food]')) { if (sheet.open) sheet.close(); setTimeout(() => food(...b.dataset.food.split(':').map(Number))); }
  else if (b = q('[data-swap]')) swap(b.dataset.swap, +b.dataset.at);
  else if (b = q('[data-pick]')) pick(sheet.options[b.dataset.pick]);
  else if (b = q('[data-del]')) { const gone = trips.find(t => t.id === b.dataset.del); trips = trips.filter(t => t !== gone); store.set('trips', trips); badge(); const re = () => S.view === 'home' ? drawHome() : drawTrips(); re(); toast('Trip removed', 'Undo', () => { trips.push(gone); store.set('trips', trips); badge(); re(); }); }
  else if (b = q('[data-recent]')) { const r = store.get('recent', [])[b.dataset.recent]; picked.from = r.from; picked.to = r.to; whenMode = 'now'; search(); }
  else if (q('#showmap')) { if (S.cur?.extra.route) showMap(); }
  else if (q('[data-found]')) S.scroll = scrollY;
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
route();
