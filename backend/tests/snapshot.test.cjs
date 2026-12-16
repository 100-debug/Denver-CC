// Exercise the browser's publication selection with real UTF-8 bytes and SHA-256.
const test = require('node:test');
const assert = require('node:assert/strict');
const {createHash, webcrypto} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const code = html.slice(html.indexOf('let usingBackup ='), html.indexOf('function indexRaces('));
const now = '2026-12-15T10:00:00-07:00';
const later = '2026-12-15T18:00:00Z';
const original = [{id:'abc', title:'Café loop 🚲', date:'2026-12-16 08:30'}];
const moved = [{...original[0], date:'2026-12-16 09:30'}];

function file(data) {
  const bytes = new TextEncoder().encode(JSON.stringify(data, null, 2) + '\n').buffer;
  return {data, bytes};
}
function publication(rows, generated_at = now, sources = []) {
  const rides = file(rows);
  const rides_sha256 = createHash('sha256').update(new Uint8Array(rides.bytes)).digest('hex');
  return {'club_rides.json':rides, 'status.json':file({generated_at, rides_sha256, sources})};
}

function app(primary, backup, crypto = webcrypto) {
  const mirrors = {primary, backup};
  let clock = Date.parse(later);
  const api = vm.runInNewContext(code + `
    ({readSnapshot, syncSchedule,
      state: () => ({feedRows, feedStatus, rideLoadFailed, usingBackup, checkedAt})})
  `, {
    DATA_SOURCES:['primary', 'backup'], crypto, feedStatus:null, rideLoadFailed:false,
    denverToday: () => '2026-12-15', Date:{now: () => clock, parse:Date.parse},
    validRideList: rows => Array.isArray(rows) && rows.every(r => r?.id),
    readAt: async (base, name) => mirrors[base]?.[name] ?? null,
  });
  return {...api, replace(primary, backup) {
    clock += 300000;
    Object.assign(mirrors, {primary, backup});
  }};
}

test('hashes exact ride bytes and falls back as a pair on publication skew', async () => {
  const primary = publication(moved, later);
  // Even semantically equivalent compact JSON is not the file this status describes.
  primary['club_rides.json'].bytes = new TextEncoder().encode(JSON.stringify(moved)).buffer;
  const backup = publication(original);
  const client = app(primary, backup);
  const snapshot = await client.readSnapshot();
  assert.deepEqual(snapshot.rows, original);
  assert.equal(snapshot.status.generated_at, now);
  assert.equal(snapshot.backup, true);
  assert.equal(await client.syncSchedule(), true);
  assert.equal(client.state().usingBackup, true);
  client.replace(publication(moved, later));
  assert.equal(await client.syncSchedule(), true);
  assert.equal(client.state().usingBackup, false);
  assert.deepEqual(client.state().feedRows, moved);
});

test('a mismatching digest is not an undated fallback, even on first load', async () => {
  const mixed = publication(moved);
  mixed['club_rides.json'] = file(original);
  const client = app(mixed, mixed);
  assert.equal(await client.syncSchedule(), false);
  assert.equal(client.state().rideLoadFailed, true);
  assert.equal(client.state().feedRows.length, 0);
  assert.equal(client.state().checkedAt, 0);
});

test('first load can show undated rows but never borrows a timestamp from another mirror', async () => {
  const primary = {'club_rides.json':file(original)};
  const statusOnly = {'status.json':publication(original, later)['status.json']};
  const client = app(primary, statusOnly);
  assert.equal(await client.syncSchedule(), true);
  assert.deepEqual(client.state().feedRows, original);
  assert.equal(client.state().feedStatus, null);
  assert.equal(client.state().usingBackup, true);
  const paired = await app(primary, publication(moved)).readSnapshot();
  assert.deepEqual(paired.rows, moved);
  assert.equal(paired.status.generated_at, now);
  assert.equal(paired.backup, true);
});

test('without browser crypto, a digest-bearing feed cannot be called verified', async () => {
  const snapshot = await app(publication(original), null, null).readSnapshot();
  assert.equal(snapshot.status, null);
  assert.equal(snapshot.backup, true);
});

test('failed refresh preserves the last checked schedule and refuses older or unpaired data', async () => {
  const client = app(publication(original));
  assert.equal(await client.syncSchedule(), true);
  const prior = client.state();
  for (const [primary, backup] of [
    [null, publication(moved, '2026-12-15T16:59:59Z')], // one second older despite the offset
    [{'club_rides.json':file(moved)}, null],
    [publication(moved, 'invalid'), null],
    [{'status.json':publication(moved, later)['status.json']}, null],
    [publication({error:'provider unavailable'}, later), null],
  ]) {
    client.replace(primary, backup);
    assert.equal(await client.syncSchedule(), false);
    const state = client.state();
    assert.equal(state.rideLoadFailed, true);
    assert.equal(state.feedRows, prior.feedRows);
    assert.equal(state.feedStatus, prior.feedStatus);
    assert.equal(state.checkedAt, prior.checkedAt);
  }
  // Unchanged rows still need fresh source health and a cleared transport warning.
  client.replace(publication(original, later, [{club:'A', state:'failed'}]));
  assert.equal(await client.syncSchedule(), false);
  const recovered = client.state();
  assert.equal(recovered.rideLoadFailed, false);
  assert.equal(recovered.feedStatus.generated_at, later);
  assert.equal(recovered.feedStatus.sources[0].state, 'failed');
  assert.ok(recovered.checkedAt > prior.checkedAt);
  client.replace(publication([], '2026-12-15T19:00:00Z', [{club:'A', state:'empty'}]));
  assert.equal(await client.syncSchedule(), true);
  assert.equal(client.state().feedRows.length, 0);
  assert.equal(client.state().rideLoadFailed, false);
});
