// Network first, so updates show up at once. Fonts and the map library never change, so those come from the cache.
const C = 'v30';
const SHELL = ['/', '/style.css?v=2', '/app.js?v=2', '/parts.js?v=2', '/map.js?v=2', '/trip-layouts-claude.css?v=10', '/trip-layouts-claude.js?v=10', '/home-layouts-claude.css?v=4', '/home-layouts-claude.js?v=4', '/manifest.webmanifest', '/icon.svg', '/icon-192.png', '/icon-512.png', '/icon-maskable-192.png', '/icon-maskable-512.png', '/apple-touch-icon.png', '/fonts/archivo.woff2'];
self.addEventListener('install', e => {
  self.skipWaiting();
  e.waitUntil(caches.open(C).then(c => Promise.allSettled(SHELL.map(u => c.add(u)))));
});
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== C).map(x => caches.delete(x)))).then(() => clients.claim())));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin || u.pathname.startsWith('/api/')) return;
  const net = () => fetch(e.request).then(r => { if (r.ok) { const k = r.clone(); caches.open(C).then(c => c.put(e.request, k)); } return r; });
  const off = () => caches.match(e.request).then(r => r || (e.request.mode === 'navigate' ? caches.match('/') : Response.error()));
  e.respondWith(/^\/(fonts|vendor)\//.test(u.pathname) ? caches.match(e.request).then(r => r || net()) : net().catch(off));
});
self.addEventListener('notificationclick', e => { e.notification.close(); e.waitUntil(clients.matchAll({type: 'window'}).then(w => w[0] ? w[0].focus() : clients.openWindow('/#/trips'))); });
