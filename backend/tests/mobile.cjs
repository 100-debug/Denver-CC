// CI-only, isolated page. Every request is fulfilled by synthetic fixtures.
// The browser never reaches a club, a map provider or a production deployment.
const {chromium} = require('playwright-core');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');
const read = file => fs.readFileSync(path.resolve(__dirname, '../..', file), 'utf8');
const date = new Intl.DateTimeFormat('sv-SE', {timeZone:'America/Denver'}).format(Date.now() + 86400000);
const base = {id:'example', club_name:'West Wheelers', region:'denver', title:'Coffee spin',
  date:date+' 10:30', start_name:'Example Café', starting_location:[39.74,-104.99], source:'Meetup',
  url:'https://organizer.invalid/event', ride_type:'road', has_route:false, route:[]};
const data = {'club_rides.json':[base, {...base,id:'other',title:'Trail spin',region:'boulder',
    unverified:true,verified_at:new Date().toISOString()}], 'races.json':[],
  'status.json':{generated_at:new Date().toISOString(), sources:[{provider:'test',club:'Trail',state:'failed',retained:1}]}};

async function check(browser, width) {
  const fixtures = structuredClone(data);
  const page = await browser.newPage({viewport:{width,height:width === 320 ? 568 : 844}, hasTouch:true,
    timezoneId:'Asia/Tokyo',serviceWorkers:'block'});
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
    const later = new Intl.DateTimeFormat('sv-SE', {timeZone:'America/Denver'}).format(Date.now() + 2*86400000);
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
// Load the pinned MapLibre build with a synthetic map. Hold every raster
// request until markers and filters have been exercised, then fail all tiles.
async function checkMap(browser) {
  const page = await browser.newPage({viewport:{width:1080,height:800},serviceWorkers:'block'});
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
  try { for (const width of [320,390]) await check(browser,width); await checkMap(browser); }
  finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
