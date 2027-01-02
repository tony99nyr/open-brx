// p143: a found-MC JOIN row does not outlive the host or the network it was seen on, and a tap on an old row dials
// nothing. The clock is injected; the probe is a stub.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { McAutoJoin } from '../src/transport/autojoin.js';
import { OfferWatch, OFFER_STALE_MS, OFFER_MISSES } from '../src/transport/offer.js';

const URL1 = 'ws://192.168.1.20:8766/ws';
function rig() {
  const r = { now: 1000, net: '192.168.1', up: true, row: null, why: [], watch: null };
  r.watch = new OfferWatch({ get: () => r.row, drop: why => { r.why.push(why); r.row = null; },
    probe: async () => r.up, now: () => r.now, net: () => r.net });
  r.offer = (url = URL1) => { r.row = { url }; r.watch.seen(r.row); return r.row; };
  return r;
}

test('p143: the row stays while its host answers, and goes once the host is no longer seen', async () => {
  const r = rig(); r.offer();
  for (let i = 0; i < 5; i++) { r.now += OFFER_STALE_MS - 1; await r.watch.check(); }
  assert.equal(r.row.url, URL1);
  r.up = false;
  for (let i = 1; i < OFFER_MISSES; i++) { await r.watch.check(); assert.ok(r.row, 'one miss is not gone'); }
  await r.watch.check();
  assert.equal(r.row, null);
});

test('p143: a network change removes the row; a repeated network-up on the same network does not', async () => {
  const r = rig();
  r.watch.networkChanged({ connected: true, connectionType: 'wifi' });
  r.offer();
  r.watch.networkChanged({ connected: true, connectionType: 'wifi' });
  assert.ok(r.row);
  r.watch.networkChanged({ connected: false, connectionType: 'none' });
  assert.equal(r.row, null);
  r.watch.networkChanged({ connected: true, connectionType: 'wifi' });
  r.offer();
  r.watch.networkChanged({ connected: true, connectionType: 'cellular' });
  assert.equal(r.row, null);
  r.offer();
  r.net = null; await r.watch.check();
  assert.ok(r.row, 'no address is a Wi-Fi blink, not another network');
  r.net = '10.0.0'; await r.watch.check();
  assert.equal(r.row, null);
});

test('p143: a tap on a stale row, or one from another network, removes it and returns nothing to dial', () => {
  const r = rig(); r.offer();
  assert.equal(r.watch.take().url, URL1, 'a fresh row is tappable');
  r.now += OFFER_STALE_MS;
  assert.equal(r.watch.take(), null);
  assert.equal(r.row, null);
  r.offer(); r.net = '10.0.0';
  assert.equal(r.watch.take(), null);
  assert.equal(r.row, null);
});

test('p143: an answer for a row that was replaced during the probe changes nothing', async () => {
  const r = rig(); const old = r.offer(); let release;
  r.watch.probe = () => new Promise(res => { release = res; });
  old.misses = OFFER_MISSES - 1;
  const p = r.watch.check();
  const next = r.offer('ws://192.168.1.30:8766/ws');
  release(false); await p;
  assert.equal(r.row, next);
});

test('p143: a sighting of another address refreshes nothing on the row', () => {
  const r = rig(); const row = r.offer(); const at = row.at;
  r.now += 10_000; row.misses = 1;
  r.watch.seen(row, 'ws://192.168.1.30:8766/ws', row);
  assert.deepEqual([row.at, row.misses], [at, 1]);
  const reworded = { url: URL1, reason: 'several' };   // the row's line changes because of that other MC
  r.watch.seen(reworded, 'ws://192.168.1.30:8766/ws', row);
  assert.deepEqual([reworded.at, reworded.misses], [at, 1], 'and a new line for it keeps its age');
  r.watch.seen(row, URL1, row);
  assert.deepEqual([row.at, row.misses], [r.now, 0], 'its own sighting does');
});

test('p143: an expired address leaves the discovery cache, so another MC cannot bring its row back', () => {
  const join = new McAutoJoin({ now: () => 1000 }), other = 'ws://192.168.1.30:8766/ws';
  const ctx = { bound: false, dialling: null, verifying: false, hasTrustKey: false };
  join.onFound(URL1, 'mdns', ctx, 2);   // the newer MC: the pick
  assert.equal(join.onFound(other, 'mdns', ctx, 1).url, URL1, 'CONTROL: the pick');
  join.forget(URL1);
  assert.notEqual(join.onFound(other, 'mdns', ctx, 1).url, URL1);
  assert.equal(join.foundCount(), 1);
  assert.equal(join.onFound(URL1, 'mdns', ctx, 2).url, URL1, 'its own new sighting brings it back');
});

test('p143 guard: app.js asks the watch before a tap dials, and feeds it', () => {
  const src = readFileSync(new URL('../src/app.js', import.meta.url), 'utf8');
  const i = src.indexOf('onJoinDiscovered:');
  const tap = src.slice(i, src.indexOf('\n  },', i));
  assert.match(tap, /const d = offers\.take\(\); if \(!d \|\| !d\.url\) return;[\s\S]*connectMc\(d\.url/);
  const k = src.indexOf('function offerMc(');
  const offer = src.slice(k, src.indexOf('\n}\n', k));
  assert.equal((offer.match(/offers\.seen\([^;]*sighted, cur\)/g) || []).length, 2, 'a new row and a sighting of the same one, both with the address sighted');
  assert.match(src, /offerMc\(url, source, d\.reason \|\| null, foundUrl\)/);
  assert.match(src, /drop: why => \{[^\n]*autoJoin\.forget\(hud\.discovered\.url\)/);
  assert.match(src, /offers\.networkChanged\(st\)/);
  assert.match(src, /setInterval\(\(\) => \{ offers\.check\(\)/);
});
