// Finalized Homepage (On the platform, h3).

/* ---------- shared: taking things apart ---------- */
const frag = html => { const t = document.createElement('template'); t.innerHTML = html || ''; return t.content; };
const list = (items, cls) => items.length ? `<ul class="${cls}">${items.join('')}</ul>` : '';

/* The page is drawn again whenever something changes. Animations go on from where they were instead of starting over */
let born = 0;
const age = root => { if (!document.querySelector(root)) born = Date.now(); return Date.now() - born; };
/* The button that opened a list keeps the keyboard focus */
function keepFocus() {
  const k = document.activeElement?.dataset?.homeToggle;
  if (k) queueMicrotask(() => document.querySelector(`[data-home-toggle="${CSS.escape(k)}"]`)?.focus({preventScroll: true}));
}

/* ---------- shared: the search form ---------- */
const field = (ctx, id, cls) => `<button type="button" class="${cls} hl-${id}" data-pick-field="${id}" aria-haspopup="dialog">${ctx.parts.fieldFace(id)}</button>`;
const swap = ctx => `<button type="button" id="swap" class="icon" aria-label="Swap the two stations">${ctx.helpers.icon('swap')}</button>`;
const modes = ctx => `<fieldset class="seg hl-modes"><legend class="hide">When</legend>${[['now', 'Leave now'], ['leave', 'Leave at'], ['arrive', 'Arrive by']].map(([v, t]) => `<label><input type="radio" name="mode" value="${v}" ${ctx.state.whenMode === v ? 'checked' : ''}><span>${t}</span></label>`).join('')}</fieldset>`;
const whenBox = ctx => `<div class="fold ${ctx.state.whenMode === 'now' ? '' : 'open'}" id="whenbox"><div><label class="hide" for="when">Date and time</label><input type="datetime-local" id="when" value="${ctx.helpers.esc(ctx.state.whenValue || ctx.state.berlinNow())}">
  <div class="quick-when"><button type="button" data-qwhen="15">+15 min</button><button type="button" data-qwhen="30">+30 min</button><button type="button" data-qwhen="60">+1 h</button><button type="button" data-qwhen="tom8">Tomorrow 08:00</button></div></div></div>`;
const tickets = ctx => `<div class="hl-ticket">${ctx.parts.ticketPickHtml}<p class="fine hint" data-hint>${ctx.helpers.esc(ctx.parts.ticketSay)}</p></div>`;
const find = ctx => `<button class="btn main" id="find"><span>Find trains</span>${ctx.helpers.icon('later')}</button>`;
const oops = '<p class="error" id="formerr" role="alert"></p>';
const digital = ctx => `<span class="hl-digits"><span id="berlin-clock">${ctx.helpers.esc(ctx.state.berlinClock)}</span></span>`;

/* ---------- shared: what to show ---------- */
const isNew = ({data: d}) => !d.live && !d.upcoming.length && !d.routes.length && !d.recent.length;
const ROUTES_SHOWN = 5;
/* Starred first, then what you searched before. Popular ones only help as long as nothing is starred */
function ways(ctx) {
  const {routes, recent, popular} = ctx.data, all = ctx.state.homeState.allRoutes;
  const act = {star: i => `data-star-route="${i}"`, recent: i => `data-recent="${i}"`, pop: i => `data-pop-route="${i}"`};
  const way = (kind, r, i) => ({kind, from: r.from, to: r.to, i, go: act[kind](i)});
  return {
    starred: (all ? routes : routes.slice(0, ROUTES_SHOWN)).map((r, i) => way('star', r, i)),
    recent: recent.map(({r, i}) => way('recent', r, i)),
    popular: routes.length ? [] : popular.map((r, i) => way('pop', r, i)),
  };
}
const moreRoutes = ctx => ctx.data.routes.length > ROUTES_SHOWN
  ? `<button type="button" class="hl-more" data-home-toggle="allRoutes" aria-expanded="${!!ctx.state.homeState.allRoutes}">${ctx.state.homeState.allRoutes ? 'Show fewer' : `Show all ${ctx.data.routes.length} starred routes`}</button>` : '';
/* The small button beside a route: turn it around, or keep it */
function side(ctx, w) {
  const {esc, icon} = ctx.helpers, name = `${esc(w.from.name)} to ${esc(w.to.name)}`;
  if (w.kind === 'star') return `<button type="button" class="icon hl-side" data-rev-route="${w.i}" aria-label="Search the way back, ${esc(w.to.name)} to ${esc(w.from.name)}" title="Search the way back">${icon('swap')}</button>`;
  if (w.kind === 'recent') return `<button type="button" class="icon hl-side" data-star-recent="${w.i}" aria-label="Star ${name}" title="Star this route">${icon('fav')}</button>`;
  return '';
}
/* The app's own card knows the link and the odds of the next trip */
function nextTrip(ctx) {
  const t = ctx.data.upcoming[0]; if (!t) return null;
  const f = frag(ctx.parts.nextTripCardHtml);
  return {t, href: f.querySelector('a')?.getAttribute('href') || '#/trips', odds: f.querySelector('.top .ring, .top .lag')?.outerHTML || ''};
}
function tripFacts(ctx, t) {
  const {short, fmt, day, span, ms, esc} = ctx.helpers, a = t.legs[0], b = t.legs.at(-1), n = t.legs.length - 1;
  const wait = Math.floor(ms(a.from.sched) / 6e4) - Math.floor(Date.now() / 6e4), d = day(a.from.sched);
  return {from: esc(a.from.name), to: esc(b.to.name), dep: fmt(a.from.sched), arr: fmt(b.to.sched), day: d, train: esc(short(a.name)),
    changes: n ? `${n} change${n > 1 ? 's' : ''}` : 'direct', when: wait <= 0 ? 'Under way' : wait < 720 ? `Leaves in ${span(wait)}` : d};
}
function here(ctx) {
  const {currentAddress: p, hereState} = ctx.state, {esc} = ctx.helpers;
  return p ? {act: 'start-here', name: esc(p.name), sub: 'You are here. Tap to start from this address', refresh: true}
    : {act: 'use-here', name: 'Where I am now', sub: esc(hereState || 'Starts at your street address, with bus and tram'), refresh: false};
}
const again = ctx => `<button type="button" class="icon hl-side" data-act="use-here" aria-label="Update my location" title="Update my location">${ctx.helpers.icon('refresh')}</button>`;

const install = ctx => ctx.state.installPrompt && !ctx.state.isStandalone
  ? `<div class="install-banner hl-install"><div class="ib-txt"><b>Keep Anschluss on your home screen</b><small>Opens faster and keeps your trips when you are offline.</small></div><button type="button" class="btn main" data-act="install">${ctx.helpers.icon('download')}Install</button></div>` : '';
/* What the app does, only for people who have not used it yet */
function intro(ctx) {
  if (!isNew(ctx)) return '';
  const {icon} = ctx.helpers;
  return `<section class="hl-intro"><h2>What you see for every trip</h2><ul>
    <li>${icon('swap')}<div><h3>Will you make the change?</h3><p>Every change gets a percentage, worked out from real Deutsche Bahn runs.</p></div></li>
    <li>${icon('clock')}<div><h3>How late is it normally?</h3><p>How your exact train ran in the last 7 days, and the platform it usually uses.</p></div></li>
    <li>${icon('signal')}<div><h3>Will you have signal?</h3><p>Where Telekom, Vodafone, O2 and 1&amp;1 drop out along the track.</p></div></li>
  </ul><a class="btn" href="#/demo">See an example trip ${icon('later')}</a></section>`;
}
function status(ctx) {
  const {metaInfo: m, sync, network} = ctx.state, {esc} = ctx.helpers, out = [];
  if (m?.data_until) out.push(`Delay data up to ${new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC'}).format(new Date(m.data_until))}`);
  out.push(network ? `Signal for ${esc(ctx.data.NETS[network])}` : 'Signal for all networks');
  out.push(sync.key ? esc(sync.err || sync.status) : 'Trips stay on this device');
  return `<a class="hl-status" href="#/settings">${out.map(x => `<span>${x}</span>`).join('')}<b>Settings</b></a>`;
}

/* ---------- h3: on the platform ---------- */
/* Sunrise and sunset in the middle of Germany, good to a quarter of an hour */
function daylight(berlinNow) {
  const s = berlinNow(), hour = +s.slice(11, 13) + s.slice(14, 16) / 60, year = Date.UTC(+s.slice(0, 4), 0, 0);
  const summer = (Date.parse(s + ':00Z') - Date.now()) / 36e5 > 1.5 ? 1 : 0, c = Math.cos(2 * Math.PI * ((Date.parse(s.slice(0, 10)) - year) / 864e5 + 10) / 365);
  const noon = 12.35 + summer, half = 6.12 - 2.18 * c, rise = noon - half, set = noon + half;
  const sky = Math.abs(hour - rise) < .8 ? 'dawn' : Math.abs(hour - set) < .8 ? 'dusk' : hour > rise && hour < set ? 'day' : 'night';
  const up = hour > rise - .8 && hour < set + .8, p = up ? (hour - rise + .8) / (2 * half + 1.6) : ((hour - set + 24) % 24) / (24 - 2 * half);
  return {sky, x: (8 + 84 * Math.min(1, Math.max(0, p))).toFixed(1), y: (78 - 66 * Math.sin(Math.PI * Math.min(1, Math.max(0, p)))).toFixed(1)};
}
/* The clock of every German platform. The red hand waits at the top for the minute to jump */
function stationClock(text) {
  const [h, m, s] = (text.match(/\d+/g) || [0, 0, 0]).map(Number), sec = m * 60 + s;
  const marks = Array.from({length: 60}, (_, k) => k % 5 ? `<path d="M50 5v4" stroke-width="1.500" transform="rotate(${k * 6} 50 50)"/>` : `<path d="M50 5v${k % 15 ? 10 : 13}" stroke-width="4" transform="rotate(${k * 6} 50 50)"/>`).join('');
  return `<svg class="hp-clock" viewBox="0 0 100 100" aria-hidden="true" style="--h:${(h % 12) * 3600 + sec};--m:${sec};--s:${s}"><circle cx="50" cy="50" r="48.500"/><g>${marks}</g>
    <path class="hp-h" d="M47 60h6l-.8-36h-4.400z"/><path class="hp-m" d="M47.500 61h5l-.9-52h-3.200z"/><g class="hp-s"><path d="M50 64V31M50 21V12"/><circle cx="50" cy="26" r="5"/></g></svg>`;
}
const skyline = `<svg class="hp-town" viewBox="0 0 1200 130" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
  <path class="hp-hill" d="M0 92Q150 40 330 78T640 66T930 74T1200 52V130H0Z"/>
  <path class="hp-roofs" d="M0 130V104h34l14-14 14 14h30V94h26v10h40l16-16 16 16h28V96h36v14h24V82l6-8V60l5-26 5 26v14h8V60l5-26 5 26v14l6 8h34v22h30l12-12 12 12h46V98h30v12h44l14-14 14 14h20V72h-3a3 3 0 010-3h7V56a11 11 0 01-2-21l4-31 4 31a11 11 0 01-2 21v13h7a3 3 0 010 3h-3v38h40V96h34v12h22l13-13 13 13h24V70h4v-8q0-9 8-11 8 2 8 11v8h12v-8q0-9 8-11 8 2 8 11v8h4v22h44v16h26l15-15 15 15h40V98h30v10h48l12-12 12 12h42v-8h30v8h52l14-14 14 14h40v22Z"/></svg>`;
const ice = `<svg class="hp-ice" viewBox="0 0 1000 86" aria-hidden="true"><defs><linearGradient id="hp-beam"><stop stop-color="#fff3b0" stop-opacity=".6"/><stop offset="1" stop-color="#fff3b0" stop-opacity="0"/></linearGradient></defs><path class="hp-beam" fill="url(#hp-beam)" d="M976 58l210-20v42l-212-14z"/>
  <path class="hp-under" d="M8 70h950l-10 10H8z"/><g class="hp-wheels">${[46, 84, 196, 234, 296, 334, 446, 484, 546, 584, 696, 734, 800, 838].map(x => `<circle cx="${x}" cy="78" r="7.500"/>`).join('')}</g>
  <path class="hp-body" d="M0 8H800C876 8 938 30 978 57C990 66 984 74 966 74H0Z"/><path class="hp-line" d="M0 53H971q7 4 8 8H0Z"/>
  <g class="hp-win">${[0, 250, 500].map(x => [30, 62, 94, 126, 158, 190].map(k => `<rect x="${x + k}" y="22" width="26" height="18" rx="4"/>`).join('')).join('')}${[766, 798].map(x => `<rect x="${x}" y="22" width="26" height="18" rx="4"/>`).join('')}</g>
  <path class="hp-cab" d="M846 20q48 5 84 28l-66-2q-14-1-16-12z"/><path class="hp-gaps" d="M250 8V74M500 8V74M750 8V74M8 16V68M22 16V68M228 16V68M258 16V68M478 16V68M508 16V68M728 16V68"/></svg>`;
const platform = {
  id: 'h3', name: 'On the platform', summary: 'You stand on the platform: tap the two signs to set the stations. The clock runs, the train pulls in, and the sky follows the daylight in Germany.',
  render(ctx) {
    keepFocus();
    const {esc, icon} = ctx.helpers, {places, live, upcoming} = ctx.data, w = ways(ctx), next = nextTrip(ctx), at = here(ctx), sun = daylight(ctx.state.berlinNow);
    const post = x => `<li class="hp-post hp-${x.kind}"><button type="button" class="hp-go" ${x.go}><b>${esc(x.to.name)}</b><small>from ${esc(x.from.name)}</small></button>${side(ctx, x)}</li>`;
    const posts = (title, rows, tail = '') => rows.length ? `<section><h2>${title}</h2>${list(rows.map(post), 'hp-posts')}${tail}</section>` : '';
    const f = next && tripFacts(ctx, next.t);
    const display = next ? `<section><div class="sec-head"><h2>${live ? 'After that' : 'Your next trip'}</h2>${upcoming.length > 1 ? `<a class="link" href="#/trips">All ${upcoming.length} trips</a>` : ''}</div>
      <a class="hp-display" href="${esc(next.href)}"><span class="hp-dep">${f.dep}</span><span class="hp-dest"><small>${f.train} from ${f.from}</small><b>${f.to}</b><small>${f.when}, ${f.changes}, arrives ${f.arr}</small></span>${next.odds ? `<span class="hp-odds">${next.odds}</span>` : ''}</a></section>` : '';
    const mast = (attr, name, sub, sign, cls = '', tail = '') => `<li class="${cls}"><button type="button" ${attr}><i aria-hidden="true">${sign}</i><span><b>${name}</b>${sub ? `<small>${sub}</small>` : ''}</span></button>${tail}</li>`;
    return {
      headHtml: `<div class="hp" data-sky="${sun.sky}" style="--x:${sun.x}%;--y:${sun.y}%;--age:${age('.hp')}ms">
        <i class="hp-sun" aria-hidden="true"></i>
        <form id="form" autocomplete="off" class="hp-form"><div class="hp-top"><div><h1>Where to?</h1><p>${digital(ctx)} in Germany</p></div>${stationClock(ctx.state.berlinClock)}</div>
          <div class="hp-signs">${field(ctx, 'from', 'hp-sign')}${field(ctx, 'to', 'hp-sign')}${swap(ctx)}</div>
          <div class="hp-scene" aria-hidden="true">${skyline}<div class="hp-wires"></div>${ice}</div>
          <div class="hp-floor"><div class="hp-desk">${modes(ctx)}${whenBox(ctx)}${tickets(ctx)}${find(ctx)}${oops}</div></div></form></div>`,
      mainHtml: `<div class="hp-main">${install(ctx)}${live ? `<section>${ctx.parts.liveCardHtml}</section>` : ''}${display}
        ${posts('Your routes', w.starred, moreRoutes(ctx))}${posts('Searched before', w.recent)}${posts('Popular routes', w.popular)}
        <section><h2>Your stops</h2><ul class="hp-masts">
          ${mast(`data-act="${at.act}"`, at.name, at.sub, icon('locate'), 'hp-me', at.refresh ? again(ctx) : '')}
          ${places.map(p => mast(`data-use-place="${esc(p.id)}"`, esc(p.label || p.name), p.label ? esc(p.name) : '', 'H')).join('')}
          ${mast('data-act="add-place"', 'Add a stop', places.length ? '' : 'Home, work or anywhere you go often', icon('plus'), 'hp-add')}</ul></section>
        ${intro(ctx)}${status(ctx)}</div>`,
    };
  },
};

export const HOME_LAYOUTS = [platform];
