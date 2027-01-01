// Three recovery faults in the phone's station mode, on the real utility.js: a stub DOM and storage, the `?stage`
// no-radio mode and a station clock that the test drives.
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
