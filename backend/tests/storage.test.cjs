const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const key = 'denver-cc:saved:v1';
const record = expires => ({date:'2026-10-31 08:00', title:'Test ride', expires});
const logic = html.slice(html.indexOf('  const savedKey = '), html.indexOf('  function refreshSavedViews()'));

function open(storage) {
  const events = {};
  const note = {};
  let now = 100;
  const api = vm.runInNewContext(logic + '\n({ids:()=>Array.from(saved.keys()),changeSaved,pruneSaved})', {
    localStorage:storage, document:{getElementById:() => note}, Date:{now:() => now},
    window:{addEventListener:(name,handler) => { events[name] = handler; }}, refreshSavedViews() {},
  });
  return {ids:() => [...api.ids()], change:api.changeSaved, advance:time => { now = time; api.pruneSaved(); },
    notify:key => events.storage({key}), note};
}

function store(rows) {
  const data = new Map([[key,JSON.stringify(rows)],['regionFilter','boulder']]);
  return {getItem:k => data.get(k), setItem:(k,v) => data.set(k,v), ids:() => JSON.parse(data.get(key)).map(r => r[0])};
}

test('opening purges expired and malformed entries from disk, then the running page purges on time', () => {
  const storage = store([['old',record(100)],null,['bad',record('101')],['fresh',record(101)]]);
  const tab = open(storage);
  assert.deepEqual(tab.ids(),['fresh']);
  assert.deepEqual(storage.ids(),['fresh']);
  tab.advance(101);
  assert.deepEqual(tab.ids(),[]);
  assert.deepEqual(storage.ids(),[]);
  assert.equal(storage.getItem('regionFilter'),'boulder');
});

test('a save and an expiry keep another tab’s changes, and a clear event removes the shortlist', () => {
  const storage = store([['soon',record(101)]]);
  const tab = open(storage), other = open(storage);
  other.change('new',record(105));
  tab.change('another',record(106));
  assert.deepEqual(storage.ids(),['soon','new','another']);
  other.advance(101);
  assert.deepEqual(storage.ids(),['new','another']);
  tab.notify(key);
  assert.deepEqual(tab.ids(),['new','another']);
  storage.setItem(key,null);
  tab.notify(null);
  assert.deepEqual(tab.ids(),[]);
});

test('storage errors preserve in-memory changes and never prevent expiry', () => {
  for (const storage of [
    {getItem(){ throw Error('storage blocked'); }},
    {getItem:() => '[]',setItem(){ throw Error('quota exceeded'); }},
  ]) {
    const tab = open(storage);
    tab.change('a',record(101));
    tab.change('b',record(102));
    assert.match(tab.note.textContent,/Storage unavailable/);
    assert.deepEqual(tab.ids(),['a','b']);
    tab.advance(101);
    assert.deepEqual(tab.ids(),['b']);
    tab.advance(102);
    assert.deepEqual(tab.ids(),[]);
  }
});

const routeLogic = html.slice(html.indexOf('  function hasRoute('),html.indexOf('\n',html.indexOf('  function hasRoute(')));
const matchLogic = html.slice(html.indexOf('  function forecastFor('),html.indexOf('  function applyDetailedWeather('));
const forecastFor = vm.runInNewContext(routeLogic + '\n' + matchLogic + '\nforecastFor');
const ride = {id:'short',club_name:'Club A',title:'Sunday ride',date:'2026-11-01 09:00',route:[[39,-105],[39.8,-105]]};
const legacy = {club_name:ride.club_name,ride_title:ride.title,date:ride.date,status:'available',samples:[{}]};
const current = {...legacy,ride_id:ride.id};
const variant = {...ride,id:'long'};

test('forecasts distinguish variants and reject duplicate IDs, stale routes and empty samples', () => {
  const rows = [{...current,ride_id:variant.id},current];
  assert.equal(forecastFor(ride,{rides:rows},[ride,variant]),current);
  for (const rides of [[current,current], [rows[0]], [{...current,date:'2026-11-02 09:00'}],
    [{...current,club_name:'Club B'}], [{...current,samples:[]}], [{...current,status:'not available'}]]) {
    assert.equal(forecastFor(ride,{rides},[ride]),null);
  }
  for (const change of [{unverified:true},{route:[]},{has_route:false}]) {
    assert.equal(forecastFor({...ride,...change},{rides:rows},[ride]),null);
  }
});

test('legacy forecasts require a unique club, title and start on both sides', () => {
  const data = {rides:[{...legacy,club_name:'Club B'},legacy]};
  assert.equal(forecastFor(ride,data,[{...ride,id:'b',club_name:'Club B'},ride]),legacy);
  assert.equal(forecastFor(ride,data,[ride,variant]),null);
  assert.equal(forecastFor(ride,{rides:[legacy,legacy]},[ride]),null);
});
