// Adapted from Boulder Group Rides (MIT License, (c) 2026 Roger Bergua).
//
// Only cache public, unparameterized vector tiles. The page owns feed failover
// and freshness. Never replay an old schedule, status, style or app shell.
const VERSION = 3;
const PREFIX = 'denver-cc-map-tiles-' + self.registration.scope + '-v';
const CACHE_NAME = PREFIX + VERSION;
const MAX_AGE_SEC = 120 * 86400;

function tileLifetime(response) {
  if (response?.status !== 200) return 0;
  const type = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
  if (!['application/x-protobuf', 'application/protobuf', 'application/vnd.mapbox-vector-tile',
        'application/octet-stream'].includes(type)) return 0;
  const policy = response.headers.get('cache-control') || '';
  if (/\b(private|no-cache|no-store)\b/i.test(policy)) return 0;
  const limit = policy.match(/(?:^|,)\s*max-age\s*=\s*"?(\d+)"?\s*(?:,|$)/i);
  return 1000 * Math.min(MAX_AGE_SEC, limit ? Number(limit[1]) : MAX_AGE_SEC);
}

function fresh(response) {
  const stamp = Number(response?.headers.get('sw-cache-time'));
  const age = Date.now() - stamp;
  return Number.isSafeInteger(stamp) && stamp > 0 && age >= 0 && age < tileLifetime(response);
}

async function migrate() {
  // CacheStorage is shared by the entire origin. Retire only our previous
  // names. Never read or delete the old, ambiguous "map-tiles-v1" cache.
  const names = await caches.keys();
  for (const name of names) {
    const version = name.startsWith(PREFIX) ? name.slice(PREFIX.length) : '';
    if (/^denver-cc-map-tiles-v[12]$/.test(name) || (/^\d+$/.test(version) && Number(version) < VERSION)) {
      await caches.delete(name);
    }
  }
  const cache = await caches.open(CACHE_NAME);
  const keys = await cache.keys();
  // Avoid reading thousands of cached responses simultaneously on mobile.
  for (let i = 0; i < keys.length; i += 24) {
    await Promise.all(keys.slice(i, i + 24).map(async key => {
      if (!fresh(await cache.match(key))) await cache.delete(key);
    }));
  }
}

// No HTML or code in this cache, so switching open tabs is safe.
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => {
  event.waitUntil(Promise.all([self.clients.claim(), migrate().catch(() => {})]));
});

async function saveTile(cache, key, response) {
  const headers = new Headers(response.headers);
  headers.set('sw-cache-time', String(Date.now()));
  // Fetch delivers a decoded body even when the server compressed the tile.
  headers.delete('content-encoding');
  headers.delete('content-length');
  await cache.put(key, new Response(response.body, {headers}));
}

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.search ||
      !((url.origin === 'https://tiles.openfreemap.org' && /^\/planet\/.+\.pbf$/.test(url.pathname)) ||
        (url.origin === 'https://api.maptiler.com' && /^\/tiles\/.+\.(pbf|mvt)$/.test(url.pathname)))) return;
  // Leave explicit reloads, partial requests, and credentials to the browser.
  if (request.cache !== 'default' || request.mode === 'no-cors' || request.credentials === 'include' ||
      request.headers.has('authorization') || request.headers.has('range')) return;

  const key = new Request(url.href);
  let saving;
  const tile = (async () => {
    let cache;
    try {
      cache = await caches.open(CACHE_NAME);
      const cached = await cache.match(key);
      if (fresh(cached)) return cached;
      if (cached) await cache.delete(key);
    } catch {
      // A browser may deny CacheStorage even though the network is available.
      cache = null;
    }
    let response;
    try {
      response = await fetch(request);
    } catch {
      return new Response(null, {status:503});
    }
    if (!response.ok) return response;
    // Treat a captive portal or error document as a failed tile, even on HTTP 200.
    if (/^(text\/|application\/(json|xml))/i.test(response.headers.get('content-type') || '')) {
      return new Response(null, {status:502});
    }
    if (cache && tileLifetime(response)) {
      saving = saveTile(cache, key, response.clone()).catch(() => {});
    }
    return response;
  })();
  event.respondWith(tile);
  event.waitUntil(tile.then(() => saving, () => {}));
});
