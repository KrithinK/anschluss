// Connection details: the arrival of the whole trip in its own box, then one timeline where the stops come first.
// Every fact about a train is a small chip, and its chart opens below the row you tapped.
// Colours, corners and shadows come from style.css, so light and dark follow the app.

/* ---------- shared: taking the data apart ---------- */
const frag = html => { const t = document.createElement('template'); t.innerHTML = html || ''; return t.content; };
const at = s => Date.parse(s?.real || s?.sched);
const low = s => String(s ?? '').replace(/^[A-Z](?=[a-z])/, c => c.toLowerCase());
const plain = html => frag(html).textContent.trim();
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const mins = (a, b) => Math.round((a - b) / 6e4);

/* The app's own markup of a ride holds all live texts and buttons. Take it apart to place each piece freely */
function parts(l) {
  const f = frag(l.legHtml), body = f.querySelector('.body');
  const cut = (root, s) => { const e = root?.querySelector(s); if (!e) return ''; e.remove(); return e.outerHTML; };
  const fold = cut(body, '.fold'), toggle = cut(body, '.toggle'), also = cut(body, '.also'), where = cut(body, '.where'), to = body?.querySelector('.name span')?.innerHTML || '';
  cut(body, '.name'); const top = body?.querySelector('.top'); if (top && !top.textContent.trim()) top.remove();
  const [a, b] = [...f.querySelectorAll('.leg > .stop')].map(e => { const name = e.querySelector('h3')?.innerHTML || ''; for (const s of ['.clock', 'h3', '.track']) cut(e, s); return {name, rest: e.innerHTML.trim()}; });
  return {fold, toggle, also, where, to, rest: body?.innerHTML.trim() || '', a: a || {name: '', rest: ''}, b: b || {name: '', rest: ''}};
}
const inner = html => [...frag(html).children].map(e => e.innerHTML).join('');
const walkBox = html => html ? `<div class="cl-walk">${inner(html)}</div>` : '';
/* The change in the app's own words. The station already stands above and below it */
function changeAt(l) {
  const f = frag(l.changeHtml), html = s => f.querySelector(s)?.innerHTML || '', foot = f.querySelector('.foot'); foot?.remove();
  return {ring: f.querySelector('.ring')?.outerHTML || '', title: html('h3'), say: html('p'), foot: foot?.innerHTML || '', pair: f.querySelector('.pair')?.outerHTML || ''};
}
const raw = (ctx, kind, l) => ctx.c.extra?.[kind]?.[l.i] || null;
const mood = t => `${t.alert ? 'cl-alert' : ''} ${t.dim ? 'cl-dim' : ''}`;

/* ---------- shared: small marks for the closed state, one shape per fact ---------- */
const mark = (cls, html, style = '') => `<span class="cl-m cl-m-${cls}" aria-hidden="true" ${style ? `style="${style}"` : ''}>${html}</span>`;
const WORD = ['', 'Low', 'Medium', 'High', 'Very high'];
/* Crowding as four dots, from empty to packed */
const dots = n => `<span class="cl-dots cl-lv${n}" aria-hidden="true">${[1, 2, 3, 4].map(i => `<i class="${i <= n ? 'on' : ''}"></i>`).join('')}</span>`;
function crowd(l, t) {
  const n = l.leg.occupancy?.second; if (n >= 1 && n <= 4) return n;
  const v = plain(t?.value).toLowerCase(); return /^(very|extreme)/.test(v) ? 4 : /^high/.test(v) ? 3 : /^medium/.test(v) ? 2 : /^low/.test(v) ? 1 : 0;
}
/* The coach to be in, the train runs to the right */
const LIT = {rear: [0, 1], middle: [2, 3], front: [4, 5]};
function coaches(ctx, l, t) {
  const b = raw(ctx, 'boarding', l), lit = b && LIT[/board/i.test(t.label) ? b.part : b.off] || [];
  return mark('train', [0, 1, 2, 3, 4, 5].map(i => `<i class="${lit.includes(i) ? 'on' : ''}"></i>`).join(''));
}
const hasWeek = l => { const w = l.leg.week; return !!w?.days?.length && w.ran + w.cancelled > 0; };
function week(ctx, l) {
  const w = l.leg.week, top = Math.max(12, Math.min(60, w.worst || 0));
  return mark('week', w.days.map(d => `<i class="${d.state === 'ran' ? ctx.helpers.lateTone(d.delay) : d.state === 'cancelled' ? 'cl-x' : 'cl-none'}" style="--h:${d.state === 'ran' ? clamp(d.delay / top, .16, 1).toFixed(2) : d.state === 'cancelled' ? 1 : .16}"></i>`).join(''));
}
const late = (r, top = Math.max(15, Math.ceil(r.p90 / 15) * 15)) => { const x = m => (clamp(m / top, 0, 1) * 100).toFixed(1); return {top, mid: Math.max(0, r.median), p: x(r.p90), m: x(Math.max(0, r.median))}; };
const spread = (ctx, r) => { const q = late(r); return mark('late', `<i class="${ctx.helpers.lateTone(q.mid)}"></i><u></u>`, `--p:${q.p}%;--m:${q.m}%`); };
function wave(r) {
  const a = r?.parts?.[0]?.from, b = r?.parts?.at(-1)?.to; if (!(b > a)) return mark('wave', '');
  const runs = []; for (const p of r.parts) { const q = runs.at(-1); if (q?.level === p.level) q.to = p.to; else runs.push({...p}); }
  return mark('wave', runs.map(p => `<i class="s${p.level}" style="left:${((p.from - a) / (b - a) * 100).toFixed(1)}%;width:${((p.to - p.from) / (b - a) * 100).toFixed(1)}%"></i>`).join(''));
}
const stay = w => mark('stay', '<i></i>', `--w:${w > 0 ? clamp(w / 15 * 100, 14, 100).toFixed(0) : 0}%`);

/* ---------- shared: charts for the open state. Where the app has one you can touch, that one is used ---------- */
const pic = (cls, html, style = '') => `<div class="cl-pic ${cls}" aria-hidden="true" ${style ? `style="${style}"` : ''}>${html}</div>`;
const axis = (...x) => `<span class="cl-ax">${x.map(s => `<span>${s}</span>`).join('')}</span>`;
/* How long the train stands at the platform before it leaves, one box per minute (or per five) */
function dwell(ctx, l) {
  const r = raw(ctx, 'platform', l); if (!(r?.wait > 0)) return '';
  const n = [10, 20, 30, 60].find(x => r.wait <= x) || r.wait;
  return pic('cl-dwell', `<span class="cl-bed"><i></i></span>${axis(`${n} min before`, `Leaves ${ctx.helpers.fmt(at(l.leg.from))}`)}`, `--w:${(Math.min(1, r.wait / n) * 100).toFixed(1)}%;--n:${n <= 10 ? n : n / 5}`);
}
/* The bar holds 9 in 10 trains, the pin is the likely minute */
function outlook(ctx, r, from, to) {
  if (!(r?.p90 >= 0)) return ''; const q = late(r);
  return pic('cl-look', `<span class="cl-bed"><i class="${ctx.helpers.lateTone(q.mid)}"></i><u></u><b class="${q.m > 70 ? 'cl-flip' : ''}">${q.mid > 0 ? `+${q.mid} min likely` : 'On time likely'}</b></span>${axis(from || 'On time', to || `+${q.top} min`)}`, `--p:${q.p}%;--m:${q.m}%`);
}
function classes(l, n) {
  const one = l.leg.occupancy?.first, row = (k, name) => `<span class="cl-class"><span>${name}</span>${dots(k)}<b>${WORD[k]}</b></span>`;
  return n ? pic('cl-classes', row(n, '2nd class') + (one >= 1 && one <= 4 ? row(one, '1st class') : '')) : '';
}
/* Whether the sources agree on this departure, and what each one says */
function agree(l) {
  const on = ['bahn', 'transitous', 'db'].map(k => l.leg.sources?.[k]).filter(x => x?.from && x.on !== false).map(x => x.from), delays = on.map(f => f.delay).filter(x => x != null), tracks = new Set(on.map(f => f.track).filter(Boolean));
  if (on.length < 2) return {text: on.length ? 'Only one source' : 'No source'};
  const apart = delays.length > 1 && Math.max(...delays) - Math.min(...delays) >= 3;
  return tracks.size > 1 || apart ? {text: tracks.size > 1 ? apart ? 'Delay and platform differ' : 'Platforms differ' : `Delays differ by ${Math.max(...delays) - Math.min(...delays)} min`, off: true} : {text: 'They agree', ok: true};
}
function sources(ctx, l) {
  const {esc} = ctx.helpers, s = l.leg.sources; if (!s) return '';
  const row = (name, x) => { const f = x?.from, off = !f || x.on === false; return `<span class="cl-srow ${off ? 'cl-off' : ''}"><b>${name}</b><span>${off ? 'Not used' : f.delay == null ? 'No live time' : f.delay > 0 ? `+${f.delay} min` : 'On time'}</span><span>${!off && (f.track || f.schedTrack) ? `Pl. ${esc(f.track || f.schedTrack)}` : '–'}</span></span>`; };
  return pic('cl-srcs', row('bahn.de', s.bahn) + row('Transitous', s.transitous) + row('DB Timetables', s.db));
}

/* ---------- shared: the facts of one train. `value` is a phrase, `sm` the mark, `big` the chart ---------- */
function answers(ctx, l) {
  const esc = ctx.helpers.esc;
  return l.tiles.map(t => {
    const v = plain(t.value), a = {t, id: `${t.name}${l.i}`, label: t.label, value: t.value, sm: mark('icon', ctx.helpers.icon(t.name)), big: ''};
    if (t.dim) return {...a, sm: mark('wait', '')};
    if (t.name === 'platform') { const w = raw(ctx, 'platform', l)?.wait; Object.assign(a, {label: 'At platform', sm: stay(w), big: dwell(ctx, l), ...(w > 0 && !t.alert ? {value: `${w} min before`} : {value: esc(v.replace(/^From about /, 'About '))})}); }
    if (t.name === 'seat') a.sm = coaches(ctx, l, t);
    if (t.name === 'cal') { const r = l.leg.arrRisk; if (hasWeek(l)) a.sm = week(ctx, l); else if (r?.p90 >= 0) Object.assign(a, {label: 'Delay forecast', value: r.median > 0 ? `+${r.median} min likely` : 'On time likely', sm: spread(ctx, r), big: `${outlook(ctx, r)}<p class="cl-note">9 in 10 trains end inside the bar.</p>`}); }
    if (t.name === 'people') { const n = crowd(l, t); Object.assign(a, {sm: dots(n), big: classes(l, n)}); }
    if (t.name === 'signal') a.sm = wave(raw(ctx, 'route', l));
    if (t.name === 'list') { const s = agree(l); Object.assign(a, {value: s.text, sm: mark(`icon ${s.off ? 'cl-m-off' : s.ok ? 'cl-m-ok' : ''}`, ctx.helpers.icon(s.off ? 'warn' : s.ok ? 'check' : 'list')), big: sources(ctx, l)}); }
    return a;
  });
}

/* Any number of facts can be open. The app keeps that in layoutState, so it survives every update of the page */
const KEY = 'clOpen_';
const isOpen = (ctx, id) => !!ctx.c.layoutState?.[KEY + id];
let moving = '';  // only what was tapped just now moves, not everything on every update
const opens = (id, open) => `type="button" data-layout-toggle="${KEY + id}" data-cl-key="${id}" aria-expanded="${open}"${open ? ` aria-controls="cl-${id}"` : ''}`;
const panel = (id, html) => `<div class="cl-panel panel ${moving === id ? 'pop' : ''}" id="cl-${id}">${html}</div>`;
const inside = a => `${a.big}${a.t.body || ''}`;
/* One fact, closed. Without details it is not a button */
const face = (a, open, cls, html) => a.t.body
  ? `<button ${opens(a.id, open)} class="${cls} ${mood(a.t)}" data-cl-say="${a.id}">${html}</button>`
  : `<div class="${cls} ${mood(a.t)}" data-cl-say="${a.id}">${html}</div>`;
document.addEventListener('click', e => { moving = e.target.closest?.('[data-cl-key]')?.dataset.clKey || ''; }, true);
document.addEventListener('click', e => { const k = e.target.closest?.('[data-cl-key]')?.dataset.clKey; moving = ''; if (k) document.querySelector(`[data-cl-key="${CSS.escape(k)}"]`)?.focus({preventScroll: true}); });

/* ---------- shared: the pieces of a connection ---------- */
const PRODUCT = [[/^(ICE|IC|EC|ECE|RJ|RJX|NJ|TGV|EN)\b/, 'fern'], [/^FLX/, 'flix'], [/^S\s?\d/, 'sbahn'], [/^U\s?\d/, 'ubahn'], [/^(RE|RB|IRE|MEX|FEX|R|HLB|BRB|ALX)\s?\d*/, 'regio']];
const product = l => PRODUCT.find(([re]) => re.test(l.leg.name))?.[1] || (l.leg.rail === false ? 'city' : 'regio');
const badge = (ctx, l) => { const p = product(l); return `<span class="cl-badge cl-${p} ${l.leg.cancelled ? 'cl-cancelled' : ''}">${p === 'sbahn' || p === 'ubahn' ? `<b>${p[0].toUpperCase()}</b>` : ctx.helpers.icon(p === 'city' ? 'bus' : 'platform')}<span>${ctx.helpers.esc(l.shortName)}</span></span>`; };
function pill(ctx, s) {
  const {esc, plat} = ctx.helpers, p = plat(s); if (!p) return '';
  const moved = s.track && s.schedTrack && s.schedTrack !== s.track;
  return `<span class="cl-pill ${moved ? 'cl-moved' : ''} ${s.track ? '' : 'cl-usual'}"><span class="cl-sr">${s.track ? 'Platform' : 'Usually platform'}</span><span aria-hidden="true">${s.track ? 'Pl.' : 'Usually'}</span> ${esc(p)}${moved ? ` <s>${esc(s.schedTrack)}</s>` : ''}</span>`;
}
/* Planned time, and the live one below it */
const stack = (ctx, s, live) => { const {fmt, lateTone} = ctx.helpers; return s.cancelled ? `<b><s>${fmt(s.sched)}</s></b><em class="bad">off</em>` : `<b>${fmt(s.sched)}</b>${live || s.delay ? `<em class="${s.delay > 0 ? lateTone(s.delay) : 'good'}"><span class="cl-sr">now </span>${fmt(s.real || s.sched)}</em>` : ''}`; };
const state = l => l.running ? 'cl-running' : l.gone ? 'cl-gone' : '';
const progress = l => { const a = at(l.leg.from), b = at(l.leg.to); return l.gone ? 100 : clamp((Date.now() - a) / Math.max(1, b - a) * 100, 0, 100).toFixed(1); };
/* Time for a change: the walk, and what is left */
function buffer(ctx, prev, next) {
  const c = next.leg.connection, gap = mins(at(next.leg.from), at(prev.leg.to)), walk = c?.walk ?? next.leg.walk ?? 0; if (!(gap > 0) && !walk) return '';
  if (gap <= 0) return `<div class="cl-buf cl-short" aria-hidden="true"><span class="cl-bed"></span>${axis(`Leaves ${gap ? `${-gap} min before` : 'as'} you arrive`)}</div>`;
  const spare = gap - walk, same = raw(ctx, 'boarding', prev)?.same;
  return `<div class="cl-buf ${spare < 0 ? 'cl-short' : ''}" style="--w:${(clamp(walk / gap, 0, 1) * 100).toFixed(1)}%"><span class="cl-bed" aria-hidden="true"><i></i></span>${axis(same ? 'Stay on this platform' : `Walk ${ctx.helpers.foot(walk, next.leg.walkM)}`, spare >= 0 ? `${spare} min to spare` : `${-spare} min too short`)}</div>`;
}
function change(ctx, l, next) {
  const c = changeAt(next), gap = mins(at(next.leg.from), at(l.leg.to)), done = next.running || next.gone, bar = done ? '' : buffer(ctx, l, next), moved = next.leg.from.name !== l.leg.to.name;
  return `<div class="cl-step cl-transfer" data-cl-say="change${next.i}"><div class="cl-odd">${c.ring}</div><i class="cl-rail" aria-hidden="true"></i><div class="cl-body">
    <h3>${done && c.title ? c.title : c.say || `${gap} min to change`}</h3>${bar && moved ? `<p class="cl-foot-way">Walk over from ${ctx.helpers.esc(l.leg.to.name)}</p>` : c.foot && !bar ? `<p class="cl-foot-way">${c.foot}</p>` : ''}${bar}${c.pair}</div></div>`;
}

/* Intermediate stops on the exact same 3-column timeline grid: planned & live times left of the rail, dot on the rail, station & platform right */
function midStops(ctx, l, p) {
  const mids = (l.leg.stops || []).slice(1, -1);
  if (!mids.length || !p.fold) return '';
  const {esc, fmt} = ctx.helpers;
  const f = frag(p.fold).firstElementChild;
  const open = f?.classList.contains('open');
  const id = f?.id || `stops${l.i}`;
  const eats = [...(f?.querySelectorAll('.mids li .where-at > span') || [])].map(e => e.innerHTML);
  const rows = mids.map((s, m) => {
    const dep = s.dep && (s.dep.sched || s.dep.real) ? s.dep : null;
    const arr = s.arr && (s.arr.sched || s.arr.real) ? s.arr : null;
    const t = dep || arr || {};
    const dwell = dep?.sched && arr?.sched ? mins(Date.parse(dep.sched), Date.parse(arr.sched)) : 0;
    const pl = pill(ctx, dep || arr || {});
    const note = dwell >= 2 ? `<small class="cl-mdwell">arr ${fmt(arr.real || arr.sched)} · ${dwell} min stop</small>` : '';
    return `<li class="cl-step cl-midstop ${s.passed ? 'done' : ''} ${s.cancelled ? 'cl-offstop' : ''}">
      <p class="cl-time cl-mtime">${stack(ctx, {...t, cancelled: s.cancelled || t.cancelled}, l.leg.live)}</p>
      <i class="cl-rail cl-mrail" aria-hidden="true"></i>
      <div class="cl-mat"><span class="cl-mname">${eats[m] || esc(s.name)}${note}</span>${pl}</div>
    </li>`;
  }).join('');
  return `<div class="fold cl-mfold ${open ? 'open' : ''}" id="${esc(id)}"><div ${open ? '' : 'inert'}><ol class="mids cl-mids">${rows}</ol></div></div>`;
}

/* The connection from top to bottom: times left, the line, everything else right.
   The stops are the biggest thing in it */
function steps(ctx) {
  const {span, esc, short} = ctx.helpers, line = '<i class="cl-rail" aria-hidden="true"></i>';
  const walk = html => html ? `<div class="cl-step cl-foot"><span></span>${line}<div class="cl-walk">${inner(html)}</div></div>` : '';
  const stop = (l, s, p, id, end) => `<div class="cl-step cl-stop ${end ? 'cl-end' : ''}" data-cl-say="${id}"><p class="cl-time">${stack(ctx, s, l.leg.live)}</p>${line}<div class="cl-at"><h3>${p.name || esc(short(s.name))}</h3>${pill(ctx, s)}${p.rest ? `<div class="cl-rest">${p.rest}</div>` : ''}</div></div>`;
  return `${walk(ctx.parts.walkStartHtml)}${ctx.legs.map((l, k) => {
    const p = parts(l), next = ctx.legs[k + 1], more = p.toggle || p.also ? `<div class="cl-more">${p.toggle}${p.also}</div>` : '';
    return `<section class="cl-ride ${state(l)}" data-leg-idx="${l.i}" style="--done:${progress(l)}%;--at:${progress(l) / 100}">${stop(l, l.leg.from, p.a, `go${l.i}`, false)}
      <div class="cl-step"><p class="cl-time cl-dur">${span(Math.max(0, mins(at(l.leg.to), at(l.leg.from)))).replace(/ (?=min)/, '&nbsp;')}</p><span></span><div class="cl-body"><p class="cl-name">${badge(ctx, l)}<span>${p.to}</span></p>${p.where}${p.rest}${chips(ctx, l)}${more}</div></div>
      ${midStops(ctx, l, p)}
      ${stop(l, l.leg.to, p.b, `end${l.i}`, true)}</section>${next ? change(ctx, l, next) : ''}`;
  }).join('')}${walk(ctx.parts.walkEndHtml)}`;
}

/* ---------- shared: reading the trip out loud ---------- */
/* The trip in sentences. Whatever has the same id lights up while its sentence is read */
function story(ctx) {
  const {esc, fmt, short, plat, pct} = ctx.helpers, h = ctx.hero, o = h.odds, out = [], add = (id, html, a) => out.push({id, html, a});
  add('sum', h.over ? `You arrived in ${esc(short(h.to.name))} at <b>${esc(h.etaTime)}</b>.` : `You should be in ${esc(short(h.to.name))} at <b>${esc(h.etaTime)}</b>${h.worstTime && h.worstTime !== h.etaTime ? `, or by <b>${esc(h.worstTime)}</b> in 9 of 10 cases` : ''}.`);
  add('odds', o.off || o.late != null ? `<b>${o.say}</b>: ${low(o.what)}.` : `<b>${o.say}</b>: ${pct(o.p)}% ${o.what}.`);
  ctx.legs.forEach((l, k) => {
    const {leg} = l, name = esc(l.shortName), a = short(leg.from.name), b = short(leg.to.name), to = leg.headsign ? ` to ${esc(short(leg.headsign))}` : '', next = ctx.legs[k + 1];
    if (l.gone) add(`go${l.i}`, `You took the <b>${name}</b> from ${esc(a)} and reached ${esc(b)} at <b>${fmt(at(leg.to))}</b>.`);
    else {
      const p = plat(leg.from), late = leg.from.delay > 0 ? `, ${leg.from.delay} min late` : '';
      add(`go${l.i}`, leg.cancelled ? `The <b>${name}</b> is cancelled.` : l.running ? `You are on the <b>${name}</b>${to}.` : `${k ? 'Then take' : 'Take'} the <b>${name}</b>${to} at <b>${fmt(at(leg.from))}</b>${late}${p ? `, ${leg.from.track ? '' : 'usually '}from platform <b>${esc(p)}</b>` : ''}.`);
      for (const x of answers(ctx, l)) if (x.t.name !== 'list' && !x.t.dim) add(x.id, sentence(ctx, l, x), x);
      add(`end${l.i}`, `Get off at <b>${esc(b)}</b> at <b>${fmt(at(leg.to))}</b>${plat(leg.to) ? `, platform <b>${esc(plat(leg.to))}</b>` : ''}.`);
    }
    if (next && !next.running && !next.gone) { const gap = mins(at(next.leg.from), at(leg.to)), c = next.leg.connection;
      add(`change${next.i}`, gap < 0 ? `As it looks now, the ${esc(next.shortName)} leaves <b>${-gap} min before</b> you arrive.` : `You have <b>${gap} min</b> to change${c?.walk ? ` and need ${c.walk} to walk` : ''}.${c ? ` The chance to catch the ${esc(next.shortName)} is <b>${pct(c.p)}%</b>.` : ''}`); }
  });
  return out;
}
/* One fact as a sentence. What does not fit a sentence is read as "label: value" */
function sentence(ctx, l, {t, label, value}) {
  const {esc, short} = ctx.helpers, v = plain(value), other = `${label}: <b>${esc(low(v))}</b>.`, b = raw(ctx, 'boarding', l), r = l.leg.arrRisk, w = l.leg.week;
  if (t.name === 'platform') { const p = raw(ctx, 'platform', l); return !t.alert && p?.wait > 0 ? `It pulls in <b>${p.wait} min</b> before it leaves.` : /^starts here$/i.test(v) ? 'This train <b>starts here</b>. When the doors open is not known.' : other; }
  if (t.name === 'seat' && b) { if (b.part && /board/i.test(label)) return `Get on <b>${esc(low(v))}</b> to be close to the ${b.goal === 'change' ? 'way to your next train' : 'exit'}.`; if (!b.off && b.exits?.length) return `At ${esc(short(b.station || l.leg.to.name))} there ${b.exits.length === 1 ? 'is <b>one way</b>' : `are <b>${b.exits.length} ways</b>`} off the platform.`; }
  if (t.name === 'people') { const m = v.match(/^((?:very |extremely )?(?:low|medium|high))\b/i); if (m) return `Expect <b>${low(m[1])} crowding</b>.`; }
  if (t.name === 'signal') { const m = v.match(/^good for (\d+)%$/i); if (m) return `Your phone has <b>good signal ${m[1]}%</b> of the way.`; if (/^good all the way$/i.test(v)) return 'Your phone has <b>good signal all the way</b>.'; }
  if (t.name === 'cal') { if (hasWeek(l)) { const n = w.ran + w.cancelled; return `In the last 7 days, <b>${w.onTime} of ${n}</b> ${n === 1 ? 'run was' : 'runs were'} on time.`; }
    if (r?.p90 >= 0) return `Its last 7 days are not on record. Expect ${r.median > 0 ? `about <b>${r.median} min late</b>` : '<b>on time</b>'}, and at most ${r.p90} min in 9 of 10 cases.`; }
  return other;
}

const voice = typeof speechSynthesis !== 'undefined' && typeof SpeechSynthesisUtterance !== 'undefined';
const SHAPE = {play: 'M7 4.500v15l12-7.500z', stop: 'M6.500 6.500h11v11h-11z', back: 'M18 5v14l-9-7zM6 5h2.500v14H6z', next: 'M6 5v14l9-7zM15.500 5H18v14h-2.500z'};
const shape = n => `<svg class="cl-shape" viewBox="0 0 24 24" aria-hidden="true"><path d="${SHAPE[n]}"/></svg>`;
let book = [], talk = {on: false, i: 0, run: 0}, follow = true;
/* Letters and short forms, the way a person would say them */
const sound = html => plain(html).replace(/\bICE\b/g, 'I C E').replace(/\bIC\b/g, 'I C').replace(/\b(RE|RB)\s?(?=\d)/g, (_, x) => `${x[0]} ${x[1]} `).replace(/S\+U /g, '').replace(/\bHbf\b/g, 'Hauptbahnhof').replace(/\b1 min\b/g, '1 minute').replace(/(\d) min\b/g, '$1 minutes').replace(/\b1 h\b/g, '1 hour').replace(/(\d) h\b/g, '$1 hours').replace(/%/g, ' percent').replace(/[()]/g, ' ').replace(/\s+/g, ' ');
function paint() {
  const cur = talk.on ? book[talk.i] : null;
  document.querySelectorAll('[data-cl-speak]').forEach(b => { b.setAttribute('aria-pressed', talk.on); b.innerHTML = speakFace(); });
  document.querySelectorAll('[data-cl-say]').forEach(e => e.toggleAttribute('data-cl-on', e.dataset.clSay === cur?.id));
  document.querySelectorAll('.cl-bar').forEach(b => { b.hidden = !cur; if (cur) { b.querySelector('p').innerHTML = cur.html; b.querySelector('small').textContent = `${talk.i + 1} of ${book.length}`; } });
}
const speakFace = () => `${shape(talk.on ? 'stop' : 'play')}<span>${talk.on ? 'Stop' : 'Listen'}</span>`;
const speakButton = () => voice ? `<button class="cl-speak" data-cl-speak title="Read the trip out loud" aria-pressed="${talk.on}">${speakFace()}</button>` : '';
/* Stays at the bottom of the screen while the trip is read */
const bar = () => { const cur = talk.on ? book[talk.i] : null; return voice ? `<div class="cl-bar" ${cur ? '' : 'hidden'}><div><small>${talk.i + 1} of ${book.length}</small><p>${cur?.html || ''}</p></div><button data-cl-skip="-1" aria-label="Sentence before">${shape('back')}</button><button data-cl-speak-stop aria-label="Stop reading">${shape('stop')}</button><button data-cl-skip="1" aria-label="Next sentence">${shape('next')}</button></div>` : ''; };
const hush = () => { talk.on = false; talk.run++; speechSynthesis.cancel(); };
function read(i) {
  hush(); if (!book[i]) { talk.i = 0; return paint(); }
  const run = talk.run, u = new SpeechSynthesisUtterance(sound(book[i].html)); talk.on = true; talk.i = i;
  u.lang = 'en-GB'; u.onend = () => { if (run === talk.run) read(i + 1); }; u.onerror = () => { if (run === talk.run) { hush(); paint(); } };
  speechSynthesis.speak(u); paint();
  if (!follow) return;
  const all = [...document.querySelectorAll(`main [data-cl-say="${book[i].id}"]`)], e = all.at(-1), r = e?.getBoundingClientRect();
  if (r && (r.top < 80 || r.bottom > innerHeight - 130)) e.scrollIntoView({block: 'center', behavior: matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth'});
}
if (voice) {
  document.addEventListener('click', e => { const b = e.target.closest?.('[data-cl-speak],[data-cl-speak-stop],[data-cl-skip],[data-cl-from]'); if (!b) return;
    if ('clSkip' in b.dataset) return read(clamp(talk.i + +b.dataset.clSkip, 0, book.length));
    follow = true;
    if ('clFrom' in b.dataset) return read(Math.max(0, book.findIndex(x => x.id === b.dataset.clFrom)));
    if (talk.on) { hush(); paint(); } else read('clSpeakStop' in b.dataset ? book.length : talk.i); });
  // Whoever scrolls away wants to look at something else, so stop pulling the page along
  for (const x of ['wheel', 'touchmove']) addEventListener(x, () => { if (talk.on) follow = false; }, {passive: true});
  addEventListener('hashchange', () => { hush(); talk.i = 0; paint(); });
}
/* Wraps a finished page: the text to read, the light on the sentence being read, and the player */
function page(ctx, headHtml, html) {
  book = story(ctx); if (talk.i >= book.length) talk.i = 0;
  const cur = talk.on ? book[talk.i]?.id : '', light = s => cur ? s.replaceAll(`data-cl-say="${cur}"`, `data-cl-on data-cl-say="${cur}"`) : s;
  return {headHtml: light(headHtml), mainHtml: light(`<div class="cl">${html}</div>${bar()}`)};
}

/* ---------- the page: head, arrival of the whole trip, timeline ---------- */
function sheet(ctx) {
  const {esc, icon, short, verdict, fmt} = ctx.helpers, h = ctx.hero, risk = ctx.d.arrival, open = isOpen(ctx, 'eta'), more = !h.over && risk?.p90 > 0;
  const now = h.live ? Math.max(0, mins(at(h.to), Date.parse(h.to.sched))) : risk?.median, r = more && {median: now, p90: Math.max(risk.p90, now)};  // a live delay counts more than the forecast
  const headHtml = `<div class="cl-head"><p class="cl-crumb"><a class="icon" href="${h.backHref}" aria-label="Back">${icon('back')}</a><span><b>${esc(short(h.from.name))} <span aria-label="to">${icon('later')}</span> ${esc(short(h.to.name))}</b>${esc(h.dayLabel)}, planned ${esc(h.plannedRange)}</span></p>
    <div class="cl-row"><div><h1 id="phase">${h.phase.big}</h1><p id="phase2">${h.phase.sub}</p></div>${speakButton()}</div>
    <div class="cl-sum"><div class="cl-odds" data-cl-say="odds">${verdict(h.odds)}<span><b>${h.odds.say}</b><small>${h.odds.what}</small></span></div><p><small>Duration</small><b>${esc(h.tripSpan)}</b></p></div></div>`;
  // Where the arrival may fall, from the planned minute to the one that holds in 9 of 10 cases
  const line = `<span class="cl-eta-t"><small>${esc(h.etaLabel)} in <b>${esc(short(h.to.name))}</b></small><b>${esc(h.etaTime)}</b></span>${more ? `<span class="cl-eta-w">${spread(ctx, r)}<small>${h.worstTime ? `9 in 10 by <b>${esc(h.worstTime)}</b>` : ''}</small></span>${icon('down')}` : ''}`;
  const eta = `<section class="cl-arrive">${more ? `<button ${opens('eta', open)} class="cl-eta" data-cl-say="sum">${line}</button>` : `<div class="cl-eta" data-cl-say="sum">${line}</div>`}${more && open ? `<div class="cl-eta-box">${panel('eta', outlook(ctx, r, `Planned ${fmt(Date.parse(h.to.sched))}`, fmt(Date.parse(h.to.sched) + late(r).top * 6e4)))}</div>` : ''}</section>`;
  return page(ctx, headHtml, `${ctx.parts.dataBarHtml || ''}${ctx.parts.toolsHtml || ''}${eta}<div class="cl-sheet">${steps(ctx)}</div>${ctx.parts.wholeTripHtml || ''}${ctx.parts.stampHtml || ''}`);
}

/* Chips keep their place when one opens: its chart takes the next free row */
function chips(ctx, l) {
  const all = answers(ctx, l); if (!all.length) return '';
  return `<div class="cl-chips">${all.map(a => { const open = !!a.t.body && isOpen(ctx, a.id);
    return `${face(a, open, 'cl-chip', `<span class="cl-lab">${a.label}</span>${a.sm}<b>${a.value}</b>`)}${open ? panel(a.id, inside(a)) : ''}`; }).join('')}</div>`;
}

export const CLAUDE_LAYOUTS = [
  {id: 'c1', author: 'Claude', name: 'Connection details: chips', summary: 'The connection view you liked, with every fact as a small chip. Tap a chip and its chart opens right below it.', render: sheet},
];
export {CLAUDE_LAYOUTS as LAYOUTS};  // the name app.js reads
