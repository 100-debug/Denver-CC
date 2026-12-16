// Synthetic listings only. Keep the real club feed out of the regression suite.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const html = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const code = html.slice(html.indexOf('function hasRoute('), html.indexOf('function readFilters('));
const {rideMatches, summarizeMatches, missingFilters, missingLabel, filtersByDetails} =
  vm.runInNewContext(code + '\n({rideMatches, summarizeMatches, missingFilters, missingLabel, filtersByDetails})');
const ride = {date:'2026-12-16 10:00', title:'Park spin', club_name:'Sample', region:'denver'};
const summary = (rows, filters) => summarizeMatches(rows.filter(row => rideMatches(row, filters)), filters).text;

test('a fast pace search distinguishes zero matches from 23 incomplete listings', () => {
  const rows = Array.from({length:23}, (_, i) => ({...ride, id:String(i), pace_mph:null}));
  rows.push({...ride, id:'steady', pace_mph:15});
  assert.equal(summary(rows, {pace:'fast', unknown:true}), '0 matches · 23 missing pace');
  assert.equal(summary(rows, {pace:'fast', unknown:false}), '0 matches');
  assert.equal(summary(rows, {pace:'steady', unknown:true}), '1 match · 23 missing pace');
  assert.equal(summary(rows, {pace:'steady', unknown:false}), '1 match');
});

test('incomplete results count once and name only missing active criteria', () => {
  const filters = {distance:'medium', pace:'fast', surface:'paved', unknown:true};
  const rows = [
    {...ride, dist_mi:22, pace_mph:18, unpaved_pct:0},
    {...ride, dist_mi:null, unpaved_pct:0},
    {...ride, dist_mi:20, pace_mph:19},
    {...ride, pace_mph:15}, // unposted distance cannot override a confirmed mismatch
  ];
  assert.equal(summary(rows, filters), '1 match · 2 missing details');
  assert.equal(missingLabel(missingFilters(rows[1], filters)), 'Distance and pace unknown');
  assert.equal(missingLabel(missingFilters(rows[2], filters)), 'Surface unknown');
  assert.equal(missingFilters(rows[3], filters), null);
  assert.equal(summary(rows, {...filters, unknown:false}), '1 match');
  assert.equal(summary([ride], {type:'gravel',unknown:true}), '0 matches · 1 missing ride type');
  assert.equal(summary([ride], {climb:'flat',unknown:true}), '0 matches · 1 missing elevation gain');
});

test('filtering by time, meetup or search never treats a mismatch as a possible match', () => {
  const exact = {time:'mid', route:'pin', query:'park', unknown:true};
  assert.equal(filtersByDetails(exact), false);
  assert.equal(rideMatches(ride, exact), true);
  for (const mismatch of [{time:'early'}, {query:'river'}, {route:'posted'}]) {
    assert.equal(rideMatches(ride, {...exact, ...mismatch, pace:'fast'}), false);
  }
  const strict = {surface:'mixed', climb:'flat', unknown:false};
  const varied = {...ride, unpaved_pct:50, elev_gain_ft:0};
  assert.equal(rideMatches(varied, strict), true);
  assert.equal(rideMatches(varied, {...strict, surface:'dirt'}), true);
  assert.equal(rideMatches({...varied, unpaved_pct:49}, {...strict, surface:'dirt'}), false);
});
