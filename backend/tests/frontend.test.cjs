// Offline DOM smoke test for the native, list-only fallback. No network or npm packages.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = file => fs.readFileSync(path.resolve(__dirname, '../..', file), 'utf8');
const scripts = [...read('index.html').matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);

test('queries handle boundary values and incomplete listings', () => {
  const source = scripts.find(s => s.includes('function rideMatches'));
  const logic = source.slice(source.indexOf('function validRideList'), source.indexOf('function readFilters'));
  const {rideMatches, validRideList} = vm.runInNewContext(logic + '\n({rideMatches, validRideList})');
  assert.ok(validRideList(JSON.parse(read('data/club_rides.json'))));
  assert.equal(validRideList([{date:'bad'}]), false);
  const ride = {date:'2026-10-31 09:00', ride_type:'road', pace_mph:14, elev_gain_ft:1000, dist_mi:20};
  assert.ok(rideMatches(ride, {time:'mid', distance:'medium', type:'road', pace:'steady', climb:'hilly'}));
  for (const f of [{time:'early'}, {distance:'short'}, {type:'mtb'}, {pace:'fast'}, {climb:'flat'}]) {
    assert.equal(rideMatches(ride, f), false);
  }
  assert.ok(rideMatches({...ride, dist_mi:null}, {distance:'long', unknown:true}));
  assert.equal(rideMatches({...ride, dist_mi:null}, {distance:'short', unknown:false}), false);
});

test('surface, pin-only and search filters are independent of ride type', () => {
  const source = scripts.find(s => s.includes('function rideMatches'));
  const logic = source.slice(source.indexOf('function validRideList'), source.indexOf('function readFilters'));
  const matches = vm.runInNewContext(logic + '\nrideMatches');
  const ride = {date:'2026-11-01 09:00',ride_type:'road',unpaved_pct:51,club_name:'Two Wheels',
    title:'Sunday Spin',start_address:'Golden, CO',route:[[39.7,-105],[39.74,-105]]};
  assert.ok(matches(ride,{surface:'mixed',route:'posted',type:'road',query:'golden'}));
  assert.ok(matches(ride,{surface:'dirt',query:'WHEELS'}));
  assert.equal(matches(ride,{surface:'paved'}),false);
  assert.equal(matches(ride,{query:'lake'}),false);
  assert.equal(matches({...ride,unpaved_pct:null},{surface:'dirt',unknown:false}),false);
  assert.ok(matches({...ride,unpaved_pct:null},{surface:'dirt',unknown:true}));
  assert.ok(matches({...ride,unverified:true},{route:'pin'}));
  assert.equal(matches({...ride,unverified:true},{route:'posted'}),false);
});

class Element {
  constructor() {
    this.children = [];
    this.events = {};
    this.style = {};
    this.dataset = {};
    const classes = new Set();
    this.classList = {
      add: k => classes.add(k), remove: k => classes.delete(k), contains: k => classes.has(k),
      toggle: (k, on) => on ? classes.add(k) : classes.delete(k),
    };
  }
  set innerHTML(text) { this.children = []; }
  setAttribute() {}
  removeAttribute() {}
  addEventListener(key, fn) { this.events[key] = fn; }
  appendChild(el) { this.children.push(el); }
  append(...els) { this.children.push(...els); }
  contains() { return false; }
  replaceChildren() { this.children = []; }
  querySelector(selector) { return selector === '.list-main' ? new Element() : null; }
  querySelectorAll() { return []; }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

test('mobile list loads without MapLibre, shows a failed feed, filters and opens a shared ride', async () => {
  const dom = new Map();
  const el = id => {
    if (!dom.has(id)) dom.set(id, new Element());
    return dom.get(id);
  };
  const form = el('filter-form');
  const type = {name:'type', value:'', options:[{value:''}, {value:'road'}, {value:'mtb'}]};
  form.elements = {unknown:{checked:true}};
  form.querySelectorAll = () => [type];
  const document = {
    getElementById: el, createElement: () => new Element(), addEventListener() {}, body: new Element(),
    querySelectorAll: sel => sel === '.day-column' ? el('calendar').children : [],
    querySelector: sel => sel === '.day-column.selected' ?
      el('calendar').children.find(c => c.classList.contains('selected')) : null
  };
  const now = new Date();
  const date = new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Denver'}).format(+now + 86400000);
  const ride = {id:'abc', club_name:'Sample club', title:'Loop', date:date+' 09:00', starting_location:[39.75, -105],
    ride_type:'road', has_route:false, route:[], unverified:true, verified_at:now.toISOString(), url:'https://example.org/1'};
  const data = {'club_rides.json':[ride], 'races.json':[], 'status.json':{generated_at:now.toISOString(),
    sources:[{club:'Sample club', provider:'rwgps', state:'failed', last_success:now.toISOString()}]}};
  const saved = new Map([['rideFilters:v1', '{"type":"mtb","unknown":false}']]);
  const context = vm.createContext({
    document, console, URLSearchParams, AbortController, setTimeout: fn => { fn(); }, clearTimeout() {},
    location:{hash:'#ride=abc', origin:'https://example.org', pathname:'/'}, history:{replaceState(){}},
    localStorage:{getItem: k => saved.get(k), setItem: (k,v) => saved.set(k,v)},
    matchMedia: () => ({matches:true}), innerWidth:375, addEventListener() {},
    fetch: async url => ({ok:true, json:async () => data[url.split('/').at(-1)] || {}}),
  });
  context.window = context;
  vm.runInContext(scripts[0], context);
  vm.runInContext(scripts[1], context);
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(document.body.classList.contains('list-only'));
  assert.ok(el('loading-overlay').classList.contains('hidden'));
  assert.ok(el('ride-sheet').classList.contains('open'));
  assert.equal(el('sheet-title').textContent, 'Loop');
  assert.match(el('feed-health').textContent, /1 source offline/);
  assert.ok(el('sheet-meta').children.some(b => b.textContent.includes('Unverified')));
  assert.equal(JSON.parse(saved.get('rideFilters:v1')).type, 'mtb');
  el('sheet-save').onclick();
  assert.equal(el('save-label').textContent, 'Saved');
  assert.equal(JSON.parse(saved.get('denver-cc:saved:v1'))[0][0], 'abc');
  el('sheet-close').events.click();
  assert.ok(el('list-panel').classList.contains('open'));
  assert.equal(el('list-body').children.length, 1);
  assert.match(el('feed-health').textContent, /^0 rides/); // saved filters restored on close
  el('filters-open').onclick();
  type.value = 'mtb';
  form.events.submit({preventDefault() {}});
  assert.match(el('feed-health').textContent, /^0 rides/);
  el('filter-clear').onclick();
  assert.match(el('feed-health').textContent, /^1 ride/);
});

test('service worker removes only its own expired resources and ignores data requests', async () => {
  const handlers = {}, removed = [];
  const cache = {keys: async () => ['expired','current'], delete: async k => removed.push(k),
    match: async k => new Response(null, {headers:{'content-type':'application/x-protobuf',
      'sw-cache-time': k === 'expired' ? '1' : String(Date.now())}})};
  const caches = {keys: async () => ['denver-cc-map-tiles-v1', 'another-app', 'denver-cc-map-tiles-v2'],
    delete: async k => removed.push(k), open: async () => cache};
  const self = {registration:{scope:'https://example.org/Denver-CC/'}, clients:{claim:async () => {}},
    addEventListener: (k, fn) => handlers[k] = fn};
  vm.runInNewContext(read('sw.js'), {self, caches, URL, Response});
  let complete;
  handlers.activate({waitUntil: task => { complete = task; }});
  await complete;
  assert.deepEqual(removed, ['denver-cc-map-tiles-v1','denver-cc-map-tiles-v2','expired']);
  handlers.fetch({request:{url:'https://example.org/club_rides.json', method:'GET'}});
  handlers.fetch({request:{url:'https://example.org/?path=api.maptiler.com/tiles/', method:'GET'}});
});
