// Node-side Transport — the M-NET client (docs/spec/contracts.md §5/§5a/§7 (the retired net.md §6 interface, archived at docs/archive/spec-net.md)).
// A pure state machine over a WebSocket-like object. The app owns the engine, HUD, BLE and the
// §3.10 resync; this owns the wire: hello/welcome hydration, bind, live-only status, the persisted
// fact ring + batch flush + ack prune, NTP-lite sync, reconnect with backoff.
//
// F153 (field 2026-09-12): every leg of the dial ladder has a PRE-OPEN giveup (a dial that never fires
// any event is the normal failure on a phone, and the OS timeout is ~2 minutes), a new connect() aborts
// whatever is in flight rather than queueing behind it, and `dialNow()` restarts the ladder the moment
// the platform says the network came back.
//
// A28 backhaul (contracts §5d): when MC hands us a `pub` (its tunnel URL) alongside the LAN `url`,
// the LAN is PRIMARY and pub is a FALLBACK. Every pass dials the LAN first; a LAN attempt that fails
// before welcome falls straight to pub (no backoff consumed), and a pub attempt that fails before
// welcome ends the pass. While bound on the LAN we never touch pub: no probe, no drop. A phone riding
// pub stays there until that socket drops, and the next pass is LAN first again. With no pub the loop
// is exactly what it was.
//
// F595 (2026-10-24): MC now starts its tunnel during kit and pushes `join.pub` to every phone. The old
// pub-first ladder (and its PUB_RETRY_MS probe that dropped a working LAN link) would have moved every
// phone's redial into the config-ack window, and a Wi-Fi-only phone cannot reach pub at all.
import * as E from './envelope.js';
import { Ring, defaultStorage } from './ring.js';
import { Clock } from './clock.js';
import { APP_VER, platformName, deviceModel } from '../build.js';
import { newChallenge, matchingKey, validTrustKey } from './mcproof.js';

/** A93: an SSID of 1 to 32 characters and a WPA passphrase (8 to 63) or none (an open network).
 *  @param {any} v @returns {v is {ssid: string, password: string}} */
export const validFieldWifi = v => !!v && typeof v === 'object' && typeof v.ssid === 'string' && v.ssid.length >= 1 && v.ssid.length <= 32
  && typeof v.password === 'string' && (v.password === '' || (v.password.length >= 8 && v.password.length <= 63));

/** @typedef {{getItem(key:string): string|null, setItem(key:string, value:string): void, removeItem(key:string): void}} TransportStorage */
/** @typedef {{onopen: WebSocket['onopen'], onmessage: WebSocket['onmessage'], onerror: WebSocket['onerror'], onclose: WebSocket['onclose'], send(data:string): void, close(code?:number, reason?:string): void, bufferedAmount?: number}} TransportSocket */
/** @typedef {{setTimeout(callback: (...args:any[]) => void, ms:number): unknown, clearTimeout(id:unknown): void}} TransportTimers */
/** @typedef {{node_id?:string, node_type?:string, app_ver?:string, platform?:string, connection_type?:'wifi'|'cellular'|'none'|'unknown'|null}} TransportNode */
/** F346 (d) r1: `mc_url` = the MC url the utility was bound to; the proof goes to that url only.
 *  @typedef {{node_id:string, node_key:string, mc_url?:string}} PriorUtility */
/** @typedef {{name:string, tail:string, fw?:string}} TransportGun */
/** @typedef {{baseMs:number, capMs:number, jitter:number}} BackoffOptions */
/** @typedef {Record<string, unknown>} TransportBody */
/** @typedef {{v:number, kind:string, id:string, t:number, body:TransportBody, seq?:number}} TransportEnvelope */
/** @typedef {{url?:string, mdns?:string, qr?:string, pub?:string|null, secret?:string|null, trusted?:boolean, verify?:boolean, firstContact?:boolean}} ConnectOptions */
/** @typedef {{storage?:TransportStorage, wsFactory?:(url:string) => TransportSocket, node?:TransportNode, gun?:TransportGun|null, priorUtility?:PriorUtility|null, heartbeatMs?:number, now?:() => number, timers?:TransportTimers, random?:() => number, backoff?:BackoffOptions, helloTimeoutMs?:number, welcomeTimeoutMs?:number, keyPrefix?:string, backhaulGiveupMs?:number, lanGiveupMs?:number, reclaimRetryMs?:number, randomBytes?:(n:number) => Uint8Array, log?:((line:string) => void)|null}} TransportOptions */
/** @typedef {{type?:string, t?:number, match_id?:string|null, node_id?:string, player_id?:string|null} & Record<string, unknown>} TransportFact */
/** @typedef {Record<string, unknown> & {pending?:number, dropped?:number, preflight?:Record<string, unknown>}} StatusBody */
/** @typedef {'offline'|'connecting'|'open'|'bound'|'rejected'} TransportState */
/** @typedef {'lan'|'backhaul'} DialVia */
/** @typedef {{resolve(value:TransportBody):void, reject(reason:unknown):void}} WelcomePromise */
/** @typedef {{code?:number, reason?:string}} CloseEventLike */

/** The MC kinds handed to `onMessage` subscribers (the engine, utility.js, app.js). A kind missing HERE
 *  decodes and validates perfectly and then goes nowhere — no error, no log, the feature simply never runs.
 *  That is the F105 trap (`station_config`: "MC never arms a station") and it caught `result` (A24) too.
 *  EXPORTED so `test/transport.test.mjs` can pin DELIVERED ⊇ every `case` in the engine's `onMcMessage`. */
export const DELIVERED = new Set(['assign', 'config', 'tutorial', 'start', 'feedback', 'control', 'apply', 'score', 'time_res', 'pull_log', 'loadout_ack', 'alert',
  'result',           // A24: the match result. Without this line the whole FINAL RESULTS screen is dead on the real wire.
  'station_config',   // A13.5 (F104/F105)
  'station_update']);  // A56 (S58): a powerup station's available / taken state

/** A28.2: a cosmetic-only difference (scheme/host case, a trailing '/') must not look like "a
 *  different MC" and wipe a held pub/secret -- normalize before comparing a stored url to a given one. */
/** @param {unknown} u @returns {string} */
function normUrl(u) {
  const s = String(u || '');
  const i = s.indexOf('://');
  if (i < 0) return s;
  const scheme = s.slice(0, i).toLowerCase();
  const rest = s.slice(i + 3);
  const slash = rest.indexOf('/');
  const host = (slash < 0 ? rest : rest.slice(0, slash)).toLowerCase();
  let path = slash < 0 ? '' : rest.slice(slash);
  if (path.length > 1 && path.endsWith('/')) path = path.slice(0, -1);
  return `${scheme}://${host}${path}`;
}

/** @param {unknown} value @returns {TransportBody|null} */
function objectBody(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? /** @type {TransportBody} */ (value)
    : null;
}

export const BACKHAUL_GIVEUP_MS = 8000;   // A28.3: no welcome over pub within this -> the pass ends
/** F153a (field 2026-09-12): the LAN leg of the ladder needs the SAME pre-open giveup the backhaul leg
 *  got. A phone that is off the field Wi-Fi dials a LAN address no route can reach; Android's connect
 *  timeout is ~2 minutes and for those two minutes the pub we are holding is never tried again. Measured
 *  cost in the field: mobile data came back and the node took ~3 minutes to reappear, missing the rest of
 *  the match. With this a dead LAN gives way to pub inside this bound (F595: the ladder is lan -> pub, with
 *  the ordinary backoff, cap 10 s, between full passes), so a walk off the Wi-Fi costs seconds. */
export const LAN_GIVEUP_MS = 8000;
export const PRIOR_UTILITY_KEY = 'brx.prior_utility';
/** The one owner of the page-role key: 'hud' or 'utility', the page the app opens on (app.js reads and writes it, utility.js flips it on exit). */
export const ROLE_KEY = 'brx.role';
/** The key the LAN url that a held backhaul pair belongs to is stored under, for a transport with this key prefix. */
/** @param {string} keyPrefix */
export const pubUrlKey = keyPrefix => `${keyPrefix}.pub_url`;

/** The app calls this only after `bound`; an unacknowledged proof remains available for a retry.
 * @param {{priorUtilityConsumed?:boolean}|null} transport
 * @param {TransportStorage} storage
 * @returns {boolean}
 */
export function clearConsumedPriorUtilityHandoff(transport, storage = defaultStorage()) {
  if (!transport || transport.priorUtilityConsumed !== true) return false;
  try { storage.removeItem(PRIOR_UTILITY_KEY); return true; } catch (_) { return false; }
}

/** F430 (review, 2026-09-26): a prior-utility handoff (`PRIOR_UTILITY_KEY`) older than this is never
 *  dialled by `priorUtilityReconnectUrl` below, even if its `mc_url` still parses fine -- a station that
 *  moved networks or was decommissioned must not sit in `localStorage` as a standing dial target. */
export const PRIOR_UTILITY_HANDOFF_MAX_AGE_MS = 60 * 60 * 1000;   // about 1 hour

/** F421 (bench 2026-09-26): the address a phone just RELEASED from utility mode should dial first, before
 *  falling back to mDNS/sweep discovery. `utility.js exitToHud` already writes the MC url it was bound to
 *  as a station into the handoff (`PRIOR_UTILITY_KEY`) alongside the takeover proof — a released phone has
 *  no remembered HUD address (it never dialled MC as a HUD before) and used to depend on rediscovery alone,
 *  which can simply miss (bench: one phone sat on "NOT JOINED YET" with no discovered row for the rest of
 *  the sitting). A remembered address (named by the player, or one that already bound this phone as a HUD)
 *  always wins over the handoff, which is why `remembered` gates this.
 *
 *  F430 (review, 2026-09-26): the handoff never expired, so an old `mc_url` (a station that moved networks,
 *  or was decommissioned) could sit in `localStorage` and be dialled indefinitely. `exitToHud` now stamps
 *  the handoff with `at` only when it actually wrote an `mc_url` (only a phone that was really `bound`
 *  does), and this refuses one older than `PRIOR_UTILITY_HANDOFF_MAX_AGE_MS`.
 * @param {{mc_url?:string, at?:number}|null} priorUtility
 * @param {string|null|undefined} remembered
 * @param {number} [now]
 * @returns {string|null}
 */
export function priorUtilityReconnectUrl(priorUtility, remembered, now = Date.now()) {
  if (remembered || !priorUtility || typeof priorUtility.mc_url !== 'string' || !priorUtility.mc_url) return null;
  // No `at` at all is an old-format handoff (written before F430) or a hand-edited one — either way its
  // age cannot be proven, so it is treated the same as one that is too old, not one with no expiry.
  if (typeof priorUtility.at !== 'number' || now - priorUtility.at > PRIOR_UTILITY_HANDOFF_MAX_AGE_MS) return null;
  return priorUtility.mc_url;
}

/** F428 (2026-09-26): `hud.sync.bound` used to mirror `transport.state === 'bound'` on every poll
 *  (`app.js`, 1 s), so a brief reconnect (JOINED -> NOT JOINED -> JOINED, one or two missed polls) flipped
 *  it twice, and `hud.js`'s render signature carries `sync.bound` as structure, so each flip rebuilt the
 *  whole idle screen. A candidate value must hold for `BOUND_DEBOUNCE_POLLS` consecutive polls before it
 *  is let through; the very first poll (no `run` yet) commits immediately, so the app does not open on a
 *  fake "not joined" screen while it waits out the debounce. */
export const BOUND_DEBOUNCE_POLLS = 3;

/** @param {{value:boolean, streak:number, committed:boolean}|null} run the previous call's return, or null on the first poll
 *  @param {boolean} raw this poll's un-debounced reading
 *  @returns {{value:boolean, streak:number, committed:boolean}} `committed` is what the caller should show */
export function debounceBound(run, raw) {
  const prev = run || { value: null, streak: 0, committed: null };
  const streak = prev.value === raw ? prev.streak + 1 : 1;
  const committed = prev.committed === null || streak >= BOUND_DEBOUNCE_POLLS ? raw : prev.committed;
  return { value: raw, streak, committed };
}

/** F346 (a): at most this many MC hosts keep a pending enrol nonce; a new host evicts the oldest. */
const ENROLL_NONCE_HOSTS_MAX = 8;

/** A60: does this install hold a trust key for its own node_id? The app asks before it chooses a verify
 *  dial over a JOIN row, with no Transport built. Mirrors `Transport#trustKeys`.
 * @param {TransportStorage} [storage] @param {string} [keyPrefix] @returns {boolean} */
export function holdsTrustKey(storage = defaultStorage(), keyPrefix = 'brx') {
  try {
    const nodeId = storage.getItem(`${keyPrefix}.node_id`);
    const v = JSON.parse(storage.getItem(`${keyPrefix}.mc_trust`) || 'null');
    return !!nodeId && !!v && v.node_id === nodeId && Array.isArray(v.keys) && v.keys.some(validTrustKey);
  } catch (_) { return false; }
}

/** Review pass 2: an UNTRUSTED dial (a JOIN-row address, so we withheld our node_key) can be refused
 *  `4003 in_use` for one reason that is not an attack and not a mistake: OUR OWN previous socket at that
 *  MC has not gone stale yet. A8.2 is explicit that a stale holder is displaced WITHOUT a key, so the fix
 *  is to wait out the stale window and try once more. Derived from the contract constant so the two
 *  cannot drift apart. Only ever spent once per connect(), and only while untrusted. */
export const RECLAIM_RETRY_MS = E.STALE_AFTER_MS + 1500;
/** A60: trust keys kept per node_id, one per MC install this phone joined (a laptop swap keeps both). */
export const TRUST_KEYS_MAX = 4;

/** F595: the reconnect backoff's cap from the end until the result arrives (the ordinary cap is 10 s). */
export const URGENT_RECONNECT_CAP_MS = 2000;

export class Transport {
  /**
   * @param {TransportOptions} [o] options
   */
  constructor({ storage = defaultStorage(), wsFactory = url => new WebSocket(url), node = {}, gun = null, priorUtility = null,
                heartbeatMs = E.STATUS_HEARTBEAT_MS, now = () => Date.now(), timers = globalThis,
                random = Math.random, backoff = { baseMs: 500, capMs: 10000, jitter: 0.2 }, helloTimeoutMs = 5000,
                welcomeTimeoutMs = 10000, keyPrefix = 'brx', backhaulGiveupMs = BACKHAUL_GIVEUP_MS,
                lanGiveupMs = LAN_GIVEUP_MS, reclaimRetryMs = RECLAIM_RETRY_MS,
                randomBytes = undefined, log = null } = {}) {
    this._warn = typeof log === 'function' ? log : null;   // OP6: the app's own log (app.js), so a failing store is visible
    this.storage = storage; this.wsFactory = wsFactory; this.now = now; this.timers = timers; this.random = random;
    this.backoff = backoff; this.helloTimeoutMs = helloTimeoutMs; this.heartbeatMs = heartbeatMs; this.welcomeTimeoutMs = welcomeTimeoutMs;
    this.backhaulGiveupMs = backhaulGiveupMs; this.lanGiveupMs = lanGiveupMs; this.reclaimRetryMs = reclaimRetryMs;
    this.syncIntervalMs = Math.min(5000, Math.floor(E.SYNC_FRESH_MS / 2));   // keep synced() fresh (SYNC_FRESH_MS = 10 s)
    this.urgent = false;        // F595: setUrgent()
    this._rcReclaim = false; this._rcDueAt = 0;   // F595: the pending redial's kind and due time (_armReconnect)
    this._idVolatile = false;   // restore r1 #4: true when the id read failed, so this process's identity is never stored
    this.nodeId = node.node_id || this._persistedNodeId(`${keyPrefix}.node_id`);
    this._keyKey = `${keyPrefix}.node_key`;
    this.nodeKey = this._idVolatile ? null : this._persisted(this._keyKey);   // contracts A8: takeover key issued in welcome; the stored one is not the temporary id's
    this._pubKey = `${keyPrefix}.pub`; this._secretKey = `${keyPrefix}.secret`; this._sessionKey = `${keyPrefix}.session_id`;
    this._pubUrlKey = pubUrlKey(keyPrefix);
    this._fieldWifiKey = `${keyPrefix}.field_wifi`;   // A93: the field Wi-Fi MC handed over the LAN, for CONNECT AND SYNC
    this.pub = this._persisted(this._pubKey) || null;               // A28.2: the tunnel URL, session- AND url-scoped
    this.secret = this._persisted(this._secretKey) || null;         // A28.2: the QR's join secret, session- AND url-scoped
    this._persistedSessionId = this._persisted(this._sessionKey) || null;
    this._pubUrl = this._persisted(this._pubUrlKey) || null;        // A28.2: the LAN url this pub/secret pair belongs to
    // A60: the trust keys MC installs have issued to THIS node_id (`welcome.mc_trust.key`), newest first.
    this._trustKeyKey = `${keyPrefix}.mc_trust`;
    // F346 (a): the random nonce every enrolling hello carries until a trust key arrives, so MC can hand the
    // same key again to THIS phone (and nobody else) when the welcome that carried it was lost.
    this._enrollNonceKey = `${keyPrefix}.mc_enroll_nonce`;
    /** @type {((n:number) => Uint8Array)|undefined} */ this.randomBytes = randomBytes;
    /** A60: a `verify` dial (an address the player never named) withholds every secret, sends a fresh
     *  `mc_challenge`, and processes NOTHING until the welcome's `mc_proof` checks out. */
    this.verify = false; /** @type {string|null} */ this._challenge = null;
    this._enrollSent = false;   // A60: did the hello on the live socket ask for a trust key?
    /** @type {'no_proof'|'bad_proof'|'no_key'|'no_random'|null} */ this.verifyFailed = null;
    this.reach = null;                       // A28.3: 'lan' | 'backhaul' | null (not yet welcomed)
    /** @type {'wifi'|'cellular'|'none'|'unknown'|null} */
    this.connectionType = node.connection_type || null;   // F309: the phone's own connection; null = never told (web, tests)
    // Phone sync track: when a status with nothing pending last reached the socket. MC marks the phone RECEIVED on such a
    // status after the whistle (state.py `_sync_stage`), so the HUD's RECEIVED reads this, never the ring alone.
    this.drainedAt = 0;
    /** @type {'wifi'|'cellular'|'none'|'unknown'|null} */
    this._boundConnType = null;             // F309: the connection when THIS socket bound (the one it rides)
    this.nodeType = node.node_type || 'phone';
    // A29: the REAL build, baked by scripts/build.mjs — "<package version>+<sha>[-dirty]". A caller may
    // still name itself (utility.js does); nothing may fall back to a hand-written literal.
    this.appVer = node.app_ver || APP_VER;
    this.platform = node.platform || null;   // null = ask Capacitor per frame (the bridge appears late)
    this.gun = gun; this.playerId = null; this.playerNum = 0; this.matchId = null; this.sessionId = null;
    this.priorUtility = priorUtility && priorUtility.node_id && priorUtility.node_key ? priorUtility : null;
    this.priorUtilityConsumed = false;
    this._priorUtilityOffered = false;
    /** @type {TransportBody} */ this.context = {}; // last welcome.node / assign / config / start
    this.ring = new Ring({ storage, key: `${keyPrefix}.outbox`, now, log: l => console.warn('[outbox]', l) });
    this.clock = new Clock({ storage, key: `${keyPrefix}.clock`, now });
    // Review pass 1 (security): a url the USER never provided -- one the LAN sweep found by opening a
    // socket to it -- is an UNTRUSTED peer until it proves it is Mission Control by welcoming us. Any
    // host on the subnet can accept a websocket upgrade on the node port, and `hello` otherwise hands it
    // this node's takeover key (A8.2) and the join secret (A28.2). Both are stripped while untrusted.
    this.trusted = true; this._reclaimTried = false; this._firstContact = false;
    this.armedOrLive = false;                // app sets true in ARMED/LIVE → reconnect is unbounded
    /** @type {Record<string, unknown>} */ this.preflight = {}; // app merges via setPreflight()
    /** @type {(() => StatusBody)|null} */ this.statusProvider = null; // app: () => status body (hp, armor, ammo, alive, shots, arm_state, ...)
    /** @type {TransportState} */ this.state = 'offline';
    /** @type {string|null} */ this.url = null;
    this.closed = false; this.attempt = 0; this.reconnects = 0; this.rejected = null;
    /** @type {string|null} */ this.serverName = null; /** @type {number|null} */ this.mcStartedAt = null;   // F659: from the welcome
    this.stats = { sent: 0, received: 0, malformed: 0, batches: 0 };
    /** @type {TransportSocket|null} */ this._ws = null;
    /** @type {unknown} */ this._hbTimer = null; /** @type {unknown} */ this._rcTimer = null;
    /** @type {unknown} */ this._helloTimer = null; /** @type {unknown} */ this._syncTimer = null; this._burstExtra = 0;   // F477: replacement time_req sent for this reconnect burst
    /** @type {unknown} */ this._connectTimer = null;
    this._viaCurrent = null;                 // which url `this._ws` (the live/primary socket) dialled
    /** @type {Array<(message:TransportBody) => void>} */ this._onMessage = [];
    /** @type {Array<(state:TransportState) => void>} */ this._onState = [];
    /** @type {Array<(node:TransportBody|null, welcome:TransportBody) => void>} */ this._onHydrate = [];
    /** @type {WelcomePromise|null} */ this._firstWelcome = null;
    /** @type {number|null} */ this._welcomeDeadlineAt = null;
  }

  // ---------- public API (net.md §6) ----------
  /** @param {ConnectOptions} [options] @returns {Promise<TransportBody>} */
  connect({ url, mdns, qr, pub, secret, trusted = true, verify = false, firstContact = false } = {}) {
    // F153b (field 2026-09-12): a new connect() SUPERSEDES whatever dial is already in flight. A QR
    // rescan after the tunnel restarted, a typed address, RECONNECT MC -- each hands us a new triple,
    // and the socket already connecting was aimed at the old one. Left alone it holds the slot until the
    // OS connect timeout (~2 min on Android), so the phone ignores the address the player just scanned.
    // Kill it (handlers detached first, so its onclose cannot schedule a reconnect behind us), settle the
    // old connect() promise, and dial the new target from the top of the ladder below.
    this._abortInFlight('superseded by a new connect()', 'reconnect');
    this.attempt = 0;
    this.verify = verify === true; this._challenge = null; this.verifyFailed = null;
    // F346 (d) r1: a first-contact session never hands on the utility proof, even once it has welcomed us
    this._firstContact = firstContact === true;
    this.trusted = trusted !== false && !this.verify;   // stays false until this peer welcomes us (see `trusted` above)
    this._reclaimTried = false;
    const nextUrl = url || qr || this.url;
    if (this.verify) {
      // A60: nothing held for the MC we trust (pub, secret, the url they belong to) is touched until this
      // host proves it IS that MC. A failed proof must leave the phone exactly as it was.
      if (!this.hasTrustKey()) { this.verifyFailed = 'no_key'; return Promise.reject(Object.assign(new Error('connect: no trust key to verify with'), { code: 'mc_unproven' })); }
      if (!nextUrl) return Promise.reject(new Error('connect: no url'));
      this.url = nextUrl; this.closed = false; this.rejected = null;
      return new Promise((resolve, reject) => {
        this._firstWelcome = { resolve, reject };
        this._armConnectTimeout(this.welcomeTimeoutMs);
        this._open();
      });
    }
    // A28.2 security: pub/secret are only ever valid for the MC that issued them. A different LAN
    // target (a phone told to join a different MC) means the tunnel/secret held for the OLD one must
    // not be dialled or offered — drop both before adopting whatever THIS call gives us.
    if (nextUrl && this._pubUrl && normUrl(nextUrl) !== normUrl(this._pubUrl)) { this._setPub(null); this._setSecret(null); }
    this.url = nextUrl;
    if (pub !== undefined) this._setPub(pub);
    if (secret !== undefined) this._setSecret(secret);
    if (this.url) { this._pubUrl = this.url; this._store(this._pubUrlKey, this.url); }
    if (!this.url) return Promise.reject(new Error('connect: no url (mdns is not implemented on the phone yet — scan the QR or type the address)'));
    this.closed = false; this.rejected = null;
    return new Promise((resolve, reject) => {
      this._firstWelcome = { resolve, reject };
      // Armed BEFORE the dial: `_open()` can reach a close handler synchronously, and a handler that
      // re-arms this timeout (the reclaim retry below) would otherwise have its timer overwritten here.
      this._armConnectTimeout(this._connectDeadlineMs());
      this._open();
    });
  }
  /** F595 review: with a pub held, a cold start off the Wi-Fi spends the whole LAN giveup before it dials
   *  pub, so the plain welcome window (10 s) would reject a connect() the loop binds a moment later.
   *  Give that ladder its full length: a LAN socket can open just inside the LAN giveup and then wait the
   *  hello timeout for a welcome, and only then does pub get its giveup; plus 2 s of slack. A verify dial
   *  never dials pub, so it keeps the plain window. @returns {number} */
  _connectDeadlineMs() {
    if (!this.pub || this.verify) return this.welcomeTimeoutMs;
    return Math.max(this.welcomeTimeoutMs, this.lanGiveupMs + this.helloTimeoutMs + this.backhaulGiveupMs + 2000);
  }
  /** Arm (or re-arm, from `ms` NOW) the deadline that rejects the pending connect() when no welcome ever
   *  arrives. The reconnect loop keeps running either way — this only settles the promise the caller is
   *  holding. No pending promise, no timer. */
  /** @param {number} ms */
  _armConnectTimeout(ms) {
    if (this._connectTimer) { this.timers.clearTimeout(this._connectTimer); this._connectTimer = null; }
    if (!this._firstWelcome) return;
    this._welcomeDeadlineAt = this.now() + ms;
    this._connectTimer = this.timers.setTimeout(() => {
      this._connectTimer = null;
      if (this._firstWelcome) { const p = this._firstWelcome; this._firstWelcome = null; p.reject(new Error('connect: no welcome within ' + ms + ' ms')); }
    }, ms);
  }
  /** F346 (c): true while the pending connect() is inside the deadline actually armed for it: the
   *  welcome window, or the 4003 reclaim wait plus a full welcome window. The app's user-dial guard reads
   *  this instead of assuming `welcomeTimeoutMs`. */
  /** @returns {boolean} */
  welcomeWindowOpen() {
    return !!this._firstWelcome && this._welcomeDeadlineAt != null && this.now() < this._welcomeDeadlineAt;
  }
  /** @param {{player_id?:string|null, gun?:TransportGun|null}} [options] */
  bind({ player_id, gun } = {}) {
    if (gun && gun.name) this.gun = gun;      // gun linked AFTER connect (MC-first join order) — without this the bind never carried the gun (rig find, 2026-08-26)
    if (!this.gun) return;
    if (player_id) this.playerId = player_id;
    this._sendKind('bind', { node_id: this.nodeId, player_id: this.playerId, gun_name: this.gun.name, gun_tail: this.gun.tail });
  }
  /** Persist + (if bound) send a node-observed fact. NEVER blocks, NEVER throws when offline. */
  /** @param {TransportFact} fact @returns {number} */
  send(fact) {
    try {
      this.drainedAt = 0;   // phone sync track: a new fact reopens the receipt, as a late batch reopens MC's row (Codex review)
      const ev = { ...fact };
      if (ev.t == null) ev.t = this.syncedNow();
      if (!('match_id' in ev)) ev.match_id = this.matchId;
      if (ev.node_id == null) ev.node_id = this.nodeId;
      if (ev.player_id == null) ev.player_id = this.playerId;
      // M4 landed-late r3: while a renumbered queue is unsaved, a live fact queues behind it, and the flush retries the save and
      // sends all in order; sent alone, its ack would let ring.prune delete the held facts unsent. Read before the push: the
      // push's own save may store the renumber and end the hold, and the held facts must still go out first.
      const held = this.ring.holding;
      const seq = this.ring.push(ev);
      if (this.state === 'bound') { if (held) this._flush(); else this._sendRaw(E.makeEnvelope('event', ev, { seq, t: this.syncedNow() })); }
      return seq;
    } catch (e) { this._log('send failed', e); return -1; }
  }
  /** Live-only heartbeat: sent iff bound, else dropped (no seq, no queue). */
  /** @param {StatusBody} [body] @returns {boolean} */
  status(body = {}) {
    body.pending = this.ring.pending().length;   // lets MC know 'nothing left to flush' (recap finality, 2026-08-26)
    if (this.state !== 'bound') return false;
    if (this.ring.holding) this._flush();   // M4 landed-late r4: a store that recovered with nothing new to send still flushes the held queue
    // app_ver/platform ride EVERY heartbeat, not just the hello (A29): a phone that was updated and
    // relaunched mid-session keeps the same node_id, and MC's muster rollup must see the new build.
    /** @type {StatusBody} */ const full = { node_id: this.nodeId, player_id: this.playerId, match_id: this.matchId, synced: this.synced(),
                   app_ver: this.appVer, platform: this.platformName(), ...(deviceModel() ? { device: deviceModel() } : {}),   // F564
                   arm_state: 'connected', ...body, reach: this.reach,   // A28.3: the live socket's path, always ours to say
                   ...(this._claimedTransport() ? { transport: this._claimedTransport() } : {}),   // F309: restated every beat
                   has_pub: !!this.pub,   // F595: holds a tunnel fallback; always sent, so absent means an older app
                   preflight: { ...this.preflight, ...(body.preflight || {}) } };
    const dropped = this.ring.takeDropped(); if (dropped) full.dropped = (full.dropped || 0) + dropped;
    // O6: `dropped` is the per-beat delta (MC overwrote it with the latest one, so a lost beat lost the count). `outbox_lost` names the
    // match it counts and says how many of ITS facts the outbox dropped (a bounded per-match map in storage), so MC shows a loss
    // only against the match it belongs to and never needs a baseline. Sent whenever the phone knows its match.
    if (this.matchId) full.outbox_lost = { match_id: this.matchId, n: this.ring.lostFor(this.matchId) };
    const sent = this._sendKind('status', full);
    if (sent && full.pending === 0) this.drainedAt = this.now();
    return sent;
  }
  /** F309: the phone's own connection (Capacitor Network `connectionType`). MC counts a phone as covered
   *  only when it reports `cellular` AND reached MC through the tunnel, or is on the LAN with `has_pub` (F595); anything unrecognised is 'unknown'.
   *  @param {unknown} t */
  setConnectionType(t) {
    this.connectionType = t === 'wifi' || t === 'cellular' || t === 'none' ? t : 'unknown';
    // First word after a bind with no value: nothing has changed since the socket opened, so it names it.
    if (this.state === 'bound' && this._boundConnType === null) this._boundConnType = this.connectionType;
  }
  /** F309: what this node may claim. The plugin reports the phone's CURRENT default network, but a bound
   *  socket keeps riding the network it opened on (Android's "switch to mobile data" moves the default and
   *  leaves the socket on the field Wi-Fi). So it claims `cellular` only while the bind-time value AND the
   *  current one both say so; otherwise it returns the CURRENT value -- except when the current value is
   *  itself `cellular` but the bind-time one is not, where it falls back to the bind-time value (or
   *  `'unknown'` if there is none).
   *  @returns {'wifi'|'cellular'|'none'|'unknown'|null} */
  _claimedTransport() {
    const now = this.connectionType, bound = this._boundConnType;
    if (!now) return null;
    if (now === 'cellular') return bound === 'cellular' ? 'cellular' : (bound || 'unknown');
    return now;
  }
  /** Non-fact uplink: ready | ack_config | log_offer | log_data | loadout_request | loadout_browse. Sent iff bound. */
  /** @param {string} kind @param {TransportBody} [body] @returns {boolean} */
  report(kind, body = {}) {
    if (this.state !== 'bound') return false;
    return this._sendKind(kind, { node_id: this.nodeId, ...body });
  }
  /** `android` | `ios` | `web` (A29). */
  platformName() { return this.platform || platformName(); }
  /** Bytes still queued in the socket — the log uploader's backpressure gate (A25: one chunk in flight). */
  bufferedAmount() { const ws = this._ws; try { return ws && Number.isFinite(ws.bufferedAmount) ? ws.bufferedAmount : 0; } catch (_) { return 0; } }
  syncedNow() { return this.clock.syncedNow(this.now()); }
  synced() { return this.clock.synced(this.now()); }
  /** @param {(message:TransportBody) => void} cb @returns {() => void} */
  onMessage(cb) { this._onMessage.push(cb); return () => { this._onMessage = this._onMessage.filter(f => f !== cb); }; }
  /** @param {(state:TransportState) => void} cb @returns {() => void} */
  onState(cb) { this._onState.push(cb); return () => { this._onState = this._onState.filter(f => f !== cb); }; }
  /** Fires on every welcome (first connect AND reconnects) with welcome.node — the re-hydration hook. */
  /** @param {(node:TransportBody|null, welcome:TransportBody) => void} cb @returns {() => void} */
  onHydrate(cb) { this._onHydrate.push(cb); return () => { this._onHydrate = this._onHydrate.filter(f => f !== cb); }; }
  /** @param {Record<string, unknown>} p */
  setPreflight(p) { Object.assign(this.preflight, p || {}); }
  /** @param {(() => StatusBody)|null} fn */
  setStatusProvider(fn) { this.statusProvider = fn; }
  close() {
    this.closed = true;
    this._abortInFlight('transport closed', 'closed');
    this._setState('offline');
  }
  /** F153c: "the network just came back" -- the platform told the app connectivity changed (app.js wires
   *  Capacitor's Network plugin to this), or the player asked for it by hand. Whatever we are sitting on
   *  is worthless now: a backoff timer counting down, or a dial hanging on an address that had no route
   *  while the radio was down. Drop it, reset the backoff, and dial from the TOP of the ladder (the
   *  LAN first, F595) this instant. A pending connect() promise is kept -- this IS that dial, restarted.
   *  No-op while there is a live link (open/bound), or once MC refused us / we were closed.
   *  @returns {boolean} whether a dial was actually kicked */
  dialNow() {
    if (this.closed || this.state === 'bound' || this.state === 'open' || this.state === 'rejected') return false;
    if (!this.url && !this.pub) return false;
    // F595 review (Fable): a network change does not change the stale holder on MC, so the 4003 reclaim wait stays.
    // Dialling now would meet that holder again and end refused for good.
    if (this._rcTimer && this._rcReclaim) return false;
    this._abortInFlight();
    this.attempt = 0;
    this._log('dial now (network change / manual)');
    this._open();
    return true;
  }
  /** Alias: app.js's network listener reads better as `kick()`. */
  kick() { return this.dialNow(); }
  /** Test/diagnostic hook: drop the link as if we walked out of range (reconnect loop continues). */
  dropLink() { const ws = this._ws; if (ws) { try { ws.close(4002, 'drop'); } catch (_) { /* ignore */ } } }

  // ---------- internals ----------
  /** Tear down the dial in flight WITHOUT touching the held {url, pub, secret}, the ring or the
   *  clock. Handlers are detached before close so a dying socket's onclose cannot schedule a reconnect
   *  behind the caller's back. `rejectReason` also settles a pending connect() promise (F153b: a new
   *  connect() supersedes the old one) -- pass null when the caller is about to re-dial for that same
   *  promise (dialNow), and the connect() timeout is then left running. */
  /** @param {string|null} [rejectReason] @param {string} [wsReason] */
  _abortInFlight(rejectReason = null, wsReason = 'redial') {
    // `_clearTimers()` CANCELS `_connectTimer`, and putting the handle back afterwards does not un-cancel
    // it -- a kept promise would then never settle either way (review pass 1: dialNow() at 50 ms left a
    // welcomeTimeoutMs=300 connect() still pending at 800 ms). Hide it from the clear, exactly as
    // `_onOngoingClose` does, so the timeout the caller is keeping keeps running.
    let keepConnectTimer = null;
    if (!rejectReason) { keepConnectTimer = this._connectTimer; this._connectTimer = null; }
    this._clearTimers();
    this._connectTimer = keepConnectTimer;
    const ws = this._ws; this._ws = null; this._viaCurrent = null;
    if (ws) { try { ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null; ws.close(1000, wsReason); } catch (_) { /* ignore */ } }
    if (rejectReason && this._firstWelcome) { const p = this._firstWelcome; this._firstWelcome = null; p.reject(new Error('connect: ' + rejectReason)); }
  }
  /** A93: the field Wi-Fi this phone last heard over the LAN, or null. Never logged: it holds the password.
   *  @returns {{ssid: string, password: string}|null} */
  get fieldWifi() {
    try { const v = JSON.parse(this._persisted(this._fieldWifiKey) || 'null'); return validFieldWifi(v) ? { ssid: v.ssid, password: v.password } : null; } catch (_) { return null; }
  }
  /** @param {string} key @returns {string|null} */
  _persisted(key) { try { return this.storage.getItem(key) || null; } catch (_) { return null; } }
  /** @param {string} key @param {string} v */
  _store(key, v) {
    // Restore r1 #4: after a failed id read this process runs on a temporary id, and the node key, trust keys and enrolment
    // nonce MC gives it belong to that id. Stored, they would sit beside the OLD id and the next launch would present them.
    if (this._idVolatile && (key === this._keyKey || key === this._trustKeyKey || key === this._enrollNonceKey)) return;
    try { this.storage.setItem(key, v); this._storeOk(); } catch (e) { this._storeFailed(key, e); }
  }
  /** @param {string} key */
  _remove(key) { try { this.storage.removeItem(key); this._storeOk(); } catch (e) { this._storeFailed(key, e); } }
  /** OP6 (review 2026-10-10): the node key, trust keys, enrolment nonce and session id live here, and a phone whose store
   *  fails cannot reclaim its node after a restart. Say so once per failure streak, as the outbox does (ring.js). */
  _storeOk() { this._storeFailing = false; }
  /** @param {string} key @param {unknown} e @param {string} [op] */
  _storeFailed(key, e, op = 'write') {
    if (!this._storeFailing && this._warn) { try { this._warn(`storage ${op} failed: ${key} (${e instanceof Error ? e.message : e}); a restart may not reclaim this node`); } catch (_) { /* the log must never break a store */ } }
    this._storeFailing = true;
  }
  /** @param {string} key @returns {string} */
  _persistedNodeId(key) {
    let v = null;
    // Review round 2 L1: an unreadable store gets a fresh id for THIS process only. Writing it would replace the id a busy
    // store still holds, and MC could not reclaim the node after the next restart.
    try { v = this.storage.getItem(key); } catch (e) { this._storeFailed(key, e, 'read'); this._idVolatile = true; return `node-${E.uid(10)}`; }
    if (v) return v;
    const id = `node-${E.uid(10)}`;
    this._store(key, id);   // OP6 r1: a first launch that cannot keep its id logs, because a restart then cannot reclaim the node
    return id;
  }
  /** @returns {boolean} whether the held pub actually changed (including null <-> a url) */
  /** @param {string|null|undefined} pub @returns {boolean} */
  _setPub(pub) {
    const next = pub || null; const changed = next !== this.pub; this.pub = next;
    if (this.pub) this._store(this._pubKey, this.pub); else this._remove(this._pubKey);
    return changed;
  }
  /** @param {string|null|undefined} secret */
  _setSecret(secret) { this.secret = secret || null; if (this.secret) this._store(this._secretKey, this.secret); else this._remove(this._secretKey); }
  /** Forget a failed MC target. The LAN target is owned by app.js; this clears the transport's
   * persisted backhaul pair and its URL scope so a stale pub_url cannot resurrect on the next boot. */
  clearJoinTarget() {
    this._setPub(null); this._setSecret(null);
    this._pubUrl = null; this._remove(this._pubUrlKey);
  }
  /** A60: the trust keys held for this node_id, newest first (at most TRUST_KEYS_MAX: one per MC install
   *  this phone has joined). A store written for another node_id counts as empty.
   *  @returns {string[]} */
  trustKeys() { return this._trustStore().keys; }
  /** `proven_at[key]` = when that key last proved an MC (ms). @returns {{keys:string[], provenAt:Record<string, number>}} */
  _trustStore() {
    try {
      const v = JSON.parse(this._persisted(this._trustKeyKey) || 'null');
      if (!v || v.node_id !== this.nodeId || !Array.isArray(v.keys)) return { keys: [], provenAt: {} };
      const keys = v.keys.filter(validTrustKey).slice(0, TRUST_KEYS_MAX);
      /** @type {Record<string, number>} */ const provenAt = {};
      const raw = v.proven_at && typeof v.proven_at === 'object' ? v.proven_at : {};
      for (const k of keys) if (Number.isFinite(raw[k])) provenAt[k] = Number(raw[k]);
      return { keys, provenAt };
    } catch (_) { return { keys: [], provenAt: {} }; }
  }
  /** @param {string[]} keys @param {Record<string, number>} provenAt */
  _saveTrust(keys, provenAt) { this._store(this._trustKeyKey, JSON.stringify({ node_id: this.nodeId, keys, proven_at: provenAt })); }
  hasTrustKey() { return this.trustKeys().length > 0; }
  /** A new key goes first and is always kept. Over TRUST_KEYS_MAX one older key goes: an unproven one
   *  first (the oldest), else the one that proved an MC least recently.
   *  @param {unknown} key */
  _storeTrustKey(key) {
    if (!validTrustKey(key)) return;
    const k = /** @type {string} */ (key);
    const { keys, provenAt } = this._trustStore();
    if (keys.includes(k)) return;
    const next = [k, ...keys];
    while (next.length > TRUST_KEYS_MAX) {
      const older = next.slice(1);
      const unproven = older.filter(x => !(x in provenAt));
      const victim = unproven.length ? unproven[unproven.length - 1]
        : older.reduce((a, b) => (provenAt[b] < provenAt[a] ? b : a));
      next.splice(next.indexOf(victim), 1);
      delete provenAt[victim];
    }
    this._saveTrust(next, provenAt);
  }
  /** F346 (a): the host this Transport dials (its LAN url's host:port), which keys the enrol nonce.
   *  @returns {string} */
  _enrollHost() { return String(((this.url || '').match(/\/\/([^/?#]+)/) || [])[1] || '').toLowerCase(); }
  /** @returns {{node_id:string, hosts:Record<string, string>}} */
  _enrollNonces() {
    try {
      const v = JSON.parse(this._persisted(this._enrollNonceKey) || 'null');
      if (v && v.node_id === this.nodeId && v.hosts && typeof v.hosts === 'object') return { node_id: this.nodeId, hosts: { ...v.hosts } };
    } catch (_) { /* start clean */ }
    return { node_id: this.nodeId, hosts: {} };
  }
  /** F346 (a): this node's enrol nonce FOR THIS MC HOST, minted once per host and kept until that host's
   *  trust key arrives. Per host, so a hostile host the player names never receives the nonce another
   *  MC holds, and cannot use it to collect that MC's key. Null when there is no randomness or no host
   *  (the hello then asks the A60 way, and a lost welcome costs one tap).
   *  @returns {string|null} */
  _enrollNonce() {
    const host = this._enrollHost();
    if (!host) return null;
    const v = this._enrollNonces();
    const have = v.hosts[host];
    if (typeof have === 'string' && have) return have;
    let nonce;
    try { nonce = newChallenge(this.randomBytes); } catch (_) { return null; }
    const hosts = Object.keys(v.hosts);
    if (hosts.length >= ENROLL_NONCE_HOSTS_MAX) delete v.hosts[hosts[0]];   // oldest host first
    v.hosts[host] = nonce;
    this._store(this._enrollNonceKey, JSON.stringify(v));
    return nonce;
  }
  _clearEnrollNonce() {
    const v = this._enrollNonces();
    delete v.hosts[this._enrollHost()];
    this._store(this._enrollNonceKey, JSON.stringify(v));
  }
  /** @param {string} key */
  _markProven(key) {
    const { keys, provenAt } = this._trustStore();
    if (keys.includes(key)) this._saveTrust(keys, { ...provenAt, [key]: this.now() });
  }
  /** A60: the welcome on a verify dial did not prove this is the MC we trust. Close at once, process
   *  nothing, store nothing, and settle connect() with `code: 'mc_unproven'` so the app can say why.
   *  @param {'no_proof'|'bad_proof'|'no_key'|'no_random'} why */
  _failVerify(why) {
    this.verifyFailed = why; this.closed = true;
    const p = this._firstWelcome; this._firstWelcome = null;
    this._abortInFlight(null, 'unproven');
    if (this._connectTimer) { this.timers.clearTimeout(this._connectTimer); this._connectTimer = null; }
    this._setState('offline');
    if (p) p.reject(Object.assign(new Error(`connect: mission control not proven (${why})`), { code: 'mc_unproven' }));
  }
  /** A60: the proof checked out. From here this is a trusted dial, and the url-scope rule every other
   *  connect() applies at the dial (A28.2) applies now: a pub/secret held for another address goes. */
  _onVerified() {
    this.verify = false; this._challenge = null; this.trusted = true;
    if (this.url && this._pubUrl && normUrl(this.url) !== normUrl(this._pubUrl)) { this._setPub(null); this._setSecret(null); }
    if (this.url) { this._pubUrl = this.url; this._store(this._pubUrlKey, this.url); }
  }
  /** A28.3: MC handed us a (possibly changed, possibly null) pub. `null` = the tunnel went down. A
   *  held pub is only ever a fallback for the next LAN failure (F595), so learning one changes nothing
   *  on a live LAN link; only losing the pub we are riding does. */
  /** @param {string|null|undefined} pub */
  _adoptPub(pub) {
    this._setPub(pub);
    if (!this.pub && this.reach === 'backhaul') {
      // the tunnel we're riding just went away — fall back to the LAN via the normal reconnect loop
      this._log('backhaul tunnel down — falling back to LAN');
      this.dropLink();
    }
  }
  /** @param {string|undefined} secret */
  _adoptSecret(secret) { if (secret !== undefined) this._setSecret(secret); }
  /** @param {...unknown} a */
  _log(...a) {
    const runtime = /** @type {typeof globalThis & {__BRX_TRANSPORT_DEBUG?: unknown}} */ (globalThis);
    if (runtime.__BRX_TRANSPORT_DEBUG) console.log('[transport]', ...a);
  }
  /** @param {TransportState} s */
  _setState(s) { if (this.state === s) return; this.state = s; for (const cb of this._onState) { try { cb(s); } catch (e) { this._log('onState cb', e); } } }
  _clearTimers() {
    /** @type {Array<'_hbTimer'|'_rcTimer'|'_helloTimer'|'_syncTimer'|'_connectTimer'>} */
    const keys = ['_hbTimer', '_rcTimer', '_helloTimer', '_syncTimer', '_connectTimer'];
    for (const k of keys) { if (this[k]) { this.timers.clearTimeout(this[k]); this[k] = null; } }
  }
  /** @param {DialVia} via @returns {TransportBody} */
  _helloBody(via) {
    return {
      node_id: this.nodeId, node_type: this.nodeType, app_ver: this.appVer, platform: this.platformName(), via,   // A29 + A28.3
      ...(deviceModel() ? { device: deviceModel() } : {}),   // F564: the make and model, once Device.getInfo has answered
      // A60: a verify dial asks MC to prove itself; every other phone dial asks for its trust key (MC
      // issues one per node_id, once).
      ...(this.verify && this._challenge ? { mc_challenge: this._challenge } : {}),
      ...(!this.verify && this.nodeType === 'phone' ? { mc_enroll: true, ...((n => n ? { mc_enroll_nonce: n } : {})(this._enrollNonce())) } : {}),
      ...(this.secret && this.trusted ? { secret: this.secret } : {}),
      gun: this.gun ? { name: this.gun.name, tail: this.gun.tail, ...(this.gun.fw ? { fw: this.gun.fw } : {}) } : undefined,
      seq_next: this.ring.seqNext, ...(this.nodeKey && this.trusted ? { node_key: this.nodeKey } : {}),
      pending: this.ring.size,   // F595: the unsent count, so MC's sync board shows SENDING before the batch lands
      ...((pu => pu ? { prior_utility: pu } : {})(this._priorUtilityHello())),
    };
  }
  /** F184 + F346 (d) r1: the utility proof, only on a trusted hello to the MC url it came from, and never in
   *  a first-contact session. Only `{node_id, node_key}` goes on the wire. @returns {PriorUtility|undefined} */
  _priorUtilityHello() {
    const pu = this.priorUtility;
    if (!pu || !this.trusted || this._firstContact || !pu.mc_url || normUrl(pu.mc_url) !== normUrl(this.url)) return undefined;
    return { node_id: pu.node_id, node_key: pu.node_key };
  }
  _open() {
    if (this.closed) return;
    this._setState('connecting');
    this._dialVia('lan', this.url);   // A28.3 (F595): every pass starts on the LAN
  }
  /** A28.3 (F595): a LAN attempt failed before welcome. Fall straight to the held pub, with no backoff
   *  consumed; with no pub (or on a verify dial, A60: it goes to the address it was given, never to the
   *  tunnel of the MC we trust) the pass ends on the normal reconnect loop. */
  _lanFailed() {
    if (this.pub && !this.verify) { this._dialVia('backhaul', this.pub); return; }
    this._setState('offline'); this._scheduleReconnect();
  }
  /** Dial one URL as the primary/live socket. `via` is 'lan' or 'backhaul'. A28.3 policy (F595): a
   *  'lan' attempt that fails before welcoming (giveup timeout, factory throw, any close other than an
   *  outright refusal) falls straight to pub via `_lanFailed`; a 'backhaul' attempt that fails before
   *  welcoming ends the pass, and a post-welcome drop of either goes through the normal reconnect loop,
   *  whose next pass is LAN first. */
  /** @param {DialVia} via @param {string|null} url */
  _dialVia(via, url) {
    if (!url) { this._log('dial skipped: no url'); this._setState('offline'); this._scheduleReconnect(); return; }
    let ws;
    try { ws = this.wsFactory(url); } catch (e) {
      this._log('ws factory', e);
      if (via === 'lan') { this._lanFailed(); return; }
      this._setState('offline'); this._scheduleReconnect(); return;
    }
    this._ws = ws; this._viaCurrent = via;
    // Arm the giveup the INSTANT we start dialling, not just after onopen: a dial that accepts the TCP
    // connection but never completes the websocket upgrade, or blackholes entirely (a dead tunnel
    // hostname still in DNS, cellular dropping packets to the edge, a LAN address with no route from
    // this phone), fires neither onopen NOR onclose -- an onopen-armed timer would never even get armed,
    // and the phone would sit offline for the OS connect timeout (~2 min on Android) with a working path
    // one hop away. On expiry with the socket never opened we don't wait on `dropLink()` (which depends
    // on an onclose that, for exactly this kind of dial, may never come) -- close it ourselves.
    // F153a: BOTH legs get this. lan -> fall straight to pub when one is held (no backoff consumed);
    // backhaul -> end the pass and let the reconnect loop start the next one, LAN first (F595). So the
    // ladder really is lan -> pub, then lan again, bounded by LAN_GIVEUP_MS, not by Android.
    this._helloTimer = this.timers.setTimeout(() => {
      if (this._ws !== ws || this.state !== 'connecting') return;
      this._helloTimer = null; this._ws = null;
      try { ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null; ws.close(); } catch (_) { /* ignore */ }
      if (via === 'lan') { this._log(this.pub && !this.verify ? 'lan giveup: falling back to pub' : 'lan giveup'); this._lanFailed(); return; }
      this._log('backhaul giveup: the next pass dials the LAN');
      this._setState('offline'); this._scheduleReconnect();
    }, via === 'backhaul' ? this.backhaulGiveupMs : this.lanGiveupMs);
    ws.onopen = () => {
      if (ws !== this._ws) return;
      if (this.verify) {   // A60: a fresh challenge per socket, so a recorded proof can never be replayed
        try { this._challenge = newChallenge(this.randomBytes); } catch (_) { this._failVerify('no_random'); return; }
      }
      const hello = this._helloBody(via);
      this._priorUtilityOffered = !!hello.prior_utility;
      this._enrollSent = hello.mc_enroll === true;
      this._sendRaw(E.makeEnvelope('hello', hello), ws);
      // 'backhaul': the giveup timer armed above already covers "no welcome in time" -- nothing to re-arm.
      // 'lan': the socket is open, so the pre-open giveup has done its job -- clear it (leaving it armed
      // would close a perfectly good socket mid-hydration) and swap in the shorter welcome timeout.
      if (via === 'lan') {
        if (this._helloTimer) { this.timers.clearTimeout(this._helloTimer); this._helloTimer = null; }
        this._helloTimer = this.timers.setTimeout(() => { if (this._ws === ws && this.state === 'connecting') { this._log('welcome timeout'); this.dropLink(); } }, this.helloTimeoutMs);
      }
    };
    ws.onmessage = evt => { if (ws === this._ws) this._onFrame(typeof evt.data === 'string' ? evt.data : String(evt.data)); };
    ws.onerror = () => { /* onclose follows, or (a true blackhole) the giveup above fires */ };
    ws.onclose = evt => {
      if (ws !== this._ws) return; this._ws = null;
      if (this._helloTimer) { this.timers.clearTimeout(this._helloTimer); this._helloTimer = null; }
      const code = evt && evt.code;
      if (code === 4001 || code === 4003) { this._onOngoingClose(evt); return; }
      if (via === 'lan' && this.state === 'connecting') {
        // never welcomed over the LAN (no route, an error, a close that isn't a 4001/4003 refusal) -> pub, now
        this._lanFailed(); return;
      }
      this._onOngoingClose(evt);
    };
  }
  /** The server REFUSED us (version mismatch / node or gun already in use — contracts A8), or an
   *  ordinary drop of an already-welcomed link. Shared by every socket this Transport ever owns. */
  /** @param {CloseEventLike} evt */
  _onOngoingClose(evt) {
    const code = evt && evt.code;
    // A 4003 on an UNTRUSTED dial is very often us: the hello was keyless by design, and MC still holds
    // a live record for this node_id from the socket we just lost. That holder goes stale in
    // STALE_AFTER_MS and is then displaced with no key at all (A8.2) — so one patient retry turns a
    // dead end ("MC REFUSED: gun or node in use", with no way forward but clearing app data) into a
    // join that lands ~10 s later. A trusted dial keeps the old behaviour: refusal is authoritative.
    if (code === 4003 && !this.trusted && !this._reclaimTried && !this.closed) {
      this._reclaimTried = true;
      this._log(`4003 while untrusted — waiting out the stale window (${this.reclaimRetryMs} ms), then one more try`);
      this._clearTimers();
      // ...and the pending connect() must not reject part-way through a wait WE scheduled: the stale
      // window (9.5 s) sits just under the default welcome timeout (10 s), so the HUD used to log "no
      // welcome within 10000 ms" over a join that then landed a second later. Give it the wait plus a
      // full welcome window, measured from now.
      this._armConnectTimeout(this.reclaimRetryMs + this.welcomeTimeoutMs);
      this._setState('offline');
      if (!this._rcTimer) this._armReconnect(this.reclaimRetryMs, true);   // F595 review: setUrgent never shortens this wait
      return;
    }
    if (code === 4001 || code === 4003) {
      this.rejected = { code, reason: (evt && evt.reason) || (code === 4003 ? 'gun or node in use' : 'protocol version') };
      this.closed = true; this._clearTimers();
      if (this._firstWelcome) { const p = this._firstWelcome; this._firstWelcome = null; p.reject(new Error(`MC refused: ${this.rejected.reason} (${code})`)); }
      this._log('refused by MC', this.rejected); this._setState('rejected'); return;
    }
    const ct = this._connectTimer; this._connectTimer = null; this._clearTimers(); this._connectTimer = ct; this._setState('offline'); this._scheduleReconnect();
  }
  /** F595: one status beat now, from the provider's current body (a fresh body, never a replay), when bound. */
  _beatNow() {
    if (!this.statusProvider || this.state !== 'bound') return;
    /** @type {StatusBody} */ let b = {};
    try { b = this.statusProvider() || {}; } catch (e) { this._log('statusProvider', e); }
    this.status(b);
  }
  /** F595: true from the end until the result arrives (app.js). MC holds every phone's result until this phone reports
   *  pending 0 after the whistle, so the phone beats as soon as its ring is empty and redials on a short cap.
   *  @param {boolean} on */
  setUrgent(on) {
    on = !!on;
    if (on === this.urgent) return;
    this.urgent = on;
    if (!on) return;
    if (this.state === 'bound') { if (this.ring.size === 0) this._beatNow(); return; }
    // Review (Opus, Fable): only an ordinary backoff due later than the urgent delay is brought forward. The 4003 reclaim
    // wait is left alone (its early retry would meet the same stale holder and end in a permanent refusal), and the
    // attempt counters do not move: this is the same attempt, sooner.
    const d = URGENT_RECONNECT_CAP_MS * (1 - this.backoff.jitter + 2 * this.backoff.jitter * this.random());
    if (this._rcTimer && !this._rcReclaim && this._rcDueAt - this.now() > d) {   // only ever sooner, jitter included
      this.timers.clearTimeout(this._rcTimer); this._rcTimer = null;
      this._armReconnect(d);
    }
  }
  /** One pending redial: `reclaim` marks the 4003 stale-holder wait, which setUrgent must not shorten.
   *  @param {number} delay @param {boolean} [reclaim] */
  _armReconnect(delay, reclaim = false) {
    this._rcReclaim = reclaim; this._rcDueAt = this.now() + delay;
    this._rcTimer = this.timers.setTimeout(() => { this._rcTimer = null; this._open(); }, delay);
  }
  _scheduleReconnect() {
    if (this.closed || this._rcTimer) return;
    this.attempt++; this.reconnects++;
    const { baseMs, jitter } = this.backoff;
    const capMs = this.urgent ? Math.min(this.backoff.capMs, URGENT_RECONNECT_CAP_MS) : this.backoff.capMs;
    const raw = Math.min(capMs, baseMs * 2 ** Math.min(this.attempt - 1, 16));
    this._armReconnect(raw * (1 - jitter + 2 * jitter * this.random()));
  }
  /** @param {TransportEnvelope} env @param {TransportSocket|null} [ws] @returns {boolean} */
  _sendRaw(env, ws = this._ws) {
    if (!ws) return false;
    try { ws.send(E.encode(env)); this.stats.sent++; return true; } catch (e) { this._log('send', e); return false; }
  }
  /** @param {string} kind @param {TransportBody} body @returns {boolean} */
  _sendKind(kind, body) { return this._sendRaw(E.makeEnvelope(kind, body, { t: this.syncedNow() })); }
  /** @param {string} text */
  _onFrame(text) {
    let env;
    try { env = E.decode(text, 'mc'); } catch (e) { this.stats.malformed++; this._log('bad MC frame', e instanceof Error ? e.message : String(e)); return; }
    this.stats.received++;
    const { kind, body } = env;
    if (kind === 'welcome') return this._onWelcome(body);
    if (this.verify) return;   // A60: an unproven host gets nothing processed, not even an ack
    if (kind === 'ack') {
      const before = this.ring.size;
      this.ring.prune(Number(body.seq_hi));
      // F595: the beat that rode with the batch read the ring before this ack, so MC would hear pending 0 only on the next
      // 2 s beat. An ack that empties a BATCH (more than one fact) sends a fresh beat at once, from the provider's body now.
      // Review (Opus): a live fact is alone in the ring, so its own ack empties it too; that one waits for the next beat.
      // After the end (`urgent`), a single late fact's ack beats too: MC holds every result until this phone reads 0.
      if ((before > 1 || (this.urgent && before > 0)) && this.ring.size === 0) this._beatNow();
      return;
    }
    if (kind === 'control' && body.cmd === 'clock_resync') { this._clockResync(); return; }   // F474: about the clock, not the game
    if (kind === 'time_res') {
      const took = this.clock.sample(Number(body.t_node), Number(body.server_t), this.now());
      // F477: a reply rejected as an RTT outlier does not count toward the reconnect burst. Ask for a replacement
      // (at most five, so ten time_req per burst) rather than wait 5 s for the periodic sample.
      if (took == null && this.state === 'bound' && this.clock.owed() > 0 && this._burstExtra < 5) { this._burstExtra++; this._sendKind('time_req', { t_node: this.now() }); }
    }
    if (kind === 'assign') { this._absorb({ player: body.player, team: body.team, roster: body.roster }); }
    if (kind === 'config') { this._absorb({ config: body.config, frames: body.frames, roster: body.roster }); }
    if (kind === 'start') { this._absorb({ start: body, match_id: body.match_id }); }
    if (kind === 'join') {
      this._adoptSecret(typeof body.secret === 'string' ? body.secret : undefined);
      this._adoptPub(typeof body.pub === 'string' || body.pub === null ? body.pub : undefined);
    }
    if (DELIVERED.has(kind)) for (const cb of this._onMessage) { try { cb({ kind, body, t: env.t, id: env.id }); } catch (e) { this._log('onMessage cb', e); } }
  }
  /** @param {TransportBody} body */
  _onWelcome(body) {
    // A60: FIRST, before any timer, key, secret, join target, hydrate, bind or delivery: on a verify
    // dial the welcome must prove it came from the MC install whose trust key we hold.
    if (this.verify) {
      if (!this.hasTrustKey()) { this._failVerify('no_key'); return; }   // F553: nothing to check against is not a bad proof
      if (typeof body.mc_proof !== 'string' || !body.mc_proof) { this._failVerify('no_proof'); return; }
      const proven = this._challenge ? matchingKey(this.trustKeys(), body.mc_proof, this._challenge, body.session_id) : null;
      if (!proven) { this._failVerify('bad_proof'); return; }
      this._onVerified(); this._markProven(proven);
    }
    if (this._helloTimer) { this.timers.clearTimeout(this._helloTimer); this._helloTimer = null; }
    if (this._connectTimer) { this.timers.clearTimeout(this._connectTimer); this._connectTimer = null; }
    // A28.2: pub/secret are session-scoped — a session change (MC restarted) invalidates whatever this node held.
    const sessionId = typeof body.session_id === 'string' && body.session_id ? body.session_id : null;
    if (sessionId && this._persistedSessionId && sessionId !== this._persistedSessionId) {
      this._setPub(null); this._setSecret(null);
    }
    // It welcomed us, so it speaks the M-NET protocol and is the MC we dialled: the next hello may carry
    // the key (a keyless hello cannot take a still-live node_id back, A8.2) and the secret.
    this.trusted = true; this._reclaimTried = false;
    // A60: MC's trust key for this node (issued once per node_id). A user-named, remembered or
    // proof-verified dial reaches this line, and so does (F346 d) a first-contact dial: a never-joined
    // phone trusts the only MC it saw on first use, which is Tony's accepted trade-off.
    // ...and only when THIS socket's hello asked for it (`mc_enroll`): a key nobody asked for is ignored.
    const trust = objectBody(body.mc_trust);
    if (trust && this._enrollSent && validTrustKey(trust.key)) {
      this._storeTrustKey(trust.key);
      this._clearEnrollNonce();   // F346 (a): this host's key arrived; its next enrol mints a fresh nonce
    }
    if (sessionId) { this._persistedSessionId = sessionId; this._store(this._sessionKey, sessionId); }
    this.sessionId = sessionId;
    this.priorUtilityConsumed = this._priorUtilityOffered && body.prior_utility_consumed === true;
    if (this.priorUtilityConsumed) this.priorUtility = null;   // one-shot proof: never replay it on a later reconnect
    if (typeof body.node_key === 'string' && body.node_key) { this.nodeKey = body.node_key; this._store(this._keyKey, body.node_key); }
    this.serverName = typeof body.server_name === 'string' && body.server_name ? body.server_name.slice(0, 32) : null;   // F659
    this.mcStartedAt = Number.isFinite(Number(body.started_at)) && Number(body.started_at) > 0 ? Number(body.started_at) : null;
    this.ring.adoptSeqHi(Number(body.seq_hi));
    this._burstExtra = 0; this.clock.newBurst(); this.clock.seed(Number(body.server_t), this.now());
    this.reach = this._viaCurrent === 'backhaul' ? 'backhaul' : 'lan';   // A28.3: the live socket's path
    // A93: MC sends the field Wi-Fi only over the LAN; a phone keeps it only from a LAN welcome, never the backhaul's.
    // `field_wifi: null` (MC saw this phone on the field Wi-Fi and has none saved) drops the stored one. A welcome without
    // the key says nothing: MC could not place the phone on the field Wi-Fi (a VPN path, a venue net wider than /24).
    if (this.reach === 'lan') {
      const fw = objectBody(body.field_wifi);
      if (fw && validFieldWifi(fw)) this._store(this._fieldWifiKey, JSON.stringify({ ssid: fw.ssid, password: fw.password }));
      else if (body.field_wifi === null) this._remove(this._fieldWifiKey);
    }
    const join = objectBody(body.join);
    if (join) {
      this._adoptSecret(typeof join.secret === 'string' ? join.secret : undefined);
      this._adoptPub(typeof join.pub === 'string' || join.pub === null ? join.pub : undefined);
    }
    const node = objectBody(body.node);
    if (node) this._absorb(node);
    this.attempt = 0;   // F595 review (Codex): only a welcome resets the backoff; a socket that opens and never welcomes does not
    this._setState('open');
    this.bind();
    this._boundConnType = this.connectionType;   // F309: a socket stays on the network it was opened on
    this._setState('bound');
    for (let i = 0; i < 5; i++) this._sendKind('time_req', { t_node: this.now() });
    this._flush();
    this._startHeartbeat();
    this._syncTimer = this.timers.setTimeout(() => this._periodicSync(), this.syncIntervalMs);
    for (const cb of this._onHydrate) { try { cb(node, body); } catch (e) { this._log('onHydrate cb', e); } }
    if (this._firstWelcome) { const p = this._firstWelcome; this._firstWelcome = null; p.resolve(body); }
  }
  /** @param {TransportBody} node */
  _absorb(node) {
    Object.assign(this.context, node);
    const player = objectBody(node.player);
    if (player) {
      if (typeof player.player_id === 'string' && player.player_id) this.playerId = player.player_id;
      if (typeof player.player_num === 'number' && Number.isInteger(player.player_num)) this.playerNum = player.player_num;
    }
    if (typeof node.match_id === 'string' && node.match_id) this.matchId = node.match_id;
    const start = objectBody(node.start);
    if (start && typeof start.match_id === 'string' && start.match_id) this.matchId = start.match_id;
  }
  _flush() {
    const pending = this.ring.flushable();   // held while a renumbered queue is not yet stored (ring.js flushable)
    for (let i = 0; i < pending.length; i += 200) {
      this.stats.batches++;
      this._sendKind('event_batch', { events: pending.slice(i, i + 200) });
    }
  }
  _startHeartbeat() {
    if (this._hbTimer) this.timers.clearTimeout(this._hbTimer);
    const tick = () => {
      this._hbTimer = null;
      if (this.state !== 'bound') return;
      if (this.statusProvider) {
        /** @type {StatusBody} */
        let b = {};
        try { b = this.statusProvider() || {}; } catch (e) { this._log('statusProvider', e); }
        this.status(b);
      }
      this._hbTimer = this.timers.setTimeout(tick, this.heartbeatMs);
    };
    this._hbTimer = this.timers.setTimeout(tick, 0);
  }
  /** F474: MC saw our wall clock step after the sync. Replace the offset with a fresh 5-sample burst. */
  _clockResync() {
    this.clock.restart();
    if (this.state !== 'bound') return;
    for (let i = 0; i < 5; i++) this._sendKind('time_req', { t_node: this.now() });
  }
  _periodicSync() {
    this._syncTimer = null;
    if (this.state !== 'bound') return;
    this._sendKind('time_req', { t_node: this.now() });
    this._syncTimer = this.timers.setTimeout(() => this._periodicSync(), this.syncIntervalMs);
  }
}
