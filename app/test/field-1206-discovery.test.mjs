// F696 (field 2026-12-06): phones on the travel router's 192.168.8.x never found MC by the sweep.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sweepPlan, localIpFrom, sweepOnNetworkUp, DEFAULT_SUBNETS } from '../src/transport/discover.js';
import { McLink } from '../src/transport/mclink.js';
import { nativeWifiInfo, openWifiPanel } from '../src/transport/netsocket.js';

const android = { getPlatform: () => 'android', isPluginAvailable: n => n === 'BrxNet' };
const web = { getPlatform: () => 'web', isPluginAvailable: () => false };

test('F696: the travel router range is swept with no join and no address', () => {
  assert.ok(DEFAULT_SUBNETS.includes('192.168.8'));
  assert.ok(sweepPlan({}).subnets.includes('192.168.8'));
});

test('F696: BrxNet wifiInfo gives the sweep the phone\'s own /24, first, ahead of a stale remembered join', async () => {
  const plugin = { wifiInfo: async () => ({ wifi: true, ipv4: '192.168.8.137', ssid: 'Field', cellular: false }) };
  const info = await nativeWifiInfo({ capacitor: android, plugin });
  const plan = sweepPlan({ localIp: localIpFrom(info), joinUrl: 'ws://192.168.0.233:8766/ws' });
  assert.equal(plan.subnets[0], '192.168.8');
  assert.equal(plan.subnets[1], '192.168.0');
});

test('F696: the HUD sweep reads the address from its status source', async () => {
  const mc = new McLink({ policy: { sweep: 'hud' } });
  let plan = null;
  await mc.sweepHud({ isBound: () => false, isOnline: () => true,
    getNetworkStatus: async () => ({ wifi: true, ipv4: '10.9.8.7', ssid: null, cellular: false }),
    joinUrl: () => null, remembered: () => '', wsFactory: () => null, isPaused: () => false, log: () => {},
    onFound: () => {}, sweep: async p => { plan = p; return null; } });
  assert.equal(plan.subnets[0], '10.9.8');
});

test('F696: a sweep asked for while one runs runs once more after it, with a fresh address', async () => {
  const mc = new McLink({ policy: { sweep: 'hud' } });
  const plans = [];
  let ip = null, release;
  const first = new Promise(r => { release = r; });
  const opts = { isBound: () => false, isOnline: () => true,
    getNetworkStatus: async () => ({ wifi: !!ip, ipv4: ip, ssid: null, cellular: false }),
    joinUrl: () => null, remembered: () => '', wsFactory: () => null, isPaused: () => false, log: () => {},
    onFound: () => {}, sweep: async p => { plans.push(p.subnets[0]); if (plans.length === 1) await first; return null; } };
  const stops = [];
  opts.sweep = async p => { plans.push(p.subnets[0]); if (plans.length === 1) { await first; stops.push(p.shouldStop()); } return null; };
  const boot = mc.sweepHud(opts);              // the boot sweep, before the phone is on Wi-Fi
  await new Promise(r => setTimeout(r, 0));
  ip = '192.168.8.40';
  await mc.sweepHud(opts);                     // the network-up sweep, while the boot sweep still runs
  await mc.sweepHud(opts);                     // a second request folds into the same re-run
  release();
  await boot;
  assert.equal(plans.length, 2);
  assert.equal(plans[1], '192.168.8');
  assert.deepEqual(stops, [true], 'the new request stopped the running pass at its next check');
});

test('F696: wifiInfo is null off Android, with no plugin method, or when the call throws, and cleans its fields', async () => {
  assert.equal(await nativeWifiInfo({ capacitor: web, plugin: { wifiInfo: async () => ({ ipv4: '1.2.3.4' }) } }), null);
  assert.equal(await nativeWifiInfo({ capacitor: android, plugin: {} }), null);
  assert.equal(await nativeWifiInfo({ capacitor: android, plugin: { wifiInfo: async () => { throw new Error('x'); } } }), null);
  assert.deepEqual(await nativeWifiInfo({ capacitor: android, plugin: { wifiInfo: async () => ({ wifi: 1, ipv4: 7, ssid: '' }) } }),
    { wifi: true, ipv4: null, ssid: null, cellular: false });
});

test('F696: a network that comes back on Wi-Fi while unbound sweeps again; bound, down or cellular does not', () => {
  assert.equal(sweepOnNetworkUp({ up: true, connectionType: 'wifi', bound: false }), true);
  assert.equal(sweepOnNetworkUp({ up: true, connectionType: 'wifi', bound: true }), false);
  assert.equal(sweepOnNetworkUp({ up: false, connectionType: 'wifi', bound: false }), false);
  assert.equal(sweepOnNetworkUp({ up: true, connectionType: 'cellular', bound: false }), false);
});

test('F699: openWifiPanel calls the plugin on Android and reports false elsewhere or on a refusal', async () => {
  let calls = 0;
  assert.equal(await openWifiPanel({ capacitor: android, plugin: { openWifiPanel: async () => { calls++; } } }), true);
  assert.equal(calls, 1);
  assert.equal(await openWifiPanel({ capacitor: web, plugin: { openWifiPanel: async () => { calls++; } } }), false);
  assert.equal(await openWifiPanel({ capacitor: android, plugin: { openWifiPanel: async () => { throw new Error('no'); } } }), false);
  assert.equal(calls, 1);
});

test('F698: the preflight reports the held Wi-Fi by name, cellular as read, and keeps Capacitor\'s reading with no native one', async () => {
  const { wifiPreflight } = await import('../src/transport/discover.js');
  assert.deepEqual(wifiPreflight({ wifi: true, ipv4: '192.168.8.40', ssid: 'FieldNet', cellular: false }, false), { ssid: 'FieldNet', wifi_ip: '192.168.8.40', ssid_ok: true, cellular_off: true });
  assert.deepEqual(wifiPreflight({ wifi: false, ipv4: null, ssid: 'Old', cellular: true }, true), { ssid: null, wifi_ip: null, ssid_ok: false, cellular_off: false });
  assert.deepEqual(wifiPreflight(null, true), { ssid: null, wifi_ip: null, ssid_ok: true }, 'unknown cellular is left out, never true');
});
