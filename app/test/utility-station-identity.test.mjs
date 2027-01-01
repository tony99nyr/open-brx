// p126: a hill tells a new match on a reused game byte from a repeat of the last one by its go-live time.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeEl } from './_helpers.mjs';
import { encodeUuid } from '../src/beacon.js';
import { encode, makeEnvelope } from '../src/transport/envelope.js';

const elements = new Map();
function elFor(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); }
global.document = { getElementById: elFor, querySelectorAll: () => [], documentElement: { dataset: {} }, activeElement: null };
global.window = {};
Object.defineProperty(global, 'navigator', { value: {}, configurable: true });
const store = new Map();
global.localStorage = { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => { store.set(k, String(v)); }, removeItem: k => { store.delete(k); } };
global.location = { search: '?stage', href: 'http://stage/?stage', replace() {} };
const realSetInterval = global.setInterval, realSetTimeout = global.setTimeout;
global.setInterval = (...a) => { const h = realSetInterval(...a); h.unref?.(); return h; };
global.setTimeout = (...a) => { const h = realSetTimeout(...a); h.unref?.(); return h; };

async function until(cond, what) {
  for (const t0 = Date.now(); !cond(); await new Promise(r => realSetTimeout(r, 5))) assert.ok(Date.now() - t0 < 5000, `timed out: ${what}`);
}
await import('../src/utility.js');
await until(() => global.window.brxUtility, 'utility.js published');
const api = global.window.brxUtility;
let T = api.stationNow() + 1_000_000;
api.useStationClock(() => T);

const RED = 0, hill = { kind: 'control', team: 255 }, MATCH = 600_000;
const advert = p => [encodeUuid({ role: 'player', id: p.id, team: p.team, state: 1 | (p.live ? 128 : 0), game: p.game, scopeKinds: 1, scope: 1 << p.station })];
/** `ms` of 250 ms ticks with every player in `players` heard strongly on each one. */
function stand(ms, players) {
  for (let k = 0; k < ms; k += 250) { T += 250; for (const p of players) api.onSighting(advert(p), -50, T); api.tick(); }
}
const over = () => { api.render(); return elFor('cpct').textContent === 'MATCH OVER'; };
const send = (id, game, goAt, timed = true) => api.applyStationConfig({ ...hill, id, game, starts_in_ms: goAt - T,
  ...(timed ? { ends_in_ms: Math.max(0, goAt + MATCH - T) } : {}) });

test('p126: an early END missed offline: the new match goes live before the old scheduled whistle', async () => {
  const red = { id: 1, team: RED, game: 50, live: false, station: 7 }, first = T;
  await send(7, 50, first);
  stand(20_000, [red]);
  assert.equal(api.point.owner, RED, 'CONTROL: red holds the hill');
  const next = first + 100_000;   // MC ended early (unheard) and started again on byte 50
  T = first + MATCH + 50_000;     // back after the old scheduled whistle
  await send(7, 50, first);
  assert.equal(over(), true, 'the same go-live is the same match: still over');
  await send(7, 50, next);
  assert.equal(over(), false, 'another go-live is another match');
  assert.equal(api.point.owner, 255, 'which starts neutral');
});

test('p126: the same for a following hill, which keeps its tally through a re-send of its own match', async () => {
  const red = { id: 1, team: RED, game: 60, live: true, station: 8 }, first = T;
  await send(8, 60, first);
  stand(20_000, [red]);
  assert.equal(api.point.owner, RED, 'CONTROL: red holds the hill');
  T += 100_000;
  await send(8, 60, first + 2_000);   // 2 s of delivery jitter
  assert.equal(api.point.owner, RED, 'the same match');
  await send(8, 60, T - 5_000);
  assert.equal(api.point.owner, 255, 'a later go-live is a new match');
});

test('p126: a following hill keeps a tally it began after the new go-live', async () => {
  const first = T;
  await send(9, 70, first);
  T += 100_000;
  stand(20_000, [{ id: 1, team: RED, game: 70, live: true, station: 9 }]);
  await send(9, 70, first + 60_000);
  assert.equal(api.point.owner, RED, 'heard only since that go-live: nothing old to drop');
});

test('p126: a restart for a new match is saved at once, before any tick', async () => {
  await send(10, 80, T);
  stand(20_000, [{ id: 1, team: RED, game: 80, live: true, station: 10 }]);
  await api.applyStationConfig({ ...hill, id: 10, game: 80, ends_in_ms: 0 });
  T += 30_000;
  await send(10, 80, T + 5_000);   // countdown START, then a force close
  global.window = {};
  await import('../src/utility.js?relaunch');
  await until(() => global.window.brxUtility, 'utility.js relaunched');
  const back = global.window.brxUtility;
  back.useStationClock(() => T);
  assert.equal(back.hillEnded(), false, 'MATCH OVER does not come back');
  assert.equal(back.point.owner, 255);
});
