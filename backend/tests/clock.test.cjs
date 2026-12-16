// Exercise the app's own calendar helpers with no network, clock or DOM dependency.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const code = html.slice(html.indexOf('function denverWallTime('), html.indexOf('// The Add to calendar button opens'));
const {denverToday, rideInstant, eligibleRides, rideCalendarEvent, raceCalendarEvent, calendarText, googleCalendarUrl} =
  vm.runInNewContext(code + '\n({denverToday, rideInstant, eligibleRides, rideCalendarEvent, raceCalendarEvent, calendarText, googleCalendarUrl})',
    {URL, URLSearchParams, TextEncoder, rideLink: r => 'https://example.org/#ride=' + encodeURIComponent(r.id)});

const ride = {
  id:'club-123', club_name:'Example Club', title:'Coffee loop', date:'2026-03-08 01:30',
  starting_location:[39.75, -105], url:'https://example.org/event/123',
};

test('a visitor abroad sees Denver dates and the same elapsed ride duration at spring forward', () => {
  const previous = process.env.TZ;
  try {
    for (const zone of ['Asia/Tokyo', 'UTC', 'America/Denver']) {
      process.env.TZ = zone;
      assert.equal(denverToday(Date.parse('2026-03-08T06:59:59Z')), '2026-03-07');
      assert.equal(denverToday(Date.parse('2026-03-08T07:00:00Z')), '2026-03-08');
      assert.equal(denverToday(Date.parse('2026-03-09T06:00:00Z')), '2026-03-09');
      const ev = rideCalendarEvent(ride);
      assert.equal(ev.start, '20260308T083000Z'); // 01:30 MST
      assert.equal(ev.end, '20260308T103000Z');   // 04:30 MDT
      assert.ok(Number.isNaN(rideInstant({date:'2026-03-08 02:30'}))); // never occurred
      assert.ok(Number.isNaN(rideInstant({date:'2026-02-30 07:00'})));
    }
  } finally {
    if (previous === undefined) delete process.env.TZ;
    else process.env.TZ = previous;
  }
});

test('fall overlap prefers explicit offsets, legacy wall times use first occurrence', () => {
  const legacy = {...ride, date:'2026-11-01 01:30'};
  const early = {...legacy, starts_at:'2026-11-01T01:30:00-06:00'};
  const late = {...legacy, starts_at:'2026-11-01T01:30:00-07:00'};
  assert.equal(rideInstant(legacy), rideInstant(early));
  assert.equal(rideInstant(late) - rideInstant(early), 3600000);
  assert.equal(rideInstant({...legacy, starts_at:'2026-11-01T08:30:00Z'}), rideInstant(late));
  assert.ok(Number.isNaN(rideInstant({...legacy, starts_at:'2026-11-01T01:30:00'})));
  assert.ok(Number.isNaN(rideInstant({...legacy, starts_at:'2026-11-01T09:30:00Z'})));
  assert.deepEqual(eligibleRides([early, late], Date.parse('2026-11-01T08:00:00Z')), [late]);
  assert.match(calendarText(rideCalendarEvent(late)), /DTSTART:20261101T083000Z/);
});

test('only seven Denver calendar dates and upcoming, uncancelled rides are shown', () => {
  const now = Date.parse('2026-10-31T00:00:00-06:00');
  const first = {...ride, date:'2026-10-31 00:01'};
  const last = {...ride, date:'2026-11-06 23:59'}; // >168h away due to fall back
  const rows = [first, {...first, date:'2026-10-31 00:00'}, {...first, date:'2026-10-30 23:59'},
    {...first, cancelled:true}, {...first, canceled:true}, {...first, status:'CANCELED'},
    {...first, title:'Cancelled — rain'}, last, {...last, date:'2026-11-07 00:00'}];
  assert.deepEqual(eligibleRides(rows, now), [first, last]);
  const spring = Date.parse('2026-03-08T00:00:00-07:00');
  assert.deepEqual(eligibleRides([ride, {...ride, date:'2026-03-15 00:00'}], spring), [ride]);
});

test('an unverified listing expires after exactly 24 elapsed hours, including fall back', () => {
  const old = {...ride, date:'2026-11-02 09:00', unverified:true, verified_at:'2026-10-31T06:00:00-06:00'};
  const expiry = Date.parse('2026-11-01T05:00:00-07:00');
  assert.deepEqual(eligibleRides([old], expiry - 1), [old]);
  assert.deepEqual(eligibleRides([old], expiry), []);
  for (const verified_at of [undefined, '', 'invalid', '2026-11-01T06:00:00-07:00']) {
    assert.deepEqual(eligibleRides([{...old, verified_at}], expiry), []);
  }
});

test('moving a ride changes calendar times but keeps its UID, deep link and directions', () => {
  const moved = {...ride, date:'2026-03-09 07:30', dist_mi:35, pace_mph:14,
    signup_url:'https://example.org/waiver', signup_label:'Waiver', unverified:true};
  const ev = rideCalendarEvent(moved);
  assert.equal(ev.uid, rideCalendarEvent(ride).uid);
  assert.notEqual(ev.uid, rideCalendarEvent({...moved, id:'other'}).uid);
  const ics = calendarText(ev).replace(/\r\n /g, '');
  assert.match(ics, /UID:club-123@denver-group-rides/);
  assert.match(ics, /DTSTART:20260309T133000Z\r\nDTEND:20260309T160000Z/);
  assert.match(ics, /GEO:39\.75;-105/);
  assert.match(ics, /Unverified ride/);
  assert.match(ics, /Waiver: https:\/\/example.org\/waiver/);
  const google = new URL(googleCalendarUrl(ev)).searchParams;
  assert.equal(google.get('dates'), '20260309T133000Z/20260309T160000Z');
  assert.equal(google.get('ctz'), 'America/Denver');
  assert.equal(google.get('location'), '39.75, -105');
  assert.match(google.get('details'), /#ride=club-123/);
});

test('ICS folds UTF-8 safely, escapes text, and ignores unusable URLs', () => {
  const title = '🚲'.repeat(40) + ',;\r\nATTENDEE:example';
  const ev = rideCalendarEvent({...ride, title, url:'https://example.org/\rATTENDEE:example', signup_url:'javascript:void(0)'});
  const ics = calendarText(ev);
  for (const line of ics.split('\r\n')) assert.ok(Buffer.byteLength(line) <= 75);
  assert.ok(ics.endsWith('END:VCALENDAR\r\n'));
  assert.ok(ics.replace(/\r\n /g, '').includes('🚲'.repeat(40) + '\\,\\;\\nATTENDEE:example'));
  assert.doesNotMatch(ics, /(?:^|[\r\n])(?:ATTENDEE|URL):|javascript:|�/);
});

test('all-day race spans finish on the exclusive next date across DST', () => {
  const ev = raceCalendarEvent({name:'Weekend', date:['2026-10-31', '2026-11-01']});
  assert.match(calendarText(ev), /DTSTART;VALUE=DATE:20261031\r\nDTEND;VALUE=DATE:20261102/);
  const google = new URL(googleCalendarUrl(ev)).searchParams;
  assert.equal(google.get('dates'), '20261031/20261102');
  assert.equal(google.has('ctz'), false);
});

test('a whole publication that stops refreshing cannot advertise healthy rides after 24h', () => {
  const checked = {...ride, date:'2026-11-02 09:00', unverified:false, verified_at:'2026-10-31T06:00:00-06:00'};
  const expiry = Date.parse('2026-11-01T05:00:00-07:00');
  assert.deepEqual(eligibleRides([checked], expiry - 1), [checked]);
  assert.deepEqual(eligibleRides([checked], expiry), []);
  assert.deepEqual(eligibleRides([{...checked, verified_at:undefined}], expiry - 1), []);
});
