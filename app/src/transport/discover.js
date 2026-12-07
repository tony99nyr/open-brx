// Finding Mission Control on the LAN when mDNS cannot (F139, field 2026-09-12).
//
// The old sweep, in app.js, did `fetch('http://<ip>:8765/api/state')` across a /24. On Android the page
// origin is `https://localhost`, so EVERY one of those requests was blocked as Mixed Content — the
// Pixel 4's logcat is a wall of them. The sweep has therefore never once worked on a phone. It also
// derived the /24 from the REMEMBERED MC url, so on a new network it swept yesterday's subnet
// (172.20.10.0/24, an iPhone hotspot from the previous game test) while the phone sat on 192.168.0.0/24.
//
// Two fixes, both here so they can be tested (`app.js` pulls in the DOM and Capacitor at import time, so
// nothing inside it can be exercised by `node --test`):
//
//   1. WHICH /24s. The phone's own address first, whenever anything can give it; then the LAN url of the
//      CURRENT join (this run's QR scan / typed address / discovery / LAN welcome) — never a remembered
//      one; then the common home + hotspot ranges. See `sweepPlan`.
//   2. HOW we probe. Open a WebSocket to `ws://<ip>:<ws-port>/ws` and close it the moment it opens,
//      without ever sending a hello. `ws://` from the app's https origin is exactly what the LAN join
//      path already does successfully on these phones, so it is not blocked the way an http fetch is;
//      and a completed websocket upgrade is a much stronger "this is Mission Control" signal than a bare
//      TCP accept. No hello, because MC's node registry is one-socket-per-node: a hello from a probe
//      would make MC hand the node over and close the real link.
//
// Bounded on purpose: `pool` sockets in flight, `timeoutMs` each, a pause between batches, and
// `shouldStop()` is consulted between every batch so a join that lands mid-sweep ends it. A full pass of
// one /24 is ~254/8 batches x (timeout + pacing) ~= 24 s, and the phone's own subnet is swept first, so
// the case that matters answers early. The sweep is a background fallback and its result is a
// SUGGESTION the player taps, never an automatic join -- see app.js.

import { MC_WS_PORT, MC_CONSOLE_PORT } from '../mcurl.js';

/** @typedef {{onopen: ((event?: any) => void)|null, onmessage: ((event?: any) => void)|null, onerror: ((event?: any) => void)|null, onclose: ((event?: any) => void)|null, close(code?: number, reason?: string): void}} DiscoverWebSocket */
/** @typedef {{setTimeout(callback: (...args:any[]) => void, ms: number): unknown, clearTimeout(id: unknown): void}} DiscoverTimers */
/** @typedef {{host:string, port:number|null, path:string}} WsTarget */
/** @typedef {{subnets:string[], ports:number[], path:string}} SweepPlan */
/** @typedef {{localIp?: string|null, joinUrl?: string|null, extra?: string[]}} SweepPlanOptions */
/** @typedef {{wsFactory?: (url:string) => DiscoverWebSocket, timers?: DiscoverTimers, timeoutMs?: number}} ProbeOptions */
/** @typedef {{subnets?: string[], ports?: number[], path?: string, wsFactory?: (url:string) => DiscoverWebSocket, timers?: DiscoverTimers, timeoutMs?: number, pool?: number, pacingMs?: number, hosts?: number, shouldStop?: () => boolean, isPaused?: () => (boolean|string), onSubnet?: ((subnet:string) => void)|null, onEvent?: ((event:SweepEvent) => void)|null}} SweepOptions */
/** F294: what a sweep did, for its log. `pause` carries the caller's reason (`isPaused` may return a string); `subnet`
 *  closes each /24 with its probe outcomes: `open` upgraded, `closed` closed before opening (refused, reset, or a
 *  WebView error: a browser socket gives no detail), `timeout` silent for the whole window, `threw` the socket factory
 *  itself failed.
 *  @typedef {{type:'pause', reason:string, subnet:string, host:number} | {type:'resume', pausedMs:number}
 *    | {type:'subnet', subnet:string, probed:number, open:number, closed:number, timeout:number, threw:number, ms:number}
 *    | {type:'stopped', subnet:string|null}} SweepEvent */

/** The ranges a phone is actually likely to be on: home routers, a GL.iNet travel router (192.168.8.0/24, the field
 *  router on 2026-12-06, F696), Google Wifi, and the two phone-hotspot defaults (iOS 172.20.10.0/24, Android
 *  192.168.43.0/24). */
export const DEFAULT_SUBNETS = ['192.168.0', '192.168.1', '192.168.8', '192.168.86', '10.0.0', '192.168.43', '172.20.10'];

/** F698 (field 2026-12-06): the preflight's Wi-Fi fields from BrxNet's `wifiInfo()`. With no native reading (web, the stage,
 *  an older APK) only `ssid` (null) changes and `ssid_ok` keeps the caller's Capacitor reading; `cellular_off` is left out,
 *  because unknown is not true.
 *  @param {{wifi:boolean, ipv4?:string|null, ssid:string|null, cellular:boolean}|null} info @param {boolean} ssidOk
 *  @returns {{ssid:string|null, wifi_ip:string|null, ssid_ok:boolean, cellular_off?:boolean}} */
export function wifiPreflight(info, ssidOk) {
  if (!info) return { ssid: null, wifi_ip: null, ssid_ok: ssidOk };
  return { ssid: info.wifi ? info.ssid : null, wifi_ip: info.wifi ? info.ipv4 || null : null, ssid_ok: !!info.wifi, cellular_off: !info.cellular };
}

/** F696 (field 2026-12-06): the sweep ran once, before the phone was on Wi-Fi, and never again. A network that comes
 *  back on Wi-Fi while the phone holds no MC session sweeps again (`sweepHud` skips it while a sweep runs).
 *  @param {{up:boolean, connectionType?:string|null, bound:boolean}} s @returns {boolean} */
export function sweepOnNetworkUp({ up, connectionType = null, bound }) {
  return !!up && !bound && connectionType === 'wifi';
}
/** MC's node websocket port (`mc/__main__.py --ws-port`, default 8766). NOT 8765 — that is the operator
 *  HTTP API, which is what the old http sweep probed. */
export { MC_WS_PORT };   // the one definition is mcurl.js
export const PROBE_TIMEOUT_MS = 700;
/** F659: a socket that closes within this long of opening is not a node server (MC's console port used to accept the
 *  upgrade and close it with 4404), so an open counts as a hit only once it has stayed open this long. */
export const PROBE_OPEN_GRACE_MS = 120;
/** Review pass 1: 32 in flight is far too many. Closing a socket that is still CONNECTING does not free
 *  it in a WebView, so a wide pool leaves the phone holding hundreds of half-open sockets and the ones
 *  behind them never get to dial before their own timeout expires -- the sweep would then miss the one
 *  MC on the LAN. Eight at a time, with a breath between batches, keeps every probe honest. */
export const PROBE_POOL = 8;
/** Idle between batches so the platform can actually reap the sockets we just closed. */
export const PROBE_PACING_MS = 40;
export const HOSTS_PER_SUBNET = 254;

/** '192.0.2.149' → '192.0.2'; anything that is not a dotted-quad IPv4 → null.
 * @param {unknown} ip
 * @returns {string|null} */
export function subnetOf(ip) {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(String(ip == null ? '' : ip).trim());
  if (!m) return null;
  const parts = m.slice(1).map(Number);
  if (parts.some(n => n > 255)) return null;
  return parts.slice(0, 3).join('.');
}

/** Split a ws url into { host, port, path }, or null if it is not one.
 * @param {unknown} url
 * @returns {WsTarget|null} */
export function parseWsTarget(url) {
  const m = /^wss?:\/\/([^/:?#]+)(?::(\d+))?([^?#]*)/i.exec(String(url == null ? '' : url).trim());
  if (!m) return null;
  return { host: m[1], port: m[2] ? Number(m[2]) : null, path: m[3] || '/ws' };
}

/** The phone's own IPv4, if the object we were handed carries one.
 *  Capacitor's Network plugin reports `{connected, connectionType}` and nothing else, so on Android the app hands
 *  this BrxNet's `wifiInfo()` (`ipv4`, the held Wi-Fi's address, F696); elsewhere it returns null and `sweepPlan`
 *  falls back to the current join's subnet. */
/** @param {unknown} status @returns {string|null} */
export function localIpFrom(status) {
  if (!status || typeof status !== 'object') return null;
  const values = /** @type {Record<string, unknown>} */ (status);
  for (const k of ['ipAddress', 'ip', 'ipv4', 'ipv4Address', 'address', 'localIp']) {
    const v = values[k];
    if (typeof v === 'string' && subnetOf(v)) return v;
  }
  return null;
}

/**
 * What to sweep, in order: the phone's own /24, then the CURRENT join's /24, then the common ranges.
 * `joinUrl` must be this run's join target — a remembered address is what sent the field sweep after a
 * subnet the phone had not been on since the day before.
 * @param {SweepPlanOptions} [options]
 * @returns {SweepPlan}
 */
export function sweepPlan({ localIp = null, joinUrl = null, extra = DEFAULT_SUBNETS } = {}) {
  /** @type {string[]} */ const subnets = [];
  /** @param {string|null} sn */ const push = sn => { if (sn && !subnets.includes(sn)) subnets.push(sn); };
  push(subnetOf(localIp));
  const target = parseWsTarget(joinUrl);
  if (target) push(subnetOf(target.host));
  for (const sn of extra || []) push(subnetOf(`${sn}.1`));
  const ports = [];
  if (target && target.port && target.port !== MC_CONSOLE_PORT) ports.push(target.port);   // F659: 8765 is the HTTP console, never a node port
  if (!ports.includes(MC_WS_PORT)) ports.push(MC_WS_PORT);
  return { subnets, ports, path: (target && target.path) || '/ws' };
}

/**
 * Is there a websocket server at `url`? Opens, and closes again on `onopen` WITHOUT sending anything.
 * Resolves false on error/close-before-open and on the timeout (a host with no route fires no event at
 * all — that is the case the timeout exists for).
 * @param {string} url
 * @param {ProbeOptions} [options]
 * @returns {Promise<boolean>}
 */
export function probeWsOpen(url, options = {}) {
  return probeWs(url, options).then(r => r === 'open');
}

/**
 * `probeWsOpen` with the outcome named (F294): 'open' | 'closed' | 'timeout' | 'threw'.
 * @param {string} url
 * @param {ProbeOptions} [options]
 * @returns {Promise<'open'|'closed'|'timeout'|'threw'>}
 */
export function probeWs(url, { wsFactory, timers = globalThis, timeoutMs = PROBE_TIMEOUT_MS } = {}) {
  return new Promise(resolve => {
    /** @type {DiscoverWebSocket|null} */ let ws = null;
    let done = false;
    /** @type {unknown} */ let timer = null;
    /** @type {unknown} */ let grace = null;
    /** @param {'open'|'closed'|'timeout'} ok */ const finish = ok => {
      if (done) return; done = true;
      if (grace != null) { try { timers.clearTimeout(grace); } catch (_) { /* ignore */ } grace = null; }
      if (timer != null) { try { timers.clearTimeout(timer); } catch (_) { /* ignore */ } timer = null; }
      if (ws) {
        try { ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null; } catch (_) { /* ignore */ }
        try { ws.close(1000, 'probe'); } catch (_) { /* ignore */ }
      }
      resolve(ok);
    };
    // The clock starts when this probe DIALS, never when it was queued: an earlier version armed the
    // timer before the socket existed, so a probe waiting its turn could burn its whole window without
    // having opened anything and report a live MC as dead.
    try { ws = wsFactory ? wsFactory(url) : null; } catch (_) { resolve('threw'); return; }
    if (!ws) { resolve('threw'); return; }
    timer = timers.setTimeout(() => finish(grace != null ? 'open' : 'timeout'), timeoutMs);   // opened and not closed by the bound: a hit
    ws.onopen = () => {                      // upgraded — a server is there, if it stays. No hello, ever.
      if (!done && grace == null) grace = timers.setTimeout(() => finish('open'), Math.min(PROBE_OPEN_GRACE_MS, Math.floor(timeoutMs / 4)));
    };
    ws.onerror = () => { /* onclose follows, or the timeout has it */ };
    ws.onclose = () => finish('closed');
    ws.onmessage = () => { /* nothing was sent, so nothing meaningful can arrive */ };
  });
}

/**
 * F294: an `onEvent` that writes one plain line per sweep event to `log`, so a missed MC says why (a pause during a gun
 * connect, hosts that timed out, hosts that closed, a socket factory that threw) or that it was stopped, never a miss.
 * @param {(message:string, cls?:string) => void} log
 * @returns {(event:SweepEvent) => void}
 */
export function sweepLogger(log) {
  return e => {
    if (e.type === 'pause') log(`sweep paused (${e.reason}) at ${e.subnet}.${e.host}`, 'li');
    else if (e.type === 'resume') log(`sweep resumed after ${(e.pausedMs / 1000).toFixed(1)} s`, 'li');
    else if (e.type === 'subnet') {
      log(`sweep ${e.subnet}.0/24: ${e.probed} probed, ${e.open} open, ${e.closed} closed, ${e.timeout} timed out, `
        + `${e.threw} threw (${(e.ms / 1000).toFixed(1)} s)`, 'li');
    } else if (e.type === 'stopped') log(`sweep stopped${e.subnet ? ` during ${e.subnet}.0/24` : ''}: MC bound or its address changed`, 'li');
  };
}

/**
 * Sweep the planned /24s for MC's node socket. Returns the ws url that answered, or null.
 * @param {SweepOptions} [o]  `subnets`/`ports`/`path` from `sweepPlan`, plus the injectable machinery the tests use.
 * @returns {Promise<string|null>}
 */
export async function sweepForMc({ subnets = [], ports = [MC_WS_PORT], path = '/ws', wsFactory,
                                   timers = globalThis, timeoutMs = PROBE_TIMEOUT_MS, pool = PROBE_POOL,
                                   pacingMs = PROBE_PACING_MS, hosts = HOSTS_PER_SUBNET,
                                   shouldStop = () => false, isPaused = () => false, onSubnet = null,
                                   onEvent = null } = {}) {
  /** @type {string|null} */ let hit = null;
  /** @param {SweepEvent} e */ const emit = e => { if (onEvent) { try { onEvent(e); } catch (_) { /* ignore */ } } };
  /** @type {string|null} */ let current = null;
  let host = 1;
  /** @returns {Promise<void>} */
  const idle = () => new Promise(resolve => timers.setTimeout(() => resolve(), pacingMs));
  // Office test 2026-09-19 (Pixel 4/5): the sweep ran ON TOP of a gun connect and was the likely cause of
  // the 1-2 s freeze before the picker's "Connecting to <gun>…" screen -- both contend for the same radio
  // stack and the same JS main thread. `isPaused` is polled between batches, same as `shouldStop`, except a
  // paused sweep waits rather than gives up: the batch that was already in flight is left to finish (their
  // own PROBE_TIMEOUT_MS bounds that), and the NEXT batch does not start until the connect is done.
  const waitWhilePaused = async () => {
    const why = isPaused();
    if (!why || shouldStop()) return;
    const t0 = Date.now();
    emit({ type: 'pause', reason: typeof why === 'string' ? why : 'paused', subnet: current || '', host });
    while (isPaused() && !shouldStop()) await idle();
    emit({ type: 'resume', pausedMs: Date.now() - t0 });
  };
  let toldStop = false;
  const stopped = () => {
    if (hit) return true;
    if (!shouldStop()) return false;
    if (!toldStop) { toldStop = true; emit({ type: 'stopped', subnet: current }); }
    return true;
  };
  for (const sn of subnets) {
    if (stopped()) break;
    current = sn; host = 1;
    await waitWhilePaused(); if (stopped()) break;
    if (onSubnet) { try { onSubnet(sn); } catch (_) { /* ignore */ } }
    const tally = { probed: 0, open: 0, closed: 0, timeout: 0, threw: 0 };
    const t0 = Date.now();
    for (let start = 1; start <= hosts; start += pool) {
      host = start;
      if (hit || shouldStop()) break;
      await waitWhilePaused(); if (hit || shouldStop()) break;
      const batch = [];
      for (let i = start; i < start + pool && i <= hosts; i++) batch.push(i);
      await Promise.all(batch.map(async i => {
        for (const port of ports) {
          if (hit) return;                  // one answered inside this very batch -- stop, don't finish the row
          const url = `ws://${sn}.${i}:${port}${path}`;
          const r = await probeWs(url, { wsFactory, timers, timeoutMs });
          tally.probed++; tally[r]++;
          if (r === 'open') { if (!hit) hit = url; return; }
        }
      }));
      if (hit) break;
      if (pacingMs > 0) await idle();
    }
    emit({ type: 'subnet', subnet: sn, ...tally, ms: Date.now() - t0 });
  }
  stopped();
  return hit;
}
