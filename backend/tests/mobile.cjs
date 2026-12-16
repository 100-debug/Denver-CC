// CI-only, isolated page. Every request is fulfilled by synthetic fixtures.
// The browser never reaches a club, a map provider or a production deployment.
const {chromium} = require('playwright-core');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');
const read = file => fs.readFileSync(path.resolve(__dirname, '../..', file), 'utf8');
// Denver is still on Oct 31 while the phone in Tokyo is already on Nov 1.
// Pin both clocks so midnight and the fall DST transition cannot move fixtures.
const now = '2026-11-01T00:15:00Z';
const date = '2026-11-01';
const base = {id:'example', club_name:'West Wheelers', region:'denver', title:'Coffee spin',
  date:date+' 10:30', start_name:'Example Café', starting_location:[39.74,-104.99], source:'Meetup',
  url:'https://organizer.invalid/event', ride_type:'road', pace_mph:16, has_route:false, route:[],
  unverified:false, verified_at:now};
const data = {'club_rides.json':[base, {...base,id:'other',title:'Trail spin',region:'boulder',
    pace_mph:null,unverified:true}], 'races.json':[],
  'status.json':{generated_at:now, sources:[{provider:'test',club:'Trail',state:'failed',retained:1}]}};

async function check(browser, width) {
  const fixtures = structuredClone(data);
  const page = await browser.newPage({viewport:{width,height:width === 320 ? 568 : 844}, hasTouch:true,
    timezoneId:'Asia/Tokyo',serviceWorkers:'block'});
  await page.clock.setFixedTime(new Date(now));
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const file = new URL(route.request().url()).pathname.split('/').at(-1);
    if (file === 'index.html') return route.fulfill({contentType:'text/html',body:read('index.html')});
    if (file === 'planner.css') return route.fulfill({contentType:'text/css',body:read('assets/planner.css')});
    if (file.endsWith('.json')) return route.fulfill({json:fixtures[file] || {}});
    return route.abort();
  });
  try {
    await page.goto('https://fixture.invalid/index.html');
    await page.waitForSelector('#list-panel.open');
    const loc = selector => page.locator(selector);
    const fits = async selectors => {
      for (const selector of selectors) {
        const box = await loc(selector).boundingBox();
        assert.ok(box && box.x >= -1 && box.x + box.width <= width + 1, selector + ' fits ' + width);
      }
    };
    assert.equal(await loc('.list-row').count(), 2);
    await fits(['#mast','#feed-health','#filters-open','#saved-open','.day-column:last-child','#list-panel','#list-body','#area-bar']);
    assert.match(await loc('#list-body').innerText(), /Unverified/);
    assert.equal(await loc('.day-column').first().getAttribute('data-date'),'2026-10-31');
    // Known matches and rides with no posted pace must remain distinguishable.
    const strict = loc('#list-strict');
    const pace = loc('#filter-form select[name=pace]');
    await loc('#filters-open').click();
    await pace.selectOption('steady');
    assert.match(await loc('#filter-summary').textContent(), /1 match · 1 missing pace/i);
    await loc('.apply').click();
    assert.match(await loc('#list-match-summary').innerText(), /1 match · 1 missing pace/i);
    await fits(['#list-match-summary','#list-strict']);
    assert.ok(await loc('#list-body').evaluate(el => el.clientHeight >= 100 && el.scrollWidth <= el.clientWidth + 1),
      'filters and outage warning leave room to read the list without horizontal scrolling');
    assert.equal(await loc('.list-row .missing-fields').count(),1);
    assert.match(await loc('.list-row').filter({hasText:'Trail spin'}).locator('.missing-fields').innerText(), /Pace unknown/i);
    await strict.press('Enter');
    assert.deepEqual(await loc('.list-row .list-title').allTextContents(),['Coffee spin']);
    await strict.tap();
    assert.equal(await loc('.list-row').count(),2);
    await loc('#filters-open').click();
    await pace.selectOption('fast');
    assert.match(await loc('#filter-summary').textContent(), /0 matches · 1 missing pace/i);
    await loc('.apply').click();
    assert.match(await loc('#list-match-summary').innerText(), /0 matches · 1 missing pace/i);
    assert.deepEqual(await loc('.list-row .list-title').allTextContents(),['Trail spin']);
    await strict.tap();
    assert.equal(await loc('.list-row').count(),0);
    assert.ok(await loc('.list-empty').isVisible());
    assert.equal(await loc('.day-column.selected').getAttribute('data-date'),date);
    assert.equal(await strict.innerText(),'Include unknowns');
    await fits(['#list-match-summary','#list-strict']);
    await strict.tap();
    assert.equal(await loc('.list-row').count(),1);
    await loc('#filters-open').click();
    await loc('#filter-clear').click();
    await page.getByText('Coffee spin',{exact:true}).click();
    await loc('#ride-sheet.open').waitFor();
    await loc('#sheet-save').click();
    assert.equal(await loc('#save-label').textContent(), 'Saved');
    assert.match(await loc('#sheet-meta').textContent(), /No route posted/);
    assert.match(await loc('#sheet-directions').getAttribute('href'), /39.74,-104.99/);
    await loc('#sheet-ics').click();
    assert.match(await loc('#sheet-cal-google').getAttribute('href'), /calendar.google.com/);
    await fits(['#sheet-actions','#sheet-cal-google','#sheet-save','#sheet-close']);
    await loc('#sheet-close').click();
    await loc('#filters-open').click();
    await loc('#filter-area').selectOption('boulder');
    await loc('#ride-query').fill('trail');
    await fits(['#ride-filters','#filter-clear','.apply']);
    await loc('.apply').click();
    assert.equal(await loc('.list-row').count(),1);
    await page.reload();
    await page.waitForSelector('#list-panel.open');
    assert.match(await loc('#applied').textContent(), /Boulder/);
    assert.equal(await loc('.list-row').count(),1);
    await loc('#saved-open').click();
    await loc('.saved-item button').first().click();
    assert.equal(await loc('#sheet-title').textContent(), 'Coffee spin');
    await loc('#sheet-close').click();
    assert.equal(await loc('.list-row').count(),1);
    await loc('#filters-open').click();
    await loc('#filter-clear').click();
    assert.equal(await loc('.list-row').count(),2);
    await loc('.day-column').first().click();
    assert.match(await loc('.list-empty').textContent(), /No rides confirmed/);
    await loc('#feed-health').click();
    assert.match(await loc('#feed-issues').textContent(), /Offline/);
    await loc('#health-close').click();
    await loc('#menu-toggle-btn').click();
    await loc('#metric-btn').click();
    assert.equal(await loc('#metric-btn').getAttribute('aria-checked'),'true');
    // A saved ride moves to another day. Its existing sheet and share link
    // must follow the same ID, then close on a successful empty response.
    await loc('#menu-toggle-btn').click();
    await loc('#saved-open').click();
    await loc('.saved-item button').first().click();
    const later = '2026-11-02';
    fixtures['club_rides.json'] = [{...base,date:later+' 11:45', start_name:'Park', starting_location:[39.72,-104.99]}];
    fixtures['status.json'].sources = [];
    await loc('#feed-health').click();
    await loc('#refresh-now').click();
    await page.waitForSelector('#sheet-notice:not(:empty)');
    assert.match(await loc('#sheet-notice').textContent(), /Moved from.*Meetup changed/);
    assert.match(await loc('#sheet-meta').textContent(), /11:45 AM/);
    assert.equal(await loc('.day-column.selected').getAttribute('data-date'),later);
    assert.match(page.url(), /#ride=example$/);
    fixtures['club_rides.json'] = [];
    await loc('#feed-health').click();
    await loc('#refresh-now').click();
    await loc('#list-panel.open').waitFor();
    assert.equal(await loc('.list-row').count(),0);
    assert.match(await loc('.list-empty').textContent(), /No rides listed/);
    assert.equal(await loc('#ride-sheet.open').count(),0);
    assert.deepEqual(errors, []);
    console.log(width + ' px mobile planner passed');
  } catch (e) {
    console.error(errors, (await page.locator('body').innerText()).slice(0,1000));
    throw e;
  } finally { await page.close(); }
}
// Identical names and start times are not enough to select a forecast.
// A second network request could also mix two generations of forecast data.
async function checkForecast(browser) {
  const page = await browser.newPage({viewport:{width:390,height:844}, hasTouch:true, serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  await page.clock.setFixedTime(new Date(now));
  const ride = {...base, has_route:true, dist_mi:5.3, elev_gain_ft:89,
    route:[[39.74,-104.99,1600,1],[39.78,-104.99,1627,1],[39.817,-104.99,1624,1]]};
  const details = {ride_id:ride.id,club_name:ride.club_name,ride_title:ride.title,date:ride.date,
    dist_miles:ride.dist_mi,average_speed_mph:ride.pace_mph,status:'available',
    samples:['10:30','10:50'].map((t,i) => ({timestamp:date+'T'+t+':00-07:00',
      dist_miles:i*ride.dist_mi,lat:ride.route[i*2][0],lon:-104.99,temp_F:55+i,feels_like_F:52+i,
      wind_speed_mph:5,wind_gust_mph:8,wind_dir:'N',rain_chance:0,symbol:'☀',description:'Sunny'}))};
  const fixtures = {'club_rides.json':[ride],'races.json':[],
    'status.json':{generated_at:now,forecast_checked_at:now,sources:[]},
    'detailed_weather.json':{sample_interval_minutes:20,rides:[
      {...details,ride_id:'another',dist_miles:19,average_speed_mph:11},details]}};
  const documents = [], errors = [];
  let reads = 0;
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    const file = url.pathname.split('/').at(-1);
    if (url.pathname === '/detailed_weather/') {
      documents.push(url.href);
      return route.fulfill({contentType:'text/html',body:read('detailed_weather/index.html')});
    }
    if (file === 'index.html') return route.fulfill({contentType:'text/html',body:read('index.html')});
    if (file === 'planner.css') return route.fulfill({contentType:'text/css',body:read('assets/planner.css')});
    if (file === 'detailed_weather.json') reads++;
    if (file.endsWith('.json')) return route.fulfill({json:fixtures[file] || {}});
    return route.abort();
  });
  try {
    await page.goto('https://fixture.invalid/index.html#ride=example');
    await page.locator('#sheet-weather-btn').click();
    const overlay = page.frameLocator('#weather-frame');
    await overlay.getByText(ride.title,{exact:true}).waitFor();
    assert.equal(await overlay.locator('#ride-title').textContent(),ride.title);
    assert.match(await overlay.locator('#ride-subtitle').textContent(), /5\.3 mi/);
    assert.match(await overlay.locator('#weather-note').textContent(), /16\.0 mph/);
    const table = overlay.locator('#forecast-table');
    assert.equal(await table.locator('tbody tr').count(), 2);
    assert.match(await table.innerText(), /55°F/);
    await overlay.locator('#unit-btn').click();
    assert.match(await table.innerText(), /13°C/);
    assert.deepEqual(documents,['https://fixture.invalid/detailed_weather/']);
    assert.equal(await overlay.locator('body').evaluate(el => el.ownerDocument.URL),documents[0]);
    assert.equal(await page.evaluate(() => sessionStorage.getItem('detailedWeatherRoute')),null);
    assert.equal(reads,1);
    await page.goBack();
    await page.locator('#weather-frame').waitFor({state:'detached'});
    assert.equal(page.url(),'https://fixture.invalid/index.html#ride=example');
    assert.equal(await page.locator('#ride-sheet.open #sheet-title').innerText(),ride.title);
    assert.deepEqual(errors,[]);
    console.log('Forecast identity, single read, in-memory handoff and Back passed');
  } finally { await page.close(); }
}

// Load the pinned MapLibre build with a synthetic map. Hold every raster
// request until markers and filters have been exercised, then fail all tiles.
async function checkMap(browser) {
  const page = await browser.newPage({viewport:{width:1080,height:800},serviceWorkers:'block'});
  await page.clock.setFixedTime(new Date(now));
  page.setDefaultTimeout(12000);
  const errors = [];
  let release;
  const failure = new Promise(resolve => { release = resolve; });
  let tileCount = 0;
  const style = {version:8, sources:{test:{type:'raster', tileSize:256,
    tiles:['https://tiles.invalid/{z}/{x}/{y}.png']}},
    layers:[{id:'base',type:'raster',source:'test'}]};
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    const file = url.pathname.split('/').at(-1);
    if (file === 'index.html') return route.fulfill({contentType:'text/html',body:read('index.html')});
    if (file === 'planner.css') return route.fulfill({contentType:'text/css',body:read('assets/planner.css')});
    if (file === 'maplibre-gl.css' || file === 'maplibre-gl.js') {
      return route.fulfill({path:path.resolve('node_modules/maplibre-gl/dist',file)});
    }
    if (file === 'liberty') return route.fulfill({json:style});
    if (url.hostname === 'tiles.invalid') {
      tileCount++;
      await failure;
      return route.fulfill({status:503,body:'Unavailable'});
    }
    if (file.endsWith('.json')) return route.fulfill({json:data[file] || {}});
    return route.abort();
  });
  try {
    await page.goto('https://fixture.invalid/index.html');
    const pins = page.locator('.maplibregl-marker');
    await pins.first().waitFor();
    assert.equal(await pins.count(),2);
    await page.locator('.area-chip').filter({hasText:'Denver'}).click();
    assert.equal(await pins.count(),1);
    await pins.first().click();
    assert.equal(await page.locator('#sheet-title').textContent(), 'Coffee spin');
    await page.locator('#sheet-close').click();
    release();
    await page.waitForSelector('body.list-only #list-panel.open');
    assert.ok(tileCount >= 3);
    assert.equal(await page.locator('.list-row').count(),1);
    assert.match(await page.locator('#list-body').textContent(), /Coffee spin/);
    assert.deepEqual(errors, []);
    console.log('MapLibre start pins, area selection and broken tile provider passed');
  } catch (e) {
    console.error('Tile requests', tileCount, errors, (await page.locator('body').innerText()).slice(0,500));
    throw e;
  } finally { release(); await page.close(); }
}

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    for (const width of [320,390]) await check(browser,width);
    await checkForecast(browser);
    await checkMap(browser);
  }
  finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
