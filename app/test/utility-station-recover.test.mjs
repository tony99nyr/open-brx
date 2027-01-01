// Three recovery faults in the phone's station mode, on the real utility.js: a stub DOM and storage, the `?stage`
// no-radio mode and a station clock that the test drives.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { makeEl } from './_helpers.mjs';
import { encodeUuid } from '../src/beacon.js';
import { encode, makeEnvelope } from '../src/transport/envelope.js';
import { PowerupStation } from '../src/powerup.js';

const elements = new Map();
function elFor(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); }
global.document = { getElementById: elFor, querySelectorAll: () => [], documentElement: { dataset: {}, style: { setProperty() {}, removeProperty() {} } }, activeElement: null };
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

test('p122: a queued TAKEN report goes out as soon as MC binds again', async () => {
  const sent = [];
  const wsFactory = () => {
    const ws = { close() {} };
    ws.send = raw => {
      const env = JSON.parse(raw); sent.push(env);
      if (env.kind === 'hello') realSetTimeout(() => ws.onmessage?.({ data: encode(makeEnvelope('welcome', { session_id: 'stage', server_t: Date.now(), seq_hi: 0, node_key: 'k' })) }), 0);
    };
    realSetTimeout(() => ws.onopen?.(), 0);
    return ws;
  };
  // not a powerup station, so no powerup tick flushes the queue: only the bind can
  await api.applyStationConfig({ kind: 'respawn', team: 1, id: 3, game: 7 });
  api.pu.unsent = [{ id: 3, action: 'taken', player_num: 5, t: T }];
  api.connectMc('stage://mc-rebind', { wsFactory });
  await until(() => api.pu.unsent.length === 0, 'the TAKEN report left the queue');
  assert.ok(JSON.stringify(sent).includes('station_action'), 'MC was told');
});

test('p122: a TAKEN report goes only to the MC session it was taken in', async () => {
  const sent = [];
  const factory = session => () => {
    const ws = { close() {} };
    ws.send = raw => {
      const env = JSON.parse(raw); sent.push({ session, env });
      if (env.kind === 'hello') realSetTimeout(() => ws.onmessage?.({ data: encode(makeEnvelope('welcome', { session_id: session, server_t: Date.now(), seq_hi: 0, node_key: 'k' })) }), 0);
    };
    realSetTimeout(() => ws.onopen?.(), 0);
    return ws;
  };
  await api.applyStationConfig({ kind: 'powerup', team: 255, id: 3, game: 7, item: { kind: 'overshield', spawn_every_s: 120, first_at_s: 120, name: 'SHIELD' } });
  api.connectMc('stage://mc-a', { wsFactory: factory('sess-a') });
  await until(() => store.get('brxu.session_id') === 'sess-a', 'bound to A');
  api.tick();
  assert.equal(api.pu.mcSession, 'sess-a', 'a take is stamped with the session of the MC');
  api.pu.unsent = [1, 2, 3].map(n => ({ id: 3, action: 'taken', player_num: n, t: T, ...(n === 1 ? { mc: 'sess-a' } : n === 2 ? { mc: 'sess-b' } : {}) }));
  await api.applyStationConfig({ kind: 'respawn', team: 255, id: 3, game: 7 });   // no powerup tick: the bind flushes
  api.pu.unsent = [1, 2, 3].map(n => ({ id: 3, action: 'taken', player_num: n, t: T, ...(n === 1 ? { mc: 'sess-a' } : n === 2 ? { mc: 'sess-b' } : {}) }));
  api.connectMc('stage://mc-b', { wsFactory: factory('sess-b') });
  await until(() => api.pu.unsent.length === 0, 'the queue emptied');
  const toB = sent.filter(s => s.session === 'sess-b' && s.env.kind === 'station_action').map(s => s.env.body);
  assert.deepEqual(toB.map(b => b.player_num), [2, 3], 'B gets its own and the unstamped one, never the take of A');
  assert.ok(toB.every(b => !('mc' in b)), 'the stamp stays on the phone');
});

test('p122: a take is queued with the session stamp, and an old saved queue still loads', () => {
  const s = new PowerupStation({ id: 3 }).restore({ unsent: [{ id: 3, action: 'taken', player_num: 4, t: 1 }] });
  assert.equal(s.unsent.length, 1);
  s.mcSession = 'sess-a';
  assert.equal(s.snapshot().unsent.length, 1);
});

const RED = 0, BLUE = 1, hill = { kind: 'control', team: 255 };
const advert = p => [encodeUuid({ role: 'player', id: p.id, team: p.team, state: 1 | (p.live ? 128 : 0), game: p.game, scopeKinds: 1, scope: 1 << p.station })];
/** `ms` of 250 ms ticks with every player in `players` heard strongly on each one. */
function stand(ms, players) {
  for (let k = 0; k < ms; k += 250) { T += 250; for (const p of players) api.onSighting(advert(p), -50, T); api.tick(); }
}
const over = () => { api.render(); return elFor('cpct').textContent === 'MATCH OVER'; };

test('p126: a following hill back after the countdown leaves MATCH OVER for a new match on the same byte', async () => {
  const red = { id: 1, team: RED, game: 30, live: true, station: 4 };
  await api.applyStationConfig({ ...hill, id: 4, game: 30, starts_in_ms: 0, ends_in_ms: 600_000 });
  stand(20_000, [red]);
  await api.applyStationConfig({ ...hill, id: 4, game: 30, ends_in_ms: 0 });
  assert.equal(over(), true, 'CONTROL: MC ended the match');
  T += 2_000;
  await api.applyStationConfig({ ...hill, id: 4, game: 30, starts_in_ms: -22_000, ends_in_ms: 578_000 });   // the ENDED match, late
  assert.equal(over(), true, 'a repeat of the ended match does not reopen it');
  T += 60_000;   // out of Wi-Fi: MC resets, reuses byte 30, and its countdown is past before the hill is back
  await api.applyStationConfig({ ...hill, id: 4, game: 30, starts_in_ms: -5_000, ends_in_ms: 595_000 });
  assert.equal(over(), false, 'the running match leaves MATCH OVER');
  assert.equal(api.point.owner, 255, 'and starts neutral');
  stand(5_000, [{ ...red, team: BLUE }]);
  assert.equal(api.point.capturing, BLUE);
});

test('p126: the same for an untimed new match, and for a hill that MC armed', async () => {
  const red = { id: 1, team: RED, game: 31, live: false, station: 5 };
  await api.applyStationConfig({ ...hill, id: 5, game: 31, starts_in_ms: 0 });
  stand(20_000, [red]);
  assert.equal(api.point.owner, RED, 'CONTROL: red holds the hill');
  await api.applyStationConfig({ ...hill, id: 5, game: 31, ends_in_ms: 0 });
  await api.applyStationConfig({ ...hill, id: 5, game: 31, starts_in_ms: -30_000 });   // the ENDED match again, untimed
  assert.equal(over(), true, 'a repeat of the ended match does not reopen it');
  await api.applyStationConfig({ ...hill, id: 5, game: 31, starts_in_ms: -20_000, ends_in_ms: 600_000 });
  assert.equal(over(), true, 'nor does one that names a deadline');
  T += 60_000;
  await api.applyStationConfig({ ...hill, id: 5, game: 31, starts_in_ms: -5_000 });
  assert.equal(over(), false, 'the running match leaves MATCH OVER');
  assert.equal(api.point.owner, 255, 'and starts neutral');
});

test('p127: MC END, then a force close before the next tick: the relaunched hill is still over', async () => {
  const red = { id: 1, team: RED, game: 40, live: true, station: 6 };
  await api.applyStationConfig({ ...hill, id: 6, game: 40, starts_in_ms: 0, ends_in_ms: 600_000 });
  stand(20_000, [red]);
  T += 30_000;   // the hill missed nothing but this END, which is 5 s late
  await api.applyStationConfig({ ...hill, id: 6, game: 40, ends_in_ms: 0, end_age_ms: 5_000 });
  const own = api.point.ownMs[RED];
  global.window = {};
  await import('../src/utility.js?relaunch');   // no tick since END: only what applying it saved comes back
  await until(() => global.window.brxUtility, 'utility.js relaunched');
  const back = global.window.brxUtility;
  back.useStationClock(() => T);
  assert.equal(back.hillEnded(), true, 'the match stays over');
  assert.equal(back.point.ownMs[RED], own, 'with the tally of the END');
  await back.applyStationConfig({ ...hill, id: 6, game: 40, starts_in_ms: -50_000, ends_in_ms: 550_000 });   // the same go-live
  assert.equal(back.hillEnded(), true, 'the END time came back too, so the ended match sent again does not reopen it');
  T += 60_000;
  await back.applyStationConfig({ ...hill, id: 6, game: 40, starts_in_ms: -45_000, ends_in_ms: 555_000 });
  assert.equal(back.hillEnded(), false, 'a match that went live after that END still opens the hill');
});
