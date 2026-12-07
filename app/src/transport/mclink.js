// MC address discovery and dial lifecycle for the HUD and station phones.
// The caller supplies sockets, scan services and node-specific Transport setup.
import { McAutoJoin, namedDialPending } from './autojoin.js';
import { sweepPlan, localIpFrom, sweepForMc, sweepLogger } from './discover.js';
import { startUtilitySweep } from './utility-join.js';
import { normaliseMcUrl } from '../mcurl.js';

export const MC_MDNS_SERVICE = '_openbrx._tcp.';
export const AUTOJOIN_LOCK_MS = 10 * 60 * 1000;

/** @typedef {import('./transport.js').Transport} Transport */
/** @typedef {{remember?:boolean, trusted?:boolean, user?:boolean, firstContact?:boolean,
 *   wsFactory?:((url:string) => any), connect?:any}} DialOptions */
/** @typedef {{rememberAtDial:(o:DialOptions)=>boolean, rememberAtBound:(o:DialOptions)=>boolean,
 *   autoJoin:string, sweep:string}} LinkPolicy */

export const HUD_POLICY = Object.freeze({
  // F659: only an address the player named just now is stored at dial (a typed or scanned one must survive a reload
  // before its first welcome). Boot, reconnect and `window.brx.connectMc` store nothing: the bind does.
  rememberAtDial: (/** @type {DialOptions} */ { remember, user }) => !!remember && user === true,
  rememberAtBound: () => true,
  autoJoin: 'proof',
  sweep: 'suggest',
});
export const STATION_POLICY = Object.freeze({
  rememberAtDial: (/** @type {DialOptions} */ { trusted }) => !!trusted,         // the old `if (trusted)` / `!trusted`, exactly
  rememberAtBound: (/** @type {DialOptions} */ { trusted }) => !trusted,
  autoJoin: 'untrusted',
  sweep: 'dial',
});

/** The station lock compares the machine, not the port: an MC on the held host at another port counts as the
 *  same MC (mclink.test.mjs pins it). Not autojoin.js `hostOf`, which keeps the port (one MC = one host:port).
 *  @param {string|null|undefined} url */
function mcHostname(url) {
  try { return new URL(String(url).replace(/^ws/, 'http')).hostname.toLowerCase(); } catch (_) { return ''; }
}

/** @param {any} res */
export function discoveredUrl(res) {
  if (!res || (res.action !== 'resolved' && res.action !== 'added')) return null;
  const svc = res.service || {};
  const ip = svc.ipv4Addresses && svc.ipv4Addresses[0];
  if (!ip || !svc.port) return null;
  const n = normaliseMcUrl(`ws://${ip}:${svc.port}/ws`);   // F659: the record's path is not trusted, the node path is /ws
  return n.refused === undefined ? n.url : null;
}

/** F659: the MC's own start time from its mDNS TXT record, or undefined (an older MC, or a sweep hit). @param {any} res */
export function discoveredStartedAt(res) {
  const raw = res && res.service && res.service.txtRecord && res.service.txtRecord.started_at;
  const n = Number(raw);
  return raw !== undefined && raw !== '' && Number.isFinite(n) && n > 0 ? n : undefined;
}

export class McLink {
  /** @param {{policy:LinkPolicy, makeTransport:(previous:Transport|null, options:DialOptions)=>Transport,
   *   current:()=>Transport|null, setCurrent:(transport:Transport)=>void,
   *   remember:(url:string, bound:boolean)=>void, now?:()=>number}} options */
  constructor({ policy, makeTransport, current, setCurrent, remember, now = () => Date.now() }) {
    this.policy = policy;
    this.makeTransport = makeTransport;
    this.current = current;
    this.setCurrent = setCurrent;
    this.remember = remember;
    this.now = now;
    this.autoJoin = new McAutoJoin({ now });
    /** @type {Transport|null} */ this.userDial = null;
    /** @type {Transport|null} */ this.firstContactDial = null;
    this.sweeping = false;
    this.sweepAgain = false;   // F696: a sweep asked for while one runs runs once more after it, on a fresh network reading
    /** @type {Map<string, number>} */ this.refusedAt = new Map();
  }

  /** @param {string} url @param {DialOptions} options @param {(transport:Transport)=>void} prepare */
  dial(url, options, prepare) {
    if (!url) return null;
    if (this.policy.rememberAtDial(options)) this.remember(url, false);
    const previous = this.current();
    if (previous) { try { previous.close(); } catch (_) { /* ignore */ } }
    const transport = this.makeTransport(previous, { wsFactory: options.wsFactory });   // never the join secrets
    this.setCurrent(transport);
    this.userDial = options.user === true ? transport : null;
    this.firstContactDial = options.firstContact === true ? transport : null;
    prepare(transport);
    return { transport, promise: transport.connect(options.connect) };
  }

  /** @param {Transport} transport @param {string|null} url @param {DialOptions} options */
  bound(transport, url, options) {
    // Review #8 (a named change): a transport that binds after a redial replaced it is stale. The old code still
    // remembered the CURRENT dial's URL then (an unproven proof dial on the HUD) and reset the auto-join state
    // (candidates, the proof cooldown); now a stale bind does neither.
    if (this.current() !== transport) return;
    if (this.policy.rememberAtBound(options) && url) this.remember(url, true);
    if (this.policy.autoJoin === 'proof') this.autoJoin.onBound(url || undefined);
  }

  userDialPending() { return namedDialPending(this.userDial && { t: this.userDial }, this.current()); }
  /** @param {string} url @param {string} source
   *  @param {{remembered:string|null, hasTrustKey:boolean}} context @param {number} [startedAt] */
  found(url, source, { remembered, hasTrustKey }, startedAt) {
    const current = this.current();
    const live = current && !current.closed ? current : null;
    const firstContactLive = !!(live && this.firstContactDial === live && live.state !== 'bound');
    return this.autoJoin.onFound(url, source, { bound: !!(current && current.state === 'bound'),
      dialling: live && live.url, verifying: !!(live && (live.verify || firstContactLive)),
      hasTrustKey, remembered, userDialPending: this.userDialPending(),
      welcomeOpen: !!(live && live.state !== 'bound' && typeof live.welcomeWindowOpen === 'function' && live.welcomeWindowOpen()) }, startedAt);
  }

  /** @param {any} zeroconf @param {(url:string, startedAt?:number)=>void} onFound
   *  @param {(error:unknown, phase:string)=>void} onError */
  watch(zeroconf, onFound, onError) {
    if (!zeroconf) return;
    try {
      zeroconf.watch({ type: MC_MDNS_SERVICE, domain: 'local.' }, (/** @type {any} */ res) => {
        try { const url = discoveredUrl(res); if (url) onFound(url, discoveredStartedAt(res)); }
        catch (e) { onError(e, 'discovery'); }
      }).catch((/** @type {unknown} */ e) => onError(e, 'watch'));
    } catch (e) { onError(e, 'init'); }
  }

  /** @param {string} url @param {{inPlay:boolean, lastBoundAt:number, heldUrls:(string|null)[],
   *  remembered:string, log:(message:string, cls?:string)=>void}} context */
  allowAutoJoin(url, { inPlay, lastBoundAt, heldUrls, remembered, log }) {
    if (this.policy.autoJoin !== 'untrusted' || !inPlay) return true;
    const boundAt = Number(lastBoundAt) || 0;
    const now = this.now();
    if (!boundAt || now - boundAt >= AUTOJOIN_LOCK_MS) return true;
    const held = heldUrls.map(mcHostname).filter(Boolean);
    if (held.includes(mcHostname(url))) return true;
    if (now - (this.refusedAt.get(url) || -Infinity) >= 60000) {
      this.refusedAt.set(url, now);
      log(`MC FOUND AT ${url}, NOT JOINING: THE STATION IS IN PLAY AND ${held.length ? `ITS MC IS ${remembered || held[0]}` : 'HOLDS NO MC ADDRESS'} (HOLD RANGE TO CHANGE IT)`, 'le');
    }
    return false;
  }

  /** @param {any} options */
  runSweep(options) {
    return this.policy.sweep === 'dial' ? startUtilitySweep(options) : this.sweepHud(options);
  }

  /** @param {{isBound:()=>boolean, isOnline:()=>boolean, getNetworkStatus:()=>Promise<any>,
   *  joinUrl:()=>string|null, remembered:()=>string, wsFactory:(url:string)=>any, isPaused:()=>(boolean|string),
   *  log:(message:string, cls?:string)=>void, onFound:(url:string, source:string)=>void,
   *  sweep?:(options:import('./discover.js').SweepOptions)=>Promise<string|null>}} options */
  async sweepHud({ isBound, isOnline, getNetworkStatus, joinUrl, remembered, wsFactory, isPaused,
                   log, onFound, sweep = sweepForMc }) {
    // F696 (field 2026-12-06): the boot sweep ran before the phone joined Wi-Fi, and the network-up sweep that came while
    // it still ran was dropped, so the field subnet was never swept. A request during a sweep now runs one more, after it.
    if (this.sweeping) { this.sweepAgain = true; return; }
    this.sweeping = true;
    const once = async () => {
      if (isBound() || !isOnline()) return;
      let localIp = null;
      try { localIp = localIpFrom(await getNetworkStatus()); } catch (_) { /* ignore */ }
      const plan = sweepPlan({ localIp, joinUrl: joinUrl() });   // read after the network wait, as before
      const urlAtStart = remembered();
      // a new request (the network came back) stops this pass: the next one reads the new address first
      const shouldStop = () => isBound() || remembered() !== urlAtStart || this.sweepAgain;
      log(`sweeping for Mission Control on ${plan.subnets.map(sn => sn + '.x').join(', ')} :${plan.ports.join('/')}…`, 'li');
      const found = await sweep({ ...plan, wsFactory, shouldStop, isPaused,
        onSubnet: sn => log(`sweep: ${sn}.0/24`, 'li'), onEvent: sweepLogger(log) });   // F294: why it missed
      if (!found) { if (!shouldStop()) log('sweep found no Mission Control — QR/manual join', 'li'); return; }
      if (!shouldStop()) { onFound(found, 'sweep'); this.sweepAgain = false; }   // found: no second suggestion
    };
    try {
      do { this.sweepAgain = false; await once(); } while (this.sweepAgain);
    } finally { this.sweeping = false; this.sweepAgain = false; }
  }
}
