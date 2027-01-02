// p118: the player screen's whole sweep runs once per trigger, so an MC that started after the phone's own /24 was
// probed was found by mDNS only. While unbound, the own /24 is swept again at a slow pace, never in a match.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { McLink, HUD_POLICY, OWN_SWEEP_EVERY_MS } from '../src/transport/mclink.js';
import { flush } from './_helpers.mjs';

function rig() {
  let next = null;
  const timers = { setTimeout: (fn, ms) => { next = { fn, ms }; return 1; }, clearTimeout: () => { next = null; } };
  const state = { bound: false, idle: true, ip: '192.168.1.40', found: null };
  const passes = [], hits = [];
  const link = new McLink({ policy: HUD_POLICY, current: () => null, setCurrent() {}, makeTransport: () => null, remember() {} });
  const start = () => link.watchOwnSubnet({ isBound: () => state.bound, isIdle: () => state.idle, isOnline: () => true,
    getNetworkStatus: async () => ({ ipv4: state.ip }), wsFactory: () => null, isPaused: () => false, log() {},
    onFound: (url, source) => hits.push([url, source]), timers,
    sweep: async plan => { passes.push(plan.subnets); return state.hold ? state.hold(plan) : state.found; } });
  /** Fire the one pending timer and let its round finish. */
  const tick = async () => { const t = next; next = null; assert.ok(t, 'a round is scheduled'); assert.equal(t.ms, OWN_SWEEP_EVERY_MS); t.fn(); for (let i = 0; i < 10; i++) await flush(); };
  return { link, state, passes, hits, start, tick, pending: () => next };
}

test('p118: while unbound the own /24 is swept again and again, and only that one', async () => {
  const r = rig(); r.start();
  await r.tick();
  r.state.found = 'ws://192.168.1.9:8766/ws';   // MC starts after the first pass
  await r.tick();
  assert.deepEqual(r.passes, [['192.168.1'], ['192.168.1']]);
  assert.deepEqual(r.hits, [[r.state.found, 'sweep']], 'offered to the join policy, as any sweep hit');
  await r.tick();
  assert.equal(r.passes.length, 3, 'and on at the same slow pace');
});

test('p118: no pass in a match, with no own address, beside the full sweep, or once bound', async () => {
  const r = rig(); const first = r.start();
  assert.equal(r.start(), first, 'one watcher, not one per state change');
  r.state.idle = false; await r.tick();
  r.state.idle = true; r.state.ip = null; await r.tick();
  r.state.ip = '192.168.1.40'; r.link.sweeping = true; await r.tick();
  assert.equal(r.passes.length, 0);
  r.link.sweeping = false; r.state.bound = true; await r.tick();
  assert.equal(r.passes.length, 0);
  assert.equal(r.pending(), null, 'bound: the watcher ends');
  r.state.bound = false; r.start();
  await r.tick();
  assert.equal(r.passes.length, 1, 'a later loss starts it again');
});

test('p118: a full sweep waits for the own sweep to stop after its batch, then runs alone', async () => {
  const r = rig();
  let release, ownStop;
  r.state.hold = (opts) => new Promise(res => { ownStop = opts.shouldStop; release = () => res(null); });
  r.start(); await r.tick();
  assert.equal(ownStop(), false);
  let full = 0;
  const done = r.link.runSweep({ isBound: () => false, isOnline: () => true, getNetworkStatus: async () => ({ ipv4: r.state.ip }),
    joinUrl: () => null, remembered: () => '', wsFactory: () => null, isPaused: () => false, log() {}, onFound() {},
    sweep: async () => { full++; return 'ws://192.168.1.9:8766/ws'; } });
  for (let i = 0; i < 10; i++) await flush();
  assert.equal(ownStop(), true, 'the own sweep is told to stop');
  assert.equal(full, 0, 'and the full sweep waits for its batch');
  release(); await done;
  assert.equal(full, 1);
});

test('p118 guard: app.js starts the watch at boot and on a lost link, and holds it out of a match', () => {
  const src = readFileSync(new URL('../src/app.js', import.meta.url), 'utf8');
  assert.match(src, /if \(s !== 'bound'\) \{ watchOwnSubnet\(\); \}/);
  assert.match(src, /startDiscovery\(\);\n\s+watchOwnSubnet\(\);/);
  const i = src.indexOf('function watchOwnSubnet(');
  const body = src.slice(i, src.indexOf('\n}\n', i));
  assert.match(body, /engine\.phase === 'armed' \|\| engine\.phase === 'live'/);
  assert.match(body, /isPaused/);
});
