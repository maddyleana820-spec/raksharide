// Caches the rider app shell so it still opens with no signal on a ghat road.
const CACHE = 'goldenhour-v11';
const SHELL = ['/rider', '/static/style.css', '/static/detector.js', '/static/mldetector.js', '/static/ml_model.json', '/static/ml_model_v1.json', '/static/ml_model_v3.json', '/static/rider.js', '/static/safety.js', '/static/i18n.js', '/static/safetywatch.js', '/static/zonewatch.js',
               '/static/icon.svg', '/static/manifest.json'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin || u.pathname.startsWith('/api/')) return;
  // network first (fresh when online), fall back to cache (works offline)
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok && SHELL.includes(u.pathname)) { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); }
    return r;
  }).catch(() => caches.match(e.request)));
});
