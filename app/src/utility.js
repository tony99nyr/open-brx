// utility.js — the UTILITY role: this phone IS an item on the field (docs/spec/utility.md).
// It advertises its identity (kind / team / state / its own "at me" threshold) in one service UUID via
// the brx-beacon plugin, shows what it is full-screen, and watches player adverts so the operator can
// calibrate the radius by standing where "at the station" should be and pressing SET.
// No gun, no engine: the revive itself happens on the player's phone (engine.js _triggerPulled).
import { BrxLink } from './brxlink.js';
import { ScanGuard, SCAN_MODES, stationScanStep } from './scanwatch.js';   // the BLE flood guard (bench 2026-09-17)
import { Presence, encodeUuid, KIND, PLAYER_STATE, countRevives, playerEdges, stationThreshold, applyThreshold, migrateThreshold } from './beacon.js';
import { ControlPoint, ControlAdvertiser, HillFollower, claimable, tallyPayload } from './control.js';   // kind 5: the control point (utility.md §5, K1)
import { PowerupStation, PowerupFollower } from './powerup.js';   // kind 2: the powerup station decides who took its item (A56, docs/spec/powerups.md)
import { parseStationConfig } from './stationconfig.js';   // A4: the station_config rule shared with the Stick
import { Transport, PRIOR_UTILITY_KEY, ROLE_KEY, pubUrlKey } from './transport/transport.js';   // utility.md §5b/§5c: the phone joins MC at muster to be ARMED (contracts A13.5)
import { makeEnvelope, encode } from './transport/envelope.js';   // stage harness only: a real station_config ENVELOPE, not a bare function call (review 2026-09-11 lane-4)
import { APP_VER, setDeviceModel } from './build.js';   // A29: the REAL build, baked by scripts/build.mjs
import jsQR from 'jsqr';
import { gameModel, paintGame, secondRival } from './utility-game.js';
import { reachStep, reachWord, setupModel } from './utility-setup.js';
import { parseMcJoin, mcDialTarget, MC_URL_KEY } from './mcurl.js';
import { TEAM_NAMES, TEAM_ABBRS, TEAM_KEYS, PRESENCE_ALPHA, PRESENCE_DWELL_MS, STATION_TICK_MS, STATION_TEAM_ANY, ADVERT_CONTROL_STATE, HILL_CAPTURE_S, HILL_NET_CAP,
  HILL_CAPTURE_S_MIN, HILL_CAPTURE_S_MAX, HILL_NET_CAP_MIN, HILL_NET_CAP_MAX, ADVERT_TALLY_COMPANY } from './transport/contract.gen.js';
import { resolveTypedMc } from './transport/utility-join.js';
import { CANDIDATE_TTL_MS } from './transport/autojoin.js';
import { McLink, STATION_POLICY, AUTOJOIN_LOCK_MS } from './transport/mclink.js';
import { localIpFrom } from './transport/discover.js';
import { makeWsFactory, nativeWifiInfo } from './transport/netsocket.js';   // the sweep probes the way app.js does (F311: the Wi-Fi network on Android)
import { RangeEdits, RANGE_KEY, TX_TO_WIRE, txFromWire, rangeHoldMs, RANGE_IDLE_MS } from './rangeedit.js';   // F365 / A67: the on-station range edit, synced to MC
import { createTapHoldGate } from './tapgate.js';   // F365: the RANGE hold reuses the hidden door's knock-safe hold

// A29 (2026-09-12): "utility phones report the same way" -- the same "<version>+<sha>[-dirty]" a player
// node sends, so MC's muster rollup can compare a station phone with the field. It was 'utility-0.2', a
// label MC could not parse as a version (roadmap A3/A5 had already replaced the bare string 'utility').
const UTIL_VER = APP_VER;
const KEY_PREFIX = 'brxu';   // the utility page's transport key prefix (the HUD's is the default, 'brx')

const $ = id => document.getElementById(id);
// F423: tid 3 paints purple, not green (the gun/headset paint, `poolgauge.TEAM_DISPLAY_COLOURS`) --
// MC's own roster names it team_id "purple" now (state.py TEAM_DEFS), and these three maps must track
// that (`test_team_color_consistency.py`), even though the WIRE identity stays green (F35).
const TEAM_NAME_BY_TID = { ...Object.fromEntries(TEAM_NAMES.map((name, tid) => [tid, name])), [STATION_TEAM_ANY]: 'ANY TEAM' };
const TEAM_ABBR = { ...Object.fromEntries(TEAM_ABBRS.map((abbr, tid) => [tid, abbr])), [STATION_TEAM_ANY]: '—' };   // §5d.4's net line: "RED 2 · BLU 1 → +1 RED"
const TEAM_KEY_BY_TID = { ...Object.fromEntries(TEAM_KEYS.map((key, tid) => [tid, key])), [STATION_TEAM_ANY]: 'any' };
const KIND_LABEL = { respawn: 'RESPAWN STATION', powerup: 'POWERUP', extraction: 'EXTRACTION POINT', bomb: 'BOMB SITE', control: 'CONTROL POINT' };
const TX_LEVELS = ['ultraLow', 'low', 'medium', 'high'];
const TX_HINT = { ultraLow: '~ -21 dBm · a few metres', low: '~ -15 dBm', medium: '~ -7 dBm', high: '~ +1 dBm · whole room' };

const logLines = [];
function log(msg, cls = 'li') {
  const t = new Date().toISOString().substr(11, 8); logLines.push(`[${t}] ${msg}`); if (logLines.length > 200) logLines.shift();
  const el = $('log'); if (el) { el.textContent = logLines.slice(-12).join('\n'); el.scrollTop = el.scrollHeight; }
}

// ---------- settings (persisted; the station survives an app restart the way it was) ----------
// mcArmed: {game, at, valid_ids} once MC pushed station_config. threshold 0 = this platform's own default for the
// kind (beacon.js phoneStationThreshold: a respawn station -70, about 3-5 m, F345; a powerup station -55, the ~1 ft claim range, S58;
// a control (hill) station -78 (F383 -75, then 10% larger), exit band PRESENCE_EXIT_BAND_DB, until the outdoor walk, F383; every other kind -74); anything
// else is the operator's or MC's override. 0.8 s dwell = get in range, brief pause, green (bench-tuned 2026-09-04). captureS/netCap belong to kind 5 (§5d.1): seconds ONE net
// player needs for ONE phase, and the clamp on how much a rush can stack.
const DEFAULTS = { kind: 'respawn', team: 1, id: 1, tx: 'high', threshold: 0, thrV: 2, dwell: PRESENCE_DWELL_MS, game: 0, mcArmed: null, mc: '', mc_auto: false, mcLastBoundAt: 0, liveHeardAt: 0,
  captureS: HILL_CAPTURE_S, netCap: HILL_NET_CAP };
const DEMO = /[?&](stage|demo)\b/.test(typeof location !== 'undefined' ? location.search : '');   // the stage harness: no radio, fake players
// F345: settings saved before thrV 2 hold the old -74 default as if chosen; migrateThreshold reads it as 0 once.
const settings = (() => { try { return migrateThreshold({ ...DEFAULTS, ...JSON.parse(localStorage.getItem('brx.utility') || '{}') }); } catch (_) { return { ...DEFAULTS }; } })();
// an old or hand-edited record must not put NaN or an unknown strength on the screen or in the advert
if (!Number.isFinite(+settings.threshold)) settings.threshold = 0;
if (!TX_TO_WIRE[settings.tx]) settings.tx = 'high';
if (!Number.isFinite(settings.dwell)) settings.dwell = DEFAULTS.dwell;
/** The threshold this station advertises (byte 14) and measures players by: the override, else the platform default. */
/** F590 (3): the station's own clock for everything its 250 ms tick touches (sightings, the hill and its MC deadline, the
 *  powerup schedule, the advert and scan timers). It runs on the monotonic clock and never goes backwards, so a phone
 *  clock stepped back cannot hold MC's relative whistle off or score past it. It catches up whenever wall time runs
 *  ahead of it: `performance.now()` stops while a phone deep-sleeps, and a sleep is real time the hill must not lose.
 *  A forward wall step therefore still moves the whistle, as before; nothing on the phone can tell it from a sleep.
 *  F598 (2): wall time gained after a step back is not caught up either: the phone cannot tell a sleep from the step
 *  being undone. Counting it would move the whistle early, which nothing corrects; skipping it errs late, and MC's END
 *  and its re-sent relative times correct that.
 *  It starts at wall time, so a saved time read back after a restart lands where a Date.now() value did. A value
 *  another module compares with its own Date.now() (the HUD handoff, the auto-join guard, the A58 lock) stays on it. */
const ratchetClock = (() => {
  let offset = Date.now() - performance.now();
  return () => {
    const mono = performance.now();
    offset = Math.max(offset, Date.now() - mono);   // wall ahead of the station clock (a sleep): catch up
    return Math.round(mono + offset);               // wall behind it (a step back): keep counting on the monotonic clock
  };
})();
let _stationClock = ratchetClock;
const stationNow = () => _stationClock();
/** Test seam: drive the station clock from a test's own clock (`fn`), or back to the real one (`null`). */
function useStationClock(fn) { _stationClock = typeof fn === 'function' ? fn : ratchetClock; }
const thr = () => stationThreshold(settings);
// Milestone round 3: a pace saved under the old +/- range (2-120 s, 1-12) comes back inside A77's bounds
const clampPace = () => {
  settings.captureS = Math.min(HILL_CAPTURE_S_MAX, Math.max(HILL_CAPTURE_S_MIN, Math.round(+settings.captureS) || HILL_CAPTURE_S));
  settings.netCap = Math.min(HILL_NET_CAP_MAX, Math.max(HILL_NET_CAP_MIN, Math.round(+settings.netCap) || HILL_NET_CAP));
};
clampPace();
function save() { try { localStorage.setItem('brx.utility', JSON.stringify(settings)); } catch (_) { /* ignore */ } }
// F365 / A67: who set the radius and the strength last (this station or MC), when, and the edit log MC is told about.
// Its own key: RESET TO DEFAULTS forgets `brx.utility`, but the edit `seq` must keep rising or MC would drop new edits.
const range = new RangeEdits({
  load: () => { try { return JSON.parse(localStorage.getItem(RANGE_KEY) || 'null'); } catch (_) { return null; } },
  save: st => { try { localStorage.setItem(RANGE_KEY, JSON.stringify(st)); } catch (_) { /* ignore */ } },
});
/** A58: an MC tamper lock is running (`station_config.lock_s`, from receipt). A phone station keeps working either way;
 *  the lock only makes the on-station RANGE override need the stronger hold (F365) and marks the edit `locked`. */
const a58Locked = () => Number.isFinite(+settings.lockUntil) && +settings.lockUntil > Date.now();

// ---------- plugins ----------
const plugins = {};
const isNative = () => !!(window.Capacitor && window.Capacitor.isNativePlatform && window.Capacitor.isNativePlatform());

/** F420 (bench 2026-09-26, green Pixel 5 on 0.4.13): Android 15's edge-to-edge WebView reports
 *  `env(safe-area-inset-top)` as 0 (hud.js's `fit()` hit the identical bug first, on the HUD's own ⓘ),
 *  so the ⓘ that opens the exit drawer sat under the status bar with no way to tap it — with this phone
 *  MC-armed, that made an MC release the ONLY way out of utility mode. A native build gets the same
 *  fixed floor the HUD uses (28px); the browser / `?stage` harness keeps the plain CSS `env()` value,
 *  which already renders correctly there. */
function applyNativeInset() {
  if (!isNative()) return;
  const top = 'max(env(safe-area-inset-top, 0px), 28px)';
  document.body.style.paddingTop = top;
  const cfg = $('cfg'); if (cfg) cfg.style.paddingTop = top;
  document.documentElement.style?.setProperty('--sat', top);   // A94: the game view and its (i) take the same floor
}
async function loadPlugins() {
  const tryImport = async (name, fn) => { try { plugins[name] = (await fn()).v; } catch (e) { log(`plugin ${name} unavailable: ${e && e.message || e}`); } };
  const jobs = [
    tryImport('beacon', () => import('brx-beacon').then(m => ({ v: m.BrxBeacon }))),
    tryImport('keepAwake', () => import('@capacitor-community/keep-awake').then(m => ({ v: m.KeepAwake }))),
    tryImport('device', () => import('@capacitor/device').then(m => ({ v: m.Device }))),   // roadmap A3: battery in the heartbeat, same plugin app.js already uses
  ];
  // capacitor-zeroconf rejects at module evaluation on the desktop/stage harness; only load it on a native
  // utility phone, where the explicit utility-mode auto-join needs it.
  if (isNative()) jobs.push(tryImport('zeroconf', () => import('capacitor-zeroconf').then(m => ({ v: m.ZeroConf }))));
  await Promise.all(jobs);
}
/** Roadmap A3: best-effort battery percent for the ITEMS panel. Capacitor's Device plugin first (app.js's own
 *  path); the web `navigator.getBattery()` on a browser build that has one; otherwise omit the field entirely
 *  rather than send a fabricated number. */
async function readBattery() {
  try { if (plugins.device) { const b = await plugins.device.getBatteryInfo(); if (b && b.batteryLevel != null) return Math.round(b.batteryLevel * 100); } } catch (_) { /* ignore */ }
  try { if (navigator.getBattery) { const b = await navigator.getBattery(); if (b && b.level != null) return Math.round(b.level * 100); } } catch (_) { /* ignore */ }
  return null;
}
let lastBattery = null;

// ---------- the station ----------
let _advertStops = 0, _advertStarts = 0;   // F677 review: a start that a stop overtook loses; a stop that a start overtook leaves it
let advertising = false, advertisingPending = 0, _advertRetryAt = 0, support = { advertising: false, txPowerControl: false, platform: 'web' };
// The control point (kind 5). §5d.6 gives it its OWN localStorage key, separate from the operator's settings:
// it is match state, not configuration, and it is restored BEFORE the first advert goes out so a phone that
// was rebooted or force-closed mid-match comes back holding what it held. The station is self-authoritative
// and nothing in MC can tell it who owns its point (§5b/§5c, F92).
const CONTROL_KEY = 'brx.station.control';
const savedPoint = (() => { try { return JSON.parse(localStorage.getItem(CONTROL_KEY) || 'null'); } catch (_) { return null; } })();
const point = new ControlPoint({ captureS: settings.captureS, netCap: settings.netCap }).restore(savedPoint);
const advert = new ControlAdvertiser();     // owns `seq` (advert byte 12) and the republish rate limit
// Kind 2, the powerup station (A56). Like the control point it is match state with its own key: a station rebooted
// mid-match must come back knowing whether its item was taken and when the next one spawns.
const POWERUP_KEY = 'brx.station.powerup';
const pu = new PowerupStation({ id: settings.id, item: settings.item || null })
  .restore((() => { try { return JSON.parse(localStorage.getItem(POWERUP_KEY) || 'null'); } catch (_) { return null; } })());
// F658: the static powerup's follower (the live game it plays, and when that game's clock started), saved beside it.
const PU_FOLLOW_KEY = 'brx.station.pufollow';
const puFollower = new PowerupFollower().restore((() => { try { return JSON.parse(localStorage.getItem(PU_FOLLOW_KEY) || 'null'); } catch (_) { return null; } })());
/** F658: the game byte a powerup station advertises: the followed game, else MC's. */
const puGame = () => puFollower.game(settings.game);
function savePowerup() {
  try { localStorage.setItem(POWERUP_KEY, JSON.stringify(pu.snapshot())); } catch (_) { /* ignore */ }
  try { localStorage.setItem(PU_FOLLOW_KEY, JSON.stringify(puFollower.snapshot())); } catch (_) { /* ignore */ }
}
if (savedPoint && Number.isFinite(+savedPoint.seq)) advert.seq = (+savedPoint.seq) & 0xff;   // a scanner must not see seq go backwards across our restart
/** §5d.6: written on every change, read at startup. */
// F658: the static hill's follower and its per-game tally ring, saved beside the point on every save (§5d.6).
const RING_KEY = 'brx.station.hillring';
const follower = new HillFollower().restore((() => { try { return JSON.parse(localStorage.getItem(RING_KEY) || 'null'); } catch (_) { return null; } })());
/** F658: the game byte a control point advertises and counts under: the followed game, else MC's. */
const hillGame = () => follower.game(settings.game);
/** The mode each game byte was counted under, so HELD keeps that match's time: an END re-sent in the recap carries the mode
 *  of the host's next draft. A config without END sets it; an END only for a byte not yet named. */
function noteHillMode(cfg, sameStation) {
  const known = sameStation && Array.isArray(settings.hillModes) ? settings.hillModes : [];
  const keep = cfg.ends_in_ms === 0 && known.some(([g]) => g === cfg.game);
  settings.hillModes = !cfg.mode || keep ? known : [...known.filter(([g]) => g !== cfg.game), [cfg.game, cfg.mode]].slice(-HILL_MODES_KEPT);
}
const HILL_MODES_KEPT = 4;
/** F670: the hill's game is over (MC's whistle, or the followed game's own end), so it counts nothing more. The Stick shows
 *  MATCH OVER at the same moments (station_screen.h `control_ended`). */
const hillEnded = now => settings.kind === 'control' && (follower.follows ? follower.current != null && follower.ended
  : settings.hillEndsAt != null && now >= settings.hillEndsAt);
/** A88: the tally payload this hill advertises now (a following control point), else null. */
// A device whose advertiser refuses the bigger advert ("data too large") drops the tally for good, never the hill.
let tallyRefused = false;
const hillTally = now => settings.kind === 'control' && !tallyRefused ? tallyPayload(follower.tallies(point, now), now) : null;
function saveControl() {
  try { localStorage.setItem(CONTROL_KEY, JSON.stringify({ ...point.snapshot(), seq: advert.seq })); } catch (_) { /* ignore */ }
  try { localStorage.setItem(RING_KEY, JSON.stringify(follower.snapshot())); } catch (_) { /* ignore */ }
}
const link = new BrxLink({ log });
// `game` is the match scope (§3): a player advert from another match, or a spare phone on a table near the
// point, must not count as a body. The player side already assigns this every second (`app.js` presenceTick);
// the station never did, so `beacon.js`'s filter was dead code here. It only bites once MC arms a non-zero
// game (v1 manual stations stay at 0 = any), which is exactly when two games share a field.
const presence = new Presence({ defaultThreshold: thr(), dwellMs: settings.dwell, alpha: PRESENCE_ALPHA, game: settings.game });
const wasAlive = new Map();          // player id → { alive, died } for THIS game, to count revives that happened here (beacon.js countRevives)
const _quietLogged = new Set();   // F440: players already logged as quiet in the current silence
const QUIET_MS = 1500;
const _playerWas = new Map();   // player id -> present, for the edge lines above (playerEdges)
let revives = 0, scanning = false, _lastScanRestart = 0, _scanBusy = false, _twin = 0;
const scanGuard = new ScanGuard(); let _scanModeIdx = 0, _scanModeSince = 0, _floodLoggedAt = -Infinity;   // a crowded field drops the player watch to balanced (scanwatch.js)
const SCAN_RESTART_MS = 8000;        // S6: a long scan STALLS on Android, worse while we also advertise — restart it on this cadence (8s > the ~6s floor Android's ~5-starts/30s throttle imposes)

/** The advert triple this kind publishes. A control point's is LIVE state (owner / progress / contested),
 *  so `settings.team` does not apply to it at all: ownership is decided by play, not by the operator. */
function advertFields() {
  if (settings.kind === 'control') return point.advert();
  // A56: a powerup station with an item advertises its item's state: 1 available, or 0 with the seconds to the next
  // spawn and the winner in byte 15 (`taker`); 0 with value 0 until MC's first `station_update` (unknown).
  if (settings.kind === 'powerup' && pu.item) return { team: settings.team, ...pu.advert(stationNow()) };
  return { team: settings.team, state: 1, value: 0 };
}
function stationUuid() {
  const f = advertFields();
  return encodeUuid({ role: 'station', id: settings.id, kind: settings.kind, team: f.team, state: f.state, value: f.value, seq: advert.seq,
    game: settings.kind === 'control' ? hillGame() : settings.kind === 'powerup' ? puGame() : settings.game, threshold: thr(), taker: f.taker || 0 });
}
/** `quiet` is the control point's once-a-second progress republish: it re-keys the advert but says nothing
 *  new, and logging it would bury a whole match's real events under a wall of UUIDs. */
async function startAdvert(quiet = false) {
  _advertStarts++;
  // Record the intent FIRST, whatever happens next: `seq` (byte 12) bumps on every change, and the
  // republish check in tick() is driven off what we last decided to publish. Doing this inside the try
  // below left the stage (no radio) asking to republish on every 250 ms tick, forever.
  const tally = hillTally(stationNow());
  advert.published(advertFields(), stationNow(), tally);
  if (DEMO) { advertising = true; settings.live = true; save(); if (!quiet) log('stage: pretending to advertise', 'lk'); render(); return; }   // the harness has no radio (the plugin's web stub answers "no")
  if (!plugins.beacon) { log('no beacon plugin: this build cannot advertise (desktop?)', 'le'); render(); return; }
  // START is a deployment boundary before the native promise settles. Hide/cancel the recovery exit now,
  // not after iOS/Android finishes powering the advertiser on.
  advertisingPending++;
  render();
  const stops = _advertStops;
  try {
    const uuid = stationUuid();
    const name = `BRX-${settings.kind.toUpperCase()}-${settings.id}`;
    // A88: a following hill's tally rides as manufacturer data (Android; iOS cannot send it). It needs the TX-power
    // field's 3 bytes to fit the 31-byte legacy advert, and nothing reads that field.
    const md = tally ? { manufacturerId: ADVERT_TALLY_COMPANY, manufacturerData: tally.map(v => v.toString(16).padStart(2, '0')).join('') } : {};
    const r = await plugins.beacon.start({ uuid, name, txPower: settings.tx, mode: 'lowLatency', includeTxPower: !tally, ...md });
    // F677 review: a stop (MC's clear, the operator's STOP) that landed while this start was on its way is the newer
    // intent. Without this the late start put a cleared station's old advert back on air.
    if (stops !== _advertStops) {
      try { await plugins.beacon.stop(); } catch (_) { /* ignore */ }
      advertising = false; save(); log('a stop came while the advert was starting: it stays off', 'li'); render(); return;
    }
    advertising = !!(r && r.advertising);
    // `live` is the operator's intent: a reload mid-game comes back advertising (the settings stay behind the ⓘ gate).
    // F648 (game 2026-11-01 issue 7): a failed start never clears it, or the ticks' retry (gated on `live`) never runs and one
    // failed re-key leaves a hill dark for the rest of the match. A station that was never on air stays off.
    if (advertising) settings.live = true;
    save();
    if (!quiet) log(`advertising ${name} as ${TEAM_NAME_BY_TID[settings.team]} · tx ${r && r.txPowerControl ? settings.tx : 'platform default'} · threshold ${thr()} dBm · ${uuid}`, 'lk');
  } catch (e) {
    advertising = false; save(); log('advertise failed: ' + (e && e.message || e), 'le');
    if (tally && !tallyRefused && stops === _advertStops && /too large/i.test(String(e && e.message || e))) { tallyRefused = true; log('A88: advertising again without the hill tally', 'le'); return startAdvert(quiet); }
  }
  finally { advertisingPending = Math.max(0, advertisingPending - 1); }
  render();
}
// ---------- Mission Control: hello as a utility node, take `station_config` (A13.5) ----------
let transport = null, mcState = 'offline', mcFormOpen = false, _wasLinked = false, _addrOpen = false, _mcNotice = '', _booted = false;   // mcFormOpen: CHANGE unfolded the linked MC panel; _addrOpen: ENTER ADDRESS with no link; _mcNotice: why the last scan or address did nothing
function mcUrl() { const q = new URLSearchParams(location.search).get('mc'); if (q) return q; if (settings.mc) return settings.mc; try { return localStorage.getItem(MC_URL_KEY) || ''; } catch (_) { return ''; } }
/** Apply MC's arming message: kind / team / id / threshold / game / valid_ids → the advert; mark MC-ARMED; come up live. */
async function applyStationConfig(body) {
  // A4: one parse rule, shared with the Stick (stationconfig.js, app/test/fixtures/station-config-cases.json). A config
  // it refuses changes nothing: a partial apply could half-arm a powerup with a stale id, which is worse than none.
  const cfg = parseStationConfig(body);
  if (!cfg.ok) { log(`MC station_config refused: ${cfg.refused}; this station keeps its settings`, 'le'); return; }
  // F337 (b): MC re-sends a same-game station_config at START, END and RECALL to move the A58 lock, which a
  // phone applies without re-arming. An arming that changes nothing a phone uses must not restart the advert or close the
  // seven-tap drawer; a real change (another game, kind, team, id, threshold, item or allow-list) re-arms.
  const armKey = () => JSON.stringify([settings.kind, settings.team, settings.id, settings.threshold, settings.tx, settings.game,
    settings.item, settings.mcArmed && settings.mcArmed.valid_ids, settings.captureS, settings.netCap]);   // F559: a pace change is a change
  const wasArmed = !!settings.mcArmed, before = armKey();
  const sameStation = settings.kind === cfg.kind && settings.id === cfg.id;   // milestone round 3: the live-resend rule's guard
  settings.kind = cfg.kind; settings.team = cfg.team; settings.id = cfg.id;
  // F365 / A67: the last edit wins, per field. An on-station edit younger than MC's value (`*_age_ms`) is kept; an
  // older one, or any value from an MC that sends no age, is replaced by MC's. MC sends `tx_power` only once it holds
  // one: absent keeps the station's own. A threshold of 0 = this platform's own default (F345).
  if (cfg.threshold != null && cfg.threshold !== '' && Number.isFinite(+cfg.threshold)) {
    const mcThr = applyThreshold(cfg.threshold, settings.threshold);
    if (range.mcDecides('threshold', mcThr, cfg.threshold_age_ms)) settings.threshold = mcThr;
  }
  // A phone that cannot set its advert power (iOS) ignores MC's tx_power and reports what it really sends (below).
  const mcTx = txFromWire(cfg.tx_power);
  if (mcTx && support.txPowerControl && range.mcDecides('tx_power', cfg.tx_power, cfg.tx_power_age_ms)) settings.tx = mcTx;
  // A58: the tamper lock, seconds from receipt (0-7200); absent or 0 = unlocked, and every station_config replaces it.
  settings.lockUntil = cfg.lock_s > 0 ? Date.now() + cfg.lock_s * 1000 : 0;
  const wasGame = settings.game;
  settings.game = cfg.game;   // one byte; absent = 0 (any game), v1
  // A NEW game must not resume the last one's owner with the last one's possession seconds in the tally.
  // Arming is the only signal a station gets that a match changed (it is deliberately offline for the rest of
  // one), so this is where the point resets. The manual button behind the seven-tap gate is the field
  // fallback, not the mechanism.
  // F658: a following hill keeps its tally ring; the live bit decides which game it counts, not this arming.
  // F658 review (2026-11-06): another kind or id is another station, so its point and ring go, as the Stick's
  // apply_station_config does. Kept, the ring reported the old station's tallies under the new id.
  // MC arms a new game after its last one's whistle: a following hill that missed MC's END for that game ends it here at
  // the whistle, as the END would, so the next live game takes the hill at once and not after 10 minutes of silence
  // (station_link.h does the same). Only a whistle that has passed: a fresh MC (RESUME MATCH) can arm another byte while
  // the old game is still live. MC's last armed game, never a byte the drawer set.
  const mcGame = settings.mcArmed ? settings.mcArmed.game : null;
  if (sameStation && cfg.kind === 'control' && mcGame != null && cfg.game !== mcGame && settings.hillEndsAt != null && settings.hillEndsAt <= stationNow())
    endFollowed(mcGame, settings.hillEndsAt);
  if (!sameStation) resetPoint(`MC armed ${cfg.kind} ${cfg.id}`);
  else if (settings.game !== wasGame && !(cfg.kind === 'control' && follower.follows)) resetPoint(`MC armed game ${settings.game}`);
  if (settings.game !== wasGame) { wasAlive.clear(); revives = 0; settings.hillStartsAt = settings.hillEndsAt = null; }   // F344 review M2: a death seen last game is not one this game
  // A56: the item this powerup station grants, locked for the match (Tony: one item per station, never random).
  settings.item = cfg.item;
  pu.id = settings.id; pu.item = settings.item;
  if (!sameStation) puFollower.clear();   // F658: another kind or id is another station, which follows nothing yet
  // F658: any arming may be a new match on the same byte (an MC restart, the 255-to-1 wrap). MC's remembered update, and
  // the mark that MC anchored the schedule, may be an old match's: forget both. MC's next update sets them again.
  puFollower.onArm(); savePowerup();
  // F658: a following powerup keeps its item; the live bit decides which game it plays, not this arming
  // F658 review r2: another kind or id is another station, so the last one's item state goes too, as on the Stick
  if (!sameStation || (settings.game !== wasGame && !(cfg.kind === 'powerup' && puFollower.follows))) { pu.available = null; pu.nextAt = null; pu.taker = 0; pu.ringAt = null; pu.unsent = []; pu.awardedNext = null; savePowerup(); }
  if (cfg.kind === 'control') applyHillClock(cfg, stationNow(), sameStation);
  // Bench 2026-12-29, the SCREEN only (the point above ends and freezes as ever): between two games MC's config still carries
  // the last match's END and re-sends it at every hello. A hill with no part in that game (first arming, another station, or
  // a byte it neither held nor follows: an arming left from an earlier session) shows WAITING, not MATCH OVER.
  if (cfg.kind === 'control') {
    const followed = follower.follows && follower.current === cfg.game;
    if (cfg.ends_in_ms !== 0) settings.hillNoGame = null;
    else if (!followed && (!wasArmed || !sameStation || cfg.game !== wasGame)) settings.hillNoGame = cfg.game;
    noteHillMode(cfg, sameStation);
  }
  // F559: MC's hill pace wins on every arming that carries it; absent keeps the station's own (a +/- edit holds until then)
  if (cfg.kind === 'control' && cfg.capture_s != null) settings.captureS = cfg.capture_s;
  if (cfg.kind === 'control' && cfg.net_cap != null) settings.netCap = cfg.net_cap;
  settings.mcArmed = { game: settings.game, at: Date.now(), valid_ids: cfg.valid_ids };
  // A94: the game's name and the Domination letter, kept with the id they were sent for. Screen only, so not in armKey:
  // a renamed hill repaints without restarting its advert (F648).
  settings.hillName = cfg.mode ? { id: cfg.id, mode: cfg.mode, letter: cfg.letter } : null;
  settings.night = cfg.night === true;
  save();
  if (wasArmed && armKey() === before) {
    log(`MC re-sent the same arming (game ${settings.game}): advert and drawer left as they are`, 'li');
    if (!advertising || !settings.live) await startAdvert();   // not a restart: nothing was on air, or a release is stopping it
    else render();   // the lock may have moved: the RANGE hold's cue follows it
    return;
  }
  log(`MC armed this phone: ${KIND_LABEL[settings.kind]} · ${TEAM_NAME_BY_TID[settings.team] || settings.team} · station ${settings.id} · threshold ${thr()} dBm · game ${settings.game}`, 'lk');
  if (window.brxUtilityGate) window.brxUtilityGate.close();   // the operator armed it: the drawer has no business being open
  await startAdvert();
}
/** MC's end of `game` at `at`, for a following hill. p127: saved at once, not at the next tick, because a force close
 *  between the two reopened the match on relaunch. */
function endFollowed(game, at) {
  follower.endByMc(game, at);
  if (!follower.follows || !follower.ended || follower.current !== game) return;
  point.endOwn(follower.endAt ?? at, follower.endExact);   // as the next step would: the restored point keeps no spans
  saveControl();
}
/** p126: how far one match's go-live can move between two `station_config`s. Both are `now + starts_in_ms`, so they differ
 *  only by delivery delay (well under a second on the field LAN; a socket stalled longer is dropped by the heartbeat) and
 *  station clock steps. Two matches' go-lives are at least a match and a countdown apart. */
const GO_SAME_MS = 5000;
/** F386 phone twin (A68, the Stick's `station_link.h`): a hill counts only between MC's go-live and its deadline. A START
 *  in the countdown (`starts_in_ms > 0`) wipes whatever a lobby counted and makes the point wait; a LIVE re-send (start
 *  already past) leaves it alone. `ends_in_ms` sets the whistle, 0 = now; a config with no timing (a lobby or an abort
 *  re-send) clears both, so the point counts as before. F555: MC scores the hill on this tally. */
function applyHillClock(cfg, now, sameStation = true) {
  // F593: a point that took its last step to the whistle is frozen there. A config that lifts the freeze (a same-game
  // lobby or abort re-send clears the deadline, or a later one replaces it) restarts its clock below, so the first step
  // back banks none of the frozen time.
  // The whistle counts as gone once the station clock or the point's last step reached it: a tick loop paused across
  // the whistle has not stepped to it yet, and an END followed by a lobby config can arrive before any tick.
  const frozenAtWhistle = () => settings.hillEndsAt != null && Math.max(now, point.at ?? -Infinity) >= settings.hillEndsAt;
  const wasFrozen = frozenAtWhistle();
  // p126: a match that went live after this byte's game ended here is a new one on a reused byte (the hill was out of
  // reach for its countdown). One that went live before that end is the ENDED match sent again.
  const passed = settings.hillEndsAt != null && now >= settings.hillEndsAt ? settings.hillEndsAt : null;
  const endedAt = !sameStation ? null : follower.follows ? follower.endedAt(settings.game) : passed;
  // The go-live identifies a match (the config has no match id): a later one on the same byte is another match. With no
  // go-live to compare, one that went live after the end here is.
  if (!sameStation) settings.hillGo = null;
  const go = cfg.starts_in_ms != null && cfg.ends_in_ms !== 0 ? now + cfg.starts_in_ms : null;
  const known = settings.hillGo?.game === settings.game ? settings.hillGo.at : null;
  const running = go != null && cfg.starts_in_ms < 0;
  // A start of exactly 0 names no go-live (an adopted match), and an adopted match's guess comes with no deadline: a
  // running point is dropped only for a deadline or an end. A following hill that first heard this byte after `go` holds
  // only this match's tally.
  const begunSince = follower.follows && follower.current === settings.game && !follower.ended && follower.games.get(settings.game)?.since > go - GO_SAME_MS;
  const newMatch = known == null ? running && endedAt != null && go > endedAt
    : go != null && cfg.starts_in_ms !== 0 && go > known + GO_SAME_MS && (cfg.ends_in_ms > 0 || endedAt != null) && !begunSince;
  if (go != null && (known == null || cfg.starts_in_ms > 0 || newMatch)) settings.hillGo = { game: settings.game, at: go };
  const endedRepeat = running && !newMatch && passed != null && sameStation && !follower.follows;
  // A whistle that passed before any tick stepped to it is settled first: the last stretch up to it is the match's.
  if (wasFrozen) settleWhistle(now);
  if (cfg.starts_in_ms != null) {
    const counting = settings.hillStartsAt == null || now >= settings.hillStartsAt;
    const counted = point.owner !== STATION_TEAM_ANY || point.progress > 0 || Object.keys(point.holdMs).length > 0;
    if (((cfg.starts_in_ms > 0 && counting) || newMatch) && counted && !follower.follows) resetPoint('MC START: the lobby and the countdown score nothing');   // F658: following, the live bit is the window
    settings.hillStartsAt = now + cfg.starts_in_ms;
    if (newMatch) follower.endByMc(settings.game, now);   // a following hill that missed the last END still holds that match
    if (cfg.starts_in_ms > 0 || newMatch) { follower.restartEnded(settings.game, point, now); saveControl(); }   // a new match on a reused byte; saved at once
    if (cfg.starts_in_ms > 0 && !follower.follows) { point.at = null; _hillWaited = true; }   // anchor at go-live even if no tick runs before it (F658: not while following)
  } else if (cfg.ends_in_ms !== 0) settings.hillStartsAt = null;
  // A deadline is MC's word for this arming: ends_in_ms absent clears it (an untimed match, an abort), as the Stick's
  // `deadline_known_` does. An END (0) never moves a whistle that has already passed: the recap delay is not possession.
  // Milestone review: a re-send whose start is already past and which names no deadline (F568's adopted LIVE match: MC
  // trusts no time limit) keeps the deadline the original START gave, or the hill counts past its whistle until END.
  const liveResend = cfg.starts_in_ms != null && cfg.starts_in_ms <= 0 && sameStation && !newMatch;   // as the Stick: the same point only
  if (cfg.ends_in_ms > 0) { if (!endedRepeat) settings.hillEndsAt = now + cfg.ends_in_ms; }
  // F677 (the Stick's F674 rule, station_link.h): an END ends at the earliest of a passed deadline, MC's whistle when the END
  // names how long ago it was (`end_age_ms`: a late END, or one that sat in a queue), and receipt.
  else if (cfg.ends_in_ms === 0) settings.hillEndsAt = Math.min(settings.hillEndsAt ?? now, now, cfg.end_age_ms >= 0 ? now - cfg.end_age_ms : now);
  else if (!liveResend) settings.hillEndsAt = null;
  if (wasFrozen && !frozenAtWhistle()) { point.at = null; point.heldBy = null; }
  // Following: MC's END for the followed game ends it here, at MC's whistle when that has passed (set just above)
  if (cfg.ends_in_ms === 0) endFollowed(settings.game, settings.hillEndsAt);
}
function utilityStatusBody() {
  // F729: the stamp says "bound lately", so a long bind renews it (a restart mid-match keeps the link lock)
  if (mcState === 'bound' && Date.now() - settings.mcLastBoundAt > 60000) { settings.mcLastBoundAt = Date.now(); save(); }
  // F365 / A67: the applied radius and strength, who set each and how long ago, and the last on-station edits,
  // restated on every beat. The transport only asks while bound, so this beat carries any edit made offline.
  const edits = range.status();
  if (transport && transport.state === 'bound') range.markSent();
  // A67: `threshold` is the dBm applied (thr(): the platform default when the stored value is 0, never 0). No TX power
  // control (iOS): NO strength at all, not a guessed value (brx3: MC's console hides STRENGTH until a station reports
  // one, and its validator refuses anything outside the enum), and no tx_power entry in the edit list.
  const txCtl = !!support.txPowerControl;
  if (!txCtl) {
    delete edits.tx_power_src; delete edits.tx_power_edit_age_ms;
    if (edits.range_edits) { edits.range_edits = edits.range_edits.filter(e => e.field !== 'tx_power'); if (!edits.range_edits.length) delete edits.range_edits; }
  }
  return { role: 'utility', kind: settings.kind, team: settings.team, station_id: settings.id, threshold: thr(), live: advertising, revives, armed: !!settings.mcArmed,
    ...(txCtl ? { tx_power: TX_TO_WIRE[settings.tx] || 'high' } : {}), ...edits,
    app_ver: UTIL_VER, ...(lastBattery != null ? { battery: lastBattery } : {}),   // roadmap A3: the heartbeat, not just the hello, so MC's ITEMS panel stays current without a reconnect
    // §5c: the station is self-authoritative and reports at recap. For a control point that report is the
    // owner, the conversion progress and who held it for how long — MC is not live mid-match and cannot
    // have watched any of it (F92).
    // F555: `game` is the byte this hill counts under, so MC never seeds a new game's tally from a beat sent before the
    // phone applied that game's config
    // F658: following, `game` is the followed byte; `follows` and the ring summary `games` tell MC the hill needs no re-arm
    ...(settings.kind === 'control' ? { control: { owner: point.owner, progress: Math.round(point.progress), contested: point.contested, game: hillGame(),
      ...(follower.follows ? { follows: true, games: follower.summary(point, stationNow()) } : {}),
      // F558: the point's own inputs (who it counted, which team leads, the clamped net), so a log can explain its rate
      net: point.net, counts: { ...point.counts }, lead: point.lead,
      hold_ms: point.holdMs, own_ms: point.ownMs, capture_log: point.log.slice(-32), capture_s: settings.captureS, net_cap: settings.netCap } } : {}),
    // F658: a powerup that follows the players' live game says so, with the game it plays and that game's item
    ...(settings.kind === 'powerup' && puFollower.follows ? { powerup: { follows: true, game: puGame(), games: puFollower.summary(pu, stationNow()) } } : {}) };
}
const mcLink = new McLink({ policy: STATION_POLICY, current: () => transport, setCurrent: t => { transport = t; },
  remember: (url, bound) => { settings.mc = url; settings.mc_auto = bound; save(); },
  makeTransport: (_previous, options) => {
    let ws = options.wsFactory;
    if (!ws) { try { ws = makeWsFactory(); } catch (_) { ws = undefined; } }
    return new Transport({ node: { node_type: 'utility', app_ver: UTIL_VER }, gun: null,
      keyPrefix: KEY_PREFIX, ...(ws ? { wsFactory: ws } : {}) });
  } });
/** F729: an operator-named address keeps priority, but not for ever. With no welcome from it for this long, and the
 *  station out of play, discovery runs beside its redial and may join another MC. */
const NAMED_SEARCH_AFTER_MS = 20000;
let _namedTimer = null, _namedSearch = false;
const namedWins = () => !!(mcUrl() && !settings.mc_auto) && !_namedSearch;
/** (Re)start the wait for the named address: at boot, on a typed or scanned address, and when its link drops. */
function waitForNamed() {
  _namedSearch = false;
  clearTimeout(_namedTimer); _namedTimer = null;
  if (DEMO || !mcUrl() || settings.mc_auto) return;
  _namedTimer = setTimeout(() => {
    if (mcState === 'bound' || !isNative()) return;
    if (stationInPlay()) { waitForNamed(); return; }
    _namedSearch = true;
    log(`no welcome from ${mcUrl()} in ${NAMED_SEARCH_AFTER_MS / 1000} s: searching this Wi-Fi for Mission Control too`, 'li');
    startUtilityDiscovery();
  }, NAMED_SEARCH_AFTER_MS);
}
/** The game that MC armed is over. A following station knows only the end of the game it FOLLOWS, and MC can arm the next
 *  one before a player of it is heard: that end is then the old game's, and MC's own whistle is the only word on the new. */
function armedGameEnded(now) {
  const f = settings.kind === 'control' ? follower : settings.kind === 'powerup' ? puFollower : null;
  if (f?.follows && f.current != null && (!f.ended || f.current === settings.game)) return f.ended;   // a live followed game is never over
  return settings.kind === 'control' && settings.hillEndsAt != null && now >= settings.hillEndsAt;
}
/** F729: the one "station in play" rule, for the F443 MC-link lock and for discovery (not the range lock). `mcArmed` and
 *  `live` persist across sessions, so it also needs: the match not over here, and a sign of a current one within
 *  AUTOJOIN_LOCK_MS: bound to MC, or (a hill is out of Wi-Fi for a whole match) a live-bit player heard. Or a tamper lock. */
function stationInPlay() {
  if (!playLocked() || armedGameEnded(stationNow())) return false;
  const recent = at => Date.now() - (Number(at) || 0) < AUTOJOIN_LOCK_MS;
  return a58Locked() || mcState === 'bound' || recent(settings.mcLastBoundAt)
    || (!!settings.mcLastBoundAt && recent(settings.liveHeardAt));   // never bound: no MC to protect
}
/** The F443 lock on an operator's own change of the MC link: the RANGE hold opens it. Discovery uses `stationInPlay`: an
 *  open window, or a camera scan that keeps one open, is the operator's way in and not another MC's. */
const mcLinkInPlay = () => rangeLocked() && stationInPlay();
/** @param {string} rawUrl
 *  @param {{wsFactory?:(url:string) => any, trusted?:boolean, pub?:string|null, secret?:string|null, swept?:boolean}} [o] */
function connectMc(rawUrl, { wsFactory, trusted = true, pub, secret, swept = false } = {}) {
  if (!rawUrl) return;
  // F659: the one normaliser (stored `settings.mc`, `?mc=`, a scanned QR). The stage's own stage:// url is not an address.
  let url = rawUrl;
  if (!/^stage:/i.test(rawUrl)) {
    const target = mcDialTarget(rawUrl, { pub, secret });
    if (!target) { log(`MC address refused (not an address): ${String(rawUrl).slice(0, 60)}`, 'le'); return; }
    url = target.url; pub = target.join.pub; secret = target.join.secret;
  }
  // Block 9: the same Wi-Fi-bound socket the HUD dials with (F311, BrxNet on Android), so a no-internet game
  // Wi-Fi the sweep just found MC on is the network the connect uses too. The stage passes its own factory.
  const dial = mcLink.dial(url, { trusted, wsFactory, connect: { url, trusted, pub, secret } }, candidate => {
  candidate.armedOrLive = true;                            // keep dialling — at muster the operator is waiting on this
  candidate.setStatusProvider(utilityStatusBody);
  // A41: the operator's MC-side release for a phone stuck in utility mode -- makes the ⓘ gesture's own
  // BACK TO HUD a real, reachable fix instead of folklore ("something pushed from MC"). Any phase, any
  // arm state: this is the one message that gets a phone unstuck, so it is never conditioned on anything.
  candidate.onMessage(m => {
    if (!m) return;
    if (m.kind === 'station_config') applyStationConfig(m.body);
    else if (m.kind === 'station_update') applyStationUpdate(m.body);
    else if (m.kind === 'control') {
      const cmd = m.body && /** @type {{cmd?: unknown}} */ (m.body).cmd;
      if (cmd === 'release_utility') { log('Mission Control released this phone back to HUD', 'lk'); exitToHud({ released: true }); }
      else if (cmd === 'clear_station') clearedByMc();   // F677: stop advertising, stay a station
    }
  });
  candidate.onState(s => { const was = mcState; mcState = s; if (s === 'bound') { _wasLinked = true; _mcNotice = ''; }
    if (s === 'bound') { clearTimeout(_namedTimer); _namedTimer = null; _namedSearch = false; sweepSkipped.clear(); }   // F729
    else if (was === 'bound') waitForNamed();
    if (s === 'bound' || was === 'bound') { settings.mcLastBoundAt = Date.now(); save(); }   // round 2: the auto-join guard's clock
    // polish M1: send queued TAKEN reports on the bind, before MC's next station_config can clear them (a tick flushes only a powerup station)
    if (s === 'bound' && flushTaken()) savePowerup();
    // a discovered MC that drops (a restart on a new IP) is searched for again, not left to mDNS alone
    if (was === 'bound' && s !== 'bound' && settings.mc_auto && isNative()) setTimeout(startUtilityLanSweep, 0); log(`MC ${s}${transport.rejected ? ' — ' + transport.rejected.reason : ''}`, s === 'bound' ? 'lk' : 'li'); render(); });
  });
  const candidate = dial.transport;
  dial.promise.then(() => {
    // An automatically discovered endpoint becomes the remembered fallback only after MC proves itself
    // with a welcome. Until then another mDNS result may replace a stale or non-MC websocket.
    if (!trusted && transport && transport.state === 'bound') mcLink.bound(candidate, url, { trusted });
  }).catch(e => {
    const message = e && e.message || e;
    log('MC connect: ' + message, 'le');
    if (swept) skipSwept(rawUrl);   // any end without a bind: the sweep goes on to the next host
    // F729: a discovered host that never welcomes us must not keep the dial for good. Go back to the remembered
    // address; the sweep and mDNS stay on, so a live MC still takes over.
    if (!trusted && transport === candidate && settings.mc && settings.mc !== url
        && /no welcome within/.test(String(message))) connectMc(settings.mc, { trusted: !settings.mc_auto });
  });
}
// Utility mode is an explicit operator choice, so it may auto-join the MC service on this LAN. A utility
// phone has no player takeover key and cannot silently change a player's binding; discovery therefore skips
// the player's tap-to-join rule. A typed `?mc=`/remembered URL still wins and remains the offline fallback.
let _sweeper = null;
/** F729: a dial with no open socket for this long gives way to a sweep hit. A live LAN host opens well inside it. */
const SWEEP_REPLACE_SILENT_MS = 3000;
/** F729: a discovery hit (sweep or mDNS) must not cut a dial that may still answer: welcomed, waiting for its welcome on
 *  an open socket, or only just started. */
const dialMayAnswer = () => mcState === 'open' || (mcState === 'connecting' && !(transport.silentMs >= SWEEP_REPLACE_SILENT_MS));
/** U-M2 (review 2026-10-03): F443 locks the MC link in play, and discovery must not get round it. In play
 *  (`stationInPlay`), an auto-join goes only to the SAME Mission Control: the host of `settings.mc`, or of the LAN url
 *  the held tunnel pub belongs to (`brxu.pub_url`). Another MC's welcome would become `settings.mc` and its
 *  station_config would re-arm the station. Refused, it says why (once a minute per address). */
function autoJoinAllowed(url) {
  let held = [settings.mc];
  try { held.push(localStorage.getItem(pubUrlKey(KEY_PREFIX))); } catch (_) { /* ignore */ }
  return mcLink.allowAutoJoin(url, { inPlay: stationInPlay(), lastBoundAt: Date.now(),   // stationInPlay has judged the age
    heldUrls: held, remembered: settings.mc, log });
}
let _watching = false;
/** Addresses the sweep passes over, with the time each comes back, so that it reaches the next host of the same /24:
 *  one that ended a dial with no join, one the in-play lock refused, and the one the phone already dials. */
const sweepSkipped = new Map();
const skipSwept = url => sweepSkipped.set(url, Date.now() + CANDIDATE_TTL_MS);
function startUtilityDiscovery() {
  if (!isNative() || namedWins()) return;
  startUtilityLanSweep();
  if (!plugins.zeroconf || _watching) return;
  _watching = true;
  mcLink.watch(plugins.zeroconf, joinFromMdns, e => log('MC discovery: ' + (e && e.message || e)));
}
function joinFromMdns(url) {
  if (mcState === 'bound') return;
  if (namedWins() || dialMayAnswer()) return;   // F729: the watch outlives a typed address, which still wins
  if (!autoJoinAllowed(url)) return;   // U-M2: in play, only the same MC
  log(`MISSION CONTROL FOUND — CONNECTING ${url}`, 'lk');
  if (!transport || transport.url !== url) connectMc(url, { trusted: false });
}
// Bench 2026-09-24: mDNS alone never found an MC in WSL behind a Windows portproxy (its mDNS never reaches
// the LAN); the player screen's sweep did. Same sweep here (transport/utility-join.js), same guard as above:
// only while unbound and with no operator-named URL. A hit auto-joins untrusted, exactly like an mDNS hit.
function startUtilityLanSweep(over = {}) {   // `over`: the node test's sweep/timer seam (app/test/utility-join-wiring)
  if (_sweeper && !_sweeper.stopped) return;
  let wsFactory; try { wsFactory = makeWsFactory(); } catch (e) { log('MC sweep: ' + (e && e.message || e)); return; }
  const { wifiInfo = nativeWifiInfo, ...seam } = over;
  _sweeper = mcLink.runSweep({
    isBound: () => mcState === 'bound',
    operatorUrl: namedWins,
    // F729: a connect in flight is left alone while it can still answer; a redial of a dead
    // remembered address is not one (it sits in 'connecting' for 8 s of each pass, and the hits were dropped)
    connect: (url, opts) => {
      if (transport?.url === url) { skipSwept(url); return; }   // already dialled: it must not end every round
      if (dialMayAnswer()) return;
      if (!autoJoinAllowed(url)) { skipSwept(url); return; }
      connectMc(url, { ...opts, swept: true });
    },
    sweepOptions: { skip: url => sweepSkipped.get(url) > Date.now() },
    log, wsFactory,
    getLocalIp: async () => localIpFrom(await wifiInfo()),   // F696, as the HUD: the phone's own /24 first
    isOnline: () => !(typeof navigator !== 'undefined' && navigator.onLine === false),
    ...seam,
  });
}
/** The typed-address buttons: the HUD's parse (join code → url + pub + secret), and a pasted console address
 *  (`http://<host>:8765/`) dials MC's node port rather than being saved and redialled as typed. */
function connectTypedMc(text) {
  if (!mcLinkEditable()) return;
  const r = /** @type {any} */ (resolveTypedMc(text));
  if (!r) return;
  _mcNotice = 'refused' in r ? 'That is not a Mission Control address. Check it, or scan the QR code.' : '';
  if ('refused' in r) { render(); log(`MC address refused (${r.refused}): ${String(text).trim().slice(0, 60)}`, 'le'); return; }
  if (playLocked()) log(`MC link changed on the station in play: ${settings.mc || '(none)'} -> ${r.url}${a58Locked() ? ' (MC lock overridden)' : ''}`, 'lk');
  if (r.note) log(r.note, 'li');
  connectMc(r.url, r.join ? { trusted: true, pub: r.pub, secret: r.secret } : { trusted: true });   // a bare address keeps the held pub/secret, as before
  waitForNamed();
}
/** F443, bench 11.4 (2026-10-02): on the field (MC-armed or advertising) the MC link is a tamper target like the range, so it
 *  changes only once the same knock-safe hold has opened editing (1.5 s, or the 5 s override under an A58 lock).
 *  Setting up, it stays free. Refused, it says why; the station's own log keeps every change made in play. */
function mcLinkEditable() {
  if (!mcLinkInPlay()) return true;
  log(`MC LINK IS LOCKED IN PLAY: HOLD RANGE ${a58Locked() ? '5 S (MC LOCK)' : '1.5 S'} TO CHANGE IT`, 'le');
  render();
  return false;
}
/** F365: the drawer's range controls obey the RANGE lock as the main screen's do. Refused, it says why, and the render
 *  puts the slider back. Allowed, the edit keeps an open window open. */
function rangeEditAllowed() {
  if (!rangeLocked()) { rangeTouched(); return true; }
  log(`RANGE IS LOCKED IN PLAY: HOLD RANGE ${a58Locked() ? '5 S (MC LOCK)' : '1.5 S'} TO CHANGE IT`, 'le');
  render();
  return false;
}
/** The camera did not open: say so on the setup view, and open the address form. */
function noCamera() {
  _mcNotice = 'The camera did not open. Type the address instead.';
  _addrOpen = true; mcFormOpen = true; render();
}
async function scanUtilityQr() {
  if (!mcLinkEditable()) return;
  _mcNotice = '';
  if (!navigator.mediaDevices?.getUserMedia) { log('QR scan unavailable — enter the MC address below', 'le'); noCamera(); return; }
  const panel = $('qrPanel');
  const video = $('qrVideo') || document.createElement('video'); video.setAttribute('playsinline', ''); video.muted = true;
  if (!video.parentNode && panel) panel.prepend(video);
  const canvas = document.createElement('canvas'); const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const cancel = $('btnQrCancel');
  let stream = null, done = false;
  const release = () => { if (stream) stream.getTracks().forEach(t => t.stop()); };
  // only the running scan owns the panel and the hold on the window: a cancelled one can still settle later
  const stop = () => { done = true; release(); if (_qrStop !== stop) return; _qrStop = null; rangeTouched(); if (panel) panel.hidden = true; };
  _qrStop?.(); _qrStop = stop; if (panel) panel.hidden = false;
  if (cancel) cancel.onclick = stop;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    if (done) { release(); return; }   // cancelled while the camera opened
    video.srcObject = stream; await video.play();
  } catch (e) { if (done) return; stop(); log('QR camera unavailable: ' + e.message, 'le'); noCamera(); return; }
  const read = () => {
    if (video.videoWidth) { canvas.width = video.videoWidth; canvas.height = video.videoHeight; ctx.drawImage(video, 0, 0); const img = ctx.getImageData(0, 0, canvas.width, canvas.height); const code = jsQR(img.data, img.width, img.height, { inversionAttempts: 'attemptBoth' }); const join = code && parseMcJoin(code.data); if (join) { stop(); if (!mcLinkEditable()) return; if (playLocked()) log(`MC link changed on the station in play (QR): ${settings.mc || '(none)'} -> ${join.url}`, 'lk'); connectMc(join.url, { trusted: true, pub: join.pub, secret: join.secret }); waitForNamed(); } }
  };
  const tick = () => {
    if (done) return;
    try { read(); } catch (e) { stop(); log('QR scan stopped: ' + e.message, 'le'); return; }
    if (!done) requestAnimationFrame(tick);
  };
  tick();
}
// ---------- stage harness: a station_config through the REAL wire, not a bare function call ----------
// screens.mjs #49 used to call `applyStationConfig()` directly, which never touched the Transport at all --
// no envelope, no `_onFrame`, no `DELIVERED` check. `?stage` never calls `connectMc` (setup needs Wi-Fi, play
// does not), so there was no socket to drive; this fakes ONE (hello -> welcome, same as a real MC) so the
// harness can hand it a real `station_config` frame and exercise the exact path a live socket runs
// (review 2026-09-11 lane-4, F106-adjacent S5(c)).
let _stageWs = null;
function stageWsFactory() {
  const ws = { close() {} };
  ws.send = raw => {
    let env; try { env = JSON.parse(raw); } catch (_) { return; }
    if (env.kind === 'hello') setTimeout(() => { if (ws.onmessage) ws.onmessage({ data: encode(makeEnvelope('welcome', { session_id: 'stage', server_t: Date.now(), seq_hi: 0, node_key: 'stage-utility-key' })) }); }, 0);
  };
  _stageWs = ws;
  setTimeout(() => { if (ws.onopen) ws.onopen(); }, 0);
  return ws;
}
/** Deliver a real MC->node envelope through the fake stage socket (e.g. `mcMessage('station_config', {...})`). */
function stageMcMessage(kind, body) {
  if (!_stageWs || !_stageWs.onmessage) return;
  _stageWs.onmessage({ data: encode(makeEnvelope(kind, body)) });
}

async function stopAdvert() {
  _advertStops++;
  const starts = _advertStarts;
  settings.live = false; save();   // before the wait (F677 review): a tick re-key must not start the advert again mid-stop
  try { if (plugins.beacon) await plugins.beacon.stop(); } catch (_) { /* ignore */ }
  // A start that began while the radio stopped (MC armed the station again) is the newer intent: it owns the state.
  if (_advertStarts !== starts) return;
  advertising = false; settings.live = false; save(); log('advertising stopped'); render();
}
/** F677: the operator CLEARED this station on MC (`control{cmd:"clear_station"}`, `stations.py release`). It stops
 *  advertising its old role and stays a station, unarmed and unlocked, as the Stick's UNASSIGNED does: never BACK TO HUD,
 *  which is `release_utility`. The next beat says `armed: false`, and that is MC's proof the clear arrived. */
async function clearedByMc() {
  log('Mission Control cleared this station: it stops advertising and waits for a new role', 'lk');
  // The advert stops BEFORE `mcArmed` goes (Codex review): a beat sent while the stop is in flight must not say
  // `armed: false`, which MC takes as proof that the old advert is off the air.
  const armed = settings.mcArmed;
  await stopAdvert();
  if (settings.mcArmed !== armed) return;   // MC armed it again while the stop was in flight: the new role stands
  settings.mcArmed = null; settings.lockUntil = 0; settings.hillStartsAt = settings.hillEndsAt = null;
  resetPoint('MC cleared the station');
  // the old role's powerup state goes too, as an arming of another station clears it (`applyStationConfig`)
  puFollower.clear(); pu.available = null; pu.nextAt = null; pu.taker = 0; pu.ringAt = null; pu.awardedNext = null; savePowerup();   // `pu.unsent` stays: the next flush still reports a TAKEN
  save(); render();
  if (transport && transport.state === 'bound') transport.status(utilityStatusBody());
}
async function restartIfLive() { if (advertising && settings.live) await startAdvert(); else render(); }   // not mid-stop

/** Field 2026-09-12: the ONLY exit from utility mode was this same code, reachable only through the
 *  seven-tap-in-3s gate on ⓘ that opens the settings drawer BACK TO HUD lives inside -- one gesture with
 *  zero feedback on a single tap, and an Android needed its app storage wiped, an iPhone needed someone
 *  walked through the gesture over chat. Now called from THREE places, all converging here: the drawer's
 *  own BACK TO HUD button (unchanged), the plain `#exitHud` hold-to-confirm control on the main screen
 *  (visible only while this phone is NOT MC-armed -- `render()`), and an operator's MC release
 *  (`control{cmd:"release_utility"}`, A41, `state.py release_station`). */
async function exitToHud({ released = false } = {}) {
  // Flush the latest self-authoritative tally while the old utility socket is still bound and before
  // stopAdvert() changes `live`. The periodic heartbeat can otherwise be almost two seconds old.
  if (transport) transport.status(utilityStatusBody());
  const armed = settings.mcArmed;
  await stopAdvert();
  if (released) {
    if (settings.mcArmed !== armed) return;   // as clearedByMc: MC armed it again while the stop was in flight, the new role stands
    settings.mcArmed = null; save();   // the next arming is a new assignment: a hill armed between games then waits
  }
  try {
    // F184: utility and HUD deliberately own different node ids (`brxu` / `brx`). Hand the old id and
    // its takeover key to the HUD so MC can authenticate the physical role transition, consume the old
    // ITEMS row, then acknowledge that consumption. A node that was never welcomed has no proof to hand on.
    if (transport && transport.nodeId && transport.nodeKey) {
      // F430 (review, 2026-09-26): `mc_url` used to be written whenever a takeover proof existed, even if
      // THIS phone never actually bound to that MC (a dial that never completed still carries `nodeId`/
      // `nodeKey` from an earlier session) — a stale or wrong address the HUD side would dial as fact.
      // Only a phone that is actually `bound` right now has proof the url is live. `at` timestamps the
      // handoff so `priorUtilityReconnectUrl` can refuse to dial one that has sat unconsumed too long.
      const handoff = { node_id: transport.nodeId, node_key: transport.nodeKey };
      if (transport.state === 'bound') { handoff.mc_url = transport.url; handoff.at = Date.now(); }
      localStorage.setItem(PRIOR_UTILITY_KEY, JSON.stringify(handoff));
    }
    localStorage.setItem(ROLE_KEY, 'hud');
  } catch (_) { /* ignore */ }
  location.replace('index.html?hud');
}

async function startScan() {
  if (scanning || !isNative()) return;
  scanning = true;
  // scanMode 2 (low latency), not 1 (balanced): Android throttles a balanced scan so hard that presence
  // froze on the player side (app.js, hardware 2026-09-04), and the station reads player adverts through
  // the same starved radio (S6). A station is usually stationary/plugged, so the battery cost is fine.
  scanGuard.reset(stationNow());
  try { await link.scan(scanHit, { scanMode: SCAN_MODES[_scanModeIdx], onRaw: () => scanGuard.hit(stationNow()) }); _lastScanRestart = stationNow(); log('watching for players'); }
  catch (e) { scanning = false; log('scan: ' + (e && e.message || e), 'le'); }
}
// S6: stop+start to recover a scan whose callbacks Android silently paused (advertise+scan on one radio
// starves it; the station then reads ZERO player adverts though everyone is advertising, hardware 2026-09-04).
async function refreshScan() {
  if (!isNative() || _scanBusy) return;   // one restart at a time: the stop→start gap must not race a concurrent tick
  _scanBusy = true;
  try { if (scanning) { await link.stopScan(); scanning = false; } await startScan(); }
  catch (_) { /* ignore */ }
  finally { _scanBusy = false; }
}

let _lastBatteryPoll = 0;
const BATTERY_POLL_MS = 30000;   // roadmap A3: battery does not need 250 ms resolution, and Device.getBatteryInfo is async
function tick() {
  const now = stationNow();
  if (now - _lastBatteryPoll >= BATTERY_POLL_MS) { _lastBatteryPoll = now; readBattery().then(b => { lastBattery = b; }); }
  // S6: keep the player-watch scan alive. Recover one stuck OFF (a startScan() throw left scanning=false),
  // and restart a possibly-stalled one on a period so the station keeps hearing planting/defusing/reviving
  // players. Mirrors the player-side beacon-scan refresh in app.js.
  if (isNative() && !_scanBusy) {
    if (!scanning) { startScan().catch(() => {}); }
    else {
      const { rate, over } = scanGuard.check(now);
      const step = stationScanStep({ over, idx: _scanModeIdx, since: _scanModeSince, now, control: settings.kind === 'control' });
      if (step.tripped) log(`ble scan flood: ${rate} results/s (budget ${scanGuard.budget}); player watch drops to scanMode ${SCAN_MODES[step.idx]}`, 'le');
      // P-M1: a control point keeps low latency (a balanced scan turns dense phones into sparse ones); say so at most once a minute.
      if (step.flooded && now - _floodLoggedAt >= 60000) { _floodLoggedAt = now; log(`ble scan flood: ${rate} results/s (budget ${scanGuard.budget}); a control point keeps scanMode ${SCAN_MODES[0]}`, 'le'); }
      _scanModeIdx = step.idx; _scanModeSince = step.since;
      if (step.restart || now - _lastScanRestart >= SCAN_RESTART_MS) refreshScan().catch(() => {});
    }
  }
  presence.defaultThreshold = thr();
  // F658: a control point or a powerup hears every game (keyed by game) and its follower picks who counts; other kinds
  // scope by MC's byte
  const follows = settings.kind === 'control' || settings.kind === 'powerup';
  presence.keyByGame = follows;
  presence.game = follows ? 0 : settings.game;
  settleWhistle(now);   // F598 (1): a throttled tick that crossed the whistle steps to it on presence as of the whistle
  presence.tick(now);
  // F729: the station's own evidence of a running match (stationInPlay), saved so a restart mid-match keeps it
  if (Date.now() - (settings.liveHeardAt || 0) > 30000
      && presence.players().some(p => p.state & PLAYER_STATE.live)) { settings.liveHeardAt = Date.now(); save(); }
  // Bench 2026-10-02: say when a player is HEARD on this station and when they leave (edges only), so a field log
  // can tell "never heard him" from "heard him and did not count him".
  // F440: a player in the circle (present or sighted, as the point counts) not heard for QUIET_MS is logged once per silence, with its last few gaps: a sparse
  // advertiser that still clears the dwell would otherwise stall a capture with nothing in the log.
  for (const p of presence.players()) {
    const quiet = (p.present || p.inCircle) && now - p.seenAt >= QUIET_MS;   // the point's own in-circle rule (control.js)
    if (quiet && !_quietLogged.has(p.id)) { _quietLogged.add(p.id); log(`player ${p.id} (${TEAM_NAME_BY_TID[p.team] ?? `team ${p.team}`}) quiet ${((now - p.seenAt) / 1000).toFixed(1)} s while in the circle · recent gaps ${(p.gaps || []).slice(-6).join(' ')} ms`, 'li'); }
    else if (!quiet) _quietLogged.delete(p.id);
  }
  for (const e of playerEdges(presence, _playerWas)) {
    log(`player ${e.id} (${TEAM_NAME_BY_TID[e.team] ?? `team ${e.team}`}) ${e.present ? 'IN THE CIRCLE' : 'left the circle'} at ${Math.round(Number.isFinite(e.median) ? e.median : e.rssi)} dBm`, e.present ? 'lk' : 'li');
  }
  // F344: a revive counts on the player being NEAR, not `present` (beacon.js countRevives says why).
  for (const p of countRevives(presence, wasAlive, { team: settings.team })) {
    if (settings.kind !== 'respawn') continue;
    revives++; ping(); log(`player ${p.id} (${TEAM_NAME_BY_TID[p.team] || p.team}) revived here at ${Math.round(Number.isFinite(p.median) ? p.median : p.rssi)} dBm`, 'lk');
  }
  if (settings.kind === 'control') controlTick(now);
  if (settings.kind === 'powerup') powerupTick(now);
  // Two control points on the same station id are ONE presence entry on every player phone (`beacon.js` keys
  // `station:<id>`), so their adverts alternate and every reader sees the owner flip several times a second.
  // Nothing on the reader side can separate them -- the id IS the identity -- so the only real fix is the
  // operator seeing it, and the default id is 1 on every fresh install.
  _twin = presence.stations().some(e => e.id === settings.id && e.kind === settings.kind) ? settings.id : 0;
  render();
}

// ---------- kind 2: the powerup station (A56, docs/spec/powerups.md) ----------
/** MC's `station_update {id, available, next_spawn_in_ms}`: the time REMAINING, re-anchored on arrival. */
function applyStationUpdate(body) {
  if (!body || typeof body !== 'object') return;
  if (body.id != null && +body.id !== settings.id) return;
  // F658: following another live game, MC's update is about the game it armed, not the one on the field. It is kept for
  // that game: following into it later applies it (review round 1).
  puFollower.noteMc(settings.game, body, stationNow());
  if (!puFollower.acceptsMc(settings.game)) { log(`MC update for game ${settings.game} ignored: this station follows game ${puGame()}`, 'li'); return; }
  pu.update(body, stationNow()); savePowerup();
  log(`MC: item ${body.available ? 'AVAILABLE' : 'TAKEN'}${Number.isFinite(+body.next_spawn_in_ms) ? ` · next spawn in ${Math.round(+body.next_spawn_in_ms / 1000)} s` : ''}`, 'li');
  if (settings.live) startAdvert();
  render();
}
/** Polish M1: send every queued `taken` report MC has not had (`station_action`, the MC lane's kind). A report stays
 *  queued until the socket takes it, so MC cannot re-open an item it never heard was given away. `t` is re-based from
 *  this phone's clock onto the synced one. True when something left the queue. */
let _takenFailAt = 0;
function flushTaken() {
  if (!pu.unsent.length || !transport || transport.state !== 'bound' || stationNow() - _takenFailAt < 5000) return false;
  const dropped = pu.keepSession(transport.sessionId);   // a take from another MC session is not this MC's to hear
  const n = pu.drain(b => {
    try { if (transport.report('station_action', { ...b, t: transport.syncedNow() - (stationNow() - b.t) })) return true; }
    catch (err) { log('station_action refused: ' + (err && err.message || err), 'le'); }
    _takenFailAt = stationNow(); return false;   // retried in 5 s, not every tick
  }, stationNow());   // F590 (3): the take times are on the station clock
  if (n) log(`MC told: ${n} item${n === 1 ? '' : 's'} taken`, 'li');
  return n > 0 || dropped > 0;
}
/** The session of the MC that last welcomed this phone (the transport saves it), so it outlives a restart. */
const mcSession = () => { try { return localStorage.getItem(`${KEY_PREFIX}.session_id`); } catch (_) { return null; } };
/** One step: the self-spawn, then the claims. The station, not the phones, decides who took the item. */
function powerupTick(now) {
  if (!pu.item) return;
  // F658: the follower first: which live game the item plays, a new game's clock, and who may claim
  const { switched } = puFollower.step(pu, presence.players(), now, { expiryMs: presence.expiryMs, armedGame: settings.game, stationId: settings.id });
  if (switched) {
    log(switched.kept ? `follows game ${switched.to} (MC's schedule kept)` : `follows game ${switched.to}${switched.from != null && switched.from !== switched.to ? ` (was ${switched.from})` : ''}: ${pu.item.name} spawns in ${Math.round(Math.max(0, pu.nextAt - now) / 1000)} s`, 'lk');
    savePowerup();
    if (settings.live && advertising) startAdvert();   // the game byte changed: a republish, not a wait for the countdown
  }
  pu.mcSession = mcSession();
  let { changed, events } = pu.tick(presence.players(), now);
  for (const e of events) {
    // a burst with no word: the ring, AVAILABLE / TAKEN already say what changed. No screen names the taker (F425)
    if (e.type === 'spawned') { log(`${pu.item.name} SPAWNED`, 'lk'); flash(null, 'item'); }
    else if (e.type === 'taken') {
      log(`${pu.item.name} TAKEN by player ${e.player_num}`, 'lk'); flash(null, 'item');
    }
  }
  if (flushTaken()) changed = true;   // polish M1: queued, so a report lost to a dead link goes out on re-bind
  if (changed || events.length) savePowerup();
  if (!settings.live) return;
  if (!advertising) { if (now - _advertRetryAt >= 1000) { _advertRetryAt = now; startAdvert(); } return; }
  const why = advert.due(advertFields(), now);
  if (why) startAdvert(why === 'progress');   // the countdown ticking down is a quiet re-key; taken / available is logged
}

// ---------- kind 5: the control point ----------
/** F598 (1): the last step to a whistle that passed since the point's last step, on presence aged to the whistle, not
 *  to now. A player heard just before it counts; one who left during a throttled gap does not; after a deep sleep across
 *  it the point banks nothing for the sleep, as tick() would. It runs before the first sighting after the whistle
 *  (`onSighting`), so a player who arrives after it cannot contest the stretch before it. A last step still in the
 *  countdown counts from go-live, as controlTick does. Dwell and exit grace for a threshold crossed in the gap then run
 *  from the whistle: the point is frozen by then, so only the HEARD log lines and the advert headcount see it. Not
 *  across a restart: the restored point has no last step, so the stretch since the last save is not banked (F593). */
function settleWhistle(now) {
  const last = point.at ?? (_hillWaited ? settings.hillStartsAt : null);
  if (settings.kind !== 'control' || follower.follows || settings.hillEndsAt == null || last == null) return;   // F658: following, no MC whistle
  if (last >= settings.hillEndsAt || now < settings.hillEndsAt) return;
  presence.tick(settings.hillEndsAt);
  controlTick(now);
}
/** One advert heard: the hill settles a passed whistle first (F598 (1)), then presence takes the sighting. Every
 *  station sighting goes through here, never straight to presence.observe. */
/** The scan callback: one BLE result. */
function scanHit(hit) { if (hit.uuids && hit.uuids.length) onSighting(hit.uuids, hit.rssi); }
function onSighting(uuids, rssi, now = stationNow()) {
  settleWhistle(now);
  presence.observe(uuids, rssi, now);
}
/** One step of the point (control.js does the arithmetic), then its log lines, its save and its advert.
 *  Nothing here needs MC: the station counts the bodies in its own bubble and publishes the answer. */
let _hillWaited = false, _holdSaved = 0, _holdSavedAt = 0, _endSaved = '';
const HOLD_SAVE_MS = 2000;
function controlTick(now) {
  point.captureS = settings.captureS; point.netCap = settings.netCap;
  // F658: the follower first: which game the hill counts, and the players of it that may count.
  const fs = follower.step(point, presence.players(), now, { expiryMs: presence.expiryMs, armedGame: settings.game, stationId: settings.id });
  // The hill follows a live match, so the wait is over and that match's end shows MATCH OVER, also on the same byte.
  if (settings.hillNoGame != null && follower.follows && !follower.ended && fs.players.some(p => p.state & PLAYER_STATE.live)) { settings.hillNoGame = null; save(); }
  const sw = fs.switched;   // F658 review r2: the switch fields live on `switched`, not on the step result
  if (sw) {
    log(sw.kept ? `F658: following game ${sw.to}: the point it counted is kept`
      : sw.fresh ? `F658: following game ${sw.to}${sw.from != null && sw.from !== sw.to ? ` (was ${sw.from})` : ''}: a fresh point` : `F658: following game ${sw.to} (was ${sw.from}): its saved tally is back`, 'lk');
    saveControl();
    if (settings.live) startAdvert();   // the game byte changed: republish at once
  }
  // F386 phone twin: before go-live the point waits with no clock running (`at` cleared, so the first live step banks
  // nothing), and at the whistle it takes one last step to the deadline, then holds.
  // Only the step is skipped: the advert below still republishes (a START that reset the point must say so on air).
  // F658: following, the live bit replaces MC's window (no wait, no whistle): a player off the live bit counts for nothing.
  const follows = follower.follows;
  const waiting = !follows && settings.hillStartsAt != null && now < settings.hillStartsAt;
  if (waiting) point.at = null;
  else if (!follows && _hillWaited && settings.hillStartsAt != null) point.at = settings.hillStartsAt;   // the first live step counts from go-live, as on the Stick
  _hillWaited = waiting;
  // Following, the followed game's own end (a whistle or end info heard from a phone of it) holds the point
  // until another live game takes the hill, as the Stick freezes it (bench H6, 2026-11-15).
  let at = now, step = !waiting && !(follows && follower.current != null && follower.ended);
  if (step && !follows && settings.hillEndsAt != null && now >= settings.hillEndsAt) {
    if (point.at != null && point.at >= settings.hillEndsAt) step = false;
    else at = settings.hillEndsAt;
  }
  const { changed, events } = step ? point.update(fs.players, at) : { changed: false, events: [] };
  for (const e of events) {
    if (e.type === 'captured') { log(`${TEAM_NAME_BY_TID[e.team]} CAPTURED the point${e.from != null ? ` from ${TEAM_NAME_BY_TID[e.from]}` : ''}`, 'lk'); flash('CAPTURED', TEAM_KEY_BY_TID[e.team]); }   // the big word already names the team
    else if (e.type === 'neutralised') { log(`${TEAM_NAME_BY_TID[e.team]} LOST the point — ${TEAM_NAME_BY_TID[e.by]} drained it to neutral`, 'lk'); flash('NEUTRAL', 'any'); }
    else if (e.type === 'contested') log(`CONTESTED: ${netLine()}`, 'li');
    else if (e.type === 'uncontested') log('no longer contested', 'li');
    else if (e.type === 'refused') log('F82: a player on tid 2 is standing here. Team 2 is what a NEUTRAL point broadcasts, so it can never hold one — reassign that team in Mission Control (use red/blue/green).', 'le');
  }
  // §5d.6: written on EVERY change, read at startup. A 1 Hz throttle was tried and left the saved value up
  // to a second of conversion behind the screen, so a reload visibly went backwards (tools/screens.mjs #56
  // caught 38% coming back as 33%). A small JSON four times a second on a propped-up station is not a cost
  // worth that.
  // F557 (Codex review of F555): the hold grows on every held tick without `changed` flipping, and MC now scores on it.
  // Save it at most every HOLD_SAVE_MS as it grows, so a reload loses seconds, not minutes.
  const held = [...Object.values(point.holdMs), ...Object.values(point.ownMs)].reduce((a, b) => a + b, 0);   // own_ms grows with no body on the point
  // A88 (Codex review): the end of the owned clock and its finality are saved at once, even when no total changed
  const endSig = `${point.ownEndAt != null}:${point.ownFinal}:${follower.ended}`;
  if (changed || events.length || endSig !== _endSaved || (held !== _holdSaved && now - _holdSavedAt >= HOLD_SAVE_MS)) { saveControl(); _holdSaved = held; _holdSavedAt = now; _endSaved = endSig; }
  // Republish when the advert would say something new. `due()` sends owner/held/contested/direction changes
  // at once and rate-limits a progress-only change, so the Android advertiser is not stopped and started
  // four times a second.
  //
  // ⚠ Gated on `settings.live` (what the operator asked for), NOT on `advertising` (whether the last start
  // worked). A single throw inside `startAdvert` clears `advertising`, and gating the republish on it meant
  // one failed restart silenced the point for the rest of the match with the screen still reading LIVE.
  // Backed off so a broken radio is retried once a second, not four times.
  if (!settings.live) return;
  if (!advertising) {
    if (now - _advertRetryAt >= 1000) { _advertRetryAt = now; log('the advert is down — retrying', 'le'); startAdvert(); }
    return;
  }
  const why = advert.due(point.advert(), now, hillTally(now));
  if (why) startAdvert(why === 'progress');   // a progress-only re-key is silent in the log; a change of owner/contest is not
}
/** Hand the point back to nobody: between games (a `station_config` naming a new game) or from the button. */
function resetPoint(why) {
  // F558, F554, F593 and A88: no stale inputs, no earlier sample, no old game's time and no old game's end (ControlPoint.clear)
  point.clear();
  follower.clear();   // F658: a reset forgets every game's tally; the next live player starts follow mode again
  saveControl();
  log(`control point reset to NEUTRAL (${why})`, 'lk');
}
/** §5d.4: a one-shot full-width flash and a large word at each crossing — "the moment must be unmistakable
 *  from across a room". It is the transition the GUN cannot show (a callout is one 2 s clip); the screen can. */
let _flashAt = 0;
function flash(word, teamKey) {
  const el = $('cflash'); if (!el) return;
  for (const e of [el, $('cburst'), $('aura')]) if (e) e.dataset.fteam = teamKey || 'any';
  restart($('cburst')); restart($('aburst'));
  if (!word) return;   // a burst with no word (a powerup's own screen already names the change)
  $('cflashw').textContent = word; el.hidden = false;
  // the word sits inside the ring in place of the % line (nothing else is there), and the burst lights the whole screen
  restart(el);
  if ($('cpct')) $('cpct').hidden = true;
  _flashAt = Date.now();
}
/** Restart a one-shot CSS animation (.go) on an element, for a second crossing inside the first one's 2.6 s. */
function restart(e) { if (!e || !e.classList) return; e.classList.remove('go'); void e.offsetWidth; e.classList.add('go'); }
/** A revive at a respawn station: one soft burst of the ring in the station's colour. */
function ping() { const a = $('aura'); if (a && a.dataset) delete a.dataset.fteam; restart($('aburst')); if (settings.mcArmed) { const b = $('cburst'); if (b && b.dataset) delete b.dataset.fteam; restart(b); } }   // A94: the game view hides the ring
/** "RED 2 · BLU 1 → +1 RED" (§5d.4). */
function netLine() {
  const parts = Object.keys(point.counts).map(Number).sort((a, b) => point.counts[b] - point.counts[a] || a - b)
    .map(t => `${TEAM_ABBR[t] || t} ${point.counts[t]}`);
  if (!parts.length) return 'NOBODY ON THE POINT';
  return parts.join(' · ') + (point.net > 0 ? ` → +${point.net} ${TEAM_ABBR[point.lead]}` : ' → STALLED');
}
/** §5d.4: seconds per team, so the screen IS the recap sheet if nobody ever collects it. What MC scores: Domination the
 *  time the team OWNED the point (`ownMs`), King of the Hill the time it held it with a player there (`holdMs`). */
function tallyLine(pt = point) {
  const hn = settings.hillName;
  const counted = (settings.hillModes || []).find(([g]) => g === hillGame());
  const mode = counted ? counted[1] : hn && hn.id === settings.id ? hn.mode : null;
  const ms = mode === 'domination' ? pt.ownMs : pt.holdMs;
  const ids = Object.keys(ms).map(Number).filter(t => ms[t] >= 1000).sort((a, b) => ms[b] - ms[a]);
  if (!ids.length) return '';
  return 'HELD · ' + ids.map(t => `${TEAM_ABBR[t] || t} ${mmss(ms[t])}`).join(' · ');
}
const mmss = ms => { const s = Math.floor(ms / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };

// ---------- screen ----------
/** What a hill's screen reads in place of the point while it waits (`hillNoGame`): nobody's, nothing counted. */
const NO_GAME_POINT = /** @type {ControlPoint} */ (/** @type {unknown} */ ({ counts: {}, holdMs: {}, ownMs: {}, lead: null, lastOwner: null, contested: false, dir: 0, net: 0, refusedSeen: false }));
function render() {
  const isControl = settings.kind === 'control';
  // the hill had no part in the game whose END it holds: the screen waits, the point and its advert stay as they are
  const noGame = settings.hillNoGame != null && settings.hillNoGame === hillGame() && hillEnded(stationNow());
  const pt = noGame ? NO_GAME_POINT : point;
  const v = noGame ? { ...point.advert(), state: 0, team: STATION_TEAM_ANY, value: 0 } : point.advert();
  const heldBy = (v.state & ADVERT_CONTROL_STATE.held) ? v.team : null;    // who OWNS it (null = nobody)
  // A control point paints the whole screen the OWNER's colour, so a glance from across the field reads
  // ownership before anything else; every other kind paints its assigned team, as before.
  const t = TEAM_KEY_BY_TID[isControl ? (heldBy == null ? STATION_TEAM_ANY : heldBy) : settings.team] || 'any';
  document.documentElement.dataset.team = t;
  const ended = !noGame && hillEnded(stationNow());
  document.documentElement.dataset.cstate = !isControl ? 'off' : ended ? 'ended'
    : pt.contested ? 'contested' : pt.dir > 0 ? 'rising' : pt.dir < 0 ? 'falling' : (heldBy != null ? 'held' : 'idle');
  $('kind').textContent = KIND_LABEL[settings.kind] || settings.kind.toUpperCase();
  // control: the word is whose the ring IS (byte 9: the claimant while it builds, the owner while it drains), so the
  // word and the % always agree; NEUTRAL only when nobody has any of it
  // F670: at the end the word is the owner, or NEUTRAL, as on the Stick: a bar still building at the whistle owns nothing
  const holderT = isControl && !ended && v.team !== STATION_TEAM_ANY && v.value > 0 ? v.team : heldBy;
  $('team').textContent = isControl ? (holderT == null ? 'NEUTRAL' : (TEAM_NAME_BY_TID[holderT] || `TEAM ${holderT}`))
    : (TEAM_NAME_BY_TID[settings.team] || `TEAM ${settings.team}`);
  renderControl(isControl, v, heldBy, ended, pt);
  fitWord();
  if ($('team').style) $('team').style.setProperty('--wordc', isControl && holderT != null ? `var(--team-${TEAM_KEY_BY_TID[holderT] || 'any'})` : '');
  renderPowerup();
  fitWord();
  if (_flashAt && (ended || Date.now() - _flashAt > 2600)) { _flashAt = 0; $('cflash').hidden = true; }   // F670: MATCH OVER at once, as on the Stick
  if ($('cpct')) $('cpct').hidden = !$('cflash').hidden;
  const pupEl = $('pup');
  document.documentElement.dataset.onair = advertising ? '1' : '0';   // off the air, every ring is grey and still (H2)
  document.documentElement.dataset.aura = isControl ? 'control'
    : (pupEl && !pupEl.hidden && pupEl.dataset.pstate) ? pupEl.dataset.pstate : (advertising ? 'live' : 'ready');
  renderPlayersToggle();
  renderRange();
  $('sid').textContent = `STATION ${settings.id}`; $('sidn').textContent = settings.id;
  $('status').textContent = advertising ? 'LIVE' : (plugins.beacon && support.advertising ? 'NOT LIVE' : 'CANNOT ADVERTISE');
  $('status').className = 'status ' + (advertising ? 'on' : 'off');
  $('revives').textContent = settings.kind === 'respawn' ? `${revives} REVIVED HERE` : '';   // in the drawer (round 3: not for players)
  $('txhint').textContent = support.txPowerControl ? (TX_HINT[settings.tx] || '') : 'no transmit-power control on this platform · radius = threshold only';
  $('thr').textContent = `${thr()} dBm${settings.threshold ? '' : ' · default'}`; $('thrRange').value = thr();
  $('dwell').textContent = `${(settings.dwell / 1000).toFixed(1)} s`;
  { const bs = $('btnStart'); ((bs.querySelector && bs.querySelector('.unskew')) || bs).textContent = (advertising || settings.live) ? 'STOP' : 'START'; }   // F648: a live station whose radio is retrying still offers STOP   // into the .unskew span: replacing it slanted the word with its button
  const armed = settings.mcArmed;
  // Round 3 (Tony, 2026-09-24): quiet when all is well, loud only when it matters. Armed: a small "MC ✓ GAME n". Linked to an
  // MC but on the air WITHOUT its arming: player phones check the game byte MC's arming sets, so they may ignore this station,
  // and the operator must see that. Linked, not armed, not on the air yet: it is simply waiting. No MC at all: a hand-set
  // station on its own is valid, so nothing to say.
  const onAir = advertising || !!settings.live;
  // F658: a hill that follows the players' live game says which one, MC or not
  const followsGame = settings.kind === 'control' && follower.follows ? hillGame() : settings.kind === 'powerup' && puFollower.follows ? puGame() : null;
  $('armed').textContent = followsGame != null ? `FOLLOWS GAME ${followsGame}` : armed ? `MC ✓ GAME ${armed.game || 0}`
    : mcState !== 'bound' ? (_wasLinked ? 'MC OFFLINE' : '') : onAir ? 'SET BY HAND · PLAYERS MAY IGNORE IT' : 'WAITING FOR MC TO ARM IT';
  $('armed').className = 'armed ' + (armed || followsGame != null ? 'on' : mcState === 'bound' && onAir ? 'warn' : '');
  // A41 / field-safety fix (2026-09-13): the plain exit is for a phone NOBODY has claimed as a field
  // item yet. MC-arming is not the only way that happens -- the seven-tap gate's own drawer has a
  // START button (`btnStart`), and the station warnings promise exactly that: a station can be armed
  // BY HAND, behind the seven-tap gate, with no Mission Control involved at all. `!!armed` alone missed
  // that path entirely, so a hand-armed station -- a live control point, respawn station, whatever kind
  // -- kept a one-second-hold exit sitting in the open on its main screen. `wireExit()`'s hold handler
  // checks nothing but this element's `hidden`, so that hold was the ONLY guard standing between a
  // stray press and pulling a live objective off the field mid-match. `advertising` is true exactly
  // when this phone is actually broadcasting itself as a field item, by either arming path (MC or
  // hand), so gate on that instead of re-deriving "hand-armed" separately. A phone that is merely
  // configured but not yet started (drawer open, START not pressed) is inert -- nothing is on the air
  // for a player to have found -- so it correctly keeps the quick exit. The deliberate way back out for
  // a genuinely live station stays: the seven-tap gate -> drawer -> BACK TO HUD (`btnHud`, unconditional
  // once you're behind the gate) for the operator standing at the phone, and MC's
  // `control{cmd:"release_utility"}` (`exitToHud` via `onMessage`, above) for one that isn't reachable.
  if ($('exitHud')) $('exitHud').hidden = !!armed || settings.live || advertising || advertisingPending > 0;
  // S5(d): the allow-list this phone was armed with -- the operator's own confirmation that MC's ITEMS
  // panel and this phone's advert agree on which ids are live in this game.
  const idsEl = $('ids');
  if (idsEl) idsEl.textContent = (armed && Array.isArray(armed.valid_ids) && armed.valid_ids.length) ? `VALID IDS: ${armed.valid_ids.join(', ')}` : '';
  const mcText = mcState === 'bound' ? 'MISSION CONTROL ✓ LINKED' : mcState === 'offline' ? (settings.mc ? 'MISSION CONTROL · OFFLINE' : 'MISSION CONTROL · SEARCHING THIS WI-FI') : `MISSION CONTROL · ${mcState.toUpperCase()}…`;
  $('mcstate').textContent = mcText;
  const mainState = $('mcstateMain'); if (mainState) mainState.textContent = mcText;
  // Linked: fold the main-screen MC panel to its status line plus CHANGE (Tony 2026-09-24); any other state unfolds it
  // and forgets a CHANGE, so the next link folds it again.
  const mcj = $('mcjoin');
  if (mcj) {
    const linked = mcState === 'bound'; if (!linked) mcFormOpen = false;
    mcj.classList.toggle('linked', linked && !mcFormOpen);
    const chg = $('btnMcChange'); if (chg) { chg.hidden = !linked; chg.setAttribute('aria-expanded', String(mcFormOpen)); (chg.firstElementChild || chg).textContent = mcFormOpen ? 'HIDE' : 'CHANGE MISSION CONTROL'; }
  }
  const mainInput = $('mcUrlMain'); if (mainInput && document.activeElement !== mainInput) mainInput.value = settings.mc || mcUrl() || '';
  if (document.activeElement !== $('mcUrl')) $('mcUrl').value = settings.mc || mcUrl() || '';
  // F658: a control point lists only the players it may count (its followed game, else MC's), as before the hill heard every game
  const rows = presence.players().filter(p => !isControl || follower.counts(p, settings.game, settings.id)).map(p => {
    const alive = !!(p.state & PLAYER_STATE.alive);
    // On a control point the row IS the contribution readout (§5d.4): `claim` is a body actually converting
    // the point (present + alive + a team that may hold one), DOWN is struck through, and in range but off
    // the point is dimmed. The three COMPOSE rather than ranking: a body that is both down and out of range
    // is both, and ranking them silently dropped one of the two facts the operator reads the row for.
    const inCircle = p.present || p.inCircle;   // F440: the same rule the point counts
    const claim = isControl && inCircle && alive && claimable(p.team) && !p.fading;   // C.7: a fading body contests but converts nothing
    // F82: a tid-2 body standing here converts nothing, and the row has to say so. Left unmarked it read
    // exactly like a contributor -- highlighted, green ON POINT -- two lines under a net line saying
    // NOBODY ON THE POINT. A down body is struck through; a refused one gets its own word and colour.
    const refused = isControl && inCircle && alive && !claimable(p.team);
    const near = isControl ? inCircle : p.present;
    const label = isControl ? (refused ? "CAN'T HOLD" : near && p.fading ? 'EDGE' : near ? 'ON POINT' : '') : (p.present ? 'AT STATION' : '');   // C.7: EDGE contests, does not capture
    const mark = !isControl ? '' : `${alive ? '' : ' dead'}${near ? '' : ' far'}${claim ? ' claim' : ''}${refused ? ' refused' : ''}`;
    return `<div class="row ${near ? 'near' : ''}${mark}" style="--rowteam:var(--team-${TEAM_KEY_BY_TID[p.team] || 'any'})"><span class="pid">P${p.id}</span><span class="pteam ${TEAM_KEY_BY_TID[p.team] || 'any'}">${TEAM_NAME_BY_TID[p.team] || p.team}</span><span class="rssi">${Math.round(p.rssi)}<small>/${Math.round(p.raw)} dBm</small></span><span class="state ${alive ? 'alive' : 'down'}">${alive ? 'ALIVE' : 'DOWN'}</span><span class="pres${refused ? ' no' : ''}">${label}</span></div>`;
  });
  $('players').innerHTML = rows.join('') || '<div class="row empty">no player phones in range</div>';
  $('ptitle').textContent = isControl ? 'WHO IS ON THE POINT' : 'PLAYER PHONES IN RANGE';
  if (!isControl) $('ctally').textContent = '';
  $('capS').textContent = `${settings.captureS} S`;
  $('netCap').textContent = `${settings.netCap}`;
  $('teamnote').hidden = !isControl;
  for (const b of document.querySelectorAll('[data-tx]')) b.classList.toggle('sel', b.dataset.tx === settings.tx);
  // F405 (2026-09-25): Tony -- "so mvp for utility is respawn station, pickup, hill". `extraction` and
  // `bomb` are hidden from this picker (`hidden` in utility.html) so a host cannot pick a new one; an
  // OLD assignment of either (from MC, or from before this change) keeps its own button visible and
  // selected here instead of reading as unset.
  for (const b of document.querySelectorAll('[data-kind]')) {
    if (b.dataset.kind === 'extraction' || b.dataset.kind === 'bomb') b.hidden = b.dataset.kind !== settings.kind;
    b.classList.toggle('sel', b.dataset.kind === settings.kind);
  }
  for (const b of document.querySelectorAll('[data-team]')) b.classList.toggle('sel', +b.dataset.team === settings.team);
  renderSetup(isControl);
  renderGame(isControl, v, heldBy, holderT, ended, pt);
}

// ---------- the setup view (design A) ----------
function renderSetup(isControl) {
  const root = document.documentElement, linked = mcState === 'bound';
  if (linked) _addrOpen = false;
  const form = linked ? mcFormOpen : _addrOpen, live = advertising || !!settings.live;
  root.dataset.form = form ? '1' : '0';
  root.dataset.live = live ? '1' : '0';
  // a hand-started hill or powerup keeps its ring: players read it, with no game view
  root.dataset.ring = !settings.mcArmed && live && (isControl || settings.kind === 'powerup') ? '1' : '0';
  // with no link the same button closes the form again: the form hides the range, and in play its hold unlocks the link
  const addr = $('btnEnterAddr');
  if (addr) { addr.hidden = linked; (addr.firstElementChild || addr).textContent = form ? 'BACK' : 'ENTER ADDRESS'; }
  const qrPanel = $('qrPanel');
  const m = setupModel({
    live, linked, everLinked: _wasLinked || !!settings.mcLastBoundAt, kindLabel: KIND_LABEL[settings.kind] || settings.kind.toUpperCase(), id: settings.id,
    teamName: isControl ? '' : (TEAM_NAME_BY_TID[settings.team] || `TEAM ${settings.team}`),
    follows: live && isControl && follower.follows ? hillGame() : live && settings.kind === 'powerup' && puFollower.follows ? puGame() : null,
    canAdvertise: !_booted || !!(plugins.beacon && support.advertising), form, qr: !!qrPanel && qrPanel.hidden === false, notice: _mcNotice,
  });
  for (const [id, text] of [['setupTitle', m.title], ['setupSub', m.sub], ['setupNext', m.next]]) { const el = $(id); if (el) el.textContent = text; }
}

// ---------- the full-screen game view (A94) ----------
// Once MC has armed the phone, the whole screen is the item's state. The settings (RANGE, SHOW PLAYERS, the MC box) move
// into the drawer behind the (i), and back to the setup screen when MC clears the station.
function placeSide(inDrawer) {
  const side = $('side'), cfg = $('cfg'); if (!side || !cfg || !side.parentNode || !cfg.insertBefore) return;
  if (inDrawer && side.parentNode !== cfg) cfg.insertBefore(side, cfg.children[2] || null);
  else if (!inDrawer && side.parentNode === cfg) document.body.insertBefore(side, $('cburst'));
}
function renderGame(isControl, v, heldBy, holderT, ended, pt = point) {
  const game = !!settings.mcArmed, root = document.documentElement;
  root.dataset.view = game ? 'game' : 'setup';
  root.dataset.night = game && settings.night ? '1' : '0';
  const el = $('game'); if (el) el.hidden = !game;
  placeSide(game);
  if (!game) return;
  const now = stationNow();
  const hn = isControl && settings.hillName && settings.hillName.id === settings.id ? settings.hillName : null;
  const inRing = Object.keys(pt.counts || {}).map(Number).filter(t => t !== v.team && claimable(t)).sort((a, b) => pt.counts[b] - pt.counts[a]);
  const rival = pt.lead != null && pt.lead !== v.team ? pt.lead : inRing[0] ?? null;
  const rival2 = v.team === STATION_TEAM_ANY ? secondRival(inRing, rival) : null;   // a capture under 1% still belongs to its team
  const follows = isControl && follower.follows ? hillGame() : settings.kind === 'powerup' && puFollower.follows ? puGame() : null;
  let pup = null;
  if (settings.kind === 'powerup' && pu.item) {
    const pv = pu.view(now), ps = String($('pup')?.dataset.pstate || '');
    // the countdown runs from the start of the match for the first drop, from the take for each later one
    // Nobody has taken it and no more than first_at_s is left: this is the first drop's countdown (MC also says `false` then)
    const firstMs = Number(pu.item.first_at_s) * 1000, first = !pv.taker && firstMs > 0 && (pv.nextInMs ?? 0) <= firstMs;
    const span = first ? firstMs : Number(pu.item.spawn_every_s) * 1000;
    pup = { state: ps, name: String(pu.item.name || 'POWERUP').toUpperCase(), line: $('pstate')?.textContent || '',
      item: String(pu.item.kind || ''), weapon: String(pu.item.weapon_id || ''),
      refill: span > 0 && pv.nextInMs != null ? Math.min(1, Math.max(0, 1 - pv.nextInMs / span)) : 0,
      next: $('pnext')?.textContent || '',
      ring: pv.ringAt != null ? Math.min(1, (now - pv.ringAt) / 1000) : 0 };
  }
  // F658: a following hill can still hold the last game's end while MC counts down the next one: the countdown wins
  const counting = isControl && settings.hillStartsAt != null && now < settings.hillStartsAt;
  // ... and past the countdown an ended last game gives way to the armed one too, which waits for its first player
  const armedNext = isControl && follower.follows && follower.current !== settings.game;
  const nextGame = counting ? !follower.follows || armedNext : armedNext && ended && settings.hillStartsAt != null && !armedGameEnded(stationNow());
  paintGame(gameModel({
    kind: settings.kind, game: hn, STATION_TEAM_ANY, stationTeam: settings.team, holderT: isControl ? holderT : null,
    heldBy, rival, rival2, value: v.value, dir: pt.dir, contested: pt.contested, ended: ended && !nextGame,
    teamKey: t => TEAM_KEY_BY_TID[t] || 'any', teamName: t => TEAM_NAME_BY_TID[t] || `TEAM ${t}`,
    startsInMs: nextGame ? settings.hillStartsAt - now : null,
    untouched: !Object.keys(pt.holdMs).length && !pt.lastOwner, gameId: isControl ? hillGame() : 0,
    held: ended ? tallyLine(pt) : '', pup, id: settings.id, follows,
    advertising, canAdvertise: !(plugins.beacon && !support.advertising), linked: mcState === 'bound',
    battery: lastBattery, warn: isControl ? $('cwarn')?.textContent || '' : '',
  }), $);
}

// ---------- the main screen's optional roster and its RANGE controls (round 3, 2026-09-24) ----------
const PLAYERS_KEY = 'brx.utility.players';
let showPlayers = (() => { try { return localStorage.getItem(PLAYERS_KEY) === '1'; } catch (_) { return false; } })();
function renderPlayersToggle() {
  const panel = $('playersPanel'), btn = $('btnPlayers'); if (!panel || !btn) return;
  panel.hidden = !showPlayers;
  document.documentElement.dataset.details = showPlayers ? '1' : '0';
  btn.textContent = showPlayers ? 'HIDE DETAILS' : 'DETAILS';
  const fig = $('figures');
  if (fig) fig.textContent = `STATION ${settings.id} · STRENGTH ${String(settings.tx).toUpperCase()} · EDGE ${thr()} dBm · DWELL ${(settings.dwell / 1000).toFixed(1)} S`;
  if (btn.setAttribute) btn.setAttribute('aria-expanded', String(showPlayers));
}
/** The `-NN dBm` edge as the operator types it: digits only, no minus (Tony: "drop the - ... it just makes it harder to
 *  input the number"). 70 means -70 dBm. Returns the negative threshold, or null when it is not a number in range. */
function parseEdge(text) {
  const t = String(text == null ? '' : text).trim().replace(/^[-−]/, '');
  if (!/^\d{1,3}$/.test(t)) return null;
  const n = -Number(t);
  return n >= THR_MIN && n <= THR_MAX ? n : null;
}
const THR_MIN = -95, THR_MAX = -35;   // the same range the drawer's slider allows
/** On the field: MC-armed, or on the air. The RANGE panel is then a readout until the operator holds to edit it (F365). */
function playLocked() { return !!settings.mcArmed || !!settings.live || advertising || advertisingPending > 0; }
// F365 (Tony 2026-09-25): "if operator notices the range is too wide during gameplay, to long hold and be able to edit it".
// Setting up, the panel is editable as before. On the field it is locked until a knock-safe hold opens it (1.5 s, or the
// stronger 5 s while an MC tamper lock runs, A58), then it locks itself again after 10 s idle or on DONE.
let _editOpen = false, _editIdleAt = 0, _rangeIdleMs = RANGE_IDLE_MS;
/** @type {(() => void) | null} the running camera scan's stop. A scan holds an open window: it must still be open when the code is read. */
let _qrStop = null;
function rangeLocked() { return playLocked() && !_editOpen; }
function rangeTouched() { if (_editOpen) _editIdleAt = Date.now(); }
function closeRangeEdit(why) {
  if (!_editOpen) return;
  _editOpen = false; _edgeBad = false;
  const inp = $('thrNum'); if (inp && document.activeElement === inp && inp.blur) inp.blur();
  log(`range editing locked again (${why})`, 'li');
  render();
}
/** "MC", "SET HERE", or "SET HERE · WILL SYNC" while no heartbeat has carried the edit to MC yet. */
function rangeSrcLabel(field) {
  const src = range.src(field);
  if (field === 'tx_power' && !support.txPowerControl) return "THIS PHONE CAN'T SET IT";
  if (src === 'mc') return 'MC';
  if (src === 'station') return range.pending(field) ? 'SET HERE · WILL SYNC' : 'SET HERE';
  // nobody has set it yet: the station's own default (0 = the platform radius, HIGH strength), else a pre-A67 value
  return (field === 'threshold' ? !settings.threshold : settings.tx === 'high') ? 'DEFAULT' : '';
}
/** One on-station change of radius (`threshold`, a stored value; 0 = the default) or strength (`tx_power`, a settings.tx
 *  name). It applies at once (restartIfLive re-keys the advert: byte 14, and the TX power) and is logged for MC. */
function stationEdit(field, next) {
  if (field === 'tx_power' && !support.txPowerControl) return;   // a phone that cannot set its power records no strength edit
  const view = () => (field === 'threshold' ? thr() : (TX_TO_WIRE[settings.tx] || 'high'));
  const before = view();
  if (field === 'threshold') settings.threshold = next; else settings.tx = next;
  save();
  const after = view();
  if (after !== before) {
    const e = range.edit(field, before, after, { locked: a58Locked() });
    log(`${field === 'threshold' ? 'radius' : 'strength'} set here: ${before} → ${after}${e.locked ? ' (while MC-locked)' : ''} · edit #${e.seq}`, 'lk');
  }
  restartIfLive();
}
function renderRange() {
  const box = $('range'); if (!box) return;
  if (_editOpen && (!playLocked() || (!_qrStop && Date.now() - _editIdleAt > _rangeIdleMs))) {
    const idle = playLocked();
    _editOpen = false; _edgeBad = false;
    const i0 = $('thrNum'); if (i0 && i0.blur && document.activeElement === i0) i0.blur();
    if (idle) log('range editing locked again (10 s idle)', 'li');
  }
  const locked = rangeLocked(), onField = playLocked(), mcLock = a58Locked();
  if (locked && _edgeBad) _edgeBad = false;   // a lock ends any half-typed entry
  const inp = $('thrNum');
  if (inp && document.activeElement !== inp && !_edgeBad) inp.value = String(-thr());
  if (inp && inp.setAttribute) inp.setAttribute('aria-invalid', String(_edgeBad));
  const hint = $('rhint'); if (hint) { hint.textContent = _edgeBad ? `TYPE ${-THR_MAX} TO ${-THR_MIN}` : `${-THR_MAX} = TIGHT · ${-THR_MIN} = WIDE`; if (hint.classList) hint.classList.toggle('bad', _edgeBad); }
  if (inp) inp.disabled = locked;
  const word = $('rWord'); if (word) word.textContent = reachWord(thr());
  for (const [id, wider] of [['rMinus', false], ['rPlus', true]]) {
    const step = /** @type {HTMLButtonElement | null} */ ($(id)); if (step) step.disabled = locked || reachStep(thr(), wider) === thr();
  }
  for (const b of (box.querySelectorAll ? box.querySelectorAll('[data-tx]') : [])) b.disabled = locked || !support.txPowerControl;
  if (box.classList) { box.classList.toggle('locked', locked); box.classList.toggle('editing', onField && !locked); }
  if ($('rangeLock')) $('rangeLock').textContent = !onField ? '' : !locked ? ' · EDITING' : mcLock ? ' · LOCKED BY MC' : ' · LOCKED';
  for (const [id, field] of [['thrSrc', 'threshold'], ['txSrc', 'tx_power']]) {
    const el = $(id); if (!el) continue;
    el.textContent = rangeSrcLabel(field);
    if (el.classList) { el.classList.toggle('here', range.src(field) === 'station'); el.classList.toggle('wait', range.pending(field)); }
  }
  const hold = $('rangeHold');
  if (hold) {
    hold.hidden = !locked;
    if (hold.classList) hold.classList.toggle('a58', mcLock);
    const lbl = $('rangeHoldLbl'); if (lbl) lbl.textContent = mcLock ? 'LOCKED BY MC · HOLD 5 S TO OVERRIDE' : 'HOLD TO EDIT RANGE';
    if (hold.setAttribute) hold.setAttribute('aria-label', mcLock ? 'locked by Mission Control: hold five seconds to override and edit the range' : 'hold about one and a half seconds to edit the range');
  }
  const done = $('rangeDone'); if (done) done.hidden = !(onField && !locked);
}
let _edgeBad = false;   // the last entry was refused: the field keeps the stored value, the hint says the range
function commitEdge() {
  const inp = $('thrNum'); if (!inp || rangeLocked()) return false;
  rangeTouched();
  const n = parseEdge(inp.value);
  if (n == null) { _edgeBad = true; log(`radius: type a number from ${-THR_MAX} to ${-THR_MIN}`, 'le'); render(); return false; }
  _edgeBad = false;
  if (n !== settings.threshold) stationEdit('threshold', n); else render();
  return true;
}
/** F365: the RANGE hold. The same knock-safe hold as the hidden door (tapgate.js: one contact held, cancelled by a lift,
 *  a slide off the button or a lost pointer), with a visible fill. 1.5 s opens editing; under an A58 lock only the 5 s
 *  hold does, and the need is read live, so a lock arriving mid-hold cannot be crossed by the shorter one. */
function wireRangeHold() {
  const btn = $('rangeHold'), fill = $('rangeHoldFill');
  if (!btn) return;
  /** @type {any} */ let gate = null;
  let t0 = 0, raf = 0, timer = 0, activePointer = null, activeKey = '';
  const need = () => rangeHoldMs(a58Locked());
  const stop = () => {
    if (raf) cancelAnimationFrame(raf);
    if (timer) clearTimeout(timer);
    raf = 0; timer = 0; t0 = 0; activePointer = null; activeKey = ''; if (gate) gate.cancel(); gate = null;
    if (fill) fill.style.width = '0%';
    if (btn.classList) btn.classList.remove('holding');
  };
  const open = () => {
    _editOpen = true; _editIdleAt = Date.now();
    log(`range editing unlocked on the station${a58Locked() ? ' (MC lock overridden)' : ''}`, 'lk');
    render();
  };
  const check = () => {
    if (!t0 || !gate) return false;
    const now = Date.now();
    if (now - t0 < need() || !gate.held(now)) return false;
    stop();
    if (!rangeLocked()) return true;   // already open, or no longer on the field: nothing to unlock
    open();
    return true;
  };
  const tick = () => {
    raf = 0;
    if (!t0) return;
    const p = Math.min(1, (Date.now() - t0) / need());
    if (fill) fill.style.width = `${Math.round(p * 100)}%`;
    if (check()) return;
    raf = requestAnimationFrame(tick);
  };
  const start = () => {
    if (t0 || !rangeLocked()) return false;
    t0 = Date.now(); gate = createTapHoldGate({ taps: 1, holdMs: need() }); gate.down(t0);
    if (btn.classList) btn.classList.add('holding');
    // a timer as well as the frames: rAF pauses in a background tab, and the hold must still resolve
    const arm = () => { timer = setTimeout(() => { timer = 0; if (t0 && !check()) arm(); }, Math.max(50, need() - (Date.now() - t0))); };
    arm();
    tick();
    return true;
  };
  btn.addEventListener('pointerdown', e => { e.preventDefault(); if (start()) activePointer = e.pointerId; });
  btn.addEventListener('pointermove', e => {
    if (activePointer !== e.pointerId) return;
    const r = btn.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) stop();
  });
  for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'lostpointercapture']) btn.addEventListener(ev, e => { if (activePointer === e.pointerId) stop(); });
  btn.addEventListener('keydown', e => {
    if (e.key !== ' ' && e.key !== 'Enter') return;
    e.preventDefault();   // the repeats of a held Enter too: each would send a `detail === 0` click and skip the hold
    if (!e.repeat && start()) activeKey = e.key;
  });
  btn.addEventListener('keyup', e => { if (e.key !== activeKey) return; e.preventDefault(); stop(); });
  btn.addEventListener('blur', stop);
  // A tap or a knock never opens the range: a pointer click does nothing here. A screen reader cannot hold, and it sends
  // a synthesised click (`detail === 0`), which is already deliberate, so that click opens it, as on BACK TO HUD.
  btn.addEventListener('click', e => {
    if (e.detail !== 0) return;
    e.preventDefault(); stop();
    if (rangeLocked()) open();
  });
}

/** C1 (critical review 2026-09-24): "ROCKET LAUNCHER" ran out of the ring and off the screen. The word may take two balanced
 *  lines, and --len (the longest line it needs, in characters) steps its size down so it stays inside the ring. */
function fitWord() {
  const el = $('team'); if (!el || !el.style) return;
  const words = String(el.textContent || '').trim().split(/\s+/);
  const total = words.join(' ').length, longest = Math.max(1, ...words.map(w => w.length));
  const len = Math.max(longest, words.length > 1 ? Math.ceil(total / 2) : total, 4);
  el.style.setProperty('--len', String(len));
}

/** A56: the powerup station's screen. The item's name in its own colour, AVAILABLE or TAKEN with the countdown, and
 *  a 1 s ring from the first `claiming` advert it hears. */
function renderPowerup() {
  const el = $('pup'); if (!el) return;
  const on = settings.kind === 'powerup' && !!pu.item;
  el.hidden = !on;
  if (!on) { delete document.documentElement.dataset.kindItem; return; }
  const now = stationNow(), v = pu.view(now), item = pu.item;
  document.documentElement.dataset.kindItem = '';
  document.documentElement.style.setProperty('--item', /^#[0-9a-f]{6}$/i.test(item.color || '') ? item.color : 'var(--glow)');
  $('team').textContent = String(item.name || 'POWERUP').toUpperCase();
  el.dataset.pstate = v.available === true ? (v.ringAt != null ? 'claiming' : 'available') : v.available === false ? 'taken' : 'unknown';
  const firstAt = Number(item.first_at_s);
  $('pstate').textContent = v.available === true ? (v.ringAt != null ? 'HOLD STILL' : 'AVAILABLE') : v.available === false ? 'TAKEN'
    : Number.isFinite(firstAt) && firstAt > 0 ? `FIRST DROP AT ${mmss(firstAt * 1000)}` : 'NOT SPAWNED YET';
  $('pnext').textContent = v.available === false && v.nextInMs != null ? `NEXT ${mmss(v.nextInMs + 999)}` : '';
  const ring = $('pring'); const p = v.ringAt != null ? Math.min(1, (now - v.ringAt) / 1000) : 0;
  ring.hidden = v.ringAt == null;
  ring.style.setProperty('--p', p.toFixed(3));
  ring.setAttribute('aria-valuenow', String(Math.round(p * 100)));
}

/** Kind 5 on screen (round 3, 2026-09-24: "the animation should explain what's happening, less labels and icons"). The ring
 *  carries it: the HOLDER's colour fills it to the progress (the claimant while it builds, the owner while it drains, which
 *  is whoever byte 9 names), the RIVAL's colour creeps into the rest, and CSS runs the sweep, the pulse and the standoff off
 *  `data-cstate` on <html>. Words: the owner (in #team, by render()) and the % line. This only feeds numbers. */
function renderControl(isControl, v, heldBy, ended = false, pt = point) {
  const el = $('control'); el.hidden = !isControl;
  const aura = $('aura'), core = $('core');
  if (!isControl) {
    for (const k of ['--hold', '--rival', '--p', '--cspd']) if (aura && aura.style.removeProperty) aura.style.removeProperty(k);
    if (core && core.removeAttribute) { core.removeAttribute('role'); core.removeAttribute('aria-valuenow'); core.removeAttribute('aria-valuetext'); }
    if (_flashAt === 0) $('cpct').textContent = '';
    return;
  }
  const holder = v.team;                          // whose progress the ring is (255 = nobody)
  const hname = holder === STATION_TEAM_ANY ? null : (TEAM_NAME_BY_TID[holder] || `TEAM ${holder}`);
  const key = t => TEAM_KEY_BY_TID[t] || 'any';
  // the rival: the leading team when it is not the holder, else the strongest other team standing there
  const others = Object.keys(pt.counts || {}).map(Number).filter(t => t !== holder && claimable(t)).sort((a, b) => pt.counts[b] - pt.counts[a]);
  const rival = pt.lead != null && pt.lead !== holder ? pt.lead : (others.length ? others[0] : null);
  aura.style.setProperty('--hold', holder === STATION_TEAM_ANY ? 'var(--team-any)' : `var(--team-${key(holder)})`);
  aura.style.setProperty('--rival', rival == null ? 'transparent' : `var(--team-${key(rival)})`);
  aura.style.setProperty('--p', (v.value / 100).toFixed(3));
  // speed is information: more net players, a faster sweep (1.6 s a turn at net 1, floored so a stack does not strobe)
  aura.style.setProperty('--cspd', `${Math.max(0.5, 1.6 / Math.max(1, pt.net)).toFixed(2)}s`);
  $('afront').style.transform = `rotate(${(v.value * 3.6).toFixed(1)}deg)`;   // the standoff dots sit where the fill stopped
  $('cpct').textContent = ended ? 'MATCH OVER'   // F670: the Stick's words; the owner stays the big word
    : v.value === 0 || (heldBy != null && v.value >= 100 && !pt.dir) ? '' : `${v.value}%`;   // 0% and a held 100% say nothing the ring does not
  $('cpct')?.classList?.toggle('over', ended);
  if (core && core.setAttribute) {
    core.setAttribute('role', 'progressbar'); core.setAttribute('aria-label', 'capture progress');
    core.setAttribute('aria-valuemin', '0'); core.setAttribute('aria-valuemax', '100'); core.setAttribute('aria-valuenow', String(v.value));
    const owner = heldBy == null ? 'neutral' : `held by ${TEAM_NAME_BY_TID[heldBy] || `TEAM ${heldBy}`}`;
    core.setAttribute('aria-valuetext', ended ? `match over, ${owner}`   // F670: what the screen says, not the frozen bar
      : `${v.value}% ${hname == null ? 'neutral' : `for ${hname}`}${pt.contested ? ', contested' : ''}`);
  }
  $('ctally').textContent = tallyLine(pt);
  // short on purpose: two points on one id read as ONE point to every player phone; team 2 is what a neutral point broadcasts (F82)
  $('cwarn').textContent = _twin ? `ID ${_twin} USED TWICE · CHANGE ONE IN MC`
    : pt.refusedSeen ? 'TEAM 2 CAN NEVER HOLD A POINT · REASSIGN IN MC' : '';
}

function wire() {
  $('btnStart').onclick = () => ((advertising || settings.live) ? stopAdvert() : startAdvert());
  $('btnMc').onclick = () => connectTypedMc($('mcUrl').value);
  if ($('btnMcMain')) $('btnMcMain').onclick = () => connectTypedMc($('mcUrlMain').value);
  if ($('btnQrMain')) $('btnQrMain').onclick = () => scanUtilityQr();
  if ($('btnMcChange')) $('btnMcChange').onclick = () => { mcFormOpen = !mcFormOpen; render(); };
  if ($('btnPlayers')) $('btnPlayers').onclick = () => { showPlayers = !showPlayers; try { localStorage.setItem(PLAYERS_KEY, showPlayers ? '1' : '0'); } catch (_) { /* ignore */ } render(); };
  if ($('thrNum')) {
    const inp = $('thrNum');
    inp.oninput = () => { rangeTouched(); const v = String(inp.value).replace(/[^0-9]/g, '').slice(0, 2); if (v !== inp.value) inp.value = v; };
    inp.onchange = commitEdge;
    inp.onkeydown = e => { if (e.key === 'Enter' && commitEdge() && inp.blur) inp.blur(); };
  }
  $('btnHud').onclick = () => exitToHud();
  for (const b of document.querySelectorAll('[data-kind]')) b.onclick = () => { settings.kind = b.dataset.kind; save(); restartIfLive(); };
  for (const b of document.querySelectorAll('[data-team]')) b.onclick = () => { settings.team = +b.dataset.team; save(); restartIfLive(); };
  // every chip obeys the RANGE lock (F365), the drawer's too
  for (const b of document.querySelectorAll('[data-tx]')) b.onclick = () => {
    if (!rangeEditAllowed()) return;
    if (!support.txPowerControl) { log('this phone cannot set its transmit power: strength is fixed', 'le'); return; }
    if (TX_TO_WIRE[b.dataset.tx]) stationEdit('tx_power', b.dataset.tx);
  };
  if ($('range') && $('range').addEventListener) $('range').addEventListener('pointerdown', rangeTouched);
  if ($('rangeDone')) $('rangeDone').onclick = () => closeRangeEdit('DONE');
  // the stepper: − tighter, + wider, one word a tap; the same lock as the typed number (F365)
  for (const [id, wider] of [['rMinus', false], ['rPlus', true]]) {
    const step = $(id);
    if (step) step.onclick = () => { if (rangeLocked()) return; rangeTouched(); _edgeBad = false; stationEdit('threshold', reachStep(thr(), wider)); };
  }
  const enter = $('btnEnterAddr');
  if (enter) enter.onclick = () => { _addrOpen = !_addrOpen; if (!_addrOpen) _mcNotice = ''; render(); if (_addrOpen) $('mcUrlMain')?.focus?.(); };
  wireRangeHold();
  $('idMinus').onclick = () => { settings.id = Math.max(1, settings.id - 1); save(); restartIfLive(); };
  $('idPlus').onclick = () => { settings.id = Math.min(65535, settings.id + 1); save(); restartIfLive(); };
  // the slider previews while it moves and records ONE edit on release, from where the drag began
  let sliderFrom = null;
  $('thrRange').oninput = e => { if (!rangeEditAllowed()) return; if (sliderFrom == null) sliderFrom = settings.threshold; settings.threshold = +e.target.value; save(); render(); };
  $('thrRange').onchange = e => {
    const to = +e.target.value, from = sliderFrom;
    sliderFrom = null;
    if (from != null) settings.threshold = from;   // a drag records one edit from its start; refused, it goes back there
    if (!rangeEditAllowed()) { save(); return; }
    stationEdit('threshold', to);
  };
  $('capMinus').onclick = () => { settings.captureS -= 1; clampPace(); /* A77's bounds, as MC and the Stick read them */ point.captureS = settings.captureS; save(); render(); };
  $('capPlus').onclick = () => { settings.captureS += 1; clampPace(); point.captureS = settings.captureS; save(); render(); };
  $('capMinus2').onclick = () => { settings.netCap -= 1; clampPace(); point.netCap = settings.netCap; save(); render(); };
  $('capPlus2').onclick = () => { settings.netCap += 1; clampPace(); point.netCap = settings.netCap; save(); render(); };
  // Between games: hand the point back to nobody without wiping the operator's radius calibration.
  $('btnPointReset').onclick = () => { resetPoint('operator'); restartIfLive(); };
  $('dwellMinus').onclick = () => { settings.dwell = Math.max(0, settings.dwell - 500); presence.dwellMs = settings.dwell; save(); render(); };
  $('dwellPlus').onclick = () => { settings.dwell = Math.min(10000, settings.dwell + 500); presence.dwellMs = settings.dwell; save(); render(); };
  // Calibration: stand where "at the station" should be, holding a player phone, press SET. The threshold
  // becomes that phone's smoothed reading minus 3 dB of slack, and goes out in the advert for every player.
  $('btnSet').onclick = () => {
    if (!rangeEditAllowed()) return;
    const p = presence.players()[0];
    if (!p) { log('SET: no player phone in range to read', 'le'); return; }
    const to = Math.max(-100, Math.min(-30, Math.round(p.rssi) - 3));
    log(`threshold set from player ${p.id}: ${Math.round(p.rssi)} dBm → ${to} dBm`, 'lk');
    stationEdit('threshold', to);
  };
  wireExit();
}

// A41 / field 2026-09-12: a SECOND, DISCOVERABLE exit that needs no drawer -- the judgement call the
// undiscoverable ⓘ gate forced. Getting back to your own HUD is not the anti-cheat concern (the drawer
// still guards KIND/TEAM/ID/THRESHOLD, untouched); the real risk this button opens is a DEPLOYED station
// propped up on the field where any passerby, teammate or opponent could reach it. So it is HELD to
// confirm (a phone jostled in a bag cannot cross it by itself, matching the entry gesture's own hold),
// and `render()` hides it the moment MC has armed this phone as a real field item (`settings.mcArmed`) --
// only a phone nobody has claimed as a station yet (exactly the "stuck by accident" case) shows it. A
// station already in play stays behind the seven-tap gate, same as today.
const EXIT_HOLD_MS = 1200;
function wireExit() {
  const btn = $('exitHud'), fill = $('exitFill');
  if (!btn) return;
  let t0 = 0, raf = 0, deadline = 0, activePointer = null, activeKey = '', firing = false;
  // State is authoritative; `hidden` can lag while native advertising starts after an MC assignment.
  const deployed = () => !!settings.mcArmed || settings.live || advertising || advertisingPending > 0 || btn.hidden;
  const stop = () => {
    if (raf) cancelAnimationFrame(raf);
    if (deadline) clearTimeout(deadline);
    raf = 0; deadline = 0; t0 = 0; activePointer = null; activeKey = '';
    if (fill) fill.style.width = '0%';
    if (btn.classList) btn.classList.remove('holding');
  };
  const fire = () => {
    if (!t0 || firing) return;
    // `render()` hides this control as soon as the station becomes deployed. A hold begun while the
    // phone was idle must not cross that field-safety boundary and pull a newly live station away.
    if (deployed()) { stop(); return; }
    firing = true;
    stop();
    exitToHud();
  };
  const tick = () => {
    if (!t0) return;
    const p = Math.min(1, (Date.now() - t0) / EXIT_HOLD_MS);
    if (fill) fill.style.width = `${Math.round(p * 100)}%`;
    if (p >= 1) { fire(); return; }
    raf = requestAnimationFrame(tick);
  };
  const start = () => {
    // One physical hold owns the deadline. Ignore a second finger / repeated keydown instead of
    // orphaning the first timer and allowing a later hold to inherit an early exit.
    if (firing || deployed() || t0) return false;
    t0 = Date.now();
    if (btn.classList) btn.classList.add('holding');
    deadline = setTimeout(fire, EXIT_HOLD_MS);
    tick();
    return true;
  };
  btn.addEventListener('pointerdown', e => {
    e.preventDefault();
    if (start()) activePointer = e.pointerId;
  });
  btn.addEventListener('pointermove', e => {
    if (activePointer !== e.pointerId) return;
    const r = btn.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) stop();
  });
  for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'lostpointercapture']) {
    btn.addEventListener(ev, e => { if (activePointer === e.pointerId) stop(); });
  }
  btn.addEventListener('keydown', e => {
    if (e.key !== ' ' && e.key !== 'Enter') return;
    e.preventDefault();   // the repeats of a held Enter too: each would send a `detail === 0` click and skip the hold
    if (!e.repeat && start()) activeKey = e.key;
  });
  btn.addEventListener('keyup', e => {
    if (e.key !== activeKey) return;
    e.preventDefault();
    stop();
  });
  btn.addEventListener('blur', stop);
  // Assistive technologies activate a native button with a synthesized click (`detail === 0`) and
  // cannot express a pointer/key hold. That activation is already deliberate confirmation; pointer
  // clicks keep the physical hold requirement and therefore do nothing here.
  btn.addEventListener('click', e => {
    if (e.detail !== 0 || deployed() || firing) return;
    e.preventDefault();
    firing = true;
    stop();
    exitToHud();
  });
}

(async () => {
  applyNativeInset(); wire(); render();
  await loadPlugins();
  // F564: native only (the web shim's model is a user-agent guess), and bounded, so a hung plugin cannot hold the boot
  try { if (plugins.device && isNative()) setDeviceModel(await Promise.race([plugins.device.getInfo(), new Promise(r => setTimeout(() => r(null), 2000))])); } catch (_) { /* the hello just omits it */ }
  try { if (plugins.keepAwake) await plugins.keepAwake.keepAwake(); } catch (_) { /* ignore */ }
  try { if (plugins.beacon) support = await plugins.beacon.isSupported(); } catch (e) { log('isSupported: ' + (e && e.message || e)); }
  if (DEMO) support = { advertising: true, txPowerControl: true, platform: 'stage' };
  _booted = true;
  log(`utility mode · ${support.platform} · advertise ${support.advertising ? 'yes' : 'NO'} · tx control ${support.txPowerControl ? 'yes' : 'no'}`);
  // Bench 2026-10-02: CDP found an empty `window.brx` here (that name is the player app's). Expose the same name,
  // and BEFORE the advert and the scan start (review 2026-10-03: `startAdvert` awaits the plugin too), so a call that
  // never returns cannot hide the one read that answers "is the hill hearing that player?". `diag()` is a plain
  // snapshot: the point, its counts, and every player heard.
  window.brx = { log: logLines, settings, presence, point, diag: utilityDiag };   // the full API replaces it below
  if (settings.live) await startAdvert();   // it was live when the phone last ran: come straight back up
  readBattery().then(b => { lastBattery = b; });
  render();
  const url = mcUrl();
  // Stage/screens.mjs: no real Wi-Fi to a real MC, but `station_config` must still arrive through the REAL
  // wire (`stageMcMessage`, above), not a bare `applyStationConfig()` call -- so the harness gets a fake but
  // otherwise real transport instead of none at all.
  if (DEMO) connectMc(url || 'stage://mc', { wsFactory: stageWsFactory });
  else if (url) { connectMc(url, { trusted: !settings.mc_auto }); if (settings.mc_auto) startUtilityDiscovery(); else waitForNamed(); }   // setup needs WiFi (A13.5); once armed, play does not
  else startUtilityDiscovery();   // utility mode is an explicit choice: auto-join MC when it advertises on this LAN
  if (!plugins.beacon || !support.advertising) log('this phone cannot advertise; check Bluetooth is on', 'le');
  await startScan();
  setInterval(tick, STATION_TICK_MS);
  if (DEMO) seedDemo();
  window.brxUtility = { diag: utilityDiag, settings, presence, point, pu, advert, startAdvert, stopAdvert, render, log: logLines, stationUuid, advertFields, encodeUuid, applyStationConfig, clearedByMc, connectMc, mcMessage: stageMcMessage, exitToHud, get transport() { return transport; },
    // test seam (app/test/utility-join-wiring): `startLanSweep(over)` spreads `over` into the sweep options unchecked
    startLanSweep: startUtilityLanSweep, joinFromMdns, get sweeper() { return _sweeper; },
    // F365 / A67 test seams: the edit model, one on-station edit, the status body a heartbeat sends, the hold's need
    range, stationEdit, statusBody: utilityStatusBody, a58Locked, holdMs: () => rangeHoldMs(a58Locked()),
    // bench 11.4 test seams: the typed-address path, and what the RANGE hold does once held long enough
    connectTypedMc, openRangeEdit: () => { _editOpen = true; _editIdleAt = Date.now(); render(); },
    get rangeEditing() { return _editOpen; }, setRangeIdleMs: ms => { _rangeIdleMs = ms; },
    get support() { return support; }, setSupport: s => { support = { ...support, ...s }; render(); },
    hillEnded: () => hillEnded(stationNow()),   // F670 test seam: the screen gate checks the ended look against it
    applyNativeInset, controlTick, clampPace, applyStationUpdate,   // F658 test seam: MC's powerup update, as onMessage applies it
    tick, onSighting, scanHit, stationNow, useStationClock,   // F590 (3) test seams: one station tick, and the station's own clock   // F420 test seam: screens.mjs fakes window.Capacitor.isNativePlatform, then re-runs this
    plugins };   // F648 test seam: a fake beacon plugin (app/test/utility-advert-retry)
  window.brxUtil = window.brx = window.brxUtility;
})();

/** F440: the recent advert gaps bucketed, so a sparse advertiser reads at a glance ({'<0.5s': 9, '1-2s': 3, ...}). */
function gapHistogram(gaps) {
  const edges = [[500, '<0.5s'], [1000, '0.5-1s'], [2000, '1-2s'], [4000, '2-4s'], [Infinity, '4s+']];
  const out = Object.fromEntries(edges.map(([, k]) => [k, 0]));
  for (const g of gaps) out[edges.find(([e]) => g < e)[1]]++;
  return out;
}

/** The station's state as plain data, for a CDP read in the field (window.brx.diag()). */
function utilityDiag() {
  const now = stationNow();
  return {
    kind: settings.kind, id: settings.id, team: settings.team, game: settings.game, threshold: thr(), live: !!settings.live, advertising,
    ...(settings.kind === 'control' ? { follows: follower.follows, hillGame: hillGame(), ring: follower.summary(point, now) } : {}),   // F658
    ...(settings.kind === 'powerup' ? { follows: puFollower.follows, puGame: puGame(), puGames: puFollower.summary(pu, now) } : {}),   // F658
    point: settings.kind === 'control' ? { owner: point.owner, capturing: point.capturing, progress: Math.round(point.progress), contested: point.contested,
      counts: { ...(point.counts || {}) }, holdMs: { ...point.holdMs }, ownMs: { ...point.ownMs } } : null,
    players: presence.players().map(p => ({ id: p.id, team: p.team, alive: !!(p.state & PLAYER_STATE.alive), present: !!p.present,
      rssi: Math.round(p.rssi), median: Number.isFinite(p.median) ? Math.round(p.median) : null, ageMs: now - p.seenAt, game: p.game,
      // F440: how often this phone is heard: the recent gaps between its adverts, the worst, and the median
      gaps: [...(p.gaps || [])], gapMax: p.gaps?.length ? Math.max(...p.gaps) : null,
      gapMedian: p.gaps?.length ? [...p.gaps].sort((a, b) => a - b)[Math.floor(p.gaps.length / 2)] : null,
      gapHistogram: gapHistogram(p.gaps || []), inCircle: !!p.inCircle, fading: !!p.fading })),
    log: logLines.slice(-40),
  };
}

/** The stage harness: three fake player phones on a 250 ms timer — one close, one far, one drifting across the threshold. */
function seedDemo() {
  const t0 = Date.now();
  // 19 stays tid 2 and DOWN (the respawn demo); 31 is the opposing CLAIMABLE team a control point needs —
  // tid 2 can never hold a point (F82), so without it the contest could not be demonstrated at all.
  const fake = [{ id: 7, team: 1, alive: true, rssi: () => -58 }, { id: 19, team: 2, alive: false, rssi: () => -80 },
                { id: 23, team: 1, alive: true, rssi: () => -74 + 9 * Math.sin((Date.now() - t0) / 4000) },
                { id: 31, team: 0, alive: true, rssi: () => -70 + 14 * Math.sin((Date.now() - t0) / 11000) }];
  setInterval(() => {
    const now = stationNow();
    // A86: every fake phone's match puts this station in play (every kind bit, its id bit).
    // A56: `bits`/`value` let a stage step make a fake phone CLAIM a powerup station (`claiming`/`claim_ready`, station id)
    for (const f of fake) onSighting([encodeUuid({ role: 'player', id: f.id, kind: 0, team: f.team, state: (f.alive ? PLAYER_STATE.alive : 0) | (f.bits || 0), value: f.value || 0, seq: 0, game: settings.game, scopeKinds: 7, scope: 1 << (settings.id % 16) })], f.rssi() + (Math.random() - .5) * 2, now);
  }, 250);
  window.brxUtilityFake = fake;
}
