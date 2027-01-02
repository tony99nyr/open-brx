// How a UTILITY phone (utility.js) finds and names Mission Control. Pure, so `node --test` can drive it:
// utility.js pulls in the DOM and the plugins at import time.
//
// 1. `startUtilitySweep`: the LAN sweep fallback for the utility screen's own search (bench 2026-09-24,
//    app 0.4.10, Pixel 5). The utility search was mDNS-only. MC in WSL sits behind a Windows portproxy,
//    so its mDNS never reaches the LAN, and the screen said "SEARCHING THIS WI-FI" forever while the
//    player screen's sweep (app.js `sweepForMc`) found MC at 192.0.2.55:8766 on the same Wi-Fi.
//    A utility phone has no player takeover key, so a hit may auto-join (`trusted: false`, the same as an
//    mDNS hit). A player phone only SUGGESTS a sweep hit; see app.js.
// 2. `resolveTypedMc`: what the typed-address buttons dial. The HUD runs the text through `parseMcJoin`
//    first (app.js `onSetUrl`); the utility buttons passed it raw, so a pasted console address
//    (`http://<host>:8765/`) was saved as settings.mc and redialled on every start.

import { parseMcJoin, normaliseMcUrl, MC_URL_KEY } from '../mcurl.js';
import { sweepPlan, sweepForMc, sweepLogger, subnetOf, probeWsOpen, HOSTS_PER_SUBNET } from './discover.js';

/** @typedef {import('./discover.js').DiscoverWebSocket} DiscoverWebSocket */
/** @typedef {import('./discover.js').DiscoverTimers} DiscoverTimers */
/** @typedef {import('./discover.js').SweepOptions} SweepOptions */
/** @typedef {{url:string, join:boolean, pub:string|null, secret:string|null, note:string|null}} TypedMc  `join`: a join code, so pub/secret replace the held ones (null clears), as the HUD's onSetUrl does */
/** @typedef {{isBound: () => boolean, operatorUrl: () => boolean, connect: (url:string, options:{trusted:false}) => void,
 *   log?: (msg:string, cls?:string) => void, wsFactory?: (url:string) => DiscoverWebSocket, getLocalIp?: () => Promise<string|null>,
 *   isOnline?: () => boolean, timers?: DiscoverTimers, firstDelayMs?: number, everyMs?: number, ownOnly?: boolean,
 *   playerUrl?: () => (string|null),
 *   sweep?: (options:SweepOptions) => Promise<string|null>, sweepOptions?: SweepOptions}} UtilitySweepOptions */

/** p111: the address the player screen of this phone last joined or was given (`brx.mc_url`), or ''. */
function storedPlayerUrl() { try { return localStorage.getItem(MC_URL_KEY) || ''; } catch (_) { return ''; } }
/** The probe window for that one address: longer than a sweep's, because it costs one socket. */
const PLAYER_PROBE_MS = 2000;

/** First sweep this long after discovery starts, if mDNS has not bound the phone by then. */
export const UTILITY_SWEEP_FIRST_MS = 4000;
/** Then again this long after each sweep that ended unbound. */
export const UTILITY_SWEEP_EVERY_MS = 30000;

/** With the phone's own address known: the wait between two sweep steps. One step is the own /24 (about 24 s) and half
 *  of one guessed /24 (about 12 s), so an MC on the phone's Wi-Fi is found within about 40 s. The radio is busy 36 of
 *  each 40 s, near today's 168 of 198 s. The guessed subnets come round less often. */
export const UTILITY_SWEEP_GAP_MS = 4000;
/**
 * The typed text → what to dial, or null for empty text. F659: `normaliseMcUrl` (mcurl.js) is the one rule.
 * - A join code or a ws(s):// url: its url, pub and secret (`join` true, so they replace the held ones).
 * - An http(s):// console address: MC's node socket (`ws://<host>:8766/ws`), with a note to log.
 * - A bare host: the node port and path.
 * - Anything that cannot be an address: `{refused}`.
 * @param {string|null|undefined} text
 * @returns {TypedMc|{refused:string}|null}
 */
export function resolveTypedMc(text) {
  const t = String(text == null ? '' : text).trim();
  if (!t) return null;
  const n = normaliseMcUrl(t);
  if (n.refused !== undefined) return { refused: n.refused };
  const isJoin = !!parseMcJoin(t);
  const consoleLink = /^https?:\/\//i.test(t) && !isJoin && n.url.startsWith('ws://');
  return { url: n.url, join: isJoin, pub: n.join.pub || null, secret: n.join.secret || null,
    note: consoleLink ? `that is the console address; connecting to the default node port ${n.url}` : null };
}

/**
 * Sweep the LAN for MC while the utility phone is unbound and the operator named no address.
 * First round after `firstDelayMs`. With no address for this phone, each round is the whole plan and the next one
 * starts `everyMs` later. With one, each round is the own /24 and half of one guessed /24, and the next starts
 * UTILITY_SWEEP_GAP_MS later. It ends for good
 * once the phone is bound or the operator types or scans a URL, and a round in flight ends at the next batch.
 * Each round first probes the player screen's last address (p111), which on this phone is often newer than the
 * station's own. A hit is untrusted, like any sweep hit.
 * `ownOnly` (p118, the player screen): each round is the own /24 alone, `everyMs` apart, and none without an address.
 * @param {UtilitySweepOptions} o
 * @returns {{stop(): void, readonly stopped: boolean, readonly rounds: number}}
 */
export function startUtilitySweep({ isBound, operatorUrl, connect, log = () => {}, wsFactory, getLocalIp = async () => null,
                                    isOnline = () => true, timers = globalThis, firstDelayMs = UTILITY_SWEEP_FIRST_MS,
                                    everyMs = UTILITY_SWEEP_EVERY_MS, ownOnly = false, playerUrl = storedPlayerUrl, sweep = sweepForMc, sweepOptions = {} }) {
  let stopped = false, rounds = 0, guess = 0;
  /** @type {unknown} */ let timer = null;
  const done = () => stopped || isBound() || operatorUrl();
  const stop = () => {
    stopped = true;
    if (timer != null) { try { timers.clearTimeout(timer); } catch (_) { /* ignore */ } timer = null; }
  };
  /** @param {number} ms */
  const schedule = ms => { if (!stopped) timer = timers.setTimeout(() => { timer = null; void round(); }, ms); };
  const round = async () => {
    if (done()) { stop(); return; }
    if (!isOnline()) { schedule(everyMs); return; }   // no network, no sweep this round
    /** @type {string|null} */ let localIp = null;
    try { localIp = await getLocalIp(); } catch (_) { /* ignore */ }
    if (ownOnly && !subnetOf(localIp)) { schedule(everyMs); return; }
    rounds++;
    const plan = sweepPlan({ localIp });              // never a remembered url: that swept yesterday's subnet (F139)
    const own = subnetOf(localIp);
    const half = Math.ceil((sweepOptions.hosts || HOSTS_PER_SUBNET) / 2);
    const others = plan.subnets.filter(sn => sn !== own);
    /** @type {{subnets:string[], from?:number, hosts?:number}[]} */ let legs = [{ subnets: plan.subnets }];
    if (ownOnly && own) legs = [{ subnets: [own] }];
    else if (own && others.length) {
      const sn = others[Math.floor(guess / 2) % others.length];
      const [from, hosts] = guess % 2 ? [half + 1, sweepOptions.hosts || HOSTS_PER_SUBNET] : [1, half];
      guess++;
      legs = [{ subnets: [own] }, { subnets: [sn], from, hosts }];
    }
    const player = ownOnly ? '' : normaliseMcUrl(playerUrl() || '').url || '';
    /** @type {string|null} */ let found = null;
    if (player && !sweepOptions.skip?.(player) && await probeWsOpen(player, { wsFactory, timers, timeoutMs: PLAYER_PROBE_MS })) found = player;
    if (done()) { stop(); return; }
    if (!found) log(`sweeping for Mission Control on ${legs.map(l => l.subnets.map(sn => sn + '.x').join(', ') + (l.from ? ` (${l.from}-${l.hosts})` : '')).join(', ')} :${plan.ports.join('/')}…`, 'li');
    try {
      for (const leg of found ? [] : legs) {
        found = await sweep({ ...plan, ...sweepOptions, ...leg, wsFactory, timers, shouldStop: done,
          onSubnet: sn => log(`sweep: ${sn}.0/24`, 'li'), onEvent: sweepLogger(log) });   // F294: why it missed
        if (found || done()) break;
      }
    } catch (e) { log('MC sweep: ' + (e instanceof Error ? e.message : String(e)), 'le'); }
    if (done()) { stop(); return; }
    if (found) {
      log(`MISSION CONTROL FOUND BY SWEEP — ${ownOnly ? 'AT' : 'CONNECTING'} ${found}`, 'lk');
      connect(found, { trusted: false });
    } else log('sweep found no Mission Control — QR/manual join', 'li');
    schedule(own && !ownOnly ? UTILITY_SWEEP_GAP_MS : everyMs);   // a hit that does not bind is skipped, so go on soon
  };
  schedule(firstDelayMs);
  return { stop, get stopped() { return stopped; }, get rounds() { return rounds; } };
}
