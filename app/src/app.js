import jsQR from 'jsqr';
// OS-level landscape lock: the HUD is a fixed 844x390 landscape stage — in portrait it scales to a
// postage stamp (Tony, 2026-08-26: 'the label wraps on my screen'). Boxed import (thenable trap).

// Open BRX Laser Tag: the per-player node (docs/spec/node.md, contracts A6).
// One phone, one gun, one player. Composition of: Engine (state machine) + BrxLink (BLE) +
// Transport (M-NET wire) + Hud (Phone HUD v2). Runs in a desktop browser with `?demo`.
import { Engine, C } from './engine.js';
import { BrxLink, framesAfter } from './brxlink.js';
import { GunPicker, ScanPacer, PAINT_MS, COALESCE_MS, PICKER_SCAN_MS, isHeadset } from './gunpicker.js';   // F258: the gun picker's ranked, stable, coalesced list
import { Transport, PRIOR_UTILITY_KEY, ROLE_KEY, clearConsumedPriorUtilityHandoff, holdsTrustKey, priorUtilityReconnectUrl, debounceBound } from './transport/transport.js';
import { offerText, hostOf, urlKey } from './transport/autojoin.js';   // A60: join with no tap where it is safe
import { bootSplash } from './hud/splash.js';
import { Hud } from './hud/hud.js';
import { syncUrgent, syncTrack } from './hud/synctrack.js';                   // F595: the transport is urgent from the end until the result, bounded
import { parseMcJoin, normaliseMcUrl, mcDialTarget, MC_URL_KEY, kickHeld } from './mcurl.js';
import { McLink, HUD_POLICY } from './transport/mclink.js';
import { makeWsFactory, nativeWifiInfo, openWifiPanel, joinFieldWifi } from './transport/netsocket.js';
import { connectAndSync } from './connectsync.js';
import { sweepOnNetworkUp, wifiPreflight, subnetOf, probeWsOpen } from './transport/discover.js';
import { OfferWatch, OFFER_CHECK_MS, OFFER_PROBE_MS } from './transport/offer.js';
import { Presence, stationView, AdvertGate, configGameByte } from './beacon.js';   // utility items (docs/spec/utility.md)
import { directAdvert, settleAdvert, advertFailLog, advertSnapshotNeeded, newAdvertDirector } from './advert-director.js';   // architecture round 2 item 8: the advert decisions (pure)
import { BeaconWatch, stationsInPlay } from './scanwatch.js';                        // playtest 2026-09-13: one scan operation at a time, open only in a match
import { HillTallyRelay, EndClock, tallyListening } from './hilltally.js';             // A88: relay the hills' tallies to MC
import { LogSync, chunkByBytes, DEFAULT_CHUNK_BYTES } from './logsync.js';   // background log sync (contracts A25)
import { PHONE_STATION_THRESHOLD_DBM, PRESENCE_DWELL_MS, STATION_TEAM_ANY } from './transport/contract.gen.js';   // review #4
import { APP_VER, platformName, setDeviceModel } from './build.js';                  // the REAL build id (contracts A29)
import { applyResult, appendEntry, HISTORY_KEY, historyStorage, saveHistory } from './history.js';             // per-match history + the A24 result patch
import { LogRing } from './logring.js';                              // T1-B: a match's own lines must survive to the recap pull
import { saveLockEvidence, lockEvidenceBlock, clearLockEvidence } from './lockevidence.js';   // F695: a lock's lines survive a force close
import { installTapHoldDoor } from './tapgate.js';                   // T2-B: taps AND a hold on the last, for the hidden utility-mode door
import { WebDebug } from './webdebug.js';                             // B21: the WebView debugging switch
import { locationCheck, locationTickDue, afterLocationOn } from './location.js';   // F340: Android 11 and older scan nothing with Location off
import { installDemoBar } from './demobar.js';

const $ = id => document.getElementById(id);
// T1-B (field 2026-09-12): a flat 400-line ring rolled a whole failing match's early lines out
// before MC's `pull_log` ever asked for them at the whistle. `LogRing` protects every line written
// since `startMatch()` — `logLines` stays the SAME array object for the life of the page (LogRing
// mutates it in place), so `window.brx.log` (stage harness, e2e, screens.mjs) keeps working exactly
// as an array, unaware anything changed underneath it.
const logRing = new LogRing();
const logLines = logRing.lines;
let _logRingMatchId = null;
function log(msg, cls = 'li') {
  // F566: the Engine constructor logs before `engine` is assigned (undefined in the bundle, a TDZ throw unbundled)
  let mid = null; try { mid = engine ? engine.matchId : null; } catch (_) { /* not constructed yet */ }
  if (mid && mid !== _logRingMatchId) { _logRingMatchId = mid; logRing.startMatch(); }
  else if (!mid) { _logRingMatchId = null; }
  const t = new Date().toISOString().substr(11, 8);
  logRing.push(`[${t}] ${msg}`);
  if (cls === 'le') console.warn(msg);
}

// ---------- Capacitor plugins (all guarded: the web build must run in a desktop browser) ----------
const plugins = {};
const wsFactory = makeWsFactory();
async function loadPlugins() {
  // Capacitor plugin objects are PROXIES that intercept every property — including `.then`. If a promise
  // resolves WITH the proxy, `await` adopts it as a thenable, calls proxy.then() (a fake native method), and
  // the await never settles: the whole boot hung here on device AND web (found 2026-08-25 via playwright —
  // keep-awake/app-listener/auto-scan/demo all dead). So every import BOXES the plugin: resolve {v: Plugin}.
  const tryImport = async (name, fn) => { try { plugins[name] = (await fn()).v; } catch (e) { log(`plugin ${name} unavailable: ${e && e.message || e}`, 'li'); } };
  await Promise.all([
    tryImport('keepAwake', () => import('@capacitor-community/keep-awake').then(m => ({ v: m.KeepAwake }))),
    tryImport('orientation', () => import('@capacitor/screen-orientation').then(m => ({ v: m.ScreenOrientation }))),
    tryImport('haptics', () => import('@capacitor/haptics').then(m => ({ v: m }))),
    tryImport('device', () => import('@capacitor/device').then(m => ({ v: m.Device }))),
    tryImport('network', () => import('@capacitor/network').then(m => ({ v: m.Network }))),
    tryImport('app', () => import('@capacitor/app').then(m => ({ v: m.App }))),
    tryImport('share', () => import('@capacitor/share').then(m => ({ v: m.Share }))),
    tryImport('fs', () => import('@capacitor/filesystem').then(m => ({ v: m }))),
    tryImport('zeroconf', () => import('capacitor-zeroconf').then(m => ({ v: m.ZeroConf }))),
    tryImport('beacon', () => import('brx-beacon').then(m => ({ v: m.BrxBeacon }))),   // our advertise plugin (app/plugins/brx-beacon)
  ]);
}
const isNative = () => !!(window.Capacitor && window.Capacitor.isNativePlatform && window.Capacitor.isNativePlatform());
async function keepAwake(on) { try { if (plugins.keepAwake) await (on ? plugins.keepAwake.keepAwake() : plugins.keepAwake.allowSleep()); } catch (_) { /* ignore */ } }
async function lockLandscape() { try { if (plugins.orientation) await plugins.orientation.lock({ orientation: 'landscape' }); } catch (_) { /* ignore */ } }
async function haptic(kind) {
  try {
    if (!plugins.haptics) return;
    const { Haptics, ImpactStyle, NotificationType } = plugins.haptics;
    if (kind === 'kill') await Haptics.notification({ type: NotificationType.Success });
    else if (kind === 'down') await Haptics.impact({ style: ImpactStyle.Heavy });
    else await Haptics.impact({ style: ImpactStyle.Light });
  } catch (_) { /* ignore */ }
}

// ---------- settings ----------
const settings = {
  get mcUrl() { try { return localStorage.getItem(MC_URL_KEY) || ''; } catch (_) { return ''; } },
  set mcUrl(v) { try { localStorage.setItem(MC_URL_KEY, v); } catch (_) { /* ignore */ } },
  // 'hud' (default) or 'utility': the same install is either a player's HUD or a utility item on the field
  get role() { try { return localStorage.getItem(ROLE_KEY) || 'hud'; } catch (_) { return 'hud'; } },
  set role(v) { try { localStorage.setItem(ROLE_KEY, v); } catch (_) { /* ignore */ } },
};
function priorUtilityHandoff() {
  try {
    const v = JSON.parse(localStorage.getItem(PRIOR_UTILITY_KEY) || 'null');
    return v && typeof v.node_id === 'string' && v.node_id && typeof v.node_key === 'string' && v.node_key ? v : null;
  } catch (_) { return null; }
}
function switchRole(role) { settings.role = role; location.replace(role === 'utility' ? 'utility.html' : 'index.html'); }

// ---------- wiring ----------
const hud = new Hud(document, {});
const webDebug = new WebDebug();
try { window.__hud = hud; } catch (_) { /* rig/screen-truth hook */ }
let transport = null;
const link = new BrxLink({
  log, onFrame: f => engine.feedFrame(f),
  claimRadio: () => beaconWatch.release(),
  onDrop: () => { engine.onBleDropped(); haptic('down'); },
  onUp: (advert, probe) => {
    // F211 fix: a link that just came up (fresh connect, or the forever-reconnect loop's own success)
    // must close the picker if it is somehow still open, so the beacon scan (scanwatch.js) is free again.
    if (scanning) { scanning = false; stopPickerPaint(); hud.setScan([]); link.stopScan().catch(() => {}); }
    engine.onBleConnected(advert, probe);   // F293: `probe` = what BrxLink's connect probe sent and read
    // F293 polish (H1): a first pick can end at the headset cap with no MC link started; a later RECONNECT NOW
    // then links the gun here, so this is where the MC link starts when none runs.
    if (settings.mcUrl && !transport) connectMc(settings.mcUrl);
    if (transport) {
      transport.gun = { name: advert.name, tail: advert.tail, fw: engine.fw || undefined };
      if (transport.state === 'bound') { try { transport.bind({ player_id: engine.player && engine.player.player_id, gun: engine.gun ? { name: engine.gun.name, tail: engine.gun.tail, fw: engine.fw || undefined } : undefined }); } catch (_) { /* best-effort */ } }
    }
  },
  unbounded: () => engine.phase === 'armed' || engine.phase === 'live',
  onFlap: f => engine.setGunFlapping(f),
  // F293: every connect probes `$VERSION` before the link counts as up; the engine picks the probe frames (no `$STOP`
  // on a relink) and shows HEADSET JOINING / HEADSET NOT JOINED from the link's headset state.
  probeFrames: () => engine.linkProbeFrames(),
  onProbe: on => engine.setHeadsetProbing(on),   // F694
  onHeadset: h => {
    engine.setHeadsetJoin(h);
    // F293 polish (M3): the picker's "Connecting to <gun>" block says the headset is joining, not "keep the gun close"
    if (hud.connecting && !hud.connecting.failed) { hud.setConnecting({ ...hud.connecting, headset: h ? h.state : null }); scheduleRender(); }
  },
  onRelink: () => scheduleRender(),   // RELINK GUN reads RELINKING… and is disabled while a relink runs (bench 2026-09-17)
});
const engine = new Engine({
  writer: (frames, why, options) => link.write(frames, why, options),
  emit: fact => transport && transport.send(fact),
  report: (kind, body) => transport && transport.report(kind, body),
  now: () => transport ? transport.syncedNow() : Date.now(),
  // Cross-lane review #4: the offset `now()` carries. The engine loads before any transport exists, so it moves what it restored
  // by every change of this (engine `_clockRebase`).
  clockOffset: () => (transport ? Math.round(transport.clock.offset) : 0),
  synced: () => !!(transport && transport.synced()),
  // ?demo runs on a clean slate: no restore of a real session's match (the constructor loads storage, so this is the
  // only place that can stop it — a later clearPersisted() is too late; correctness review 2026-09-03), and nothing saved.
  storage: (() => { try { return new URLSearchParams(location.search).has('demo') ? null : localStorage; } catch (_) { return null; } })(),
  log, onChange: () => { scheduleRender(); matchPhaseWake(); },
});
engine.onRelink = () => (link.deviceId ? link.relink() : Promise.reject(new Error('no gun picked')));   // A47: MC's operator RELINK GUN, the HUD's own RELINK path
engine.onGunStale = () => link.noteStale();   // B4: the engine's silence watchdog forces BrxLink to actually cycle the radio
engine.sessionOf = () => (transport ? transport.sessionId : null);
engine.persistedSessionOf = () => (transport ? transport._persistedSessionId || null : null);   // pl3: before a restart's welcome lands, the last session MC gave us   // the HUD skin pick lasts one MC session (engine.setNight)
hud.mcUrl = settings.mcUrl;
// per-match history (bench request 2026-08-25): node-local, survives restarts, capped
try { hud.history = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'); } catch (_) { hud.history = []; }
// p124: a demo match stays in memory for the demo's own screens and is never saved with the real ones
const historyStore = (() => { try { return historyStorage(location.search, localStorage); } catch (_) { return null; } })();
engine.onEnd = (g) => { try { const h = appendEntry(hud.history || [], g, transport ? transport.sessionId : null); hud.history = h; saveHistory(historyStore, h); } catch (_) { /* best-effort */ } };   // `session`: the MC session the match belonged to — the result screen's tally is per session (Tony, 2026-09-04)
// A24: the result lands AFTER the whistle (often seconds, sometimes a rejoin later), so the entry written at the end
// carries `outcome:null` and is PATCHED by `match_id` — see src/history.js for which entry and what happens when
// there is none. The decision lives there because app.js cannot be imported in a test.
engine.onResult = (r) => { try {
  const { history, changed } = applyResult(hud.history || [], r, {
    ended: !!engine.ended, mode: (engine.config && engine.config.mode) || null,
    session: transport ? transport.sessionId : null,
  });
  if (!changed) return;
  hud.history = history; hud.sig = null; saveHistory(historyStore, history); scheduleRender();
} catch (_) { /* best-effort */ } };

// ---------- the diagnostic bundle + background log sync (contracts A25, node.md §3.14) ----------
// ONE builder for both routes: the manual SHARE LOG tap and MC's background `pull_log`. The BLE frame
// ring (brxlink keeps the last FRAME_RING in/out frames) is the only record of what the gun actually said, and
// without it a field fault on the phone side is undebuggable — so it rides along with the log tail.
let _framesSynced = null, _framesPending = null;   // F650: the newest frame MC holds, and the newest in the upload in flight
/** F695: the newest lock evidence id each snapshot carried, by the log seq it reports, so a completed upload clears only
 *  what IT carried (a later peek or SHARE LOG snapshot does not move it). */
const _evidenceBySeq = new Map();
engine.onGunLock = lock => { try { saveLockEvidence(engine.storage, { lock, lines: logRing.lines, frames: (link && link.frames) || [] }); } catch (_) { /* best-effort */ } };
function logSnapshot(from = 0) {
  const { tail, lost } = logRing.tail(from);             // lines the ring dropped before MC ever saw them
  let frames = [];
  // The whole ring on a manual share or a first upload (`from` 0); a background tail carries every frame since the last
  // completed upload (F650), so a match is visible end to end. `_framesPending` becomes `_framesSynced` on `onUploaded`.
  try {
    const ring = (link && link.frames) || [];
    const pick = from > 0 ? framesAfter(ring, _framesSynced) : ring.slice();
    _framesPending = pick.length ? pick[pick.length - 1] : _framesSynced;
    frames = pick.map(f => `${f.t} ${f.dir} ${f.f}`);
  } catch (_) { /* ignore */ }
  // F695: a gun lock's saved lines ride every upload until MC holds one (`onUploaded`): the ring lost them on a force close
  /** @type {{text: string|null, through: number|null}} */
  let evidence = { text: null, through: null };
  try { evidence = lockEvidenceBlock(engine.storage); } catch (_) { /* ignore */ }
  if (evidence.through != null) { _evidenceBySeq.set(logRing.seq, evidence.through); if (_evidenceBySeq.size > 16) _evidenceBySeq.delete(_evidenceBySeq.keys().next().value); }
  const text = [
    evidence.text,
    lost ? `--- ${lost} earlier line(s) rolled out of the ring before upload ---` : null,
    tail.join('\n'),
    '--- ble frames (last ' + frames.length + ') ---',
    frames.join('\n'),
    '--- ble beacon scan ---',
    (() => { try { return JSON.stringify(beaconWatch.stats()); } catch (_) { return '{}'; } })(),
    '--- engine state ---',
    (() => { try { return JSON.stringify(engine.state()); } catch (_) { return '{}'; } })(),
  ].filter(x => x !== null).join('\n');
  return { text, through: logRing.seq, lines: tail.length, frames: frames.length };
}
const logsync = new LogSync({
  transport: () => transport,
  snapshot: from => logSnapshot(from),
  phase: () => engine.phase,
  log,
  // F-4: the ring keeps the PREVIOUS match's lines until MC actually holds them. Only a completed
  // upload can say that, and this is the one place that knows an upload completed.
  onUploaded: through => { logRing.pulled(through); _framesSynced = _framesPending; const ev = _evidenceBySeq.get(through); if (ev != null) clearLockEvidence(engine.storage, ev); for (const k of _evidenceBySeq.keys()) if (k <= through) _evidenceBySeq.delete(k); },
});
logsync.stopped = () => engine.statusBody().gun_locked === true;   // F731: exactly what MC sees when it asks

// ---------- utility items: watch for stations during a match, and advertise ourselves as a player ----------
// The beacon scan feeds Presence; the engine gets a snapshot every tick (utility.md §3). Nothing here blocks
// the match: with no plugin (desktop) or no stations in range the HUD behaves exactly as before. The scan
// policy (when it is open, how often it restarts, one operation at a time) lives in scanwatch.js.
const presence = new Presence({ defaultThreshold: PHONE_STATION_THRESHOLD_DBM, dwellMs: PRESENCE_DWELL_MS });   // 0.8s dwell + -74 threshold: get-in-range, brief pause, green (bench-tuned 2026-09-04)
const stationWas = new Map();
// The match's game byte scopes presence to THIS game (beacon.js Presence `game` filter): a station that
// advertises a different non-zero game byte is ignored. 0 = "any game" on both sides (manual stations
// default to it). The byte is MC's `config.game_byte`, the same number it arms its stations with
// (`configGameByte`, beacon.js); the `config.stations` allow-list is the primary scope.
// F537 (bench C.34): while our own scan is closed (the flood guard's 5 s, a radio-quiet window, a restart), Presence pauses, so
// a hill we stand next to does not "leave" at -60 dBm because WE stopped listening.
// A88: the hills' Domination tallies, relayed to MC as `hill_tally` facts (hilltally.js)
const TALLY_GAMES_KEY = 'brx.hilltally.games';
const tallyRelay = new HillTallyRelay({ emit: f => engine.emitFact(f), store: {
  load: () => JSON.parse(localStorage.getItem(TALLY_GAMES_KEY) || 'null'), save: v => localStorage.setItem(TALLY_GAMES_KEY, JSON.stringify(v)) } });
const endClock = new EndClock();   // A88: the effective end time, for the end info and the walk back
const beaconWatch = new BeaconWatch({ link, log, native: isNative, onHit: hit => {
    presence.observe(hit.uuids, hit.rssi, Date.now());
    tallyRelay.observe(hit, Date.now(), !!(engine.config && engine.config.hill_tally === true));
  },
  onClose: t => presence.pause(t), onOpen: t => presence.resume(t) });
setInterval(() => {
  const st = engine.state();
  presence.game = configGameByte(engine.config);   // scope presence to this game (best-effort; §utility)
  if (engine.matchId) tallyRelay.noteMatch(configGameByte(engine.config), engine.matchId);
  tallyRelay.tick(Date.now(), !!(engine.config && engine.config.hill_tally === true));
  endClock.note(st, engine.endT, engine.matchId);
  const walkBack = tallyListening(st, engine.config, endClock.ageMs(st, engine.now()));
  beaconWatch.tick(st, { pickerOpen: scanning || link.connecting, config: engine.config, radioQuiet: !!st.radioQuiet, walkBack });
  const pass = walkBack && stationsInPlay(engine.config);   // A88: the results footer's PASS THE HILLS line
  if (hud.hillPass !== pass) { hud.hillPass = pass; hud.sig = null; scheduleRender(); }   // no stations: no scan (bench 2026-09-17 flood); app 0.4.2: none while a connect is in flight
}, 1000);
async function stopAnyScan() {   // the picker owns the radio from here: `scanning` is already set, so the watch will not reopen
  await beaconWatch.release();
  if (link.scanning) await link.stopScan();
}
function presenceTick() {
  const now = Date.now();
  presence.tick(now);
  const list = presence.stations();
  for (const e of list) {   // log the edges, not the readings: the log is what a field fault gets debugged from
    const k = `${e.kind}:${e.id}`; const was = stationWas.get(k);
    if (was !== e.present) { stationWas.set(k, e.present); log(`${e.kind} station ${e.id} (team ${e.team === STATION_TEAM_ANY ? 'any' : e.team}) ${e.present ? 'PRESENT' : 'left'} at ${Math.round(e.rssi)} dBm (threshold ${e.threshold || presence.defaultThreshold})`, e.present ? 'lk' : 'li'); }
  }
  // F537 review: while our own scan is closed the entries are frozen, so the engine must not count them as a fresh reading
  // (a frozen strong sample would let a claim dwell run on time we were not listening).
  // r2: also while BeaconWatch is not listening, even past Presence's pause cap, so no frozen entry can run a claim.
  // Native builds only: the web demo and the stage have no native scan, so BeaconWatch never listens there and their
  // stations come in through the same Presence (the screens gate caught every claim freezing).
  const frozen = presence.paused || (isNative() && !beaconWatch.listening);
  engine.setStations(frozen ? list.map(e => ({ ...e, paused: true })) : list);
}
const playerAdvertGate = new AdvertGate();   // polish H1: whole-UUID compare; a start counts only once it worked (beacon.js)
let playerAdvertBusy = false;                // one plugin call at a time: the 250 ms loop must not stack starts
// F440: every player phone advertises the same way (tx medium; balanced, or low latency only while claiming, the same rule
// for every phone), re-asserts its advert whenever the scan reopens, and counts what happened (window.brx.advert).
const playerAdvertStats = { starts: 0, stops: 0, fails: 0, reasserts: 0, lastReason: null };
// P-L3 / F440: the director's own state (the last scan-open count, the re-assert a reopen asked for) lives in advert-director.js's
// shape; every decision (which UUID, the re-assert, the failure back-off, the reason) is advert-director.js's, and testable there.
let playerAdvertDir = newAdvertDirector();
async function syncPlayerAdvert() {
  if (!plugins.beacon || !isNative() || playerAdvertBusy) return;
  // EFF-2: no station in play and nothing on air: skip the snapshot (about 4 KB of garbage per 250 ms tick).
  if (!advertSnapshotNeeded(engine.config, playerAdvertGate)) return;
  const st = engine.state();
  const d = directAdvert({ st, config: engine.config, tid: engine.teamTid, scanOpens: beaconWatch.opens, dir: playerAdvertDir, gate: playerAdvertGate, now: Date.now(),
    endAgeMs: (endClock.note(st, engine.endT, engine.matchId), endClock.ageMs(st, engine.now())) });   // A88: the end info's age, on the engine's clock
  playerAdvertDir = d.dir;
  if (d.refreshGate) playerAdvertGate.refresh();
  if (!d.action) return;
  playerAdvertBusy = true;
  playerAdvertStats.lastReason = d.reason;
  let ok = true, failure = null;
  try {
    if (d.action === 'start') await plugins.beacon.start({ uuid: d.uuid, txPower: 'medium', mode: d.mode });
    else await plugins.beacon.stop();
  } catch (e) {
    ok = false; failure = e;
    // ⚠ The gate records nothing for a failed call, so retried after ADVERT_FAIL_BACKOFF_MS. The one that matters is the start that
    // clears the alive bit on death: a dead player whose advert still says alive=1 goes on converting a control point
    // for the whole death window, silently.
  }
  try {
    const s = settleAdvert(d, ok);
    playerAdvertDir = s.dir;
    if (s.gate === 'started') playerAdvertGate.started(d.uuid, Date.now()); else if (s.gate === 'stopped') playerAdvertGate.stopped(); else playerAdvertGate.failed(d.action, Date.now());
    for (const k of Object.keys(s.stats)) playerAdvertStats[k] += s.stats[k];
    log(ok ? d.okLog : advertFailLog(failure), ok ? 'li' : 'le');
  } finally { playerAdvertBusy = false; }
}

// preflight (contracts A4.9). `bluetooth_on` (F211) is optional on the wire — an older MC that has never
// heard of it simply ignores an extra field, so this never needs a contract bump to ship.
// F698 (field 2026-12-06): `auto_join_ok` and `cellular_off` were hard-coded true, and `ssid_ok` meant only "on some Wi-Fi", so
// MC could not see a phone off the field Wi-Fi. Now `ssid` is the held Wi-Fi's name (BrxNet; null when Android will not say),
// `cellular_off` is read on Android and absent elsewhere, and `auto_join_ok` is never sent: no API reads it.
/** F696: a network-up sweep waits this long for DHCP, so the phone's own address is known. */
const NETWORK_UP_SWEEP_MS = 2000;
const preflight = { ssid_ok: true, ssid: null, wifi_ip: null, mc_reachable: false, dnd_on: false, phone_batt: null, screen_on: true, foreground: true, gun_linked: false, headset_ok: false, bluetooth_on: true };
let _wifiHeld = false;   // F696: BrxNet's last reading (a held Wi-Fi), for the sweep's online check
async function refreshPreflight() {
  try { if (plugins.device) { const b = await plugins.device.getBatteryInfo(); if (b && b.batteryLevel != null) preflight.phone_batt = Math.round(b.batteryLevel * 100); } } catch (_) { /* ignore */ }
  // Report ssid_ok truthfully (contracts A28.3: MC itself downgrades this to a warning, not a red, for
  // a node reporting reach:"backhaul" — forcing it true here made that server-side downgrade dead code
  // and showed the board a phone that IS on the field Wi-Fi when it is not).
  try {
    if (plugins.network) {
      const s = await plugins.network.getStatus();
      preflight.ssid_ok = s.connectionType === 'wifi';
      if (transport) transport.setConnectionType(s.connectionType);   // F309: what MC counts as coverage
    }
  } catch (_) { /* ignore */ }
  const wifiInfo = await nativeWifiInfo();
  _wifiHeld = wifiInfo ? !!wifiInfo.wifi : !!preflight.ssid_ok;   // no native reading: Capacitor's connectionType
  const wifiNow = wifiPreflight(wifiInfo, preflight.ssid_ok);
  delete preflight.cellular_off;   // F698: absent when this reading cannot say, never a stale earlier value
  Object.assign(preflight, wifiNow);
  preflight.mc_reachable = !!(transport && transport.state === 'bound');
  preflight.gun_linked = engine.bleUp; preflight.headset_ok = engine.headsetOk();   // F550: the headset, not the config echo
  preflight.foreground = document.visibilityState !== 'hidden'; preflight.screen_on = preflight.foreground;
  await setBluetoothOn(await link.isEnabled());
  if (transport) transport.setPreflight(preflight);
}
// F211: one place both the poll (refreshPreflight, every 5 s) and the OS notification (watchEnabled,
// below) go through, so the picker screen, the diag panel and MC's ITEMS board never disagree.
function setBluetoothOn(on) {
  preflight.bluetooth_on = on; hud.bluetoothOn = on; hud.platform = platformName();
  return on;
}

/** Pending "we have been unbound for 15s" timer; see the onState handler in connectMc. It starts a
 *  sweep, which now only ever OFFERS what it finds (`suggestMc`) — so the `allowAssist` flag that used
 *  to gate auto-joining is gone with the thing it gated (review pass 2). */
let assistTimer = null;
/** The last URL we actually dialled — including a discovery-only one that `settings.mcUrl` never
 *  records. RECONNECT MC falls back to it. */
let lastMcUrl = null;
/** F139: the LAN url of THIS RUN's join — a QR scan, a typed address, an mDNS hit, or a url we actually
 *  welcomed over. Deliberately NOT `settings.mcUrl`: that survives across days, and the field sweep used
 *  it to pick a subnet, so a phone on 192.168.0.x spent its whole sweep on the iPhone-hotspot range it
 *  had joined the previous game test. A remembered address says where MC was, never where we are. */
let currentJoinUrl = null;
/** A60: every address discovery turned up this run, and which of them already failed a proof. */
const mcLink = new McLink({ policy: HUD_POLICY, current: () => transport, setCurrent: t => { transport = t; },
  // F659: what is stored is always the normalised url (no query, no secret, node port, /ws)
  remember: (url, bound) => { const n = normaliseMcUrl(url); if (n.refused !== undefined) return; settings.mcUrl = n.url; hud.mcUrl = n.url; },
  makeTransport: previous => {
    const gun = engine.gun ? { name: engine.gun.name, tail: engine.gun.tail, fw: engine.fw || undefined } : null;
    return new Transport({ node: { app_ver: APP_VER, connection_type: previous ? previous.connectionType : null },
      gun, priorUtility: priorUtilityHandoff(), wsFactory, log: m => log(m, 'le') });   // OP6: a failing identity store reaches the phone log
  } });
const autoJoin = mcLink.autoJoin;
/** F346 (d): ask the join policy again when its discovery window closes. */
let firstContactTimer = /** @type {any} */ (null);
// F346 (c): the window is the transport's armed deadline, which a 4003 reclaim wait extends past 10 s.
function noteJoinUrl(url) { const n = url && normaliseMcUrl(url); if (n && n.refused === undefined && /^wss?:\/\//i.test(n.url)) currentJoinUrl = n.url; }
/**
 * @param {string} url the LAN join url
 * @param {boolean} [remember] this address came FROM THE USER — a scanned QR, a typed address, or one
 *   already remembered. It is shown as the HUD's target and persisted at the dial, so a QR scanned while
 *   MC is down still works on the next launch. `false` is for an address the user did not name (a JOIN-row
 *   suggestion out of the sweep or an mDNS advert): it is persisted only if that MC actually welcomes and
 *   binds us, from the `bound` branch below. A suggestion written at dial time would overwrite the
 *   operator's scanned target, suppress the boot sweep, and come back next boot as a url nothing ever
 *   vouched for — dialled trusted, since trust lives on the Transport and does not survive a restart.
 *   Both things that CAN persist are therefore trusted: the user named it, or it bound us.
 * @param {{pub?:string|null, secret?:string|null, trusted?:boolean, verify?:boolean, firstContact?:boolean, source?:string, user?:boolean}} [join]
 *   `user` = the player named this address just now (QR, typed, tapped JOIN): no discovery hit replaces
 *   the dial inside its welcome window. A60: `verify` = a
 *   discovery hit this phone may join with no tap IF it proves it is the MC install whose trust key we hold
 *   (autojoin.js). The transport withholds every secret on it and processes nothing until the proof checks out.
 *   F346 (d): `firstContact` = a never-joined phone dials the one MC discovery found, untrusted (no
 *   node_key, no join secret, no utility proof) but enrolling, so the MC that welcomes it issues the trust key.
 *   A28.2: from a QR scan or a typed full join
 *   code — when given, replaces whatever backhaul target/secret Transport is holding. When omitted
 *   (every discovery/sweep/remembered-address reconnect) neither is passed at all: Transport's OWN
 *   persisted, url-scoped pub/secret stand as-is (it clears them itself if `url` differs from the one
 *   they were learned for) — passing a stale app-level copy here used to force-clear whatever Transport
 *   had just learned from welcome.join on every single reconnect, so a phone that learned its pub in
 *   the field lost it again immediately, or a cold boot out of Wi-Fi had no other path to MC (review
 *   fix). Transport's own persistence is the single store now — there is no app-level mirror to keep.
 */
function connectMc(rawUrl, remember = true, join = {}) {
  if (!rawUrl) return;
  // F659: the one normaliser. A `?s=` is split into the join (the hello carries it), the console port 8765 becomes
  // the node port and any path becomes /ws, whoever called: typed, scanned, discovered, stored or `window.brx.connectMc`.
  const target = mcDialTarget(rawUrl, join);
  if (!target) { log(`MC address refused (not an address): ${String(rawUrl).slice(0, 60)}`, 'le'); return; }
  const url = target.url;
  join = target.join;
  // ...but RECONNECT MC has to have something to dial. It read `settings.mcUrl`, which a
  // discovery-only connect deliberately never writes — so after an auto-discovered join the button
  // called connectMc(undefined) and returned on line 1, doing nothing at all (deferred low).
  // A60 polish: a proof dial never becomes RECONNECT MC's target. RECONNECT dials as a trusted peer, so
  // only an address the player named or one that bound us may be there (the bound branch sets settings.mcUrl).
  if (join.verify !== true && join.firstContact !== true) lastMcUrl = url;
  const verify = join.verify === true;
  const dial = mcLink.dial(url, { remember, user: join.user, firstContact: join.firstContact,
    connect: { url, pub: join.pub, secret: join.secret, trusted: join.trusted !== false,
      verify, firstContact: join.firstContact === true } }, candidate => {
  // `log` is this node's own view of the sync (A25: MC shows none|offered|pulling|held per node);
  // app_ver/platform are added by the transport itself so every node type reports them (A29).
  candidate.setStatusProvider(() => ({ ...engine.statusBody(preflight), log: logsync.state() }));
  candidate.onHydrate(node => engine.hydrate(node));
  candidate.onMessage(m => {
    engine.onMcMessage(m);
    if (m.kind === 'feedback' && m.body && m.body.kind === 'kill') haptic('kill');
    // A25: MC asks at recap, on an offer, from the LOGS button and on the reconnect of a node whose
    // log never arrived. We answer only when it is safe; the request is parked otherwise, never dropped.
    if (m.kind === 'pull_log') logsync.request((m.body && m.body.reason) || 'pull');
  });
  candidate.onState(s => {
    // Bound to an MC: no suggestion row, no sweep.
    if (s === 'bound') { if (assistTimer) { clearTimeout(assistTimer); assistTimer = null; } logsync.onBound();
      // The server validates the old utility takeover key and explicitly confirms consumption in welcome.
      // Keep the handoff across failed/untrusted dials; clear it only after that acknowledgement.
      clearConsumedPriorUtilityHandoff(transport);
      if (transport && transport.reach === 'lan') noteJoinUrl(transport.url);
      // A SUGGESTED address (sweep hit, mDNS advert) is remembered only now, having welcomed us, issued
      // a node_key and bound this node. A user-provided one was written at the dial. So everything in
      // `settings.mcUrl` was either named by the user or proved itself, and the boot dial can present the
      // key and the join secret without having to ask which.
      mcLink.bound(candidate, candidate.url, {});
      hud.mcFound = { n: autoJoin.lastFound, name: candidate.serverName || null };   // F659: "JOINED <name> (2 FOUND)"
      hud.discovered = null; }   // F139: a url we actually welcomed over IS the current join
    // ...and sweep again if we stay unbound: the boot sweep used to be a one-shot, so after the first
    // successful bind nothing could rescue us again — exactly the case where MC restarts on a new IP
    // mid-match (review 2026-09-01).
    else if (!assistTimer) assistTimer = setTimeout(() => { assistTimer = null; if (!transport || transport.state !== 'bound') sweepForMc().catch(() => {}); }, 15000);
    if (s !== 'bound') { watchOwnSubnet(); }   // p118
    engine.setWsState(s, transport.rejected);
    log(s === 'rejected' ? `MC REFUSED: ${transport.rejected && transport.rejected.reason} (${transport.rejected && transport.rejected.code})` : `MC link ${s}`, s === 'bound' ? 'lk' : s === 'rejected' ? 'le' : 'li');
  });
  // `trusted:false` (a LAN-sweep address — nobody typed or scanned it) keeps this node's takeover key
  // and the join secret off the hello until that peer proves it is MC by welcoming us.
  });
  const candidate = dial.transport;
  dial.promise
    .then(() => log(verify ? `MISSION CONTROL AT ${hostOf(url)} PROVED IT IS YOURS — joined with no tap` : 'MC hydrated', 'lk')).catch(e => {
      const message = e && e.message || e;
      if (verify) { onVerifyFailed(candidate, url, join.source || 'sweep', e); return; }
      if (join.firstContact === true) { onFirstContactFailed(candidate, url, join.source || 'sweep', e); return; }
      log('MC connect: ' + message, 'le');
      // F203, revised for A60 (Tony 2026-09-24: a phone launched while MC was restarting needed a tap).
      // A remembered url that misses its FIRST welcome window stays remembered: the transport keeps
      // redialling it with its normal backoff, and a sweep runs beside it. An MC that moved is found by
      // that sweep and joined through the proof path; `settings.mcUrl` changes only when that MC binds us
      // (the `bound` branch above), and the transport drops the old pub/secret at that point (the url
      // changed), so a stale pair still cannot pin the phone.
      if (transport === candidate && /no welcome within/.test(String(message))) sweepForMc().catch(() => {});
    });
}

/** p143: the JOIN row lasts only while its host answers and the phone stays on that network (offer.js). */
const offers = new OfferWatch({ get: () => hud.discovered, net: () => subnetOf(preflight.wifi_ip),
  drop: why => { if (hud.discovered) autoJoin.forget(hud.discovered.url); log(`JOIN row removed: ${why}`, 'li'); hud.setDiscovered(null); scheduleRender(); },
  probe: url => probeWsOpen(url, { wsFactory, timeoutMs: OFFER_PROBE_MS }) });

/** A60: a verify dial ended without a join. Nothing was processed or stored (transport.js). Go back to
 *  the MC we trust, if we have one, and offer this address as a JOIN row that says why.
 *  @param {Transport} candidate @param {string} url @param {string} source @param {unknown} e */
function onVerifyFailed(candidate, url, source, e) {
  if (transport !== candidate) return;   // superseded by a tap, a QR or a newer dial
  const unproven = !!e && /** @type {{code?:string}} */ (e).code === 'mc_unproven';
  try { candidate.close(); } catch (_) { /* ignore */ }
  // F553 (field 2026-10-17): with no key held, nothing could be checked, so the MC is not an impostor: say what to do.
  const why = candidate.verifyFailed;
  log(!unproven ? `MISSION CONTROL AT ${hostOf(url)} did not answer the proof dial`
    : why === 'no_key' ? `MISSION CONTROL AT ${hostOf(url)}: this phone holds no key to check it, so nothing was sent. Tap JOIN or scan the QR`
    : `MISSION CONTROL AT ${hostOf(url)} DID NOT PROVE IT IS YOURS (${why}): nothing was sent or applied`, 'le');
  const reason = autoJoin.onVerifyFailed(url, unproven);
  if (settings.mcUrl) connectMc(settings.mcUrl); else transport = null;
  if (reason) offerMc(url, source, reason);   // a host that never answered gets no row yet
}

/** F346 (d): a first-contact dial got no welcome (or was refused). Nothing was sent that it could keep: the
 *  hello carried no node_key, no join secret and no utility proof. Stop dialling it, cool it for 10 min,
 *  and show the one-tap row instead.
 *  @param {Transport} candidate @param {string} url @param {string} source @param {unknown} e */
function onFirstContactFailed(candidate, url, source, e) {
  if (transport !== candidate) return;   // superseded by a tap, a QR or a newer dial
  try { candidate.close(); } catch (_) { /* ignore */ }
  mcLink.firstContactDial = null; transport = null;
  log(`MISSION CONTROL AT ${hostOf(url)} did not welcome us (${(e && /** @type {{message?:string}} */ (e).message) || e}) — tap JOIN to try again`, 'le');
  offerMc(url, source, autoJoin.onFirstContactFailed(url));
}

// ---------- HUD handlers ----------
// Bench 2026-09-17 (Pixel 5): `picking` is true from a row tap until its connect settles. The plugin runs
// every native call in one queue, so a connect holds the radio for up to 10 s per attempt, and the rows
// used to stay on screen for all of it. A second row tap then ran a second connect beside the first (a
// false drop, then onUp from the connect that lost), and SET MY GUN opened a scan AFTER onUp had already
// closed the picker, so it stayed open in the lobby. Both taps are now ignored while a pick connects.
let scanning = false, picking = false, pickerScanSeq = 0;
let pickerOpening = false;   // F340 review: true from openPicker's first await to its end, so a second start is refused
// F258 (bench 2026-09-18): the picker's list lives in `gunpicker.js` — ranking, first-seen order and
// the "has anything visible changed" flag. Nothing in this file sorts or paints from a scan hit.
const pacer = new ScanPacer();   // app 0.4.2: picker scan starts are debounced; automatic ones back off
const picker = new GunPicker({ coalesceMs: COALESCE_MS });   // game day 2026-09-19: a flood of repeat hits is coalesced
let paintTimer = null;
// F340 (bench 2026-09-24, the grey Pixel 5 on Android 11): with Location services off the scan found nothing and
// the picker said "No guns found". `androidSdk` comes from Device.getInfo() at boot; null (web, iOS, an old plugin)
// means the check never runs. The check itself is location.js, shared with the stage (demo.js).
let androidSdk = null;
const runLocationCheck = locationCheck({ platform: platformName, sdk: () => androidSdk, probe: () => link.isLocationEnabled(), hud, log });
async function checkLocation() {
  const was = hud.locationOn;
  const r = await runLocationCheck();
  if (r.blocked) hud.setScan([]);   // the picker shows the Location message, never a stale list
  if (hud.locationOn !== was) {
    log(r.blocked ? 'location services are off: Android 11 and older scan nothing, showing TURN ON LOCATION' : 'location services back on', r.blocked ? 'le' : 'lk');
    scheduleRender();
  }
  return r;
}
/** F340: re-checks Location while the picker is on screen with nothing listed (every LOCATION_POLL_MS) and on the
 *  App `resume` event, so a player who turned Location on in Settings comes back to a running scan. Android 11
 *  and older only; a no-op everywhere else. */
const LOCATION_POLL_MS = 3000;
let locationTicking = false;
async function locationTick() {
  if (locationTicking) return;
  if (!locationTickDue({ native: isNative(), platform: platformName(), sdk: androidSdk, phase: engine.phase, connected: link.connected, picking,
    connecting: !!hud.connecting, bluetoothOn: hud.bluetoothOn, locationOn: hud.locationOn, hasGuns: hud.scan.some(d => !d.other) })) return;
  locationTicking = true;
  try {
    const r = await checkLocation();
    if (r.blocked && scanning) { scanning = false; pickerScanSeq++; stopPickerPaint(); hud.setScan([]); link.stopScan().catch(() => {}); scheduleRender(); }
    else if (r.cleared) {
      // F340 review M1: a remembered gun (an app restart mid-match) rejoins by name, as boot does. The picker open is
      // a plain one, not `auto`: it resets the pacer's back-off on purpose, since the player just fixed the cause.
      const next = afterLocationOn({ rememberedGun: !!engine.gun, connected: link.connected });
      if (next === 'rejoin') rejoinGun().catch(e => log('rejoin after location on: ' + (e && e.message || e), 'le'));
      else if (next === 'picker') openPicker().catch(e => log('scan after location on: ' + (e && e.message || e), 'le'));
    }
  } finally { locationTicking = false; }
}
/** Paints the picker at PAINT_MS, and only when something a player would see actually changed. A scan
 *  hit itself never paints: on the bench the list churned so fast that no tap and no scroll landed. */
function startPickerPaint() {
  stopPickerPaint();
  paintTimer = setInterval(() => {
    picker.setAssigned(assignedGun());   // MC can bind while the picker is open: adopt its gun_id when it lands
    if (!picker.dirty) return;
    hud.setScan(picker.list()); scheduleRender();
  }, PAINT_MS);
}
function stopPickerPaint() { if (paintTimer) clearInterval(paintTimer); paintTimer = null; }
/** The gun this phone is meant to carry: MC's own `player.gun_id` first, then the gun this phone last
 *  linked. Both are persisted with the session, so a rejoin knows the answer before the scan opens; a
 *  phone that has never been kitted has neither, and the list falls back to ranking by service UUID. */
function assignedGun() {
  return (engine.player && engine.player.gun_id) || (engine.gun && engine.gun.name) || null;
}
/** Opens the gun picker's scan. `auto`: nothing on screen was tapped (boot, Bluetooth back on, the
 *  rejoin fallback), so the start is paced by `pacer`'s back-off. A tap resets that back-off. */
async function openPicker({ auto = false } = {}) {
    if (picking) return;
    if (pickerOpening) return;
    pickerOpening = true; try {
    if (!pacer.allow({ auto, open: scanning && link.scanning })) { log(auto ? 'gun scan: automatic reopen held back (back-off)' : 'gun scan already running', 'li'); return; }
    if (hud.connecting) { hud.setConnecting(null); scheduleRender(); }   // SCAN AGAIN after a failed connect
    // F211: check the adapter BEFORE opening the radio — starting a scan with Bluetooth off just sits
    // there silently (docs/archive/game-test-2026-09-13.md C2). `watchEnabled` (boot, below) re-runs this the moment
    // Bluetooth comes back on, so the operator never has to tap SET MY GUN a second time.
    if (!setBluetoothOn(await link.isEnabled())) { hud.setScan([]); scheduleRender(); return; }
    if (picking || link.connected) return;   // re-check: isEnabled() waited in the plugin queue behind a connect
    if ((await checkLocation()).blocked || picking || link.connected) return;   // F340: Android <= 11, Location off; locationTick resumes
    // Review 2026-09-19: a background reconnect loop (a remembered gun that is off) also holds the radio --
    // `link.scan()` throws "a gun connect is in flight" and the picker showed "No guns found" with no scan
    // ever having run. End that loop first, the smallest safe option: SET MY GUN is meant to override it.
    // F293 round 2: also between dials (a headset settle wait), or the loop dials again under the picker's scan.
    if (link.connecting || link._reconnecting) { log('gun scan: ending the background reconnect so the picker can use the radio', 'li'); await link.disconnect(); }
    scanning = true;       // claim the radio first, so no beacon tick reopens its scan while this one stops it
    try {
      await stopAnyScan();   // tap = (re)start a fresh scan, never leave the picker idle (bench 2026-08-25); the beacon watch yields to the picker
      if (picking || link.connected) { scanning = false; return; }
      pacer.started({ auto });
      picker.clear(); picker.setAssigned(assignedGun());
      hud.setScan([]); hud.setScanOther(false); scheduleRender();
      startPickerPaint();
      // The scan callback RECORDS ONLY. `picker.observe` sorts nothing, and the timer above paints.
      // Nameless adverts are kept: on Android a tagger's name and its service UUID ride in different
      // packets, so a nameless hit that carries the Nordic UART service is still a gun.
      await link.scan(d => picker.observe(d));
      // Game day 2026-09-19: the scan is bounded. With nothing picked it stops after PICKER_SCAN_MS; the
      // list keeps its rows, says no scan is running, and SCAN AGAIN (this same handler) starts a new one.
      const seq = ++pickerScanSeq;
      setTimeout(() => {
        if (seq !== pickerScanSeq || !scanning || picking || link.connected) return;
        scanning = false; stopPickerPaint(); hud.setScan(picker.list()); scheduleRender();
        link.stopScan().catch(() => {});
        log('gun scan stopped after ' + PICKER_SCAN_MS / 1000 + ' s; tap SCAN AGAIN to look again', 'li');
      }, PICKER_SCAN_MS);
    } catch (e) { scanning = false; stopPickerPaint(); log('scan: ' + (e && e.message || e), 'le'); }
    } finally { pickerOpening = false; }
}
Object.assign(hud.h, {
  onSetGun: () => openPicker(),
  // F202: SET MY GUN is also available from the diagnostic panel while no match is running. Clear the
  // remembered engine gun before scanning, otherwise the old saved blob keeps winning the picker ranking.
  onChangeGun: async () => {
    if (picking || !['idle', 'connected'].includes(engine.phase)) {
      log(`change tagger ignored — phase is ${engine.phase}`, 'li');
      return;
    }
    try {
      if (hud.diag.classList.contains('open')) hud.toggleDiag(); else hud.sig = null;
      await link.disconnect();
      engine.forgetGun();
      await openPicker();
    } catch (e) {
      log('change tagger: ' + (e && e.message || e), 'le');
      if (!hud.diag.classList.contains('open')) hud.toggleDiag();
      scheduleRender();
    }
  },
  onScanAgain: () => hud.h.onSetGun(),   // game day 2026-09-19: SCAN AGAIN on an empty gun list
  // F258: the fold over everything the picker could not rank as a tagger.
  onScanOther: () => { hud.setScanOther(!hud.scanOther); scheduleRender(); },
  // F211: Android only (the plugin has no iOS equivalent — Apple gives apps no Bluetooth toggle).
  // `watchEnabled` (boot, below) notices the change and re-opens the picker; no need to poll here.
  onEnableBluetooth: async () => { const ok = await link.requestEnable(); if (!ok) log('this phone/build has no Bluetooth enable prompt — use BLUETOOTH SETTINGS', 'li'); },
  // F340: Android only. `locationTick` notices Location coming on (resume, or the poll) and starts the scan.
  onOpenLocationSettings: async () => { const ok = await link.openLocationSettings(); log(ok ? 'opened Location settings' : 'this phone/build has no Location settings shortcut', 'li'); },
  onOpenBluetoothSettings: async () => { const ok = await link.openBluetoothSettings(); if (!ok) log('this phone/build has no Bluetooth settings shortcut', 'li'); },
  // F258 (bench 2026-09-18): picking a gun froze the screen for about three seconds before the tagger
  // said "phone connected" — the scan was still running across the connect and contending with it on
  // the plugin's one native queue. The order is now explicit and every step is awaited: stop painting,
  // stop the scan, THEN connect. `scanning` stays true for the whole connect, so the 1 Hz beacon tick
  // (scanwatch.js) cannot open its own scan underneath it; the `finally` hands the radio back.
  onPick: async deviceId => {
    const d = picker.get(deviceId); if (!d || picking) return;
    picking = true; const name = d.name || deviceId;
    // App 0.4.2 (field 2026-09-19): the rows go now, and a "Connecting to <gun>" block takes their place
    // until the link is up or the connect gives up. The screen is never an empty list during a connect.
    hud.setScan([]); hud.setConnecting({ name, attempt: 1, of: 5, failed: false }); scheduleRender();
    stopPickerPaint();
    log(`connecting to ${name}…`);
    let failed = false, notJoined = false;
    try {
      await link.stopScan();
      // `connect` waits for the stop to complete plus SCAN_SETTLE_MS before its first attempt (brxlink.js)
      // `of: null` once unbounded() -- never a stale "Retrying (7 of 5)…" (review 2026-09-19)
      const hs = () => (link.headsetJoin ? link.headsetJoin.state : null);
      const up = await link.connect(deviceId, d.name, { onAttempt: (i, of) => { hud.setConnecting({ name, attempt: i, of: link.unbounded() ? null : of, failed: false, headset: hs() }); scheduleRender(); } });
      // F293 polish (H1): a pick that ended at the headset cap still chose this gun (BrxLink keeps it for RECONNECT NOW)
      if ((up !== false || link.deviceId === deviceId) && settings.mcUrl && !transport) connectMc(settings.mcUrl);
      if (up === false && link.deviceId === deviceId && hs() === 'not_joined') notJoined = true;
    }
    catch (e) { failed = true; log('connect failed: ' + (e && e.message || e), 'le'); }
    finally { picking = false; scanning = false; }
    // a failed connect keeps the gun's name on screen with a plain message and SCAN AGAIN (onScanAgain)
    hud.setConnecting(failed ? { name, attempt: 5, of: 5, failed: true } : notJoined ? { name, failed: true, headset: 'not_joined' } : null);
    scheduleRender();
  },
  onUtility: () => switchRole('utility'),   // the HUD's way into utility mode (brx-hud adds the control; 7 taps on the stage also work)
  // F-4 (2026-09-13): `engine.setReady` is the one place that knows when a ready tap is legal (kitted,
  // or lobby once the kit has closed) — this used to re-type "kitted only" here too, which is exactly
  // what left a lobby READY UP tap doing nothing once the button existed to tap.
  onReady: () => { if (engine.setReady(!engine.ready)) haptic('tap'); },
  // A10 self-serve kitting (docs/spec/loadout.md §4.5): slot plates → LOADOUT browser → tap-to-equip / TRY IT / DONE
  // Tony 2026-11-22: the VOICE row on the KIT screen. A step picks the next voice; the name plays another line of the same one.
  onVoiceStep: dir => { if (engine.stepVoice(Number(dir))) haptic('tap'); },
  onVoiceGrid: () => { if (!engine.canPickVoice()) return; hud.vg = true; hud.sig = null; scheduleRender(); haptic('tap'); },
  onVoicePick: id => { if (engine.requestVoice(id)) haptic('tap'); },   // the current voice again plays another line
  onVoiceGridDone: () => { hud.vg = false; hud.sig = null; scheduleRender(); haptic('tap'); },
  onOpenLoadout: slot => { if (!engine.canPick(slot)) return; hud.lo.tab = slot; hud.lo.focus = null; hud.lo.filter = 'weapons'; hud.lo.confirm = null; engine.browse(true); haptic('tap'); },
  // A26: leaving a rack COMMITS the pick sitting in its debounce window — the same rule as CLOSE and READY UP.
  // Without this, tapping a weapon and switching tab inside 400 ms dropped the pick on the floor (review 2026-09-12).
  onLoTab: slot => { if (!engine.canPick(slot)) return; engine.commitPick('tab switch'); hud.lo.tab = slot === 'secondary' ? 'secondary' : slot === 'perk' ? 'perk' : 'primary'; hud.lo.focus = null; hud.lo.confirm = null; hud.sig = null; scheduleRender(); },
  onLoFilter: f => { hud.lo.filter = f === 'perks' ? 'perks' : 'weapons'; hud.lo.focus = null; hud.sig = null; scheduleRender(); },
  onLoNone: slot => { hud.lo.confirm = null; engine.requestLoadout(slot === 'perk' ? 'perk' : 'secondary', 'none'); haptic('tap'); },
  // A14: a pick that would knock the other slot out (Easy Reload vs a second weapon) needs a second tap on the same row
  onPickItem: key => { const i = String(key || '').indexOf(':'); if (i < 0) return; const kind = key.slice(0, i), id = key.slice(i + 1); hud.lo.focus = key;
    const drop = engine.conflictFor(hud.lo.tab, kind, id);
    if (drop) {
      const hostOnly = drop.slot === 'accessibility';
      const confirmed = hud.lo.confirm && hud.lo.confirm.key === key && hud.lo.confirm.tab === hud.lo.tab;
      if (confirmed && hostOnly) {
        // Easy Reload is a host-set override; sending the same request again is
        // guaranteed to be rejected until the host changes the kit.
        scheduleRender(); haptic('tap'); return;
      }
      if (!confirmed) {
        const row = kind === 'perk' ? engine.perkRow(id) : engine.weaponRow(id); const nm = (row && row.name) || id;
        hud.lo.confirm = { tab: hud.lo.tab, key, drop, text: hostOnly
          ? `${nm} needs the ALT button — ask the host to remove ${drop.name} first`
          : kind === 'perk' ? `${nm} takes the ALT button — drops your ${drop.name}` : `${nm} needs the ALT button to switch — drops ${drop.name}` };
        hud.sig = null; scheduleRender(); haptic('tap'); return;
      }
    }
    hud.lo.confirm = null;
    if (engine.requestLoadout(hud.lo.tab, kind, id, false)) haptic('tap'); else scheduleRender(); },
  onTryIt: () => { const st = engine.state(); const tab = hud.lo.tab; if (tab === 'perk') return; const rows = hud._loRows(st, tab); const eq = st.loadout[tab];
    const key = (hud.lo.focus && rows.some(r => r.key === hud.lo.focus)) ? hud.lo.focus : (eq && eq.kind === 'weapon' ? 'weapon:' + eq.weapon_id : (rows[0] && rows[0].key));
    if (!key || !key.startsWith('weapon:')) return; hud.lo.confirm = null; if (engine.requestLoadout(tab, 'weapon', key.slice(7), true)) haptic('tap'); },
  onLoDone: () => { hud.lo.confirm = null; engine.browse(false); haptic('tap'); },
  // A26: REVIEW KIT ▸ is the rack's PRIMARY way out — the same close as CLOSE (the plates + READY UP are the review),
  // under its own action so a locator can name the primary control (the site gate's step 12j tripped on two `onLoDone`).
  onLoReview: () => { hud.lo.confirm = null; engine.browse(false); haptic('tap'); },
  // A10 §4.6: BRIEFING → BUILD MY KIT ▸ reveals the plates; BRIEFING on the KITTED screen reopens it
  onBriefDone: () => { engine.closeBriefing(); haptic('tap'); },
  onBriefing: () => { engine.openBriefing(); haptic('tap'); },
  onTryDone: () => { engine.dismissTryout(); haptic('tap'); },
  onSetUrl: () => {
    const el = $('mcurl'); const v = el && el.value.trim(); if (!v) return;
    const n = normaliseMcUrl(v);
    if (n.refused !== undefined) { log(`MC address refused (${n.refused}): ${v.slice(0, 60)}`, 'le'); return; }
    noteJoinUrl(n.url);
    const j = parseMcJoin(v);
    // a join code replaces the held pub/secret (null clears); a bare address keeps them (the mandatory floor, §5)
    if (j) connectMc(n.url, true, { pub: n.join.pub || null, secret: n.join.secret || null, user: true });
    else connectMc(n.url, true, { ...n.join, user: true });
  },
  onToggleWebDebug: () => {
    webDebug.toggle().then(on => { log(on === 'unsupported' ? 'WebView debugging is unsupported on this phone' : `WebView debugging ${on ? 'ON' : 'OFF'} (stored on this phone)`, 'lk'); scheduleRender(); })
      .catch(e => log('WebView debugging switch failed: ' + (e && e.message || e), 'le'));
  },
  onToggleNight: () => { engine.setNight(!engine.night); hud.sig = null; scheduleRender(); },   // the header ☾/☀ and the diag NIGHT button
  onToggleMcPill: () => { hud.mcPill = !hud.mcPill; scheduleRender(); },   // live: show/hide the out-of-range detail (review #32)
  onCloseDiag: () => hud.toggleDiag(),
  // A link that is down: cut the backoff short. A link the app believes is up: really cycle it (playtest
  // 2026-09-13, RELINK GUN did nothing there). The relink path re-writes the head only where that is safe.
  // HEADSET OFF? RECONNECT NOW: start the flap backoff again and dial at once (a link that is up is left alone).
  // F293: it also ends HEADSET NOT JOINED and starts the 60 s headset cap again.
  onReconnectNow: () => { link.resetFlap(); engine.setGunFlapping(null); link.resetHeadset(); engine.setHeadsetJoin(link.headsetJoin); if (link.deviceId && !link.connected) link.retryNow(); },
  onReconnectGun: () => { if (link.deviceId) link.relink().catch(e => log('relink: ' + (e && e.message || e), 'le')); },
  onReconnectMc: () => {
    const url = settings.mcUrl || lastMcUrl;
    // with neither a remembered nor a discovered target there is nothing to dial, and a button that
    // silently does nothing reads as "the app is broken" (review 2026-09-01)
    if (!url) { log('NO MISSION CONTROL YET — SCAN THE JOIN QR ON THE MC SCREEN', 'le'); return; }
    connectMc(url, !!settings.mcUrl);
  },
  // F699: Android's Internet panel; a tap on the field Wi-Fi there clears the block a weak-signal drop set
  onConnectSync: () => { runConnectSync(); },
  onScanQr: () => { scanQrForMc().catch(e => log('QR scan failed: ' + e.message, 'le')); },
  // The LAN sweep's hit is a SUGGESTION, never a join (review pass 1, security): any host on the subnet
  // can accept a websocket upgrade on the node port, and a phone that dials one on its own has handed a
  // squatter its hello. The player taps this; the address is still treated as untrusted on the wire.
  onJoinDiscovered: () => {
    const d = offers.take(); if (!d || !d.url) return;   // p143: an out-of-date row goes, and dials nothing
    hud.discovered = null; haptic('tap');
    log(`joining the Mission Control ${d.source === 'mdns' ? 'advertised on' : 'found on'} the LAN: ${d.url}`, 'lk');
    noteJoinUrl(d.url);
    // `false`: not shown as the explicit target and never written to settings by this call — if it IS
    // Mission Control it will welcome us, and the `bound` branch remembers it then. `trusted:false`
    // keeps the node_key and the join secret off the hello until that happens.
    connectMc(d.url, false, { trusted: false, user: true });
  },
  onEndOk: () => { engine.ackEnd(); },
  // onPanic removed 2026-08-26: a player-side panic only safes THIS gun and knocks the player out until a
  // re-push — a mishit mid-game ruins their match. Fleet safety = MC's PANIC + the physical power switch.
  onShareLog: async () => {
    // The MANUAL route (A25: background sync never replaces it). It sends the WHOLE ring, not the
    // tail — the operator tapped it because they want this phone's log now — and it ignores the
    // ARMED/LIVE gate for the same reason. `logSnapshot` is the one shared builder.
    const snap = logSnapshot(0);
    // 1. queue the log to MC over the wire (log_offer + chunked log_data — the contract's log path)
    try {
      if (transport && transport.state === 'bound') {
        // The SAME cut the background sync uses. It was a bare `46 * 1024` here and
        // `MAX_LOG_CHUNK_BYTES - 2048` there: two numbers that have to agree, with nothing making them.
        const chunks = chunkByBytes(snap.text, DEFAULT_CHUNK_BYTES);
        const bytes = new TextEncoder().encode(snap.text).length;
        // report() returns false when the socket is closing but `state` has not flipped yet, and
        // these frames do NOT go through the retry ring — so an unchecked send is a log that
        // silently never arrives while the HUD says it did (review 2026-09-01).
        let sent = transport.report('log_offer', { bytes, lines: snap.lines, from: 0, reason: 'manual' }) !== false;
        logsync.noteOffer();   // F157 review: MC's `offer` reply to this manual offer is its echo too
        for (let i = 0; i < chunks.length; i++) {
          if (transport.report('log_data', { seq: i, chunk: chunks[i], last: i === chunks.length - 1 }) === false) sent = false;
        }
        if (!sent) throw new Error('the socket refused part of the log');
        logsync.markUploaded(snap.through);   // the background pull now has nothing to re-send
        log(`log sent to MC — ${bytes} bytes, ${snap.frames} BLE frames ✓`, 'lk');
        return;                       // delivered: nothing to copy, nothing for the operator to do
      }
    } catch (e) { log('log→MC: ' + (e && e.message || e), 'le'); }
    // Fallback ONLY when MC could not take it. Tony, 2026-09-01: "get rid of the copy paste
    // fallback. just show that it successfully sent to MC" — a share sheet full of raw log after a
    // SUCCESSFUL upload reads as "it didn't work", and in the field nobody pastes it anywhere.
    log('MC unreachable — offering the log locally instead', 'le');
    const text = snap.text;
    try { if (plugins.share) await plugins.share.share({ title: 'BRX node log', text }); else await navigator.clipboard.writeText(text); log('log shared/copied', 'lk'); }
    catch (e) { log('share: ' + (e && e.message || e), 'le'); }
  },
  onDemo: () => { location.search = '?demo'; },
  onHaptic: k => haptic(k),
});
async function rejoinGun() {
  const want = engine.gun && engine.gun.name; if (!want) return;
  // F293: say "match in progress" only when one is (the phase restores as IDLE until the relink, so read the pending one)
  const p = engine.phase !== 'idle' ? engine.phase : engine._pendingPhase;
  log(p === 'armed' || p === 'live' ? `match in progress — reconnecting to ${want}…` : `reconnecting to your gun ${want}…`, 'lk');
  let done = false;
  scanning = true;   // claim the radio before the first await (the beacon watch yields to it)
  await stopAnyScan();
  await link.scan(async d => {
    if (done || !d.name || d.name !== want || isHeadset(d.name)) return;   // the remembered gun, by its advertised name; never the IR headset
    done = true;
    // F258: the same order the picker keeps — stop the scan, THEN connect, and hold the radio claim
    // (`scanning`) until the connect settles, so the beacon watch cannot open a scan across it.
    try {
      await link.stopScan();
      await link.connect(d.deviceId, d.name);
      if (settings.mcUrl && !transport) connectMc(settings.mcUrl);
    }
    catch (e) { log('rejoin connect: ' + (e && e.message || e), 'le'); }
    finally { scanning = false; }
    scheduleRender();
  }).catch(e => { scanning = false; throw e; });
  // If the remembered gun never appears, don't leave this scan running forever (battery + it blocks the
  // beacon watch): fall back to the normal picker, which restarts a fresh scan the operator can choose from.
  setTimeout(() => { if (!done && !link.connected) { done = true; log('remembered gun not seen — opening the picker', 'li'); openPicker({ auto: true }).catch(() => {}); } }, 12000);
}

// ---------- render loop ----------
let renderQueued = false;
const DEMO = new URLSearchParams(location.search).has('demo');
function scheduleRender() { if (renderQueued) return; renderQueued = true; requestAnimationFrame(() => { renderQueued = false; renderNow(); }); }
function renderNow() {
  const st = engine.state();
  if (!DEMO) hud.scanActive = scanning && !picking;   // game day 2026-09-19: the picker says whether a scan really runs (the stage sets its own)
  hud.render(st);
  hud.setDiag({
    preflight, link: { app: APP_VER, platform: platformName(), log: logsync.state(), deviceId: link.deviceId, connected: link.connected, relinking: link.relinking, retries: link.retries, mc: transport ? transport.state : 'none', mc_url: settings.mcUrl, node_id: transport ? transport.nodeId : '—', reach: transport ? transport.reach : null, pub: transport ? transport.pub : null },
    engine: { phase: st.phase, alive: st.alive, hp: st.hp, armor: st.armor, ammo: st.ammo, reserve: st.reserve, shots: st.shots, deaths: st.deaths, match_id: st.matchId, player_num: st.playerNum, latch: engine.latch ? `${engine.latch.shooter_num}/${engine.latch.shooter_team}` : '—', resync: st.resync ? st.resync.step : '—' },
    timings: { offset_ms: transport ? Math.round(transport.clock.offset || 0) : 0, synced: st.synced, queue: transport ? transport.ring.pending().length : 0, t_minus_ms: st.tMinusMs, clock_ms: st.clockMs },
    frames: link.frames.slice(-14), log: logLines.slice(-30),
    stations: presence.stations().map(stationView),
    webDebug: webDebug.forced ? 'forced' : webDebug.state,
  });
}
setInterval(() => { presenceTick(); engine.tick(); syncPlayerAdvert().catch(() => {}); scheduleRender(); }, 250);
setInterval(refreshPreflight, 5000);
// QA-15 (2026-09-23): the stage has no transport, so this read "never bound" and every stage result said OUT OF RANGE
// under a result MC had just delivered. On a phone a result only arrives over a bound transport, and the engine's
// wsState follows transport.onState, so the stage reads the engine's link instead: it predicts the phone again.
// F428: debounces `hud.sync.bound` across BOUND_DEBOUNCE_POLLS polls, so a brief REAL MC drop does not
// rebuild the idle screen. Only the real-transport reading is debounced -- the stage/demo reading just
// above (QA-15) mirrors the engine's own scripted `wsState` one-to-one on purpose: a stage scenario's
// transitions are deterministic and screen-truth asserts against them land within a couple of seconds,
// which the debounce would otherwise blow straight through.
let _boundRun = null;
// Phone sync track (hud/synctrack.js): the facts it needs beyond bound/pending. `pendingChangedAt` moves whenever the
// unsent count changes, so a count that sits still for SYNC_STUCK_MS reads as stuck.
let _syncPending = null, _syncChangedAt = Date.now(), _syncBound = false, _syncBoundAt = 0, _syncUnboundAt = 0;
// The whistle on THIS clock (Date.now, as drainedAt, pendingChangedAt and boundAt are): engine.endedAt is on MC's synced
// clock, so it is moved across once, by the offset at the first poll that sees the end, and a later resync cannot move it.
let _syncEndKey = null, _syncWhistleAt = 0;
setInterval(() => { try {
  let bound, pending, drainedAt = 0, connType = null, reach = null;
  if (DEMO && !transport) {
    bound = engine.state().wsState === 'bound'; pending = 0; drainedAt = bound ? Date.now() : 0;   // a bound stage has delivered
    const o = typeof window !== 'undefined' && window.brxDemoSync;   // a stage that shows another sync state (demo.js)
    if (o) ({ bound = bound, pending = pending, drainedAt = drainedAt, connType = connType, reach = reach } = o);
  } else {
    _boundRun = debounceBound(_boundRun, !!transport && transport.state === 'bound');
    bound = _boundRun.committed;
    pending = transport && transport.ring ? transport.ring.size : 0;
    if (transport) ({ drainedAt, connectionType: connType, reach } = transport);
  }
  if (pending !== _syncPending) { _syncPending = pending; _syncChangedAt = Date.now(); }
  if (bound && !_syncBound) _syncBoundAt = Date.now();
  if (!bound && _syncBound) _syncUnboundAt = Date.now();
  const es = engine.state(), endKey = es.ended ? `${es.matchId}/${es.endedAt}` : null;
  if (endKey !== _syncEndKey) { _syncEndKey = endKey; _syncWhistleAt = es.ended ? Date.now() - Math.max(0, engine.now() - es.endedAt) : 0; }
  _syncBound = bound;
  const o = DEMO && typeof window !== 'undefined' && window.brxDemoSync;
  hud.sync = { bound, pending, drainedAt, connType, reach, pendingChangedAt: o && o.pendingChangedAt != null ? o.pendingChangedAt : _syncChangedAt,
    boundAt: o && o.boundAt != null ? o.boundAt : _syncBoundAt,
    unboundAt: o && o.unboundAt != null ? o.unboundAt : _syncUnboundAt, whistleAt: _syncWhistleAt };
  // A81: once MC has this phone's post-whistle report (the track's RECEIVED), MC NOT REACHED would be false
  if (es.ended && drainedAt && drainedAt >= (_syncWhistleAt || es.endedAt) && !(pending > 0)) engine.markReached();
  // F595: from the end until the result is in, the transport beats as soon as its ring is empty and redials on a 2 s cap
  if (transport) transport.setUrgent(syncUrgent(es, engine.now()));
  if (transport) hud.sessionId = transport.sessionId || null;
} catch (_) { /* ignore */ } }, 1000);   // never joined → stays null (OVERALL); the harness may set it

// F563 review: a reconnect loop that rested in the lobby starts again the moment a match arms, so a gun switched on
// during the match relinks with no tap.
let lastPhase = null;
function matchPhaseWake() {
  const ph = engine && engine.phase, was = lastPhase; lastPhase = ph;
  if ((ph === 'armed' || ph === 'live') && was !== 'armed' && was !== 'live') link.resumeReconnect(`match ${ph}`);
}

// ---------- app lifecycle (§3.11) ----------
function onForeground(fg) {
  preflight.foreground = fg; preflight.screen_on = fg;
  if (transport) { transport.setPreflight(preflight); if (!fg) transport.status(engine.statusBody(preflight)); }   // one immediate status on background (§3.11)
  if (fg) { engine.resume(); keepAwake(true); link.resumeReconnect('app resumed'); }   // F563: a resting loop starts again
}
document.addEventListener('visibilitychange', () => onForeground(document.visibilityState !== 'hidden'));
/** F153c: the network came back. Android fires the Capacitor `networkStatusChange` AND the webview's
 *  `online` for the same transition, and two kicks abort each other's dial and reset the backoff twice —
 *  a flapping radio would then never back off at all. One entry point, coalesced to 1 s (review pass 1). */
let lastKick = null;   // F563: the last kick that dialled, {at, why}
function kickDial(why) {
  const now = Date.now();
  if (kickHeld(why, now, lastKick)) return false;   // the same transition reaching us twice; F563: cellular waits 30 s
  if (transport) { if (transport.dialNow()) { lastKick = { at: now, why }; log(`network back (${why}) — dialling Mission Control now`, 'li'); } return true; }
  if (settings.mcUrl) { lastKick = { at: now, why }; log(`network back (${why}) — connecting: ${settings.mcUrl}`, 'lk'); connectMc(settings.mcUrl); return true; }
  return false;
}
window.addEventListener('online', () => kickDial('online'));
window.addEventListener('pageshow', () => engine.resume());

// ---------- MC auto-discovery (mDNS _openbrx._tcp — MC advertises, we watch) ----------
function startDiscovery() {
  if (!plugins.zeroconf || !isNative()) return;
  mcLink.watch(plugins.zeroconf, (url, startedAt) => { noteJoinUrl(url); suggestMc(url, 'mdns', startedAt); },
    (e, phase) => log(`discovery${phase === 'discovery' ? '' : ' ' + phase}: ` + (e && e.message || e), 'li'));
}

/** An address the PLAYER never named: a sweep hit or an mDNS advert.
 *  Review pass 2: mDNS used to auto-join with full credentials, and advertising `_openbrx._tcp` on the
 *  field Wi-Fi is easier than answering a port sweep: the phone handed its A8.2 takeover key and the
 *  A28.2 join secret to whoever answered first. A60 (Tony 2026-09-24: "lets auto connect when we can")
 *  brings the no-tap join back ONLY as a verify dial: no node_key, no secret, no utility proof, and
 *  nothing processed until the host proves it is the MC install this phone trusted. Everything else is
 *  the one-tap JOIN row, with a line that says why (`offerMc`). The policy is autojoin.js. */
function suggestMc(foundUrl, source, startedAt) {
  if (!foundUrl) return;
  let url = foundUrl;
  const live = transport && !transport.closed ? transport : null;
  const d = mcLink.found(url, source, { hasTrustKey: holdsTrustKey(), remembered: settings.mcUrl || null }, startedAt);
  if (d.do === 'ignore') return;
  if (d.url) url = d.url;   // F659: with several MCs in view, the pick (last-good, else newest) is the one to dial or offer
  // F346 (d): the discovery window is still open. Ask again when it closes; a second MC seen by then
  // turns this into the "several" row instead of a join.
  if (d.do === 'wait') {
    if (!firstContactTimer) firstContactTimer = setTimeout(() => { firstContactTimer = null; suggestMc(foundUrl, source, startedAt); }, d.ms || 0);
    return;
  }
  // F346 (d), Tony 2026-09-25: a never-joined phone (no trust key, no remembered address) that sees ONE MC
  // joins it with no tap (trust on first use). The dial is untrusted: no node_key, no join secret, no
  // utility proof on the hello, but `mc_enroll` + nonce, so that MC issues this phone its trust key.
  if (d.do === 'join') {
    log(`MISSION CONTROL FOUND AT ${hostOf(url)} — the only one on this network, joining (no tap needed)`, 'lk');
    noteJoinUrl(url);
    connectMc(url, false, { trusted: false, firstContact: true, source });
    return;
  }
  // The remembered MC answered discovery: its own dial is waiting out a backoff, so start it now.
  if (d.do === 'kick') {
    if (live && live.url && urlKey(live.url) === urlKey(url)) { if (live.state === 'offline') live.kick(); }
    else if (!live && settings.mcUrl) connectMc(settings.mcUrl);
    return;
  }
  // A60: exactly one candidate and a trust key: dial it with no tap. It must prove it is our MC before
  // the transport processes anything, and it gets no node_key, no join secret and no utility proof.
  if (d.do === 'verify') {
    log(`MISSION CONTROL FOUND AT ${hostOf(url)} — checking it is yours (no tap needed if it is)`, 'lk');
    connectMc(url, false, { verify: true, source });
    return;
  }
  offerMc(url, source, d.reason || null, foundUrl);
}
/** The one-tap JOIN row (`hud.discovered`; `hud.h.onJoinDiscovered` dials it). Never dials anything.
 *  `reason` picks the row's text (autojoin.js `offerText`): why this one needs a tap.
 *  @param {string} url @param {string} source @param {import('./transport/autojoin.js').OfferReason|null} reason
 *  @param {string} [sighted] the address discovery named now, when it is not the one offered */
function offerMc(url, source, reason, sighted = url) {
  if (transport && transport.state === 'bound') return;                 // already home
  const cur = hud.discovered;
  // mDNS re-resolves constantly: an unchanged row stays, and "several" keeps the address it shows
  if (cur && cur.url === url && (cur.reason || null) === reason) { offers.seen(cur, sighted, cur); return; }
  const text = offerText(reason, url);
  hud.discovered = { url, at: Date.now(), source, reason, text };
  offers.seen(hud.discovered, sighted, cur);
  log(text || `MISSION CONTROL FOUND AT ${hostOf(url)} — tap JOIN`, 'lk');
  scheduleRender();
}

// In-app QR scanner: camera → jsQR → connect. No copy/paste, no native plugin (webview getUserMedia,
// same camera permission CAM mode already holds). Accepts ws:// text or any URL carrying ?ws=/#ws=.
async function scanQrForMc() {
  const ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;z-index:9999;background:#04060a;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:16px;padding:20px';
  const hint = document.createElement('div');
  hint.textContent = 'AIM AT THE QR ON THE MISSION CONTROL SCREEN';
  hint.setAttribute('role', 'status');
  hint.setAttribute('aria-live', 'polite');
  hint.style.cssText = 'color:#8fa3bd;font:600 11px ui-monospace,monospace;letter-spacing:.22em;text-align:center';
  const frame = document.createElement('div');
  frame.style.cssText = 'position:relative;width:min(78vw,340px);aspect-ratio:1;border:1px solid #2c3a4e;overflow:hidden';
  const video = document.createElement('video');
  video.setAttribute('playsinline', ''); video.muted = true;
  video.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;object-fit:cover';
  const reticle = document.createElement('div');
  reticle.style.cssText = 'position:absolute;inset:14%;border:2px solid rgba(255,201,71,.85);clip-path:polygon(0 0,22% 0,22% 6%,6% 6%,6% 22%,0 22%,0 0,100% 0,100% 22%,94% 22%,94% 6%,78% 6%,78% 0,100% 0,100% 100%,78% 100%,78% 94%,94% 94%,94% 78%,100% 78%,100% 100%,0 100%,0 78%,6% 78%,6% 94%,22% 94%,22% 100%,0 100%)';
  frame.append(video, reticle);
  const cancel = document.createElement('button');
  cancel.textContent = 'CANCEL';
  cancel.style.cssText = 'min-height:48px;padding:14px 40px;background:#131b26;color:#e8eef5;border:1px solid #2c3a4e;font:700 12px ui-monospace,monospace;letter-spacing:.24em';
  ov.append(hint, frame, cancel); document.body.appendChild(ov);
  let stream = null, raf = 0, done = false;
  let stop = () => { done = true; cancelAnimationFrame(raf); if (stream) stream.getTracks().forEach(t => t.stop()); ov.remove(); };
  const onHide = () => { if (document.hidden) stop(); };
  document.addEventListener('visibilitychange', onHide);
  const _stop = stop; stop = () => { document.removeEventListener('visibilitychange', onHide); _stop(); };
  cancel.onclick = () => stop();
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    video.srcObject = stream; await video.play();
  } catch (e) { stop(); log('camera unavailable: ' + e.message, 'le'); return; }
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  let lastRejected = null;
  const tick = () => {
    if (done) return;
    if (video.videoWidth) {
      canvas.width = video.videoWidth; canvas.height = video.videoHeight;
      ctx.drawImage(video, 0, 0);
      const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const code = jsQR(img.data, img.width, img.height, { inversionAttempts: 'attemptBoth' });
      const join = code && code.data ? parseMcJoin(code.data) : null;
      if (join) { stop(); log('QR scanned — connecting: ' + join.url, 'lk'); noteJoinUrl(join.url); connectMc(join.url, true, { pub: join.pub, secret: join.secret, user: true }); return; }
      // A code the camera READ but that is not an MC join code used to look identical to reading
      // nothing at all — the operator kept aiming at a Wi-Fi or URL QR wondering why (deferred low).
      if (code && code.data && code.data !== lastRejected) {
        lastRejected = code.data;
        hint.textContent = 'THAT IS NOT A MISSION CONTROL CODE — SCAN THE ONE ON THE MC SCREEN';
        hint.style.color = '#ff5252';
      }
    }
    raf = requestAnimationFrame(tick);
  };
  tick();
}

// Fallback discovery: mDNS can die on AP-isolated/multicast-filtered routers — sweep the likely /24s for
// MC's NODE SOCKET and, if one answers the websocket upgrade, join it.
//
// F139 (field 2026-09-12): this used to fetch `http://<ip>:8765/api/state`, which Android blocks as Mixed
// Content from the app's https origin — every request, every time, so the sweep had never worked on a
// phone. It also took its subnet from the REMEMBERED address. Both live in transport/discover.js now,
// where they are testable; this is the app's half: where the inputs come from, and what to do with a hit.
// CONNECT AND SYNC (field 2026-12-06): the post-game button. One run at a time; a tap while it runs does nothing. The
// end state (SYNCED, or the failed step) stays on the button for CS_SHOW_MS, then the button follows the sync track.
const CS_SHOW_MS = 6000;
let _csRunning = false, _csClear = null;
function setCs(cs) { hud.cs = cs; hud.sig = null; scheduleRender(); }
async function runConnectSync() {
  if (_csRunning) return;
  _csRunning = true;
  if (_csClear) { clearTimeout(_csClear); _csClear = null; }
  try {
    const end = await connectAndSync({
      android: platformName() === 'android',
      fieldWifi: () => (transport && transport.fieldWifi) || null,
      wifiInfo: () => nativeWifiInfo(),
      joinWifi: fw => joinFieldWifi({ ssid: fw.ssid, password: fw.password, timeoutMs: 30000 }),
      openPanel: () => openWifiPanel(),
      isBound: () => !!transport && transport.state === 'bound',
      // a specifier network is never the default one, so neither `online` nor Capacitor's status fires for it: read
      // the held Wi-Fi first (sweepForMc's online gate needs it), restart the dial ladder now, then sweep
      sweep: () => { refreshPreflight().catch(() => {}).then(() => { kickDial('connect and sync'); return sweepForMc(); }).catch(() => {}); },
      mcHost: () => { try { return settings.mcUrl ? new URL(settings.mcUrl).hostname : null; } catch (_) { return null; } },
      pending: () => (transport && transport.ring ? transport.ring.size : 0),
      synced: () => { const t = syncTrack(hud.sync, engine.state(), Date.now()); return !!t && t.stage === 'received'; },   // no track yet (no sync poll since a restart) is not proof
      now: () => Date.now(),
      sleep: ms => new Promise(r => setTimeout(r, ms)),
      log: line => log(line, 'li'),   // never the Wi-Fi password: connectsync.js logs steps and reasons only
    }, setCs);
    _csClear = setTimeout(() => { _csClear = null; setCs(null); }, end.stage === 'synced' ? CS_SHOW_MS : CS_SHOW_MS * 5);
  } catch (e) {
    log(`connect and sync: ${e && e.message || e}`, 'le'); setCs(null);
  } finally { _csRunning = false; }
}

/** p118: while unbound, look on the phone's own /24 again, at a slow pace and never in a match (mclink.js). */
function watchOwnSubnet() {
  const inMatch = () => engine.phase === 'armed' || engine.phase === 'live';
  mcLink.watchOwnSubnet({ isBound: () => !!(transport && transport.state === 'bound'),
    isIdle: () => !inMatch() && !picking,
    isOnline: () => _wifiHeld || !(typeof navigator !== 'undefined' && navigator.onLine === false),
    getNetworkStatus: async () => (await nativeWifiInfo()) || (plugins.network ? plugins.network.getStatus() : null),
    wsFactory, isPaused: () => (picking && 'gun connect') || (inMatch() && 'match'), log, onFound: suggestMc });
}

async function sweepForMc() {
  await mcLink.runSweep({ isBound: () => !!(transport && transport.state === 'bound'),
    // F696: a field Wi-Fi has no internet, and a WebView may then say offline: a held Wi-Fi still counts for a LAN sweep
    isOnline: () => _wifiHeld || !(typeof navigator !== 'undefined' && navigator.onLine === false),
    // F696: BrxNet's held Wi-Fi address puts the phone's own /24 first; off Android, Capacitor's status (no address)
    getNetworkStatus: async () => (await nativeWifiInfo()) || (plugins.network ? plugins.network.getStatus() : null),
    joinUrl: () => currentJoinUrl, remembered: () => settings.mcUrl, wsFactory, isPaused: () => picking && 'gun connect',
    log, onFound: suggestMc });
}

// ---------- boot ----------
(async () => {
  const params0 = new URLSearchParams(location.search);
  // First, before any await: the demo's exit must be there even if a plugin hangs.
  const cap = /** @type {any} */ (window).Capacitor;
  installDemoBar({ doc: document, loc: location, platform: cap?.getPlatform?.() || 'web', refit: () => hud.fit() });
  if (params0.has('melee_beep')) engine.setMeleeNotReady(params0.get('melee_beep'));   // F665: `?melee_beep=U55` picks another sound, `?melee_beep=` turns it off (N92 is the default)
  if (settings.role === 'utility' && !params0.has('demo') && !params0.has('gun') && !params0.has('hud')) { location.replace('utility.html'); return; }
  if (params0.has('splash') || (!engine.gun && !engine.start && !params0.has('demo') && !params0.has('gun') && !params0.has('hud'))) {
    // Nothing else asks for a first render before the 250 ms interval, and the splash waits for the wordmark. Rendered
    // directly, not through renderNow(): that reads the scan as stopped, and the picker has not started yet.
    if (!params0.has('demo')) hud.render(engine.state());
    bootSplash(document.getElementById('frame')).catch(e => log('splash: ' + (e && e.message || e), 'li'));
  }
  // 7 taps on the stage within 3 s, the LAST one HELD 1.5 s, while nothing is connected → utility mode
  // (a hidden door until the HUD grows a button). T2-B item 3: taps alone used to fire on an idle-stage
  // jostle (phone face-down in a bag/pocket can deliver several brief contacts); requiring a deliberate
  // hold on the final contact — see tapgate.js — means an accidental burst can no longer cross by itself.
  try {
    const stage = document.getElementById('frame') || document.body;
    installTapHoldDoor({ stage,
      // T2 review S6: re-test this at FIRE TIME too. A BLE link that completes during the hold must
      // not be torn down by entering utility mode; the installer calls `eligible` at both edges.
      eligible: () => engine.phase === 'idle' && !link.connected,
      activate: () => switchRole('utility'),
    });
  } catch (_) { /* ignore */ }
  await loadPlugins();
  await lockLandscape(); await keepAwake(true);
  try { if (plugins.app) plugins.app.addListener('appStateChange', ({ isActive }) => onForeground(!!isActive)); } catch (_) { /* ignore */ }
  // F340: the Android API level decides whether Location gates a scan. Read it before the first picker scan.
  try { if (plugins.device) { const i = await plugins.device.getInfo(); if (isNative()) setDeviceModel(i); /* F564: native only, the web shim's model is a user-agent guess */ if (i && typeof i.androidSDKVersion === 'number') androidSdk = i.androidSDKVersion; } } catch (e) { log('device info: ' + (e && e.message || e), 'le'); }
  try { if (plugins.app) plugins.app.addListener('resume', () => { locationTick().catch(e => log('location re-check: ' + (e && e.message || e), 'le')); }); } catch (e) { log('resume listener: ' + (e && e.message || e), 'li'); }
  setInterval(() => { locationTick().catch(e => log('location re-check: ' + (e && e.message || e), 'le')); }, LOCATION_POLL_MS);
  // F153c: the radio came back (mobile data restored, Wi-Fi rejoined, the hotspot came up). Whatever the
  // transport is sitting on was started while there was no route: a backoff counting down, or a dial
  // hanging on an address nothing could reach. Dial from the top of the ladder NOW. Field cost of not
  // doing this: mobile data came back mid-match and the node took ~3 minutes to reappear.
  try {
    if (plugins.network && plugins.network.addListener) {
      plugins.network.addListener('networkStatusChange', st => {
        const up = !!(st && st.connected);
        offers.networkChanged(st);   // p143
        log(`network ${up ? 'up' : 'down'} (${(st && st.connectionType) || '—'})`, 'li');
        if (transport) transport.setConnectionType(st && st.connectionType);   // F309: a switch is news at once
        if (!up) return;
        kickDial((st && st.connectionType) || 'network');
        // F696 (field 2026-12-06): a sweep that ran before the phone joined Wi-Fi never ran again. Let DHCP settle first.
        if (sweepOnNetworkUp({ up, connectionType: st && st.connectionType, bound: !!(transport && transport.state === 'bound') })) {
          setTimeout(() => { if (!transport || transport.state !== 'bound') sweepForMc().catch(() => {}); }, NETWORK_UP_SWEEP_MS);
        }
        refreshPreflight().catch(() => { /* ignore */ });
      });
    }
  } catch (e) { log('network listener: ' + (e && e.message || e), 'li'); }
  const params = new URLSearchParams(location.search);
  if (params.has('demo')) {
    const { startDemo } = await import('./demo.js');
    window.brxDemo = startDemo({ engine, log });
  } else if (params.get('gun')) {
    // browser test rig: FAKE gun + REAL Mission Control (tooling, 2026-08-26) — see src/fakegun.js.
    // With ?mc= it auto-joins; with ?gun= alone the user types the MC URL (the real join UX, e2e-tested).
    const { installFakeGun } = await import('./fakegun.js');
    engine.now = () => Date.now(); engine.isSynced = () => true;
    window.fakeGun = installFakeGun({ engine, log, name: params.get('gun') });
    if (params.get('mc')) connectMc(params.get('mc'));
  } else {
    try { await link.ensureInit(); log('BLE ready — Set my gun', 'lk'); } catch (e) { log('BLE init: ' + (e && e.message || e), 'le'); }
    // F211: the OS-level notification — flips the picker's message the moment Bluetooth is toggled, and
    // re-opens the picker on its own once it is back on, so the operator never has to tap SET MY GUN twice.
    link.watchEnabled(on => {
      log(`bluetooth ${on ? 'back on' : 'turned off'}`, on ? 'lk' : 'le');
      setBluetoothOn(on); scheduleRender();
      // F211 fix (playtest review 2026-09-13): a remembered gun (`link.deviceId` set) already runs its
      // own forever-reconnect loop. Opening the picker on top of it steals the radio, and `scanning`
      // then stays true after the loop reconnects (nothing here clears it), which keeps the beacon
      // scan closed for the rest of the match. Only open the picker when there is NO remembered gun.
      // F563: the loop now rests after about 16 min outside a match, so Bluetooth coming back starts it again.
      if (on) { if (!link.connected && !link.deviceId && !scanning) openPicker({ auto: true }).catch(() => {}); else link.resumeReconnect('bluetooth back on'); }
      else if (scanning) { scanning = false; stopPickerPaint(); hud.setScan([]); link.stopScan().catch(() => {}); }
      // F537 review r3: the adapter is off, so nothing listens; close BeaconWatch so Presence pauses instead of expiring
      // every station. Its tick reopens the scan when Bluetooth is back.
      if (!on) beaconWatch.release().catch(() => {});
    }).catch(e => log('bluetooth watch: ' + (e && e.message || e), 'li'));
    // IDLE screen says SCANNING FOR TAGGERS — so scan (the button toggles it off/on). Bench 2026-08-25.
    // Fresh boot with no gun → open the picker. REJOIN (a match in progress, gun remembered by name but the
    // deviceId is not persisted) → scan and auto-connect to that gun when it appears, so a recovered player
    // is not left tapping SET GUN by hand (bench 2026-09-04). Fall back to the picker if it never shows.
    if (!engine.gun) {
      try { await hud.h.onSetGun(); } catch (_) { /* permission denied etc. — button still works */ }
    } else if (!link.connected) {
      rejoinGun().catch(e => log('rejoin scan: ' + (e && e.message || e), 'le'));
    }
    // remembered address: CONNECT now — a gunless hello is fine (late-bind), and waiting for a gun left
    // mc_reachable=false with MC right there (Tony, 2026-08-26)
    if (settings.mcUrl && !transport) { log(`MC address remembered — connecting: ${settings.mcUrl}`, 'lk'); connectMc(settings.mcUrl); }
    else if (!transport) {
      // F421 (bench 2026-09-26): a phone RELEASED from utility mode (`utility.js exitToHud`) has no
      // remembered HUD address — it never dialled MC as a HUD before — so it fell back to pure mDNS/sweep
      // discovery, which can simply miss (green Pixel: no discovered row, no join, for the whole sitting;
      // the typed address was the only way back in). But it already knows exactly where MC is: it was
      // JUST bound to it as a utility node, and `exitToHud` wrote that url into `brx.prior_utility`
      // (`PRIOR_UTILITY_KEY`) alongside the takeover proof. Dial it directly instead of waiting on
      // rediscovery. Untrusted-by-default is wrong here too (`connectMc`'s default `trusted:true`,
      // `firstContact:false` is exactly what `_priorUtilityHello()` requires to attach the proof — see
      // its own url-match guard), so this also fixes the stale ITEMS row MC could never clean up without
      // that proof reaching it.
      const priorMc = priorUtilityReconnectUrl(priorUtilityHandoff(), settings.mcUrl);
      if (priorMc) { log(`released from utility mode — reconnecting to ${priorMc}`, 'lk'); connectMc(priorMc, false); }
    }
    lockLandscape();
    startDiscovery();
    watchOwnSubnet();   // p118
    setInterval(() => { offers.check().catch(() => {}); }, OFFER_CHECK_MS);   // p143; not under ?demo, whose rows are staged
    if (!settings.mcUrl) setTimeout(() => { sweepForMc().catch(() => {}); }, 5000);   // fallback only when NO explicit target (typed/QR wins)
    setTimeout(() => {   // a REMEMBERED url that keeps failing must not disable discovery forever (polish-loop)
      if (!transport || transport.state !== 'bound') sweepForMc().catch(() => {});
    }, 15000);
  }
  webDebug.load().then(scheduleRender, e => log('WebView debugging state unreadable: ' + (e && e.message || e), 'le'));
  await refreshPreflight(); scheduleRender();
})();
window.brx = { advert: playerAdvertStats, engine, link, hud, get transport() { return transport; }, connectMc, log: logLines, C, presence, beaconWatch, switchRole, logsync, logSnapshot, APP_VER, webDebug };
