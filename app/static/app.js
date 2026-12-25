const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const fmt = s => s ? new Date(s).toLocaleTimeString('de-DE', {hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Berlin'}) : '';
const day = s => new Date(s).toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/Berlin'});
const pct = p => p >= .995 ? '>99%' : p < .005 ? '<1%' : Math.round(p * 100) + '%';
const tone = p => (p = Math.round(p * 100)) >= 85 ? 'good' : p >= 60 ? 'mid' : 'bad';
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d } catch { return d } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch {} },
};
let trips = store.get('trips', []), found = [], current = null, timer = null, query = null;

async function api(url, body) {
  const r = await fetch(url, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Something went wrong. Please try again.');
  return d;
}

function show(view) {
  for (const v of ['search', 'trips', 'live']) $('#view-' + v).hidden = v !== view;
  $('#tab-search').toggleAttribute('aria-current', view === 'search');
  $('#tab-trips').toggleAttribute('aria-current', view !== 'search');
  clearTimeout(timer);
  if (view !== 'live') current = null;
  if (view === 'trips') drawTrips();
}
$('#tab-search').onclick = () => show('search');
$('#tab-trips').onclick = () => show('trips');

/* station pickers */
const picked = store.get('last', {});
function picker(id) {
  const input = $('#' + id), list = $('#list-' + id);
  let hits = [], at = -1, wait, seq = 0;
  if (picked[id]) input.value = picked[id].name;
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); at = -1; };
  const choose = s => { picked[id] = s; input.value = s.name; close(); };
  const draw = () => {
    list.innerHTML = hits.map((s, i) => `<li role="option" aria-selected="${i === at}" data-i="${i}">${esc(s.name)}</li>`).join('');
    list.hidden = !hits.length; input.setAttribute('aria-expanded', String(!!hits.length));
  };
  input.oninput = () => {
    delete picked[id]; clearTimeout(wait);
    if (input.value.trim().length < 2) return close();
    wait = setTimeout(async () => {
      const n = ++seq;
      try { const h = await api('/api/stations?q=' + encodeURIComponent(input.value.trim())); if (n === seq && !picked[id]) { hits = h; at = 0; draw(); } } catch {}
    }, 120);
  };
  input.onkeydown = e => {
    if (list.hidden) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { at = (at + (e.key === 'ArrowDown' ? 1 : -1) + hits.length) % hits.length; draw(); e.preventDefault(); }
    if (e.key === 'Enter') { choose(hits[Math.max(at, 0)]); e.preventDefault(); }
    if (e.key === 'Escape') close();
  };
  input.onblur = () => setTimeout(close, 150);
  list.onmousedown = e => { const li = e.target.closest('li'); if (li) { e.preventDefault(); choose(hits[li.dataset.i]); } };
}
picker('from'); picker('to');
$('#swap').onclick = () => {
  [picked.from, picked.to] = [picked.to, picked.from];
  [$('#from').value, $('#to').value] = [$('#to').value, $('#from').value];
};

/* search */
$('#form').onsubmit = async e => {
  e.preventDefault();
  for (const id of ['from', 'to']) if (!picked[id] && $('#' + id).value.trim().length > 1) {
    const [hit] = await api('/api/stations?q=' + encodeURIComponent($('#' + id).value.trim())).catch(() => []);
    if (hit) { picked[id] = hit; $('#' + id).value = hit.name; }
  }
  if (!picked.from || !picked.to) return $('#results').innerHTML = '<p class="note">Pick both stations from the list.</p>';
  store.set('last', {from: picked.from, to: picked.to});
  query = new URLSearchParams({from: picked.from.id, to: picked.to.id, arrive: $('#arrive').value});
  if ($('#when').value) query.set('when', $('#when').value);
  found = [];
  $('#results').innerHTML = '<p class="soft">Looking for trips…</p>';
  load();
};
async function load(cursor) {
  const q = new URLSearchParams(query); if (cursor) q.set('cursor', cursor);
  try {
    const d = await api('/api/search?' + q);
    found.push(...d.trips);
    $('#results').innerHTML = (found.map((t, i) => card(t, i)).join('') || '<p class="soft">No train trips found for this time.</p>')
      + (d.next && found.length ? '<button class="quiet more" id="later">Later trips</button>' : '');
    if ($('#later')) $('#later').onclick = e => { e.target.disabled = true; e.target.textContent = 'Loading…'; load(d.next); };
  } catch (err) { $('#results').innerHTML = `<p class="note">${esc(err.message)}</p>`; }
}
$('#results').onclick = e => {
  const b = e.target.closest('[data-save]'); if (!b) return;
  const t = found[b.dataset.save], id = Date.now().toString(36);
  const slim = s => ({name: s.name, lat: s.lat, lon: s.lon, stopId: s.stopId, sched: s.sched});
  trips.push({id, legs: t.legs.map(l => ({tripId: l.tripId, name: l.name, short: l.short, rail: l.rail, walk: l.walk, from: slim(l.from), to: slim(l.to)}))});
  store.set('trips', trips); open(id);
};

function clock(s, k) {
  if (s.cancelled) return `<span><s>${fmt(s.sched)}</s> <b class="bad">off</b></span>`;
  return s.delay ? `<span>${fmt(s.sched)} <b class="${s.delay >= 6 ? 'bad' : s.delay > 0 ? 'mid' : 'good'}">${fmt(s.real)}</b></span>` : `<span>${fmt(s.sched)}</span>`;
}
const platform = s => !s.track ? '' : s.schedTrack && s.schedTrack !== s.track ? `<span class="bad">Platform ${esc(s.track)} <s>${esc(s.schedTrack)}</s></span>` : `<span class="soft">Platform ${esc(s.track)}</span>`;
const risk = r => `${pct(r.late6)} chance of 6+ min late, usually +${r.median}, 1 in 10 worse than +${r.p90}`;

function legs(t, live) {
  return t.legs.map((l, i) => {
    const c = l.connection;
    const change = c ? `<div class="change"><div class="row"><span>Change: ${c.gap} min${c.walk ? `, ${c.walk} min walk` : ''}</span><b class="${tone(c.p)}">${pct(c.p)} likely</b></div>
      <div class="bar ${tone(c.p)}"><i style="width:${c.p * 100}%"></i></div></div>` : '';
    const mids = live && l.stops?.length > 2 ? `<details data-leg="${i}"><summary>${l.stops.length - 2} ${l.stops.length === 3 ? "stop" : "stops"} on the way</summary><ul class="mids">${l.stops.slice(1, -1).map(s =>
      `<li class="${s.passed ? 'done' : ''}">${clock({...(s.arr.sched ? s.arr : s.dep), cancelled: s.cancelled})}<span>${esc(s.name)}</span>${platform(s.dep)}</li>`).join('')}</ul></details>` : '';
    const where = !live ? '' : l.cancelled ? '<b class="bad">Cancelled</b>' : l.missing ? 'No live data right now' : !l.live ? 'No live data yet'
      : l.position?.started ? `Last stop: ${esc(l.position.stop)}, ${l.position.delay > 0 ? `<b class="${l.position.delay >= 6 ? 'bad' : 'mid'}">+${l.position.delay} min</b>` : '<b class="good">on time</b>'}` : 'Not departed yet';
    return `${change}<div class="leg"><div class="stop">${clock(l.from)}<b>${esc(l.from.name)}</b>${platform(l.from)}</div>
      <div class="train"><b>${esc(l.name)}</b>${l.headsign ? ' to ' + esc(l.headsign) : ''}${l.cancelled && !live ? ' <b class="bad">Cancelled</b>' : ''}${where ? '<br>' + where : ''}
      ${l.rail && !l.cancelled ? `<br>Arrival: ${risk(l.arrRisk)}` : ''}${l.known === false ? '<br>Little history for this train, so this is a rough guess' : ''}
      ${(l.alerts || []).map(a => `<br>${esc(a)}`).join('')}</div>${mids}
      <div class="stop">${clock(l.to)}<b>${esc(l.to.name)}</b>${platform(l.to)}</div></div>`;
  }).join('');
}
const overall = t => t.legs.length > 1 ? `<div class="odds ${tone(t.ok)}">${pct(t.ok)}<small>all changes work</small></div>`
  : t.ok === 0 ? '<div class="odds bad">Cancelled</div>' : `<div class="odds ${tone(1 - t.arrival.late6)}">${pct(1 - t.arrival.late6)}<small>on time (under 6 min)</small></div>`;
function card(t, i) {
  const a = t.legs[0].from, b = t.legs.at(-1).to, m = Math.round((new Date(b.sched) - new Date(a.sched)) / 6e4);
  return `<article class="card"><div class="row"><div><div class="time">${fmt(a.sched)} – ${fmt(b.sched)}</div>
    <div class="soft">${day(a.sched)} · ${Math.floor(m / 60)} h ${m % 60} min · ${t.legs.map(l => esc(l.name.replace(/ \(.*/, ''))).join(' → ')}</div></div>${overall(t)}</div>
    <details><summary>Details</summary>${legs(t)}</details>
    <div class="actions"><button class="quiet" data-save="${i}">Save and follow</button></div></article>`;
}

/* saved trips */
function drawTrips() {
  trips.sort((a, b) => a.legs[0].from.sched < b.legs[0].from.sched ? -1 : 1);
  $('#trips').innerHTML = trips.map(t => { const a = t.legs[0].from, b = t.legs.at(-1).to;
    return `<article class="card"><h2>${esc(a.name)} to ${esc(b.name)}</h2><div class="soft">${day(a.sched)}, ${fmt(a.sched)} – ${fmt(b.sched)}</div>
    <div class="actions"><button class="primary" data-open="${t.id}">Follow live</button><button data-del="${t.id}">Remove</button></div></article>` }).join('')
    || '<p class="soft">No saved trips. Search for one, then choose “Save and follow”.</p>';
}
$('#trips').onclick = e => {
  const o = e.target.dataset.open, d = e.target.dataset.del;
  if (o) open(o);
  if (d) { trips = trips.filter(t => t.id !== d); store.set('trips', trips); drawTrips(); }
};

/* live */
const EVERY = 60000;
let last = null;
function open(id) { show('live'); current = id; last = null; $('#live').innerHTML = '<p class="soft">Getting live data…</p>'; refresh(); }
async function refresh() {
  clearTimeout(timer);
  const id = current, t = trips.find(x => x.id === id); if (!t) return;
  try {
    const d = await api('/api/live', {legs: t.legs});
    if (current !== id) return;
    d.legs.forEach((l, i) => t.legs[i].tripId = l.tripId); store.set('trips', trips);
    warn(last, d); last = d; drawLive(d);
  } catch (err) {
    if (current !== id) return;
    if (last) $('#stamp').innerHTML = '<span class="bad">Update failed. Trying again in a minute.</span>';
    else $('#live').innerHTML = `<p class="note">${esc(err.message)}</p>`;
  }
  if (current === id) timer = setTimeout(refresh, EVERY);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden && current) refresh(); });

function drawLive(d) {
  const opened = [...document.querySelectorAll('#live details[open]')].map(x => x.dataset.leg);
  const a = d.legs[0].from, b = d.legs.at(-1).to, fresh = Math.min(...d.legs.map(l => l.fetched ?? d.now));
  const eta = new Date(+new Date(b.sched) + Math.max(d.arrival.median, 0) * 6e4);
  $('#live').innerHTML = `<article class="card"><div class="row"><div><h2>${esc(a.name)} to ${esc(b.name)}</h2><div class="soft">${day(a.sched)}</div></div>${overall(d)}</div>
    <p class="hero">Likely arrival ${fmt(eta)}</p><div class="soft">${d.legs.length > 1 ? 'If every change works. ' : ''}Planned ${fmt(b.sched)}, 9 in 10 chance by ${fmt(new Date(+new Date(b.sched) + d.arrival.p90 * 6e4))}</div>
    ${legs(d, true)}<div class="actions"><button id="now">Refresh</button>${'Notification' in window && Notification.permission === 'default' ? '<button id="bell">Turn on alerts</button>' : ''}</div>
    <p class="soft" id="stamp">Live data from ${new Date(fresh * 1000).toLocaleTimeString('de-DE')}. Updates every minute while this page is open.</p></article>`;
  for (const i of opened) document.querySelector(`#live details[data-leg="${i}"]`)?.setAttribute('open', '');
  $('#now').onclick = refresh;
  if ($('#bell')) $('#bell').onclick = async () => { await Notification.requestPermission(); drawLive(d); };
}
function warn(old, d) {
  if (!old || !('Notification' in window) || Notification.permission !== 'granted') return;
  const say = [];
  d.legs.forEach((l, i) => { const o = old.legs[i]; if (!o) return;
    if (l.cancelled && !o.cancelled) say.push(`${l.name} is cancelled`);
    if (l.from.track && o.from.track && l.from.track !== o.from.track) say.push(`${l.name} now leaves from platform ${l.from.track}`);
    if (l.connection && l.connection.p < .5 && o.connection.p >= .5) say.push(`Change to ${l.name} is at risk (${pct(l.connection.p)})`);
  });
  if (say.length) navigator.serviceWorker?.ready.then(r => r.showNotification('Your trip', {body: say.join('\n'), icon: 'icon.svg', tag: 'trip'}));
}
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
