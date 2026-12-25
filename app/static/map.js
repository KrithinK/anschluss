// Route map: line coloured by mobile coverage, stations, and where the train should be now.
import {ms, esc} from './parts.js';
let way, lib, map, marks = [], train, probe;
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const dark = () => getComputedStyle(document.documentElement).colorScheme === 'dark';

function load() {
  return lib ??= new Promise((ok, no) => {
    const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = 'vendor/maplibre-gl.css?v=5.6.0'; document.head.append(l);
    const s = document.createElement('script'); s.src = 'vendor/maplibre-gl.js?v=5.6.0'; s.onload = () => ok(window.maplibregl); s.onerror = () => { lib = null; s.remove(); no(new Error('The map did not load. The connection may be too weak.')); }; document.head.append(s);
  });
}
/* Position along the coverage pieces at a moment in time */
export function spot(routes, t) {
  for (const r of routes) for (const p of r?.parts ?? []) if (t >= p.from && t <= p.to) {
    const x = p.to > p.from ? (t - p.from) / (p.to - p.from) * (p.points.length - 1) : 0, i = Math.min(Math.floor(x), p.points.length - 2), f = x - i;
    if (i < 0) return p.points[0];
    return [0, 1].map(k => p.points[i][k] + (p.points[i + 1][k] - p.points[i][k]) * f);
  }
  return null;
}
const dot = (cls, label) => { const e = document.createElement('div'); e.className = cls; if (label) e.innerHTML = `<span>${esc(label)}</span>`; return e; };

const shape = routes => routes.type ? routes : {type: 'FeatureCollection', features: routes.flatMap(r => (r?.parts ?? []).filter(p => p.points.length > 1).map(p => ({type: 'Feature', properties: {level: p.level}, geometry: {type: 'LineString', coordinates: p.points}})))};
/* New colours on the same map, after picking another network */
export function recolour(routes) { way = shape(routes); map?.getSource('way')?.setData(way); }

export async function drawMap(box, routes, legs) {
  const gl = await load();
  closeMap(); way = null; box.textContent = ''; box.classList.add('on');
  const bounds = new gl.LngLatBounds();
  routes.forEach(r => r?.parts.forEach(p => p.points.forEach(q => bounds.extend(q))));
  if (bounds.isEmpty()) throw new Error('No map for this trip.');
  let m; try { m = map = new gl.Map({container: box, style: {version: 8, sources: {}, layers: [{id: 'bg', type: 'background', paint: {'background-color': css('--sink')}}]}, bounds, fitBoundsOptions: {padding: 46}, attributionControl: {compact: true}, cooperativeGestures: matchMedia('(pointer:coarse)').matches}); }
  catch { map = null; throw new Error('This browser cannot draw the map (WebGL is off or missing).'); }
  m.addControl(new gl.NavigationControl({showCompass: false}), 'top-right');
  // The route comes first, on a plain background. The street map slips in underneath once it has arrived.
  let first = true;
  m.on('error', e => console.warn('map', e.error?.message));
  m.on('style.load', () => {
    if (m !== map || m.getSource('way')) return;
    m.addSource('way', {type: 'geojson', data: way = shape(way ?? routes)});
    const wide = ['interpolate', ['linear'], ['zoom'], 5, 4, 12, 7], round = {'line-cap': 'round', 'line-join': 'round'};
    m.addLayer({id: 'edge', type: 'line', source: 'way', layout: round, paint: {'line-color': css('--card'), 'line-width': ['interpolate', ['linear'], ['zoom'], 5, 8, 12, 12]}});
    m.addLayer({id: 'way', type: 'line', source: 'way', filter: ['>=', ['get', 'level'], 1], layout: round, paint: {'line-width': wide, 'line-color': ['match', ['get', 'level'], 3, css('--sig3'), 2, css('--sig2'), 1, css('--sig1'), css('--soft')]}});
    m.addLayer({id: 'none', type: 'line', source: 'way', filter: ['<', ['get', 'level'], 1], paint: {'line-width': wide, 'line-dasharray': [1, 1], 'line-color': ['match', ['get', 'level'], 0, css('--sig0'), css('--soft')]}});
    if (!first) return;
    first = false;
    fetch(`https://tiles.openfreemap.org/styles/${dark() ? 'dark' : 'positron'}`).then(r => r.ok ? r.json() : Promise.reject(new Error(r.status)))
      .then(st => { if (m === map) m.setStyle(st, {diff: false}); }).catch(e => console.warn('no street map', e.message));
  });
  const side = lon => lon > bounds.getCenter().lng ? 'pin left' : 'pin';  // keep names inside the map
  legs.forEach((l, i) => {
    marks.push(new gl.Marker({element: dot(side(l.from.lon), l.from.name), anchor: 'center'}).setLngLat([l.from.lon, l.from.lat]).addTo(m));
    if (i === legs.length - 1) marks.push(new gl.Marker({element: dot(side(l.to.lon), l.to.name), anchor: 'center'}).setLngLat([l.to.lon, l.to.lat]).addTo(m));
  });
  moveTrain(routes);
}
export function moveTrain(routes) {
  if (!map) return;
  const at = spot(routes, Date.now() / 1000);
  if (!at) { train?.remove(); train = null; return; }
  if (train) train.setLngLat(at); else train = new window.maplibregl.Marker({element: dot('train')}).setLngLat(at).addTo(map);
}
export function probeAt(routes, t) {
  if (!map) return;
  const at = t == null ? null : spot(routes, t);
  if (!at) { probe?.remove(); probe = null; return; }
  if (probe) probe.setLngLat(at); else probe = new window.maplibregl.Marker({element: dot('probe')}).setLngLat(at).addTo(map);
}
export function closeMap() { marks = []; train = probe = null; map?.remove(); map = null; }
export const hasMap = () => !!map;
