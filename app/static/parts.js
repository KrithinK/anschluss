// Small building blocks: formatting, icons and the visual pieces of a trip. All return HTML strings.
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const TZ = 'Europe/Berlin';
const time = new Intl.DateTimeFormat('de-DE', {hour: '2-digit', minute: '2-digit', timeZone: TZ});
const date = new Intl.DateTimeFormat('en-GB', {weekday: 'short', day: 'numeric', month: 'short', timeZone: TZ});
export const ms = s => typeof s !== 'number' ? +new Date(s) : s > 1e11 ? s : s * 1000;  // ISO text, seconds or milliseconds
export const fmt = s => s ? time.format(ms(s)) : '';
export const day = s => { const d = date.format(ms(s)); return d === date.format(Date.now()) ? 'Today' : d === date.format(Date.now() + 864e5) ? 'Tomorrow' : d; };
export const mins = (a, b) => Math.round((ms(a) - ms(b)) / 6e4);
/* Minutes between two clock times, so that the time on your phone plus this number is the time shown */
export const left = (t, now = Date.now()) => Math.max(0, Math.floor(ms(t) / 6e4) - Math.floor(now / 6e4));
export const span = m => m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`;
export const pct = p => p >= .995 ? '99' : p > 0 && p < .01 ? '1' : String(Math.round(p * 100));
export const tone = p => (p = Math.round(p * 100)) >= 85 ? 'good' : p >= 60 ? 'mid' : 'bad';
export const lateTone = m => m >= 15 ? 'bad' : m >= 6 ? 'mid' : 'good';
export const short = n => n.replace(/ \(.*/, '');

const I = {
  clock: 'M12 21a9 9 0 100-18 9 9 0 000 18zM12 7v5l3 2',
  food: 'M5 3v5a2.5 2.5 0 005 0V3M7.500 3v18M17 21V3c-2 1-3 4-3 8h3',
  seat: 'M7 4v9h8M7 17h10M15 13v7M7 17v3', stairs: 'M4 19h4v-4h4v-4h4V7h4', lift: 'M6 4h12v16H6zM9.5 10l2.5-3 2.5 3M9.5 14l2.5 3 2.5-3', escalator: 'M3 18h4L17 7h4M9 8V5M9 5l-2 2M9 5l2 2',
  people: 'M9 11a3 3 0 100-6 3 3 0 000 6zM3 20c0-4 2.5-6 6-6s6 2 6 6M16 5.5a3 3 0 010 5M18 14.5c2 .8 3 2.7 3 5.5', signal: 'M5 19v-3M10 19v-7M15 19V9M20 19V5',
  platform: 'M4 18h16M7 14h10V6a2 2 0 00-2-2H9a2 2 0 00-2 2zM7 10h10', stops: 'M7 4v16M7 6h.01M7 12h.01M7 18h.01M12 6h7M12 12h7M12 18h7', list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01', back: 'M15 5l-7 7 7 7', down: 'M6 9l6 6 6-6',
  walk: 'M13 5a1.5 1.5 0 100-3 1.5 1.5 0 000 3zM10 21l2-6-2.500-2.500L11 8l3 3h3M11 8L8 10v3M12 15l3 6',
  swap: 'M8 4v15M8 19l-3-3M8 19l3-3M16 20V5M16 5l-3 3M16 5l3 3', share: 'M12 15V4M12 4L8 8M12 4l4 4M5 13v6h14v-6', cal: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4', bell: 'M6 17V11a6 6 0 1112 0v6l1.5 1h-15zM10 21h4',
  pin: 'M12 21s7-6 7-11a7 7 0 10-14 0c0 5 7 11 7 11zM12 12a2 2 0 100-4 2 2 0 000 4z', bus: 'M6 17V7a3 3 0 013-3h6a3 3 0 013 3v10M5 17h14M6 11h12M8.5 14h.01M15.5 14h.01M7 17v2M17 17v2', theme: 'M20 14.5A8.5 8.5 0 119.5 4 7 7 0 0020 14.5z', warn: 'M12 4l9 16H3zM12 10v4M12 17v.5', star: 'M6 4h12v16l-6-4-6 4z', fav: 'M12 3.5l2.6 5.3 5.9.9-4.3 4.2 1 5.9-5.2-2.8-5.2 2.8 1-5.9-4.3-4.2 5.9-.9z', sync: 'M4 12a8 8 0 0113.7-5.6L20 8.5M20 4v4.5h-4.5M20 12a8 8 0 01-13.7 5.6L4 15.5M4 20v-4.5h4.5', copy: 'M9 9h10v11H9zM5 15H4a1 1 0 01-1-1V4a1 1 0 011-1h10a1 1 0 011 1v1', check: 'M5 12.5l4.5 4.5L19 7.5', download: 'M12 4v11M8 11l4 4 4-4M5 19h14', edit: 'M4 20h4l10.5-10.5-4-4L4 16v4zM13.5 6.5l4 4', settings: 'M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 01-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09a1.65 1.65 0 00-1-1.51 1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 01-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09a1.65 1.65 0 001.51-1 1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 012.83-2.83l.06.06a1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 010 4h-.09c-.66 0-1.25.4-1.51 1z', search: 'M11 19a8 8 0 100-16 8 8 0 000 16zM21 21l-4.35-4.35', plus: 'M12 5v14M5 12h14', locate: 'M12 2v3M12 19v3M2 12h3M19 12h3M12 17a5 5 0 100-10 5 5 0 000 10z', bin: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13', x: 'M6 6l12 12M18 6L6 18', refresh: 'M19 12a7 7 0 11-2-5M17 3v4h-4', earlier: 'M19 12H5M10 7l-5 5 5 5', later: 'M5 12h14M14 7l5 5-5 5',
};
export const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${I[n]}"/></svg>`;

/* Odds as a ring that fills up */
export const ring = (p, size = '') => `<span class="ring ${tone(p)} ${size}" style="--p:${p}"><svg viewBox="0 0 44 44" aria-hidden="true"><circle cx="22" cy="22" r="19"/><circle class="v" cx="22" cy="22" r="19" pathLength="1"/></svg><b>${pct(p)}<small>%</small></b></span>`;
const signed = m => `${m > 0 ? '+' : ''}${m}`;
/* The odds as a picture: a ring for the chance to catch the changes, minutes for a direct train */
export const verdict = (o, size = '') => o.off ? `<span class="lag bad ${size}">${icon('x')}</span>` : o.late == null ? ring(o.p, size) : `<span class="lag ${o.tone} ${size}"><b>${signed(o.late)}</b><small>min</small></span>`;
/* One trip next to the one you have now */
export const versus = (o, was) => !was ? '' : o.late != null && was.late != null ? o.late === was.late ? 'Same delay' : `now ${signed(was.late)} min` : o.late != null ? 'Direct, nothing to miss' : was.late != null ? 'Now direct'
  : Math.round(o.p * 100) === Math.round(was.p * 100) ? 'Same odds' : `${o.p > was.p ? 'Up' : 'Down'} from ${pct(was.p)}%`;
/* How late a trip arrives: the live figure once there is one, before that the most likely one. `worst` holds in 9 of 10 cases */
export function arrival(t, now = Date.now()) {
  const l = t.legs.at(-1), at = s => ms(s.real || s.sched), over = !!l.live && at(l.to) <= now, under = !!l.live && at(t.legs[0].from) <= now;
  const live = over || under || l.to.delay > 0, late = live ? l.to.delay : Math.max(0, t.arrival.median);
  return {over, under, live, late, worst: Math.max(late, t.arrival.p90)};
}
/* The one thing to know about a trip. With changes: the chance to catch them all. A direct train has nothing to miss, so: how late it arrives.
   `rank` sorts both kinds together: a sure trip first, then the more punctual one */
export function odds(t) {
  const n = t.legs.length - 1, a = arrival(t), rank = (n ? t.ok : 1) - a.late / 1000;
  if (t.ok === 0) { const off = t.legs.some(l => l.cancelled); return {p: 0, off: off && !n, rank: -1, tone: 'bad', say: off ? n ? 'A train is cancelled' : 'This train is cancelled' : 'A change does not work', what: 'Pick another train below'}; }
  if (!n) {
    const m = a.late, step = m <= 0 ? 0 : m < 6 ? 1 : m < 15 ? 2 : 3, known = t.legs[0].rail || a.live;
    if (a.over) return {late: m, rank, tone: lateTone(m), say: m > 0 ? 'Arrived late' : 'Arrived on time', what: `planned for ${fmt(t.legs[0].to.sched)}`};
    return {late: m, rank, tone: lateTone(m), say: !known ? 'By the timetable' : (a.live ? ['On time', 'A little late', 'Running late', 'Running very late'] : ['Likely on time', 'Likely a little late', 'Likely late', 'Likely very late'])[step],
      what: !known ? 'no past delays known for this' : a.worst > m ? `9 in 10 chance of ${a.worst} min or less` : 'unlikely to get any later'};
  }
  return {p: t.ok, rank, tone: tone(t.ok), say: {good: n > 1 ? 'Changes look safe' : 'Change looks safe', mid: n > 1 ? 'Changes could be tight' : 'Change could be tight', bad: n > 1 ? 'Changes are risky' : 'Change is risky'}[tone(t.ok)], what: n > 1 ? `chance to catch all ${n} changes` : 'chance to catch it'};
}

/* A trip drawn to scale: trains as bars, changes as gaps with a coloured dot */
export function strip(t, now) {
  const a = ms(t.legs[0].from.real || t.legs[0].from.sched), b = ms(t.legs.at(-1).to.real || t.legs.at(-1).to.sched), len = Math.max(b - a, 1);
  const at = x => ((ms(x) - a) / len * 100).toFixed(2);
  return `<div class="strip" aria-hidden="true">${t.legs.map((l, i) => { const f = l.from.real || l.from.sched, e = l.to.real || l.to.sched, w = at(e) - at(f);
    return `<i class="run ${l.cancelled ? 'off' : ''}" style="left:${at(f)}%;width:${w}%;--n:${i}"><span>${w > 13 ? esc(short(l.name)) : ''}</span></i>${l.connection ? `<i class="dot ${tone(l.connection.p)}" style="left:${(+at(f) + +at(t.legs[i - 1].to.real || t.legs[i - 1].to.sched)) / 2}%"></i>` : ''}`; }).join('')}
    ${now > a && now < b ? `<i class="now" style="left:${(now - a) / len * 100}%"></i>` : ''}</div>`;
}

/* Walks: how long and how far. Older saved trips only know the minutes */
export const far = m => m < 30 ? '' : m < 950 ? `${Math.max(50, Math.round(m / 50) * 50)} m` : `${(m / 1000).toFixed(1)} km`;
export const foot = (n, m) => `${Math.max(1, n)} min${far(m || 0) ? ` (${far(m)})` : ''}`;
/* For trips with a bus, a tram or a door at one end: all walking in one line, and where it is */
export function walks(t) {
  const a = t.legs[0], z = t.legs.at(-1), mid = t.legs.slice(1);
  if (!a.walk && !z.after && t.legs.every(l => l.rail)) return '';
  const sum = (k, last) => t.legs.reduce((s, l) => s + (l[k] || 0), 0) + (z[last] || 0), all = sum('walk', 'after');
  if (!all) return '';
  const parts = [a.walk ? `${a.walk} min to ${esc(a.from.name)}` : '', ...mid.map(l => l.walk ? `${l.walk} min ${l.from.name === t.legs[t.legs.indexOf(l) - 1].to.name ? 'changing at' : 'over to'} ${esc(l.from.name)}` : ''), z.after ? `${z.after} min at the end` : ''].filter(Boolean);
  return `<div class="walks">${icon('walk')}<p><b>Walk ${foot(all, sum('walkM', 'afterM'))}</b>${parts.length > 1 ? ' in total' : ''}<span>${parts.join(', ')}</span></p></div>`;
}

export function clock(s, cls = '') {
  if (s.cancelled) return `<span class="clock ${cls}"><s>${fmt(s.sched)}</s><em class="bad">off</em></span>`;
  return `<span class="clock ${cls}"><b data-v="${fmt(s.real || s.sched)}">${fmt(s.real || s.sched)}</b>${s.delay ? `<em class="${s.delay > 0 ? lateTone(s.delay) : 'good'}">${s.delay > 0 ? '+' : ''}${s.delay}</em>` : ''}</span>`;
}
export const plat = s => s.track || s.usual?.track;
export const track = s => !s.track ? s.usual ? `<span class="track usual" title="${s.usual.plan ? 'Planned platform' : `Platform on ${s.usual.n} of the last ${s.usual.of} runs`}">${s.usual.plan ? 'Platform' : 'Usually platform'} ${esc(s.usual.track)}</span>` : '' : s.schedTrack && s.schedTrack !== s.track ? `<span class="track moved">Platform ${esc(s.track)} <s>${esc(s.schedTrack)}</s></span>` : `<span class="track">Platform ${esc(s.track)}</span>`;

const due = s => ms(s.dep.real || s.dep.sched || s.arr.real || s.arr.sched);
const comes = s => ms(s.arr.real || s.arr.sched || s.dep.real);
/* Between which two stops a train should be, going by its latest known times, and how far along (a = b while it stops) */
export function between(l, now = Date.now()) {
  const st = l?.stops || [], end = st.length - 1;
  if (end < 1 || now < due(st[0])) return null;
  for (let a = 0, b = 1; b <= end; b++) {
    if (st[b].cancelled) continue;
    if (now < comes(st[b])) return {a, b, part: Math.max(0, now - due(st[a])) / Math.max(1, comes(st[b]) - due(st[a]))};
    if (b < end && now < due(st[b])) return {a: b, b, part: 0};
    a = b;
  }
  return null;
}
export function whereabouts(l, now = Date.now()) {
  const w = between(l, now), s = w && l.stops[w.b];
  return !w ? null : w.a === w.b ? {at: s, dep: due(s)} : {next: s, arr: comes(s)};
}
/* The same as a point on the route line: from station to station, standing still while it stops */
const lines = new WeakMap();
export function trainSpot(l, r, now = Date.now()) {
  const st = l?.stops || [];
  if (!r || st.length < 2 || now < due(st[0])) return null;
  if (!lines.has(r)) lines.set(r, r.parts.flatMap(p => p.points));
  const pts = lines.get(r), near = (s, from) => { let best = from, d = 1 / 0; for (let i = from; i < pts.length; i++) { const x = (pts[i][0] - s.dep.lon) * .65, y = pts[i][1] - s.dep.lat, q = x * x + y * y; if (q < d) { d = q; best = i; } } return best; };
  let at = 0, left = due(st[0]);
  for (const [i, s] of st.entries()) {
    if (!i || s.cancelled) continue;
    const here = i === st.length - 1 ? pts.length - 1 : near(s, at), arr = ms(s.arr.real || s.arr.sched || s.dep.real);
    if (now < arr) {
      const x = at + (here - at) * Math.max(0, now - left) / Math.max(1, arr - left), k = Math.min(Math.floor(x), pts.length - 2);
      return [0, 1].map(c => pts[k][c] + (pts[k + 1][c] - pts[k][c]) * (x - k));
    }
    if (i < st.length - 1 && now < due(s)) return pts[here];
    at = here; left = due(s);
  }
  return null;
}

/* Last seven days */
export const miniweek = w => `<span class="mini" aria-hidden="true">${w.days.map(d => `<i class="${d.state === 'ran' ? lateTone(d.delay) : d.state}" style="height:${d.state === 'ran' ? Math.max(3, Math.min(20, 3 + d.delay * .7)) : d.state === 'cancelled' ? 20 : 3}px"></i>`).join('')}</span>`;
const dayName = (d, long) => new Date(d + 'T12:00').toLocaleDateString('en-GB', long ? {weekday: 'long', day: 'numeric', month: 'long'} : {weekday: 'short'});
export function dayLine(d) {
  const n = dayName(d.date, true);
  if (d.state === 'none') return `${n}: did not run`;
  if (d.state === 'cancelled') return `${n}: cancelled (planned ${d.planned})`;
  if (d.state === 'unknown') return `${n}: no confirmed time`;
  const [h, m] = d.planned.split(':').map(Number), r = (h * 60 + m + d.delay + 1440) % 1440, real = `${String(Math.floor(r / 60)).padStart(2, '0')}:${String(r % 60).padStart(2, '0')}`;
  return `${n}: planned ${d.planned}, arrived ${real}${d.delay > 0 ? `, ${d.delay} min late` : d.delay < 0 ? `, ${-d.delay} min early` : ', on time'}${d.busy ? '. Reported very busy' : ''}${d.short ? '. Coaches missing' : ''}`;
}
export function week(w, where) {
  const top = Math.max(12, Math.min(60, w.worst ?? 0));
  return `<div class="week"><div class="plot" style="--six:${6 / top}"><span class="limit">6 min</span>${w.days.map((d, i) => { const ran = d.state === 'ran', h = ran ? Math.max(0, Math.min(1, d.delay / top)) : 0;
    return `<button class="col ${d.state}" style="--h:${h};--n:${i}" data-day="${i}" aria-label="${esc(dayLine(d))}"><span class="val">${ran ? (d.delay > 0 ? '+' : '') + d.delay : d.state === 'cancelled' ? icon('x') : '–'}</span><i class="${ran ? lateTone(d.delay) : ''}"></i></button>`; }).join('')}</div>
    <div class="days">${w.days.map(d => `<span>${dayName(d.date)}${d.busy ? icon('people') : ''}</span>`).join('')}</div>
    <p class="say" aria-live="polite">Minutes late at ${esc(where)}. Tap a day for details.</p>
    ${w.similar ? '<p class="fine">This exact train is new, so these are trains of the same line at about the same time.</p>' : ''}</div>`;
}
/* Days without a confirmed time count neither as on time nor as late */
export const weekText = w => { const n = w.ran + w.cancelled; return !n ? 'No confirmed times in the last week' : `${w.onTime} of ${n} ${w.similar ? 'similar trains' : n === 1 ? 'run' : 'runs'} on time${w.cancelled ? `, ${w.cancelled} cancelled` : ''}`; };

/* Platform drawing: the train arrives left to right, exits are marked where they are */
export function platform(b) {
  const [x0, x1] = b.train, n = 6, w = (x1 - x0) / n, lit = {rear: [0, 1], middle: [2, 3], front: [4, 5]}[b.off] || [];
  const head = b.exit != null && (b.exit > .97 || b.exit < .03);
  return `<figure class="pf"><div class="pfbox" role="img" aria-label="${b.off ? `The way out is near the ${b.off} of the arriving train` : 'Exits along the platform'}">
    <div class="cars">${Array.from({length: n}, (_, i) => `<i class="${lit.includes(i) ? 'lit' : ''} ${i === n - 1 ? 'nose' : ''}" style="left:${(x0 + i * w) * 100}%;width:${w * 100}%;--n:${i}"></i>`).join('')}</div>
    <div class="slab">${b.exits.map(e => `<span class="ex" style="left:${e.at * 100}%">${icon(e.kinds.includes('lift') ? 'lift' : e.kinds.includes('escalator') ? 'escalator' : 'stairs')}</span>`).join('')}${b.exit != null ? `<span class="way" style="left:${b.exit * 100}%"></span>` : ''}</div></div>
    <figcaption><span>Rear</span><span>${b.exit != null ? `${head ? 'Way out at the end of the platform' : b.goal === 'change' ? 'Way to your next train' : 'Way out'}` : 'Stairs and lifts'}, platform ${esc(b.track)}</span><span>Front</span></figcaption></figure>`;
}

/* Mobile coverage over time */
export const NETS = {telekom: 'Telekom', vodafone: 'Vodafone', o2: 'O2', '1und1': '1&1'};
/* What the four colours mean, for the network you picked or for all together */
export const levels = net => net ? ['No signal', 'Weak, may drop out', 'Patchy or slow', 'Good'] : ['No signal', 'Weak on most networks', 'Patchy, slow or not every network', 'Good on all networks'];
export const WHY = {edge: 'edge of the covered area', slow: 'slow in speed tests', phones: 'phones often lost signal here', tunnel: 'tunnel'};
/* The coverage was timed when the page opened. This moves its times along with the live times of the stops */
export function retime(r, l) {
  const st = l?.stops || [], n = st.length - 1;
  if (!r || n < 1 || r.stops?.length !== st.length) return r;
  const was = [], is = [], add = (a, b) => { if (!a || !b) return; const x = ms(a) / 1000, y = ms(b) / 1000; if (was.length && x <= was.at(-1)) return; was.push(x); is.push(Math.max(y, is.at(-1) ?? y)); };
  st.forEach((s, i) => { if (s.cancelled) return; if (i) add(r.stops[i].arr || r.stops[i].at, s.arr.real || s.arr.sched); if (i < n) add(r.stops[i].at, s.dep.real || s.dep.sched); });
  if (was.length < 2) return r;
  const at = t => { let k = was.findIndex(x => x >= t); if (k < 0) return Math.round(is.at(-1)); if (!k) return Math.round(is[0]); return Math.round(is[k - 1] + (is[k] - is[k - 1]) * (t - was[k - 1]) / (was[k] - was[k - 1])); };
  const move = p => ({...p, from: at(p.from), to: at(p.to)});
  return {...r, parts: r.parts.map(move), weak: r.weak.map(move)};
}
/* Where on the chart the train is now (0 to 1), the signal there and when it changes. Takes retimed coverage */
export function signalNow(r, now = Date.now()) {
  const t = now / 1000, a = r.parts[0].from, b = r.parts.at(-1).to; if (t < a || t >= b) return null;
  const runs = []; for (const p of r.parts) { const q = runs.at(-1); if (q?.level === p.level) q.to = p.to; else if (p.to > p.from) runs.push({level: p.level, from: p.from, to: p.to}); }
  const k = runs.findIndex(p => t < p.to), cur = runs[k], word = ['No signal', 'Weak', 'Patchy', 'Good'], good = cur.level === 3;
  const next = runs.slice(k + 1).find(p => p.to - p.from >= 30 && (good ? p.level >= 0 && p.level < 3 : p.level === 3)), m = next && Math.round((next.from - t) / 60), when = m ? `in ${span(m)}` : 'in a moment';
  return {x: (t - a) / (b - a), level: cur.level, text: `<b>Now: ${cur.level < 0 ? 'no data' : word[cur.level].toLowerCase()}</b>${next ? `, ${good ? word[next.level].toLowerCase() : cur.level < 0 ? 'good' : 'good again'} ${when}` : !good ? '' : runs.slice(k + 1).some(p => p.level >= 0 && p.level < 3) ? ', only very short gaps ahead' : ' for the rest of the way'}`};
}
export function signal(r, key) {
  const a = r.parts[0].from, b = r.parts.at(-1).to, len = Math.max(b - a, 1);
  return `<div class="sig" data-sig="${key}"><p class="signow"></p><div class="sigbox" tabindex="0" role="slider" aria-label="Mobile coverage along the way" aria-valuemin="0" aria-valuemax="${len}" aria-valuenow="0" aria-valuetext="">${r.parts.map(p => p.to > p.from ? `<i class="s${p.level}" style="left:${(p.from - a) / len * 100}%;width:${(p.to - p.from) / len * 100}%"></i>` : '').join('')}<em class="here" aria-hidden="true"></em><u hidden></u></div>
    <div class="sigax"><span>${fmt(a)}</span><span class="sigsay">Slide to see each point</span><span>${fmt(b)}</span></div>
    ${r.weak.length ? `<ul class="weak">${r.weak.map(w => `<li><b>${fmt(w.from) === fmt(w.to) ? fmt(w.from) : `${fmt(w.from)} – ${fmt(w.to)}`}</b> ${w.none ? 'may drop out' : 'weak'} near ${esc(w.near)}</li>`).join('')}</ul>` : '<p class="fine">No longer gaps expected.</p>'}${r.tunnel * len > 90 ? `<p class="fine">About ${Math.round(r.tunnel * len / 60)} min in tunnels, where signal can drop.</p>` : ''}</div>`;
}
export function signalText(r) {
  if (r.abroad > .5) return 'No coverage data outside Germany';
  const all = r.good > .985, len = r.parts.at(-1).to - r.parts[0].from, poor = Math.round((1 - r.good - r.abroad) * len / 60);
  return (r.network ? `${esc(NETS[r.network])}: good signal ` : 'Good signal ') + (all ? 'all the way' : `${Math.round(r.good * 100)}% of the way${poor >= 1 ? `, patchy or weak for about ${poor} min` : ''}`);
}
