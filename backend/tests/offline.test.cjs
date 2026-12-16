// Run the real worker in a small, isolated browser harness, with no live providers.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const worker = fs.readFileSync(path.resolve(__dirname, '../../sw.js'), 'utf8');
const scope = 'https://example.org/Denver-CC/';
const tile = 'https://tiles.openfreemap.org/planet/20261101/12/789/1567.pbf';
const vector = (extra = {}) => new Response(Uint8Array.of(26, 0), {
  headers: {'Content-Type':'application/x-protobuf', ...extra}
});

function browser() {
  const events = {};
  const stores = new Map();
  const state = {
    time: Date.parse('2026-11-01T08:10:00Z'), calls: [], stores,
    online: () => vector(), claimed: false, installed: false
  };
  const caches = {
    keys: async () => [...stores.keys()],
    delete: async key => stores.delete(key),
    async open(name) {
      if (state.blocked) throw Error('Storage disabled');
      if (!stores.has(name)) stores.set(name, new Map());
      const store = stores.get(name);
      return {
        keys: async () => [...store.keys()].map(key => new Request(key)),
        match: async req => store.get(req.url)?.clone(),
        delete: async req => store.delete(req.url),
        async put(req, res) {
          if (state.full) throw Error('Quota exceeded');
          store.set(req.url, res.clone());
        }
      };
    }
  };
  const self = {
    registration:{scope},
    clients:{claim:async () => { state.claimed = true; }},
    skipWaiting:async () => { state.installed = true; },
    addEventListener: (name, handler) => events[name] = handler
  };
  vm.runInNewContext(worker, {
    self, caches, Request, Response, Headers, URL, Date:{now: () => state.time},
    fetch: async req => {
      state.calls.push(req.url);
      return state.online(req);
    }
  });
  state.dispatch = async (name, request) => {
    const tasks = [];
    let result;
    events[name]?.({request, respondWith: p => { result = p; }, waitUntil: p => tasks.push(p)});
    const response = await result;
    await Promise.all(tasks);
    return response;
  };
  state.request = (url = tile, options) => state.dispatch('fetch', new Request(url, options));
  return state;
}

test('installs directly, retires owned versions and never serves legacy or sibling caches', async () => {
  const b = browser();
  const generic = 'map-tiles-v1'; // A shared origin may host multiple unrelated map apps.
  const sibling = 'denver-cc-map-tiles-https://example.org/other/-v2';
  const previous = 'denver-cc-map-tiles-' + scope + '-v2';
  const future = 'denver-cc-map-tiles-' + scope + '-v4';
  for (const key of [generic, sibling, previous, future, 'denver-cc-map-tiles-v2']) {
    b.stores.set(key, new Map([[tile, vector({'sw-cache-time':String(b.time)})]]));
  }
  await b.dispatch('install');
  await b.dispatch('activate');
  assert.ok(b.installed && b.claimed);
  assert.ok(b.stores.has(sibling) && b.stores.has(generic));
  assert.ok(!b.stores.has('denver-cc-map-tiles-v2'));
  assert.ok(!b.stores.has(previous) && b.stores.has(future));
  await b.request();
  assert.deepEqual(b.calls, [tile]);
  b.online = () => { throw Error('Offline'); };
  assert.equal((await b.request()).status, 200);
  assert.deepEqual(b.calls, [tile]);
});

test('never substitutes a cached ride, weather, document, or authenticated/variant request', async () => {
  const b = browser();
  for (const url of [scope, scope+'data/status.json', scope+'data/weather.json',
    'https://raw.githubusercontent.com/100-debug/Denver-CC/data/club_rides.json',
    'https://example.org/tiles.openfreemap.org/planet/1.pbf',
    'https://api.maptiler.com/tiles/v3/tiles.json?key=private',
    'https://api.maptiler.com/tiles/v3/14/2034/6789.pbf?key=private', tile+'?lang=fr']) {
    assert.equal(await b.request(url), undefined, url);
  }
  for (const options of [{method:'HEAD'}, {cache:'no-store'}, {headers:{Range:'bytes=0-4'}},
    {credentials:'include'}, {mode:'no-cors'}, {headers:{Authorization:'Bearer secret'}}]) {
    assert.equal(await b.request(tile, options), undefined);
  }
  assert.equal(b.stores.size, 0);
  assert.equal(b.calls.length, 0);
});

test('respects provider TTL, 120-day ceiling and clock rollback, also when offline', async () => {
  const b = browser();
  b.online = () => vector({'Cache-Control':'public, max-age=30'});
  await b.request();
  b.time += 29999;
  await b.request();
  assert.equal(b.calls.length, 1);
  b.time++;
  b.online = () => vector();
  await b.request();
  assert.equal(b.calls.length, 2);
  b.time--;
  await b.request();
  assert.equal(b.calls.length, 3);
  b.time += 120 * 86400 * 1000;
  b.online = () => { throw Error('Offline'); };
  assert.equal((await b.request()).status, 503);
  assert.equal(b.calls.length, 4);
});

test('rejects bad tile responses without poisoning future visits', async () => {
  const b = browser();
  for (const status of [403, 429, 503]) {
    b.online = () => new Response(null, {status});
    assert.equal((await b.request()).status, status);
  }
  b.online = () => new Response('<html>Login</html>', {headers:{'content-type':'text/html; charset=utf-8'}});
  assert.equal((await b.request()).status, 502);
  for (const directive of ['private', 'no-store', 'no-cache', 'max-age=0']) {
    b.online = () => vector({'cache-control':directive});
    assert.equal((await b.request()).status, 200);
    assert.equal([...b.stores.values()][0].size, 0);
  }
  b.online = () => vector();
  assert.deepEqual([...new Uint8Array(await (await b.request()).arrayBuffer())], [26,0]);
  assert.equal(b.calls.length, 9);
});

test('blocked storage and quota errors cannot disable a working tile provider', async () => {
  const b = browser();
  b.blocked = true;
  await b.dispatch('activate');
  assert.ok(b.claimed);
  assert.equal((await b.request()).status, 200);
  b.blocked = false;
  b.full = true;
  assert.equal((await b.request()).status, 200);
  b.full = false;
  assert.equal((await b.request()).status, 200);
  assert.equal((await b.request()).status, 200);
  assert.equal(b.calls.length, 3);
});
