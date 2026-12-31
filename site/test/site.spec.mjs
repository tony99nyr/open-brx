// The whole gate for the Open BRX site. Every check asserts something a reader would see.
// Run: npm test (builds first). ONLY=<fragment> runs matching steps.
import { test, expect } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { modes as readModes } from '../lib/facts.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB = path.resolve(HERE, '../../webapp');
const only = process.env.ONLY;
let matched = 0;
const it = (name, fn) => {
  const run = !only || name.includes(only);
  if (run && only) matched++;
  return (run ? test : test.skip)(name, fn);
};

// the one list of old-DSL block names, imported from the build so the two can never drift
const { BLOCK_MARKER } = await import(pathToFileURL(path.resolve(HERE, '../block-names.mjs')).href);

const urls = () => [...fs.readFileSync(path.join(WEB, 'sitemap.xml'), 'utf8')
  .matchAll(/<loc>([^<]+)<\/loc>/g)].map(m => new URL(m[1]).pathname);
const manifest = () => JSON.parse(fs.readFileSync(path.join(WEB, '.site-manifest.json'), 'utf8'));
// which pages are marketing landings (root, /manual) and which are readable doc pages
const layoutOf = u => manifest().layouts[u] || 'doc';
const docUrls = () => urls().filter(u => layoutOf(u) === 'doc');
const landingUrls = () => urls().filter(u => layoutOf(u) !== 'doc');
const DOCS = path.resolve(WEB, '../docs');

function watchErrors(page) {
  const errors = [];
  page.on('pageerror', e => errors.push('pageerror: ' + e.message));
  page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('response', r => { if (r.status() >= 400) errors.push(`http ${r.status()} ${r.url()}`); });
  return errors;
}

it('0 · the build is clean and the server serves it', async ({ request }) => {
  // The build exits before writing when it finds a problem, so asserting `problems: []` here was
  // unfalsifiable. What IS worth checking is that the manifest describes the tree we are serving.
  const m = JSON.parse(fs.readFileSync(path.join(WEB, '.site-manifest.json'), 'utf8'));
  expect(m.ok).toBe(true);
  for (const f of m.files) expect(fs.existsSync(path.join(WEB, f)), `${f} is in the manifest but not on disk`).toBe(true);
  expect((await request.get('/')).headers()['x-site-root']).toBe(WEB);
  expect(urls().length).toBe(m.pages);
});

// one step per page so a failure names the page
for (const u of urls()) {
  it(`1 · renders ${u}`, async ({ page }) => {
    const errors = watchErrors(page);
    await page.goto(u, { waitUntil: 'networkidle' });
    await expect(page.locator('h1')).toHaveCount(1);
    await expect(page.locator('h1')).toBeVisible();

    const text = await page.locator('main').innerText();
    // an unconverted block marker or a TODO means the source is still in the old DSL.
    // The name list lives ONCE, in build.mjs: a second narrower copy here silently omitted
    // `download`, `pricing-tiers` and `audio-player`.
    expect(text, 'leftover block marker').not.toMatch(BLOCK_MARKER);
    expect(text, 'TODO reached a page').not.toMatch(/TODO/);
    expect(text, 'em dash reached a page').not.toMatch(/—/);
    // provenance marks are gone from the published prose
    expect(text, 'provenance badge reached a page').not.toMatch(/[✅📖🔍👥🧪📐🚧]/u);
    expect(text, 'src: citation reached a page').not.toMatch(/\bsrc:/);
    // the hard rule in CLAUDE.md: LaserTagMods is credited on every public page
    await expect(page.locator('footer')).toContainText('LaserTagMods (JEDGE / JBOX)');

    expect(errors).toEqual([]);
  });
}

it('1b · a doc page opens with its title, and the menus show where it is', async ({ page }) => {
  // A sibling-links row above the <h1> read as a second navigation bar under the first, so where
  // else to go lives in the menus and in the side list, and the article opens with its title.
  expect(landingUrls().length, 'the site publishes no landing pages').toBeGreaterThan(1);
  for (const u of docUrls()) {
    await page.goto(u);
    const first = page.locator('article > *').first();
    expect(await first.evaluate(e => e.tagName), `${u} does not open with its title`).toBe('H1');
    // one menu is marked as this page's group, and one link in it as this page
    await expect(page.locator('.menu.here'), `${u}: no menu is marked`).toHaveCount(1);
    expect(await page.locator('.menu a[aria-current="page"]').evaluateAll(as => as.map(a => a.getAttribute('href'))), `${u}: the current-page mark`).toEqual([u]);
    // a wide screen lists the group beside the page; a narrow one names the group above the title
    const group = (await page.locator('.menu.here summary').textContent()).trim();
    const wide = page.viewportSize().width >= 1180;
    await expect(page.locator('.side')).toBeVisible({ visible: wide });
    await expect(page.locator('main > .group')).toBeVisible({ visible: !wide });
    expect((await page.locator(wide ? '.side > p' : 'main > .group').textContent()).trim()).toBe(group);
    if (wide) expect(await page.locator('.side a[aria-current="page"]').getAttribute('href')).toBe(u);
  }
});

it('1c · every page has the same bar, and every page is one menu away', async ({ page }) => {
  const read = sel => page.locator(sel).evaluateAll(as => as.map(a => `${a.getAttribute('href')} ${(a.querySelector('span') || a).textContent.trim()}`));
  await page.goto('/');
  const bar = await read('.menu a');
  expect(await page.locator('.menu summary').allTextContents()).toEqual(['The game', 'Host a game', 'BRX manual', 'Help']);
  // the four menus hold every page of the site; the wordmark is the way home
  expect(urls().filter(u => u !== '/' && !bar.some(l => l.startsWith(u + ' '))), 'pages in no menu').toEqual([]);
  for (const u of urls()) {
    await page.goto(u);
    expect(await read('.menu a'), `${u}: the bar differs from the front page`).toEqual(bar);
    expect(await read('.sitemap a'), `${u}: the footer site map differs from the menus`).toEqual(bar);
    expect(await page.locator('.wm').getAttribute('href'), `${u}: the wordmark does not go home`).toBe('/');
    expect(await page.locator('.top-cta').getAttribute('href')).toBe('/download/');
    expect(await page.locator('#q').count(), `${u}: search box`).toBe(1);
  }
});

it('1d · from the platform page the host guide is two clicks, and the menus close again', async ({ page }) => {
  await page.goto('/platform/', { waitUntil: 'networkidle' });
  const phone = await page.locator('.burger').isVisible();
  const menu = name => page.locator('.menu', { has: page.locator('summary', { hasText: name }) });
  if (phone) {
    await page.locator('.burger').click();
    await expect(menu('The game').locator('ul'), 'a phone opens the group you are in').toBeVisible();
  } else {
    // one row at every width with the full bar, also the narrowest
    for (const width of [961, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await page.locator('.top').evaluate(e => e.offsetHeight), `the bar wraps at ${width}px`).toBeLessThan(80);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `the page scrolls sideways at ${width}px`).toBeLessThanOrEqual(0);
    }
    await menu('Help').locator('summary').click();
    await expect(menu('Help').locator('ul')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(menu('Help').locator('ul')).toBeHidden();
    await expect(menu('Help').locator('summary'), 'Escape gives the focus back').toBeFocused();
    await menu('Help').locator('summary').click();
    await page.mouse.click(20, 600);   // clear of the open menu
    await expect(menu('Help').locator('ul'), 'a click on the page closes the menu').toBeHidden();
    await menu('Help').locator('summary').click();
  }
  await page.evaluate(() => document.querySelectorAll('.menu').forEach(m => m.removeAttribute('name')));   // as an older browser sees it
  await menu('Host a game').locator('summary').click();
  await expect(page.locator('.menu[open]'), 'two menus are open').toHaveCount(1);
  await menu('Host a game').locator('a', { hasText: 'Host a game day' }).click();
  await expect(page).toHaveURL(/\/docs\/host\/$/);
});

it('1e · an open menu never covers what the reader went to', async ({ page }) => {
  await page.goto('/manual/dev/', { waitUntil: 'networkidle' });
  const phone = await page.locator('.burger').isVisible();
  if (phone) await page.locator('.burger').click();
  // a search hit on this same page: its heading is on screen, under the bar
  await page.locator('#q').fill('$WEAP');
  const hit = page.locator('#results a[href^="/manual/dev/#"]').first();
  const id = decodeURIComponent((await hit.getAttribute('href')).split('#')[1]);
  await hit.click();
  await expect(page.locator('#results')).toBeHidden();
  if (phone) await expect(page.locator('.topnav')).toBeHidden();
  await expect.poll(() => page.evaluate(i => { const y = document.getElementById(i).getBoundingClientRect().top; return y >= document.querySelector('.top').offsetHeight && y < innerHeight / 2; }, id)).toBe(true);
  // the focus leaves the bar: the menu closes
  const last = page.locator('.menu summary').last();
  if (phone) await page.locator('.burger').click(); else await last.click();
  const end = phone ? page.locator('.top-cta') : last;
  await end.focus();
  for (let i = 0; i < 12 && await page.evaluate(() => !!document.activeElement.closest('.top')); i++) await page.keyboard.press('Tab');
  await expect(page.locator('.menu[open]')).toHaveCount(0);
  if (phone) await expect(page.locator('.topnav')).toBeHidden();
  // Back to where the reader was on this page
  if (phone) await page.locator('.burger').click(); else await last.click();
  await page.goBack();
  await expect(page.locator('.menu[open]')).toHaveCount(0);
  // Back restores the page: the menu is shut
  if (phone) await page.locator('.burger').click(); else await last.click();
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
  await expect(page.locator('.menu[open]')).toHaveCount(0);
});

it('1f · search finds the front pages, and its shortcut works where the box is in the menu', async ({ page }) => {
  await page.goto('/platform/', { waitUntil: 'networkidle' });
  await page.keyboard.press('/');
  await expect(page.locator('#q')).toBeFocused();
  for (const [q, to] of [['platform', '/platform/'], ['arsenal', '/arsenal/'], ['open brx', '/'], ['unlocked', '/']]) {
    await page.locator('#q').fill(q);
    await expect(page.locator(`#results a[href="${to}"]`), `"${q}" does not find ${to}`).toBeVisible();
  }
  // Escape from a result goes back to the box
  await page.locator('#results a').first().focus();
  await page.keyboard.press('Escape');
  await expect(page.locator('#results')).toBeHidden();
  await expect(page.locator('#q')).toBeFocused();
  // a slow index does not open a list that the reader already left
  let go; const gate = new Promise(r => { go = r; });
  await page.route('**/data/search.json', async r => { await gate; await r.continue(); });
  await page.reload({ waitUntil: 'load' });
  await page.keyboard.press('/');
  await page.locator('#q').fill('teal');
  await page.locator('#q').evaluate(q => q.closest('.top').parentElement.querySelector('h1').click());   // a click on the page: the text stays in the box
  const got = page.waitForResponse('**/data/search.json');
  go(); await (await got).finished();
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  await expect(page.locator('#results')).toBeHidden();
});

it('1g · without JavaScript the menus still work, and the error page keeps its width', async ({ browser, page }) => {
  const size = page.viewportSize();
  const ctx = await browser.newContext({ javaScriptEnabled: false, viewport: page.viewportSize(), baseURL: new URL(process.env.BASE_URL || test.info().project.use.baseURL).origin });
  const bare = await ctx.newPage();
  await bare.goto('/platform/');
  await expect(bare.locator('.burger')).toBeHidden();
  await bare.locator('.menu summary', { hasText: 'Host a game' }).click();
  await bare.locator('.menu a', { hasText: 'Host a game day' }).click();
  await expect(bare).toHaveURL(/\/docs\/host\/$/);
  await ctx.close();
  // the script does not arrive, or the browser cannot read it: the same
  for (const broken of [r => r.abort(), r => r.fulfill({ contentType: 'text/javascript', body: 'let = = 1' })]) {
    await page.route('**/assets/site.*.js', broken);
    await page.goto('/platform/');
    await expect(page.locator('.burger')).toBeHidden();
    await expect(page.locator('.menu summary').first()).toBeVisible();
    await page.unroute('**/assets/site.*.js');
  }
  // high zoom leaves a very small screen: the last menu can still be reached
  await page.setViewportSize({ width: 320, height: 180 });
  await page.goto('/platform/');
  await page.locator('.burger').click();
  await page.locator('.menu summary').last().click();
  await page.locator('.menu a', { hasText: 'Credits' }).click();
  await expect(page).toHaveURL(/\/credits\/$/);
  await page.setViewportSize(size);
  await page.goto('/404.html');
  expect(await page.locator('main').evaluate(m => m.offsetWidth)).toBeGreaterThan(Math.min(page.viewportSize().width, 900) - 1);
});

it('2 · every internal link resolves', async ({ page, request }) => {
  const seen = new Set();
  const bad = [];
  for (const u of urls()) {
    await page.goto(u);
    const hrefs = await page.locator('a[href^="/"]').evaluateAll(as => as.map(a => a.getAttribute('href')));
    for (const h of hrefs) {
      if (seen.has(h)) continue;
      seen.add(h);
      const r = await request.get(h);
      if (!r.ok()) bad.push(`${u} -> ${h} (${r.status()})`);
    }
  }
  expect(bad).toEqual([]);
});

// 2b (the external links are reachable) moved to site/tools/check-external-links.mjs and CI's `external-links`
// job (2026-10-10): it depends on other hosts, and it timed out a lander gate while GitHub answered 503/504.

it('3 · every markdown twin is byte-for-byte the manual file it came from', async ({ request }) => {
  // The twins and llms-full.txt are what llms.txt exists to serve. Asserting "a file exists and has
  // an H1" let a twin carrying entirely the wrong page pass, so compare the actual bytes.
  const map = manifest().twins;
  expect(Object.keys(map).length, 'the build published no twin map').toBe(urls().length);
  const full = await (await request.get('/llms-full.txt')).text();
  for (const [twin, file] of Object.entries(map)) {
    const r = await request.get(twin);
    expect(r.ok(), `${twin} missing`).toBe(true);
    const served = await r.text();
    const source = fs.readFileSync(path.join(DOCS, file), 'utf8');
    expect(served, `${twin} is not ${file}`).toBe(source);
    expect(full.includes(source), `llms-full.txt is missing ${file}`).toBe(true);
  }
});

it('4a · the arsenal publishes CAPTURED wire values, never the rebalanced UI bars', async ({ request }) => {
  // weapons.json carries two different things: each weapon's captured $WEAP frame (Callsign truth)
  // and Open BRX's own rebalanced dmg/rof/rng, which are 0-100 UI BARS. Publishing the latter under
  // a heading like "Damage" stated Assault Rifle 8 where the wire says 9, on a page titled "The
  // complete Callsign arsenal". Every published number must come off the frame.
  const src = JSON.parse(fs.readFileSync(path.join(WEB, '../mcp/brx_mcp/mc/weapons.json'), 'utf8')).weapons;
  const rows = await (await request.get('/data/weapons.json')).json();

  // only weapons Callsign actually shipped: the Open BRX sidearms carry a copied frame
  expect(rows.length).toBe(src.filter(w => w.captured && w.capture?.frame).length);
  for (const bad of ['Glock-18', 'USP-S', 'Desert Eagle']) {
    expect(rows.find(r => r.name === bad), `${bad} is not a Callsign weapon`).toBeUndefined();
  }

  // every published number equals its token in that weapon's own frame
  const TOK = { dmg: 5, cycle_ms: 14, mag: 16, reserve: 17, reload_ms: 18, heat: 24, sound: 27 };   // reserve is t17, the rounds the player carries; t40 is half of it (what a bare $WEAP leaves until $SPAWN)
  const drift = [];
  for (const r of rows) {
    const f = src.find(w => w.weapon_id === r.id).capture.frame.split(',');
    for (const [field, n] of Object.entries(TOK)) {
      const wire = f[n + 1];
      const got = r[field];
      // 32768 is an unlimited flag, not a count
      const want = field === 'sound' ? wire
        : (field === 'reserve' && Number(wire) === 32768) ? 'unlimited' : Number(wire);
      if (String(got) !== String(want)) drift.push(`${r.name}.${field}: published ${got}, wire ${wire}`);
    }
  }
  expect(drift, 'published values that do not match the captured wire frame').toEqual([]);

  // and the bar fields must never reach the page
  for (const f of ['rof', 'rng', 'htk', 'ttk_ms']) {
    expect(rows.some(r => f in r), `${f} is a rebalanced UI bar and must not be published`).toBe(false);
  }
  // three the old published table pinned
  const by = n => rows.find(r => r.name === n);
  expect(by('Assault Rifle')).toMatchObject({ dmg: 9, cycle_ms: 100, mag: 32, reserve: 384, sound: 'R01' });
  // no weapon may publish the raw unlimited flag as a round count
  expect(rows.filter(r => r.reserve === 32768).map(r => r.name), 'raw 32768 published').toEqual([]);
  expect(by('Charge Rifle')).toMatchObject({ sound: 'E03', cycle_ms: 1250, heat: 14 });
});

it('4b · sound durations in the prose match the generated table cell for cell', async ({ request }) => {
  // sounds.md hand-lists ~31 notable ids with durations taken from the APP's Sounds.json, while the
  // table below them is built from the real ON-GUN files. Seven disagreed, both visible at once.
  const rows = await (await request.get('/data/sounds.json')).json();
  const len = Object.fromEntries(rows.map(r => [r.id, r.len]));
  const md = fs.readFileSync(path.resolve(WEB, '../docs/manual/sounds.md'), 'utf8');
  const bad = [];
  let checked = 0;
  for (const line of md.split('\n')) {
    if (!line.startsWith('|')) continue;
    const c = line.replace(/^\||\|$/g, '').split('|').map(x => x.trim());
    const id = (c[0] || '').match(/^`?([A-Z][A-Z0-9_]{1,6})`?$/)?.[1];
    if (!id || !(id in len)) continue;
    const cell = c.find(x => /^\d+\.\d+\s*s$/.test(x));
    if (!cell) continue;
    checked++;
    const stated = parseFloat(cell);
    if (Math.abs(stated - len[id]) > 1e-9) bad.push(`${id}: prose ${stated}s, table ${len[id]}s`);
  }
  expect(checked, 'found no duration cells to check').toBeGreaterThan(20);
  expect(bad, 'prose durations that disagree with the generated table').toEqual([]);
});

it('4c · the public sound data preserves the complete catalog, not only labels', async ({ request }) => {
  const published = await (await request.get('/data/sounds.json')).json();
  const source = JSON.parse(fs.readFileSync(path.resolve(DOCS, '../mcp/brx_mcp/data/sound_catalog.json'), 'utf8'));
  expect(published).toHaveLength(source.sounds.length);
  expect(published.filter(r => r.on_gun)).toHaveLength(source.count_on_gun);
  expect(published.filter(r => !r.on_gun)).toHaveLength(source.count_app_only);
  expect(published.filter(r => r.on_gun && !r.in_app)).toHaveLength(468);

  const byId = new Map(published.map(r => [r.id, r]));
  for (const sound of source.sounds) {
    const row = byId.get(sound.id);
    expect(row, `${sound.id} was dropped from the public data`).toBeTruthy();
    for (const field of ['duration_s', 'on_gun', 'in_app', 'kind', 'category', 'speaker', 'description', 'shape', 'transcript_verified_by_ear']) {
      expect(row, `${sound.id} public row has no ${field}`).toHaveProperty(field);
    }
    expect(row.category, `${sound.id} has no public category`).toBe(sound.category);
    expect(row.description, `${sound.id} has no public description`).toBe(sound.description);
    expect(row.shape, `${sound.id} lost its acoustic measurements`).toEqual(sound.shape || null);
  }

  expect(byId.get('VA46')).toMatchObject({
    known_use: expect.stringContaining("Life's depleted"),
    transcript: "Life's depleted.",
    category: 'voice:status_health',
  });
  expect(byId.get('E_J10')).toMatchObject({
    availability: expect.stringContaining('App list only'), play: '', on_gun: false, in_app: true,
  });
  expect(byId.get('V116')).toMatchObject({
    transcript: 'gained the lead', transcript_verified_by_ear: true,
  });
  expect(published.every(r => !JSON.stringify(r).includes('Tony')), 'private bench name reached public data').toBe(true);
  expect(byId.get('A01').play).toBe('$PLAY,A01,4,6,,,,,*');
  expect(published.filter(r => r.on_gun).every(r => /^\$PLAY,[A-Z0-9_]+,4,6,,,,,\*$/.test(r.play)),
    'an on-gun row has a silent or malformed play command').toBe(true);
});

it('4 · the weapons table loads rows and filters', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/gameplay/');
  const dt = page.locator('.dt[data-table="weapons"]');
  await expect(dt).toBeVisible();
  await expect(dt.locator('tbody tr')).not.toHaveCount(0);
  const all = await dt.locator('tbody tr').count();
  await dt.locator('[data-search]').fill('zzzznotaweapon');
  await expect(dt.locator('[data-count]')).toContainText('0 of');
  await dt.locator('[data-search]').fill('');
  await expect(dt.locator('tbody tr')).toHaveCount(all);
  expect(errors).toEqual([]);
});

it('5 · the sound bank loads rows, filters, and pages', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/sounds/');
  const dt = page.locator('.dt[data-table="sounds"]');
  await expect(dt).toBeVisible();
  await expect(dt.locator('[data-count]')).toContainText('rows');
  const first = await dt.locator('tbody tr').count();
  await dt.locator('[data-more]').click();
  expect(await dt.locator('tbody tr').count()).toBeGreaterThan(first);
  expect(errors).toEqual([]);
});

it('5b · sound.md links to the sound bank where its table used to be', async ({ page, request }) => {
  await page.goto('/manual/sound/');
  const link = page.locator('article a[href="/manual/sounds/"]');
  await expect(link).toBeVisible();
  // the old page no longer carries the full table itself
  await expect(page.locator('.dt[data-table="sounds"]')).toHaveCount(0);
  expect((await request.get('/manual/sounds')).ok()).toBe(true);
});

it('5c · a community label is shown, marked unconfirmed, and searchable', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/sounds/');
  const dt = page.locator('.dt[data-table="sounds"]');
  await expect(dt).toBeVisible();
  await expect(dt.locator('[data-count]')).toContainText('rows');

  // A103 carries a NEW_LABEL community label with no meaning of our own: search finds it by the
  // community label text alone, and the cell marks it as a community label, unconfirmed.
  await dt.locator('[data-search]').fill('buble shield');
  const row = dt.locator('tbody tr', { hasText: 'A103' });
  await expect(row).toBeVisible();
  await expect(row.locator('i.community')).toContainText('community label');
  await expect(row.locator('i.community')).toContainText('unconfirmed');
  await expect(row.locator('i.community')).toContainText('buble shield');
  expect(errors).toEqual([]);
});

it('5d · a NOISE-flagged id shows the reported-broken flag', async ({ page }) => {
  await page.goto('/manual/sounds/');
  const dt = page.locator('.dt[data-table="sounds"]');
  await dt.locator('[data-search]').fill('HM10');
  const row = dt.locator('tbody tr').filter({ has: page.getByText('HM10', { exact: true }) });
  await expect(row).toBeVisible();
  await expect(row.locator('i.community')).toContainText('reported broken since v4.30, pending an ear check');
});

it('5e · categories, acoustic analysis and by-ear notes are visible and searchable', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/sounds/');
  const dt = page.locator('.dt[data-table="sounds"]');
  await expect(dt.locator('th', { hasText: 'AI category' })).toBeVisible();

  // This phrase exists only in the bench listener note. Finding it proves search covers the full
  // record, and the rendered row proves category, review confidence and measurements survived.
  await dt.locator('[data-search]').fill('heavy electrical weapon or power source humming');
  const row = dt.locator('tbody tr', { hasText: 'L02' });
  await expect(row).toBeVisible();
  await expect(row).toContainText('fx:electrical');
  await expect(row).toContainText('Checked by ear');
  await expect(row).toContainText('Listening note');
  await expect(row).toContainText('Audio measurements');

  // Known use and transcript coexist; the old projection hid the transcript whenever known_use won.
  await dt.locator('[data-search]').fill('VA46');
  const voice = dt.locator('tbody tr', { hasText: 'VA46' });
  await expect(voice).toContainText('Known use');
  await expect(voice).toContainText('Machine transcript');
  await expect(voice).toContainText("Life's depleted");

  // A row-level listening review does not imply that Whisper's words were checked.
  await dt.locator('[data-search]').fill('VA2');
  const unchecked = dt.locator('tbody tr').filter({ has: page.getByText('VA2', { exact: true }) });
  await expect(unchecked).toContainText('Checked by ear');
  await expect(unchecked).toContainText('Speaker: Announcer (male)');
  await expect(unchecked).toContainText('Machine transcript (unchecked)');
  await expect(unchecked).not.toContainText('Transcript (checked by ear)');

  await dt.locator('[data-search]').fill('V116');
  const checked = dt.locator('tbody tr').filter({ has: page.getByText('V116', { exact: true }) });
  await expect(checked).toContainText('Transcript (checked by ear)');
  await expect(checked).toContainText('gained the lead');

  // Search indexes values, not implementation property names or boolean values.
  await dt.locator('[data-search]').fill('transcript_verified_by_ear');
  await expect(dt.locator('[data-count]')).toContainText('0 of');
  expect(errors).toEqual([]);
});

it('5f · each sound remains a self-contained card at phone width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/manual/sounds/');
  const dt = page.locator('.dt[data-table="sounds"]');
  await dt.locator('[data-search]').fill('VA2');
  const row = dt.locator('tbody tr').filter({ has: page.getByText('VA2', { exact: true }) });
  await expect(row).toContainText('VA2');
  await expect(row).toContainText('Machine transcript (unchecked)');
  const geometry = await row.evaluate(el => ({
    rowWidth: el.getBoundingClientRect().width,
    viewportWidth: document.documentElement.clientWidth,
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  }));
  expect(geometry.rowWidth).toBeLessThanOrEqual(geometry.viewportWidth);
  expect(geometry.overflow).toBeLessThanOrEqual(1);
});

it('6 · a data table that cannot load says so instead of sitting empty', async ({ page }) => {
  await page.route('**/data/weapons.json', r => r.fulfill({ status: 500, body: 'nope' }));
  await page.goto('/manual/gameplay/');
  await expect(page.locator('.dt[data-table="weapons"] [data-count]')).toContainText('could not load');
  await expect(page.locator('.dt[data-table="weapons"] tbody')).toContainText('/data/weapons.json');
});

it('6b · search finds a symbol and lands on the section that defines it', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/hardware/', { waitUntil: 'networkidle' });
  // the index is lazy: nobody pays for search until they use it
  expect(await page.evaluate(() =>
    performance.getEntriesByType('resource').filter(r => r.name.includes('search.json')).length),
    'search index loaded before anyone searched').toBe(0);

  await page.keyboard.press('/');                       // the convention on a reference site
  expect(await page.evaluate(() => document.activeElement?.id)).toBe('q');
  await page.keyboard.type('$SIR');
  await expect(page.locator('#results a').first()).toBeVisible();

  // a symbol must rank its DEFINING section first, not a page that mentions it in passing
  const top = page.locator('#results a').first();
  await expect(top.locator('.r-h')).toContainText('$SIR');
  const href = await top.getAttribute('href');
  expect(href, 'result should point at a heading anchor').toMatch(/^\/manual\/dev\/#/);

  await Promise.all([page.waitForURL(u => u.pathname === '/manual/dev/'), page.keyboard.press('Enter')]);
  // the anchor must exist AND clear the sticky header
  const y = await page.evaluate(() => {
    const el = document.querySelector(decodeURIComponent(location.hash));
    return el ? Math.round(el.getBoundingClientRect().top) : null;
  });
  expect(y, 'the anchor a result points at does not exist').not.toBeNull();
  const headerH = await page.evaluate(() => document.querySelector('.top').offsetHeight);
  expect(y, `the anchor lands under the ${headerH}px sticky header`).toBeGreaterThanOrEqual(headerH);
  expect(errors).toEqual([]);
});

it('6c · search says so when nothing matches and when the index will not load', async ({ page }) => {
  await page.goto('/manual/');   // the manual's front door carries the search box in its hero
  await page.locator('#q').fill('zzzznotathing');
  await expect(page.locator('#results')).toContainText('Nothing matches');

  await page.route('**/data/search.json', r => r.fulfill({ status: 500, body: 'no' }));
  await page.reload();
  await page.locator('#q').fill('teal');
  await expect(page.locator('#results')).toBeVisible();
  await expect(page.locator('#results')).toContainText('could not load');
  // the next key tries again
  await page.unroute('**/data/search.json');
  await page.locator('#q').press('End'); await page.locator('#q').pressSequentially(' ');
  await expect(page.locator('#results a').first()).toBeVisible();
});

it('6d · a search box renders a query as text, never as markup', async ({ page }) => {
  // Both search inputs build their "nothing matches" message with innerHTML. The data-table one
  // interpolated the raw query and put a live <img> from user input into the DOM.
  const payload = '<img src=x onerror="window.__x=1">';
  await page.goto('/manual/gameplay/', { waitUntil: 'networkidle' });

  const dt = page.locator('.dt[data-table="weapons"]');
  await dt.locator('[data-search]').fill(payload);
  await expect(dt.locator('[data-count]')).toContainText('0 of');
  expect(await dt.locator('tbody img, tbody script').count(), 'table search injected markup').toBe(0);
  await expect(dt.locator('tbody')).toContainText('img src=x');

  await page.locator('#q').fill(payload);
  await page.waitForTimeout(250);
  expect(await page.locator('#results img, #results script').count(), 'site search injected markup').toBe(0);
  expect(await page.evaluate(() => !!window.__x), 'an injected handler ran').toBe(false);
});

it('6e · the phone menu opens, closes and keeps the header small', async ({ page }, testInfo) => {
  const phone = testInfo.project.name === 'phone';
  await page.goto('/manual/dev/', { waitUntil: 'networkidle' });
  const burger = page.locator('.burger');
  const nav = page.locator('.topnav');
  if (!phone) {
    expect(await burger.isVisible(), 'the burger should be a phone control only').toBe(false);
    await expect(nav).toBeVisible();
    return;
  }
  // nine links wrapped to three rows and made the header a quarter of the screen
  const h = await page.evaluate(() => document.querySelector('.top').offsetHeight);
  expect(h, `the header is ${h}px, too much of a 780px screen`).toBeLessThan(140);
  await expect(nav).toBeHidden();
  await burger.click();
  await expect(nav).toBeVisible();
  expect(await burger.getAttribute('aria-expanded')).toBe('true');
  const small = await nav.locator('summary, a:visible').evaluateAll(as => as.filter(a => a.getBoundingClientRect().height < 44).length);
  expect(small, 'nav links below a 44px tap target').toBe(0);
  await page.keyboard.press('Escape');
  await expect(nav).toBeHidden();
  expect(await page.evaluate(() => document.activeElement?.className)).toContain('burger');
});

it('7 · the theme toggle changes the page and survives navigation', async ({ page }) => {
  await page.goto('/manual/hardware/');
  const before = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await page.locator('.theme').click();
  const after = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(after).not.toBe(before);
  const theme = await page.evaluate(() => document.documentElement.dataset.theme);
  await page.goto('/manual/hardware/');
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe(theme);
  // the landings are dark by design and carry no toggle, whatever the reader chose on a doc page
  for (const u of ['/', '/manual/']) {
    await page.goto(u, { waitUntil: 'networkidle' });
    expect(await page.locator('.theme').count(), `a theme toggle leaked onto ${u}`).toBe(0);
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe('rgb(7, 9, 13)');
  }
});

it('8 · on a phone the page never scrolls sideways', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  for (const u of urls()) {
    await page.goto(u);
    const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(over, `${u} scrolls sideways by ${over}px`).toBeLessThanOrEqual(1);
  }
});

it('9 · 404 renders a real page whose links all work', async ({ page, request }) => {
  const r = await page.goto('/no/such/page/');
  expect(r.status()).toBe(404);
  await expect(page.locator('h1')).toBeVisible();
  const hrefs = await page.locator('a[href^="/"]').evaluateAll(as => as.map(a => a.getAttribute('href')));
  expect(hrefs.length).toBeGreaterThan(3);
  for (const h of hrefs) expect((await request.get(h)).ok(), `404 page links to ${h}`).toBe(true);
});

it('10 \u00b7 every URL the old site published still resolves, by page or by redirect', async () => {
  // The 2026-09-09 cut removed 65 of 74 URLs. Search results and bookmarks still point at them,
  // so each must be absorbed by a _redirects rule rather than 404.
  const old = fs.readFileSync(path.join(HERE, 'old-urls.txt'), 'utf8')
    .split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'));
  expect(old.length).toBe(74);
  const rules = fs.readFileSync(path.join(WEB, '_redirects'), 'utf8')
    .split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'))
    .map(l => { const [from, to, code] = l.split(/\s+/); return { from, to, code }; });
  const live = new Set(urls().map(u => u.replace(/\/$/, '') || '/'));
  const norm = u => u.replace(/\/$/, '') || '/';
  const matches = (from, url) => from.endsWith('/*')
    ? norm(url).startsWith(from.slice(0, -2) + '/') || norm(url) === norm(from.slice(0, -2))
    : norm(from) === norm(url);
  const covered = u => live.has(norm(u)) || rules.some(r => matches(r.from, u));
  const orphans = old.filter(u => !covered(u));
  expect(orphans, `old URLs that would 404: ${orphans.join(', ')}`).toEqual([]);
  // every redirect target must be a page that exists
  const badTargets = rules.filter(r => !live.has(r.to.replace(/\/$/, '') || '/'));
  expect(badTargets.map(r => `${r.from} -> ${r.to}`)).toEqual([]);
  // A rule must never match a page that still exists. A splat like `/manual/dev/*` also matches
  // `/manual/dev/` itself, which redirected the live page to itself and looped forever in production.
  const selfMatch = [...live].filter(p => rules.some(r => matches(r.from, p)));
  expect(selfMatch, `redirect rules that swallow a live page (loop): ${selfMatch.join(', ')}`).toEqual([]);
  // the pages that MOVED must land on their own new home, not on any live page
  const moved = { '/platform/leds/': '/docs/leds/', '/platform/modes/': '/docs/modes/', '/platform/run-a-game/': '/docs/run-a-game/' };
  expect(live.has('/platform'), '/platform/ must be a live landing, not a redirect').toBe(true);
  for (const [from, to] of Object.entries(moved)) {
    const rule = rules.find(r => norm(r.from) === norm(from));
    expect(rule, `no redirect for ${from}`).toBeTruthy();
    expect(norm(rule.to), `${from} redirects to the wrong page`).toBe(norm(to));
  }
  expect(live.has('/manual'), '/manual/ must be a live page, not a redirect').toBe(true);
  // no rule may point at another rule's source, which would chain
  const chained = rules.filter(r => rules.some(o => matches(o.from, r.to)));
  expect(chained.map(r => `${r.from} -> ${r.to}`), 'chained redirects').toEqual([]);
});

it('11 · every old URL really resolves over HTTP, in one hop, with no loop', async ({ request, page }) => {
  // Step 10 reasons about the _redirects FILE. This one drives the server, which now mirrors
  // Cloudflare's redirect handling. The loop that reached production passed a file-only check.
  const old = fs.readFileSync(path.join(HERE, 'old-urls.txt'), 'utf8')
    .split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('#'));
  const bad = [];
  for (const u of old) {
    const r = await request.get(u, { maxRedirects: 5 });
    if (!r.ok()) bad.push(`${u} -> ${r.status()} ${r.url()}`);
  }
  expect(bad, 'old URLs that do not resolve').toEqual([]);
  // and a live page must never redirect at all
  for (const u of urls()) {
    const r = await request.get(u, { maxRedirects: 0 });
    expect(r.status(), `${u} redirects instead of serving`).toBe(200);
  }
});


// ---- the landing pages ----------------------------------------------------------------------
// Everything below asserts what a visitor SEES on the root and the manual's front door: real
// screenshots that loaded, buttons that go where they say, numbers that equal the repo data, and
// motion that reveals rather than hides.
const facts = () => {
  // the modes on the console's picker: a post-MVP row (`"mvp": False`) is hidden there and on the site
  const modes = fs.readFileSync(path.join(DOCS, '../mcp/brx_mcp/mc/state.py'), 'utf8').match(/^MODES\b[\s\S]*?^\]/m)[0].split(/(?=\{"mode":\s*"[a-z_]+",\s*"name")/)
    .slice(1).filter(row => /"proven":\s*(True|False),\s*"mvp":\s*True/.test(row)).length;
  // VISIBLE weapons, the same predicate the server publishes its catalogue with (`WeaponCatalog.all()`).
  // Counting every ROW advertised 25 weapons on the home page when 15 are in the game, and gave the class
  // pills a MELEE entry nobody can pick and a HEAVY entry of 5 when 3 of those are cut (2026-09-18).
  const weapons = JSON.parse(fs.readFileSync(path.join(DOCS, '../mcp/brx_mcp/mc/weapons.json'), 'utf8'))
    .weapons.filter(w => !w.hidden).length;
  const release = JSON.parse(fs.readFileSync(path.join(DOCS, '../webapp/download/build.json'), 'utf8'));
  return { modes, weapons, release };
};

it('12 · the root landing renders every section with a loaded image and one h1', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/', { waitUntil: 'networkidle' });
  await expect(page.locator('h1')).toHaveCount(1);
  await expect(page.locator('h1')).toContainText(/unlocked/i);
  // the hero lede says what the product is, since the headline no longer does
  await expect(page.locator('.hero .lede')).toContainText(/BRX taggers/);
  // the hero is either a photo or a product shot of the two real screens; either way it is present and loaded
  const duo = page.locator('.hero-duo');
  if (await duo.count()) {
    const [main, phone] = await Promise.all([duo.locator('.duo-main').boundingBox(), duo.locator('.duo-phone').boundingBox()]);
    expect(phone.y + phone.height, 'the phone should overlap the console\'s lower edge').toBeGreaterThan(main.y + main.height);
    expect(phone.y, 'the phone should sit over the console, not below it').toBeLessThan(main.y + main.height);
  } else {
    await expect(page.locator('.hero .photo').locator('img, video')).toBeVisible();
  }
  expect((await page.locator('.wm').textContent()).trim()).toBe('Open BRX/');
  // the wordmark sits on one line: icon, name and the menus share a vertical centre within 3px
  const mid = el => el.evaluate(e => { const r = e.getBoundingClientRect(); return r.top + r.height / 2; });
  const [icon, name, link] = await Promise.all([mid(page.locator('.wm .logo')), mid(page.locator('.wm-name')), mid(page.locator('.menu summary').first())]);
  expect(Math.abs(icon - name), `wordmark icon and name are ${(icon - name).toFixed(1)}px apart vertically`).toBeLessThanOrEqual(3);
  if (page.viewportSize().width >= 1024) expect(Math.abs(name - link), `wordmark and menus are ${(name - link).toFixed(1)}px apart vertically`).toBeLessThanOrEqual(4);
  // the header call to action is a button, not an underlined link
  expect(await page.locator('.top .btn').evaluate(b => getComputedStyle(b).textDecorationLine)).toBe('none');
  // the outline button's border runs along the whole chamfer, the diagonal included (a CSS border cannot; a clipped layer can)
  const edge = await page.locator('.hero .btn-line').first().evaluate(b => { const cs = getComputedStyle(b, '::before'); return { bg: cs.backgroundColor, clip: cs.clipPath }; });
  expect(edge.bg, 'the outline button has no drawn edge layer').not.toMatch(/rgba\(0, 0, 0, 0\)|transparent/);
  expect(edge.clip, 'the edge layer is not chamfered').toMatch(/polygon/);
  // hovering the primary button keeps its label readable (a generic link hover once turned it light blue on light blue)
  const primary = page.locator('.hero .btn-acc').first();
  await primary.hover(); await page.waitForTimeout(250);
  const hov = await primary.evaluate(b => { const cs = getComputedStyle(b); return [cs.color, cs.backgroundColor]; });
  const lumH = c => { const [r, g, b] = c.match(/\d+/g).map(Number).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const hr = (Math.max(lumH(hov[0]), lumH(hov[1])) + .05) / (Math.min(lumH(hov[0]), lumH(hov[1])) + .05);
  expect(hr, `hovered button label contrast ${hr.toFixed(2)}:1 (${hov.join(' on ')})`).toBeGreaterThanOrEqual(4.5);
  await page.mouse.move(0, 0);
  // keyboard focus is VISIBLE on a chamfered button (the clip-path used to clip the outline away)
  await page.locator('.hero .btn').first().focus();
  const ring = await page.locator('.hero .btn').first().evaluate(b => { const cs = getComputedStyle(b); return { style: cs.outlineStyle, offset: cs.outlineOffset }; });
  expect(ring.style, 'no focus ring on the primary button').not.toBe('none');
  expect(parseInt(ring.offset), 'focus ring drawn outside the chamfer, where the clip hides it').toBeLessThan(0);
  // modes that have not run on real taggers say so
  const tiles = await page.locator('.tile').evaluateAll(es => es.filter(e => e.querySelector('.abbr'))
    .map(e => [e.querySelector('.name').textContent.toLowerCase(), e.textContent.includes('In development')]));
  expect(tiles, 'the "In development" badges do not match `proven` in state.py')
    .toEqual(readModes(path.join(DOCS, '..')).map(m => [m.name.toLowerCase(), !m.proven]));
  // sections: one h2 each
  const secs = page.locator('main.landing section.feat');
  const srcMd = fs.readFileSync(path.join(DOCS, 'platform/index.md'), 'utf8');
  expect(await secs.count(), 'a landing section went missing').toBe((srcMd.match(/^## /gm) || []).length);
  // no uppercase styling: labels and headlines are in sentence case
  const upper = await page.locator('body *').evaluateAll(es => es.filter(e => getComputedStyle(e).textTransform === 'uppercase').map(e => e.className || e.tagName));
  expect(upper, 'uppercase text-transform is back').toEqual([]);
  // no label above a section headline: the h2 stands alone in its head
  expect(await page.locator('main.landing .feat-head > :not(h2)').count(), 'a label is back above a section headline').toBe(0);
  // a copied or extracted terminal keeps one command per line
  for (const t of await page.locator('main.landing .term').allTextContents()) expect(t, 'terminal lines run together').not.toMatch(/\S\$ /);
  expect(await page.locator('main.landing .card .term').textContent()).toMatch(/open-brx\n\$ cd open-brx\n\$ \.\/start\.sh\n/);
  // every screenshot and photo actually loaded, at its declared size. They are lazy, so walk the
  // page first the way a reader would; an image that never loads on scroll is the bug to catch.
  await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { scrollTo(0, y); await new Promise(r => setTimeout(r, 60)); } scrollTo(0, 0); });
  await page.waitForLoadState('networkidle');
  const imgs = await page.locator('main img').evaluateAll(is => is.map(i => ({ src: i.getAttribute('src'), alt: i.alt, ok: i.complete && i.naturalWidth > 0, w: i.getAttribute('width') })));
  expect(imgs.length).toBeGreaterThanOrEqual(7);
  for (const i of imgs) {
    expect(i.ok, `${i.src} did not load`).toBe(true);
    expect(i.alt.trim().length, `${i.src} has no alt text`).toBeGreaterThan(8);
    expect(i.w, `${i.src} has no declared width, so the page jumps as it loads`).not.toBeNull();
  }
  // shots and photos are content-hashed, never served under a bare name a cache could pin
  for (const i of imgs) expect(i.src, `${i.src} is not content-hashed`).toMatch(/\.[0-9a-f]{10}\.(jpg|svg|png)$/);
  // and every image is THE image the source names, in the source's order: a swapped screenshot fails here
  const want = [...srcMd.matchAll(/!\[[^\]]*\]\((\/(?:shots|photos)\/[^)\s]+)\)/g)].map(m => m[1].split('/').pop().replace(/\.[a-z]+$/, ''));
  const got = imgs.map(i => i.src.split('/').pop().replace(/\.[0-9a-f]{10}\.[a-z]+$/, ''));
  expect(got, 'rendered images differ from the source, in identity or order').toEqual(want);
  expect(errors).toEqual([]);
});

it('12b · the landing numbers equal the repo data they claim to count', async ({ page }) => {
  await page.goto('/', { waitUntil: 'networkidle' });
  const f = facts();
  const counts = await page.locator('.counts .count').evaluateAll(cs => cs.map(c => ({ n: c.querySelector('b').dataset.n, label: c.querySelector('span').textContent })));
  expect(counts.find(c => /modes/.test(c.label))?.n).toBe(String(f.modes));
  expect(counts.find(c => /weapons/.test(c.label))?.n).toBe(String(f.weapons));
  const onGun = JSON.parse(fs.readFileSync(path.join(WEB, 'data/sounds.json'), 'utf8')).filter(s => s.on_gun).length;
  expect(counts.find(c => /sounds/.test(c.label))?.n, 'the sound count is not the on-tagger count').toBe(String(onGun));
  // one tile per mode, one chip total per weapon
  expect(await page.locator('.tiles .tile').count()).toBe(f.modes);
  const chipTotal = (await page.locator('.chips .chip b').allTextContents()).reduce((a, b) => a + Number(b), 0);
  expect(chipTotal).toBe(f.weapons);
  // the version comes from the release sidecar and is the only version on the page
  await expect(page.locator('.cards .c-app')).toContainText(f.release.version);
  const text = await page.locator('main').innerText();
  const versions = [...new Set(text.match(/\b\d+\.\d+\.\d+\b/g) || [])];
  expect(versions, 'a version other than the published build is on the landing').toEqual([f.release.version]);
  // and no date or status word reached the marketing copy
  expect(text).not.toMatch(/\b20\d\d-\d\d-\d\d\b/);
  expect(text).not.toMatch(/\b(not yet|unfinished|coming soon)\b/i);
});

it('12c · every landing button goes where it says', async ({ page, request }) => {
  await page.goto('/', { waitUntil: 'networkidle' });
  const btns = await page.locator('main a.btn, .top a.btn').evaluateAll(bs => bs.map(b => ({ t: b.textContent.trim(), h: b.getAttribute('href') })));
  expect(btns.length).toBeGreaterThanOrEqual(5);
  for (const b of btns) {
    expect(b.h, `button "${b.t}" has no href`).toBeTruthy();
    if (b.h.startsWith('/')) expect((await request.get(b.h)).ok(), `"${b.t}" -> ${b.h}`).toBe(true);
  }
  // "Get the app" is the primary action and it lands on the download page, never on a bare APK
  const get = btns.filter(b => /get the app/i.test(b.t));
  expect(get.length).toBeGreaterThanOrEqual(2);
  for (const b of get) expect(b.h).toBe('/download/');
  // the download page carries the live Android card with the checksum
  await page.goto('/download/');
  await expect(page.locator('.dl .dl-btn')).toContainText(/APK/);
  expect(await page.locator('.dl .dl-btn').getAttribute('href')).toMatch(/^https:\/\/github\.com\/.*\.apk$/);
  await expect(page.locator('.dl-meta')).toContainText(/[0-9a-f]{64}/);
  await expect(page.locator('.dl-meta')).toContainText('minSdk 24 · targetSdk 36');
  await expect(page.locator('h2', { hasText: /iOS/ })).toBeVisible();
});

it('12d · motion reveals as you scroll and never hides content from readers', async ({ page }) => {
  await page.goto('/', { waitUntil: 'networkidle' });
  // before scrolling, a section far down is staged (transparent) but present in the tree
  const late = page.locator('section.feat[aria-labelledby="get-it"]');   // the id sits on the h2 the nav anchors to
  const staged = await late.locator('[data-reveal]').first().evaluate(e => getComputedStyle(e).opacity);
  expect(Number(staged), 'the reveal has no starting state; motion is not wired').toBeLessThan(1);
  // scroll the ELEMENT in, not the section: on a phone the section is taller than the screen and
  // centring it leaves its first line above the viewport
  await late.locator('[data-reveal]').first().scrollIntoViewIfNeeded();
  await expect(late.locator('[data-reveal]').first()).toHaveClass(/\bin\b/);
  await expect.poll(async () => Number(await late.locator('[data-reveal]').first().evaluate(e => getComputedStyle(e).opacity)), { timeout: 3000 }).toBe(1);
  // after a full scroll under NORMAL motion nothing stays hidden: not a photo, not a shot, not a terminal line
  await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 400) { scrollTo(0, y); await new Promise(r => setTimeout(r, 90)); } });
  await page.waitForTimeout(1800);
  const stuck = await page.locator('[data-reveal], .shot.wide, .hero .photo, .term .t-l').evaluateAll(es => es.filter(e => Number(getComputedStyle(e).opacity) < 1).map(e => e.className || e.tagName));
  expect(stuck, 'elements still hidden after scrolling the whole page').toEqual([]);
  // every count-up lands on its real number, not just the first
  await page.locator('.counts').scrollIntoViewIfNeeded();
  const ns = page.locator('.counts b[data-n]');
  for (let i = 0; i < await ns.count(); i++) {
    await expect.poll(async () => (await ns.nth(i).textContent()).replace(/,/g, ''), { timeout: 3000 }).toBe(await ns.nth(i).getAttribute('data-n'));
  }
  // the side-by-side layout: the shot never overlaps the lede or the captions beside it (desktop only; it stacks on a phone)
  if (page.viewportSize().width >= 1024) {
    const pin = page.locator('.feat.pin').first();
    await pin.locator('.shot.wide').scrollIntoViewIfNeeded(); await page.waitForTimeout(600);
    const [lede, shot, caps] = await Promise.all([pin.locator('> .lede').boundingBox(), pin.locator('.shot.wide').boundingBox(), pin.locator('.caps').boundingBox()]);
    const overlap = (a, b) => !(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y);
    expect(overlap(lede, shot), 'the shot overlaps its lede').toBe(false);
    expect(overlap(caps, shot), 'the shot overlaps its captions').toBe(false);
  }
  // an in-page anchor lands its heading BELOW the sticky header, not under it (the heading used to be
  // scrolled to while still translated by its reveal, then slid up 18px under the header)
  for (const a of ['#mission-control', '#the-hud', '#game-modes']) {
    await page.goto('/', { waitUntil: 'load' });   // not networkidle: the hero video streams, so a busy machine may never go idle
    await page.evaluate(h => { location.hash = h; }, a);
    await page.waitForTimeout(1200);
    const [top, header] = await page.evaluate(sel => [document.querySelector(sel).getBoundingClientRect().top, document.querySelector('.top').offsetHeight], a);
    expect(top, `${a} lands at ${top}px, header is ${header}px`).toBeGreaterThanOrEqual(header + 8);
  }
  // no JavaScript: every word and picture is visible, nothing waits for a reveal that will never run
  const nojs = await page.context().browser().newContext({ javaScriptEnabled: false });
  const p0 = await nojs.newPage();
  await p0.goto('/', { waitUntil: 'networkidle' });
  const dark = await p0.locator('[data-reveal], .shot.wide, .hero .photo, .term .t-l').evaluateAll(es => es.filter(e => Number(getComputedStyle(e).opacity) < 1).length);
  expect(dark, 'elements invisible without JavaScript').toBe(0);
  await nojs.close();
  // reduced motion: everything is visible at once, nothing animates
  const ctx = await page.context().browser().newContext({ reducedMotion: 'reduce' });
  const p2 = await ctx.newPage();
  await p2.goto('/', { waitUntil: 'networkidle' });
  const hidden = await p2.locator('[data-reveal]').evaluateAll(es => es.filter(e => Number(getComputedStyle(e).opacity) < 1).length);
  expect(hidden, 'elements hidden under prefers-reduced-motion').toBe(0);
  await ctx.close();
});

it('12e · the landing is accessible: landmarks, heading order, contrast, tap targets, fonts', async ({ page }, testInfo) => {
  await page.goto('/', { waitUntil: 'networkidle' });
  for (const lm of ['header', 'nav', 'main', 'footer']) expect(await page.locator(lm).count(), `no <${lm}>`).toBeGreaterThan(0);
  // h1 then h2s only, so the outline stays flat
  const levels = await page.locator('main h1, main h2, main h3, main h4').evaluateAll(hs => hs.map(h => h.tagName));
  expect(levels[0]).toBe('H1');
  expect(levels.filter(l => l !== 'H1' && l !== 'H2'), 'a landing section skipped a heading level').toEqual([]);
  // the self-hosted display face actually loaded (Google-hosted fonts are gone)
  expect(await page.evaluate(() => document.fonts.check('700 40px Oswald')), 'Oswald did not load').toBe(true);
  expect(await page.locator('link[href*="fonts.googleapis"]').count(), 'a Google Fonts link is still on the page').toBe(0);
  // Open Graph and canonical for the share card
  for (const m of ['og:title', 'og:description', 'og:url']) expect(await page.locator(`meta[property="${m}"]`).count(), `missing ${m}`).toBe(1);
  expect(await page.locator('link[rel="canonical"]').count()).toBe(1);
  expect(await page.locator('script[type="application/ld+json"]').count()).toBe(1);
  // body copy contrast: the lede against the ground
  const c = await page.locator('.hero .lede').evaluate(e => [getComputedStyle(e).color, getComputedStyle(document.body).backgroundColor]);
  const lum = s => { const [r, g, b] = s.match(/\d+/g).map(Number).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const ratio = (lum(c[0]) + .05) / (lum(c[1]) + .05);
  expect(ratio, `lede contrast ${ratio.toFixed(2)}:1`).toBeGreaterThanOrEqual(4.5);
  // no text a reader is meant to read is under 11px (labels included; decorative regions excluded by the vh class)
  const tiny = await page.evaluate(() => {
    const res = []; const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let n; while ((n = walker.nextNode())) {
      const t = n.textContent.trim(); if (t.length < 3) continue;
      const el = n.parentElement; if (!el || el.closest('.vh, [hidden], script, style')) continue;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      if (parseFloat(cs.fontSize) < 11) res.push(`${cs.fontSize} "${t.slice(0, 30)}"`);
    }
    return res;
  });
  expect(tiny, 'text under 11px').toEqual([]);
  // every button is a real tap target
  const small = await page.locator('main .btn').evaluateAll(bs => bs.filter(b => b.getBoundingClientRect().height < 44).map(b => b.textContent.trim()));
  expect(small, 'buttons under 44px').toEqual([]);
  // the skip link moves FOCUS into the content, not just the scroll position
  await page.keyboard.press('Tab');
  await expect(page.locator('.skip')).toBeFocused();
  await page.keyboard.press('Enter');
  expect(await page.evaluate(() => document.activeElement?.id), 'skip link did not move focus to main').toBe('main');
  if (testInfo.project.name === 'phone') {
    // the two icon buttons in the header are what a phone user actually has to hit
    for (const sel of ['.burger']) {
      const h = await page.locator(sel).evaluate(b => b.getBoundingClientRect().height);
      expect(h, `${sel} is ${h}px tall on a phone`).toBeGreaterThanOrEqual(44);
    }
    await page.goto('/manual/hardware/');
    const th = await page.locator('.theme').evaluate(b => b.getBoundingClientRect().height);
    expect(th, `.theme is ${th}px tall on a phone`).toBeGreaterThanOrEqual(44);
    await page.goto('/', { waitUntil: 'networkidle' });
    // the header CTA hides on a phone so the burger and brand fit; the hero buttons carry the action
    await expect(page.locator('.top-cta')).toBeHidden();
    await expect(page.locator('.wm')).toBeVisible();
    // the burger opens the menus with Get the app under them, and Escape closes it
    await page.locator('.burger').click();
    await expect(page.locator('.topnav')).toBeVisible();
    await expect(page.locator('.top-cta')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.topnav')).toBeHidden();
    const w = await page.locator('.hero .cta .btn').first().evaluate(b => b.getBoundingClientRect().width);
    expect(w, 'hero button is not full width on a phone').toBeGreaterThan(300);
  }
});

it('12f · the manual front door searches from its hero and lists every manual page', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/manual/', { waitUntil: 'networkidle' });
  await expect(page.locator('h1')).toHaveCount(1);
  // one door per manual page in the BRX manual menu, each leading to a live page with that title
  const doors = await page.locator('.doors .door').evaluateAll(ds => ds.map(d => ({ h: d.getAttribute('href'), t: d.querySelector('.t').textContent.trim() })));
  const navs = await page.locator('.menu.here a:not([href="/manual/"]) span').allTextContents();
  expect(doors.map(d => d.t)).toEqual(navs);
  // a door's blurb is a sentence: it ends on a full stop, never on a bare cut or an ellipsis
  const blurbs = await page.locator('.doors .door .s').allTextContents();
  for (const b of blurbs) {
    expect(b.length, `blurb too short: "${b}"`).toBeGreaterThan(40);
    expect(b.trim(), `blurb does not end as a sentence: "${b}"`).toMatch(/[a-z)]\.$/i);
  }
  for (const d of doors) {
    await page.goto(d.h);
    await expect(page.locator('h1')).toBeVisible();
  }
  await page.goto('/manual/', { waitUntil: 'networkidle' });
  // the hero search is the header search, moved: same behaviour, same keyboard
  await page.keyboard.press('/');
  expect(await page.evaluate(() => document.activeElement?.id)).toBe('q');
  expect(await page.evaluate(() => document.activeElement.closest('.hero-find') !== null), 'slash focused a box outside the hero').toBe(true);
  await page.keyboard.type('$WEAP');
  await expect(page.locator('#results a').first()).toBeVisible();
  await expect(page.locator('#results a').first().locator('.r-h')).toContainText('$WEAP');
  expect(errors).toEqual([]);
});

it('12i · every marketing landing answers "what is this" for a newcomer and links Battle Company', async ({ page }) => {
  for (const u of ['/', '/platform/', '/manual/']) {
    await page.goto(u, { waitUntil: 'networkidle' });
    const sec = page.locator('main.landing section.feat', { has: page.locator('h2#what-is-this, h2#what-is-it') });
    expect(await sec.count(), `${u} has no "what is this" section`).toBe(1);
    await expect(sec.locator('a[href^="https://battlecompany.com"]')).toHaveCount(1);
    await expect(sec).toContainText(/laser tag/i);
    await expect(sec).toContainText(/Battle Company/);
  }
});

it('12v · the hero video starts by itself, loops, and the button pauses it', async ({ page, request }) => {
  const errors = watchErrors(page);
  await page.goto('/');
  const video = page.locator('.hero figure.video video');
  await expect(video).toHaveCount(1);
  expect(await video.evaluate(v => [v.muted, v.playsInline, v.loop, v.controls])).toEqual([true, true, true, false]);
  await video.scrollIntoViewIfNeeded();
  await expect.poll(() => video.evaluate(v => !v.paused && v.currentTime > 0), 'the video plays with no click').toBe(true);
  const button = page.locator('.hero .video-toggle');
  await expect(button).toHaveAttribute('aria-label', 'Pause video');
  await button.click();
  await expect(button).toHaveAttribute('aria-label', 'Play video');
  expect(await video.evaluate(v => v.paused)).toBe(true);
  // a pause by the reader survives a scroll away and back
  const visible = () => video.evaluate(v => { const r = v.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; });
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
  await expect.poll(visible).toBe(false);
  await video.scrollIntoViewIfNeeded();
  await expect.poll(visible).toBe(true);
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  expect(await video.evaluate(v => v.paused), 'a pause sticks').toBe(true);
  await button.click();
  await expect(button).toHaveAttribute('aria-label', 'Pause video');
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight));
  await expect.poll(() => video.evaluate(v => v.paused), 'it holds off screen').toBe(true);
  // screen readers get the same captions as text
  const text = await page.locator('#highlight-text').textContent();
  expect(text).toContain('A phone rides each tagger.');
  expect(text).not.toMatch(/\u2014/);
  const urls = [await video.getAttribute('poster'), ...await video.locator('source').evaluateAll(s => s.map(x => x.getAttribute('src')))];
  expect(urls.length).toBe(3);
  for (const u of urls) {
    const r = await request.get(u);
    expect(r.ok(), u).toBe(true);
    expect(r.headers()['content-type'], u).toMatch(/^(video\/mp4|video\/webm|image\/jpeg)/);
  }
  expect(errors).toEqual([]);
});

it('12w · with reduced motion the hero video loads nothing until play', async ({ page }) => {
  const media = [];
  page.on('request', r => { if (/\/media\/.*\.(mp4|webm)$/.test(new URL(r.url()).pathname)) media.push(r.url()); });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/', { waitUntil: 'networkidle' });
  await page.locator('.hero .video').scrollIntoViewIfNeeded();
  await page.waitForLoadState('networkidle');
  expect(media, 'no video bytes before play').toEqual([]);
  await page.locator('.hero .video-toggle').click();
  await expect.poll(() => page.locator('.hero video').evaluate(v => !v.paused && v.currentTime > 0)).toBe(true);
  // turning reduced motion on while the video plays stops it
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect.poll(() => page.locator('.hero video').evaluate(v => v.paused)).toBe(true);
});

it('12j0 · without the script the HUD demo says so, and shows no dead button', async ({ browser, page }) => {
  const ctx = await browser.newContext({ javaScriptEnabled: false, viewport: page.viewportSize(), baseURL: new URL(process.env.BASE_URL || test.info().project.use.baseURL).origin });
  const bare = await ctx.newPage();
  await page.route('**/assets/site.*.js', r => r.abort());
  for (const p of [bare, page]) {   // JavaScript is off, then the script does not arrive
    for (const path of ['/', '/launch/']) {
      await p.goto(path);
      await expect(p.locator('.huddemo-nojs')).toBeVisible();
      await expect(p.locator('.huddemo-go')).toBeHidden();
      await expect(p.locator('.huddemo-hint')).toBeHidden();
    }
  }
  // large text on a small screen: the box grows, and cuts nothing off
  await bare.setViewportSize({ width: 320, height: 640 });
  await bare.goto('/');
  const cut = await bare.locator('.huddemo').evaluate(el => {
    el.querySelector('.huddemo-nojs').style.fontSize = '32px';
    const box = el.getBoundingClientRect(), text = el.querySelector('.huddemo-nojs').getBoundingClientRect();
    return Math.max(box.top - text.top, text.bottom - box.bottom);
  });
  expect(cut, 'px of the text outside the box').toBeLessThanOrEqual(0);
  await ctx.close();
  await page.unroute('**/assets/site.*.js');
  await page.goto('/');
  await expect(page.locator('.huddemo-go')).toBeVisible();
  await expect(page.locator('.huddemo-nojs')).toBeHidden();
});

it('12j · the live HUD demo on the landing is the real app: pick a weapon, ready up', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/', { waitUntil: 'networkidle' });
  const box = page.locator('.huddemo');
  await box.scrollIntoViewIfNeeded();
  // before the tap: a poster and a button, no iframe, so the page stays light
  expect(await page.locator('.huddemo iframe').count()).toBe(0);
  await box.locator('.huddemo-go').click();
  // The box fades in with a 0.8 s reveal transition, so under load the click above retries on
  // "not stable", and each Playwright retry scrolls with a different alignment (block: end, then
  // centre, then start). A retry can park the box at the bottom of the viewport. A click inside the
  // iframe does not scroll the parent page, so REVIEW KIT (the bottom row of the HUD) then stays
  // below the fold. Centre the whole demo and require all of it on screen before driving it.
  await box.evaluate(el => el.scrollIntoView({ block: 'center' }));
  await expect(box).toBeInViewport({ ratio: 1 });
  const hud = page.frameLocator('.huddemo iframe');
  // the real HUD boots into KITTED: the primary plate is there to tap
  const primary = hud.locator('[data-act="onOpenLoadout"][data-arg="primary"]');
  await expect(primary).toBeVisible({ timeout: 15000 });
  await primary.click();
  await expect(hud.locator('[data-act="onPickItem"]').first()).toBeVisible();
  const picks = await hud.locator('[data-act="onPickItem"]').count();
  expect(picks, 'the loadout browser shows weapons to pick').toBeGreaterThan(3);
  await hud.locator('[data-act="onPickItem"][data-arg="weapon:suppressor"]').click();
  await hud.locator('[data-act="onLoReview"]').click();   // A26: REVIEW KIT ▸ is the primary; CLOSE keeps onLoDone
  // the plate now names the pick, and ready-up flips to READY
  await expect(hud.locator('#hud')).toContainText(/Suppressor/i);
  const ready = hud.locator('[data-act="onReady"]');
  await expect(ready).toContainText(/READY UP/i);
  await ready.click();
  await expect(ready).toContainText(/READY ✓/);
  // the demo's own console noise is the app's; the PAGE must stay error-free
  expect(errors.filter(e => !e.includes('/demo/hud/') && !e.startsWith('console:'))).toEqual([]);
});

it('12h · the platform landing markets the software and hands off to the download', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/platform/', { waitUntil: 'networkidle' });
  await expect(page.locator('h1')).toHaveCount(1);
  expect(await page.locator('.top .btn.top-cta').getAttribute('href')).toBe('/download/');
  expect(await page.locator('.theme').count()).toBe(0);
  await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { scrollTo(0, y); await new Promise(r => setTimeout(r, 60)); } scrollTo(0, 0); });
  await page.waitForLoadState('networkidle');
  const imgs = await page.locator('main img').evaluateAll(is => is.map(i => ({ src: i.getAttribute('src'), ok: i.complete && i.naturalWidth > 0 })));
  expect(imgs.length).toBeGreaterThanOrEqual(6);
  for (const i of imgs) expect(i.ok, `${i.src} did not load`).toBe(true);
  // the release card is live data, the same version as the download page
  const v = JSON.parse(fs.readFileSync(path.join(DOCS, '../webapp/download/build.json'), 'utf8')).version;
  await expect(page.locator('.cards .c-app')).toContainText(v);
  expect(errors).toEqual([]);
});

it('12g · the site is honest when a photo has not been shot yet', async ({ page }) => {
  // The hero and objectives slots may still be placeholders. If they are, the placeholder says so
  // in its own alt text, so nobody mistakes the striped box for a broken image.
  await page.goto('/', { waitUntil: 'networkidle' });
  const photos = await page.locator('figure.photo img').evaluateAll(is => is.map(i => ({ src: i.getAttribute('src'), alt: i.alt })));
  expect(photos.length).toBeGreaterThanOrEqual(1);
  for (const p of photos) {
    if (p.src.endsWith('.svg')) expect(p.alt.length, `${p.src}: a placeholder needs alt text saying what belongs there`).toBeGreaterThan(8);
  }
});

it('12k · the arsenal landing shows every pickable weapon once, with art and the pickup-only badge', async ({ page }) => {
  const errors = watchErrors(page);
  await page.goto('/arsenal/', { waitUntil: 'networkidle' });
  await expect(page.locator('h1')).toHaveCount(1);
  await expect(page.locator('.hero .lede')).toContainText(/hits it takes to kill/i);

  // VISIBLE weapons, the same predicate the server publishes its catalogue with (`WeaponCatalog.all()`);
  // count derived from the source file, never hardcoded (three separate hardcoded counts drifted here already).
  const weapons = JSON.parse(fs.readFileSync(path.join(DOCS, '../mcp/brx_mcp/mc/weapons.json'), 'utf8'))
    .weapons.filter(w => !w.hidden);
  const pickupIds = weapons.filter(w => w.pickup_only).map(w => w.weapon_id);
  expect(pickupIds.length, 'no pickup-only weapon to check the badge against').toBeGreaterThan(0);

  const cards = page.locator('.card.weapon');
  expect(await cards.count(), 'card count does not match the visible weapons in weapons.json').toBe(weapons.length);

  // every card image actually loaded, with real alt text, before checking the badge
  await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { scrollTo(0, y); await new Promise(r => setTimeout(r, 60)); } scrollTo(0, 0); });
  await page.waitForLoadState('networkidle');
  const imgs = await cards.locator('img').evaluateAll(is => is.map(i => ({ src: i.getAttribute('src'), alt: i.alt, ok: i.complete && i.naturalWidth > 0 })));
  expect(imgs.length).toBe(weapons.length);
  for (const i of imgs) {
    expect(i.ok, `${i.src} did not load`).toBe(true);
    expect(i.alt.trim().length, `${i.src} has no real alt text`).toBeGreaterThan(8);
    expect(i.alt.trim(), `${i.src}'s alt text is only the weapon name`).not.toMatch(/^[A-Za-z0-9' -]+$/);
  }

  // exactly the pickup-only weapons carry the badge, no more and no fewer
  const badged = await page.locator('.card.weapon.pickup .badge').allTextContents();
  expect(badged.length).toBe(pickupIds.length);
  for (const b of badged) expect(b.trim().length).toBeGreaterThan(0);

  // a weapon that cannot kill (lethal: false) never shows a bare 0 in the hits-to-kill slot: a
  // visible dash (its own desc already says "It cannot kill") plus a visually-hidden word for
  // assistive tech, which does not read the desc paragraph as part of the stat block.
  // F712 (2026-12-20): the Breacher, the last visible non-lethal weapon, is hidden until a gun test. When no visible
  // weapon is non-lethal, the loop below checks nothing, so the hidden non-lethal rows must at least not render.
  const nonLethal = weapons.filter(w => w.lethal === false);
  const hiddenNonLethal = JSON.parse(fs.readFileSync(path.join(DOCS, '../mcp/brx_mcp/mc/weapons.json'), 'utf8'))
    .weapons.filter(w => w.hidden && w.lethal === false);
  expect(nonLethal.length + hiddenNonLethal.length, 'no non-lethal weapon in weapons.json at all').toBeGreaterThan(0);
  for (const w of hiddenNonLethal) {
    await expect(page.locator('.card.weapon .name', { hasText: new RegExp(`^${w.name}$`) }), `${w.name} is hidden`).toHaveCount(0);
  }
  for (const w of nonLethal) {
    const card = page.locator('.card.weapon', { has: page.locator('.name', { hasText: new RegExp(`^${w.name}$`) }) });
    const stat = card.locator('dd').first();
    await expect(stat, `${w.name} is lethal:false and must not show a numeric hits-to-kill`).not.toContainText(/^\d+$/);
    await expect(stat.locator('.wcant'), `${w.name}'s hits-to-kill slot has no visible mark`).toBeVisible();
    await expect(stat.locator('.vh'), `${w.name}'s hits-to-kill slot has no accessible label`).toHaveText(/cannot kill/i);
  }
  expect(errors).toEqual([]);
});

// A typo in ONLY= skipped all 30 steps and exited 0, which reads exactly like a green run.
// Registered with bare `test` so it cannot be filtered out by the very thing it is checking.
if (only) test('ONLY= matched at least one step', () => {
  expect(matched, `ONLY="${only}" matched no step, so nothing ran`).toBeGreaterThan(0);
});
