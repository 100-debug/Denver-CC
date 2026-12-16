// Test the standalone GPX page offline, including its last check at download time.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.resolve(__dirname, '../../gpx/index.html'), 'utf8');
const code = html.slice(html.indexOf('<script>') + '<script>'.length, html.indexOf('  init();'));
const now = Date.parse('2026-11-01T08:00:00Z'); // 01:00 MST, after the fall-back
const ride = {
  title:'Café & <riders>', club_name:'Test Club', date:'2026-11-01 01:30',
  starts_at:'2026-11-01T01:30:00-07:00', verified_at:'2026-11-01T07:00:00Z', unverified:false,
  has_route:true, route:[[39.72, -105, 1600], [39.73, -105.01, null]],
  url:'https://example.org/?a=1&b=2',
};

class Element {
  children = [];
  events = {};
  appendChild(x) { this.children.push(x); }
  insertCell() { const cell = new Element(); this.appendChild(cell); return cell; }
  replaceChildren() { this.children = []; }
  addEventListener(key, fn) { this.events[key] = fn; }
  setAttribute(key, val) { this[key] = val; }
  querySelector() { return this.body = new Element(); }
  querySelectorAll() { return []; }
  set innerHTML(markup) { assert.ok(markup.includes('<thead>'), 'only the static table template is HTML'); }
}

function app(rows = []) {
  const dom = {};
  const document = {
    getElementById: key => dom[key] ||= new Element(),
    createElement: () => new Element(),
    addEventListener(key, fn) { this[key] = fn; },
  };
  let clock = now;
  const ctx = {
    Date:class extends Date { static now() { return clock; } }, URL, document,
    AbortController, clearTimeout() {}, setTimeout() {},
    fetch:async () => ({ok:true, json:async () => rows}),
  };
  return {...vm.runInNewContext(code + '\n({canExport, buildGPX, renderRows, init})', ctx), dom,
    advance(ms) { clock += ms; }};
}

test('GPX excludes unverified, expired, cancelled or damaged listings at every entry point', () => {
  const {canExport, buildGPX, renderRows} = app();
  const invalid = [
    {unverified:true}, {unverified:undefined}, {verified_at:undefined},
    {verified_at:'2026-10-31T08:00:00Z'}, {verified_at:'2026-11-01T08:00:01Z'},
    {canceled:true}, {cancelled:true}, {status:'CANCELED'}, {title:'Cancelled: cold weather'},
    {has_route:false}, {route:[]}, {route:[[1,2]]}, {route:[[1,2],[1,2]]},
    {route:[[1,2], [91,2]]}, {route:[null,[1,2]]}, {route:[[1,2,NaN],[1,3]]},
    {starts_at:'2026-11-01T01:30:00-06:00'}, {starts_at:'2026-11-01T01:30:00'},
    {starts_at:'2026-11-08T10:30:00-07:00', date:'2026-11-08 10:30'},
  ].map(change => ({...ride, ...change}));
  for (const row of invalid) {
    assert.equal(canExport(row), false);
    assert.equal(buildGPX(row), null);
  }
  const tbody = new Element();
  renderRows(tbody, invalid);
  assert.equal(tbody.children.length, 0);
  assert.match(buildGPX(ride), /<name>Café &amp; &lt;riders&gt;<\/name>/);
  assert.equal(buildGPX(ride).match(/<trkpt /g).length, 2);
  assert.equal(buildGPX(ride).match(/<ele>/g).length, 1);
});

test('legacy Denver dates must round-trip, unresolved overlap expires at the earlier instant', () => {
  const {canExport} = app();
  const legacy = {...ride, starts_at:undefined};
  assert.equal(canExport(legacy), false);
  assert.equal(canExport({...legacy, date:'2026-11-01 02:30'}), true);
  const spring = {...legacy, date:'2026-03-08 02:30', verified_at:'2026-03-08T07:00:00Z'};
  assert.equal(canExport(spring, Date.parse('2026-03-08T08:00:00Z')), false);
});

test('organizer URLs use safe DOM links and missing statistics never become zero', () => {
  const {renderRows} = app();
  const tbody = new Element();
  for (const url of ['javascript:alert(1)', 'data:text/html,example', 'https://user:password@example.org/', 'https://a.test/\n']) {
    renderRows(tbody, [{...ride, url}]);
    const title = tbody.children[0].children[1];
    assert.equal(title.children.length, 0);
    assert.equal(title.textContent, ride.title);
  }
  renderRows(tbody, [ride]);
  const cells = tbody.children[0].children;
  const link = cells[1].children[0];
  assert.equal(link.textContent, ride.title + ' ↗');
  assert.equal(link.href, ride.url);
  assert.equal(link.rel, 'noopener noreferrer');
  assert.equal(cells[2].textContent, '—');
  assert.equal(cells[3].textContent, '—');
});

test('headers and stale open tabs cannot offer a download after the start', async () => {
  const {init, dom, advance} = app([ride, {...ride, unverified:true}]);
  await init();
  assert.match(dom.subtitle.textContent, /^1 upcoming ride /);
  const tbody = dom.days.children[0].children[1].body;
  const button = tbody.children[0].children[4].children[0];
  advance(30 * 60000);
  button.events.click(); // blocked before a Blob or URL is created
  assert.equal(dom.days.children.length, 0);
  assert.match(dom.subtitle.textContent, /^0 upcoming rides /);
  assert.equal(dom.status.hidden, false);
  assert.equal(dom['unit-toggle'].hidden, true);
});
