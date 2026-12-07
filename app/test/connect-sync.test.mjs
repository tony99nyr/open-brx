// CONNECT AND SYNC (field 2026-12-06): the post-game button rejoins the field Wi-Fi, finds MC and waits for the sync.
// The flow (connectsync.js) runs on injected pieces and a virtual clock; the transport keeps the field Wi-Fi only from
// a LAN welcome (A93); the result screen shows the button only for a phone that must walk back to MC.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { connectAndSync, csLabel, CS_WIFI_MS, CS_MC_MS, CS_SYNC_STALL_MS } from '../src/connectsync.js';
import { connectSyncShown, syncTrack } from '../src/hud/synctrack.js';
import * as E from '../src/transport/envelope.js';
import { memoryStorage } from '../src/transport/ring.js';
import { Transport } from '../src/transport/transport.js';
import { useClock } from './_helpers.mjs';

const FW = { ssid: 'FieldNet', password: 'correct-horse' };

/** A phone back at MC: off the Wi-Fi (Android blocked it), not linked, 3 facts owed. */
function rig(o = {}) {
  let t = 0;
  const r = {
    calls: [], steps: [], lines: [],
    wifi: o.wifi ?? { wifi: false, ssid: null },
    bound: o.bound ?? false, pending: o.pending ?? 3,
    joinOk: o.joinOk ?? true, panelJoins: o.panelJoins ?? false, mcAnswers: o.mcAnswers ?? true, drains: o.drains ?? true,
  };
  r.d = {
    android: o.android ?? true,
    fieldWifi: () => ('fw' in o ? o.fw : FW),
    mcHost: () => o.mcHost ?? null,
    wifiInfo: async () => r.wifi,
    joinWifi: async fw => { r.calls.push(['join', fw.ssid]); if (r.joinOk) r.wifi = { wifi: true, ssid: fw.ssid }; return r.joinOk ? { ok: true } : { ok: false, reason: 'unavailable' }; },
    openPanel: async () => { r.calls.push(['panel']); if (r.panelJoins) r.wifi = { wifi: true, ssid: 'FieldNet' }; return true; },
    isBound: () => r.bound,
    sweep: () => { r.calls.push(['sweep']); if (r.mcAnswers && r.wifi.wifi) r.bound = true; },
    pending: () => r.pending,
    synced: () => r.pending === 0,
    now: () => t,
    sleep: async ms => { t += ms; if (r.bound && r.drains && r.pending > 0) r.pending--; },
    log: line => r.lines.push(line),
  };
  r.run = () => connectAndSync(r.d, s => r.steps.push(s.stage === 'sync' ? `sync ${s.n}` : s.stage === 'failed' ? `failed ${s.step}` : s.stage));
  r.elapsed = () => t;
  return r;
}

test('a blocked Wi-Fi: the specifier joins, the sweep finds MC, the count drains to SYNCED', async () => {
  const r = rig();
  const end = await r.run();
  assert.deepEqual(end, { stage: 'synced' });
  assert.deepEqual(r.steps, ['wifi', 'mc', 'sync 3', 'sync 2', 'sync 1', 'synced']);
  assert.deepEqual(r.calls, [['join', 'FieldNet'], ['sweep']], 'no panel when the specifier worked');
  assert.ok(!r.lines.join('\n').includes(FW.password), 'the log never carries the password');
});

test('Android refuses the specifier: the Internet panel opens, and the flow goes on when the player taps the network', async () => {
  const r = rig({ joinOk: false, panelJoins: true });
  assert.equal((await r.run()).stage, 'synced');
  assert.deepEqual(r.calls.map(c => c[0]), ['join', 'panel', 'sweep']);
});

test('no saved field Wi-Fi: straight to the panel; nobody taps it, so WI-FI fails with what to do', async () => {
  const r = rig({ fw: null });
  const end = await r.run();
  assert.equal(end.stage, 'failed'); assert.equal(end.step, 'wifi');
  assert.deepEqual(r.calls, [['panel']], 'no join without a saved network');
  assert.ok(r.elapsed() >= CS_WIFI_MS, 'it waited the whole Wi-Fi window');
  assert.equal(csLabel(end), 'NO FIELD WI-FI · WALK CLOSER, TAP AGAIN');
});

test('already on the field Wi-Fi: no join, no panel; a phone on another named Wi-Fi joins the field one', async () => {
  const on = rig({ wifi: { wifi: true, ssid: 'FieldNet' } });
  assert.equal((await on.run()).stage, 'synced');
  assert.deepEqual(on.calls, [['sweep']]);
  const other = rig({ wifi: { wifi: true, ssid: 'HomeNet' } });
  assert.equal((await other.run()).stage, 'synced');
  assert.deepEqual(other.calls[0], ['join', 'FieldNet']);
});

test('a Wi-Fi Android will not name: the /24 against MC\'s last address decides; a renamed network still reaches MC', async () => {
  const mcHost = '192.168.8.20';
  const on = rig({ mcHost, wifi: { wifi: true, ssid: null, ipv4: '192.168.8.31' } });
  assert.equal((await on.run()).stage, 'synced');
  assert.deepEqual(on.calls, [['sweep']], 'the field /24: no join');
  const hotspot = rig({ mcHost, wifi: { wifi: true, ssid: null, ipv4: '10.42.0.7' } });
  assert.equal((await hotspot.run()).stage, 'synced');
  assert.deepEqual(hotspot.calls[0], ['join', 'FieldNet'], 'another /24: join the field Wi-Fi');
  // the router's 5 GHz name is the same network: no join
  const fiveG = rig({ wifi: { wifi: true, ssid: 'FieldNet-5G' } });
  assert.equal((await fiveG.run()).stage, 'synced');
  assert.deepEqual(fiveG.calls, [['sweep']]);
  // another named Wi-Fi, the join refused, nobody taps the panel: WI-FI fails (the host cannot fix the phone's Wi-Fi)
  const stuck = rig({ joinOk: false, wifi: { wifi: true, ssid: 'HomeNet' } });
  const end = await stuck.run();
  assert.equal(end.stage, 'failed'); assert.equal(end.step, 'wifi');
  // nothing saved and a Wi-Fi off MC's /24 (a home network): the panel, not a blind sweep
  const home = rig({ mcHost, fw: null, wifi: { wifi: true, ssid: 'HomeNet', ipv4: '10.0.0.4' } });
  await home.run();
  assert.deepEqual(home.calls[0], ['panel']);
});

test('already linked: straight to SYNCING; no Wi-Fi or MC step', async () => {
  const r = rig({ bound: true, wifi: { wifi: true, ssid: 'FieldNet' } });
  assert.equal((await r.run()).stage, 'synced');
  assert.equal(r.steps[0], 'sync 3'); assert.deepEqual(r.calls, []);
});

test('MC does not answer: MC fails after its window and says to tell the host', async () => {
  const r = rig({ mcAnswers: false });
  const end = await r.run();
  assert.deepEqual([end.stage, end.step], ['failed', 'mc']);
  assert.ok(r.elapsed() >= CS_MC_MS);
  assert.equal(csLabel(end), 'NO MISSION CONTROL · TELL THE HOST');
});

test('a count that stops moving fails SYNCING; a count that moves never does', async () => {
  const stuck = rig({ bound: true, drains: false, wifi: { wifi: true, ssid: 'FieldNet' } });
  const end = await stuck.run();
  assert.deepEqual([end.stage, end.step], ['failed', 'sync']);
  assert.ok(stuck.elapsed() >= CS_SYNC_STALL_MS && stuck.elapsed() < CS_SYNC_STALL_MS + 2000);
  const slow = rig({ bound: true, pending: 120, wifi: { wifi: true, ssid: 'FieldNet' } });
  assert.equal((await slow.run()).stage, 'synced', '120 facts at one a poll is longer than the stall window, and fine');
});

test('off Android there is no Wi-Fi step: the flow goes to MC', async () => {
  const r = rig({ android: false, wifi: { wifi: true, ssid: null } });
  assert.equal((await r.run()).stage, 'synced');
  assert.equal(r.steps[0], 'mc');
});

test('the button: shown for an unsynced phone on the LAN or off any link, hidden over the backhaul and once received', () => {
  const st = { ended: true, endedAt: 1000 };
  const off = { bound: false, pending: 3, drainedAt: 0, connType: 'wifi', whistleAt: 1000, unboundAt: 1000 };
  assert.equal(connectSyncShown(syncTrack(off, st, 2000), off, null), true);
  const bh = { ...off, bound: true, reach: 'backhaul', connType: 'cellular' };
  assert.equal(connectSyncShown(syncTrack(bh, st, 2000), bh, null), false, 'the backhaul syncs by itself');
  const bhDropped = { ...bh, bound: false };
  assert.equal(connectSyncShown(syncTrack(bhDropped, st, 2000), bhDropped, null), true, 'a dropped backhaul keeps its last reach');
  const done = { ...off, bound: true, pending: 0, drainedAt: 5000 };
  assert.equal(connectSyncShown(syncTrack(done, st, 6000), done, null), false, 'nothing owed');
  assert.equal(connectSyncShown(syncTrack(done, st, 6000), done, { stage: 'synced' }), true, 'SYNCED stays on the button for a moment');
  assert.equal(connectSyncShown(null, null, null), false, 'before the whistle');
});

const welcome = (o = {}) => E.makeEnvelope('welcome', { session_id: 's', server_t: Date.now(), seq_hi: 0, ...o });
class FakeWS {
  constructor(url) { this.url = url; this.sent = []; }
  send(t) { this.sent.push(JSON.parse(t)); }
  close(code, reason) { this.onclose && this.onclose({ code, reason }); }
  open() { this.onopen && this.onopen(); }
  recv(obj) { this.onmessage && this.onmessage({ data: JSON.stringify(obj) }); }
}

test('A93: the phone keeps the field Wi-Fi from a LAN welcome, never from a backhaul one, and drops a bad one', async ctx => {
  const advance = useClock(ctx);
  const dial = async (pubOnly, body, storage = memoryStorage()) => {
    const sockets = [];
    const t = new Transport({ storage, wsFactory: url => { const w = new FakeWS(url); sockets.push(w); return w; },
      gun: { name: 'GUN-A', tail: '3D4F' }, backoff: { baseMs: 1000, capMs: 2000, jitter: 0 }, lanGiveupMs: 15, backhaulGiveupMs: 500, welcomeTimeoutMs: 5000 });
    ctx.after(() => t.close());
    const p = t.connect(pubOnly ? { url: 'ws://lan/ws', pub: 'wss://pub/ws' } : { url: 'ws://lan/ws' });
    if (pubOnly) await advance(15);
    const s = sockets[sockets.length - 1];
    s.open(); s.recv(welcome(body));
    await p;
    return t;
  };
  const lan = await dial(false, { field_wifi: FW });
  assert.equal(lan.reach, 'lan');
  assert.deepEqual(lan.fieldWifi, FW);
  const bh = await dial(true, { field_wifi: FW });
  assert.equal(bh.reach, 'backhaul');
  assert.equal(bh.fieldWifi, null, 'MC never sends it there; a phone never keeps one that came that way');
  const bad = await dial(false, { field_wifi: { ssid: 'FieldNet', password: 'short' } });
  assert.equal(bad.fieldWifi, null, 'a WPA passphrase is 8 to 63 characters');
  const kept = memoryStorage();
  assert.deepEqual((await dial(false, { field_wifi: FW }, kept)).fieldWifi, FW);
  assert.deepEqual((await dial(true, {}, kept)).fieldWifi, FW, 'a backhaul welcome says nothing about it');
  assert.deepEqual((await dial(false, {}, kept)).fieldWifi, FW, 'a LAN welcome without the key: MC could not place the phone');
  assert.equal((await dial(false, { field_wifi: null }, kept)).fieldWifi, null, 'null: the host cleared it');
});
