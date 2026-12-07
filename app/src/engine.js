// BRX node engine — docs/spec/node.md (contracts A6). DOM-free, BLE-free, transport-free.
//
// Inputs:  BRX frames (feedFrame), MC messages (onMcMessage), hydration (hydrate), clock ticks (tick),
//          BLE link events (onBleConnected / onBleDropped), app-lifecycle (resume).
// Outputs: frames to write (writer(frames[])), persisted facts (emit(fact)), non-fact reports
//          (report(kind, body)), and a render-able snapshot (state()) with a change callback.
//
// Every write to the gun goes through `writer`; the engine never composes a frame except the
// literal templates (`$SFLASH,*`, `$PLAYX,0,*`, the stun cue `STUN_PLAY`), the pre-config probe set
// (contracts §3/§8), and the `HILL_CUES` literals in hill.js (the fallback for a bundle compiled before MC shipped
// the hill cues from `presentation.EVENTS`; A8).

import * as W from './transport/envelope.js';   // single source for the contracts §9 constants
import { ANNOUNCE_GAP_MS, PLAY_GAP_MS, SPAWN_KILL_WINDOW_MS, READOUT_LEAD_MS, READOUT_BLINK_GAP_MS, READOUT_STEP_MS, READOUT_BLINK_MS, READOUT_MIN_GAP_MS, READOUT_HOLD_S, TRIGGER_AFTER_PROTECT_MS, SIR_NO_POOL_FNS, SIR_GRANT_FNS, PANIC_SEQUENCE, TEAM_NAMES, TEAM_KEYS,
  BEACON_DEDUPE_MS, STATION_TEAM_ANY } from './transport/contract.gen.js';
// F354 (types.py SIR_NO_POOL_FNS / SIR_GRANT_FNS, the sets compile.py builds by): a no-pool word registers a `$HIR`
// and moves no pool, so it latches but never names who did damage; a grant word (heals, armour, shields) HELPS its
// target, so it is never the damage behind a drop or a kill. The cell decides, never the protocol alone.
export { SIR_NO_POOL_FNS, SIR_GRANT_FNS };
import { stationView, configGameByte, respawnStation } from './beacon.js';   // utility-item presence (docs/spec/utility.md)
import { Announcer, clipMs, clipId, CLIP_MS } from './announcer.js';
import { PlayQueue, isQueueSlotPlay, playSlotFrames } from './play-queue.js';   // ARCH-3: the gun's audio model and its play queue
export { isQueueSlotPlay, playSlotFrames };
import { LANE_HERO_MS, LANE_HILL_CLEAR_MS, redeployOutMs } from './lanes.js';
// A56 (S58): the player's side of the powerups (docs/spec/powerups.md) lives in powerup-player.js; its constants are
// re-exported here so every existing `from './engine.js'` import keeps working.
import { PU_RESERVE, PU_LOST_AT_DEATH, PU_ACTIVE_CARD_MS, PU_WEAPON_SWAPS, PU_STACK_CAP_X, OVERSHIELD_AMOUNT, OVERSHIELD_DECAY_PER_S, PU_SELECT_DEBOUNCE_MS, PU_ANNOUNCE_MS, PU_ANNOUNCE_LATE_MS, PU_READY_MS, PU_NEAR_DB, POWERUP_EXIT_DB, POWERUP_DWELL_MS, POWERUP_NO_ANSWER_MS, POWERUP_READY_LATCH_MS, PU_ADVERT_STALE_MS, OVERSHIELD_GRANT_MS, OVERSHIELD_HIR_WAIT_MS, PU_BACK_RETRY_MS, OVERSHIELD_OFF_RETRIES, PU_BACK_TRIES, OVERSHIELD_ECHO_MS, puSpawnIndex, puSpawnAt, PU_COUNT_REPAIRS, burstWithHeld, PlayerPowerups } from './powerup-player.js';
import { SPAWN_WAIT_MS as GUN_SPAWN_WAIT_MS, spawnFireEdge, weapTiming } from './gunmodel.js';
/** Emulator 2026-11-09 (brx2; to be confirmed at bench SR23): the gun's own wait after `$SPAWN`. False turns off every use of
 *  it (the ready cue and the dead lever), if the bench refutes it. */
const GUN_SPAWN_WAIT = true;
/** brx1 2026-11-09: the gun's wait starts when IT reads `$SPAWN`, after the link sends the frame, so the stamp is the frame's
 *  send plus this much air time (one BLE connection interval and the gun's parse, generous). Late is safe; early is the bug. */
export const GUN_SPAWN_AIR_MS = 60;
/** The swap timer (`_gunSwapReadyAt`) counts a live pull still held as ending now, but no later than this after its last
 *  round: the link loses a few `$BUT,0,0` releases (7 of 1068 on 2026-11-01), and one must not hold SWITCHING up for ever. */
// Bench 2026-11-14: one ALT press reached the phone as press, release (+137 ms), press (+138), release (+142). A press of
// ALT or the lever this soon after that button's release is contact bounce. The trigger has no such guard: the gun fires
// on its own trigger edges, so the phone counts every one it reports.
export const BUTTON_BOUNCE_MS = 40;
export const SWAP_HELD_MAX_MS = 5000;   // emulator 2026-11-09: the gun's own wait after `$SPAWN` (bench SR23)
import { Reconcile } from './reconcile.js';   // S7.1: the relink reconcile (its window, RECONCILE_MS, begin and end)
import { HillListener } from './hill.js';
export { HILL_CUES } from './hill.js';
import { Ammo, TRIGGER_NO_FIRE_MS, HEAT_LOCKOUT, ACC_ECHO_MS } from './ammo.js';   // F259/F164: the magazine account and the counts per slot
import { perkForHealth } from './health.js';   // the one Shields rule: the console and the server read the same three numbers
export { TRIGGER_NO_FIRE_MS, ACC_ECHO_MS, OVERHEAT_CAP_MS, HEAT_STALE_MS, OVERHEAT_SHOWN_MS, ENERGY_REFILL_MAX_MS } from './ammo.js';
export { PU_RESERVE, PU_LOST_AT_DEATH, PU_ACTIVE_CARD_MS, PU_WEAPON_SWAPS, PU_STACK_CAP_X, OVERSHIELD_AMOUNT, OVERSHIELD_DECAY_PER_S, PU_SELECT_DEBOUNCE_MS, PU_ANNOUNCE_MS, PU_ANNOUNCE_LATE_MS, PU_READY_MS, PU_NEAR_DB, POWERUP_EXIT_DB, POWERUP_DWELL_MS, POWERUP_NO_ANSWER_MS, POWERUP_READY_LATCH_MS, PU_ADVERT_STALE_MS, OVERSHIELD_GRANT_MS, OVERSHIELD_HIR_WAIT_MS, PU_BACK_RETRY_MS, OVERSHIELD_OFF_RETRIES, PU_BACK_TRIES, OVERSHIELD_ECHO_MS, puSpawnIndex, puSpawnAt, PU_COUNT_REPAIRS } from './powerup-player.js';
import { MEDALS } from './transport/contract.gen.js';
import { QUERY_FRAME, PROBE_LIFE, STUN_PLAY, PAIN_STALE_MS, DEATH_LATE_WRITE_MS, SHIELD_CHARGING_MIN_MS, PLAY_QUEUE_STALE_MS, PLAY_SETTLE_MS, MUST_HEAR_MAX_STOPS, DEATH_BODY_STOP_MARGIN_MS, DEATH_BODY_STOP_MIN_LEFT_MS, EVENT_MIN_GAP_MS, PAIN_GAP_MS, TEAM_REPAINT_MS, LOW_HEALTH_HP, HURT_DEBOUNCE_MS, HURT_MAX_WAIT_MS, SHIELD_REGEN_DELAY_MS, SHIELD_REGEN_GRANTS, SHIELD_REGEN_STEP_MS, SHIELD_REGEN_MAX_GRANTS_SLACK, SELF_HIT_ECHO_MS, SHIELD_LOOP_MS, CALLOUT_NAME_GAP_MS, MEDAL_GAP_MS, READOUT_COALESCE_MS, CONTROL_STALE_MS, RARE_GUARD_MS, STUN_DEFAULT_S, DOT_ECHO_MS, DOT_KILL_MS, ACC_WRITE_MIN_GAP_MS, ACC_VERIFY_GRACE_MS, ACC_HOLD_MS, ACC_CEILING_IDX, RECOIL_SETTLE_MIN_MS, RECOIL_CLEAN_ROUNDS, RECOIL_HEAVY_EXTRA_ROUNDS, RECOIL_REF_DMG, RECOIL_RELEASE_MARGIN_MS, SMOKE_MS, SMOKE_PAIR_MS, PRESENCE_SIGHT_WINDOW_MS } from './transport/contract.gen.js';   // seams review 2026-10-10 #3: the engine tunables, one copy shared with the bench stage (mcp/brx_mcp/mc/types.py)
// Re-exported so the existing `from './engine.js'` imports keep working.
export { PROBE_LIFE, PLAY_QUEUE_STALE_MS, TEAM_REPAINT_MS, CONTROL_RECONNECT_MS, DOT_ECHO_MS, DOT_KILL_MS, ACC_WRITE_MIN_GAP_MS, ACC_VERIFY_GRACE_MS, ACC_HOLD_MS, RECOIL_SETTLE_MIN_MS, RECOIL_CLEAN_ROUNDS, RECOIL_HEAVY_EXTRA_ROUNDS, RECOIL_REF_DMG, RECOIL_RELEASE_MARGIN_MS, SMOKE_MS, SMOKE_PAIR_MS } from './transport/contract.gen.js';
const MEDAL_KIND = Object.fromEntries(MEDALS.map(m => [m.key, m.kind]));   // first | multi | streak (Tony's ladder)   // docs/announcer.md "The three lanes": when a spree's HERO ends   // the ONE announcer queue: every voice line and banner (docs/announcer.md)
export const C = {
  STATUS_HEARTBEAT_MS: W.STATUS_HEARTBEAT_MS, SYNC_FRESH_MS: W.SYNC_FRESH_MS, FEEDBACK_MAX_AGE_MS: W.FEEDBACK_MAX_AGE_MS,
  LATE_ARM_GRACE_MS: W.LATE_ARM_GRACE_MS, DEATH_LATCH_MS: W.DEATH_LATCH_MS, RESYNC_PROBE_S: W.RESYNC_PROBE_S,
  CONFIG_TTL_MS: W.CONFIG_TTL_MS,
};
export const SFLASH = '$SFLASH,*';
export const PLAYX = '$PLAYX,0,*';
/** Tony 2026-11-08: the phone owns the weapon swap. The trigger held for a swap or a weapon delay (fn 98: no fire), and ALT
 *  unbound (fn 98 is silent; 99 plays a "disabled" chirp on every press, bench 2026-11-08). */
export const TRIGGER_HOLD = '$BMAP,0,98,,,,,*';
export const ALT_UNBOUND = '$BMAP,1,98,,,,,*';
export const ALT_RELOAD = '$BMAP,1,97,,,,,*';   // Easy Reload: ALT is the gun's reload (fn 97)
/** Codex 2026-11-08: the least time between two trigger-binding repairs (`_bindTick`), so a link that keeps failing is not flooded. */
export const BIND_RETRY_MS = 500;
/** The command word of a `$…` frame, or '' -- `$DPLAY,A10,4,*` -> 'DPLAY'. A gun<->radio control frame
 *  (`$!…`, `$^…`, `$&…`) keeps its prefix so it never matches a real command by accident. Whitespace and a
 *  `*` that ends the word are stripped, so `$DPLAY*` or `$ DPLAY,*` cannot slip past the deny list. */
export function frameCommand(f) { return typeof f === 'string' && f[0] === '$' ? f.slice(1).split(',')[0].trim().replace(/\*+$/, '').trim().toUpperCase() : ''; }
/** True when the node must never write this frame (transport-hardening.md §4): the word is on the generated
 *  deny list, or it is a gun<->radio module control frame. */
export function deniedCommand(f) { const w = frameCommand(f); return !!w && (W.NODE_DENIED_COMMANDS.has(w) || '!^&'.includes(w[0])); }
export const PROBE_FW = ['$STOP,*', '$PHONE,*', '$VERSION,*'];

const PHASES = ['idle', 'connected', 'kitted', 'lobby', 'armed', 'live'];
const TEAM_NAME = Object.fromEntries(TEAM_NAMES.map((name, tid) => [tid, name]));
// How long the HUD shows the ALT indicator before giving up on a confirmation.
// The gun only volunteers $ALCD on a SHOT, so a swap is confirmed by the next trigger pull and this
// window is a display timeout, nothing more. On expiry the indicator simply clears — the HUD keeps
// showing the slot the GUN last reported. It deliberately does NOT guess a new slot: $BUT,1 is
// "alt-fire", which is also the native 3s indoor/outdoor toggle and is remapped to RELOAD by the
// easy_reload perk, so a press is not proof a weapon changed (review 2026-08-31).
// node.md §3.11: how long the engine must have been ASLEEP before a foreground counts as a suspension.
// `resume()` fires on every `visibilitychange` and `pageshow`, which includes a notification shade, a
// glance at the lock screen and an app switch of half a second — none of which froze the webview. A
// reconcile costs the player RECONCILE_MS disarmed, so running one on a phone that never stopped ticking
// is a mid-fight disarm on demand (review 2026-09-12; it was also a free full magazine until F164 made the
// re-arm restore the live counts). The engine ticks at 250 ms, so 5 s is ~20 missed ticks: a real freeze, never jitter.
const RESUME_GAP_MS = 5000;
// B4: how long the gun may go completely silent (no frame of any kind — not even the ~30 s $VOLTS
// telemetry) while `bleUp` is still true before the watchdog treats it as dead and forces a reconnect.
// Set well above the $VOLTS cadence (protocol: "only reliably returned at good RSSI") so a couple of
// missed samples at the edge of range never trips it, while still catching a truly stale link inside a
// normal-length match.
// Shipped at 75 s and raised to 150 s (~5 cadences) by the round-1 polish review 2026-09-12: 75 s is
// only ~2.5 cadences, so a healthy-but-marginal link whose player happened to take no hits and fire no
// shots for 75 s was force-disconnected — and what follows is not free. `rc.begin()` disarms
// both slots for RECONCILE_MS, a mid-firefight disarm. (`rc.end()` used to re-arm from
// `frames.spawn`'s $AMMO as well, a free full magazine; F164 made it restore the live counts.)
// 150 s is still a DESK number: only a gun at the edge of range can say what the real silence
// looks like, which is FOLLOWUPS F136 (the B4 bench item, with the 20-minute two-node soak).
const LINK_STALE_MS = 150000;
// 🔴 ...and it SHIPS OFF (round-2 fix pass I, 2026-09-12). 150 s is a desk number, `$VOLTS` is the only
// idle traffic the threshold can be measured against and it is unreliable at exactly the marginal RSSI
// this is supposed to catch, and a FALSE trip is not free: `rc.begin()` disarms both slots for
// RECONCILE_MS, a mid-firefight disarm. (Since F164 the re-arm restores the live counts, not a free spawn
// magazine and reserve, so the disarm is the whole cost.) The player it would hit is
// a defender at the edge of range who neither fires nor is hit: the one the watchdog is least able to
// tell from a real drop. So the mechanism stays (and stays tested — the B4 suite sets the flag on), but
// nothing trips until the bench gives it a measured number. Gate: FOLLOWUPS **F163**, the B4 bench item
// with the 20-minute two-node soak.
const LINK_WATCHDOG_ENABLED = false;
const HEADSET_REBLINK_MS = 120000;   // re-paint the DOWN out-blink every 2 min (< the ~160 s blink count) so a long scanner walk stays lit
const VOICE_DEBOUNCE_MS = 400;       // Tony 2026-11-22: each VOICE step on the KIT screen plays a line on the gun; a thumb stepping past five voices sends only the one it stops on
const PICK_DEBOUNCE_MS = 400;        // A26 (S20): a WEAPON pick equips AND arms it for test-firing, so every tap costs an MC round-trip and a $WEAP write on the gun. Scrolling the rack must not spam either: only the last row tapped inside this window is sent (loadout.md §4.5)
export const RESULT_SETTLE_MS = 30000;     // A24/node.md §3.13: after the whistle the results screen says PENDING for this long; only
                                    // then, and only with MC unreachable, does it say MC NOT REACHED. It NEVER says lost.
const TRYOUT_ARM_MAX_MS = 3000;     // F147: past this with no confirming $ALCD/$LCD, assume the write took anyway — same
                                     // "the real duration has never been timed" precedent as `switchWindowMs()`, so SWITCHING… never hangs forever
// DRY-5 (Tony, 2026-10-11): the ONE low-health rule. The voice line, the headset frame and the HUD (LOW tag, red vignette, low bar,
// via `state().lowHealth`) all read this, so a pool of any size is low at 14 HP and not at 15.
export const isLowHealth = hp => hp > 0 && hp < LOW_HEALTH_HP;
export const SHIELD_REGEN_WRITE_BUDGET = SHIELD_REGEN_GRANTS + 2;   // one recharge, `shield_charging` to `shield_online` inclusive
// F348 (Tony, live match 2026-09-24: "you can die from a couple hits right after spawn"): a Shields life starts at
// FULL shield, Halo's rule. `$SPAWN` leaves the shield POOL at 0 on hardware ($PSET t5 is a ceiling), so every
// spawn and revive burst ends with one additive `$LIFE,0,0,<max>,*` that the gun clamps at t5. The gun answers it
// with `$HP`; that rise is the spawn fill, not a recharge, so it says nothing. The fill stays pending until a `$HP`
// shows the shield, with no time limit (`_hpFillCheck`, review 2026-10-04).
export const SPAWN_SHIELD_FULL = true;
/** F209: the longest a spawn or revive stays hit-protected (`$TMP` t8 = -100, F121 rebuild) when the gun has not fired sooner. Its
 *  first shot proves the weapon is live and arms at once. 2100 ms is hud/moments.js `_redeploy`, the REDEPLOYED overlay
 *  (gone at 2100 ms): the window in which Tony was hit. On the wire (rings 2026-09-16) `$BMAP,0,0` left at most
 *  ~1.5 s after the write started, so the cap never arms before the trigger is mapped; the real table's ~10
 *  frames then land over ~0.6 s more. */
export const SPAWN_PROTECT_MAX_MS = 2100;
/** 2026-09-19 respawn profiles (Tony; contracts.md §3). A bundle with `respawn_profile` never ends protection on a
 *  shot: a TIMED spawn or revive (in place) holds the trigger until `trigger_ms` and carries protection only when the
 *  game sets it; a STATION revive maps the trigger at once and shows a shield on the headset until
 *  `station_protect_ms`. An older bundle keeps the path above. The shield re-assert after a hit is gated to one per this. */
export const SHIELD_REASSERT_MS = 500;
/** 2026-09-19 (Tony, field: at go-live he held full auto on the other team and they were still protected). At match
 *  start everyone is equal: the live `$SIR` table goes on the gun this long before go-live, while the head still
 *  holds every trigger, so every player is hittable AND can fire at the same moment. The T-0 spawn carries no t8. */
export const PRE_ARM_TABLE_MS = 3000;
// F416 (P0, bench part 1, 2026-09-26): a spawn or revive write that fails is CHECKED, never left. See `_writeLife`.
/** EFF-1: the longest an unchanged state goes unsaved (the blob's age must stay far below CONFIG_TTL_MS). */
export const SAVE_HEARTBEAT_MS = 10000;
/** F493: the longest a queued spawn/revive burst holds the weapon delay and the protection release (`_lifeBurst`). A
 *  burst that neither reaches the gun nor settles by then (a lost queue timer) must not hold the trigger for ever. */
export const LIFE_BURST_HOLD_MAX_MS = PLAY_QUEUE_STALE_MS + 2000;
/** F437 (bench 2026-10-02) + F416: an interrupt-slot `$PLAY` (token 1, e.g. the klaxon `$PLAY,U16,4,6,,,,,*`) and a
 *  queue-slot one (token 4, e.g. the spawn line `$PLAY,,4,6,VAI,,,,*`) as ONE two-slot frame, `$PLAY,U16,4,6,VAI,,,,*`:
 *  Callsign's own game-end form (`$PLAY,VSF,4,6,JAY,,,,*`, a sting plus "victory", both played; docs/manual/sound.md
 *  "Two slots at once"). The first frame's volume and priority stand. Null when the two do not fit one frame (the
 *  interrupt frame already has a token 4, the queue frame a token 1, or the tail tokens differ). PURE. */
export function twoSlotPlay(interrupt, queued) {
  if (typeof interrupt !== 'string' || typeof queued !== 'string' || !interrupt.startsWith('$PLAY,') || !queued.startsWith('$PLAY,')) return null;
  const a = interrupt.split(','), b = queued.split(',');
  if (a.length !== b.length || a.length < 6) return null;
  if (!(a[1] || '').trim() || (a[4] || '').trim() || (b[1] || '').trim() || !(b[4] || '').trim()) return null;
  if (a.slice(5).join(',') !== b.slice(5).join(',')) return null;
  const t = a.slice(); t[4] = b[4];
  return t.join(',');
}
export const SPAWN_CHECK_MS = 400;        // after the failed write, this long before the node asks the gun
export const SPAWN_ASKS = 2;              // probe writes before the check says the gun cannot be asked (HUD warning)
export const SPAWN_ASK_GAP_MS = 1000;
export const SPAWN_ANSWER_MS = 1500;       // a delivered probe that gets no `$HP` in this long counts as unanswered
export const SPAWN_RESENDS = 2;           // bounded burst or weapon repairs before HOST: FORCE RESPAWN
export const SPAWN_RESEND_WAIT_MS = 1500; // a re-send's own answer gets this long before the next one
// Review r1: the check holds a 0-pool death at most this long from the first lost write. Past it the pool books as it
// always did (the auto-respawn is the cure), so a gun that never answers can never leave an undying player at 0.
export const SPAWN_CHECK_MAX_MS = 8000;
/** Bench 2026-11-14: how long a 0 pool after our own failed spawn/revive write (`_writeBugged`) is held as no death. Time
 *  for the host to RESYNC GUN or FORCE RESPAWN. Never an undying player: after it, a 0 pool books as usual. */
export const WRITE_BUG_HOLD_MS = 60000;
/** F493 r4: the most link-down time one spawn check is credited (`_spawnCheckLive`). The window does not age while the
 *  link is down, but a gun that never comes back still ends the check, and the HOST: FORCE RESPAWN warning with it. */
export const SPAWN_CHECK_LINK_CREDIT_MAX_MS = 60000;
// F416 part 2: a continuous station scan starves GATT writes on Android (F342, brxlink.js header). The scan closes
// from T-PRE_ARM_TABLE_MS until this long after the spawn or revive write settles (`state().radioQuiet`), and while a
// spawn check is open. Each part is bounded: a write's window by RADIO_QUIET_MAX_MS, a check by SPAWN_CHECK_MAX_MS.
// The player advert (app.js `syncPlayerAdvert`) keeps running: it is an advertise, not scan results on the JS bridge,
// which is the load F342 measured.
export const RADIO_QUIET_AFTER_MS = 1500;
export const RADIO_QUIET_MAX_MS = 10000;  // a write whose promise never settles cannot hold the scan shut for ever
export { SPAWN_KILL_WINDOW_MS };
/** The down-screen warning levels: 1 = the normal line, 2 = larger and pulsing, 3 = maximum (held for the match). */
export const DOWN_WARN_MAX = 3;
/** F208: how long a live gun may say nothing at all before its pool is called stale. An idle gun in app mode
 *  sends only `$VOLTS`, and the captures put that at ~60 s, not 30 s (2026-08-23 two-tagger combat: 60.1, 60.2,
 *  60.2 s apart, one gap of 120.3 s where a sample went missing at close range; 2026-09-13 field ring: 60.2 s).
 *  185 s lets two samples in a row go missing before it says so. Display only: nothing is written to the gun. */
export const GUN_QUIET_STALE_MS = 185000;
/** F208: unanswered pulls in a row, with no `$HP`/`$LCD`/`$ALCD` between them, before the pool is stale. One is a
 *  charge hold or a fire-rate gap; three is a gun that does not fire (2026-09-13: ROCCO pulled for 105 s). */
export const NO_FIRE_PULLS = 3;
/** F264 (bench 2026-09-18): a player was dead on the gun and alive on the HUD for 94 s, and nothing self-healed
 *  it. `poolStale()` said `no_fire` 16 s in and again a minute later; nothing acted on it either time. The node
 *  now acts -- but it ASKS FIRST, because `no_fire` has two proven causes and only one of them wants a revive:
 *
 *    1. The gun died and the killing `$HP`/`$LCD` never reached the node. The gun is in its own dead state:
 *       still linked, still sending `$VOLTS`, still reporting `$BUT,0,1`, and answering a pull with nothing.
 *    2. The node's magazine account is AHEAD of the gun's (the other stall that night: a reload that timed out
 *       at `0 -> 12 of 32`, so the node believed 12 rounds the gun did not have). The player is alive.
 *
 *  A revive is right for (1) and wrong for (2): it would hand a live player a free life and lose the death. So
 *  the node asks, and acts only on the answer.
 *
 *  THE NODE NEVER REVIVES ON NO EVIDENCE. If nothing answers, the cure does NOTHING, says so in the status
 *  heartbeat so the operator's board can tell them to press FORCE RESPAWN, and logs the values. A blind revive
 *  would hand a free life to a player whose gun was merely empty with a stale belief behind it (Tony, 2026-09-18).
 *
 *  ⚠ TWO PROBES, AND THEY ARE NOT INTERCHANGEABLE. Measured on hardware, two taggers, v4.32, 2026-09-19:
 *   - `$LIFE,0,0,0,*` adds nothing to any pool. It answers **immediately** with `$HP`, from a LIVE gun (its
 *     unchanged pools) AND from a DEAD one (`$HP,0,0,0`). Positive evidence in both states, short reply, no side
 *     effect. It is THE detector, and it needs no new code at all: `_onHp` already books the death from a zero.
 *     ⚠ The same command word is also a REVIVE: `$LIFE,<hp>,0,0,1,*` brought a cleanly killed gun all the way
 *     back on the bench (2026-09-19) with no `$SPAWN` at all, keeping its magazine and its `$TMP`, in two frames
 *     against the revive head's seventeen. It is NOT built and must not be: it was measured on a cleanly killed
 *     gun, not on one in the F264 stall, and those may not be the same condition (F264 carries the gate). What it
 *     does mean is that the revive head is the only PROVEN cure here, which is a smaller claim than the only
 *     possible one -- do not let any comment in this file grow into the larger one.
 *     Measured against a live gun as the control, both the bare `$LIFE,*` and this all-zero form. An earlier
 *     disassembly reading had a dead gun reporting by SILENCE; the bench retired it and `protocol/brx-protocol.md`
 *     now carries the measurement. Nothing here rests on the disassembly any more.
 *   - `$QUERY,*` answers its `$LCD` at once, and that `$LCD` is the ONLY frame carrying the MAGAZINE, which is
 *     the one thing that tells an empty gun from a stuck one. But its status-array BODY arrives about 2 s later
 *     with NO trailing `*`, and **a dead gun holds its print loop for those 2 s** (a live gun: about 30 ms). That
 *     is the `$DPLAY` failure shape in miniature, which is why `$DPLAY` is on the deny list at all. So `$QUERY`
 *     never goes to a gun that might be dead. The cure and F416 send it after a positive health read.
 *  ⚠ `$QUERY` CANNOT prove the `$SIR` table: nothing reads that back (transport-hardening.md §6). Nothing here
 *  implies the hit table is verified. The `$QUERY` token map is confirmed by SHAPE only, on an unconfigured gun
 *  (levers claim 19), so `_probeShapeOk` checks the shape and refuses a reply that does not fit. */
export const REBOOT_WAIT_MS = 20000;  // F532 (after F542): the longest a reboot check waits for the shared $QUERY to be free
export const REBOOT_ASKS = 3;           // F532 review: `$QUERY` asks before a silent or refused reboot check heals
export const QUERY_REPLY_MS = 1500;      // how long a probe has to answer before it counts as lost. Measured: `$LIFE`'s `$HP` and `$QUERY`'s `$LCD` are both IMMEDIATE, so this is slack, not a deadline
export const OPERATOR_PROBE_WRITE_MS = 5000; // bounded wait for the serialized BLE queue before F287's answer clock starts
/** The `$QUERY` status-array BODY, measured at about 2 s behind on a dead gun. It is deliberately NOT inside
 *  `QUERY_REPLY_MS`: the `$LCD` has already decided by then, and the body is only ever a corroborating HINT. */
const QUERY_BODY_MS = 2600;
export const CURE_ASKS = 2;              // probes before the cure gives up: one lost notification is ordinary, two in a row is not
export const CURE_COOLDOWN_MS = 30000;   // the floor between cures, ACROSS lives
/** F264: the divergence poll. The gun's outbound stream does NOT stop in this fault (`$VOLTS` kept arriving
 *  through both proven stalls), so a "gun has gone quiet" watchdog can never catch it and `no_fire` needs the
 *  player to pull a dead trigger three times. Polling catches the same divergence with nobody pulling anything.
 *  Tony approved 20 s (2026-09-18). The heartbeat sends `$LIFE` and NEVER `$QUERY` (bench 2026-09-19: a dead
 *  gun holds its print loop 2 s on a `$QUERY`, and a heartbeat is exactly the thing that would hit a dead gun
 *  over and over). LIVE MATCH ONLY. */
export const QUERY_POLL_MS = 20000;
/** F272: a LIVE, alive gun that has said nothing for this long gets an all-zero `$LIFE` proof-of-life read.
 *  The first read is repeated after `GUN_PROBE_GAP_MS`; after the second write has had
 *  `GUN_PROBE_REPLY_MS` to answer, continued silence is the affirmative lock-up verdict. */
export const GUN_SILENT_MS = 8000;
export const GUN_PROBE_GAP_MS = 3000;
export const GUN_PROBE_REPLY_MS = 1000;
export const GUN_RECOVERY_RETRY_MS = 1000;
export const GUN_RECOVERY_MAX_WRITES = 3;
/** F264 ⚠ A HAZARD WITH A NAME, AND THIS IS THE ONLY READING OF IT. `PROBE_LIFE` and every shield-regen grant are
 *  BOTH `$LIFE` frames, so the command WORD cannot tell a question from a pool change. On the wire they are still
 *  distinguishable, but only by VALUE: a `$LIFE` whose pool tokens are all zero or absent moves nothing, by
 *  definition, so it can never be a grant. Nothing makes a reader look, which is how five S29 tests went red the
 *  hour the probe shipped (2026-09-19): they counted `$LIFE` writes and counted probes as grants.
 *
 *  So every counter of `$LIFE` frames goes through this one predicate -- here, in the stage, in the tests, and in
 *  anything that reads a frame ring later. `engine.test.mjs` scans the source and fails on a `$LIFE` filter that
 *  does not. `protocol.is_pool_probe` is the Python twin.
 *
 *  ⚠ IT CANNOT BE FIXED ON THE WIRE. We never modify firmware, the command set is fixed, and `$LIFE` is the only
 *  command that answers with the POOLS and changes nothing: `$PING` answers `$PONG` with no pools, `$VERSION`
 *  carries none. So the ambiguity is permanent, and it reaches the diag tool and any future log scan, which no
 *  test of ours can guard. It wants a FOLLOWUPS hazard row, not only this comment.
 *
 *  ⚠ And it cuts the other way too: `$LIFE,<hp>,0,0,1,*` is a REVIVE (bench 2026-09-19). The same command word is
 *  the safest question we have and one of the most destructive writes we have, separated by one token. PURE. */
export function isPoolProbe(frame) {
  if (typeof frame !== 'string') return false;
  const f = frame.trim();
  if (!f.startsWith('$LIFE,')) return false;   // `$LIFE,*`, the 2018 app's bare poll, matches this prefix too
  const t = f.replace(/,?\*$/, '').split(',');
  return [1, 2, 3].every(i => t[i] === undefined || t[i] === '' || Number(t[i]) === 0);
}
/** F264: how long after a spawn/revive the read-back probe waits. The burst is 17 frames and the bench measured
 *  30-90 ms a frame, so ~1.5 s to land; 2500 ms leaves the echo room to come back before we ask again. */
const SPAWN_PROBE_MS = 2500;
/** F341 (field 2026-09-24): the spawn read-back only asked whether an answer came. The gun answered `$HP,4545,7070,0`
 *  (a `$PSET` whose re-send was appended to a partial copy, brxlink `PARSER_RESET`), the read-back was satisfied, and
 *  the player was unkillable for the match. Now every pool the gun reports is CHECKED against the ceilings the compiled
 *  `$PSET` arms (`maxHp`/`maxArmor`/`maxShield`, the one reading of that frame). A pool above its ceiling is repaired
 *  with `$*`, the life's own `$PSET` and a clamped `$LIFE` set, then read back; POOL_REPAIR_TRIES repairs that do not
 *  hold, or a read-back that goes unanswered, become `pool_stale: 'pool_wrong'` on the operator's board. */
export const POOL_REPAIR_TRIES = 2;
/** How long after a repair write the node asks the gun again: the write is 3-4 frames, well inside this. */
export const POOL_REPAIR_READ_MS = 1500;
/** The gun's parser reset (brxlink `PARSER_RESET`: v4.32 code read, screamers A4 is its pending bench proof), sent in front of a repair. */
const PARSER_RESET = '$*';
/** S56 "what hit me": how long after a death the last life's `dealt` ledger stays PARTIAL. A victim's MC
 *  `feedback{kind:'hit'}` relay is best-effort and can still be in flight when this phone's own `death` fact
 *  lands, so the total is not yet final; past this window it is read as complete (unless the MC link was ever
 *  unbound during that life, which keeps it partial regardless). HUD information only, never a game rule. */
const DEALT_GRACE_MS = 2000;
const DUAL_RELAY_MS = 150;   // S56: two relays of one two-word shot (the victim pairs its words inside the same window)
/** S16: is this pool change exactly the echo of the tick `echo` ({pool, n})? The tick's pool moved by
 *  `min(n, before)` (a negative floors at 0) and the other two pools did not move. PURE. */
export function dotEchoMatches(echo, before, after) {
  for (const k of ['health', 'armor', 'shield']) {
    const moved = before[k] - after[k];
    if (k === echo.pool ? moved !== Math.min(echo.n, before[k]) || moved <= 0 : moved !== 0) return false;
  }
  return true;
}
/** F13: a `$SPAWN` within ~2 s of death wedges the headset in its green out-blink (threshold 2.0-2.5 s; use >= 3). Same
 *  value as `gameconfig.MIN_RESPAWN_S` on the CLI path. */
const MIN_RESPAWN_S = 3;
/** F439: the cues that are the player's BODY, not news: they never play after my death scream. */
const BODY_CUES = ['hurt', 'pain_short', 'pain_long', 'pain_melee', 'shield_up', 'shield_down', 'shield_charging', 'shield_online', 'shield_loop'];
// Polish 2026-10-03: `poisoned` and `poison_tick` are left out on purpose. A tick (about 560 ms) behind the scream always
// has under DEATH_BODY_STOP_MIN_LEFT_MS left at its stop time, so a stop never goes out, and a body clip skipped that
// way ends the chain: the heartbeat behind it would then play. As a row sound it is waited out and the chain goes on.
const KILL_CARD_MS = 1800;      // hud/lanes.js kill card hold: MC's kill card owns the announcer slot at least this long
const LANE_FEED_MAX = 6;           // docs/announcer.md "The three lanes": the FEED rows kept (the HUD draws the newest three)
const ECHO_WINDOW_MS = 1500;
const RELOAD_FAILED_SHOW_MS = 3000;   // F277: how long the ammo block says RELOAD DID NOT TAKE     // how long after the last head frame is written the node waits for the gun's echo
/** C.4b: how long after a spawn or revive write its own `$LCD` echo is read as that spawn's (a burst can wait ~1 s behind the scream). */
const SPAWN_ECHO_MS = 4000;
/** F532 HIGH: how long after a heal's head is ON THE WIRE its own all-zero `$LCD` echo may still arrive. */
const HEAD_HEAL_ECHO_MS = 1500;
const HEAD_WRITE_CAP_MS = 20000; // a head write that has not settled by now acks `no_echo` anyway
const CONFIG_QUERY_MS = 2600;    // v4.32 can trail the `$QUERY` status body by about 2 s
// Bench 2026-09-17 (Tony): the shot-ready cue. `$WEAP` token 14 is the time between rounds (ms per round,
// calibrated 2026-09-10); for a charge weapon it is the hold time. At or above this line the HUD dims the ammo
// gauge after each shot and shines it once when the next round is due. Automatic weapons sit under it and get neither.
const SHOT_CUE_MIN_MS = 400;
// The heat at which the gun stops firing, from `$ALCD` token 5. Bench 2026-09-17: a full-auto Energy
// Rifle locked out at 99, the heat did NOT fall on its own, and only the reload lever vented it (about
// 35 a pull). The accuracy writer must not write into that window, so the guard reads this.
// t21 (accuracy ceiling) / t22 (accuracy floor), doc-token convention (frame.split(',')[tokN + 1]).
const ACC_FLOOR_IDX = 23;
// $BUT ids (protocol §$BUT — `$BUT,<id>,<state>`; state 1 press / 0 release).
const BTN_TRIGGER = 0, BTN_ALT = 1, BTN_RELOAD = 2, BTN_SELECT = 3, BTN_LEFT = 4;
/** F662 R2: a catalogue `recoil.recovery` block as numbers, or null. All three must be finite and
 *  0 < min_ms <= max_ms with per_round_ms >= 0, or the weapon keeps today's rule. PURE. */
export function recoilRecovery(v) {
  if (!v || typeof v !== 'object') return null;
  const perRoundMs = v.per_round_ms, minMs = v.min_ms, maxMs = v.max_ms;   // real numbers only: `+null` is 0, `+true` 1 (review 2026-11-06)
  if (![perRoundMs, minMs, maxMs].every(Number.isFinite) || perRoundMs < 0 || !(minMs > 0) || maxMs < minMs) return null;
  return { perRoundMs, minMs, maxMs };
}
/** The EMP perk's throw (2026-10-24): a host `$IRTX` on the free cell <8,1>, from every dome. Every gun in a match with a
 *  holder carries `$SIR,8,1,,23` (compile.py `_EMP_SIR_ROW`). MAGNITUDE 1: every proven host `$IRTX` carried a non-zero
 *  damage token, and fn 23 moves no pool whatever it says. */
export const EMP_THROW = { DIRECTION: 100, PROTO: 8, SUBTYPE: 1, MAGNITUDE: 1 };
const TEAM_KEY = Object.fromEntries(TEAM_KEYS.map((key, tid) => [tid, key]));
// A16.5 (2026-09-09): outermost -> innermost, the order BRX depletes -- shield goes, then armour, then
// health. Mirrors `poolgauge.py`'s `READOUT_POOL_INWARD`; kept as its own constant here too rather than
// shipped through the bundle, so the phone and the bench stage can never silently disagree on it.
const READOUT_POOL_INWARD = ['shield', 'armor', 'health'];

/** docs/announcer.md: an IR kill item cut at my death or respawn. Its one line goes 120 ms after the item starts: with no
 *  stop, a line already written plays on (nothing is left); otherwise the whole item is said again. */
const IR_RESUME = (now, it, startedSaid) => (startedSaid && now - it.startedAt >= 120 ? null : {});

// ---------- S57 IR callout bus (docs/ir-callouts.md) ----------
// Presentation only (never scores, never books a death/kill, never touched by `mcp/brx_mcp/stage/stage.py`):
// a dying gun tells every gun in range, once, over a bench-silent protocol-15 `$IRTX`/`$HIR` magnitude nobody
// else uses (1-39, clear of 2/6/8/10 — the doc's "bench facts"). One word carries one player id, so it names
// the KILLER for `DOWN_BY` and the VICTIM for a bare `DOWN` (killer unknown, or the victim's own doing); the
// magnitude is always `base + the VICTIM's team id (0-3)`, so a receiver decodes the team by arithmetic, never
// a lookup. A hill needs no code here: the grenade (and a Stick hill) send the native capture word, magnitude 50.
// `FLAG_TAKEN`/`FLAG_CAPTURED` are reserved for CTF, which no station or phone produces yet (docs/ir-callouts.md,
// Tony 2026-09-23): their player would be the carrier, but nothing sends or handles them yet. A receiver must still recognise their
// magnitudes (29-36) and ignore them outright, never mistaking them for a hill beacon (`_onHillBeacon` only
// ever sees magnitude 6/8/50/53, well clear of this range).
export const IR_CALLOUT = {
  PROTO: 15, SUBTYPE: 0, DIRECTION: 100,
  DOWN_BY: 21,        // 21-24: the named player KILLED a member of the magnitude's team
  DOWN: 25,           // 25-28: the named player IS the victim; the killer is unknown (or was the victim)
  FLAG_TAKEN: 29,     // 29-32: RESERVED (CTF, not built): player = the carrier, + the flag's team
  FLAG_CAPTURED: 33,  // 33-36: RESERVED (CTF, not built): player = the carrier, + the captured flag's team
  LAST: 39,           // 37-39: unassigned, still the bus (bench-silent range): ignored, never read as a beacon
  ENEMY_DOWN_CUE: 'VB8',   // "Target down." (sound_catalog.json: 1.014 s)
};
const CALLOUT_DEDUPE_MS = 600;   // one physical word lands on several sensors ~14 ms apart (F85); short enough that a real double kill still counts twice a second or so later
const CALLOUT_PAIR_MIN_MS = 250; // S57 names (Tony 2026-09-24): a DOWN pairs with a DOWN_BY for the same victim team only this long (round 2: 250, the sender spaces them >= 300 ms)
const CALLOUT_PAIR_MS = 800;     // ...to this long after it: the sender spaces them >= 300 ms after the first word is WRITTEN (plus BLE queueing), so 800 ms leaves margin (was 600 at a 250 ms gap)
const CALLOUT_WINDOW_MS = 3000;  // kill-confirm first-to-arrive (Tony), and how long `state().callout` stays lit

// ---------- #5 the presentation gate (architecture review 2026-10-04) ----------
// The presentation rule for each VISUAL channel, in one place. `Engine.show(channel, item)` writes every item through it
// and `Engine._presented()` publishes what the HUD draws (`state().presented`). Two rules:
//   'alive' Tony, 2026-10-02: "any hud alerts a down player doesnt get tho". An item that arrives while I am DOWN (live,
//           spawned, not alive) is dropped, never kept for the respawn, and the channel draws nothing unless I am live
//           and alive (the DOWN screen owns a dead phone).
//   'down'  The DOWN screen's own content: written at the death, drawn only while I am down (as the respawn countdown is).
// `hint` is computed on each `state()` (`pu.view`, powerup-player.js), not written, so only the read side applies to it.
// The VOICE is deliberately not a channel here: docs/announcer.md "My death wins" rule 3 (while dead, every line queues
// and is said after the scream) and rule 8 (a hill change while dead is said; its badge is not drawn).
export const PRESENT = Object.freeze({
  hero: 'alive', objective: 'alive', feed: 'alive',   // the three lanes (docs/announcer.md "The three lanes")
  // C2 (Tony's match 2026-09-24): the announcer's own card, {kind: 'kill'|'alert', at, data}, apart from `moment` so a
  // later hit or stun in the same render cannot overwrite it; `show` sets `moment` to it too, for the older readers
  card: 'alive',
  callout: 'alive',       // S57: the IR callout card (docs/ir-callouts.md)
  hillCallout: 'alive',   // QA-05: the HILL CAPTURED / HILL LOST card
  hint: 'alive',          // A56: the powerup hint chip
  puLost: 'down',         // HUD QA R2-17: the DOWN screen's ITEM LOST line
});

/** A16.5: which pool the readout should actually SHOW, given that `pool` is the one that just moved and
 *  settled at level 0. Mirrors `poolgauge.handover_pool` exactly -- see its docstring for the full
 *  reasoning: a shot that took armour 35 -> 0 while health sat untouched at 45/45 left the gun body dark
 *  for the whole hold, which read as "nothing left" at the exact moment the player was at full health.
 *  Pure: takes the current pool values and which pools the bundle actually configured a readout for, and
 *  returns `pool` unchanged when nothing inward has anything left (in particular: health emptying hands
 *  over to nothing, because that is death, and death is deliberately hands-off, A16). */
export function handoverPool(pool, values, configured) {
  const vals = {}; for (const k of READOUT_POOL_INWARD) vals[k] = values[k] || 0;
  if (vals[pool] > 0) return pool;
  const start = READOUT_POOL_INWARD.indexOf(pool);
  if (start < 0) return pool;
  const allowed = configured ? new Set(configured) : null;
  for (let i = start + 1; i < READOUT_POOL_INWARD.length; i++) {
    const inner = READOUT_POOL_INWARD[i];
    if (vals[inner] > 0 && (!allowed || allowed.has(inner))) return inner;
  }
  return pool;
}

export function toks(f) {
  let s = String(f).trim();
  if (s[0] === '$') s = s.slice(1);
  if (s.endsWith('*')) s = s.slice(0, -1);
  if (s.endsWith(',')) s = s.slice(0, -1);
  return s.split(',');
}

/** F636: the head's `$WEAP,0` frame, its spawn magazine (t39) and reserve (t40), and the frame written before it. */
export function weap0Spawn(head) {
  if (!Array.isArray(head)) return null;
  const i = head.findIndex(f => typeof f === 'string' && f.startsWith('$WEAP,0,'));
  if (i < 0) return null;
  const tok = head[i].split(',');
  if (tok.length < 43 || !/^\d+$/.test(tok[40]) || !/^\d+$/.test(tok[41])) return null;
  // `prev` marks the frame only when it is unique in the head; otherwise the `$WEAP,0` frame itself marks it (later, still safe).
  const prev = i > 0 && head.indexOf(head[i - 1]) === i - 1 && head.lastIndexOf(head[i - 1]) === i - 1 ? head[i - 1] : null;
  return { frame: head[i], prev, first: i === 0, mag: +tok[40], res: +tok[41] };
}
/** F549: config proof from an `$ALCD,<mag>,<accuracy>,<slot>,<reserve>,<heat>`: the first four tokens whole numbers, on slot 0,
 *  so a broken slot-0 `$WEAP` cannot ack green on another slot's report (Codex review). */
export function alcdProof(t) { return t.length >= 5 && t.slice(1, 5).every(x => /^\d+$/.test(x)) && +t[3] === 0 && !(+t[1] === 0 && +t[2] === 0); }   // `$ALCD,0,0,0,0,0`: a wiped gun (manual dev.md)

/** Persisted context keys (localStorage-like `storage`). */
const KEY = 'brx.engine';
/** M4: the schema version of the `brx.engine` blob (`_save` writes it as `v`). A blob with no `v` is version 1: every blob an
 *  older build wrote. Raise this only with a migration in `_load`; a blob whose `v` is unknown is not restored. */
export const ENGINE_STORE_V = 1;
/** The HUD skin lives outside `KEY`: it is the phone's, not the match's, so no TTL expires it. `brx.night` is '1'/'0'
 *  (the key the app used before); `brx.night_choice` is `{session}`, the MC session a player's own tap belongs to. */
const NIGHT_KEY = 'brx.night', NIGHT_CHOICE_KEY = 'brx.night_choice';
/** F665 (Tony kept N92 at bench MN1, 2026-11-08): the sound id the phone plays when a melee press arrives during the
 *  cooldown. An absent key means MELEE_NOT_READY_DEFAULT. An empty value (`setMeleeNotReady('')`) turns it off and is
 *  kept, so it stays off. The phone's, not the match's, like the skin. */
const MELEE_NOT_READY_KEY = 'brx.melee_not_ready';
export const MELEE_NOT_READY_DEFAULT = 'N92';
/** F665: a sound id the melee not-ready switch accepts (`U55`, `N92`, `VX0W`), upper-cased, or null (off). PURE. */
export function meleeNotReadyId(v) {
  const id = typeof v === 'string' ? v.trim().toUpperCase() : '';
  return /^[A-Z][A-Z0-9]{1,4}$/.test(id) ? id : null;
}

/** Maint review 2026-09-17: "the writer stands down" was re-typed at seven call sites and no two agreed --
 *  `_recoilFlush` alone read `_accHoldUntil`, `_awaitShot` alone read `tutorial`, `_noFireTick` dropped
 *  `resync`/`reconciling`, and two `_writeMust` `still` lambdas spelled a third variant inline. Each site
 *  WANTS a different subset, so the sets stay different on purpose; only the PREDICATES live here now.
 *
 *  Ordered, and the order is the precedence `_standDown` reports: `_operatorAct` turns the first blocking
 *  name into the refusal the operator reads, so this order is that message's order. Everywhere else the
 *  answer is a boolean and the order does not matter.
 *
 *  Each test is `(engine, now) => true when this blocks`. `now` is passed so a caller inside `tick` can
 *  hand over the tick's own clock reading rather than taking a second, fractionally later one.
 *  ⚠ Mirrored in `mcp/brx_mcp/stage/stage.py` (`_STAND_DOWN`), which carries the subset the bench has. */
const STAND_DOWN = [
  ['phase',       e => e.phase !== 'live'],
  ['spawned',     e => !e.spawned],
  ['bundle',      e => !e.frames],
  ['ble',         e => !e.bleUp],
  ['alive',       e => !e.alive],
  ['reconciling', e => e.rc.active],
  ['resync',      e => !!e.resync],
  ['tutorial',    e => !!e.tutorial],
  ['switching',   (e, now = e.now()) => e.am.swapOpen || e.am.bindDue?.waitFrom < now],   // bench 2026-11-29: a bind that waits for the gun's reload holds the trigger (not the pull that started the wait)
  ['reloading',   e => e.am.reloadOpen],
  ['stunned',     e => !!e.stunned],
  ['heat',        (e, now) => e.am.heatBlocksFire(now)],
  ['accHold',     (e, now) => now < e._accHoldUntil],
  // 2026-09-19: a timed respawn holds the trigger (`$BMAP,0,98`) for the weapon delay. A pull then fires nothing
  // by design, so it must not count towards F208's "the gun does not fire".
  ['weaponHold',  e => !!e._triggerPending],
  // F259 (bench 2026-09-18): a round the trigger has asked for that the gun has not reported yet. A write
  // does not land instantly -- the bench measured 30-90 ms -- so one sent NOW would reach the gun after that
  // round had left, and its `$AMMO` would put the round back. The degrade write is never blocked by this: it
  // fires from the `$ALCD` that just answered the press, when nothing is outstanding. What it does block is
  // the CLOCK-driven writes (a verify retry, a hold release), which have no reason to pick that instant.
  ['shotInFlight', (e, now) => e.am.acctOutstanding(e.activeSlot, now)],
];
/** ⚠ F264: THIS TABLE GATES ACTING, NOT READING. `reconciling` and `resync` are in it because the node must not
 *  INFER inside those windows (spec/node.md §3.10). A `$QUERY,*` / `$LIFE,0,0,0,*` probe is the opposite of an
 *  inference, so the probe sites (`_askGun`) deliberately run inside them and only the writes that follow stand
 *  down. Do not "fix" a probe that fires during a reconcile: reading is how §3.10's rule stops costing us a life.
 *
 *  The names `_standDown` answers to. engine.test.mjs reads every inline `_standDown([...])` call site out of this
 *  file and every `GATE` list, and asserts each name is in here, so a typo cannot silently drop a guard. */
export const STAND_DOWN_NAMES = STAND_DOWN.map(([name]) => name);
/** DRY #3: a `_standDown` name list used at more than one site is named here, so the lists cannot drift apart
 *  and `state().shieldRegen.paused` reads the very list `_shieldTick` gates on. Each gate is frozen and checked
 *  against `STAND_DOWN_NAMES` once at module load: an unknown name throws, where `_standDown` itself would
 *  ignore it and silently drop the guard. A list used at one site stays inline. */
const gate = (...names) => {
  for (const n of names) if (!STAND_DOWN_NAMES.includes(n)) throw new Error(`GATE names \`${n}\`, which STAND_DOWN does not declare`);
  return Object.freeze(names);
};
export const GATE = Object.freeze({
  shieldRegen: gate('phase', 'spawned', 'ble', 'alive', 'reconciling', 'resync', 'tutorial', 'stunned'),
  operatorResync: gate('phase', 'ble', 'alive', 'reconciling', 'resync', 'stunned'),
  cure: gate('phase', 'spawned', 'bundle', 'ble', 'alive', 'reconciling', 'resync', 'tutorial', 'switching', 'reloading', 'stunned', 'heat'),
  bundleWrite: gate('phase', 'spawned', 'bundle', 'ble', 'alive', 'reconciling', 'resync', 'tutorial'),
});
/** A47: the refusal each `_operatorAct` stand-down name puts in front of the operator. `_operatorAct` names
 *  its own subset, so only those seven need a line here; `operatorRefusal()` below covers the rest rather
 *  than throwing at an operator mid-match if that subset ever grows. */
const OPERATOR_REFUSAL = {
  phase: e => `phase is ${e.phase}`,
  spawned: () => 'the T-0 spawn has not run',
  bundle: () => 'no bundle',
  ble: () => 'gun link down (RELINK first)',
  reconciling: () => 'a relink reconcile is running',
  resync: () => 'a restart resync is running',
  tutorial: () => 'a try-out is running',
};
/** The refusal line for a stand-down name, or the bare name when nothing has written one yet. A missing
 *  line is a message worth improving, never a reason to throw: `_standDown` is deliberately forgiving and
 *  this must be too (polish 2026-09-17). `app/test/operator.test.mjs` asserts every name resolves. */
export const operatorRefusalFor = (name, engine) => (OPERATOR_REFUSAL[name] || (() => name))(engine);

/** Services the hill listener reads from Engine. Every member looks up Engine at call time. */
function hillHost(e) {
  return {
    get phase() { return e.phase; }, get alive() { return e.alive; }, get config() { return e.config; },
    get teamTid() { return e.teamTid; }, get frames() { return e.frames; }, get matchId() { return e.matchId; },
    get TEAM_KEY() { return TEAM_KEY; }, PLAYX,
    now: () => e.now(), log: (line, cls) => e.log(line, cls), _changed: () => e._changed(),
    _write: (frames, why) => e._write(frames, why), _sayMust: (frame, why) => e._sayMust(frame, why),
    show: (name, value) => e.show(name, value), _laneObj: (name, value) => e._laneObj(name, value),
    _laneAge: (at, now) => e._laneAge(at, now), _alertsMissed: () => e._alertsMissed(),
    emitFact: fact => e.emitFact(fact), _controlStation: () => e._controlStation(), _controlStations: () => e._controlStations(),
    clockOffset: () => e.clockOffset(),
    get goLiveT() { return e.goLiveT; },   // F556 review: no anchor before go-live
    get _lanes() { return e._lanes; },
    _ann: { push: item => e._ann.push(item), dead: () => e._ann.dead(),
      get queue() { return e._ann.queue; }, audioBusy: now => e._ann.audioBusy(now) },
    _gun: { outstanding: now => e._gun.outstanding(now), tagLast: (frame, item) => e._gun.tagLast(frame, item) },
    get _controlSite() { return e._controlSite; }, set _controlSite(value) { e._controlSite = value; },
    get hillCallout() { return e.hillCallout; }, set hillCallout(value) { e.hillCallout = value; },
    get hold() { return e.hold; }, set hold(value) { e.hold = value; },
    get observed() { return e.observed; }, set observed(value) { e.observed = value; },
    get _holdSource() { return e._holdSource; }, set _holdSource(value) { e._holdSource = value; },
    get _holdMatch() { return e._holdMatch; }, set _holdMatch(value) { e._holdMatch = value; },
  };
}

/** The host interface the engine gives its powerup module (powerup-player.js `PlayerPowerups`; the module's header
 *  lists the same members and says what each is for). Every member looks the engine up at CALL time, so a test that
 *  swaps `eng.now` or `eng._write` after construction is still honoured. */
function powerupHost(e) {
  return {
    // the clock, the log and the gun writes
    now: () => e.now(), log: (line, cls) => e.log(line, cls),
    write: (frames, why) => e._write(frames, why), writeMust: (frames, why, still, actExempt) => e._writeMust(frames, why, still, actExempt),
    // presentation
    show: (channel, item) => e.show(channel, item), announceStatus: kind => e._announceStatus(kind),
    save: () => e._save(), changed: () => e._changed(), quietWrite: (frames, why) => e._quietWrite(frames, why),
    weapWrite: (frames, why) => e._weapWrite(frames, why),   // a pickup `$WEAP` equip: at once, and logged when it clears a heat lock
    laneFeed: item => e._laneFeed(item), announce: item => e._ann.push(item),
    // catalogue and loadout lookups
    weaponRow: id => e.weaponRow(id), slotCount: () => e._slotCount(), switchWindowMs: () => e.switchWindowMs(), queryReplyMs: () => QUERY_REPLY_MS,
    // the node's magazine account (F259/F164)
    liveAmmo: () => e.am.liveAmmo(), acctLive: slot => e.am.acctLive(slot), prevReserve: slot => e.am.prevReserve[slot],
    setReserve: (slot, res) => { e.am.prevReserve[slot] = res; },   // F589: a failed AMMO write takes its refill back
    spawnAmmo: () => e.am.spawnAmmo(), showSlot: slot => e.am.showSlot(slot), get reloading() { return !!e.am.reloading; },   // AMMO pickup
    recentPull: (slot, now) => { const p = e._pull; return !!(p && p.slot === slot && now - p.at < TRIGGER_NO_FIRE_MS); },
    // the engine state the module reads (never writes)
    get config() { return e.config; }, get player() { return e.player; }, get weaponName() { return e.weaponName; },
    get activeSlot() { return e.activeSlot; }, get switching() { return e.am.switching; }, get actSeq() { return e._actSeq; },
    get pulledLife() { return e._pulledLife; }, get reconciling() { return e.rc.active; }, get stunned() { return e.stunned; },
    get resync() { return e.resync; }, get tutorial() { return e.tutorial; },
    get goLiveT() { return e.goLiveT; }, get stations() { return e.stations; }, get gunLocked() { return e.gunLocked; },
    get latch() { return e.latch; }, get matchId() { return e.matchId; }, get lastHitAt() { return e.lastHitAt; },
    stationAllowed: entry => e._stationAllowed(entry), emitFact: fact => e.emitFact(fact),
    presentable: channel => e._presentable(channel), laneAge: (at, now) => e._laneAge(at, now),
    get phase() { return e.phase; }, get alive() { return e.alive; }, get bleUp() { return e.bleUp; }, get ended() { return e.ended; },
    askSlot: (why, onReply, onTimeout) => e._askSlot(why, onReply, onTimeout),
    get frames() { return e.frames; }, get lifeSeq() { return e._lifeSeq; }, get armPending() { return e._armPending; },
    get hp() { return e.hp; }, get armor() { return e.armor; }, get shield() { return e.shield; }, get maxShield() { return e.maxShield; },
    // the engine state the module changes, each through one named door
    setShield: v => { e.shield = v; e._prevShield = v; e._shieldRegen = null; e._shieldFillAt = 0; },   // the overshield grant's pools (an absolute write: it ends a pending spawn fill)
    get shieldBase() { return e._shieldFillPending() ? Math.max(e.shield, e.maxShield) : e.shield; },   // polish r1 (L7): a pending fill counts as full
    setWriteLost: life => { e._writeLost = life; },   // a lost protection-off: MC offers RESYNC GUN
    acctWrote: (slot, mag, res, weap, resetMag) => e.am.acctWrote(slot, mag, res, weap, resetMag),   // F259: an echo of this write is bookkeeping, never a shot
    setPrev: (slot, mag, res) => e.am.setPrev(slot, mag, res),   // what the slot holds now, mag and reserve
    setMag: (slot, mag) => e.am.setMag(slot, mag),   // the reconcile re-arm: the magazine only, the reserve is left alone on purpose
    setSwitching: card => e.am.setSwitching(card),   // F400: a pickup switch card is the engine's own `switching`
    // a phone equip put `slot` on the trigger: the engine's side of it (the swap, a reload, the ammo block)
    equipped: (slot, mag, res) => {
      e._holdAccuracyWrites('powerup equip');
      e.am.equipped(slot, mag, res);   // ends a reload, closes a swap, moves the trigger, shows the new counts (ammo.js)
    },
    recoilArm: why => e._recoilArm(why),
  };
}

/** The host interface the engine gives its reconcile module (reconcile.js `Reconcile`; the module's header lists the
 *  same members and says what each is for). Every member looks the engine up at CALL time, as `powerupHost` does. */
function reconcileHost(e) {
  return {
    // the clock, the log, the gun writes and reads
    now: () => e.now(), log: (line, cls) => e.log(line, cls), changed: () => e._changed(),
    write: (frames, why) => e._write(frames, why), delay: (ms, fn) => e.delay(ms, fn), askGun: why => e._askGun(why),
    noteDisarm: slots => e.am.noteDisarm(slots),   // the re-arm's answers can still carry the disarm's zeros (bench 2026-11-08, SR11)
    // the engine state the module reads (never writes)
    get alive() { return e.alive; }, get hp() { return e.hp; }, get phase() { return e.phase; }, get ended() { return e.ended; },
    get bleUp() { return e.bleUp; }, get stunned() { return e.stunned; },
    get config() { return e.config; }, get frames() { return e.frames; }, get triggerPending() { return e._triggerPending; },
    get pu() { return e.pu; },
    liveAmmo: () => e.am.liveAmmo(), protectsSpawn: () => e._protectsSpawn(), respawnProfile: () => e._respawnProfile(),
    // the engine state the module changes, each through one named door
    clearResync: () => { e.resync = null; },   // a rejoin never runs the infer-death machine
    clearLeverUndo: () => e.am.endLever('undo'),   // review 2026-11-06 r2: the disarm cuts the gun's own reload; nothing to put back
    stunRestore: why => e._stunRestore(why),
    acctWrote: (slot, mag, res, weap, resetMag) => e.am.acctWrote(slot, mag, res, weap, resetMag),   // F259: an echo of this write is bookkeeping, never a shot
    setPrev: (slot, mag, res) => e.am.setPrev(slot, mag, res),   // what the slot holds now
    holdAccuracyWrites: why => e._holdAccuracyWrites(why), recoilArm: why => e._recoilArm(why),
    armRepair: why => { e._sirLive = false; e._armPending = e._repairArm(); e._armLife(why); },   // F11: the live table, then protection off
    setTriggerPending: p => { e._triggerPending = p; },   // a lost `trigger_live` repair is retried by the tick
    spawnAsk: c => e._spawnAsk(c),   // F416: the check's next ask
  };
}

/** The host interface the engine gives its ammo module (ammo.js `Ammo`; the module's header lists the same members and
 *  says what each is for). Every member looks the engine up at CALL time, as `powerupHost` does. */
function ammoHost(e) {
  return {
    now: () => e.now(), fireIntervalMs: slot => e._fireIntervalMs(slot), recoilStep: n => e._recoilStep(n),
    get activeSlot() { return e.activeSlot; }, get frames() { return e.frames; }, get phase() { return e.phase; },
    get alive() { return e.alive; }, get recoil() { return e._recoil; }, get meleePressAt() { return e._meleePressAt; },
    log: (line, cls) => e.log(line, cls), changed: () => e._changed(), reloadGlance: () => e._gunReadoutReloadGlance(),
    weaponRow: id => e.weaponRow(id), perkRow: id => e.perkRow(id), perkEffects: id => e.perkEffects(id),
    get tutorial() { return e.tutorial; }, get resync() { return e.resync; }, get stunned() { return e.stunned; }, get rc() { return e.rc; },
    get lifeSeq() { return e._lifeSeq; }, get pulledLife() { return e._pulledLife; },   // F542/F445: a pull since the spawn arms ALT
    // Tony 2026-11-08: the phone owns the weapon swap (ammo.js `altPressed`). Each is one `$BMAP,0` write of its own, never
    // batched with a `$PLAY` (the play queue can hold a write back); `_bindRows` writes the slot the phone holds.
    holdTrigger: why => e._write([TRIGGER_HOLD], `${why}: hold the trigger`),
    bindTrigger: (slot, why) => e._bindTrigger(slot, why), delay: (ms, fn) => e.delay(ms, fn),
    rebind: (why, fired) => e._rebind(why, fired),
    swapSound: slot => e._swapSound(slot),
    undoGunReload: (slot, mag, res) => e._undoGunReload(slot, mag, res),
    get player() { return e.player; }, get ammo() { return e.ammo; }, get mag() { return e.mag; }, get reserve() { return e.reserve; },
    slotCount: () => e._slotCount(), easyReload: () => e._easyReload(), altReloads: () => e._altReloads(), gunButtonsWaitMs: () => e._gunButtonsWaitMs(), bounceMs: BUTTON_BOUNCE_MS, gunSwapReadyAt: sw => e._gunSwapReadyAt(sw), swapHeldCapped: () => e._swapHeldCapped(), switchWindowMs: () => e.switchWindowMs(), queryReplyMs: () => QUERY_REPLY_MS, recoilArm: why => e._recoilArm(why), get pu() { return e.pu; },
    askSlot: (why, onReply, onTimeout) => e._askSlot(why, onReply, onTimeout),
    slotQueryQueued: () => !!(e._magQuery && /slot confirmation/.test(e._magQuery.why) && e._magQuery.at == null),
    // ARCH-2 gate r1: a `switched` moment also stamps the ACTIVE card's own record (`_activeCard`, read by `_switchCardUp`)
    setActiveSlot: slot => { e.activeSlot = slot; }, setMoment: m => { e.moment = m; if (m && m.kind === 'switched') e._activeCard = { life: e._lifeSeq, slot: m.data ? m.data.slot : null, at: m.at, until: m.at + PU_ACTIVE_CARD_MS }; }, clearPull: () => { e._pull = null; },
    event: kind => e._event(kind), tryoutAmmo: (slot, mag) => e._tryoutAmmo(slot, mag),
    roundsLeft: (slot, prev, mag) => e._roundsLeft(slot, prev, mag), resyncAmmo: (prev, mag) => e._resyncAmmo(prev, mag),
    setAmmo: (ammo, mag) => { e.ammo = ammo; e.mag = mag; }, setReserve: reserve => { e.reserve = reserve; },
    softReloadStart: r => e._softReloadStart(r), softReloadWrite: r => e._softReloadWrite(r),   // F650: the phone reloads the weapon in hand
  };
}

/** Cross-lane #5: every `$AMMO` row of a burst at 0/0 (a revive inside a stun keeps the gun disarmed). PURE. */
export function zeroAmmoRows(frames) {
  return frames.map(f => typeof f === 'string' && f.startsWith('$AMMO,') ? f.replace(/^(\$AMMO,\d+),[^,]*,[^,]*,/, '$1,0,0,') : f);
}
/** F687: a `$PLAYX,0,*` right after the burst's `$SPAWN`, so the gun's own spawn sound is cut. PURE. */
export function withStopAfterSpawn(frames) {
  const i = frames.findIndex(f => typeof f === 'string' && f.startsWith('$SPAWN,'));
  return i < 0 ? frames : [...frames.slice(0, i + 1), PLAYX, ...frames.slice(i + 1)];
}

// ---------- T2: what a restart keeps (maintainability review 2026-10-10) ----------
// `_save` is a hand list, and each field it missed became its own bug fix. test/engine-persist.test.mjs fails on any
// Engine field that is neither in the `_save` blob nor named below, so a new field needs a decision, not a memory.
// PERSIST_AS: a field the blob keeps under another key (or keys). A field saved under its own name needs no entry.
export const PERSIST_AS = Object.freeze({
  activeSlot: Object.freeze(['slot']),                // F418
  am: Object.freeze(['ammo', 'lastLoadout', 'heat']),      // ammo.js: `am.saved()` (F164), the loadout slot last bound, `am.heatSaved()` (T2 r1)
  pu: Object.freeze(['pu']),                          // powerup-player.js: `pu.snapshot()` (A56)
  hold: Object.freeze(['possession']),                // T2: the tally as last reported to MC (`_possessionSaved`)
  observed: Object.freeze(['possession']),
  _holdSource: Object.freeze(['holdSource']),
  _holdMatch: Object.freeze(['possession']),          // T2 r1: the tally's match is the blob's own `matchId`
  _panicked: Object.freeze(['panicked']),             // T2: the panic guard
  _noMatchEnd: Object.freeze(['noMatchEnd']),         // F529: a late result for a no-result end still shows
  _headCleared: Object.freeze(['headCleared']),       // F529 HIGH: the gun's head was $CLEARed by a teardown
  _abortedMatch: Object.freeze(['abortedMatch']),     // F529: the start this phone aborted
  _emp: Object.freeze(['emp']),                       // the EMP perk's cooldown, as the time LEFT (`_loadTimed`)
  // `start` persists under its own name, and with it `start.session`, the MC session it arrived under (review round 2 L5)
});
// PERSIST_TRANSIENT: a field a restart may lose, and why. DERIVED: `_load` rebuilds it from a persisted field (the round-trip
// test checks it comes back). SUSPECT: a loss a player could notice, left for a decision (listed in the T2 report).
/** F530: `_operatorAct`'s answer for a FORCE RESPAWN held to the F13 floor; its result is reported when the hold fires. */
const OP_RESPAWN_HELD = Symbol('op-respawn-held');
export const PERSIST_TRANSIENT = Object.freeze({
  _meleeNotReady: 'F665: the phone\'s own key (`brx.melee_not_ready`), read again by the constructor',
  _headEcho: 'F532: a heal head echo window; a restart has no head in flight',
  _opReviveHeld: 'F530: an operator respawn held for the F13 floor; a restart drops the hold (MC can press again)',
  _spawnEchoLife: 'C.4b: a restart reads the next spawn echo afresh', _spawnEchoHeals: 'C.4b: a restart begins a fresh count',
  _skipKitLock: 'F529: a restart drops a one-push notice skip; at worst the lobby shows one THE HOST LOCKED KITS line',
  _headMarkGen: 'F529: which head write may restore `_headCleared` on failure; a restart has no write in flight',
  _headRetries: 'F529: head retries for the current start; a restart begins a fresh count',
  _headHealTries: 'F529: live head-heal tries; a restart begins a fresh count',
  _healPools: 'F529: the pools of the first failed live head; a restart re-reads the gun',
  _rcPools: 'F532: the pools at the relink; a restart reconciles afresh', _rebootQ: 'F532: the reboot $QUERY in flight', _rcAgain: 'F532: a drop mid-check keeps the first pools for the next read',
  // ARCH-2: the takeover cards' own records. A restart drops a card mid-show, and the HUD starts fresh with it (review r2)
  _redeployCard: 'REDEPLOYED card record: a restart drops the card', _activeCard: 'switch ACTIVE bubble record: a restart drops the bubble',
  // what the host injects: the constructor sets these again on every launch
  wallNow: 'injected raw clock', clockOffset: 'injected clock function (the blob stamps its VALUE, for the rebase)',
  writer: 'injected BLE writer', emitFact: 'injected fact sink', report: 'injected uplink', now: 'injected synced clock',
  isSynced: 'injected sync probe', storage: 'injected storage', log: 'injected logger', onChange: 'injected render hook',
  delay: 'injected timer', rng: 'injected random source', sessionOf: 'app.js wires the transport', persistedSessionOf: 'app.js wires the transport',
  onEnd: 'app.js hook', onResult: 'app.js hook', onGunLock: 'app.js hook', onRelink: 'app.js hook', onGunStale: 'app.js hook',
  linkWatchdog: 'a build flag, set per instance',
  // modules that rebuild themselves (`am` and `pu` persist through PERSIST_AS)
  _ann: 'the announcer queue: presentation, starts empty', _gun: 'the gun audio model and its play queue (play-queue.js): starts empty, as after a relink; in-flight writes die with the process, and a queued cue is stale after a restart (PLAY_QUEUE_STALE_MS)',
  rc: 'the relink reconcile: the relink after a restart opens a new window',
  // the persistence machinery itself
  _restored: 'the clock-rebase list `_load` builds', _pendingPhase: 'persisted as the blob\'s `phase` while it waits (review round 2 H1): `_save` writes it in place of `idle`, so a second restart before the relink restores the same phase',
  _savedBody: 'EFF-1 write cache', _savedWall: 'EFF-1 write cache', _savedTo: 'EFF-1 write cache', _saveFailing: 'O9 log de-duplication',
  // the gun audio (the model and its play queue are `_gun`, above)
  _mustWrite: 'set only inside one synchronous write',
  _screamUntil: 'a scream of a few seconds; a restart outlasts it', _hitSoundWarned: 'log de-duplication',
  _lastPainAt: 'pain grunt spacing', _lastEventLed: 'event LED spacing', _hurtGen: 'low-health line timer generation',
  _hurtQuietAt: 'low-health line debounce', _hurtSent: 'low-health line: at worst said once more', _pendingHurtWrite: 'low-health line debounce',
  hurtFired: 'low-health alert: at worst sent once more',
  _sirSound: 'SUSPECT: the `$SIR` hit sounds the gun holds, known only from our writes; a restart forgets them until the next head or take, so hit sounds count as 0 ms in the audio model',
  _psetSounds: 'SUSPECT: the `$PSET` death scream the gun holds; a restart forgets it until the next `$PSET`, so the "my death wins" hold misses the scream length',
  // links and sessions: the relink and the WS rebind rebuild these
  bleUp: 'link state', wsState: 'link state', wsReason: 'link state', gunFlapping: 'BrxLink re-reports it', headsetJoin: 'BrxLink re-probes it',
  battery: 'the gun re-reports `$VOLTS`', fw: 'the relink re-probes the firmware', lastVoltsAt: 'link liveness', lastGunFrameAt: 'link watchdog clock (reset at each relink)',
  lastMcMsgAt: 'MC liveness (the next message stamps it)', _awakeAt: 'webview liveness (0 reads as a cold start, as it is)',
  stations: 'radio snapshot the app pushes at ~4 Hz', _stationSig: 'render cache',
  night: 'persisted under its own key (`_loadNight`)', nightChoice: 'persisted under its own key (`_loadNight`)',
  // the gun's own reports: the relink's reconcile and the next frames rebuild them
  ammo: 'the HUD magazine number (the blob\'s `ammo` is `am.saved()`); the gun re-reports it', reserve: 'the gun re-reports it', mag: 'the gun re-reports it',
  poolSrc: '\'model\' until the gun speaks, the honest value after a restart', gunAcc: 'the gun re-reports `$ALCD`',
  _prevHp: 'edge detector', _prevArmor: 'edge detector', _prevShield: 'edge detector', _prevRem: 'runway cue edge', _prevLeft: 'time-alert edge (no edge is crossed twice)',
  lastPoolAt: 'pool watchdog clock', _shotDueAt: 'pool watchdog', _bmapSent: 'the gun\'s trigger binding: unknown after a restart, so `_bindTick` writes it again', _gunSpawnAt: 'the last `$SPAWN` write (the gun\'s spawn wait); a restart reads the gun as ready', _gunBindAt: 'when the gun reads the last trigger bind (the swap timer); a restart closes SWITCHING on the phone\'s own hold', _gunLiveEnd: 'the release of the last pull that fired (the swap timer); a restart counts no rebind delay', _buttonUp: 'the last release per button and the press it ended (contact bounce, BUTTON_BOUNCE_MS); a restart reads no bounce', _weapOut: 'the slot of a `$WEAP` sent since the bound slot last fired (brx5 2026-11-09); unknown after a restart', _gunSel: 'the slot the gun last fired while bound (brx5 2026-11-09); unknown after a restart', _bindTickAt: 'binding repair rate limit', _equipSent: 'the pickup slot the last sent `$WEAP` equip put on the trigger: unknown after a restart', _ventBind: 'a bind re-equip held for the vent; a restart writes the binding again (`_bmapSent` unknown)', _noFirePulls: 'pool watchdog',
  // probes, cures and checks in flight: a pending write is not evidence after a restart
  _queryAt: 'probe in flight', _probeSeen: 'probe in flight', _probeSeq: 'probe sequence', _magQuery: 'one magazine query in flight', _lifeAskAt: 'when the last $LIFE probe went out (its $HP token stays open past a later $QUERY start)', _operatorResyncPending: 'F287: the operator can resend',
  _cure: 'cure in flight', _cureLife: 'cure bound per life (life numbers restart)', _cureAt: 'cure cooldown: a restart allows one more cure', _pollAt: 'heartbeat poll clock',
  _probedLife: 'spawn read-back per life', cure: 'the cure verdict, re-earned', _gunProbe: 'F272: deliberately ephemeral', _gunProbeSeq: 'F272 probe sequence',
  _gunProbeRetryAt: 'F272 probe clock', _gunLifeAt: 'F272 probe clock', _gunRecovery: 'F272 recovery in flight (`gunLocked` persists)', _gunRecoverySeq: 'F272 sequence',
  resync: '§3.10 state machine: the relink runs its own', _resyncRevive: 'a resync re-arm in flight',
  _spawnCheck: 'F416 check in flight', _quietFrom: 'F416 radio-quiet window', _quietUntil: 'F416 radio-quiet window', _quietOpen: 'F416 radio-quiet window',
  _poolCheck: 'F341 check in flight', _poolRepair: 'F341 repair in flight', poolWrong: 'F341 verdict, re-earned on the next read-back', _writeLost: 'pl4: keyed on a life number that restarts', _writeBug: 'keyed on a life number that restarts, like _writeLost', _gunHpPosAt: 'read only against _writeBug, which a restart drops', codeFaults: 'a diagnostics count for this run',
  // the config handshake and the head on the gun
  headEcho: 'config echo window', echoProof: 'config echo window', headStartSeen: 'config echo window', configRefused: 'config echo window', headWrittenAt: 'config echo window', awaitingEcho: 'config echo window', headWriteDone: 'config echo window',
  configQuery: 'config echo window', _configReadback: 'config echo window', ammoEcho: 'config echo window', butSinceHead: 'config echo window', _chargeLockFix: 'one F226 reload per charge lock (a pending write is not evidence after a restart)', _headWeap0: 'config echo window',
  _headGen: 'head write generation', _gunTid: 'F206: `_liveTid` falls back to the team and the head\'s `$TID`', _headTid: 'B1 guard: null raises no false divergence',
  _sirLive: 'F121: a restart re-sends the take', _sirGen: 'F121 generation', _lastSirTake: 'pool pick: any take is valid',
  _sirFnsFor: 'cache keyed on the bundle', _sirFnsMap: 'cache keyed on the bundle', _preArmed: 'pre-arm, once per match before START', _gsetArmed: 'F645: the match whose T-3 $GSET write did not fail',
  _gunRestFrame: 'F86 LED rest frame, rewritten by the next take',
  // hits, deaths and attribution windows (milliseconds to seconds long)
  latch: 'DEATH_LATCH window', _foreignDmgAt: 'F438 window', _selfGunPools: 'F438 window', _selfHitUsed: 'F438 window', _selfEcho: 'F438 echo window',
  _hpPaired: 'pairs a word with one `$HP`', _dmgLatch: 'F354 window', _hitGroupSeq: 'shot group counter (the epoch makes ids unique)',
  _hitGroupEpoch: 'random per launch, so shot groups never collide across a restart', _lastHitFact: 'dual-emitter pairing window', lastHitAt: 'last hit time',
  _dotEcho: 'S16 echo window', _dotKill: 'S16 kill attribution window', _accZeroAt: 'S53 pairing window', _smokeHirAt: 'S53 pairing window',
  _life: 'SUSPECT: the "what hit me" ledger for this life; a restart empties the DOWN screen\'s list of who hit me',
  _lastLife: 'SUSPECT: the previous life\'s ledger, kept until the next death; lost with `_life`',
  // spawn, arm and the life
  _spawnAt: 'B5 settle window', _armPending: 'F209 arm in flight', _triggerPending: 'trigger hold in flight', _lifeBurst: 'F493 burst in flight',
  _heldZeroLife: 'F493 per life', _armedThisLife: 'B5 settle gate', _burstReached: 'F493 per life', _actSeq: 'pl4 activity counter',
  _lifeSeq: 'life counter; every reader keyed on it restarts with it',
  _pull: 'trigger press in flight', _pulledLife: 'trigger press in flight', _meleePressAt: 'a melee press in flight (F665): its swing row follows within MELEE_PRESS_MS',
  _downWarn: 'SUSPECT: the spawn-kill warning level; a restart drops it back to 1',
  _timedLifeAt: 'SUSPECT: the spawn-kill window; a death soon after a restart is not counted as a spawn kill',
  // the shield recharge (S29)
  _shieldAt: 're-assert spacing', _shieldRegen: 'recharge in flight', _shieldLoopAt: 'heartbeat spacing', _shieldDown: 'heartbeat flag',
  _shieldGaveUp: 'GAVE UP, re-earned', _shieldFillAt: 'F348 check in flight',
  _shieldQuietAt: 'SUSPECT: the recharge delay runs from it; a restart makes the 6.5 s delay start at once',
  // accuracy, smoke and recoil
  _recoil: 'S42: the reconcile re-arms the model (`_recoilArm(\'reconcile\')`)', _accuracyOffset: 'S55: the reconcile forces a fresh t4 write',
  _accHoldUntil: 'S42 hold window', _accHoldWhy: 'S42 hold window', _nativeAccWhy: 'goes with `_nativeAccUntil`',
  _nativeAccUntil: 'SUSPECT: fn-23 owns t4 until this time; after a restart the reconcile t4 write can end a smoke early',
  smoke: 'SUSPECT: a smoke on the gun (about 6 s); a restart forgets it, and the reconcile t4 write can cancel it',
  // the LEDs: every paint is a timer or a generation, and the next take repaints
  _readoutFrame: 'LED readout', _readoutHoldActive: 'LED readout', _readoutHoldStartAt: 'LED readout', _readoutHoldMs: 'LED readout',
  _readoutLastWriteAt: 'LED readout', _readoutLastPool: 'LED readout', _roLevel: 'LED bar level', _roPool: 'LED bar level', _roGen: 'LED bar generation',
  _roAnimating: 'LED bar animation', _roBlinkAt: 'LED bar blink', _roBlinkOn: 'LED bar blink', _roLevels: 'LED bar level', _roLastStartAt: 'LED bar level',
  _lightGen: 'teardown generation', _hsGen: 'headset sequence generation', _gunLife: 'gun take generation', _gunTaken: 'gun take: the relink retakes',
  _gunBand: 'gun take', _deathBlinkAt: 'out-blink repaint clock', _downRearmSent: 'one `down.rearm` per death: at worst sent once more',
  _lastHeadsetFlashAt: 'flash spacing', _lastTeamRepaintAt: 'F68 repaint clock',
  _activeRole: 'SUSPECT: the headset role held (carrier, infected, VIP); a restart stops its re-assert until MC or the mode sets it again (post-MVP modes)',
  carrying: 'SUSPECT: goes with `_activeRole`',
  // the control point: rebuilt from the next adverts (presence is a binary circle)
  hl: 'the hill listener: rebuilt from the next advert; its _possessionSaved is DERIVED through the Engine accessor', hillCallout: 'HUD card',
  _controlSite: 'latch: the next advert re-latches',
  beacon: 'last grenade beacon', _lastBeaconKey: 'F85 de-duplication', _lastBeaconAt: 'F85 de-duplication',
  // presentation: cards, callouts and lanes
  callout: 'HUD card (CALLOUT_WINDOW_MS)', _calloutSeen: 'F85 de-duplication', _downByOpen: 'S57 pairing window', _irKillOpen: 'S57 pairing window',
  _mcKillOpen: 'S57 pairing window', moment: 'HUD moment', _lanes: 'HUD lanes', _laneSeq: 'HUD row keys', card: 'HUD card', _cardSpans: 'HUD card timing',
  puLost: 'DOWN screen line', medals: 'the last kill\'s medals, for its card',
  // kit-out, lobby and results
  tutorial: 'try-out mode', tutorialWeapon: 'try-out mode', tryoutArming: 'try-out in flight', tryoutUnconfirmed: 'try-out verdict', tryoutSeen: 'try-out panel dismissed',
  browsing: 'LOADOUT browser open', loadoutAck: 'MC pick verdict (cleared after ~4 s)', pendingPick: 'pick awaiting its ack', _pickDue: 'A26 pick debounce: at worst the player picks again',
  pendingVoice: 'voice pick awaiting its debounce or its ack', _voiceSent: 'voice picks sent and not yet echoed: tell their own assign from a console edit', _voiceReq: 'voice request counter: a restart only restarts it', voiceAck: 'MC voice verdict (cleared after ~4 s)',
  kitLocked: 'lobby notice: MC enforces the lock', kitLockedFor: 'goes with `kitLocked`', ready: 'MC states it in `assign` and the welcome (`hydrate`), on only',
  refused: 'diagnostic count', endAck: 'the result screen shows again until OK', _linkedSinceEnd: 'A81: a restart in RECAP may show MC NOT REACHED until the sync track reads RECEIVED again', score: 'MC re-pushes the score on the welcome', scoreAt: 'goes with `score`',
  cuesFired: 'schedule cues: the resume does not replay passed cues', held: 'buttons held: a restart drops every press', lastButton: 'last button edge',
  _turned: 'SUSPECT: infection flip (post-MVP); a restart forgets this player turned, so a survivor result can be wrong',
});

export class Engine {
  /**
   * @param {object} o
   * @param {(frames:string[]) => (void|Promise<void>)} o.writer   write frames verbatim to the gun
   * @param {(fact:object) => void} [o.emit]                        persisted fact sink (Transport.send)
   * @param {(kind:string, body:object) => void} [o.report]         non-fact uplink (Transport.report)
   * @param {() => number} [o.now]                                  synced clock (Transport.syncedNow)
   * @param {() => number} [o.clockOffset]                          the MC offset `now()` carries over the raw clock (0 with no transport)
   * @param {() => boolean} [o.synced]
   * @param {object} [o.storage]                                    localStorage-like
   * @param {(line:string, cls?:string) => void} [o.log]
   */
  constructor({ writer, emit = () => {}, report = () => {}, now = () => Date.now(), synced = () => false,
                storage = null, log = () => {}, onChange = () => {}, delay = (ms, fn) => setTimeout(fn, ms), rng = Math.random, wallNow = () => Date.now(), clockOffset = () => 0 } = {}) {
    this.wallNow = wallNow;   // the RAW wall clock (no MC offset): the O9 snapshot measures a restart's gap on it, never on `now()`
    this.clockOffset = clockOffset;   // `now()` minus the raw clock: `_clockRebase` moves what `_load` restored when it changes
    this._restored = null;            // {offset, items}: the local times `_load` restored, still on the clock frame of `offset`
    // Round 1 review H1: EVERY reader of the clock rebases what `_load` restored first, so no read and no `_save` can see a
    // restored time on the old frame (the transport installs its offset and `connect()` saves before any tick).
    // `_clockRebase` reads only `clockOffset`, never `now()`, so this cannot recurse.
    this.writer = writer; this.emitFact = emit; this.report = report; this.now = () => (this._clockRebase(), now()); this.isSynced = synced;
    this.storage = storage; this.log = log; this.onChange = onChange; this.delay = delay; this.rng = rng;   // rng: the A15 cue-pool pick (tests seed it)
    // Typed here so strict-null checks see them always set (the reset below fills them again; null gate, 2026-11-14)
    /** @type {Record<number, { at: number, since: number | null }>} */ this._buttonUp = {};
    /** @type {Record<number, number>} */ this.held = {};
    /** @type {{ life: number, at: number } | null} */ this._writeBug = null;
    /** @type {number | null} */ this._gunHpPosAt = null;
    this.codeFaults = 0;
    this._ann = new Announcer(() => this.now(), m => this.log(m, 'li'));   // docs/announcer.md: one line or banner at a time, on this clock
    // docs/announcer.md: the ONE model of the gun's audio FIFO, and the queue of `$PLAY` writes that feeds it (play-queue.js)
    this._gun = new PlayQueue({ now: () => this.now(), delay: (ms, fn) => this.delay(ms, fn), log: m => this.log(m, 'li'),
      send: (group, why, options, onSent, mustHear) => this._write(group, why, options, true, onSent, mustHear),
      clipLen: f => this._clipLen(f), staleMs: PLAY_QUEUE_STALE_MS });
    this._ann.gun = this._gun; this._ann.sync = now => this._audioSync(now);
    // Tony 2026-09-25: my death wins (docs/announcer.md). The rules hold until the scream has ended even if the match ends
    // inside it, so no must-hear flush of the whistle's lines can land on the scream.
    this._ann.dead = () => (this.phase === 'live' && this.spawned && !this.alive) || this.now() < (this._screamUntil || 0);
    this._sirSound = {};   // `${proto}:${subtype}` -> the sound id on the `$SIR` row the gun holds (from what we wrote)
    this._psetSounds = null;   // the last `$PSET` written, split: t10 = native death scream
    /** @type {Set<string>} */ this._voiceSent = new Set();   // A91: set again by reset(); declared here so its type is known
    this.reset();
    this._load();
    this._loadNight();
    this._meleeNotReady = MELEE_NOT_READY_DEFAULT; try { const k = this.storage ? this.storage.getItem(MELEE_NOT_READY_KEY) : null; if (k != null) this._meleeNotReady = meleeNotReadyId(k); } catch (_) { /* a blocked store keeps the default */ }
  }

  reset() {
    if (this._ann) this._ann.clear();
    if (this._gun) this._gun.clear();   // the gun's audio model starts empty with the state it describes
    this.phase = 'idle';            // idle|connected|kitted|lobby|armed|live
    this.gun = null;                // {name, tail, fw?}
    this.bleUp = false; this.wsState = 'offline';
    this.gunFlapping = null;        // bench 2026-09-17: {count, next_retry_at} while the gun keeps dropping the link (BrxLink.flapping)
    this.headsetJoin = null;        // F293: {state: 'joining'|'not_joined'|'joined', since, answered} from BrxLink's `$VERSION` probe (BrxLink.headsetJoin)
    this.player = null; this.team = null; this.roster = []; this.config = null; this.frames = null;
    this.start = null;              // {match_id, go_live_t, seq, countdown_s, session?}: `session` is the MC session it arrived under (L5)
    this.matchId = null;
    this.hp = 0; this.armor = 0; this.shield = 0; this.ammo = 0; this.reserve = null; this.mag = null;
    // R2-3 (A37): WHERE the pool above came from, reported on every heartbeat. `_spawn`/`_revive`
    // fill hp/armor from `config.health` -- this phone's MODEL of the pool -- and the GUN's own
    // numbers arrive afterwards on `$LCD`/`$HP`. MC compares the heartbeat against the `$PSET` it
    // pushed, which bakes `loadout.overrides.max_hp/max_armor` and the body_armor perk, so the two
    // legitimately disagree until the gun has spoken: a player overridden DOWN to 30 hp under a 45 hp
    // config reported 45 and MC read it as a gun running an older head. Per LIFE, not per match.
    this.poolSrc = 'model';
    this.alive = false; this.deaths = 0; this.shots = 0; this.battery = null; this.fw = null;
    this.carrying = null;   // A11.6: flag team whose colour the headset is blinking while this player carries it (kept for back-compat reads; the source of truth is `_activeRole` once `headset.role` exists)
    this._activeRole = null;        // A16 §3.3: {name, tid} — the ONE headset role currently held (carrier|infected|vip|beacon|extracted), re-asserted after every hit, cleared on death
    this._lastHeadsetFlashAt = null; // led-language.md §2 (safety: bursts ≥ 1 s apart) / §5: node-initiated headset FLASH sequences (hit flash, role re-assert) share the gun burst's 1 s minimum — never the down rearm or the low-health alert
    this.latch = null;              // {shooter_num, shooter_team, at, ir_proto, ir_subtype, sensor}
    this._foreignDmgAt = null;      // F438 polish r1: when another player's damaging word last landed (a self-hit inside 1000 ms of one is a real hit)
    this._selfGunPools = null;      // F438 polish r2: the pools the gun reported on a self-hit whose restore has not landed
    this._selfHitUsed = null;       // F438 polish r2: the last word given back (one word, one give-back)
    this._selfEcho = null;          // F438: {at, health, armor, shield} -- the pools a self-hit restore or revive put back, while its echo is due
    this._hpPaired = null;          // polish r1: the damaging word (`_dmgLatch`) the last `$HP` saw, so a word pairs with one frame
    this._dmgLatch = null;          // F354: the last latch whose `$SIR` cell can move a pool (`_nonDamaging`); the `$HP` that follows is ITS damage
    this._sirFnsFor = undefined; this._sirFnsMap = null;   // F354: `_sirFns()`'s cache, keyed on the bundle object
    this._hitGroupSeq = 0;
    this._hitGroupEpoch = Math.random().toString(36).slice(2);
    this._lastHitFact = null;
    this._life = this._freshLedger();   // S56 "what hit me": this life's damage taken/dealt ledger
    this._lastLife = null;              // ...and a snapshot of the one before it, kept until the next death
    this._spawnEchoLife = null;      // C.4b: the life whose spawn echo was already read
    this._spawnEchoHeals = 0;        // C.4b reviews: echo heals this start (two at most)
    this._spawnAt = null;            // B5: this.now() of the last _spawn/_revive WRITE — the settle window below is measured from here
    this._armPending = null;         // F209: {at, flip, until, shotEnds, off, shield, offTried} from a spawn/revive write until `_armLife` ends spawn protection
    this._triggerPending = null;     // 2026-09-19: {at, due} while a timed spawn/revive holds the trigger (`$BMAP,0,98`)
    this._lifeBurst = null;          // F493: {life, at, sent} while a spawn/revive burst waits in the play queue (`_writeLife`)
    this._activeCard = null;         // ARCH-2 gate r1: {life, slot, at, until} for the ACTIVE bubble after a swap, never read off `moment`
    this._redeployCard = null;       // ARCH-2: {life, at, timed, trigMs, liveAt, over} for the REDEPLOYED takeover of a revive (`_takeover`)
    this._heldZeroLife = null;       // F493 r4: the life whose pre-spawn 0 pool `_deathPending` held (never re-examined)
    this._downWarn = 1;              // 2026-09-19: the down-screen warning level, 1..DOWN_WARN_MAX; reset at match start
    this._timedLifeAt = null;        // 2026-09-19: now() of the last timed respawn, for the spawn-kill window
    this._shieldAt = 0;              // 2026-09-19: the last shield re-assert after a hit
    // F121 rebuild: is the `$SIR` table on the gun the LIVE one? False until a `sir_pool` take lands; any write that
    // carries a `$SIR` row or `$CLEAR` (a head, above all) makes it false again, and bumps `_sirGen` so a take whose
    // write was overtaken by such a write never claims the table. Not persisted: an app restart re-sends the take.
    this._sirLive = false; this._sirGen = 0;
    this._armedThisLife = false;     // B5: true once the gun has reported hp>0 on the wire since that write — clears the settle gate early
    this.beacon = null;             // F72: {owner_team, magnitude, sensor, at} — last grenade/station beacon (proto-15 $HIR)
    this._lastBeaconKey = null;     // F85: `${owner_team}:${magnitude}` of the last beacon ACCEPTED (not merely seen), for dedupe below
    this._lastBeaconAt = 0;         // F85: this.now() of that acceptance
    this.callout = null;            // S57: {kind, name, team, at} — the latest IR callout (docs/ir-callouts.md), kept CALLOUT_WINDOW_MS then cleared in tick()
    this._calloutSeen = null;       // S57: Map `${magnitude}:${player}` -> this.now() of the last ACCEPTED word, CALLOUT_DEDUPE_MS dedupe (F85: one word, several sensors)
    // S57 kill confirm, first to arrive, once (Tony): each channel stamps ONLY its own timestamp and reads
    // ONLY the other's, so two of the SAME channel's kills close together (a real double kill) never
    // self-suppress -- only a genuinely DIFFERENT channel confirming the same kill does.
    this._downByOpen = [];           // S57 names: DOWN_BY words still waiting for their victim's DOWN, [{at, team}], oldest first
    this._irKillOpen = [];           // S57: IR kill confirms that played a cue and no MC feedback{kill} has matched yet, [{at, team}]
    this._mcKillOpen = [];           // S57: MC feedback{kill}s no IR confirm has matched yet, [{at, team}] (see `_takeKillMatch`)
    this.hillCallout = null;        // QA-05: the last transition the hill listener announced, for the HUD card
    this._controlSite = null;       // the point we are latched to; `_controlStation` reads it
    this.hold = {};                 // possession: site -> {tid -> cumulative ms} owned, as THIS node observed it
    this.observed = {};             // site -> cumulative ms this node could hear the point at all (the honest lower bound)
    this._holdMatch = null;         // T2 r1: the match the tally above belongs to
    this.hl = new HillListener(hillHost(this));
    this.deadAt = 0; this.killedBy = null; this.downReason = null; this.lastHitAt = 0;
    this._deathBlinkAt = 0;         // when the headset out-blink was last (re)painted, so a long DOWN doesn't outlast the count
    this._downRearmSent = false;    // §3.2: `down.rearm` sent for THIS death — one write per death, reset on death and revive
    // A16 §3.1/§5: the transient gun-body pool readout (frames.gun.readout). `_readoutFrame` is whatever
    // frame is PHYSICALLY on the strip right now because of this system (a band, or `gun.rest` once the
    // hold has expired) — null before the gun has been taken. `_readoutHoldActive` + the pair below drive
    // a tick()-polled expiry (the same pattern as `_downRearm`/`_reassertDeathBlink`), never `this.delay`,
    // because a hold must be repeatedly RESTARTABLE by later pool changes, not a one-shot timer.
    this._readoutFrame = null;
    this._readoutHoldActive = false;
    this._readoutHoldStartAt = 0;
    this._readoutHoldMs = 0;
    this._readoutLastWriteAt = null; // last time a readout band was actually WRITTEN (for the 300 ms coalesce window)
    this._readoutLastPool = null;    // which pool most recently moved this life (what a reload glances)
    // A16.3 (bar-spec 2026-09-07): the seven-level pool bar + drop/gain animation, active only for a
    // `gun.readout.pools[]` entry that carries `levels` (a `bands` entry is untouched, see `_gunReadoutPaint`).
    this._roLevel = null;   // level (0-6) CURRENTLY on the strip; null = nothing painted yet this life (no "from" to animate out of)
    this._roPool = null;    // which pool's `levels` table `_roLevel` belongs to
    this._roGen = 0;        // bumped on every new/cancelled animation (death/revive/a later change) -- same pattern as `_hsGen`;
                             // teardown (end/panic/BLE drop) is still `_lightGen`, checked alongside it, not a second teardown flag
    this._roAnimating = false; // true while the drop/gain animation owns the strip -- suppresses `_gunReadoutTick`'s hold-expiry
                                // revert until `_readoutSettle` arms the real hold (an in-flight animation must not be cut off mid-step)
    this._roBlinkAt = 0;       // A16.3: last time the partial-level top-segment blink toggled (0 = not blinking); tick()-polled,
                                // same reasoning as the hold itself -- a self-rescheduling `this.delay` chain cannot be restarted
    this._roBlinkOn = false;   // which half of the blink pair (`levels[l][1]` vs `[0]`) is currently on the strip
    this._lightGen = 0;             // bumped on teardown (end/panic/BLE drop) so a stray delayed $GLED/$HLED/cue write can't land after it
    this.score = null;              // ScoreRow from MC (kills/assists/accuracy) — null until synced
    this.scoreAt = 0;
    // F265 fix (polish review #2, 2026-09-18): LOCAL phone clock time of the last message received
    // from MC over the bound socket -- any kind, `time_res` included, which arrives every
    // `syncIntervalMs` (5 s) whether or not a score changed. `scoreAt` only moves on a NEW score push,
    // and MC pushes a score only on change, so a quiet 5 s of no kills used to flip a perfectly live
    // board to STALE. This is `Date.now()`, not the synced clock `this.now()` returns, because
    // `hud/score.js _boardStale` compares it against its own `Date.now()` -- see that file for the reason.
    this.lastMcMsgAt = 0;
    // A24: the MATCH RESULT, computed per recipient by MC and pushed to every node, losers included. Null until it
    // arrives. NOTHING on the node may write win or lose from the ABSENCE of this — a `victory` cue that never came
    // means "lost" and "out of coverage" identically (game test 2026-09-11 D3).
    this.result = null;             // the `result` body for THIS match (contracts §5 `result`)
    this.resultAt = 0;
    this.headEcho = null; this.echoProof = false; this.headStartSeen = false; this.configRefused = false; this.headWrittenAt = 0; this.awaitingEcho = false; this.headWriteDone = false;
    this.configQuery = null; this._configReadback = null;
    // A36: the SLOT-0 $ALCD the gun answers a head write with. `headEcho` is whatever frame came
    // back FIRST, and on a real tagger that is always $START's `$LCD,0,0,0,0,0,0,*` (protocol §3) --
    // proof the gun answered, and no evidence at all about which weapon it was just written. The
    // $ALCD echoes arrive right behind it carrying the magazine, which is what lets MC prove the
    // head LANDED rather than merely that something came back (field 2026-09-12: guns ran a
    // previous push in nearly every match and every signal MC had said `ok`).
    // A37/F-3: ...but `$ALCD` only streams on AMMO EVENTS (protocol), so a frame inside the echo
    // window may equally be a round the player fired. `butSinceHead` closes the window on the gun's
    // first `$BUT`, and MC then gets NO weapon claim rather than a magazine one round short.
    this.ammoEcho = null; this.butSinceHead = false;
    this._headWeap0 = null;      // F636: the head's own `$WEAP,0` spawn magazine and reserve, and whether it has started to go out
    this._gunTid = null;         // F206: the last $TID this node wrote (head, try-out or infection flip); `_write` restores it after any $PSET
    this._headTid = null;        // B1 guard: the $TID the gun's written head actually holds (its COMBAT team), parsed from the last head write — null until a head is written, so an unknown head never raises a false divergence
    this.spawned = false; this.ended = false;
    this.cuesFired = new Set();
    this.tutorial = false; this.tutorialWeapon = null;
    this.tryoutArming = null;       // F147: {at, clip, gunSlot, baseline, tab, kind} between a try-out weapon write and the gun's own confirming $ALCD/$LCD
    this.tryoutUnconfirmed = null;  // polish-loop pass 3: {tab, kind} | null — the LAST try-out arm timed out with no confirming report (honest, distinct from a real ✓; identified so a later pick on a DIFFERENT row/kind never inherits it)
    // A10 — self-serve kitting (docs/spec/loadout.md §4)
    this.catalog = null;            // {weapons: WeaponView[], perks: PerkView[]} — arrives in `assign`
    this.policy = null;             // {hud_select, primary:{choice, allowed_ids}, secondary:{choice, kinds, allowed_weapon_ids}, perk:{choice, allowed_perk_ids}} (A14)
    this.browsing = false;          // the HUD's LOADOUT browser is open (reported to MC as loadout_browse)
    this.game = null;               // A10 §4.6: assign.game — what the BRIEFING screen shows
    this.briefSeen = false;         // the player tapped BUILD MY KIT ▸ on the briefing (reset when kit_open flips true)
    this.loadoutAck = null;         // MC's verdict on the last pick: {slot, ok, reason, t} — tick() clears it after ~4 s
    this.pendingPick = null;        // optimistic highlight until the ack lands: {slot, kind, id, at} — the row's ⟳
    this._pickDue = null;           // A26: a weapon pick waiting out PICK_DEBOUNCE_MS before it goes to MC: {slot, kind, id, at, try}
    this.pendingVoice = null;       // Tony 2026-11-22: the voice the KIT screen shows until MC acks it: {id, at, sent}; `sent` false while it waits out VOICE_DEBOUNCE_MS
    this._voiceSent = new Set();   // voice picks sent to MC that change the voice, until an assign carries each
    this._voiceReq = 0;             // counts voice requests: MC echoes `req` in the ack
    this.voiceAck = null;           // MC's verdict on the last voice pick: {ok, reason, t}
    this.kitLocked = false;         // A27/A30: the host advanced the phase while this player was still kitting — the lobby screen says so (loadout.md §4.4)
    this.kitLockedFor = null;       // F133: the config_id the lock was raised for; a push of another game retires it
    // T2-B item 2 (2026-09-13): STANDBY (M-STANDBY §3): MC benched this player (`assign.standby: true`).
    // Forced back to KITTED-shaped, no frames written, no kit browsing -- "SITTING OUT" until PLAY sends
    // an ordinary `assign` (standby absent/false) and clears it.
    this.standby = false;
    this.tryoutSeen = null;         // weapon_id of a try-out panel the player dismissed with DONE (panel hides, gun stays armed)
    this.resync = null;             // §3.10 state machine: {step, since, lastAmmo, lastReserve}
    this.rc = new Reconcile(reconcileHost(this));   // S7.1: the relink reconcile; the engine asks it by name (reconcile.js)
    this.moment = null;             // transient HUD moment: {kind, at, data}
    this._lanes = null;             // docs/announcer.md "The three lanes": {hero, obj, feed}, drawn as each event ARRIVES (presentation only)
    this.card = null;               // C2: the announcer's own card ({kind: 'kill'|'alert', at, data}); only `show('card', …)` writes it (docs/announcer.md)
    this.probeSent = false;
    this.night = false;             // the HUD skin on screen (true = night). The player's, not the venue's: see setNight
    this.nightChoice = null;        // {session}: the player chose a skin in that MC session, so NIGHT OPS does not switch it
    this.sessionOf = () => null;    // the current MC session id (app.js wires the transport's)
    this.persistedSessionOf = () => null;   // pl3: the last MC session id the transport stored (survives an app restart)
    this.lastVoltsAt = 0;
    // B4 (2026-09-12 field session): the native BLE disconnect callback is the ONLY thing `bleUp` ever
    // relied on — a link that goes silent without the OS ever noticing (marginal RF, a supervision
    // timeout that hasn't fired, or the gun's own "app mode" tap closing) left `bleUp:true` for the rest
    // of the match while the gun sent nothing: no $HIR, no $BUT, no $VOLTS. `lastGunFrameAt` is stamped
    // on every frame off the gun (feedFrame) and reset at each (re)link; `tick()`'s watchdog below
    // forces a reconnect once nothing at all has been heard for LINK_STALE_MS, which is comfortably
    // above the ~30 s $VOLTS cadence (protocol §"idle taggers are silent" — outside app mode nothing
    // unsolicited is sent, but $VOLTS streams every ~30 s once it is opened).
    this.lastGunFrameAt = 0;
    // F272: `_gunProbe` is deliberately ephemeral (a pending write is not evidence after a restart).
    // `gunLocked` is durable through the expected power-cycle drop and an app restart, because the next
    // LIVE relink must take the destructive recovery path rather than the ordinary keep-pools reconcile.
    this._gunProbe = null; this._gunProbeSeq = 0; this._gunProbeRetryAt = 0; this._gunLifeAt = 0;
    this._gunRecovery = null; this._gunRecoverySeq = 0; this.gunLocked = null;
    // Per-instance so the bench harness / a future remote flag can turn it on without editing the
    // module, and so the B4 tests exercise the mechanism while the field ships with it off (F163).
    this.linkWatchdog = LINK_WATCHDOG_ENABLED;
    // F208: the pool watchdog. `lastPoolAt` is the last `$HP`/`$LCD`/`$ALCD`; `_shotDueAt` is a trigger press still
    // waiting for its `$ALCD`; `_noFirePulls` counts presses that never got one. See `poolStale()`.
    this.lastPoolAt = 0; this._shotDueAt = null; this._noFirePulls = 0;
    // F264: the cure. `_queryAt` is when the last probe went out and `_probeSeen` says which reply kinds it has
    // already taken, so a SOLICITED reply can be told from the gun answering a trigger. `_cure` is
    // {askedAt, asks} while a probe is outstanding; `_cureLife` and `_cureAt` are the two bounds, one per life
    // and a floor between them. `_pollAt` and `_probedLife` are the heartbeat poll's and the spawn read-back's
    // own clocks. See `_cureTick`.
    this._queryAt = 0; this._probeSeen = {}; this._probeSeq = 0; this._magQuery = null;
    this._operatorResyncPending = null;   // F287: accepted RESYNC, waiting for its own `$LIFE` -> `$HP` proof
    this._cure = null; this._cureLife = null; this._cureAt = 0; this._pollAt = 0; this._probedLife = null;
    this.cure = null;               // the cure's own VERDICT, {verdict: 'asking'|'dead'|'alive'|'no_answer', at}. Rides `statusBody` so the operator's board can tell 'the node tried and got nothing' from a bare stale claim -- a phone log reached nobody on 2026-09-18
    // S29: the shield recharge. `_shieldQuietAt` is the clock the delay runs from (a spawn, or the last
    // damage); `_shieldRegen` is {startedAt, nextAt, grants} while the node is granting; `_shieldDown` says
    // the shield BROKE this life (a spawn starts at 0 without having broken, and must not heartbeat).
    this._shieldRegen = null; this._shieldQuietAt = 0; this._shieldLoopAt = 0; this._shieldDown = false; this._shieldGaveUp = false;
    this._actSeq = 0;               // pl4: shots and hits seen, so `_writeMust` can tell the life moved on
    this._writeLost = null;         // pl4: the `_lifeSeq` whose spawn/revive write resolved false (pool `write_lost`)
    this._writeBug = null;          // bench 2026-11-14: {life, at} when that write failed on a code error (`_writeBugged`)
    this._gunHpPosAt = null;        // polish r1: the `now()` of the gun's last report of positive health ($HP or $LCD)
    this._spawnCheck = null;        // F416: {life, frames, why, writeAt, asks, heardAt, resends, resentAt, lost} while a lost spawn/revive write is checked
    this._quietFrom = 0; this._quietUntil = 0; this._quietOpen = 0;   // F416 part 2: the radio-quiet window around a must-land write
    this._poolCheck = null;         // F341: {life} while the spawn read-back's answer is owed a pool comparison
    this._poolRepair = null;        // F341: {life, attempts, dueAt, readAt, wrote} while the node repairs pools above their ceilings
    this.poolWrong = null;          // F341: {life, at, hp, armor, shield} once POOL_REPAIR_TRIES repairs did not hold (pool `pool_wrong`)
    this.hurtFired = false;         // low-health alert already sent this life
    this._hurtSent = false;         // F375: ...and its line actually written (it may wait, then be dropped)
    this._pendingHurtWrite = false; // ...and whether that alert is still sitting in its debounce window
    this.poison = null;             // S16: {proto, per, tickMs, at, until, nextAt, by:{num,team}, ticks} while a poison stack ticks (spec/node.md §3.17)
    this._dotEcho = null;           // S16: {at, pool, n} of the last tick write, until its `$HP` echo is consumed (DOT_ECHO_MS)
    this._dotKill = null;           // S16: {at, num, team} of the last HEALTH tick write, read by `_death` (DOT_KILL_MS)
    this.smoke = null;              // S53: {at, until} while a fn-23 smoke holds the gun's accuracy at 0
    this.gunAcc = null;             // S53: the live accuracy the gun last reported on `$ALCD` token 2 (active slot), null until one this life
    this._accZeroAt = null; this._smokeHirAt = null;   // S53: the two halves of a smoke landing, paired in `_smokeCheck`
    this.stunned = null;            // F15: {at, until, ammo:{slot:[mag,reserve]}} while an EMP has the gun disarmed; the ammo is the LIVE count to restore
    this._emp = null;               // the EMP perk: {match, readyAt} after a throw; a new match id reads as ready
    this._recoil = null;            // S42: {weaponId, ceiling, floor, perShot, recoverMs, value, ...} for the ACTIVE weapon's live accuracy model, or null (no profile / recoil off)
    this._accuracyOffset = 0;        // S55: the t4 modifier this node last wrote; unlike recoil, t4 survives a $WEAP/swap
    this._nativeAccUntil = 0;        // S55: fn-23 owns t4 until this clock; the node must not cancel smoke/EMP
    this._nativeAccWhy = null;
    this._lastTeamRepaintAt = null; // F68: last periodic team-colour repaint (tick(), TEAM_REPAINT_MS)
    this._accHoldUntil = 0;         // S42 × A44/A47/F15: the accuracy writer stands down until this time (`_holdAccuracyWrites`)
    this._accHoldWhy = null;        // ...and which write asked it to, published as `state().accHold` so a reader can see why
    this._buttonUp = {};            // bench 2026-11-14: $BUT id -> {at, since} of its last release (BUTTON_BOUNCE_MS)
    this._ventBind = false;         // Tony 2026-11-14: a bind re-equip waited for the vent (`_bindWrite`)
    this.held = {};                 // F123: $BUT id -> the `now()` of the press that is still down (a release deletes the entry)
    this.lastButton = null;         // the last $BUT edge either way: {id, state, at, heldMs}
    this.am = new Ammo(ammoHost(this));   // F259/F164: the magazine account and the counts per weapon slot (ammo.js)
    this.activeSlot = 0;
    this.endedMatches = [];         // match_ids already ended locally — a re-hydrated `start` for them is a no-op
    this._abortedMatch = null;      // F529: the match whose armed start this phone aborted (a late A34 end for it is ignored)
    this._skipKitLock = false;      // F529 review: the first config push after a no-result end raises no host-lock notice
    this._noMatchEnd = null;        // F529: the match a no-result end tore down; a late result for it brings the results screen back
    this._headCleared = false;      // F529 HIGH: a teardown $CLEARed the gun, so the head it holds is gone until one is written again
    this._headMarkGen = 0;          // F529 review: only the newest head write may put the mark back when it fails
    this._headRetries = 0;          // F529 review: armed head retries for this start
    this._headHealTries = 0;        // F529 (Tony): live head-heal tries for this start
    /** @type {any} */
    this._healPools = null;         // F529 (Opus review): the pools a live heal re-arms at
    this._rcPools = null; this._rebootQ = null; this._rcAgain = false;   // F532: the relink reconcile's reboot check
    this.endAck = false;            // result screen shown until the player taps OK (then the 'over' screen)
    this.onEnd = null;              // app hook: called once per ended match with a stats summary (history)
    this.onResult = null;           // A24 app hook: the result landed — PATCH the history entry for that match_id
    this.onGunLock = null;          // F695 app hook: the lock verdict, so app.js saves the log and link frames before a force close
    this.onRelink = null;           // A47 app hook: MC's operator RELINK GUN -- app.js wires it to `link.relink()` (the HUD's RELINK GUN)
    this.onGunStale = null;         // B4 app hook: the gun link watchdog fired — BrxLink should force-cycle the radio (falls back to onBleDropped() if unset, e.g. demo/tests)
    this.endedAt = 0;               // when this node saw the match end (the results screen's 30 s settle window)
    this.configPending = false;     // config arrived while the gun was unlinked → write head on relink
    this.pendingTeardown = null;    // 'end' | 'panic' owed to the gun once it relinks
    this.stations = [];             // utility items in radio range (beacon.js Presence entries), newest snapshot from the app
    this._stationSig = '';
    this.pu = new PlayerPowerups(powerupHost(this));   // A56: no powerup state before a config carries items (powerup-player.js)
    this._awakeAt = 0;              // §3.11: `now()` of the last tick or gun frame — the evidence the webview was RUNNING. 0 = never (a cold start), which resume() reads as a full suspension.
  }

  get hill() { return this.hl.hill; }
  set hill(value) { this.hl.hill = value; }
  get _possessionSaved() { return this.hl._possessionSaved; }
  set _possessionSaved(value) { this.hl._possessionSaved = value; }

  /** The engine's proof of life: tick() and every frame off the gun stamp it, so `resume()` can tell a
   *  webview that was frozen from one that never stopped ticking (RESUME_GAP_MS). */
  _awake() { this._awakeAt = this.now(); }
  /** The open reconcile window ({since, ammo}) or null. The engine asks `this.rc` its named questions; this accessor
   *  is the view tests and older readers use, and the setter stages a window in a test. */
  get reconciling() { return this.rc.window; }
  set reconciling(w) { this.rc.window = w; }
  /** The reload takeover in flight ({at, ms, slot, from, cap, mag, lastGainAt, ...}) or null: ammo.js owns it. This
   *  accessor is the view the demo, the HUD tests and older readers use; the setter stages a takeover in a test. */
  get reloading() { return this.am.reloading; }
  set reloading(r) { this.am.reloading = r; }
  /** The ALT swap in flight ({at, from, to}, or a pickup's switch card with `pu`) or null: ammo.js owns it. The view
   *  the HUD tests and older readers use; the setter stages or clears a swap in a test. */
  get switching() { return this.am.switching; }
  set switching(s) { this.am.switching = s; }

  // ---------- persistence (§3.7) ----------
  _save() {
    if (!this.storage) return;
    const now = this.now();   // round 1 review H1: read FIRST, so its rebase lands before any restored time below is read
    try {
      const body = JSON.stringify({
        v: ENGINE_STORE_V,   // M4: inside the compared body, so EFF-1's skip is unchanged
        // Review round 2 H1: the EFFECTIVE phase. After a restart the phase is `idle` and the restored one waits in `_pendingPhase`
        // for the relink; a save in that gap (the transport connecting, a welcome) stored `idle`, so a second restart skipped
        // every live-only restore below and the relink re-spawned the gun at full health. A path that drops the restored phase
        // (a new-match welcome, a bench, `forgetGun`) clears `_pendingPhase`, so it stays dropped.
        phase: this.phase === 'idle' && this._pendingPhase ? this._pendingPhase : this.phase, gun: this.gun, player: this.player, team: this.team, roster: this.roster,
        config: this.config, frames: this.frames, start: this.start, matchId: this.matchId,
        deaths: this.deaths, shots: this.shots, spawned: this.spawned, ended: this.ended,
        // A24: `ended` alone is not enough to restore the results screen. `resultWait` needs `endedAt` (the
        // 30 s settle window is measured from it) and a falsy one pins the screen on PENDING for ever — a
        // relaunch during recap could never reach MC NOT REACHED, and a result already pushed was lost with it.
        endedAt: this.endedAt, result: this.result, resultAt: this.resultAt,
        // combat state — WITHOUT this a rejoin defaults alive:false/hp:0, the recovery guard stamps a
        // death, and auto-respawn HEALS you to full: force-close at 1 hp, reopen, get a free respawn
        // (bench 2026-09-04, Tony — a real cheat). Restoring the real pools closes it; the resync still
        // corrects anything that changed while the link was down.
        alive: this.alive, hp: this.hp, armor: this.armor, shield: this.shield, deadAt: this.deadAt, killedBy: this.killedBy, downReason: this.downReason,
        endedMatches: this.endedMatches.slice(-8), abortedMatch: this._abortedMatch, noMatchEnd: this._noMatchEnd, headCleared: this._headCleared, configPending: this.configPending, pendingTeardown: this.pendingTeardown,
        catalog: this.catalog, policy: this.policy, game: this.game, briefSeen: this.briefSeen,
        // B4/T2-B-1: without this, a restart mid-match forgets the probe ran and the relink's defensive
        // `$PHONE,*` resend (onBleConnected) never fires -- exactly the case it was added for.
        probeSent: this.probeSent,
        // F272: only the verdict persists, and only for this match. Pending probe timestamps never do.
        gunLocked: this.gunLocked,
        // T2-B item 2: a benched player who force-closes must come back SITTING OUT, not to a normal
        // kit screen that lets them browse/ready while MC still thinks they are parked.
        standby: this.standby,
        // A56: an app restart mid-match must still end a held item (the switch-back needs `held.back`, the saved weapon and its
        // counts, and `held.trig`, the slot on the trigger), re-equip slot 0 after a death with a heavy held, and keep the
        // overshield out of the S29 refill's way.
        // F164: this life's live counts, per slot the gun has reported: {slot: [mag, reserve]}. Without them a restart
        // mid-match left `am.liveAmmo()` on the spawn rows, and the relink's reconcile handed out a full magazine and
        // reserve. A spawn or revive empties the maps, so the next save drops the old life's counts.
        ammo: this.am.saved(), lastLoadout: this.am.lastLoadout, slot: this.activeSlot,   // F418: a restart keeps the trigger slot
        heat: this.am.heatSaved(),   // T2 r1: a lockout survives a restart, so its dry pulls are still not GUN NOT FIRING
        pu: this.pu.snapshot(),
        // T2: KOTH possession is a CUMULATIVE tally MC merges by max per node, so a restart that zeroed it lost every second
        // held before it. The tally as last REPORTED (`_possessionSaved`, every POSSESSION_REPORT_MS and at the whistle) is
        // what MC already has, and it changes only on a report, so it costs EFF-1 no extra writes.
        possession: this._possessionSaved ? JSON.parse(this._possessionSaved) : null, holdSource: this._holdSource,
        // T2: the panic guard. A welcome re-delivering the panicked schedule after a restart must still be refused.
        panicked: this._panicked,
        // Engine review Lows #12: a restart mid-stun or mid-poison must not end either early. Both carry an absolute deadline on
        // the engine clock; `_load` restores one only while that deadline is still in the future.
        // Review r1 H1: REMAINING ms, never an absolute deadline: `now()` carries an MC offset that the transport restores only
        // after this engine has loaded, so deadlines from the old session are not comparable with the new clock. The gap of
        // the restart is measured on the raw wall clock (`rawSavedAt`, stamped below on the same write).
        // Cross-lane review #4: the offset every absolute time above was read on, so `_load` can put them on its own clock.
        clockOffset: this.clockOffset(),
        stunned: this.stunned ? { at: this.stunned.at, leftMs: this.stunned.until - now, ammo: this.stunned.ammo } : null,
        poison: this.poison ? { ...this.poison, until: undefined, nextAt: undefined, leftMs: this.poison.until - now, nextInMs: this.poison.nextAt - now } : null,
        emp: this._emp ? { match: this._emp.match, leftMs: this._emp.readyAt - now } : null,   // a restart must not hand the throw back early
      });
      // EFF-1 (review 2026-10-10): every live tick reaches here, and the whole state is about 16.6 KB, so writing it each
      // time was about 70 KB/s into the WebView's storage. Write only when the state changed, or once a heartbeat so the
      // blob never ages out (`_load` drops one older than CONFIG_TTL_MS). The two stamps stay out of the comparison.
      const wall = this.wallNow();
      if (body === this._savedBody && this._savedTo === this.storage && Math.abs(wall - (this._savedWall || 0)) < SAVE_HEARTBEAT_MS) return;   // a stepped clock saves too
      this.storage.setItem(KEY, `${body.slice(0, -1)},"savedAt":${JSON.stringify(now)},"rawSavedAt":${JSON.stringify(wall)}}`);
      this._savedBody = body; this._savedWall = wall; this._savedTo = this.storage;
    } catch (e) {
      // O9: say so once per failure streak (a full or blocked store fails on every save), and again after a good one.
      if (!this._saveFailing) this.log(`persist failed: ${e && e.message || e}`, 'le');
      this._saveFailing = true; return;
    }
    this._saveFailing = false;
  }
  _load() {
    if (!this.storage) return;
    let undo = null;
    try {
      const raw = this.storage.getItem(KEY); if (!raw) return;
      const s = JSON.parse(raw);
      if (!s || typeof s !== 'object') throw new Error('persisted context is not an object');
      // M4: no `v` is version 1 (every blob an older build wrote). Any other `v` this build does not know is not restored.
      if (s.v !== undefined && s.v !== ENGINE_STORE_V) {
        const msg = `persisted context (${KEY}) has unknown schema v ${JSON.stringify(s.v)}, starting fresh`;
        queueMicrotask(() => this.log(msg, 'le'));   // after construction, as the catch below does
        return;
      }
      // Cross-lane review #5: age the blob on the RAW clock. `savedAt` is on the synced clock and `now()` here is raw (no transport
      // yet), so a phone 30+ min ahead of MC dropped a live match. An old blob without the raw stamp keeps the old check.
      const age = Number.isFinite(s.rawSavedAt) ? this.wallNow() - s.rawSavedAt : (s.savedAt ? this.now() - s.savedAt : 0);
      if (age > C.CONFIG_TTL_MS) { queueMicrotask(() => this.log('persisted context expired', 'li')); return; }   // F566: after construction, as its neighbours
      const next = { gun: s.gun, player: s.player, team: s.team, roster: s.roster || [], config: s.config,
        frames: s.frames, start: s.start, matchId: s.matchId, deaths: s.deaths || 0, shots: s.shots || 0,
        spawned: !!s.spawned, ended: !!s.ended, endedAt: s.endedAt || 0, result: s.result || null, resultAt: s.resultAt || 0,
        endedMatches: s.endedMatches || [], _abortedMatch: s.abortedMatch || null, _noMatchEnd: s.noMatchEnd || null, _headCleared: !!s.headCleared, configPending: !!s.configPending, pendingTeardown: s.pendingTeardown || null,
        alive: !!s.alive, hp: s.hp || 0, armor: s.armor || 0, shield: s.shield || 0, deadAt: s.deadAt || 0, killedBy: s.killedBy || null, downReason: s.downReason || null,
        catalog: s.catalog || null, policy: s.policy || null, game: s.game || null, briefSeen: !!s.briefSeen,
        probeSent: !!s.probeSent, standby: !!s.standby, activeSlot: Number.isInteger(s.slot) ? s.slot : 0,
        gunLocked: s.gunLocked && s.gunLocked.match_id === s.matchId && s.phase === 'live' ? s.gunLocked : null,
        _panicked: s.panicked && typeof s.panicked === 'object' && s.panicked.match_id ? s.panicked : null,   // T2
        // T2: this node's possession tally, [hold, observed] as last reported; a malformed one reads as none
        ...(Array.isArray(s.possession) && [0, 1].every(i => s.possession[i] && typeof s.possession[i] === 'object' && !Array.isArray(s.possession[i]))
          // Review round 2 M1: `_possessionSaved` is what `_save` writes back, so it is seeded from the restored pair. Left empty, the
          // first save after a restart wrote `possession: null` and a second restart lost the tally. Restore r1 #5: the REPORT's
          // `_possessionSig` stays empty, so the first tally still goes out: MC's own replay of it can fail.
          ? { hold: s.possession[0], observed: s.possession[1], _holdSource: typeof s.holdSource === 'string' ? s.holdSource : null, _holdMatch: s.matchId || null,
              _possessionSaved: JSON.stringify([s.possession[0], s.possession[1]]) }
          : { hold: {}, observed: {}, _holdSource: null, _holdMatch: null, _possessionSaved: '' }),
        ...this._loadTimed(s) };
      // O9: apply as one step. Remember what every touched field held, so a throw below puts the fresh engine back.
      // Engine split (b): the ALT pointer and the ammo account live on `this.am` (ammo.js), so their copies are taken there.
      const touched = [...Object.keys(next), '_pendingPhase', '_restored'];
      const before = {}; for (const k of touched) before[k] = this[k];
      const am = /** @type {Ammo} */ (this.am), amBefore = { acct: { ...am.acct }, prevAmmo: { ...am.prevAmmo }, prevReserve: { ...am.prevReserve }, lastLoadout: am.lastLoadout,
        heatBySlot: am.heatBySlot, heatAt: am.heatAt, everHeated: am.everHeated, heatLock: am.heatLock, ventLock: am.ventLock, ventLockAt: am.ventLockAt };   // `heatRestore` replaces these, never edits them
      const puBefore = this.pu.snapshot();
      undo = () => { Object.assign(this, before); Object.assign(am, amBefore); if (puBefore) this.pu.restore(puBefore); else this.pu.reset(); };
      Object.assign(this, next);
      am.acct = { ...am.acct }; am.prevAmmo = { ...am.prevAmmo }; am.prevReserve = { ...am.prevReserve };   // the restore below writes copies, so `amBefore` stays untouched
      { const l = Number.isInteger(s.lastLoadout) ? s.lastLoadout : s.altPtr; am.lastLoadout = l === 1 ? 1 : 0; }   // ammo.js `lastLoadout` (an older save's `altPtr`)
      if (s.phase === 'live' && s.ammo && typeof s.ammo === 'object') am.restore(s.ammo);   // F164
      if (s.phase === 'live' && s.heat && typeof s.heat === 'object') am.heatRestore(s.heat);   // T2 r1
      if (s.pu && typeof s.pu === 'object') this.pu.restore(s.pu);   // A56
      this._restored = this._restoredClock(s);
      // Phase is re-derived when the gun reconnects (resumeSchedule); until then we are idle.
      this._pendingPhase = s.phase;
    } catch (e) {
      if (undo) { try { undo(); } catch (_) { /* nothing left to undo */ } }
      // _load runs inside the constructor, and the host's log callback may read the engine it is still building (app.js):
      // emit after construction, never during it.
      const msg = `persisted context unreadable, starting fresh: ${e && e.message || e}`;
      queueMicrotask(() => this.log(msg, 'le'));
    }
  }
  /** Engine review Lows #12: the stun and the poison stack out of a saved blob, each only for a live, living player and only
   *  while its stored deadline is still ahead of the clock. An expired one restores nothing: the relink's reconcile then
   *  re-arms with the live counts, as it always did. PURE (reads `this.now()`); a malformed field reads as none. */
  _loadTimed(s) {
    const now = this.now(), live = s.phase === 'live' && !!s.alive && !!s.spawned && !s.ended;
    const gone = Number.isFinite(s.rawSavedAt) ? Math.max(0, this.wallNow() - s.rawSavedAt) : Infinity;   // no stamp: no way to age it, so drop it
    const st = s.stunned, p = s.poison;
    const stunLeft = live && st && typeof st === 'object' ? Number(st.leftMs) - gone : 0;
    const stunned = stunLeft > 0 && st.ammo && typeof st.ammo === 'object' ? { at: now, until: now + stunLeft, ammo: st.ammo } : null;
    const poisonLeft = live && p && typeof p === 'object' ? Number(p.leftMs) - gone : 0;
    const poison = poisonLeft > 0 && p.per > 0 && p.tickMs > 0 && Number.isFinite(p.nextInMs)
      ? { proto: p.proto, per: p.per, tickMs: p.tickMs, durMs: Number(p.durMs) || p.tickMs, at: now, until: now + poisonLeft, nextAt: now + Math.max(0, p.nextInMs - gone),
          by: { num: Number(p.by && p.by.num) || 0, team: Number(p.by && p.by.team) || 0 }, ticks: Number(p.ticks) || 0, cuePending: !!p.cuePending } : null;
    // The EMP cooldown runs on the match clock, so it keeps running dead or alive; only its match id has to match.
    const e = s.emp, empLeft = e && typeof e === 'object' ? Number(e.leftMs) - gone : 0;
    const emp = empLeft > 0 && e.match ? { match: e.match, readyAt: now + empLeft } : null;
    return { stunned, poison, _emp: emp };
  }
  /** Cross-lane review #4. `_load` runs in the constructor, before app.js has a transport, so `now()` is the raw clock there; the
   *  transport then installs its MC offset and `now()` steps by it. Every local absolute time `_load` restored is put on the
   *  load's clock here, and `_clockRebase` moves it by each later step, so it keeps measuring real time.
   *  - Saved as absolute times on the old session's clock: `deadAt`, `endedAt`, `resultAt`, the heat times (T2 r1) and the powerup times
   *    (`pu.clockItems`). They move by (load offset - saved offset). A blob without `clockOffset` (saved before this change)
   *    cannot say, so they stay as they are and are not tracked. That is right whenever the old session's offset equals the
   *    new one, the normal case because `Clock` persists its offset; it is wrong only on a one-time upgrade where it changed.
   *  - Rebuilt from the time LEFT by `_loadTimed`: the stun and the poison. Already on the load's clock.
   *  MC's own times (`start.go_live_t`, the `result` body) are on MC's clock by definition and are never moved. */
  _restoredClock(s) {
    const offset = this.clockOffset(), items = [], am = /** @type {Ammo} */ (this.am);
    // Heat HUD: the vent lock's OVERHEAT cap. A saved `ventAt` is on the saved clock; an older save's guess (`heatRestore`) is on
    // this clock already, like the stun below, so it skips the first shift and is still tracked after.
    const vent = am.ventLock == null ? null : Number.isFinite(s.heat && s.heat.ventAt) ? 'saved' : 'guessed';
    const field = (o, k) => { let v = o[k]; if (Number.isFinite(v) && v) items.push({ live: () => o[k] === v, shift: d => { v += d; o[k] = v; } }); };
    const obj = (get, keys) => { const o = get(); if (o && typeof o === 'object') items.push({ live: () => get() === o, shift: d => { for (const k of keys) if (Number.isFinite(o[k])) o[k] += d; } }); };
    if (Number.isFinite(s.clockOffset) && Number.isFinite(offset)) {
      field(this, 'deadAt'); field(this, 'endedAt'); field(this, 'resultAt'); this.pu.clockItems(field, obj);
      for (const slot of Object.keys(this.am.heatAt)) field(this.am.heatAt, slot);   // T2 r1: the heat times, each until a new reading
      if (this.am.heatLock) { field(this.am.heatLock, 'at'); field(this.am.heatLock, 'lastAt'); }
      if (vent === 'saved') field(am, 'ventLockAt');
      const d = offset - s.clockOffset; if (d) for (const it of items) it.shift(d);
    }
    if (vent === 'guessed') field(am, 'ventLockAt');
    obj(() => this.stunned, ['at', 'until']); obj(() => this.poison, ['at', 'until', 'nextAt']); obj(() => this._emp, ['readyAt']);
    return items.length && Number.isFinite(offset) ? { offset, items } : null;
  }
  /** Cross-lane review #4: when the MC offset `now()` carries has changed since the last pass, move every time `_load` restored
   *  by that change, and only by it: each pass applies the step since the one before, so a second step (a resync) is applied
   *  once and nothing moves twice. A time the engine sets after the load (a new stun, a new death) is a new value or object, is
   *  already on the synced clock, and is never touched. A restored object the engine changes IN PLACE (a stun extension, a
   *  poison refresh, `nextAt +=`) is still the restored object and keeps moving with the steps, which keeps it on real time.
   *  Runs inside every `now()` read (constructor), so it must never call `this.now()`. */
  _clockRebase() {
    const r = this._restored; if (!r) return;
    const offset = this.clockOffset(); if (!Number.isFinite(offset) || offset === r.offset) return;
    const d = offset - r.offset; r.offset = offset;
    r.items = r.items.filter(it => it.live());
    for (const it of r.items) it.shift(d);
    if (!r.items.length) this._restored = null;
  }
  clearPersisted() { this._savedBody = null; try { this.storage && this.storage.removeItem(KEY); } catch (_) { /* ignore */ } }   // EFF-1: the next save writes

  /** F202: forget only the locally owned tagger so the picker can bind another one.
   *  The MC player/roster context stays intact and will be re-bound when the next gun connects. */
  forgetGun() {
    this.gun = null;
    this.bleUp = false;
    this.probeSent = false;
    this.fw = null;
    this.battery = null;
    this.lastVoltsAt = 0;
    this.headEcho = null;
    this._pendingPhase = null;
    this._set('idle');
    this._save();
    this._changed();
  }

  // ---------- helpers ----------
  _set(phase) {
    if (this.phase === phase) return;
    this.log(`phase ${this.phase} → ${phase}`, 'lk');
    this.phase = phase;
    if (phase === 'armed' || phase === 'live') {
      this._autoNight();
      if (this._gun) this._gun.dropNamed('apply preview');   // A91: a voice preview still queued on the phone never plays once the match starts
    }
    this._changed();
  }

  // ---------- HUD skin (Tony, bench 2026-09-17) ----------
  // NIGHT OPS (`config.night`) dims the gun and headset LEDs. It does not own the phone screen: each player picks
  // day or night on their own HUD, at any time. NIGHT OPS only sets the default, at ARMED/LIVE, for a player who
  // has not picked in this MC session. A pick lasts for the MC session, across matches and app restarts; a fresh
  // MC session lets NIGHT OPS lead again. The skin itself is remembered on the phone either way.
  setNight(on) {
    this.night = !!on;
    this._takeoverLatch();   // ARCH-2: a REDEPLOYED card the night does not draw is over, and does not come back by day
    this.nightChoice = { session: this.sessionOf() || null };
    this._storeNight();
    this.log(`skin: ${this.night ? 'night' : 'day'} (player's choice)`, 'li');
    this._changed();
  }
  /** True when the player picked a skin in the current MC session. A pick made before joining any MC joins the next one.
   *  Bench/review 2026-09-17: on an app restart mid-match the gun can relink over BLE (fast, local) before MC's
   *  welcome (a network round trip) has told the node its session id back, so `sessionOf()` reads null for a
   *  window in which `_autoNight` can still fire (ARMED/LIVE). Falling back to the PERSISTED session here (the
   *  one this pick is already tied to) treats "session not known yet" as "not proven different", so NIGHT OPS
   *  cannot override a real pick just because the welcome is late. Once the welcome arrives with a genuinely
   *  different session id, the fallback stops applying and a fresh MC session leads NIGHT OPS again as designed. */
  ownNightChoice() {
    const c = this.nightChoice; if (!c) return false;
    // pl3 (2026-09-17): the transport's last PERSISTED MC session comes before the pick's own. A pick from session
    // s1, then a welcome from s2, then a restart: the pick's session would still read "same" and block NIGHT OPS.
    const cur = this.sessionOf() || this.persistedSessionOf() || c.session || null;
    if (c.session == null && cur != null) { c.session = cur; this._storeNight(); }
    return (c.session || null) === cur;
  }
  _autoNight() {
    if (!this.config || !this.config.night || this.night || this.ownNightChoice()) return;
    this.night = true; this._storeNight();
    this.log('skin: night (NIGHT OPS)', 'li');
  }
  _loadNight() {
    if (!this.storage) return;
    try {
      this.night = this.storage.getItem(NIGHT_KEY) === '1';
      const c = JSON.parse(this.storage.getItem(NIGHT_CHOICE_KEY) || 'null');
      this.nightChoice = c && typeof c === 'object' ? { session: typeof c.session === 'string' ? c.session : null } : null;
    } catch (_) { /* a blocked or corrupt store starts on day with no pick */ }
  }
  /** F665: set the melee not-ready sound (`'U55'`), or turn it off (`null`, `''`). Kept in `brx.melee_not_ready` (an off switch
   *  is kept as an empty value), so it survives an app restart. Returns the id now in force, or null. The default is
   *  N92. From WSL over CDP: `brx.engine.setMeleeNotReady('')` is off. */
  setMeleeNotReady(v) {
    const id = meleeNotReadyId(v);
    this._meleeNotReady = id;
    try { if (this.storage) this.storage.setItem(MELEE_NOT_READY_KEY, id || ''); } catch (_) { /* best-effort */ }
    this.log(`melee not-ready sound: ${id || 'off'} (F665)`, 'li');
    return id;
  }
  /** F665: true when any sound is playing, waiting on the gun, or held on the phone, or the play gap has not run out. The
   *  not-ready sound must play at the press or not at all, so it never waits behind any of these. */
  _audioBusyNow(now) {
    const g = this._gun, a = this._ann;
    return a.audioBusy(now) || a.queue.length > 0 || g.holding() || g.outstanding(now) > 0
      || (g.nextAt || 0) > now || (g.lastAt != null && g.lastAt + g.gapMs > now);
  }
  /** F665: a melee press the gun refuses (inside the cooldown) plays the not-ready sound once, now, while live
   *  and alive. A busy speaker drops it: a late beep is worse than none. If a refused swing sends no `$BUT`, this never runs. */
  _meleeNotReadyCue(now) {
    const id = this._meleeNotReady;
    if (!id || this.phase !== 'live' || !this.alive) return;
    const cd = this.meleeCooldown(now);
    if (!cd || !(cd.leftMs > 0)) return;
    if (this._audioBusyNow(now)) { this.log(`melee not ready (${cd.leftMs} ms left): the speaker is busy, no sound`, 'li'); return; }
    this._write([`$PLAY,,4,6,${id},,,,*`], `F665: melee not ready (${cd.leftMs} ms left)`);
  }
  _storeNight() {
    if (!this.storage) return;
    try {
      this.storage.setItem(NIGHT_KEY, this.night ? '1' : '0');
      if (this.nightChoice) this.storage.setItem(NIGHT_CHOICE_KEY, JSON.stringify(this.nightChoice)); else this.storage.removeItem(NIGHT_CHOICE_KEY);
    } catch (_) { /* best-effort */ }
  }
  _changed() { this._takeoverLatch(); this._save(); try { this.onChange(this); } catch (_) { /* ignore */ } }
  /** Maint review 2026-09-17: the one reading of the `STAND_DOWN` table. `names` is THIS call site's subset --
   *  every site names its own, because the sets genuinely differ -- and the answer is the first name in table
   *  order that blocks, else null. Truthy means "stand down". PURE.
   *
   *  `now` defaults to a fresh clock reading; a caller already inside `tick` passes the tick's own `now`, which
   *  is what `_recoilFlush` and `_noFireTick` do. A name that is not in the table is ignored here and caught by
   *  engine.test.mjs instead, so a typo can never throw at a player mid-match. */
  _standDown(names, now = this.now()) {
    for (const [name, test] of STAND_DOWN) if (names.includes(name) && test(this, now)) return name;
    return null;
  }
  /** Every gun write goes through here, and the deny list is enforced HERE, not in the bundle: a frame whose
   *  command word is in `NODE_DENIED_COMMANDS` (generated from `protocol.DENIED_COMMANDS`: persistent state,
   *  pairing, DFU, the IR word-format switch, factory tests, and `$DPLAY`, which blocks the gun's main loop
   *  with the serial port unread) is dropped and logged, whatever MC, a debug panel or a stale bundle says.
   *  `docs/spec/transport-hardening.md` §4. */
  /** @param {any} frames @param {string} why @param {any} [options] @param {boolean} [playScheduled] @param {any} [onSent]
   *  @param {boolean} [mustHear] @returns {any} what the link answers (true, false or null), or its promise */
  _write(frames, why, options = undefined, playScheduled = false, onSent = null, mustHear = false) {
    if (!frames || !frames.length) return;
    // DENY FIRST, THEN THE TEAM. Do not swap these two steps for tidiness: the order is the behaviour, and
    // stage.py `write` does it in exactly this order (`test_stage_mirror` reads both bodies and fails on
    // whichever one moves). Restore the team first and a denied `$PSET` dropped afterwards leaves its `$TID`
    // behind as an orphan, because `$TID` is a KNOWN command and the deny filter has no reason to take it.
    // The gun would then read a team byte for a `$PSET` that never arrived. Filter first and no `$PSET` is
    // left to insert behind. Nothing on the deny list is a `$PSET` today, so this is latent, not live. It is
    // written down because the two steps look independent, and the next person to tidy this function will
    // otherwise reorder them.
    const denied = frames.filter(f => typeof f === 'string' && deniedCommand(f));
    if (denied.length) {
      this.refused = (this.refused || 0) + denied.length;
      this.log(`write ${why}: REFUSED ${denied.length} frame(s) the node must never send: ${denied.map(f => f.split(',')[0]).join(' ')}`, 'le');
      frames = frames.filter(f => !denied.includes(f));
      if (!frames.length) return;
    }
    frames = this._tidAfterPset(frames);   // LAST, and after the deny filter above, for the orphan `$TID` reason written there (F206)
    // A write with a `$PLAY` goes through the play queue (play-queue.js), which sends it back here, `playScheduled`.
    if (!playScheduled && frames.some(f => typeof f === 'string' && f.startsWith('$PLAY,'))) return this._gun.enqueue(frames, why, { options, onSent, mustHear });
    // Tony 2026-11-08: the phone owns the swap; every `$BMAP` for the trigger or ALT goes through here, resolved when the write
    // is SENT (Codex: a burst the play queue held back must bind the slot of that moment, not of when it was queued)
    // Bench 2026-11-14: a throw in our own code below is a BUG, never a lost write (`_writeFault`): F416 must not send it again.
    let step = 'bindRows', hasPlay = false;
    /** @type {{ result: any } | null} */
    let handed = null;
    try {
      frames = this._bindRows(frames);
      // Cross-lane r2 C1: a write may settle its rows when it is SENT (a burst the play queue held back), not when it was built.
      step = 'atSend';
      if (options && typeof options.atSend === 'function') frames = options.atSend(frames);
      step = 'write';
      // F121 rebuild: a `$SIR` row or a `$CLEAR` leaves the gun's table something other than a `sir_pool` take, so the
      // next protection release must write one. Marked at CALL time, like the write order itself. stage.py `write` mirrors it.
      if (frames.some(f => typeof f === 'string' && (f.startsWith('$SIR,') || f.startsWith('$CLEAR')))) { this._sirGen++; this._sirLive = false; }
      hasPlay = frames.some(f => typeof f === 'string' && f.startsWith('$PLAY,'));
      frames = this._audioWrite(frames, why, hasPlay);   // admit a PLAY only when the link sends it
    } catch (e) { return this._writeFault(why, step, e, options); }
    if (!frames.length) return;
    this.log(`write ${why}: ${frames.length} frame(s)`, 'li');
    try {
      // the gun model takes this write's stops and clips as the link sends them (play-queue.js `track`)
      const wire = hasPlay ? this._gun.track(frames, why, onSent, () => this._audioWrite([PLAYX], why)) : null;
      const writeOptions = wire ? { ...options, onFrameSent: frame => {
        if (options && options.onFrameSent) options.onFrameSent(frame);
        if (frame === PLAYX) wire.stop();
        if (typeof frame === 'string' && frame.startsWith('$PLAY,')) wire.play(frame);
      } } : options;
      const ammoRows = frames.some(f => typeof f === 'string' && (f.startsWith('$AMMO,') || f.startsWith('$WEAP,')));
      const gens = ammoRows ? this.am.echoGens(frames) : null;   // bug 3 r2 M2: the windows this write owns, at call time
      // F590 (brx3 review): what the windows were before the hold, and whether any frame left, as stage.py `write` keeps them
      const before = ammoRows ? this.am.echoUntils(frames, gens) : null;
      let sentAny = false;
      const sendOptions0 = ammoRows ? { ...(writeOptions || {}), onFrameSent: frame => { sentAny = true; if (writeOptions && writeOptions.onFrameSent) writeOptions.onFrameSent(frame); } } : writeOptions;
      // the gun's spawn wait (`_gunSpawnWaitMs`) runs from when the gun reads `$SPAWN`, and a swap ends when it reads the trigger
      // bind (`_gunSwapReadyAt`): each stamped at the hand-off, and again, later, when the link reports the frame sent (a write
      // can queue behind others), plus the air time. Each only ever moves later.
      const spawnRow = frames.find(f => typeof f === 'string' && f.startsWith('$SPAWN,'));
      if (spawnRow) this._gunSpawnAt = this.now() + GUN_SPAWN_AIR_MS;
      const bindRow = frames.filter(f => typeof f === 'string' && /^\$BMAP,0,\d+,/.test(f)).pop(), bindFn = bindRow ? +bindRow.split(',')[2] : null;
      // `pending` while a link that answers later has not sent the frame yet: the swap timer reads it as leaving now
      const bindAt = bindRow && bindFn < 98 ? { slot: bindFn, at: this.now() + GUN_SPAWN_AIR_MS, pending: false, sent: false } : null;
      if (bindAt) this._gunBindAt = bindAt;
      // bench 2026-11-14 (P0): a burst can carry `$SPAWN` with only the hold (`$BMAP,0,98`, no stamp), so each stamp is guarded
      const sendOptions = spawnRow || bindAt ? { ...(sendOptions0 || {}), onFrameSent: frame => {
        if (frame === spawnRow) this._gunSpawnAt = Math.max(this._gunSpawnAt || 0, this.now() + GUN_SPAWN_AIR_MS);
        // F687 review: a heal burst's stop sits deep in a long write, so its PLAY_SETTLE_MS hold runs from its send too
        if (frame === PLAYX && spawnRow && !hasPlay) this._gun.hold(this.now() + PLAY_SETTLE_MS);
        if (bindAt && frame === bindRow) { bindAt.at = Math.max(bindAt.at, this.now() + GUN_SPAWN_AIR_MS); bindAt.sent = true; bindAt.pending = false; }
        if (sendOptions0 && sendOptions0.onFrameSent) sendOptions0.onFrameSent(frame);
      } } : sendOptions0;
      const result = this.writer(frames, why, sendOptions);
      handed = { result };
      if (bindAt && !bindAt.sent && result && typeof result.then === 'function') {
        bindAt.pending = true;   // a write the link settles with no frame report (refused, or a writer that never reports) stops waiting then
        const done = () => { if (bindAt.pending) { bindAt.pending = false; bindAt.at = Math.max(bindAt.at, this.now() + GUN_SPAWN_AIR_MS); } };
        result.then(done, done);
      }
      this._noteBindSent(frames, result);   // Tony 2026-11-08: what the gun's trigger is bound to, for `_bindTick`
      // Bug 3 r1 M1: the gun's echo of an `$AMMO`/`$WEAP` row comes after the write LANDS, so its window restarts then.
      if (ammoRows && result && typeof result.then === 'function') {
        // F570 (bench 2026-10-17): the gun echoes each row as it READS it, so a long write's early rows echo while it is still
        // on the link, past a window stamped at the call. Hold this write's windows open until it settles, then restart them;
        // a failed write that sent a frame restarts them too, so they close ACC_ECHO_MS later instead of staying open. F590: a
        // failed write that sent nothing lands nothing, so the hold is put back (stage.py `write`).
        this.am.holdEchoes(frames, gens);
        const settled = ok => { if (ok === false && !sentAny) this.am.restoreEchoes(before, gens); else this.am.restampEchoes(frames, gens); };
        result.then(settled, () => settled(false));
      }
      if (!hasPlay && onSent) onSent();
      const playFrame = hasPlay ? frames.find(f => typeof f === 'string' && f.startsWith('$PLAY,')) : null;
      if (wire && result && typeof result.then === 'function') return result.then(ok => { if (ok !== false && ok !== null && !wire.noted()) wire.play(playFrame); return ok; });
      if (wire && result !== false && result !== null && !wire.noted()) wire.play(playFrame);
      return result;
    } catch (e) {
      // the frames already went to the link: its own answer says whether they landed, and the throw is still a BUG
      if (handed) { this._writeFault(why, 'write', e, undefined); return handed.result; }
      return this._writeFault(why, 'write', e, options);
    }
  }
  /** Bench 2026-11-14 (0.4.41): our own code threw while it built or handed over a write. That is a BUG, not a lost
   *  Bluetooth write: log it loud with the stack, count it, and tell the caller through `options.onOutcome` with
   *  kind `code` (brxlink.js WriteOutcome), so F416 never sends the same broken burst again. Returns false. */
  _writeFault(why, step, e, options) {
    const message = String(e && e.message || e);
    const stack = String(e && e.stack || '').split('\n').filter(l => /^\s+at /.test(l)).slice(0, 8).join('\n');
    this.codeFaults = (this.codeFaults || 0) + 1;
    try { this.log(`BUG in ${step} during write ${why}: ${message}${stack ? '\n' + stack : ''}`, 'le'); } catch (_) { /* a throwing log must not hide the fault */ }
    if (options && typeof options.onOutcome === 'function') {
      try { options.onOutcome({ ok: false, kind: 'code', error: message, faults: [{ hook: step, why, message, stack }] }); }
      catch (e2) { try { this.log(`BUG in onOutcome during write ${why}: ${e2 && e2.message || e2}`, 'le'); } catch (_) { /* nothing left to tell */ } }
    }
    return false;
  }
  /** Tony 2026-11-08: the phone owns the weapon swap, so every `$BMAP` row for the trigger or ALT that leaves the phone says
   *  what the phone holds. ALT (`$BMAP,1,…`) is unbound with 98 (silent; 99 chirps on each press), except Easy Reload's 97.
   *  A row that binds the trigger to a slot (`$BMAP,0,<n>`, n of 11 or less: the trigger fires slot n, bench 2026-11-08 bm1-3)
   *  binds the slot the phone holds (`_boundSlot`), so the cure, the operator resync, the spawn and the relink can never put
   *  the trigger back on slot 0 under the player (the SR18 cure bug). A hold (98) and anything else pass as written. An Easy
   *  Reload burst with `$SPAWN` ends with `$BMAP,1,97`. PURE. */
  _bindRows(frames) {
    // Bench 2026-11-14 (brx2, emulator): one button holds RELOAD (fn 97), and the last row written wins. A bundle that wrote
    // `$BMAP,1,97` before `$BMAP,2,97` left ALT dead for the whole first life, so every spawn and revive burst ends with it.
    if (this._altReloads() && frames.some(f => typeof f === 'string' && f.startsWith('$SPAWN,'))) frames = [...frames.filter(f => f !== ALT_RELOAD), ALT_RELOAD];
    if (!frames.some(f => typeof f === 'string' && f.startsWith('$BMAP,'))) return frames;
    return frames.map(f => {
      const m = typeof f === 'string' ? /^\$BMAP,([01]),(\d+),/.exec(f) : null;
      if (!m) return f;
      if (m[1] === '1') return m[2] === '97' || m[2] === '98' ? f : ALT_UNBOUND;
      if (+m[2] > 11) return f;
      const want = this._boundSlot();
      return want === +m[2] ? f : `$BMAP,0,${want},,,,,*`;
    });
  }
  /** Record the last trigger binding a write carried (`$BMAP,0,<fn>`), and forget it if the write fails: `_bindTick` then
   *  writes the binding again. Codex 2026-11-08: a lost bind, a stale hold from the play queue or a cancelled reload's
   *  hold all heal there. */
  _noteBindSent(frames, result) {
    // Codex r2: a pickup equip (one `$WEAP` for a pickup slot) puts that slot on the trigger by itself; `_bindTick` trusts it
    // only once the write really went
    const weaps = frames.filter(f => typeof f === 'string' && f.startsWith('$WEAP,'));
    if (weaps.length === 1 && +weaps[0].split(',')[1] >= 2) {
      const es = +weaps[0].split(',')[1], gone = () => { if (this._equipSent === es) this._equipSent = null; };
      this._equipSent = es;
      if (result === false || result === null) gone();
      else if (result && typeof result.then === 'function') result.then(ok => { if (ok === false || ok === null) gone(); }, gone);
    }
    // emulator 2026-11-09 (brx5): a `$WEAP` moves the gun's CURRENT weapon; a `$CLEAR` head resets the selection, so it is safe
    if (frames.includes('$CLEAR,*')) { this._weapOut = null; this._gunSel = null; }
    else if (weaps.length) {
      const ws = +weaps[weaps.length - 1].split(',')[1], prevOut = this._weapOut, undo = () => { if (this._weapOut === ws) this._weapOut = prevOut; };
      this._weapOut = ws;
      if (result === false || result === null) undo();
      else if (result && typeof result.then === 'function') result.then(ok => { if (ok === false || ok === null) undo(); }, undo);
    }
    const bm = frames.filter(f => typeof f === 'string' && /^\$BMAP,0,\d+,/.test(f)).pop();
    if (!bm) return;
    const fn = +bm.split(',')[2], lost = () => { if (this._bmapSent === fn) this._bmapSent = null; };
    this._bmapSent = fn;
    if (result === false || result === null) lost();
    else if (result && typeof result.then === 'function') result.then(ok => { if (ok === false || ok === null) lost(); }, lost);
  }
  /** tick(): the trigger binding the gun holds must be the one the phone wants (`_boundSlot`). A heavy on the trigger was put
   *  there by its own `$WEAP` (bench 2026-09-24), so it needs no `$BMAP` unless the trigger was left held (98). Only while
   *  live, alive and linked, outside a reconcile, a resync and a queued life burst (each binds the trigger itself). */
  _bindTick(now) {
    if (!this.bleUp || this.phase !== 'live' || !this.alive || !this.spawned || this.tutorial || this.rc.active || this.resync) return;
    if (this._lifeBurst && this._lifeBurst.life === this._lifeSeq) return;
    const want = this._boundSlot(), sent = this._bmapSent;
    if (sent === want || (want !== 98 && want >= 2 && sent != null && sent !== 98 && this._equipSent === want)) return;
    if (now - (this._bindTickAt || 0) < BIND_RETRY_MS) return;
    this._bindTickAt = now;
    const why = `trigger binding repair (${sent == null ? 'unknown' : sent} -> ${want})`;
    if (want === 98) this._write([TRIGGER_HOLD], why); else this._bindWrite(want, why, sent);
  }
  /** What the trigger should be bound to now: held (98) while a weapon delay or a swap holds it, else the slot in hand. PURE. */
  _boundSlot() {
    const r = this.am.reloading;
    if (this._triggerPending || this.am.bindDue || (r && r.soft)) return 98;   // brx1 2026-11-08: no round lands in a phone reload
    const s = this.activeSlot;
    return Number.isInteger(s) && s >= 0 && s <= 11 ? s : 0;
  }
  /** Bind the trigger to `slot` (ammo.js `switchTick` after a swap, a re-bind after a round from an unbound slot). A weapon
   *  delay still holding the trigger keeps it: its `trigger_live` write binds the slot in hand when it ends. */
  _bindTrigger(slot, why) {
    if (this._triggerPending) { this.log(`${why}: the weapon delay holds the trigger; it binds slot ${this.activeSlot} when it ends`, 'li'); return; }
    if (!this.bleUp) return;   // the relink's reconcile binds the slot in hand
    this._bindWrite(slot, `${why}: bind the trigger`, this._bmapSent);
  }
  /** A re-bind after a round from another slot than the one in hand (ammo.js `onAmmo`). `fired` is that slot when the plain
   *  re-bind already failed once, else null. Bench 2026-11-29 (step 25): a gun that took a bind during its own reload fires
   *  the reloading slot whatever `$BMAP,0` says; a repeat bind, a 98 toggle or a toggle through the fired slot does not
   *  cure it. The bound slot's own `$WEAP` does, with no shot (the frozen emulator, AR and Energy Rifle: the next pull fired
   *  slot 1). So between two loadout slots this re-bind holds the trigger and re-equips the slot in hand (`_bindWrite`:
   *  `$WEAP`, `$AMMO` with the phone's counts, `$BMAP`). */
  _rebind(why, fired) {
    const s = this.activeSlot;
    if ((fired === 0 || fired === 1) && (s === 0 || s === 1) && fired !== s && this.bleUp && !this._triggerPending) {
      this._weapOut = fired; this._gunSel = s;   // the gun's weapon is the slot that fired; its selection is the bind it took
      this._write([TRIGGER_HOLD], `re-bind: ${why}: hold the trigger`);
    }
    this._bindTrigger(s, `re-bind: ${why}`);
  }
  /** Emulator 2026-11-09 (brx5; to be confirmed at bench SR22): a `$WEAP` for another slot (a heavy's equip) moves the gun's current weapon. A
   *  trigger bound to the slot the gun last fired while bound (`_gunSel`) then fires that current weapon, whatever `$BMAP,0`
   *  says, and a `$BMAP` re-send does not undo it; a binding to any other slot makes the gun re-select at the next pull. So
   *  while such a `$WEAP` is out (`_weapOut`, cleared when the bound slot fires), a bind to `_gunSel` (or to an unknown one)
   *  re-equips its slot: its head `$WEAP`, then `$AMMO` with the phone's counts, then the `$BMAP`, in one write. Only while
   *  the trigger is held (98): no round can leave between reading the counts and the gun taking them. */
  _bindWrite(slot, why, sent) {
    const out = this._weapOut, bind = `$BMAP,0,${slot},,,,,*`;
    if (!this._reequipWanted(slot)) { this._write([bind], why); return; }
    const weap = this._reequipRow(slot, sent);
    if (!weap) {
      this.log(`${why}: the gun's weapon is slot ${out}, not ${slot}, but ${sent === 98 ? `the head has no $WEAP for slot ${slot}` : 'the trigger is not held'}: $BMAP only`, 'le');
      this._write([bind], why); return;
    }
    const lock = this._ventHolds();
    if (lock) { if (!this._ventBind) this.log(`${why}: the re-equip of slot ${slot} waits, the gun is heat-locked (heat ${lock.v}); a $WEAP now would vent it for free`, 'li'); this._ventBind = true; return; }
    const [mag, res] = this.pu._counts(slot), resetMag = +weap.split(',')[17];
    this.am.acctWrote(slot, mag, res, true, Number.isFinite(resetMag) ? resetMag : null);   // the `$WEAP` reset and the `$AMMO` echo are bookkeeping
    this.am.setPrev(slot, mag, res);
    this.log(`${why}: the gun's weapon is slot ${out} (a $WEAP since the bound slot last fired): re-equip slot ${slot} at ${mag}/${res}`, 'li');
    this._write([weap, `$AMMO,${slot},${mag},${res},1,*`, bind], `${why} (re-equip)`);
  }
  /** Does a bind to `slot` need its re-equip (`_bindWrite`): a `$WEAP` for another slot is out, and `slot` is the slot the gun
   *  last fired while bound, or that slot is unknown. PURE. */
  _reequipWanted(slot) { const out = this._weapOut, sel = this._gunSel; return out != null && out !== slot && (sel == null || sel === slot); }
  /** The `$WEAP` row a bind to `slot` re-equips with (`_bindWrite`), or null when it writes `$BMAP` only: only while the trigger
   *  is held (`sent` 98) and the head has the slot's row. The swap timer asks it too (`_gunSwapReadyAt`). PURE. */
  _reequipRow(slot, sent) { return this._reequipWanted(slot) && sent === 98 ? this.pu._weapFor(slot, this.pu._counts(slot)[0]) || null : null; }
  /** Tony 2026-11-14 (the free vent): a `$WEAP` clears the gun's one heat value (bench 2026-11-14), so a mid-life `$WEAP` on a
   *  locked Energy Rifle vents it for nothing. A bind re-equip (`_bindWrite`) waits it out; a pickup equip does not (Tony:
   *  the pickup comes first, `_weapWrite`). The lock while the newest reading is at or past the lockout on a weapon
   *  whose lock does not cool (`am.heatCools`), else null. The F226 write clears a Charge Rifle lock, which cools: not held. PURE. */
  _ventHolds() {
    const am = this.am;
    if (this.phase !== 'live' || !am) return null;
    const h = am.heatNow();
    // Polish r1 (brx4; bench SR8): the Energy Rifle's lock latches below HEAT_LOCKOUT (65 after one vent still blocks fire), so
    // a `$WEAP` at 66 would still vent it for free. The hold ends with the latch: a reading of 0, or a round fired.
    if (am.ventLocked()) return h || { slot: am.ventLock ?? 0, v: HEAT_LOCKOUT, at: this.now() };
    return h && h.v >= HEAT_LOCKOUT && !am.heatCools(h.slot) ? h : null;
  }
  /** A pickup equip's write (powerup-player.js `_equip`). Tony 2026-11-14: the pickup goes on the trigger at once, even on a
   *  heat-locked gun; its `$WEAP` clears the lock (a free vent), which Tony accepts. Logged so a replay can see it. */
  _weapWrite(frames, why) {
    const lock = this._ventHolds();
    if (lock) this.log(`${why}: the heat lock (heat ${lock.v}) was cleared by the pickup equip`, 'li');
    return this._quietWrite(frames, why);
  }
  /** After each heat reading and each tick: once the lock is gone, a bind re-equip that waited (`_bindWrite`) goes out at once. */
  _ventFlush() {
    if (!this._ventBind || this._ventHolds()) return;
    this._ventBind = false;
    this._bindTickAt = 0; this._bindTick(this.now());
  }
  /** Tony 2026-11-08 (bench lv1-8): the gun's lever refilled the last-fired slot, which the trigger is not bound to. Write
   *  back the counts it held at the lever (ammo.js `leverUndoGain`); the echo is bookkeeping (`acctWrote`). */
  _undoGunReload(slot, mag, res) {
    if (this.phase !== 'live' || !this.alive || !this.bleUp || this.stunned || this.rc.disarmed) return;
    const life = this._lifeSeq, had = [this.am.prevAmmo[slot], this.am.prevReserve[slot]];   // the gun's refilled counts
    const a0 = this.am.acct[slot], until0 = a0 ? a0.echoUntil : 0;
    this.am.acctWrote(slot, mag, res);
    const gen = this.am.acct[slot] && this.am.acct[slot].echoGen;
    this.am.setPrev(slot, mag, res);
    if (this.activeSlot === slot) this.am.publish(slot, mag, res);
    this.log(`the gun's lever refilled slot ${slot}, which the trigger is not bound to: put back ${mag}/${res}`, 'li');
    // Codex 2026-11-08: a write that failed before it left changed nothing on the gun. Send it once more; if that fails too, the
    // books go back to what the gun holds (its refill stands).
    const send = tries => {
      let sent = false;
      const failed = () => {
        if (sent || this._lifeSeq !== life) return;
        // Codex r2: only while nothing has moved since: the books still at the undo, the same write owning the account, and
        // no stun or reconcile disarm queued behind it. A gun report since is the truth, so the books keep it.
        const a = this.am.acct[slot], still = this.am.prevAmmo[slot] === mag && this.am.prevReserve[slot] === res && (!a || a.echoGen === gen);
        if (!still) return;
        if (tries > 0 && this.bleUp && !this.stunned && !this.rc.active && !this.rc.disarmed) { this.log(`undo of slot ${slot} failed before it left: once more`, 'li'); send(tries - 1); return; }
        if (had[0] == null || had[1] == null || !this.am.acctUnwrite(slot, had[0], had[1], mag, gen, until0)) return;
        this.am.setPrev(slot, had[0], had[1]);
        if (this.activeSlot === slot) this.am.publish(slot, had[0], had[1]);
        this.log(`undo of slot ${slot} failed: the gun keeps its refill, and so do the books`, 'le');
      };
      const w = this._write([`$AMMO,${slot},${mag},${res},1,*`], `undo the gun's reload of slot ${slot}`, { onFrameSent: () => { sent = true; } });
      Promise.resolve(w).then(ok => { if (ok === false || ok === null) failed(); }, failed);
    };
    send(1);
  }

  /** Tony 2026-11-08: the gun makes no sound for a swap the phone owns, so the phone plays one: the target weapon's own
   *  `$WEAP` ReloadPart3 (t33, split index 34), its short rack (AR D02, USP-S D06). Nothing when the row has none. */
  _swapSound(slot) {
    const row = ((this.frames && this.frames.head) || []).find(f => typeof f === 'string' && f.startsWith(`$WEAP,${slot},`));
    const id = row ? (row.split(',')[34] || '').trim() : '';
    if (/^[A-Z][A-Z0-9]{1,4}$/.test(id)) this._write([`$PLAY,,4,6,${id},,,,*`], `swap sound (${id})`);
  }
  /** Record the sounds the gun's `$SIR` rows and `$PSET` hold, and the stops the phone writes. A write with a `$PLAY`
   *  (`deferPlay`) came through the play queue: its stops and clips enter the model as the link sends them (`track`). */
  _audioWrite(frames, why, deferPlay = false) {
    const now = this.now();
    this._audioSync(now);
    let stops = 0;
    for (const f of frames) {
      if (typeof f !== 'string') continue;
      if (f.startsWith('$CLEAR')) this._sirSound = {};
      else if (f.startsWith('$SIR,')) { const t = f.split(','); this._sirSound[`${t[1]}:${t[2]}`] = (t[3] || '').trim(); }
      else if (f.startsWith('$PSET,')) this._psetSounds = f.split(',');
      else if (f === PLAYX && !this._mustWrite && !deferPlay) stops++;
    }
    if (this._mustWrite) return frames;   // `_sayMust` keeps the model itself
    this._gun.stop(stops, now);
    return [...frames];
  }
  /** A cue frame's real length: the bundle's `cue_ms` for the kind that ships this frame, else CLIP_MS. */
  _clipLen(frame) {
    const f = this.frames, cm = f && f.cue_ms;
    if (cm && f.cues) for (const k of Object.keys(cm)) if (f.cues[k] === frame) return cm[k];
    return clipMs(frame);
  }
  /** A must-hear line (my kill confirm, a lead change): one `$PLAYX,0,*` per clip the model says the gun still holds
   *  in the same write, then the line. No stop when nothing is outstanding. */
  _sayMust(frame, why) {
    const now = this.now(); this._audioSync(now);
    let k = Math.min(this._gun.outstanding(now), MUST_HEAR_MAX_STOPS);   // the cap limits fragments and keeps a flush bounded
    // X4 (Tony 2026-09-25, "your death wins"): no stop while I am dead. The queue waits for a silent gun then, so this
    // only guards a line that would still find the scream on the gun.
    if (k && this._ann.dead()) { this.log(`${why}: no $PLAYX while dead (the scream is never cut)`, 'li'); k = 0; }
    const item = this._ann.current;
    this._write([...Array(k).fill(PLAYX), frame], k ? `${why} (after ${k} × $PLAYX: the gun held ${k} clip${k > 1 ? 's' : ''})` : why,
      undefined, false, () => this._gun.tagLast(frame, item), true);
  }
  _audioSync(now = this.now()) { this._gun._prune(now); }
  /** F348: a spawn fill went out and no `$HP` has shown the shield since (`_hpFillCheck`). PURE. */
  _shieldFillPending() {
    return !!this._shieldFillAt;
  }
  /** A hit the gun registered (`$HIR`): the gun plays the `$SIR` row's sound for it, into the same FIFO. */
  _audioHit(proto, subtype, now) {
    const id = this._sirSound[`${proto}:${subtype}`];
    const ms = id ? CLIP_MS[id] : undefined;
    if (!(ms > 0)) {
      const key = `${proto}:${subtype}:${id || ''}`;
      if (!(this._hitSoundWarned || (this._hitSoundWarned = new Set())).has(key)) { this._hitSoundWarned.add(key); this.log(`audio: a hit on $SIR ${proto},${subtype} has ${id ? `sound ${id}, of unknown length` : 'no row sound'}: counted as 0 ms`, 'li'); }
      return;
    }
    this._gun.add(ms, `hit sound ${id}`, now, id);   // each hit is a separate FIFO clip
  }
  /** pl3 (2026-09-17): a write the gun must not miss AND that is harmless to repeat -- the stun restore and the
   *  operator resync (both re-send the live counts, `$TID` and `$BMAP`; nothing heals or re-heads). Spawn and
   *  revive are NOT repeatable: see `_writeLife`. BrxLink's `write()` resolves false when a chunk was lost and
   *  its own re-sends did not land. `still()` is asked before the one retry, and a shot or a hit since the first
   *  attempt also refuses it (pl4: the counts are then out of date, a repeat would refill). A second failure is
   *  logged loudly and left to the operator's RESYNC GUN, as `_armLife` leaves its own to the next trigger.
   *  @param {string | null} [twice] the line for a second failure, in place of the RESYNC GUN one */
  _writeMust(frames, why, still, actExempt = false, twice = null) {
    const act = this._actSeq;   // pl4: a shot or a hit after this point makes a repeat unsafe (it re-sends counts the gun has moved past)
    const r = this._write(frames, why);
    Promise.resolve(r).then(ok => {
      if (ok !== false) return;
      // `actExempt`: 2026-09-19, `$BMAP,0,0` (weapon systems live) is safe to repeat whatever shots or
      // hits landed in between -- it maps a button, it never re-sends a count the gun has moved past.
      if (!still() || (this._actSeq !== act && !actExempt)) { this.log(`write ${why} failed -- the game moved on, not retried`, 'li'); return; }
      this.log(`write ${why} failed -- retrying once`, 'le');
      return Promise.resolve(this._write(frames, `${why} (retry)`)).then(again => {
        if (again === false) this.log(twice || `*** write ${why} failed twice -- the gun may be out of step (RESYNC GUN) ***`, 'le');
      });
    }).catch(e => this.log(`write ${why} retry failed: ${e && e.message || e}`, 'le'));
    return r;
  }
  /** F416: a failed spawn or revive write gets a pool probe, then a weapon query if health is positive.
   *  Only a matching slot and magazine prove the burst landed. Re-send the burst before any play, else repair
   *  only team, ammo and trigger controls. The check remains open until a query verifies the result.
   *  @param {(() => void) | null} [onStop] F687 review: runs once, as the link sends the burst's first `$PLAYX` */
  _writeLife(frames, why, life, check = null, frames0 = null, atSend = null, sirTake = false, onStop = null) {
    const at = this.now();
    // F493: the burst can wait in the play queue behind the native death scream (`waitsForGun`). The weapon delay and
    // the protection release must run from when it REACHES the gun, so `_lifeBurstSent` moves them on by the wait.
    // `sent`: the hold is over; `reached`: the burst really went out (r1 L1: it can do so after the cap let go).
    // `sirTake`: the burst carries a `sir_pool` take (a late start's table), claimed when it reaches the gun (`_lifeBurstSent`).
    const burst = this._lifeBurst = { life, at, sent: false, reached: false, sirTake };
    // `lifeBurst` (F493 r1): the play queue never stale-drops this job, and a must-hear line never drops it.
    // Bench 2026-11-14: the typed outcome (brxlink.js WriteOutcome). A `code` failure is our own bug, not a lost write.
    /** @type {{ kind: string, error: string | null } | null} */
    let codeFault = null;
    const onOutcome = (/** @type {any} */ o) => { if (o && o.kind === 'code' && !codeFault) codeFault = { kind: 'code', error: o.error || null }; };
    // F687 review: `onStop` runs once, as the link sends the burst's first `$PLAYX` (or when the write settles sent, for a
    // writer that reports no frames), while the life is still this one. A burst that never goes runs nothing.
    let stopTold = false;
    const stopSent = () => { if (!onStop || stopTold) return; stopTold = true; if (this._lifeSeq === life) onStop(); };
    const r = this._quietWrite(frames, why, { lifeBurst: true, onOutcome, ...(atSend ? { atSend } : {}),
      ...(onStop ? { onFrameSent: (/** @type {any} */ f) => { if (f === PLAYX) stopSent(); } } : {}) }, () => this._lifeBurstSent(burst, 'sent'));   // F416 part 2: no station scan while this write is on the radio
    Promise.resolve(r).then(ok => {
      if (ok !== false && ok !== null) stopSent();
      if (ok === false && codeFault) { this._lifeBurstSent(burst, 'write failed'); this._writeBugged(life, frames, why, codeFault.error, burst); return; }
      if (!burst.reached) {
        this._lifeBurstSent(burst, ok === false ? 'write failed' : 'never sent');   // F493: a cancelled or failed burst releases the timers too
        // F493 r1 H1/H2: a burst cancelled before it reached the gun (a link drop) never wrote `$SPAWN`. While the life is
        // still this one and live it is a LOST write, so F416 checks the gun and re-sends, and its 0 pool is no death.
        if (ok !== false && this._lifeSeq === life && this.alive && this.phase === 'live' && !this.ended) {
          this.log(`F493: ${why} never reached the gun -- a lost write (F416)`, 'le');
          ok = false;
        }
      }
      if (ok !== false) {
        if (check) {   // a completed write still needs a weapon read-back
          if (this._spawnCheck === check) { check.heardAt = 0; check.queryAt = 0; check.resentAt = 0; check.asks = 0; this.delay(SPAWN_CHECK_MS, () => this._spawnAsk(check)); }
          this.log(`F416: ${why} write completed; checking weapon state`, 'lk');
          this._spawnLanded(check);   // the burst re-applied spawn protection: end it as the first repair did (F11)
          this._changed();
        }
        return;
      }
      if (this._lifeSeq !== life || !this.alive || this.phase !== 'live' || this.ended) {
        this.log(`*** write ${why} failed -- the life moved on, nothing to check ***`, 'le'); return;
      }
      this._writeLost = life;
      // F416: ask the gun before a repeat. A pool answer alone cannot prove the weapon state.
      this.log(`*** write ${why} failed -- asking the gun before any re-send (F416) ***`, 'le');
      // Cross-lane r1 C1: `frames0`, when given, is the burst as it would be ARMED (a stunned self-hit revive wrote it zeroed);
      // a re-send is built from it, and zeroed again only if the stun still holds then (`_spawnRetry`).
      // F493 r2: the check's clocks run from when the burst went out (or from now, if it never did), not from its queue time.
      const wAt = burst.reachedAt != null ? burst.reachedAt : this.now();
      const c = check && this._spawnCheck === check ? check : { life, frames, why, resends: 0, firstAt: wAt, shotsAt: this.shots, ...(frames0 ? { frames0 } : {}) };
      // Review 2026-09-26: `resentAt` clears. A lost re-send is off the radio, so its in-flight guard must not swallow
      // the probe's `$HP,0` answer (`_spawnIntercept`). `resends` still counts it, so the SPAWN_RESENDS bound holds.
      Object.assign(c, { writeAt: wAt, asks: 0, lost: false, heardAt: 0, queryAt: 0, resentAt: 0 });
      if (!this.bleUp && !c.downAt) c.downAt = this.now();   // F493 r4: opened with the link down (a drop cancelled the burst)
      this._spawnCheck = c;
      this.delay(SPAWN_CHECK_MS, () => this._spawnAsk(c));
      // The repair runs NOW, as it always did, whatever the check finds: ending spawn protection must never wait on
      // an answer that may not come (F11: an unhittable player). On a gun that never spawned it is a harmless config write.
      this._protectAgain(frames, why);
      this._spawnLanded(c);
    }).catch(e => this.log(`write ${why} failed: ${e && e.message || e}`, 'le'));
    return r;
  }
  /** Bench 2026-11-14 (0.4.41: every revive failed, and F416 re-sent the same broken burst into a death loop). The spawn
   *  or revive burst failed on a CODE error (`_writeFault`, or the link's `code` outcome). Sending it again sends the same
   *  bug, so there is no F416 check and no re-send. The player stays up on the phone's last good state: `_spawnIntercept`
   *  books no death from the gun's 0 pool until a real hit. MC shows the player's row as `write_lost` (the Live board
   *  cue), so the host can RESYNC GUN or FORCE RESPAWN. */
  _writeBugged(life, frames, why, error, burst) {
    if (this._lifeSeq !== life || !this.alive || this.phase !== 'live' || this.ended) {
      this.log(`*** BUG: write ${why} failed on a code error -- the life moved on, nothing to hold ***`, 'le'); return;
    }
    this._writeLost = life;
    // Polish r2 (Codex): a burst a code error cut before its last job never stamps `reachedAt`, but its `$SPAWN` may have gone,
    // and the gun's health can already have come back. Then the hold counts from when the burst was written.
    this._writeBug = { life, at: burst && burst.reachedAt != null ? burst.reachedAt : burst ? burst.at : this.now() };
    if (this._spawnCheck && this._spawnCheck.life === life) this._spawnCheck = null;   // review: an earlier loss's check must not re-send it
    this.log(`*** BUG: write ${why} failed on a code error (${error || 'unknown'}). No re-send: it would hit the same bug. `
      + 'The player stays up; no death is booked without a hit. HOST: RESYNC GUN or FORCE RESPAWN ***', 'le');
    this._protectAgain(frames, why);   // wrap-up 2026-11-24: the burst may have stopped after `$SPAWN`, before its -100 row
    this._spawnLanded({ life, frames, why });   // the repair still ends spawn protection and restores the hit table (F11)
    this._changed();
  }
  /** F416 part 2: a write the player cannot play without (a spawn or revive burst, a pickup equip) opens the radio-quiet
   *  window, so the station scan (scanwatch.js) is shut while it is on the radio and for RADIO_QUIET_AFTER_MS after it
   *  settles. Bench part 1 (brx2): both lost writes that day (the go-live spawn, a Rockets grant) followed a scan flood. */
  /** @param {any} frames @param {string} why @param {any} [options] @param {any} [onSent] */
  _quietWrite(frames, why, options = undefined, onSent = null) {
    // Review r2: COUNTED, not one timer. Two overlapping writes (a revive beside a grant) must hold the radio until the
    // LAST settles; one shared timer let the first settle reopen the scan while the second was still on the radio.
    this._quietFrom = this.now(); this._quietOpen = (this._quietOpen || 0) + 1;
    const done = () => { this._quietOpen = Math.max(0, this._quietOpen - 1); this._quietUntil = this.now() + RADIO_QUIET_AFTER_MS; };
    const r = this._write(frames, why, options, false, onSent);
    Promise.resolve(r).then(done, done);
    return r;
  }
  /** F493: the spawn/revive burst reached the gun (`how` 'sent'), or never will (it settled unsent, or the hold cap ran
   *  out). The weapon delay and the protection release were stamped when the burst was QUEUED; move each one stamped by
   *  then on by the time the burst waited, so `$BMAP,0,0` and the protection end always follow the burst on the gun. */
  _lifeBurstSent(b, how, capped = false) {
    // F493 trace port: the respawn flash a queued burst carries goes +1.0 s from its send, as on a normal spawn; a burst
    // that settles unsent lets it go from then, as before. The hold cap alone keeps it: the burst may still go out.
    // Review r1: only for the life and the light generation it was queued in. A teardown (link drop, match end) bumps
    // the generation BEFORE the cancelled burst settles, so a cancelled burst never flashes a dead or ended gun.
    if (b.flash && (how === 'sent' || !capped)) {
      const f = b.flash; b.flash = null;
      if (f.life === b.life && b.life === this._lifeSeq && f.lg === (this._lightGen || 0)) this._headsetDelayed(f.seq, f.why || 'respawn', 1000, f.lg);
    }
    // Review round 2: the gun take (`_gunTake`) the same way, `after_spawn_s` from the send, under the same guard.
    if (b.take && (how === 'sent' || !capped)) {
      const t = b.take; b.take = null;
      if (t.life === b.life && b.life === this._lifeSeq && t.lg === (this._lightGen || 0)) t.run();
    }
    if (how === 'sent') {
      if (b.reached) return;
      b.reached = true; b.reachedAt = this.now();
      // Late-start quirk (a): the take is claimed HERE, as it reaches the gun, after `_write` marked its `$SIR` rows as
      // no take. Claimed at queue time, a burst the play queue held back undid the claim on its send, and the first
      // revive then re-armed the table it had just written (12 redundant rows).
      if (b.sirTake) this._sirLive = true;
      if (this._lifeBurst === b) this._lifeBurst = null;
      this._takeoverLatch();   // ARCH-2: a REDEPLOYED card already over stays over: the send moves its cap
      // F493 r2: a spawn read-back the queue held back runs SPAWN_PROBE_MS from here, the send (`_spawnProbeTick`).
      // `_spawnAt` itself stays at the queue time: the B5 settle window and the readout keep their recorded behaviour.
      this._burstReached = { life: b.life, at: b.reachedAt };
      if (b.sent) { this._lifeBurstLate(b); return; }   // r1 L1: the cap let go first
    }
    if (b.sent) return;
    b.sent = true;
    // r2: the cap ends the hold but keeps the record, so the spawn read-back still waits for a burst that is still queued
    if (this._lifeBurst === b && !capped) this._lifeBurst = null;
    if (b.life !== this._lifeSeq || !this.alive) return;   // a death since: `_death` cleared both timers
    const waited = this.now() - b.at;
    if (waited <= 0) return;
    const tp = this._triggerPending, ap = this._armPending;
    if (how !== 'sent') {   // r1 L1: what the timers were, so a burst that still goes out later can run them again from its send
      b.trigMs = tp && tp.at <= b.at ? tp.due - tp.at : null;
      b.arm = ap && ap.at <= b.at ? { ...ap } : null;
    }
    if (tp && tp.at <= b.at) { tp.at += waited; tp.due += waited; }
    if (ap && ap.at <= b.at) ap.at += waited;
    if (tp || ap) this.log(`F493: the life burst ${how} after ${waited} ms in the play queue: weapon delay and protection run from now`, 'li');
  }
  /** F493 r1 L1: the burst went out after the hold had already let go, so its `$BMAP,0,98` (or its protection) landed
   *  after the timers may have run. Run them again from this send; a timer still pending starts again from now. */
  _lifeBurstLate(b) {
    if (b.life !== this._lifeSeq || !this.alive) return;
    const now = this.now();
    if (b.trigMs != null) this._triggerPending = { ...(this._triggerPending || { flip: false }), at: now, due: now + b.trigMs };
    if (b.arm) this._armPending = { ...b.arm, at: now };
    if (b.trigMs != null || b.arm) this.log('F493: the life burst reached the gun after the hold cap: weapon delay and protection run again from now', 'le');
    this._changed();
  }
  /** F493 r2: this life's spawn/revive burst is still in the play queue (its job not yet handed to the link), so the gun
   *  still holds the last life, and a spawn read-back would read its 0 pool as a second death. Bounded by the job. PURE. */
  _lifeBurstQueued() {
    const b = this._lifeBurst;
    return !!(b && !b.reached && b.life === (this._lifeSeq || 0) && this._gun.lifeQueued());
  }
  /** F497: the ms until this life's queued burst is planned to reach the gun, else 0. PURE. */
  _lifeBurstSendIn(now = this.now()) {
    if (!this._lifeBurstWaiting(now)) return 0;
    const at = this._gun.sendAt(this._gun.lifeJob(), now);   // F498: the queue plans it with the drain's own rules
    return at == null ? 0 : Math.max(0, at - now);
  }
  /** F496/F497: `state().weaponArming`, ms until a timed life's trigger goes live, or null. While the burst waits in the
   *  play queue the whole delay is still to come, and so is the rest of the planned wait, so the number counts both and
   *  counts down smoothly across the send. The HUD reads it for the ACTIVATING line only (ARCH-2: REDEPLOYED's END is
   *  `_redeployUntil`, from live facts); the bench stage mirrors the number (`weapon_arming_s`). PURE. */
  _weaponArmingMs(now = this.now()) {
    if (!this.alive) return null;
    const tp = this._triggerPending, waiting = this._lifeBurstWaiting(now), sendIn = waiting ? this._lifeBurstSendIn(now) : 0;
    // emulator 2026-11-09: the gun itself fires nothing until its spawn wait ends, so neither does the HUD say it can
    const gun = waiting ? this._gunReadyAt(now + sendIn + GUN_SPAWN_AIR_MS) - now : this._gunSpawnWaitMs(now);
    const design = !tp ? 0 : waiting ? (tp.due - tp.at) + sendIn : Math.max(0, tp.due - now);
    const ms = Math.max(design, gun);
    return tp || ms > 0 ? ms : null;
  }
  /** Emulator 2026-11-09 (brx2; to be confirmed at bench SR23): after `$SPAWN` the gun ignores the trigger and ALT for
   *  GUN_SPAWN_WAIT_MS, whatever the weapon delay; each `$SPAWN` restarts it, and a full-auto slot's first round comes one
   *  t14 later (gunmodel.js `spawnFireEdge`). When a gun that spawned at `spawnAt` can fire the slot in hand. The one place
   *  this rule lives: if the bench refutes it, return `spawnAt` here. Display only; no write. PURE. */
  _gunReadyAt(spawnAt) {
    if (!GUN_SPAWN_WAIT) return spawnAt;
    const row = ((this.frames && this.frames.head) || []).find(f => typeof f === 'string' && f.startsWith(`$WEAP,${this.activeSlot},`));
    return spawnFireEdge(this._gunWaitEnd(spawnAt), row ? weapTiming(row) : null);
  }
  /** Tony 2026-11-09 (option 1: keep the gun's rule, no extra swap write): when the gun can fire the target of the ALT swap `sw`,
   *  for the SWITCHING display (ammo.js `swapWindowMs`). gunmodel.js `readyAt` (emulator 2026-11-08, brx2), the later of:
   *  - the bind: the gun reading the swap's `$BMAP,0,<to>` (its send plus the air time, `_write`). Before it is written, its
   *    due time plus the air time; while the link still holds it, now plus the air time. The phone holds the trigger until
   *    then: ALT plus the target's tok15 (ammo.js `altLockMs`).
   *  - the rebind delay: the release of the last pull that fired, plus the tok15 of the gun's selected slot: the slot that
   *    fired, or a `$WEAP` sent since (the re-equip's own `$WEAP` selects the target: the shorter edge). None when the target
   *    is the slot the gun last fired while bound (`_gunSel`), or the target has fired since the ALT. A live pull still held
   *    has not ended: it counts from now, so the window grows until the release (the `$BMAP,0,98` hold stops the burst, not
   *    the pull: gunmodel.js `_release`). The phone hears the release after the gun, so this edge needs no air time.
   *  The spawn wait is not here: the arming line shows it (`_weaponArmingMs`), so a swap at the spawn does not read 1.5 s long.
   *  Display only; no write. PURE. */
  _gunSwapReadyAt(sw, now = this.now()) {
    const to = sw.to, due = this.am.bindDue, b = this._gunBindAt;
    let at = due && due.slot === to ? due.at + GUN_SPAWN_AIR_MS
      : b && b.slot === to && b.at >= sw.at ? (b.pending ? Math.max(b.at, now + GUN_SPAWN_AIR_MS) : b.at) : sw.at + (sw.ms || 0) + GUN_SPAWN_AIR_MS;
    const s = this.am.lastShot;
    if (s && s.life === this._lifeSeq && this._gunSel !== to && !(s.slot === to && s.at >= sw.at)) {   // a round from the target proves it
      const r = this._gunLiveEnd, down = this.held[BTN_TRIGGER];
      // the pull that fired the last round: still held, released (the `$BUT,0,0` after it), or its round (a lost release)
      const end = down != null && down <= s.at ? Math.min(now, s.at + SWAP_HELD_MAX_MS) : r && r.life === this._lifeSeq && r.shotAt >= s.at ? r.at : s.at;
      const sel = this._reequipRow(to, this._bmapSent) ? to : this._weapOut != null ? this._weapOut : s.slot;
      at = Math.max(at, end + this.am.altLockMs(sel));
    }
    return at;
  }
  /** Did SWAP_HELD_MAX_MS end a live pull the phone still reads as held (`_gunSwapReadyAt`): most likely a lost release.
   *  ammo.js `switchTick` logs it when the swap closes, so the bench and field logs count it (brx1 2026-11-09). PURE. */
  _swapHeldCapped(now = this.now()) {
    const s = this.am.lastShot, down = this.held[BTN_TRIGGER];
    return !!(s && s.life === this._lifeSeq && down != null && down <= s.at && now >= s.at + SWAP_HELD_MAX_MS);
  }
  /** When the gun's spawn wait ends for a `$SPAWN` at `spawnAt`: from then the gun reads the trigger, ALT and the lever. PURE. */
  _gunWaitEnd(spawnAt) { return GUN_SPAWN_WAIT ? spawnAt + GUN_SPAWN_WAIT_MS : spawnAt; }
  /** brx2 2026-11-09 (emulator; SR23): the ms left before the gun reads the lever and ALT again after the last `$SPAWN`
   *  (ammo.js `reloadPulled` refuses a press inside it: the gun reloads nothing). PURE. */
  _gunButtonsWaitMs(now = this.now()) {
    const t = this._gunSpawnAt;
    return t == null ? 0 : Math.max(0, this._gunWaitEnd(t) - now);
  }
  /** The ms left of the gun's spawn wait (`_gunReadyAt`) after the last `$SPAWN` write, else 0. PURE. */
  _gunSpawnWaitMs(now = this.now()) {
    const t = this._gunSpawnAt;
    return t == null ? 0 : Math.max(0, this._gunReadyAt(t) - now);
  }
  /** F493: true while a queued spawn/revive burst holds the weapon delay and the protection release. PURE. */
  _lifeBurstWaiting(now = this.now()) {
    const b = this._lifeBurst;
    return !!(b && !b.sent && b.life === this._lifeSeq && now - b.at < LIFE_BURST_HOLD_MAX_MS);
  }
  /** F416: ask for a live pool before `$QUERY`; a dead gun can hold its print loop on `$QUERY`. The answer lands
   *  through the ordinary `$HP` handler, which calls `_spawnCheckSeen`. A probe the BLE layer cannot deliver either is
   *  asked once more, and then the check is `lost`: the HUD says the gun may not be spawned and names the cure, FORCE
   *  RESPAWN (a revive burst). RESYNC GUN cannot cure it: it re-sends counts and never `$SPAWN` (`_operatorResync`). */
  _spawnAsk(c) {
    if (this._spawnCheck !== c || c.done) return;
    if (c.life !== this._lifeSeq || !this.alive || this.phase !== 'live' || !this._spawnCheckLive(c)) { this._spawnCheck = null; this._changed(); return; }
    if (!this.bleUp) return;   // the relink's reconcile probes on its own, and its answer reaches `_spawnCheckSeen`
    if (this._magQuery) { this.delay(QUERY_REPLY_MS, () => this._spawnAsk(c)); return; }
    c.asks++;
    const asked = this.now(), gen = c.gen || 0;
    const next = () => {   // no delivery, or no answer: ask again, then say so
      if (this._spawnCheck !== c || c.done || c.heardAt > asked || (c.gen || 0) !== gen) return;   // r3: a deferral retires older chains
      if (c.asks < SPAWN_ASKS) { this._spawnAsk(c); return; }
      c.lost = true;
      this.log('*** F416: the gun did not answer the spawn check -- it may not be spawned (HOST: FORCE RESPAWN) ***', 'le');
      this._changed();
    };
    Promise.resolve(this._write([PROBE_LIFE], `F416 spawn check ${c.asks}/${SPAWN_ASKS}`)).then(ok => {
      if (this._spawnCheck !== c) return;
      this.delay(ok === false ? SPAWN_ASK_GAP_MS : SPAWN_ANSWER_MS, next);   // a delivered probe gets its answer time first
    });
  }
  /** F416: `$LCD` gives the slot and magazine that a positive pool cannot prove. */
  _spawnQuery(c) {
    if (c.queryAt || c.done || this._spawnCheck !== c || this._spawnCheckOver()) return;   // F416 r3
    if (this._magQuery) { this.delay(QUERY_REPLY_MS, () => this._spawnAsk(c)); return; }
    c.queryAt = this.now();
    const gen = c.gen || 0;
    Promise.resolve(this._askMagazine('F416 spawn weapon check')).then(ok => {
      if (this._spawnCheck !== c || c.done) return;
      this.delay(ok === false ? SPAWN_ASK_GAP_MS : SPAWN_ANSWER_MS, () => {
        if (this._spawnCheck !== c || c.done || !c.queryAt || (c.gen || 0) !== gen) return;
        c.queryAt = 0; c.heardAt = 0;
        if (c.asks < SPAWN_ASKS) this._spawnAsk(c);
        else { c.lost = true; this.log('*** F416: the gun did not answer the weapon check (HOST: FORCE RESPAWN) ***', 'le'); this._changed(); }
      });
    });
  }
  /** F416 r3: the match is over or the player is down, so no check may write. PURE. */
  _spawnCheckOver() { return this.ended || this.phase !== 'live' || !this.alive; }
  /** F416: is the check still inside SPAWN_CHECK_MAX_MS of the first lost write? PURE. */
  _spawnCheckLive(c, now = this.now()) { return !!c && now - c.firstAt < SPAWN_CHECK_MAX_MS + (c.heldMs || 0) + this._spawnCheckDownMs(c, now); }   // F416 r2: plus any reconcile hold; F493 r4: plus the link-down time
  /** F493 r4: the link-down time credited to a spawn check, including a drop still running, capped. PURE. */
  _spawnCheckDownMs(c, now = this.now()) {
    return Math.min(SPAWN_CHECK_LINK_CREDIT_MAX_MS, (c.downMs || 0) + (c.downAt ? Math.max(0, now - c.downAt) : 0));
  }
  /** F416: positive health permits a `$QUERY`; only its matching weapon state closes the check. */
  _spawnCheckSeen(hp, armor, shield, lcd = null) {
    const c = this._spawnCheck;
    if (!c || c.done || c.life !== this._lifeSeq || !(this.now() > c.writeAt)) return;
    if (this._spawnCheckOver()) { this._spawnCheck = null; return; }   // F416 r3: no check acts after the whistle
    c.heardAt = this.now(); c.lost = false;
    if (hp <= 0) return;
    if (!this._spawnCheckLive(c)) { this._spawnCheck = null; this._changed(); return; }   // out of time: a positive pool closes it, as before
    if (this.rc.holdSpawnCheck(c, SPAWN_CHECK_MS)) return;   // F416 r4: the reconcile disarm is not a lost spawn; ask again once its re-arm is out
    if (!lcd || !c.queryAt) { this._spawnQuery(c); return; }
    if (!this._probeShapeOk(lcd) || ![lcd[4], lcd[5]].every(v => v !== '' && Number.isFinite(+v))) return;
    c.queryAt = 0;
    // The gun must agree with the node's own view: the slot on the trigger and that slot's live count. A healthy gun
    // that fired, reloaded or swapped with ALT since the write still matches; the bench P0 (an unspawned gun on the
    // head's last `$WEAP`, slot 2 at 2/1, while the node held slot 0) does not.
    const gs = +lcd[4], gm = +lcd[5];
    const slot = this.activeSlot;
    const live = this.am.liveAmmo()[slot], expected = live ? live[0] : null;
    // Round 2/3: no verdict while the node's own view is in motion AND that motion can explain the gap: a press whose
    // round has not come back (the gun still holds it: magazine in [expected, expected + pressed]), an ALT swap in its
    // window (the gun on its from or to slot), or a stun holding the gun at 0. Anything else, such as the P0's slot 2
    // at 2/1 while the player pulls a dead trigger, is decided now, or it would defer to a silent close.
    const pressed = this.am.pressedRounds(slot);
    const sw = this.am.altSwap();
    const motion = (pressed && gs === slot && expected != null && gm >= expected && gm <= expected + pressed)
      || (sw && (gs === sw.from || gs === sw.to)) || this.stunned;
    if (motion) {
      c.gen = (c.gen || 0) + 1; c.heardAt = 0; c.asks = 0;   // retire the older ask and query timers: one chain only
      // brx1 2026-11-09: the swap's end is the gun's own (`_gunSwapReadyAt`, the edge SWITCHING uses), not ALT + swap_ms
      const wait = sw ? Math.max(SPAWN_CHECK_MS, this._gunSwapReadyAt(sw) + 1 - this.now()) : SPAWN_CHECK_MS, g = c.gen;
      this.delay(wait, () => { if (c.gen === g) this._spawnAsk(c); });   // a later deferral retires this one: one chain only
      return;
    }
    // F416 r4: a held heavy before the first pull (F436) may read its own slot or the switch-back slot; both match.
    // F416 r2: at that slot's live count only, or the bench P0 (slot 2 at 2/1) would close as landed.
    const heavyOk = this.pu.heavyMatches(gs, gm);
    // Bench 2026-10-17: the `$LCD` slot is the last shot's, so after an assumed ALT the gun can read the other loadout slot at
    // that slot's live count. That is the landed state too.
    const other = gs < 2 && slot < 2 && gs !== slot ? this.am.liveAmmo()[gs] : null;
    if (heavyOk || (gs === slot && expected != null && gm === expected) || (other && gm === other[0])) {
      this._spawnCheck = null;
      if (this._writeLost === c.life) this._writeLost = null;
      this.log(`F416: the gun's weapon state matches ${c.why}; landed, no re-send`, 'lk');
      this._changed(); return;
    }
    this._spawnRetry(c, `slot ${lcd[4]}, magazine ${lcd[5]} (expected slot ${slot}, magazine ${expected})`);
  }
  /** Cross-lane r2 C1: the `atSend` of a burst zeroed for a stun (#5, C1). A burst carrying a `$PLAY` can wait in the play
   *  queue past the stun's expiry, while the restore (no `$PLAY`) goes straight out; its zeros would then disarm the gun
   *  for the life. So when it is SENT and the stun is over, each zeroed `$AMMO` row takes the `armed` row for its slot
   *  (the live counts and the held heavy's charges: nothing fires while stunned, so they still hold), and is booked. */
  _stunArmAtSend(armed) {
    const bySlot = {};
    for (const f of armed) if (typeof f === 'string' && f.startsWith('$AMMO,')) bySlot[f.split(',')[1]] = f;
    return frames => {
      if (this.stunned) return frames;
      const swapped = [];
      const out = frames.map(f => {
        if (typeof f !== 'string' || !/^\$AMMO,\d+,0,0,/.test(f)) return f;
        const a = bySlot[f.split(',')[1]];
        if (!a || a === f) return f;
        swapped.push(a); return a;
      });
      if (swapped.length) { this.am.acctWroteRows(swapped); this.log(`stun over before the burst was sent: ${swapped.length} row(s) armed`, 'li'); }
      return out;
    };
  }
  /** F416: repeat the burst only before any observed play; otherwise restore its weapon controls. */
  _spawnRetry(c, evidence) {
    if (this._spawnCheckOver()) { if (this._spawnCheck === c) this._spawnCheck = null; return false; }   // F416 r3: never a burst after the whistle
    if (c.resends >= SPAWN_RESENDS) {
      c.done = true; c.lost = true; c.queryAt = 0;
      this.log(`*** F416: ${c.resends} re-sends and ${evidence}; HOST: FORCE RESPAWN ***`, 'le');
      this._changed(); return false;
    }
    c.resends++; c.resentAt = this.now();
    // Only a round or a hit is play. A pull is NOT: a dead trigger on an unspawned gun is exactly what makes players pull.
    const whole = !(this.lastHitAt > c.firstAt) && this.shots === c.shotsAt;
    this.log(`F416: ${evidence}; re-sending ${whole ? 'whole burst' : 'weapon controls'} (${c.resends}/${SPAWN_RESENDS})`, 'le');
    if (whole) {
      // F416 r2: a held heavy keeps its charges in the burst's own row, and goes back on the trigger behind it.
      const h = this.pu.held;
      // F416 r3: each re-send is built from the original burst, never a mutated one: every pickup slot is zeroed, then
      // only the heavy held NOW gets its charges (a swap since the last re-send must not leave two slots loaded).
      const base = c.frames0 || (c.frames0 = c.frames), pu = new Set(((this.config && this.config.powerups) || []).map(p => +p.slot));
      // Cross-lane r1 C1: a stunned self-hit revive's check holds the ARMED burst. While the stun still holds, every `$AMMO`
      // row goes out at 0/0 and the account keeps the live counts for the expiry restore (as `_revive`); once it has
      // ended, the re-send arms the gun, or the restore's counts would be overwritten with zeros for the rest of the life.
      const stun = !!this.stunned;
      const frames = stun ? zeroAmmoRows(burstWithHeld(base, null, pu)) : burstWithHeld(base, h, pu);
      if (!stun) this.am.acctWroteRows(frames, h ? sl => sl === h.slot : null);   // bug 3a: the re-sent rows echo too; `keepHeld` books the heavy's
      this._writeLife(frames, `${c.why} (re-sent ${c.resends})`, c.life, c, null, stun ? this._stunArmAtSend(burstWithHeld(base, h, pu)) : null);
      if (h) this.pu.keepHeld(h, stun);
      return;
    }
    const rp = this._respawnProfile();
    const map = this._triggerPending ? c.frames.find(f => f.startsWith('$BMAP,0,')) : (rp && rp.trigger_live) || c.frames.find(f => f.startsWith('$BMAP,0,'));
    const live = this.am.liveAmmo();   // live counts, never the spawn rows: a repair after play must not refill the magazine
    const repair = [...c.frames.filter(f => f.startsWith('$TID,')),
      ...Object.entries(live).map(([s, [mag, res]]) => { this.am.acctWrote(+s, mag, res); return `$AMMO,${s},${mag},${res},1,*`; })];
    if (map) repair.push(map);
    Promise.resolve(this._quietWrite(repair, `${c.why} weapon repair ${c.resends}`)).then(() => {
      if (this._spawnCheck !== c) return;
      c.heardAt = 0; c.queryAt = 0; c.resentAt = 0; c.asks = 0;
      this.delay(SPAWN_CHECK_MS, () => this._spawnAsk(c));
    });
  }
  /** F416: `_death` asks this first. A zero pool without a hit can mean the gun never spawned.
   *  After SPAWN_RESENDS, keep the HOST: FORCE RESPAWN warning visible and stop automatic writes. */
  _spawnIntercept() {
    // Bench 2026-11-14: our own write threw, so a 0 pool with no hit since is the gun we failed to spawn, not a death.
    const bug = this._writeBug;
    // The hold ends on a real hit, on the gun's first positive health (`_hpTakePools`: it did spawn, so poison and every
    // other death count as usual), or after WRITE_BUG_HOLD_MS (review: astra, never an undying player).
    // Polish r1 (Codex): the gun's positive health counts from an `$LCD` too, and from before the writer settled (the report can
    // come first), so it is read by time against the burst, as is a hit in the same ms.
    const at = bug ? bug.at : 0, upSince = this._gunHpPosAt != null && this._gunHpPosAt >= at, hitSince = (this.lastHitAt || 0) > 0 && (this.lastHitAt || 0) >= at;
    if (bug && bug.life === this._lifeSeq && this.phase === 'live' && !((this.hp || 0) > 0) && !hitSince && !upSince
      && this.now() - bug.at < WRITE_BUG_HOLD_MS) {
      this.log('BUG hold: a 0 pool after our own failed spawn/revive write is no death (HOST: RESYNC GUN or FORCE RESPAWN)', 'le');
      return true;
    }
    const c = this._spawnCheck;
    if (!c) return false;
    if (c.life !== this._lifeSeq || this.phase !== 'live') { this._spawnCheck = null; return false; }
    if (this.hp > 0) return false;   // a shield fill can raise shield on a gun whose spawn never landed
    if (this.lastHitAt > c.writeAt) { this._spawnCheck = null; return false; }   // a hit since the write: a real death
    // Never an undying player: a spent budget or an expired check books the 0 pool as usual, and the respawn is the cure.
    if (c.done || !this._spawnCheckLive(c)) {
      this.log(`F416: the check of ${c.why} is ${c.done ? 'out of re-sends' : 'out of time'} -- the 0 pool books as usual`, 'le');
      this._spawnCheck = null; return false;
    }
    const now = this.now();
    if (!(c.heardAt > c.writeAt)) return true;                                  // no answer to the check yet: no evidence either way
    if (c.resentAt && now - c.resentAt < SPAWN_RESEND_WAIT_MS) return true;     // the re-send is in flight
    return this._spawnRetry(c, 'the gun reads a 0 pool') !== false;   // a spent budget books the 0 pool now
  }
  /** brx-desk-emu review (2026-11-24): a lost burst torn after `$SPAWN` reads as landed, so F416 sends nothing again, and
   *  its `$TMP` t8 = -100 row may never have reached the gun. While this life's protection is still owed ('tmp' bundle,
   *  `_armPending` not yet ended, inside its window), write the burst's -100 row and the station shield light again.
   *  Both are safe to repeat. Writes go in call order, so they go before the cap's `spawn_protect_off`. The one retry
   *  (`_writeMust`) is refused once `_armLife` has taken the entry, and an `_armLife` retry entry (`offTried`) gets no
   *  repair at all, so a late -100 never follows an OFF attempt. */
  _protectAgain(frames, why) {
    const p = this._armPending;
    if (!p || p.off === false || p.offTried || this._protectMode() !== 'tmp' || !this.bleUp || (this.rc && this.rc.ownsRearm)) return;
    const owed = () => this._armPending === p && this.now() - p.at < (p.until ?? SPAWN_PROTECT_MAX_MS);
    if (!owed()) return;
    const rp = this._respawnProfile();
    const rows = frames.filter(f => typeof f === 'string' && (/^\$TMP,(?:[^,]*,){7}-100,/.test(f) || (p.shield && rp && f === rp.shield_on)));
    if (rows.length) this._writeMust(rows, `${why} lost: spawn protection again`, () => owed() && this.bleUp && !this._spawnCheckOver(), true,
      `*** ${why}: the spawn protection repair failed twice -- this life may have no spawn protection ***`);
  }
  /** The repair after a lost spawn/revive write (pl4): the take that ends spawn protection, and the hit table. It runs at
   *  once on the loss and again after a re-send lands (F416), so a protection a burst applied is always ended. */
  _spawnLanded({ life, frames, why }) {
    {
      if (this._lifeSeq !== life || !this.alive || this.phase !== 'live' || this.ended) return;
      // Review 2026-09-26: a timed revive holds the trigger (`$BMAP,0,98`). If the weapon delay already ran out
      // (`_triggerLive` wrote `$BMAP,0,0`), this burst unmapped the trigger again: run the delay once more, or the
      // player is hittable and cannot fire all life. The T-0 spawn and station revives carry the trigger live.
      const rp = this._respawnProfile();
      if (rp && !this._triggerPending && frames.some(f => typeof f === 'string' && f.startsWith('$BMAP,0,98,'))) {
        const now = this.now();
        this._triggerPending = { at: now, due: now + (rp.trigger_ms || 0), flip: false };
      }
      if (this._protectsSpawn()) {
        if (this._armPending) return;   // the take still follows the first shot or the cap
        this._armPending = this._repairArm();
        if (this.bleUp && !this.rc.ownsRearm) this._armLife(`${why} lost`);   // else the cap or the reconcile end arms it
      } else {
        const sir = frames.filter(f => typeof f === 'string' && f.startsWith('$SIR,'));
        if (sir.length && this.bleUp && !this.rc.ownsRearm) this._write(sir, `${why} lost: hit table again`);   // F11 repair: rows only
      }
      this._changed();
    }
  }
  /** F416 part 2: the station scan stays shut (scanwatch.js) from T-PRE_ARM_TABLE_MS until the spawn or revive write
   *  has settled, and while a spawn check is open. PURE. */
  radioQuiet(now = this.now()) {
    if (this.phase === 'armed' && this.start && this.goLiveT - now <= PRE_ARM_TABLE_MS) return true;
    const c = this._spawnCheck;
    if (c && !c.lost && c.life === this._lifeSeq && this._spawnCheckLive(c, now)) return true;
    if (this._quietOpen > 0 && now - this._quietFrom < RADIO_QUIET_MAX_MS) return true;   // a write still on the radio
    return now < (this._quietUntil || 0);
  }
  /** F206 (bench 2026-09-16): any `$PSET` clears the gun's team (its shots carry `$HIR` t4 = 0) until a `$TID`
   *  follows; `$SPAWN` and `$SIR` do not. So every write is checked HERE, the one door to the gun: a `$PSET` with
   *  no `$TID` after it gets the gun's team right behind it. The team is the last `$TID` in this write, else the
   *  last one this node wrote, so an infection flip's `$TID` wins. Mirrors: stage.py `write`, driver.py `_send`. */
  _tidAfterPset(frames) {
    let lastPset = -1, lastTid = -1;
    frames.forEach((f, i) => { if (typeof f !== 'string') return; if (f.startsWith('$PSET,')) lastPset = i; else if (f.startsWith('$TID,')) lastTid = i; });
    if (lastTid >= 0) { const t = Number(frames[lastTid].split(',')[1]); if (Number.isFinite(t)) this._gunTid = t; }
    if (lastPset < 0 || lastTid > lastPset) return frames;
    const tid = this._liveTid();
    if (tid == null) return frames;
    return [...frames.slice(0, lastPset + 1), `$TID,${tid},*`, ...frames.slice(lastPset + 1)];
  }
  /** F206: the team the gun should carry now -- the last `$TID` this node wrote; after an app restart `_gunTid` is
   *  gone (not persisted), so the flipped roster team in infection, else the persisted head's own `$TID`. Null if none. */
  _liveTid() {
    let tid = this._gunTid;
    if (tid == null && this.config && this.config.mode === 'infection' && this.team && this.team.tid != null) tid = Number(this.team.tid);
    if (tid == null) { const h = ((this.frames && this.frames.head) || []).find(f => typeof f === 'string' && f.startsWith('$TID,')); if (h) tid = Number(h.split(',')[1]); }
    return tid == null || !Number.isFinite(tid) ? null : tid;
  }
  nameOf(num) { const r = this.roster.find(x => x.player_num === num); return r ? r.display : null; }
  /** The kill banner's name for MC's `feedback{kill}`: `victim` is a player_id on the wire, never a name (field
   *  2026-09-17: the banner showed the raw id). MC's `victim_display` first, then this phone's roster, else null so
   *  the HUD says "<TEAM> OPERATIVE" rather than print an id. */
  victimName(body) {
    if (body && typeof body.victim_display === 'string' && body.victim_display) return body.victim_display;
    const r = body && body.victim != null ? this.roster.find(x => x.player_id === body.victim) : null;
    return r && r.display ? r.display : null;
  }
  get teamTid() { return this.team ? this.team.tid : null; }
  get teamKey() { return this.team ? (TEAM_KEY[this.team.tid] || String(this.team.color || 'blue')) : 'blue'; }
  /** F213: the pool ceiling THE HEAD ACTUALLY ARMS. `compile.py` bakes per-player `overrides.max_hp/max_armor`
   *  and the `body_armor` perk's `max_armor_add` into the pushed `$PSET` (`_to_gc`/`armed_armor`), so reading
   *  that frame back is the one source that cannot drift from a second copy of the rules -- the same reading
   *  `mc/frames.py head_pool()` and `mock_node.py` already use. Falls back to `config.health` when the head
   *  carries no readable `$PSET` yet (a stub bundle, or before the first config lands). */
  _headPool() {
    const head = (this.frames && this.frames.head) || [];
    const f = head.find(x => typeof x === 'string' && x.startsWith('$PSET,'));
    if (!f) return null;
    const p = f.split(',');
    const hp = Number(p[3]), armor = Number(p[4]), shield = Number(p[5]);
    // t5 is the shield CEILING, not a starting pool: a gun spawns at shield 0 and `$LIFE` grants fill it,
    // clamped there by the firmware (bench 2026-09-17, step 7). An older/stub head with no t5 reads 0, which
    // is exactly "this game has no shield to fill" for everything that asks.
    return (Number.isFinite(hp) && Number.isFinite(armor)) ? { hp, armor, shield: Number.isFinite(shield) ? shield : 0 } : null;
  }
  get maxHp() { const p = this._headPool(); if (p) return p.hp; return (this.config && this.config.health && this.config.health.max_hp) || 45; }
  /** F47: `??`, not `||` -- MC may ship `max_armor: 0` ("one-shot with a sniper"); `||` turned that explicit 0
   *  into 70. Only the config-fallback path needs this: a `$PSET`-sourced 0 already survives `Number.isFinite`. */
  get maxArmor() { const p = this._headPool(); if (p) return p.armor; const v = this.config && this.config.health && this.config.health.max_armor; return (v === 0 || v > 0) ? v : 70; }
  /** S45: the shield ceiling the compiled `$PSET` armed, `$PSET`-sourced first, same as `maxHp`/`maxArmor` --
   *  `config.health.max_shield` is the host's OWN field now (a preset pick, or Advanced), not a value the gun
   *  reported, so it is only the fallback for a stub bundle (before the first real head lands). */
  get maxShield() { const p = this._headPool(); if (p) return p.shield; const v = this.config && this.config.health && this.config.health.max_shield; return (v === 0 || v > 0) ? v : 0; }
  /** F34/F13: floored at MIN_RESPAWN_S on the node too. MC refuses 1-2 s at PUT, but a config that arrives another
   *  way (a stored preset, the demo, the stage) spawned at exactly that, inside the headset relay's out-blink wedge. */
  get respawnDelayMs() { const s = this.config && this.config.respawn && this.config.respawn.delay_s; return Math.max(MIN_RESPAWN_S, s > 0 ? s : 10) * 1000; }
  get respawnType() { return (this.config && this.config.respawn && this.config.respawn.type) || 'auto'; }
  get respawnAutoTeams() { return Array.isArray(this.config && this.config.respawn_auto_teams) ? this.config.respawn_auto_teams : []; }
  get timedRespawn() { return this.respawnType === 'auto' || (this.respawnType === 'scanner' && this.team && this.respawnAutoTeams.includes(this.team.tid)); }
  /** F15: the host-driven stun is ON when the config carries a `stun` object (`{duration_s}`); a proto-8 `$HIR` is
   *  otherwise an ordinary hit (the stock `<8,0>` row is the charge rifle's plain damage) and must disarm nothing. */
  /** F354: `proto:subtype` -> the `$SIR` row function of THIS bundle's table (the head rows, then the first `sir_pool`
   *  take; the last row for a cell wins, as on the gun), or null when the bundle carries no `$SIR` row. Rebuilt when a
   *  new bundle applies (the cache is keyed on the `frames` object). */
  _sirFns() {
    const f = this.frames;
    if (this._sirFnsFor === f) return this._sirFnsMap;
    let map = null;
    for (const list of f ? [f.head, Array.isArray(f.sir_pool) ? f.sir_pool[0] : null] : []) {
      for (const row of Array.isArray(list) ? list : []) {
        if (typeof row !== 'string' || !row.startsWith('$SIR,')) continue;
        const t = row.split(','), fn = parseInt(t[4], 10);
        if (!Number.isNaN(fn)) (map = map || new Map()).set(`${parseInt(t[1], 10)}:${parseInt(t[2], 10)}`, fn);
      }
    }
    this._sirFnsFor = f; this._sirFnsMap = map;
    return map;
  }
  /** F354: true when this `$HIR` word's cell moves no pool or grants one, so the `$HP` behind it is never its damage. With no rows to
   *  read, only the EMP counts, and only while `config.stun` makes <8,0> the fn-23 cell (a fn-23 Haze row needs rows). */
  _nonDamaging(latch) {
    const fns = this._sirFns();
    if (fns) { const fn = fns.get(`${latch.ir_proto}:${latch.ir_subtype}`); return fn != null && (SIR_NO_POOL_FNS.has(fn) || SIR_GRANT_FNS.has(fn)); }
    return latch.ir_proto === 8 && (this.stunEnabled || this._empWord(latch.ir_proto, latch.ir_subtype));
  }
  get stunEnabled() { return !!(this.config && this.config.stun && typeof this.config.stun === 'object'); }
  get stunMs() { const s = this.config && this.config.stun && +this.config.stun.duration_s; return (s > 0 ? s : STUN_DEFAULT_S) * 1000; }
  /** scanner respawn: 'trigger' = at the station AND pull the trigger (default); 'presence' = being at the station is enough.
   *  F212: `gate` is a SCANNER-ONLY knob (contracts.md §3 `respawn.gate`, "scanner only") -- the getter used to
   *  default to 'trigger' for every respawn type, so an `auto` config's status reported `respawnGate:"trigger"`
   *  even though nothing ever gates an auto respawn on the trigger (the `auto` branch below only checks the
   *  timer). That label then read as a real trigger-gated respawn reachable outside scanner mode -- it never
   *  was. `null` for anything but scanner, so a consumer cannot mistake "not applicable" for "gated". */
  get respawnGate() { return this.respawnType === 'scanner' ? ((this.config && this.config.respawn && this.config.respawn.gate) || 'trigger') : null; }
  get timeLimitMs() { const s = this.config && this.config.time_limit_s; return s ? s * 1000 : null; }
  get goLiveT() { return this.start ? this.start.go_live_t : null; }
  get endT() { return (this.goLiveT && this.timeLimitMs) ? this.goLiveT + this.timeLimitMs : null; }
  get weaponName() {
    const heavy = this.pu.heavyOnTrigger(); if (heavy) return heavy.name;   // A56: the heavy is on the trigger
    const ws = this.player && this.player.loadout && this.player.loadout.weapons;
    const w = ws && (ws[this.activeSlot] || ws[0]);
    if (!w) return 'PRIMARY';
    const row = this.weaponRow(w.weapon_id);
    return (row && row.name ? row.name : String(w.weapon_id).replace(/_/g, ' ')).toUpperCase();
  }
  /** The catalogue name of a weapon, else its id. */
  weaponNameOf(id) { const row = this.weaponRow(id); return (row && row.name) || id; }
  weaponRow(id) { const c = this.catalog; return (c && c.weapons && c.weapons.find(w => w.weapon_id === id)) || null; }
  perkRow(id) { const c = this.catalog; return (c && c.perks && c.perks.find(w => w.perk_id === id)) || null; }
  /** A perk's effects as THIS game resolves them: the Shields variant (Extended Mags x1.5) when the game's health is the
   *  Shields preset, the plain row otherwise. The game's health is the bundle config's, else the briefing's. */
  perkEffects(id) { const p = perkForHealth(this.perkRow(id), (this.config && this.config.health) || (this.game && this.game.health)); return (p && p.effects) || {}; }
  /** S56 "what hit me": name the weapon behind a latched `$HIR`. NEVER guesses -- two candidates that the
   *  latch cannot tell apart come back `ambiguous`, with `weapon_id: null`, rather than a coin-flip pick that
   *  could name the wrong gun. Returns `null` (no claim at all, not even "unknown") when there is nothing to
   *  resolve against: no latch, or the shooter's roster entry predates `RosterEntry.weapons` (an older MC).
   *  Otherwise `{weapon_id, name, source: 'loadout'|'catalog'|null, ambiguous, candidates}`: the shooter's OWN
   *  loadout is tried first (one match -> 'loadout'); with none, the wider catalogue is tried as a pickup,
   *  excluding the loadout's own ids so a pickup can never be misread as a loadout weapon; nothing matched
   *  comes back `{weapon_id: null, ambiguous: false, candidates: []}` -- unknown, but still a claim.
   *  F315: each source is matched in three tiers, and the first tier that finds ANY match decides (one match
   *  names the weapon, two or more are ambiguous):
   *    1. cell + magnitude: a `cells` entry on the latch's (ir_proto, ir_subtype) AND its `mag`;
   *    2. cell alone: a `cells` entry on that (proto, subtype) -- names a crit, or an overkill-clamped
   *       killing blow, whose magnitude no table lists, when only one weapon fires that cell;
   *    3. magnitude alone, off `hir` (the S56 rule, and the only tier an older MC's roster supports).
   *  A latch with no proto or subtype (older data) skips tiers 1 and 2. HUD information only: MC's own
   *  scoring never reads this. */
  _resolveHitWeapon(latch) {
    if (!latch) return null;
    const shooter = this.roster.find(r => r.player_num === latch.shooter_num);
    if (!shooter || !Array.isArray(shooter.weapons)) return null;   // no claim: older MC, or the shooter is not on the roster
    const { mag, ir_proto: proto, ir_subtype: subtype } = latch;
    // The cell tiers need the shooter's own cells: an older MC's roster has none, and a catalogue cached from a newer
    // MC must not out-vote that roster's magnitude match with a cell match of its own.
    const rosterHasCells = shooter.weapons.some(w => Array.isArray(w.cells));
    const hasCell = rosterHasCells && Number.isInteger(proto) && Number.isInteger(subtype);
    const onCell = c => c && Number(c.proto) === proto && Number(c.subtype) === subtype;
    const tiers = [
      w => hasCell && Array.isArray(w.cells) && w.cells.some(c => onCell(c) && Number(c.mag) === mag),   // 1. cell + magnitude
      w => hasCell && Array.isArray(w.cells) && w.cells.some(onCell),                                    // 2. cell alone
      w => Array.isArray(w.hir) && w.hir.includes(mag),                                                   // 3. magnitude alone
    ];
    const verdict = (ms, source) => ms.length === 1
      ? { weapon_id: ms[0].weapon_id, name: this.weaponNameOf(ms[0].weapon_id), source, ambiguous: false, candidates: [] }
      : { weapon_id: null, name: null, source: null, ambiguous: true, candidates: ms.map(w => w.weapon_id) };
    // A pickup is the catalogue (`this.catalog.weapons`, the whole visible arsenal) less the shooter's own ids, so a
    // shared cell or magnitude cannot be misread. Each tier tries the loadout, then the catalogue, before the next
    // looser tier: a picked-up USP-S (0,3) hit on a shooter who carries a magnitude-9 AR names the USP-S at tier 1,
    // not the AR at tier 3.
    const loadoutIds = new Set(shooter.weapons.map(w => w.weapon_id));
    const pickups = ((this.catalog && this.catalog.weapons) || []).filter(w => !loadoutIds.has(w.weapon_id));
    for (const t of tiers) {
      const own = shooter.weapons.filter(t);
      if (own.length) return verdict(own, 'loadout');
      const other = pickups.filter(t);
      if (other.length) return verdict(other, 'catalog');
    }
    return { weapon_id: null, name: null, source: null, ambiguous: false, candidates: [] };   // nothing claims it
  }
  /** The killing word's weapon (see its call site in `_onHp`): an exact, unambiguous loadout match stands; failing
   *  that, the one weapon this shooter has used on this player this life (only if exactly one); failing that, no weapon
   *  at all rather than a catalogue guess made from a clamped magnitude. Same return shape as `_resolveHitWeapon`. */
  _lethalWeapon(num, resolved) {
    if (resolved && resolved.source === 'loadout' && !resolved.ambiguous) return resolved;
    // Only when this shooter has used exactly ONE weapon (or one ambiguous set) on this player this life: a pistol
    // chip followed by a rifle kill must not name the pistol (polish round 1). Two or more is a guess, so none.
    const entry = this._life && this._life.taken.get(num);
    const used = entry ? entry.weapons.filter(w => w.weapon_id != null || w.ambiguous) : [];
    const prior = used.length === 1 ? used[0] : null;
    if (prior && prior.weapon_id != null) return { weapon_id: prior.weapon_id, name: prior.name, source: prior.pickup ? 'catalog' : 'loadout', ambiguous: false, candidates: [] };
    if (prior && prior.ambiguous) return { weapon_id: null, name: null, source: null, ambiguous: true, candidates: prior.candKey ? prior.candKey.split('|') : [] };
    return resolved ? { weapon_id: null, name: null, source: null, ambiguous: false, candidates: [] } : null;
  }

  // ---------- BLE link ----------
  /** F293: the frames BrxLink sends as its connect probe, before it tells us the link is up. A connect that the
   *  engine's own first-connect probe (`_probe`) would answer keeps that order (`$STOP`, `$PHONE`, `$VERSION`);
   *  every other connect sends `$PHONE`, `$VERSION`: `$STOP` disarms IR reception, and a relink mid-match must never. */
  linkProbeFrames() {
    const pend = this._pendingPhase;
    const p = this.phase !== 'idle' ? this.phase : (pend && pend !== 'idle' && this.player ? pend : (this.player ? 'kitted' : 'connected'));
    return !this.probeSent && (p === 'connected' || p === 'kitted') ? [...PROBE_FW] : ['$PHONE,*', '$VERSION,*'];
  }
  /** `probe` (F293): what BrxLink's connect probe already sent and read ({probed, frames, fw, headset}). The engine
   *  then sends no probe of its own: no second `$PHONE`, and no `_probe()` when the link sent `$STOP`. */
  onBleConnected(gun, probe = null) {
    const first = !this.bleUp && !this.gun;
    const probed = !!(probe && probe.probed);
    if (probed && probe.fw) this.fw = probe.fw;
    this.gun = gun || this.gun; this.bleUp = true;
    { const c = this._spawnCheck; if (c && c.downAt) { c.downMs = (c.downMs || 0) + Math.max(0, this.now() - c.downAt); c.downAt = 0; } }   // F493 r4
    this.lastGunFrameAt = this.now();   // B4: the watchdog's clock restarts at the moment of (re)link, not from whatever it was before the drop
    // B4: a RELINK (not the very first connect, which `_probe()` below covers with the full ritual) may
    // find the gun's own "app mode" event tap closed by whatever caused the drop — a bare `$PHONE,*` is
    // documented as side-effect-free once the tap is already open (bench 2026-08-25: "$PHONE,* returns
    // nothing"; it is also the one frame confirmed to wake a gun blind, "after a power-cycle $PHONE,*
    // alone wakes it") and carries no $STOP, so it never touches game/audio state. Without this a link
    // that drops and relinks mid-game could sit at `bleUp:true` while the gun stays mute — no $HIR, no
    // $BUT, no $VOLTS — until something else notices (field 2026-09-12, B4).
    if (this.probeSent && !probed) this._write(['$PHONE,*'], 'reopen event tap on relink');
    if (probed && Array.isArray(probe.frames) && probe.frames.includes('$STOP,*')) this.probeSent = true;   // the link sent PROBE_FW
    if (this.phase === 'idle') {
      // Re-derive the phase from persisted context (§3.7 / §3.11).
      const p = this._pendingPhase; this._pendingPhase = null;
      if (p && p !== 'idle' && this.player) { this.phase = p; this.log(`restored phase ${p} from storage`, 'li'); }
      else this.phase = this.player ? 'kitted' : 'connected';   // MC-first hydrate: player known → KITTED, not CONNECTED
    }
    let justPanicked = false;
    if (this.pendingTeardown) { justPanicked = this.pendingTeardown === 'panic'; this._writeTeardown(this.pendingTeardown, 'relink'); this.pendingTeardown = null; }
    if (this.phase === 'connected' || this.phase === 'kitted') this._probe();
    // A head we hold but never wrote (config/hydrate arrived with the gun unlinked) is written now —
    // never over a match-over screen (`ended`) and never right after a panic we just delivered.
    if (!justPanicked && !this.ended && this.frames && this.frames.head && (this.phase === 'kitted' || (this.phase === 'lobby' && !this.headEcho))) {
      this.configPending = false; this._applyConfig({ config: this.config, frames: this.frames, roster: this.roster }, 'relink');
    } else if (this.phase === 'live' && this.gunLocked && this.gunLocked.match_id === this.matchId) {
      // F272: the player followed the takeover and power-cycled the gun. Unlike a plain BLE drop, that wiped
      // the head, so the keep-pools reconcile is wrong. Book one out-of-band DOWN, restore the whole head, then
      // let the configured respawn path bring the player back on its ordinary timer.
      this._gunProbe = null;
      this._beginGunRecovery();
    } else if (this.phase === 'live' && this._headCleared && this.frames && this.frames.head) {
      if (this._healPools?.reboot) this._headHealTries = 0;   // F532: another relink gets a fresh bounded attempt, without a death
      this._rcAgain = false; this._rcPools = null;   // F532 down review: no reconcile runs here, so none of its saved pools may reach a later one
      this._headHeal('relink');   // F529 (Opus review): a head lost with the link is healed, not reconciled over
    }
    else if (this.phase === 'live') { if (!this._rcAgain) this._rcPools = { health: this.hp, armor: this.armor, shield: this.shield }; this._rcAgain = false; this._rebootQ = null; this.rc.begin(); }   // F532: what to re-arm at if the gun rebooted; S7.1: a rejoin RECONCILES (disarm, keep real pools) — never the infer-death resync that healed on restart
    else if (this.phase === 'lobby' || this.phase === 'armed') this._beginResync('ble-reconnect');
    if (first) this.log(`gun ${this.gun ? this.gun.name : '?'} linked`, 'lk');
    // A restored/held schedule is reconciled against the clock now (E5: grace / hot-join / already over).
    // MC-first late joiner: the running `start` arrived while idle and the relink landed in LOBBY — reconcile from there too.
    if (this.start && (this.phase === 'lobby' || this.phase === 'armed')) this.resumeSchedule();
    this._changed();
  }
  /** BrxLink's flap state: the gun connects, then drops within seconds, again and again (headset off). */
  setGunFlapping(f) {
    const next = f && f.count >= 2 ? { count: f.count, next_retry_at: f.next_retry_at ?? null, ...(f.quiet ? { quiet: true } : {}) } : null;
    if (JSON.stringify(next) === JSON.stringify(this.gunFlapping)) return;
    this.gunFlapping = next; this._changed();
  }
  /** F550 (field 2026-10-17): `preflight.headset_ok` is the headset itself: the link is up and BrxLink's `$VERSION` probe
   *  read it joined. It used to be the config echo flag, so a weapon the gun refused (F548) read as a headset fault. */
  headsetOk() { return !!(this.bleUp && this.headsetJoin && this.headsetJoin.state === 'joined'); }
  /** F293: BrxLink's headset state. The first `joined` reading clears the flap warnings at once: the headset
   *  answered, so HEADSET OFF? is no longer true (it used to wait out the link's 30 s hold timer). */
  setHeadsetJoin(h) {
    const next = h && h.state ? { state: h.state, since: h.since ?? null, answered: !!h.answered } : null;   // F694: `answered`
    const same = JSON.stringify(next) === JSON.stringify(this.headsetJoin);
    if (same && !(next && next.state === 'joined' && this.gunFlapping)) return;
    this.headsetJoin = next;
    if (next && next.state === 'joined') this.gunFlapping = null;
    this._changed();
  }
  onBleDropped() {
    this._gun.cancelAll();   // F493 r1: a queued life burst settles unsent here, and `_writeLife` opens its F416 check
    { const c = this._spawnCheck; if (c && !c.downAt) c.downAt = this.now(); }   // F493 r4: its window stops ageing (`_spawnCheckLive`)
    const pendingResync = this._operatorResyncPending || (this._rebootQ && this._rebootQ.op) || null;   // F640 (2) review: a resync's reboot check ends here too
    // F532 reviews: a drop during the reboot check ends that reconcile too, so the next relink reads the gun afresh
    // (its `_rcPools` stay: the phone has learnt nothing new about the life).
    if (this._rebootQ) { if (this._rebootQ.down) this._rebootDownProven(this._rebootQ); this._rebootQ = null; this.rc.clear(); this._rcAgain = true; }   // F532 down review: the next relink's check decides again
    this.bleUp = false; this.lastGunFrameAt = 0; this._gunProbe = null; this._gunProbeRetryAt = 0; this._gunRecovery = null; this._cure = null; this._queryAt = 0; this._magQuery = null; this._operatorResyncPending = null; this.configQuery = null; this._configReadback = null;   // F264/F287: no link, no answer -- an ask in flight can never resolve, and it must not act on the relink
    if (pendingResync) this._operatorResult('resync', 'gun link down (RELINK first)', pendingResync);
    const am = /** @type {import('./ammo.js').Ammo} */ (this.am); am.endReload('dropped'); am.gunLever = null; am.cancelSwap(); this._bmapSent = null; this._equipSent = null; this.held = {}; this._buttonUp = {}; this.lastButton = null; this._lightGen = (this._lightGen || 0) + 1; this._ann.clear(); this._gun.clear(); this.log('gun link lost', 'le'); this._changed();
  }   // no link, no reload echo: the takeover would be fiction (pass-2 UX review 2026-09-03); the gen bump means a stray delayed write can't reach a gun that relinks mid-flight either. `held` goes with it: `_onButton` keeps the FIRST edge, so a press whose release never arrived before the drop would read as held forever — and `lastButton` with it, for the same reason: the last thing the gun said would otherwise sit on the diag panel as a live edge the link can no longer complete (review 2026-09-12). `lastGunFrameAt` resets too (B4): a dead watchdog clock must not immediately re-fire the instant the next relink's first frame is still pending
  setWsState(s, info) { this.wsState = s; this.wsReason = s === 'rejected' && info ? `${info.reason || 'refused'} (${info.code})` : null; if (s !== 'bound' && this._life) this._life.wsEverDown = true; this._changed(); }   // S56: dealtPartial reads this for the running life

  /** Pre-config probe set: only in CONNECTED/KITTED, never after a head is written (contracts §3). */
  _probe() {
    if (this.probeSent || !(this.phase === 'connected' || this.phase === 'kitted')) return;
    this.probeSent = true;
    this._write([...PROBE_FW], 'probe');
  }

  // ---------- MC context ----------
  hydrate(node) {
    if (!node) return;
    this.lastMcMsgAt = Date.now();   // F265: a welcome is a message from MC too
    // A40 (T2 review S1/S4): the welcome STATES the bench fact, and this is where a returning phone
    // learns it. `standby` is persisted locally (`_save`), and until now NOTHING in a welcome could
    // clear it -- only an `assign` with a falsy `standby` could, and that push needs a bound node, which
    // a benched player does not have. So: bench a player, their phone locks or walks out of range, the
    // operator taps PLAY, the phone reconnects -- and it came back still locally benched. SITTING OUT,
    // no frames, no READY UP, no control on the screen, while the console showed them rostered and
    // ready. Only a force-close plus a data wipe cured it. Applied BEFORE the config/start below, both
    // of which refuse while benched.
    if (node.standby != null) this.standby = !!node.standby;
    if (this.standby) this.ready = false;   // MC parks AND reinstates at ready:false (S7)
    if (node.player) this.player = node.player;
    if (node.team) this.team = node.team;
    if (node.roster) this.roster = node.roster;
    const heldConfig = this.config && this.config.config_id;
    if (node.config) this.config = node.config;
    if (node.frames) this.frames = node.frames;
    if (node.catalog) this.catalog = node.catalog;   // A10: a welcome may re-hydrate the catalog/policy too
    if (node.policy) this.policy = node.policy;
    if (node.game) this.game = node.game;
    // F632 review (Opus, Fable): a phone that dropped in the debrief and rejoins in KIT gets the open kit in this welcome,
    // and no assign follows it. MC opens the kit only for the next match, so an explicit open kit while ended leaves the
    // results (a KIT welcome carries no result to lose).
    // ...and so is a welcome that carries the next match's head (config and frames): MC clears `lobby_pushed` at the
    // whistle, so a RECAP welcome never carries one (review: a phone that drops in the debrief and rejoins in LOBBY).
    const nextLobby = !!(node.config && node.frames) || !!(node.policy && node.policy.kit_open === true);
    if (this.ended && nextLobby && !node.result && !node.start) this._leaveEnded('the welcome is the next match\'s');
    const heldMatch = this.matchId;
    // T2 r2: a welcome that STARTS the match it names leaves `matchId` to `startAt`, so `startAt` decides "new match" from
    // the match this engine held before the welcome and runs the push path's reset and T-0 writes. Setting it here first
    // hid the change: a phone LIVE in A that learned B from a reconnect stayed live in A, and B got no `$PSET`/`$SPAWN`.
    const startsIt = !!(node.match_id && node.start && node.start.match_id === node.match_id);
    if (node.match_id && !startsIt) this.matchId = node.match_id;
    if (this.player && this.phase === 'connected') this._set('kitted');
    // Welcome review r2: a welcome that starts a NEW match with a NEW config is the `config` push this phone missed, in
    // whatever phase it is (live or armed in the old match too): the gun takes B's head before B's spawn, as on the push
    // path, never A's weapons and `$TID`.
    const newGame = startsIt && node.match_id !== heldMatch && !!node.config && node.config.config_id !== heldConfig;
    if (node.frames && node.config && (this.phase === 'kitted' || (newGame && (this.phase === 'lobby' || this.phase === 'armed' || this.phase === 'live')))) {
      // A rejoining node that missed the push: apply the head like a fresh `config`.
      this._applyConfig({ config: node.config, frames: node.frames, roster: node.roster || this.roster }, 'hydrate');
    }
    // Welcome review r2/r3: a welcome that benches this phone while it is still armed or live (or that phase is restored and
    // waiting for the gun). MC never benches a player mid-match, so the match is over on MC, and the push path ended it here
    // (its end control) before the bench `assign` landed. Do the same, so a benched phone holds no armed gun. MC's welcome
    // for a parked player carries `standby` and no `match_id` or `start` (state.py `_hydrate`), so this reads the bench
    // fact alone. A restored phase is dropped, so the relink cannot resume the match; the end frames go out on the relink.
    const inPlay = p => p === 'armed' || p === 'live';
    if (node.standby === true && (inPlay(this.phase) || (this.phase === 'idle' && inPlay(this._pendingPhase)))) {
      this._pendingPhase = null;
      this._endLocal('benched by MC');
    }
    // T2 r1: `ready` is not persisted, because MC states it. The welcome states it too, so apply it as `_assign` does: on
    // only (MARK ALL READY), never off, and never while benched. A ready player who restarted otherwise saw WAIT.
    // T2 r2: only before a start (KITTED or LOBBY, or that phase restored and waiting for the gun), never once the match
    // has ended. MC keeps `ready: true` through LIVE and RECAP, so a recap welcome set READY again, and the next lobby's
    // `assign` (which only turns READY on) never cleared it. Welcome review r1: read AFTER the moves above, so a connected
    // phone this welcome made KITTED gets it too.
    const preStart = [this.phase, this._pendingPhase].some(p => p === 'kitted' || p === 'lobby');
    if (node.player && node.player.ready && !this.ready && !this.standby && preStart && !this.ended) this.ready = true;
    if (node.start && !(node.start.match_id && this.endedMatches.includes(node.start.match_id))) this.startAt(node.start);
    // A start refused above still names MC's match, as before T2 r2, except for a benched phone: the push path's refused
    // start leaves it on its own (ended) match, which is what the HUD then shows.
    if (node.match_id && !(this.standby && startsIt)) this.matchId = node.match_id;
    // Welcome review r1: a phase restored from storage belongs to the match it was saved in. A welcome for another match
    // drops it, so the gun's relink follows the new match (`startAt` drops it on the start path).
    if (node.match_id && node.match_id !== heldMatch) this._pendingPhase = null;
    // Welcome review r1: after the start, whose new-match reset clears the score, so the live welcome's score for B stays.
    if (node.score) { this.score = node.score; this.scoreAt = this.now(); }
    // Restore r1 #1: a recap welcome carries the held match's result and no start for it, so the match is over on MC. End it
    // here, as the push path's end did, and drop a restored phase, so the relink cannot resume the match live.
    if (node.result && node.result.match_id && node.result.match_id === this.matchId && !node.start
      && (inPlay(this.phase) || (this.phase === 'idle' && inPlay(this._pendingPhase)))) {
      this._pendingPhase = null;
      this._endLocal('over on MC (welcome result)');
    }
    if (node.result) this.onResultPush(node.result, 'welcome');   // A24: MC carries the final result in `welcome.node.result` through recap
    this._changed();
  }

  onMcMessage({ kind, body, t }) {
    this.lastMcMsgAt = Date.now();   // F265: every DELIVERED kind proves the socket is alive, `time_res` included
    switch (kind) {
      case 'assign': return this._assign(body);
      case 'config': return this._applyConfig(body, 'config');
      case 'tutorial': return this._tutorial(body);
      case 'loadout_ack': return this._loadoutAck(body);
      case 'start': return this.startAt(body);
      case 'feedback': return this.feedback(body, t);
      case 'alert': return this.alert(body, t);
      case 'control': return this.control(body);
      case 'apply': {
        const fr = body.frames || [];
        // A9.1 preview: sound-only applies may play OFF-live (voice/gamertag preview at the bench) —
        // restricted to $PLAY/$SFLASH so A6.4's no-state-writes-off-live safety holds. Tony 2026-11-22: a `$VOL` may
        // ride in front (the KIT voice pick plays at the game's volume). A preview never plays while ARMED or LIVE.
        if (body.preview) {
          const sound = f => f.startsWith('$PLAY') || f.startsWith('$SFLASH') || f.startsWith('$VOL,');
          if (['connected', 'kitted', 'lobby'].includes(this.phase) && fr.length && fr.every(sound)) return this._write(fr, 'apply preview');
          return undefined;
        }
        if (this.phase === 'live') return this._write(fr, 'apply');
        return undefined;
      }
      case 'result': return this.onResultPush(body, 'push');   // A24 — never inferred, only ever pushed
      case 'score': if (body && typeof body === 'object') { this.score = body; this.scoreAt = this.now(); this._changed(); } return;   // may carry `board` {teams:[{team_id,name,score}], cap} for the DOWN recap
      default: return;
    }
  }

  /** A24 / node.md §3.13 — the MATCH RESULT. `outcome` ("win"|"lose"|"draw"|"undecided") is already computed FOR
   *  THIS RECIPIENT by MC; the node only stores and renders it. Accepted for the CURRENT `match_id` only: a stale
   *  one is logged and dropped, because a result from the previous match rendered over this one's screen is a
   *  confident lie. `source` is 'push' (live) or 'welcome' (a rejoin during recap).
   *
   *  What must NOT happen here (and is the whole reason the field exists): inventing an outcome when nothing
   *  arrived. There is no `else` branch below that writes win or lose — the absence of a result is rendered as
   *  "pending", never as a loss. */
  onResultPush(body, source = 'push') {
    if (!body || typeof body !== 'object' || Array.isArray(body)) { this.log('result: not an object — dropped', 'le'); return { ok: false, reason: 'bad_body' }; }
    const mid = body.match_id;
    if (!mid) { this.log('result with no match_id — dropped (MC must stamp it)', 'le'); return { ok: false, reason: 'no_match_id' }; }
    if (!this.matchId) { this.log(`result for ${mid} — this node has no current match — dropped`, 'li'); return { ok: false, reason: 'no_match' }; }
    if (mid !== this.matchId) { this.log(`result for ${mid} — not this match (${this.matchId}) — dropped`, 'li'); return { ok: false, reason: 'stale' }; }
    // F529 (Codex review): a no-result end guessed wrong (the phone was still ARMED while MC was live and scoring, a clock
    // skew), so the match was real after all: restore the results screen and its history entry before the result lands.
    if (!this.ended && mid === this._noMatchEnd) {
      this.ended = true; this.endedAt = this.now(); this.endAck = false; this.moment = { kind: 'match_over', at: this.now() };
      this._linkedSinceEnd = false;
      try { if (this.onEnd) this.onEnd(this.historyEntry()); } catch (_) { /* history is best-effort */ }
      this.log(`result for ${mid}: that end was real after all — showing the results`, 'li');
    }
    this._noMatchEnd = null;
    // Bounded A81 wait: MC released without a late phone, and its sync changed the result, so MC re-sends `result`.
    // Tony (2026-10-26): RESULT UPDATED shows only on a phone that already showed an earlier result for this match, and
    // the phone decides (brx3/brx4, option A: no wire field): the winner or my outcome differs from the one it holds. A
    // score-only re-send differs in neither. The verdict is kept in `_updated`, saved and cleared with the result. Most
    // players have tapped OK by then, so the results screen opens again, once, when the verdict first turns true.
    const prev = this.result && this.result.match_id === mid ? this.result : null;
    const updated = !!prev && (prev.outcome !== body.outcome || JSON.stringify(prev.winner ?? null) !== JSON.stringify(body.winner ?? null));
    if (updated && !prev._updated && this.endAck) this.endAck = false;
    this.result = updated || (prev && prev._updated) ? { ...body, _updated: true } : body; this.resultAt = this.now();
    this.log(`match result (${source}): ${body.outcome || '—'}${body.provisional ? ' · provisional' : ''}${this.result._updated ? ' · updated' : ''}`, 'lk');
    try { if (this.onResult) this.onResult(this.result); } catch (_) { /* history is best-effort */ }
    this._changed();
    return { ok: true };
  }

  /** 'in' once MC has told us how it ended · 'unreached' once the settle window has passed with no MC link ·
   *  'pending' otherwise. NONE of the three is an outcome — the screen says what it knows, not what it guesses. */
  /** A81: MC has this phone's post-whistle report (app.js: the sync track reads RECEIVED). From then on the phone waits on
   *  RESULT PENDING out of range too, because "never reached Mission Control" would be false. */
  markReached() { if (this.ended && !this._linkedSinceEnd) { this._linkedSinceEnd = true; this._changed(); } }
  resultWait(now = this.now()) {
    if (this.result) return 'in';
    // A81: MC holds the result until every phone is in, so a phone whose report MC received and then walked out of range
    // is waiting, not unreached ("never reached Mission Control" would be false beside its RECEIVED sync track)
    if (this.ended && this.endedAt && (now - this.endedAt) >= RESULT_SETTLE_MS && this.wsState !== 'bound' && !this._linkedSinceEnd) return 'unreached';
    return 'pending';
  }

  _assign({ player, team, roster, catalog, policy, game, standby, recap, match_id }) {
    // A91: a voice the console set while a phone pick waits in its window wins (a later MC push wins). The assign that
    // answers this phone's own sent pick names that pick, so it does not count.
    const pv = this.pendingVoice, was = this.player && this.player.voice;
    if (pv && !pv.sent && player && player.voice !== was && !this._voiceSent.has(player.voice)) this.pendingVoice = null;
    if (player && player.voice !== was) this._voiceSent.delete(player.voice);   // its echo came: a later edit back to it is the console's
    this.standby = !!standby;
    if (this.standby) {
      // T2-B item 2: benched. No frames, no kit browsing, no ready-up -- just SITTING OUT, wherever the
      // lobby had gotten to (never armed/live: the server refuses stand_down there). Nothing already
      // written to the gun (a previous head, an armed $SIR table) is touched or re-armed by this.
      this.browse(false);
      // Restore r1 #6: benched while a restored armed or live phase waits for the gun. End it as the standby welcome does, so
      // the relink cannot resume the match for a player MC has taken off the roster.
      if (this.phase === 'idle' && (this._pendingPhase === 'armed' || this._pendingPhase === 'live')) { this._pendingPhase = null; this._endLocal('benched by MC'); }
      // S7 (T2 review): the bench clears READY. MC parks at `ready: False` (`stand_down`) and reinstates
      // at `ready: False` (`reinstate`), and this phone only ever reports its ready state from
      // `setReady` -- which refuses while benched. A flag left true therefore showed READY on the HUD
      // while MC counted the player as WAIT and held the start, with no reason shown on either screen.
      this.ready = false;
      this.player = player || this.player; this.team = team || this.team; if (roster) this.roster = roster;
      if ((this.phase === 'connected' || this.phase === 'idle') && this.bleUp) this._set('kitted');
      else if (this.phase === 'lobby') this._set('kitted');
      this._changed();
      return;
    }
    const wasOpen = this.kitOpen();
    if (catalog) this.catalog = catalog;
    if (policy) this.policy = policy;
    if (game) this.game = game;
    if (!wasOpen && this.kitOpen()) { this.briefSeen = false; this.kitLocked = false; }   // §4.6: the kit just opened — show the BRIEFING, the player taps through; A27: and last match's lock notice is retired
    if (!this.kitOpen()) this.browse(false);                   // MC went back to setting up: no browser while the kit is closed
    // A27: the lock notice belongs to the match it was raised in. It normally retires on the kit_open
    // false→true EDGE above — but an MC that never sends `kit_open:false` (and an older MC with no
    // `policy` at all) never gives that edge, so the latch survived into every later lobby and the screen
    // read "THE HOST LOCKED KITS" for ever (review 2026-09-12). A new match retires it too.
    // F634: MC re-sends `assign` on every player edit and names the match it holds (armed, live or RECAP). An assign for
    // the match this phone ended (a debrief edit, F631, or an edit between this phone's own whistle and MC's RECAP) keeps
    // its results and its match id, so the whistle's result still lands. Any other assign after an end leaves them, as it
    // always did: NEW SESSION's re-assign names no match. F632's `recap: true` is read only from an MC that names none.
    const sameMatch = typeof match_id === 'string' ? match_id === this.matchId : recap === true;
    if (this.ended && !sameMatch) this._leaveEnded('a new session from MC');
    this.player = player || this.player; this.team = team || this.team; if (roster) this.roster = roster;
    // Bench 2026-09-17: MARK ALL READY (MC's roster-wide `host_override`) marks a player ready who
    // never tapped READY UP themselves, and `setReady` is the phone's ONLY other writer of `this.ready`
    // -- so without this, MC's own count went green while the gun that never tapped stayed on WAIT.
    // One-directional on purpose: this only ever turns READY on, never off. `setReady`/standby/S7 are
    // still the sole way to CLEAR it, so F-4's "a push never un-readies" and S7's "the bench clears
    // READY" both hold exactly as pinned.
    // F634 (Fable): not on an ended phone. An edit in the window before MC's own whistle still says `ready: true` (MC
    // clears READY only at its whistle), and the next lobby must not start READY on the strength of the last match.
    if (player && player.ready && !this.ready && !this.ended) this.ready = true;
    if (team) this._checkTeamVsHead();   // B1: a mid-match re-team the head never followed must not be silent
    if (this.phase === 'connected' || this.phase === 'idle') { if (this.bleUp) this._set('kitted'); }
    this._changed();
    if (this.browsing && !this.canPick('primary') && !this.canPick('secondary') && !this.canPick('perk')) this.browse(false);   // A10: rules locked every slot while the browser was open
  }

  /** F632: leave the match-complete screen for the next match, taking this match's result with it. */
  _leaveEnded(why) {
    this.ended = false; this.endAck = false; this.matchId = null; this.start = null; this.result = null; this.resultAt = 0; this.endedAt = 0; this.kitLocked = false;
    this.log(`new match from MC (${why}) — leaving the match-complete screen`, 'lk');
  }
  _applyConfig({ config, frames, roster }, why) {
    // F632: MC's config after an end is the next match's lobby push (a phone that missed the kit opening gets no other
    // signal before the start). A relink or rehydrate re-write is not.
    const leftEnded = this.ended && why === 'config';
    if (leftEnded) this._leaveEnded('the next match\'s config');
    // T2-B item 2: a benched player is never on the roster `push_config`/`_repush_lobby_config` loop, so
    // this should not arrive at all -- guarded anyway, belt-and-braces, since "no gun frames written"
    // while sitting out is the whole point of the state.
    if (this.standby) { this.log('config ignored while benched (standby)', 'li'); return; }
    // A27/A30 (loadout.md §4.4): a host advance that lands while this player is still kitting is NOT a silent
    // screen swap. A queued pick is dropped (the kit is locked — sending it would only earn a refusal), and the
    // lobby screen leads with "THE HOST LOCKED KITS". A player who had already readied up asked for this.
    // Opus review: MC's first config push after a no-result end is the next game's lobby, not a host locking kits.
    const afterNoMatch = this._skipKitLock && why !== 'hydrate' && why !== 'relink'; if (afterNoMatch) this._skipKitLock = false;
    if (why !== 'hydrate' && why !== 'relink' && this.phase === 'kitted' && !this.ended && !leftEnded && !afterNoMatch && this.kitOpen() && (this.browsing || !this.ready)) {   // F632 review: leaving the results is not a host lock
      this._cancelPick();
      this.kitLocked = true;
      this.kitLockedFor = (config && config.config_id) || null;
      this.moment = { kind: 'kit_locked_by_host', at: this.now() };
      this.log('host locked kits while I was still kitting', 'li');
    }
    // F133: the lock notice belongs to the game it was raised for. A host who locks, never starts, and pushes
    // a NEW game spends none of the other retirements (the kit_open edge, START, match end), so the next
    // lobby still led with THE HOST LOCKED KITS. A config for another config_id retires it here.
    else if (this.kitLocked && this.kitLockedFor && config && config.config_id && config.config_id !== this.kitLockedFor) {
      this.kitLocked = false; this.kitLockedFor = null;
    }
    // Restore r1 #2: a config for another game, while a restored phase waits for the gun, replaces the match that phase was
    // saved in. Drop it, and the old match's schedule, so the relink takes the new head instead of resuming the old match
    // (`onBleConnected` reconciles a held start from LOBBY, which would hot-join the old match on the new head).
    if (this._pendingPhase && config && config.config_id && config.config_id !== (this.config && this.config.config_id)) {
      this.log(`config ${config.config_id} replaces the restored ${this._pendingPhase} phase`, 'li'); this._pendingPhase = null;
      if (this.start && this.start.config_id !== config.config_id) { this.start = null; this.spawned = false; this.alive = false; }
    }
    this.config = config || this.config;
    this.browse(false);   // the LOADOUT browser is a KITTED-phase screen; a config push ends kit-out
    this.frames = frames || this.frames; if (roster) this.roster = roster;
    this.tutorial = false; this.tutorialWeapon = null; this.tryoutArming = null; this.tryoutUnconfirmed = null;
    this._gunRestFrame = null;   // F86: a new bundle's rest is `gun.rest` until this match's first take says otherwise
    if (!this.frames || !this.frames.head) { this.log('config without frames — ignored', 'le'); return; }
    if (!this.bleUp) { this.configPending = true; this.log('config stored; gun not linked yet — head will be written on relink', 'li'); this._changed(); return; }
    this.configPending = false; this._panicked = null;
    this.headEcho = null; this.echoProof = false; this.headStartSeen = false; this.configRefused = false; this.ammoEcho = null; this.awaitingEcho = true; this.headWrittenAt = this.now(); this.configQuery = null; this._configReadback = null;
    if (this._magQuery?.why === 'config read-back') this._magQuery = null;
    this.butSinceHead = false;         // A37/F-3: a fresh head, so the next ammo frame can be its echo again
    // Playtest 2026-09-13: the head is about 51 chunked BLE writes, and the window used to run from the QUEUE
    // time, so the gun's $ALCD landed about 3 s after the node had acked `no_echo`. The window now opens when
    // the writer says the last frame went out (`headWriteDone`). A writer that returns no promise opens it at once.
    const gen = this._headGen = (this._headGen || 0) + 1;
    this.headWriteDone = false;
    const written = () => { if (gen === this._headGen && this.awaitingEcho) { this.headWriteDone = true; this.headWrittenAt = this.now(); } };
    // F636 (bench 2026-11-01): a gun that sends no zeroed `$LCD` for `$START` (one a try-out left started) still answers
    // `$WEAP,0` with its slot-0 `$ALCD`. That report proves the head when its magazine and reserve equal this head's own
    // `$WEAP,0` (t39, t40) and it came after that frame started to go out. The mark is set when the frame BEFORE `$WEAP,0`
    // is sent, because `onFrameSent` fires only after a frame's last chunk and the gun can answer sooner. A stale report
    // from the old weapon carries the old numbers.
    const w0 = weap0Spawn(this.frames.head);
    this._headWeap0 = w0 ? { mag: w0.mag, res: w0.res, sent: w0.first } : null;
    const onFrameSent = w0 ? fr => { if (gen === this._headGen && this._headWeap0 && (fr === w0.prev || fr === w0.frame)) this._headWeap0.sent = true; } : undefined;
    const w = this._writeHead(why === 'hydrate' ? 'head (rehydrate)' : 'head', onFrameSent ? { onFrameSent } : undefined);
    if (w && typeof w.then === 'function') w.then(written, written); else written();
    this.spawned = false; this.ended = false;
    if (this.phase !== 'armed' && this.phase !== 'live') this._set('lobby');
    this._changed();
  }
  /** Called by tick(): collect the head echo, then its optional `$QUERY` configuration read-back. */
  _checkEcho() {
    if (this.awaitingEcho) {
      // Still writing: wait, but not for ever. A write that never settles (a hung bridge) acks `no_echo`.
      if (!this.headWriteDone) { if (this.now() - this.headWrittenAt < HEAD_WRITE_CAP_MS) return; }
      else if (this.now() - this.headWrittenAt < ECHO_WINDOW_MS) return;
      this.awaitingEcho = false;
      const cid = this.config && this.config.config_id;
      if (!this.headEcho) { this.report('ack_config', { config_id: cid, ok: false, err: 'no_echo' }); return; }
      // F549 (field 2026-10-17): the gun answered, but no slot-0 `$ALCD` came after `$START`, so no weapon loaded (F548's
      // broken `$WEAP,0` answered only the zeroed `$LCD`). Every healthy gun that day sent the slot-0 `$ALCD`; MC must not go green.
      // Residual (F549 r2 review): a stale death `$LCD,0,0,0,0,0,0` can open `headStartSeen` early. It needs a dead gun on
      // slot 0 with no rounds AND a broken `$WEAP,0`, so it stays.
      if (!this.echoProof) { this.configRefused = true; this.log(`config not taken: the gun answered ${this.headEcho} and no slot-0 ammo report`, 'le'); this.report('ack_config', { config_id: cid, ok: false, err: 'no_config' }); this._changed(); return; }
      // Keep this independent of F264's `_queryAt`: that query classifies the following `$LCD` as a
      // cure response. This one only reads the status body and must not alter live pool/no-fire state.
      this._configReadback = { config_id: cid, gun_echo: this.ammoEcho || this.headEcho };
    }
    if (this._configReadback && this._configReadback.firstAttemptAt != null
        && this.now() - this._configReadback.firstAttemptAt >= HEAD_WRITE_CAP_MS) {
      const pending = this._configReadback; this._configReadback = null;
      if (this._magQuery?.why === 'config read-back') this._magQuery = null;
      this.report('ack_config', { config_id: pending.config_id, ok: true, gun_echo: pending.gun_echo });
    }
    if (this._configReadback && !this._magQuery && !this.configQuery
        && (this._configReadback.retryAt == null || this.now() >= this._configReadback.retryAt)) {
      const pending = this._configReadback;
      pending.firstAttemptAt ??= this.now();
      pending.retryAt = this.now() + QUERY_REPLY_MS;
      const owner = this._magQuery = { at: null, queuedAt: this.now(), why: 'config read-back' };
      const started = () => {
        if (this._magQuery !== owner || owner.at != null) return;
        owner.at = this.now();
        this.configQuery = { queued_at: owner.at, reply_at: null, ...pending };
        this._configReadback = null;
      };
      const settled = result => {
        if (this._magQuery !== owner) return;
        if (owner.at == null && (result === false || result == null)) this._magQuery = null;
        else {
          if (owner.at == null) started();
          if (this.configQuery && this.configQuery.reply_at === null) this.configQuery.reply_at = this.now();
        }
      };
      const write = this._write([QUERY_FRAME], 'config read-back', { onStart: started });
      if (write && typeof write.then === 'function') write.then(settled, settled);
      else { if (write !== false) started(); settled(write); }
    }
    if (this.configQuery
        && ((this.configQuery.reply_at !== null && this.now() - this.configQuery.reply_at > CONFIG_QUERY_MS)
          || (this.configQuery.reply_at === null && this.now() - this.configQuery.queued_at > HEAD_WRITE_CAP_MS))) {
      const q = this.configQuery; this.configQuery = null;
      if (this._magQuery?.why === 'config read-back') this._magQuery = null;
      this.report('ack_config', { config_id: q.config_id, ok: true, gun_echo: q.gun_echo });
    }
  }

  _tutorial({ frames, weapon, end }) {
    if (this.phase !== 'kitted' || !frames) return;
    if (end) {                               // host ended the try-out: quiet the gun, drop the panel
      this.tutorial = false; this.tutorialWeapon = null; this.tryoutArming = null; this.tryoutUnconfirmed = null;
      if (Array.isArray(frames) && frames.includes('$CLEAR,*')) this._headCleared = true;   // F529 review: a try-out wipes the head too
      this._write(frames, 'tutorial end');
      this._changed();
      return;
    }
    this.tutorial = true;
    this.tutorialWeapon = weapon || null;    // shown on the HUD: image + details of what's being tried
    this.tryoutSeen = null;                  // a fresh try-out always shows its panel
    // F147 (field 2026-09-12, "try-out shows EQUIPPED/READY on the send; the gun takes a few more seconds"):
    // this call is the ONE place that writes a fresh `$WEAP` table to the gun for a try-out — MC's
    // `loadout_ack` (the rack's ✓) is only the NETWORK round-trip and never waited on this. `$WEAP` has no
    // echo of its own (protocol.md), so — same family as F123 — the observable proxy is the gun's OWN next
    // ammo report on the new weapon's full clip (ammo.js `onAmmo`, mirroring how the live SWITCHING takeover
    // confirms on the next $ALCD rather than trusting the write). No clip on the row (an older/stub
    // catalog entry) arms nothing to wait for, so the ⓘ / rack read EQUIPPED at once, as before.
    // Polish-loop pass 3 (HIGH): `gunSlot` is NOT `pk.slot` — a try-out is written to gun slot 0 ALWAYS,
    // primary or secondary alike (compile.py `resolve(wid, 0)` + `$AMMO,0,…`; state.py routes every
    // weapon pick through `tryout()`), so the earlier "secondary → slot 1" guess meant the gun's own
    // $ALCD (which really does arrive on slot 0) was read as an OTHER-slot report and ignored — every
    // secondary pick timed out UNCONFIRMED even on a real gun. Derive it from the frames actually being
    // written instead of guessing: the first `$WEAP,<n>,` or `$AMMO,<n>,` frame names the true slot.
    // `baseline` is the OLD weapon's last-known magazine on THAT slot: a same-slot report that just
    // repeats it is not new information and must not pass for confirmation.
    const clip = weapon ? [weapon.clip, weapon.stats && weapon.stats.mag, weapon.mag].find(v => v != null) : null;
    const gunSlot = this._tryoutFrameSlot(frames);
    // `tab`/`kind` (HUD row identity, polish-loop pass 3 MEDIUM) ride along from the ack's placeholder when
    // there is one; an MC-pushed try-out with no phone-side pick behind it has none, so default to the
    // primary rack (the only tab an old-style host push could mean).
    const tab = (this.tryoutArming && this.tryoutArming.tab) || 'primary';
    const kind = (this.tryoutArming && this.tryoutArming.kind) || 'weapon';
    this.tryoutArming = clip != null ? { at: this.now(), clip, gunSlot, baseline: this.am.lastMag(gunSlot), tab, kind } : null;
    this.tryoutUnconfirmed = null;
    if (Array.isArray(frames) && frames.includes('$CLEAR,*')) this._headCleared = true;   // F529 review: a try-out wipes the head too
    this._write(frames, 'tutorial');
    this._changed();
  }
  /** Polish-loop pass 3: the gun-wire slot a try-out's $WEAP/$AMMO frames actually target — read from the
   *  frames themselves rather than guessed from which rack tab the pick came from (a try-out always lands
   *  in slot 0 regardless of tab; §above). The first frame naming a slot wins; frames with no slot token
   *  (`$CLEAR,*`, `$TID,1,*`, …) are skipped. Falls back to 0 — the one slot a try-out is ever written to —
   *  if somehow neither frame is present. */
  _tryoutFrameSlot(frames) {
    for (const f of (frames || [])) { const m = /^\$(?:WEAP|AMMO),(\d+),/.exec(f); if (m) return +m[1]; }
    return 0;
  }

  // ---------- A10 self-serve kitting (docs/spec/loadout.md §4) ----------
  /** §4.1: MC opens the kit only while the host is on KIT before the push. No flag (older MC) = open. */
  kitOpen() { const p = this.policy; return !p || p.kit_open !== false; }
  /** §4.6: BUILD MY KIT ▸ / BRIEFING */
  closeBriefing() { if (!this.briefSeen) { this.briefSeen = true; this._changed(); } }
  openBriefing() { if (this.briefSeen) { this.briefSeen = false; this.browse(false); this._changed(); } }
  /** The player's rights on a slot, from MC's per-player policy (never computed locally). */
  slotRule(slot) {
    const p = this.policy; if (!p) return null;
    return (slot === 'primary' || slot === 'secondary' || slot === 'perk') ? (p[slot] || null) : null;   // A14: three rules
  }
  canPick(slot) {
    const p = this.policy, r = this.slotRule(slot);
    return !!(p && p.hud_select && r && r.choice === 'player' && this.phase === 'kitted' && !this.ended && this.kitOpen());
  }
  /** A14: what a pick would knock out of the OTHER slot, or null. Easy Reload (any perk with `effects.alt_reload`) takes the
   *  ALT button, so it cannot ride with a second weapon: picking it drops the secondary; picking a secondary drops it.
   *  The HUD asks for a second tap before sending (Tony 2026-09-04: "we should warn on that"). */
  conflictFor(slot, kind, id) {
    const lo = this.loadoutView();
    const alt = row => !!(row && row.effects && row.effects.alt_reload);
    if (slot === 'perk' && kind === 'perk' && lo.secondary && alt(this.perkRow(id))) return { slot: 'secondary', id: lo.secondary.weapon_id, name: lo.secondary.name };
    if (slot === 'secondary' && kind === 'weapon' && lo.perk && alt(lo.perk)) return { slot: 'perk', id: lo.perk.perk_id, name: lo.perk.name };
    // S52: Easy Reload moved out of the perk slot into the per-player accessibility
    // override. A second weapon still owns ALT, so warn before the request goes out.
    if (slot === 'secondary' && kind === 'weapon' && lo.overrides && lo.overrides.easy_reload) {
      return { slot: 'accessibility', id: 'easy_reload', name: 'Easy Reload' };
    }
    return null;
  }
  /** A26 (S20, loadout.md §4.5): tap a row = EQUIP IT AND ARM IT for test-firing. There is no separate TRY IT
   *  any more, so every weapon tap would otherwise cost an MC round-trip and a `$WEAP` write on the gun —
   *  a player scrolling the rack with their thumb would fire off a dozen. So a weapon pick is DEBOUNCED here
   *  on the node (`PICK_DEBOUNCE_MS`): the row shows ⟳ at once, and only the LAST row tapped inside the window
   *  is sent, with `try:true`. Perks and NONE arm nothing and go straight out.
   *  `tryIt` is legacy and ignored for weapons (A26 made every weapon pick a try). Returns false if the slot isn't ours. */
  requestLoadout(slot, kind, id = null, tryIt = false) {   // eslint-disable-line no-unused-vars
    if (!this.canPick(slot)) { this.log(`pick refused locally: ${slot} is not player-choice`, 'le'); return false; }
    if (slot === 'primary' && kind !== 'weapon') return false;
    if (slot === 'secondary' && kind !== 'weapon' && kind !== 'none') return false;   // A14: perks have their own slot
    if (slot === 'perk' && kind !== 'perk' && kind !== 'none') return false;
    if (kind === 'none' && slot === 'primary') return false;
    // The debounce is ONE slot wide, and `pendingPick` moves with it. So a PRIMARY tap followed inside the
    // 400 ms window by a SECONDARY tap — or by a perk NONE, which sends immediately and nulls `_pickDue` on
    // the way past — used to DESTROY the first pick: nothing reached MC, nothing logged, and the player's
    // ⟳ row quietly became somebody else's ✓ (review 2026-09-12). The window exists to stop a thumb spamming
    // ONE rack; a pick in a DIFFERENT slot is the player having moved on, so it commits the old one first.
    if (this._pickDue && this._pickDue.slot !== slot) this._flushPick('slot switch');
    this.pendingPick = { slot, kind, id: kind === 'none' ? null : id, at: this.now() };
    this.loadoutAck = null;
    if (kind === 'weapon') this._pickDue = { slot, kind, id, at: this.now(), try: true };   // A26: coalesce; tick()/_flushPick sends it
    else { this._pickDue = null; this._sendPick({ slot, kind, id }); }
    this._changed(); return true;
  }
  /** The wire form of one pick (contracts §5 `loadout_request`). */
  _sendPick(p) {
    const body = { player_id: this.player && this.player.player_id, slot: p.slot, kind: p.kind };
    if (p.kind !== 'none') body.id = p.id;
    if (p.try && p.kind === 'weapon') body.try = true;
    this.report('loadout_request', body);
  }
  /** Send whatever pick is sitting in the debounce window, now. Called by tick() when the window elapses, and
   *  eagerly by anything that COMMITS the kit (closing the browser, readying up) so a pick is never dropped. */
  _flushPick(why) {
    const p = this._pickDue; if (!p) return false;
    this._pickDue = null;
    this.log(`pick sent (${why}): ${p.slot} ${p.kind} ${p.id || ''}`, 'lk');
    this._sendPick(p);
    this._changed(); return true;
  }
  /** A26: drop a queued pick that will never be sent (the kit locked under it). */
  _cancelPick() { this._pickDue = null; this.pendingPick = null; }
  /** A26: the HUD's way to commit a queued pick without closing the browser — switching the PRIMARY /
   *  SECONDARY / PERK tab leaves that rack behind, so the pick sitting in its window goes now. */
  commitPick(why = 'commit') { return this._flushPick(why); }
  browse(open) {
    open = !!open;
    if (this.browsing === open) return;
    if (!open) { this._flushPick('browser closed'); this.dismissTryout(); }   // A26: leaving the browser commits the last pick and retires the try-out panel (the gun stays armed — §4.5)
    this.browsing = open;
    this.report('loadout_browse', { player_id: this.player && this.player.player_id, open });
    this._changed();
  }
  // ---------- Tony 2026-11-22: the player's VOICE, picked on the KIT screen ----------
  /** The personas MC offers (`assign.catalog.voices`, `[{id, name}]`). Empty from an MC older than the picker: no VOICE row. */
  voiceList() { const c = this.catalog; return (c && Array.isArray(c.voices)) ? c.voices.filter(v => v && v.id) : []; }
  /** The voice the KIT screen shows: the pick in flight, else the one MC holds. */
  shownVoice() { return (this.pendingVoice && this.pendingVoice.id) || (this.player && this.player.voice) || null; }
  /** Same window as a loadout pick (KITTED, kit open, not benched). The voice is not a loadout rule, so `hud_select` does not gate it. */
  canPickVoice() { return !!(this.player && this.voiceList().length && this.phase === 'kitted' && !this.ended && !this.standby && this.kitOpen()); }
  /** Pick a voice. The row changes at once; MC hears only the last pick inside VOICE_DEBOUNCE_MS, sets `Player.voice`
   *  and plays one random spawn or kill line of it on the gun at the game's volume. The same voice again plays another line. */
  requestVoice(id) {
    if (!this.canPickVoice() || !this.voiceList().some(v => v.id === id)) return false;
    this.pendingVoice = { id, at: this.now(), sent: false };
    this.voiceAck = null;
    this._changed(); return true;
  }
  /** Step the voice left (-1) or right (+1) through MC's list, wrapping at the ends. */
  stepVoice(dir) {
    const list = this.voiceList(); if (!list.length) return false;
    const i = list.findIndex(v => v.id === this.shownVoice());
    const j = i < 0 ? (dir > 0 ? 0 : list.length - 1) : (i + (dir > 0 ? 1 : -1) + list.length) % list.length;
    return this.requestVoice(list[j].id);
  }
  _flushVoice() {
    const v = this.pendingVoice; if (!v) return;
    if (!this.canPickVoice()) { this.pendingVoice = null; this._changed(); return; }   // the kit closed inside the window
    v.sent = true; v.at = this.now();   // the ack timeout runs from the send
    if (v.id !== (this.player && this.player.voice)) this._voiceSent.add(v.id);   // a hear-again of the held voice gets no assign
    v.req = this._voiceReq = (this._voiceReq || 0) + 1;
    this.report('loadout_request', { player_id: this.player && this.player.player_id, slot: 'voice', kind: 'voice', id: v.id, req: v.req });
  }
  _loadoutAck({ slot, ok, reason, dropped, loadout, id, req }) {
    if (slot === 'voice') {
      // An ack for an older pick keeps a newer one on screen: one still in the window, or one sent after it. MC echoes
      // the request's `req` (and its `id`); the counter also tells two requests for the same voice apart.
      const pv = this.pendingVoice;
      const mine = (req == null || req === pv?.req) && (id == null || id === pv?.id);   // both: `req` restarts with the app
      if (!ok && id != null) this._voiceSent.delete(id);   // refused: no assign will carry it
      if (pv && !mine) { this._changed(); return; }   // an older request's verdict is not the one on screen
      if (pv && pv.sent) this.pendingVoice = null;
      this.voiceAck = { ok: !!ok, reason: reason || null, t: this.now() };
      if (!ok) this.log(`voice pick refused: ${reason || ''}`, 'le');
      this._changed(); return;
    }
    if (loadout && this.player) {
      // Older MCs omit accessibility overrides from slot-scoped echoes. Keep the
      // current override unless the echo explicitly supplies a replacement.
      const prior = this.player.loadout || {};
      this.player.loadout = {
        ...prior,
        ...loadout,
        overrides: loadout.overrides === undefined ? prior.overrides : loadout.overrides,
      };
    }   // MC's echo is the truth (applies on ok AND on a reject → reverts the optimistic row)
    // The ack names its SLOT, and only a pending pick for THAT slot is the one it answers. Clearing blind
    // let a perk ack retire a queued weapon's ⟳ (two slots can be in flight at once since the slot-switch
    // flush above), and stamped the ack's `key` from the wrong row — so a later refusal marked nothing and
    // the browser showed an equipped weapon MC had rejected (review 2026-09-12).
    const pk = this.pendingPick, mine = !!(pk && pk.slot === slot);
    this.loadoutAck = { slot, ok: !!ok, reason: reason || null, dropped: dropped || null, t: this.now(), key: mine ? (pk.kind === 'none' ? 'none' : `${pk.kind}:${pk.id}`) : null };   // A14: `dropped` = the other slot this pick knocked out
    if (dropped) this.log(`pick ${slot} dropped ${dropped.slot} ${dropped.id}: ${reason || ''}`, 'lk');
    if (mine) this.pendingPick = null;
    // F147/polish-loop pass 2: MC's ack lands BEFORE the `tutorial` message that actually writes the gun —
    // a real gap of up to ~250 ms during which the rack used to read a plain EQUIPPED (`tryoutArming` was
    // still null). Arm a PLACEHOLDER right here so SWITCHING… covers the whole gap, not just its tail;
    // `_tutorial` below fills in the real clip (and derives `gunSlot` from the actual frames, since the
    // placeholder cannot know it yet). `tab`/`kind` are carried purely for hud.js identity (polish-loop
    // pass 3): which RACK ROW this belongs to, so it is never confused with the gun-wire slot the ammo
    // confirmation itself keys on (pass 3: a try-out is ALWAYS written to gun slot 0 — compile.py's
    // `resolve(wid, 0)` — regardless of which rack tab the pick came from, so `gunSlot` can never tell a
    // primary pick from a secondary one; that is what `tab` is for).
    if (ok && mine && pk && pk.kind === 'weapon') { this.tryoutArming = { at: this.now(), clip: null, gunSlot: 0, tab: pk.slot, kind: pk.kind }; this.tryoutUnconfirmed = null; }
    this._changed();
  }
  /** DONE on the try-out panel: hide it (the gun stays armed until MC ends the try-out or the player readies). */
  dismissTryout() { if (this.tutorial && this.tutorialWeapon) { this.tryoutSeen = this.tutorialWeapon.weapon_id; this._changed(); } }
  /** Structured loadout for the HUD: catalog rows (or id-only stubs when the catalog hasn't arrived). */
  loadoutView() {
    const lo = (this.player && this.player.loadout) || {};
    const ws = lo.weapons || [];
    const stub = id => ({ weapon_id: id, name: String(id).replace(/_/g, ' ') });
    const wrow = id => ({ kind: 'weapon', ...(this.weaponRow(id) || stub(id)) });
    const primary = ws[0] ? wrow(ws[0].weapon_id) : null;
    const secondary = ws[1] ? wrow(ws[1].weapon_id) : null;
    // A14: the perk is its own slot beside the weapons
    const perk = lo.perk ? { kind: 'perk', ...(this.perkRow(lo.perk) || { perk_id: lo.perk, name: String(lo.perk).replace(/_/g, ' '), effects: {} }) } : null;
    return { primary, secondary, perk, overrides: lo.overrides ? { ...lo.overrides } : undefined };
  }

  // F-4 (2026-09-13): a config push moves this player to 'lobby' whether or not they had readied up
  // yet (`_applyConfig` below never gates on `ready`), and until now `setReady` refused everywhere but
  // 'kitted' — a player whose kit-out window closed before they tapped READY UP (a host push that
  // landed mid-kit, or a re-push after an edit) had no way to ever ready for this match. The lobby
  // screen may ready up too, but ONLY once the kit is actually closed (`!this.kitOpen()` — the same
  // flag `_applyConfig`/`_assign` already read, set false by MC's own `_sync_kit_open` around a push):
  // while the kit is still open a phone belongs in 'kitted', and this stays a plain refusal there.
  setReady(ready) {
    // T2 INTEGRATION (A38 x A39, 2026-09-13): the two lanes met here. A38 parks a benched player in a
    // KITTED-shaped state, and F-4 above opened `setReady` to 'lobby' as well -- between them, BOTH of
    // the phases a benched phone can be sitting in now pass the test below. A38's own promise is "no
    // frames, no kit browsing, NO READY-UP", and the HUD honours it by never drawing the button; this
    // is the state machine honouring it, so a stale button, a restored `standby` that re-derived to
    // 'lobby' on relink, or a harness tap cannot ready a player MC has taken off the roster.
    if (this.standby) { this.log('cannot ready: you are on standby', 'le'); return false; }
    if (this.phase !== 'kitted' && !(this.phase === 'lobby' && !this.kitOpen())) return false;
    if (ready && !this.isSynced()) { this.log('cannot ready: clock not synced', 'le'); return false; }
    this.ready = !!ready;
    if (this.ready && this.pendingVoice && !this.pendingVoice.sent) this._flushVoice();   // A91: READY UP commits a voice pick still in its window
    if (this.ready) { this._flushPick('ready up'); this.browse(false); }   // READY UP commits the kit — a pick still inside the A26 debounce goes now, then the browser closes (loadout.md §4.5)
    this.report('ready', { player_id: this.player && this.player.player_id, ready: this.ready });
    this._changed(); return true;
  }

  // ---------- start (M-START) ----------
  startAt(body) {
    // A40 (T2 review S2): a benched phone refuses the start outright. It still HOLDS the frames it took
    // before the bench, so `config_id` matches and every other guard below would have waved it through:
    // armed, then live, and the gun SPAWNS at T-0 -- for a player MC has taken off the roster and out of
    // the scorer. MC no longer sends one (the start is addressed now, not broadcast); this is the node's
    // own half of it, because a stale in-flight start, a re-hydrated schedule or a harness call must not
    // get through either. `_assign`/`_applyConfig`/`setReady` all already guard; this was the gap.
    if (this.standby) { this.log('start ignored: you are on standby', 'li'); return { ok: false, reason: 'standby' }; }
    this.browse(false);
    if (!body || !body.go_live_t) return { ok: false, reason: 'bad_start' };
    if (body.match_id && this.endedMatches.includes(body.match_id)) { this.log('start for an already-ended match — ignored', 'li'); return { ok: false, reason: 'match_ended' }; }
    // Review round 2 L5: the seq gate holds within ONE MC session. MC mints the welcome's session id per process, and `start_seq`
    // restarts at 0 in a new process, so B at seq 1 from a new MC is not older than A at seq 3. Within a session seq never goes
    // back (a resume takes the max), so no stale in-flight start can come from another one. With no session to compare (no
    // transport) the gate holds. Restore r1 #3: a held start with no tag (saved before this change) is another session's.
    const cur = this.sessionOf() || null, sameSession = !(this.start && cur && this.start.session !== cur);
    if (this.start && sameSession && body.seq != null && this.start.seq != null && body.seq < this.start.seq) return { ok: false, reason: 'stale_seq' };
    if (this.start && body.seq === this.start.seq && body.match_id === this.start.match_id) { this._headBack(); return { ok: true, state: this.phase, reason: 'noop' }; }   // F529 review: a re-send retries a failed head
    // L5: the panic guard is NOT gated on the session. It is keyed on the match id, which MC mints at random per match, so a new
    // MC process cannot hit it, and a resumed MC (a new session id) re-delivers the same panicked schedule, which must still be refused.
    if (this._panicked && body.match_id === this._panicked.match_id && (body.seq == null || this._panicked.seq == null || body.seq <= this._panicked.seq)) { this.log('start for a schedule I panicked out of — ignored (needs a newer seq)', 'li'); return { ok: false, reason: 'panicked' }; }
    this._panicked = null;
    if (this.config && body.config_id && body.config_id !== this.config.config_id) { this.log('start for a config I do not hold', 'le'); return { ok: false, reason: 'stale_config' }; }
    this.start = { match_id: body.match_id, go_live_t: body.go_live_t, config_id: body.config_id, seq: body.seq, countdown_s: body.countdown_s, ...(cur ? { session: cur } : {}) };   // L5: `session` persists with `start`
    this._prevRem = null;               // fresh schedule: runway cue edges re-arm
    const newMatch = body.match_id !== this.matchId;
    // a new match: last match's K/A/board and RESULT must not show on the first DOWN, and its spawn-kill
    // escalation must not carry into this one (review finding, 2026-09-19: a re-sent start for the SAME
    // match -- a bumped seq, a resumed schedule -- must never reset a down-warning level already earned)
    if (newMatch) { this.score = null; this.scoreAt = null; this.result = null; this.resultAt = 0; this.endedAt = 0; this._downWarn = 1; this._timedLifeAt = null; this._gunProbe = null; this._gunProbeRetryAt = 0; this._gunRecovery = null; this.gunLocked = null; }
    this.matchId = body.match_id; this.cuesFired = new Set(); this.ended = false;
    if (newMatch) { this._abortedMatch = null; this._noMatchEnd = null; this._rcAgain = false; this._rcPools = null; }   // F529 review: these ids belong to the match they named
    this._headRetries = 0; this._headHealTries = 0; this._healPools = null; this._spawnEchoHeals = 0;   // F529 review: a fresh start gets its own head retries
    // F529 HIGH (bench 2026-10-16): the last end or panic `$CLEAR`ed the gun, and a next match on the SAME config gets no
    // config push, so the phone armed on a head the gun no longer held: hits latched and the pools never moved. Write the
    // head again before arming (`_headBack`).
    this._headBack();
    if (newMatch) { this.shots = 0; this.deaths = 0; this._pendingPhase = null; }   // Welcome review r1: a restored phase is the OLD match's; Engine review Lows #16: the same match with a newer seq is an update, so its counters stay
    this._resyncRevive = false;
    this._cure = null; this._queryAt = 0; this._magQuery = null; this._cureLife = null; this._cureAt = 0; this._pollAt = 0; this._probedLife = null; this.cure = null; this._poolCheck = null; this._poolRepair = null; this.poolWrong = null;   // F341   // F264: a new match owes the last one's gun nothing
    this.kitLocked = false;             // A27: the lock notice is spent the moment the countdown starts — it must never lead the NEXT lobby
    // A NEW match supersedes any in-flight reconnect resync of the OLD one. Without this the resync
    // stays set, the T-0 spawn (guarded on `!this.resync`) never runs, and the gun sits alive-with-0-hp
    // until the player pulls the trigger (bench 2026-09-04, S7). Clear it so the new match spawns clean.
    if (this.resync) { this.log('new match — clearing the old resync so it spawns clean', 'li'); this.resync = null; }
    if (this.rc.active && newMatch) { this.log('new match — clearing the in-flight rejoin reconcile', 'li'); this.rc.clear(); }   // #16: an update to the same match lets the window run out and re-arm
    this._spawnCheck = null;   // F416 r3: the old match's check is not this match's news
    // A new match must SPAWN even if the node is already `live` from a rejoin of the OLD match. Without
    // this reset, startAt skipped re-arming from `live` and resumeSchedule returned `live` early — the
    // T-0 spawn never ran and the gun sat alive-with-0-hp (bench 2026-09-04, S7, on hardware). Drop the
    // stale live/down state so the new match re-arms → spawns.
    if (newMatch) { this.spawned = false; this.alive = false; this.deadAt = 0; this.killedBy = null; this.downReason = null; this._resetHill(); this.callout = null; this._irKillOpen = []; this._mcKillOpen = []; this._downByOpen = []; this._ann.clear(); this._gun.clear(); this.card = null; this._lanes = null; }   // game 2 must not inherit game 1's owner, tally, warnings or kill-confirm race
    this._turned = false;               // last match's infection flip must not score this one as "turned" (polish 2026-09-04)
    if (this.phase === 'lobby' || this.phase === 'kitted' || this.phase === 'armed' || (newMatch && this.phase === 'live')) this._set('armed');
    this._save();
    return this.resumeSchedule();
  }

  /** E1/E5/E9: reconcile the persisted schedule against synced time (never spawn a possibly-live gun blindly). */
  resumeSchedule() {
    if (!this.start) return { ok: false, reason: 'no_schedule' };
    // No gun linked: leave the phase alone (IDLE keeps its SET MY GUN screen); onBleConnected re-derives it.
    if (!this.bleUp) return { ok: false, reason: 'gun_not_linked' };
    const now = this.now(), T = this.goLiveT;
    if (this.phase === 'live') return { ok: true, state: 'live' };
    if (now < T) { if (this.phase !== 'armed') this._set('armed'); return { ok: true, state: 'armed' }; }
    if (this.endT && now >= this.endT) { this.log('match already over on resume', 'li'); this._endLocal('expired-on-resume'); return { ok: false, reason: 'match_over' }; }
    if (this.spawned) { this._set('live'); return { ok: true, state: 'live' }; }
    // T-0 passed and we never spawned: grace / hot-join (E5).
    const late = now - T;
    this.log(late <= C.LATE_ARM_GRACE_MS ? `late spawn (+${late} ms, grace)` : `hot-join (+${Math.round(late / 1000)} s)`, 'lk');
    this._spawn(late <= C.LATE_ARM_GRACE_MS);
    return { ok: true, state: 'live', reason: late <= C.LATE_ARM_GRACE_MS ? 'grace' : 'hot_join' };
  }

  /** A11.6 headset: write a [frame, hold_s] sequence to the headset (frames.headset.*), each step after
   *  the previous one's hold. A newer sequence supersedes an older one: a hit flash that lands while the
   *  start flash is still running simply takes over (the last frame written wins on the hardware). */
  _headset(seq, why) {
    if (!seq || !seq.length) return;
    // F68 × A11.6/A47: the strip has ONE owner at a time, and it is whoever last painted it deliberately.
    // A spawn/revive flash, a hit flash, an event burst, a role change and the operator's FORCE RESPAWN all
    // come through here, so stamping the repaint clock here makes `_teamRepaintTick` a BACKSTOP: it only
    // runs when nothing else has painted the headset for TEAM_REPAINT_MS. The two can then never fight on a
    // 5 s beat, and the repaint still recovers a strip that a native near-miss flash darkened.
    if (this.phase === 'live') this._lastTeamRepaintAt = this.now();
    const gen = (this._hsGen = (this._hsGen || 0) + 1);
    const lg = (this._lightGen = this._lightGen || 0);   // teardown snapshot: a delayed step checks this too, alongside `gen`'s supersession check
    let t = 0;
    for (const step of seq) {
      const frame = step[0], hold = Math.max(0, Math.round((step[1] || 0) * 1000));
      if (t === 0) this._write([frame], `headset ${why}`);
      else this.delay(t, () => { if (this._hsGen === gen && this._lightGen === lg) this._write([frame], `headset ${why}`); });
      t += hold;
    }
  }
  /** A11.7: take the gun body `after_spawn_s` after a spawn/revive: blank (stops the firmware breathing), then the
   *  rest frame. Inside the spawn burst the blank does not take -- the spawn animation re-enables the breathing
   *  (bench ladder 2026-09-04: +1.0 s and +1.5 s breathing, +2.0 s solid; 2.5 s shipped). Cancelled by a death or
   *  another spawn before it fires. */
  _gunTake(burst = null) {
    const g = this.frames && this.frames.gun;
    this._gunTaken = false; this._gunBand = null;
    // A16: a fresh life starts with no readout — any hold from the last life is dead the moment `_gunTaken`
    // drops false (the tick-poll below is gated on it), but null the frame too so a reload glance before
    // the take completes has nothing stale to show.
    this._readoutFrame = null; this._readoutHoldActive = false; this._readoutLastWriteAt = null; this._readoutLastPool = null;
    // A16.3: a revive cancels any drop/gain animation from the last life outright (bar-spec: "Cancel
    // everything ... on revive") -- bump `_roGen` so a stray scheduled step from the old life cannot land.
    this._roGen = (this._roGen || 0) + 1; this._roLevel = null; this._roPool = null; this._roAnimating = false; this._roBlinkAt = 0; this._roBlinkOn = false;
    // ⚠ The PER-POOL map must be cleared too, not just `_roLevel`. Missing this made the "a life's first
    // paint animates from FULL" rule silently apply to the first life only: from life 2 on, any pool hit in
    // the PREVIOUS life still had an entry here, so its next drop animated from wherever it ended last life.
    // `stage.py` clears and reseeds at spawn, so the bench would have looked right while the phone did not --
    // the exact failure this map was added to fix, reintroduced in the other direction. Caught in the polish
    // loop's final pass, 2026-09-07, by replaying a second life rather than by reading the code.
    this._roLevels = {}; this._roLastStartAt = null;
    if (!g || !Array.isArray(g.take) || !g.take.length) return;
    // F86: `gun.take` was compiled for the ARMING team. After an infection flip this gun is on another
    // team, and taking it with the old frames painted the old colour back over a body the firmware had
    // just moved -- so the take is looked up by the team we are on NOW when MC shipped one for it.
    const flipTake = this.frames.team_flip_take && this.teamTid != null && this.frames.team_flip_take[String(this.teamTid)];
    const take = (Array.isArray(flipTake) && flipTake.length) ? flipTake : g.take;
    const rest = take === g.take ? g.rest : take[take.length - 1];
    this._gunRestFrame = rest;   // the readout's revert-to-rest (below) must paint THIS team's rest, not the arming team's
    const life = (this._gunLife = (this._gunLife || 0) + 1);
    const lg = (this._lightGen = this._lightGen || 0);   // teardown snapshot: a blank+paint must not land after _endLocal/panic writes $CLEAR/$SP,99
    const run = () => this.delay(Math.round((g.after_spawn_s || 2.5) * 1000), () => {
      if (life !== this._gunLife || this._lightGen !== lg || !this.alive) return;
      this._write(take, 'gun take'); this._gunTaken = true; this._gunBand = rest; this._readoutFrame = rest;   // A16: the strip now shows `rest` — dark until a pool change paints a band
    });
    // F493 (review round 2): a revive burst still queued behind the scream carries the take, which `_lifeBurstSent` runs
    // from the burst's send. Timed from here, it landed about 1.3 s after `$SPAWN`, inside the spawn animation's
    // breathing that overwrites a take sooner than +2.0 s (the bench ladder above).
    if (burst) burst.take = { run, life: this._lifeSeq, lg }; else run();
  }
  /** F113 (2026-09-11) — blank the gun strip at death, overturning A16 §5's "no gun write here".
   *
   *  A16 §5 left the strip wherever the native hit flash put it, on the assumption that that was somewhere
   *  sensible. The field killed the assumption: "killed with sniper rifle, 2 shots. it took down to 1 led of
   *  purple and then dead. while dead it stayed at 1 purple." A fast kill lands DEATH in the middle of the
   *  drop animation, A16.3 cancels the animation outright, nothing is written after it — so the strip freezes
   *  at a partial level and reads as "a sliver of health left" for the whole death. The bigger the damage per
   *  shot the worse it looks, which is why a sniper shows it and a 13-hit rifle mostly does not.
   *
   *  ONE frame, the same `$GLED,,,,5,,,*` blank `gun.take` already opens with (led-language.md §3.2; gate 5
   *  applies empty colour tokens = OFF, and it is also what stops the firmware breathing). NOT `$HLED` —
   *  the A16 hard rule that `$HLED,,6` is never sent in play is untouched here, and nothing on the HEADSET is
   *  written at death at all, so the firmware's own out-flash still runs (that is the whole point of §3.2).
   *  The repaint on the way back is `_gunTake`'s, unchanged: blank + rest, `after_spawn_s` after `$SPAWN`.
   *
   *  A game whose gun is `in_play: 'native'` ships no frames and no blank: the strip was never ours, so it is
   *  not ours to turn off either. */
  _gunBlankOnDeath() {
    const g = this.frames && this.frames.gun;
    if (!g || !g.blank) return;
    this._gunTaken = false; this._gunBand = null;   // nothing is painted any more; a later rest paint must not be suppressed as a no-op
    this._write([g.blank], 'gun blank (down)');
  }
  /** A11.7: the gun body's resting frame when the game owns it (frames.gun; absent = firmware breathing).
   *  team/dark: a fixed frame; health: the band for the current hp (bands highest-first, [fraction, frame]). */
  _gunRest() {
    const g = this.frames && this.frames.gun; if (!g || !g.rest) return null;
    if (g.in_play !== 'health' || !Array.isArray(g.bands) || !g.bands.length) return g.rest;
    const frac = this.maxHp > 0 ? this.hp / this.maxHp : 1;
    const band = g.bands.find(b => frac > b[0]) || g.bands[g.bands.length - 1];
    return band[1];
  }
  /** A16 §3.1/§5: on every `$HP`, repaint the transient pool readout for the innermost pool that moved
   *  (or, when the bundle has no `gun.readout`, fall back unchanged to the pre-A16 `gun.bands` health-only
   *  paint). Replaces `_gunHealthPaint` as the one entry point `_onHp` calls. */
  _gunPoolPaint(movedPool) {
    const g = this.frames && this.frames.gun; if (!g) return;
    if (g.readout && Array.isArray(g.readout.pools) && g.readout.pools.length) { if (movedPool) this._gunReadoutPaint(movedPool); return; }
    // legacy path (readout absent): unchanged health-band behaviour, keyed off health only
    if (g.in_play !== 'health' || !Array.isArray(g.bands) || !g.bands.length || !this._gunTaken) return;
    if (this.phase !== 'live' || !this.alive || !this.spawned) return;
    const f = this._gunRest(); if (!f || f === this._gunBand) return;
    this._gunBand = f; this._write([f], 'gun health hp');
  }
  /** A16 §5: the current band for one `gun.readout.pools[]` entry — highest band whose fraction the
   *  pool's level/max exceeds (bands ordered highest-first, same `frac > threshold` rule as `_gunRest`). */
  _readoutBand(entry) {
    const level = entry.pool === 'health' ? this.hp : entry.pool === 'armor' ? this.armor : this.shield;
    const max = this._readoutMax(entry);
    const frac = max > 0 ? level / max : 0;
    const bands = entry.bands || [];
    return bands.find(b => frac > b[0]) || bands[bands.length - 1] || null;
  }
  /** A16.3 (bar-spec 2026-09-07): the 7-level (0-6) reading for one `gun.readout.pools[]` entry that
   *  carries `levels` — `round(fraction * 6)` clamped to [0,6], floor-clamped to 1 while the pool has
   *  anything left so "1 HP" and "dead" never render the same (poolgauge._segments' rule, extended). */
  _readoutLevel(entry) {
    const value = entry.pool === 'health' ? this.hp : entry.pool === 'armor' ? this.armor : this.shield;
    const max = this._readoutMax(entry);
    const frac = max > 0 ? value / max : 0;
    let level = Math.max(0, Math.min(6, Math.round(frac * 6)));
    if (level === 0 && value > 0) level = 1;
    return level;
  }
  /** A56 (Tony, 2026-09-24): the maximum one readout entry measures against. While an overshield is held,
   *  the shield entry's maximum is the preset's max PLUS the overshield, so the gun shows shield + overshield
   *  as ONE teal pool that drains visibly (the phone HUD shows the overshield as its own layer; see
   *  led-language.md §5). On a no-shield preset (max 0) the overshield alone is that pool. Mirrors
   *  `stage.py`'s `_readout_max`. */
  _readoutMax(entry) {
    const max = entry.max > 0 ? entry.max : 0;
    const o = entry.pool === 'shield' && this.pu.overshield;
    return o && o.amount > 0 ? max + o.amount : max;
  }
  /** A16.5: the node's own view of its pools, keyed the way `handoverPool` expects. Mirrors
   *  `stage.py`'s `_pool_values`. */
  _poolValues() { return { shield: this.shield, armor: this.armor, health: this.hp }; }
  /** A16.5: names of every pool the bundle configured a readout for (`bands` or `levels`, either shape) --
   *  `handoverPool` only hands over to a pool the current loadout actually has. Mirrors `stage.py`'s
   *  `_readout_configured`. */
  _readoutConfiguredPools() {
    const readout = this.frames && this.frames.gun && this.frames.gun.readout;
    return (readout && Array.isArray(readout.pools) ? readout.pools : []).map(p => p.pool);
  }
  /** A16 §3.1: write the moved pool's band ONLY if it differs from the frame currently on the strip.
   *  Restarts the hold on every real change; a change that would repaint within READOUT_COALESCE_MS of the
   *  last WRITE is dropped (never queued, same shape as `_pain`'s PAIN_GAP_MS) but still restarts the hold,
   *  so a flurry of hits holds the last-shown band rather than flickering through several. The hold itself
   *  is tick()-polled (`_gunReadoutTick`), not `this.delay`, because later changes must be able to restart
   *  it — a one-shot delayed callback cannot be un-scheduled. */
  _gunReadoutPaint(pool) {
    if (this.phase !== 'live' || !this.alive || !this.spawned || !this._gunTaken) return;
    // F349: no readout animation while a recharge runs: each grant's step and blink sat in the BLE queue in front of
    // SHIELDS ONLINE. The grant that fills the pool ends the recharge first (`_shieldCharged`), so full is painted.
    if (pool === 'shield' && this._shieldRegen) return;
    const g = this.frames.gun, readout = g.readout;
    const entry = readout.pools.find(p => p.pool === pool); if (!entry) return;
    // A16.3: a `levels` entry (the 7-level bar + drop/gain animation) is a completely separate path; a
    // `bands` entry (below) is untouched by any of this — the graceful-degradation contract in full.
    if (Array.isArray(entry.levels) && entry.levels.length === 7) { this._gunReadoutPaintLevels(readout, entry, pool); return; }
    if (!Array.isArray(entry.bands) || !entry.bands.length) return;
    const band = this._readoutBand(entry); if (!band) return;
    this._readoutLastPool = pool;   // A16: which pool a reload should glance -- the one that most recently actually moved, not a fresh "is it below max" guess (shield defaults to 0 and would always look "damaged")
    const frame = band[1];
    if (frame === this._readoutFrame) return;   // no visible change — nothing to write, hold left alone
    const now = this.now(), holdMs = Math.max(0, Math.round((readout.hold_s != null ? readout.hold_s : READOUT_HOLD_S) * 1000));
    if (this._readoutLastWriteAt != null && now - this._readoutLastWriteAt < READOUT_COALESCE_MS) {
      this._readoutHoldStartAt = now; this._readoutHoldMs = holdMs; this._readoutHoldActive = true;   // coalesced: restart the hold, drop the write
      return;
    }
    this._write([frame], `readout ${pool}`);
    this._readoutFrame = frame; this._readoutLastWriteAt = now;
    this._readoutHoldStartAt = now; this._readoutHoldMs = holdMs; this._readoutHoldActive = true;
  }
  /** A16.3 (bar-spec 2026-09-07): entry point for a `levels`-table pool. Skips a true no-op (same pool,
   *  same level, already displayed — covers a partial level mid-blink too, since `_roLevel` names the
   *  level, not the current half of its blink); otherwise (re)starts the drop/gain animation from whatever
   *  level is CURRENTLY on the strip. A change mid-animation lands here again and restarts it from there —
   *  never queued, never a second one running (bar-spec: "cancels it and restarts from the currently
   *  displayed level"). First paint of a life (`_roLevel` still null) has no "from" to drop out of, so it
   *  settles straight onto the target level with no animation. */
  _gunReadoutPaintLevels(readout, entry, pool) {
    const level = this._readoutLevel(entry);
    this._readoutLastPool = pool;
    // A16.3 polish (2026-09-07): the "from" level is tracked PER POOL. It used to be one shared
    // `_roLevel`, so if the strip had last shown a different pool (shield at 4, say) and a later hit
    // finally broke into health, health animated from SHIELD's level -- a wrong-sized drop, or none at
    // all when the numbers happened to match. `stage.py` already kept a per-pool map, so the bench would
    // have looked right while the phone players actually use did not.
    this._roLevels = this._roLevels || {};
    const shown = this._roPool === pool ? this._roLevel : this._roLevels[pool];
    if (this._roPool === pool && this._roLevel === level) return;
    // Photosensitivity: every retrigger replays a dark->lit transition, and the ceiling is 3 light-ups in
    // any one second (poolgauge's own "looks like it's having a seizure" warning). Under automatic fire a
    // level can change several times a second, so coalesce: inside the window, retarget WITHOUT replaying
    // the lead + all-off blink -- step straight to the new level from where the strip already is.
    const now = this.now();
    const rapid = this._roLastStartAt != null && (now - this._roLastStartAt) < (readout.min_gap_ms != null ? readout.min_gap_ms : READOUT_MIN_GAP_MS);
    this._roLastStartAt = now;
    // A16.3 (polish 2026-09-07): on a life's FIRST paint for a pool there is no `_roLevel` yet. Settling
    // straight in would mean the first hit of EVERY life has no drop animation -- health and armour start
    // full, so that is the commonest case there is, and it is exactly the moment the animation is for
    // ("show current health in one blink then show it dropping" -- Tony). It also made the bench stage lie:
    // stage.py seeds its own per-pool state at spawn and DID animate here, so the operator would have been
    // shown a sequence the phone never plays. Animate from the pool's FULL level instead (the level it was
    // sitting at, undisplayed, before this change), which is what the stage does.
    const from = shown != null ? shown : this._readoutFullLevel(entry, pool);
    this._readoutAnimStart(readout, entry, pool, from, level, rapid);
  }
  /** A16.3: the level a pool sits at when a life starts, used as the "from" for its first animation.
   *  Health and armour spawn FULL (top level); shield spawns EMPTY on real hardware (it is IR-granted
   *  only, P16 -- and F41: the fake tagger wrongly reports 70 there, so do not infer this from telemetry). */
  _readoutFullLevel(entry, pool) {
    const top = Array.isArray(entry.levels) ? entry.levels.length - 1 : 0;
    return pool === 'shield' ? 0 : top;
  }
  /** A16.3: drive the lead/blink-gap/step-down/settle sequence (or, for a GAIN, straight into stepping
   *  with no lead/gap) from `from` to `to` on `entry`. Every scheduled step is gated on a fresh `_roGen`
   *  (bumped here, exactly the `_hsGen` pattern) so a later change, a death or a revive invalidates it —
   *  see the explicit bumps in `_death`/`_gunTake` — plus `_lightGen`, shared with every other delayed
   *  light write, for the teardown case (end/panic/BLE drop). Writes only frames the bundle supplied
   *  (`entry.levels[l][0/1]`); it never composes a `$GLED` itself (A4.2). */
  _readoutAnimStart(readout, entry, pool, from, to, rapid) {
    const gen = (this._roGen = (this._roGen || 0) + 1);
    const lg = (this._lightGen = this._lightGen || 0);
    this._roPool = pool; this._roAnimating = true;
    const leadMs = Math.max(0, Math.round(readout.lead_ms != null ? readout.lead_ms : READOUT_LEAD_MS));
    const gapMs = Math.max(0, Math.round(readout.blink_gap_ms != null ? readout.blink_gap_ms : READOUT_BLINK_GAP_MS));
    const stepMs = Math.max(0, Math.round(readout.step_ms != null ? readout.step_ms : READOUT_STEP_MS));
    const ok = () => this._roGen === gen && this._lightGen === lg && this.alive;
    const paint = (lvl, why) => {
      const f = entry.levels[lvl] && entry.levels[lvl][0];
      this._roLevel = lvl;
      (this._roLevels = this._roLevels || {})[pool] = lvl;   // per-pool memory: what THIS pool last showed
      if (f) { this._readoutFrame = f; this._write([f], `readout ${pool} anim ${why}`); }
    };
    // A16.5 (2026-09-09, found on the gun): the drain has reached its target. If that target is level 0
    // and something inward still has value, hand over and show THAT pool's own level instead of settling
    // into (and holding, for the full `hold_s`) an all-dark strip -- mirrors `stage.py` `_level_animate`'s
    // post-loop handover exactly, including the one-`step_ms`-beat pause first (so "it is gone" registers
    // before the handover paints) and painting the inner pool SOLID -- it did not change, so it gets no
    // drop animation of its own. Anything above zero settles normally, unchanged from before A16.5.
    const settle = lvl => {
      if (!ok()) return;
      if (lvl === 0) {
        const nxt = handoverPool(pool, this._poolValues(), this._readoutConfiguredPools());
        const inner = nxt !== pool && readout.pools.find(p => p.pool === nxt);
        if (inner && Array.isArray(inner.levels) && inner.levels.length === 7) {
          this.delay(stepMs, () => {
            if (!ok()) return;
            const target = this._readoutLevel(inner);
            const f = inner.levels[target] && inner.levels[target][0];
            this._roPool = nxt; this._roLevel = target;
            (this._roLevels = this._roLevels || {})[nxt] = target;
            // The strip now shows the HANDED-OVER pool, not the one that emptied -- a reload glance must
            // re-show what is actually on the strip (health), not re-derive the emptied pool (armor at 0),
            // which would repaint the very dark frame this feature exists to avoid. `stage.py` has no
            // reload path to expose this gap; the phone does, so this line is a deliberate addition on top
            // of the mirror, not a divergence from it.
            this._readoutLastPool = nxt;
            if (f) { this._readoutFrame = f; this._write([f], `readout ${nxt} handover from ${pool}`); }
            this._readoutSettle(gen, lg, readout, inner, nxt, target);
          });
          return;
        }
      }
      this._readoutSettle(gen, lg, readout, entry, pool, lvl);
    };
    const step = cur => {
      if (!ok()) return;
      const next = cur < to ? cur + 1 : cur > to ? cur - 1 : cur;
      paint(next, `step ${next}`);
      if (next === to) { settle(to); return; }
      this.delay(stepMs, () => step(next));
    };
    if (to === from) { paint(to, 'settle'); settle(to); return; }
    if (to > from) { step(from); return; }   // gain: same steps, no initial lead/blink-gap
    // `rapid` = another change inside the min gap. Step straight down from where the strip already is,
    // skipping the lead freeze and the all-off blink: replaying those under automatic fire is what would
    // put more than three light-ups in a second (the photosensitivity ceiling), and the information --
    // the bar getting shorter -- is carried by the steps, not by the blink.
    if (rapid) { step(from); return; }
    // drop: freeze the level we were AT solid for lead_ms (this is Tony's "show current health in one
    // blink" -- it also stops a running blink outright, since the from-level may have been blinking), one
    // all-off blink for blink_gap_ms, then step down.
    paint(from, 'from');
    this.delay(leadMs, () => {
      if (!ok()) return;
      const off = entry.levels[0] && entry.levels[0][0];
      if (off) { this._readoutFrame = off; this._write([off], `readout ${pool} anim blank`); }
      this.delay(gapMs, () => step(from));
    });
  }
  /** A16.3: settle on `level` -- arms the ordinary `hold_s` timer (`_gunReadoutTick` takes over from here,
   *  exactly as it does for a `bands` paint) and, at a PARTIAL level (`entry.levels[level][1]` present),
   *  arms the alternating top-segment blink. The blink itself is tick()-polled (`_gunReadoutTick`), NOT a
   *  self-rescheduling `this.delay` chain -- same reasoning as the hold: it must be repeatedly restartable
   *  by a later settle, and (proven the hard way) a `this.delay` that re-schedules itself recurses forever
   *  under a test harness whose `delay` runs its callback inline. */
  _readoutSettle(gen, lg, readout, entry, pool, level) {
    if (!(this._roGen === gen && this._lightGen === lg && this.alive)) return;
    this._roAnimating = false;
    const now = this.now(), holdMs = Math.max(0, Math.round((readout.hold_s != null ? readout.hold_s : READOUT_HOLD_S) * 1000));
    this._readoutLastWriteAt = now; this._readoutHoldStartAt = now; this._readoutHoldMs = holdMs; this._readoutHoldActive = true;
    const pair = entry.levels[level];
    if (pair && pair[1]) { this._roBlinkOn = false; this._roBlinkAt = now; }   // the solid half is already on the strip from the settling step
    else this._roBlinkAt = 0;   // whole level (6/4/2/0): no blink
  }
  /** A16 §3.1 reload: paint the CURRENT readout for `reload_glance_s` — recomputed fresh (in case the pool
   *  has since changed further) for whichever pool most recently actually moved this life, NOT the
   *  last-shown frame, so a reload glances the real state even after the ordinary hold already reverted to
   *  rest. Deliberately NOT "whatever pool is below its max": shield spawns at 0 by hardware default
   *  (bench 2026-08-27) and would always look "damaged" against a configured max, even for a loadout that
   *  never grants any. A no-op when nothing has moved this life (nothing to glance) or the bundle has no
   *  readout. */
  _gunReadoutReloadGlance() {
    const g = this.frames && this.frames.gun, readout = g && g.readout;
    if (!readout || !this._gunTaken) return;
    if (this.phase !== 'live' || !this.alive || !this.spawned) return;
    const poolName = this._readoutLastPool; if (!poolName) return;
    const entry = readout.pools.find(p => p.pool === poolName); if (!entry) return;
    let frame;
    // A16.3: a `levels` pool glances its current level SOLID -- the glance is a plain peek, not another
    // animation, so it also cancels any drop/gain/blink in flight (`_roGen` bump) exactly as it already
    // overrides the ordinary `bands` hold below.
    if (Array.isArray(entry.levels) && entry.levels.length === 7) {
      const level = this._readoutLevel(entry); const pair = entry.levels[level]; frame = pair && pair[0];
      if (!frame) return;
      this._roGen = (this._roGen || 0) + 1; this._roAnimating = false; this._roPool = poolName; this._roLevel = level; this._roBlinkAt = 0; this._roBlinkOn = false;
      // the glance is what is now DISPLAYED for this pool, so record it per pool too -- otherwise a glance
      // that cuts an animation short leaves the map holding an intermediate step, and the next drop on this
      // pool (after some other pool has been shown) animates from a level that was never on the strip.
      (this._roLevels = this._roLevels || {})[poolName] = level;
    } else {
      const band = this._readoutBand(entry); if (!band) return; frame = band[1];
    }
    this._write([frame], 'readout reload glance');
    const now = this.now();
    this._readoutFrame = frame; this._readoutLastWriteAt = now;
    this._readoutHoldStartAt = now; this._readoutHoldMs = Math.max(0, Math.round((readout.reload_glance_s != null ? readout.reload_glance_s : 2) * 1000)); this._readoutHoldActive = true;
  }
  /** A16 §5: reverts the strip to `gun.rest` once the current readout/glance hold has run out. Called from
   *  tick() (the same pattern as `_downRearm`/`_reassertDeathBlink`) so a later pool change or reload can
   *  restart the hold before it fires. Gated on alive/spawned/taken/live exactly as the paint call is.
   *  A16.3: also skipped outright while `_roAnimating` -- the drop/gain animation owns the strip until
   *  `_readoutSettle` arms the real hold, and an in-flight step must never be cut off by this poll. */
  _gunReadoutTick(now) {
    const g = this.frames && this.frames.gun, readout = g && g.readout;
    if (!readout || !this._readoutHoldActive || !this._gunTaken || this._roAnimating) return;
    if (!this.alive || !this.spawned || this.phase !== 'live') return;
    // A16.3: the hold-expiry check runs FIRST -- an expiry must win outright over a blink toggle due in
    // the very same tick (otherwise a blink write and the revert-to-rest write would both land here).
    if (now - this._readoutHoldStartAt >= this._readoutHoldMs) {
      this._readoutHoldActive = false; this._roBlinkAt = 0;
      const rest = this._gunRestFrame || g.rest;   // F86: after an infection flip `g.rest` is the arming team's colour
      if (rest && this._readoutFrame !== rest) { this._readoutFrame = rest; this._write([rest], 'readout rest'); }
      return;
    }
    // The partial-level blink, tick()-polled (see `_readoutSettle`) -- runs only while `_roBlinkAt` is
    // armed, and stops on its own the instant the hold above expires.
    if (this._roBlinkAt && this._roPool != null && !(this._roPool === 'shield' && this._shieldRegen)) {   // F349: no blink during a recharge
      const entry = readout.pools.find(p => p.pool === this._roPool);
      const pair = entry && Array.isArray(entry.levels) ? entry.levels[this._roLevel] : null;
      if (pair && pair[1]) {
        const blinkMs = Math.max(0, Math.round(readout.blink_ms != null ? readout.blink_ms : READOUT_BLINK_MS));
        if (now - this._roBlinkAt >= blinkMs) {
          this._roBlinkOn = !this._roBlinkOn;
          const f = this._roBlinkOn ? pair[1] : pair[0];
          if (f) { this._readoutFrame = f; this._write([f], `readout ${this._roPool} blink`); }
          this._roBlinkAt = now;
        }
      } else this._roBlinkAt = 0;
    }
  }
  /** The headset's resting frame between events (dark by default, or the team colour). */
  _headsetRest() { const h = this.frames && this.frames.headset; return h && h.rest ? [[h.rest, 0]] : null; }
  /** A16 §3.3: the sequence for one held role. `carrier` is tid-keyed (whose flag/objective); the rest
   *  (infected/vip/beacon/extracted) are flat. Falls back to the pre-A16 `headset.carrier` table for
   *  `carrier` when `headset.role` is absent — the only role that ever existed before it. */
  _roleSeq(name, tid) {
    const h = this.frames && this.frames.headset; if (!h) return null;
    if (h.role) {
      const entry = h.role[name];
      // A role sequence is either FLAT (carrier is white now — team colours are identity, §3.3 — as are
      // vip/beacon/extracted) or tid-keyed (infected: solid in the turned-into team's colour, one entry
      // per possible team). Branch on the actual shape rather than hard-coding it per role name, so a
      // later bundle reshuffling which roles are flat vs keyed does not silently break the lookup.
      if (Array.isArray(entry)) return entry;
      if (entry && typeof entry === 'object') return entry[String(tid)] || null;
      return null;
    }
    // legacy path (headset.role absent): only `carrier` ever existed, and it WAS tid-keyed (the flag's colour)
    return name === 'carrier' ? ((h.carrier && h.carrier[String(tid)]) || null) : null;
  }
  /** A16 §3.3: the headset holds AT MOST ONE role at a time. `on` assigns it (superseding whatever role
   *  was active — a new one simply overwrites `_activeRole`); `off` ends it and returns to `headset.rest`,
   *  but only if THAT role is the one currently active (a stale "off" for a role that already ended, e.g.
   *  a race with a hit re-assert, must not clobber a newer one). The re-assert-after-a-hit call is
   *  `_roleSeq` + `_headsetFlash` from `_onHp`, not this method — a role is not re-WRITTEN every tick,
   *  only when something (assignment, end, or a hit) actually changes what should be on the lamp. */
  _setRole(name, on, tid) {
    const h = this.frames && this.frames.headset; if (!h) return;
    if (on) {
      const seq = this._roleSeq(name, tid); if (!seq) return;
      this._activeRole = { name, tid: tid != null ? tid : null };
      if (name === 'carrier') this.carrying = tid;   // keeps the pre-A16 `carrying` field (read by state()/other callers) in sync
      this._headset(seq, `role ${name}${tid != null ? ' ' + tid : ''}`);
    } else if (this._activeRole && this._activeRole.name === name) {
      this._activeRole = null;
      if (name === 'carrier') this.carrying = null;
      this._headset(this._headsetRest(), `role ${name} off`);
    }
  }
  /** Back-compat entry point: flag/objective carrier blink, now routed through the general role mechanism
   *  (§3.3). Every existing caller (`alert()`'s objective_taken/objective_scored/flag_returned) is unchanged. */
  _carrier(on, tid) { this._setRole('carrier', on, tid); }
  /** led-language.md §2 (safety: bursts ≥ 1 s apart) / §5: node-initiated headset FLASH sequences (the hit flash, a role re-assert after a hit) share the
   *  gun burst's 1 s minimum — a burst weapon plus the firmware's own hit flash could otherwise exceed 3
   *  flashes/s on one lamp. Dropped, never queued (the `_pain`/PAIN_GAP_MS shape). The down rearm and the
   *  low-health alert bypass this entirely (they call `_headset`/`_write` directly) and must NEVER be gated. */
  _headsetFlash(seq, why) {
    const now = this.now();
    if (this._lastHeadsetFlashAt != null && now - this._lastHeadsetFlashAt < EVENT_MIN_GAP_MS) return;
    this._lastHeadsetFlashAt = now;
    this._headset(seq, why);
  }
  /** F68 (tick(), while LIVE+spawned+alive): a plain interval repaint of whatever the headset SHOULD be
   *  showing right now -- the active role's colour, or the team rest colour -- because an accuracy-model
   *  miss (S42) sends no `$HIR` and no `$HP` at all, so the hit-driven repaint in `_onHp` never runs and
   *  the gun's own native near-miss flash is free to darken the headset with nothing on the wire to react
   *  to. Deliberately NOT gated behind `EVENT_MIN_GAP_MS`/`_headsetFlash`'s rate limit -- `TEAM_REPAINT_MS`
   *  is already far above any hit-driven repaint rate, so double-gating would only slow the recovery a
   *  miss needs -- and deliberately a plain STATIC write (`_write`, not `_headset`'s stepped sequence),
   *  so it can never collide with a running flash burst's own delayed steps. */
  _teamRepaintTick(now) {
    if (this.phase !== 'live' || !this.spawned || !this.alive || this.tutorial) return;
    if (this._lastTeamRepaintAt != null && now - this._lastTeamRepaintAt < TEAM_REPAINT_MS) return;
    this._lastTeamRepaintAt = now;
    const hs = this.frames && this.frames.headset; if (!hs) return;
    const role = this._activeRole, roleSeq = role && this._roleSeq(role.name, role.tid);
    if (roleSeq && roleSeq.length) this._write([roleSeq[roleSeq.length - 1][0]], 'F68 team repaint (role)');
    else if (hs.rest && hs.in_play === 'team') this._write([hs.rest], 'F68 team repaint');
  }
  /** led-language.md §3.1 / §5 ("the respawn white flash is scheduled ≥ 1.0 s after `$SPAWN`"): the white
   *  "you're live" flash is scheduled a full second after `$SPAWN` — never inline —
   *  because `$SPAWN` itself clears the headset and can swallow a flash written any sooner (the old ~50 ms
   *  offset; +1.0 s is the only measured-good one, led-language.md §3.2 D). Used for `start` and `respawn`. */
  _headsetDelayed(seq, why, delayMs = 1000, lg = (this._lightGen = this._lightGen || 0)) {
    if (!seq || !seq.length) return;
    // Review r1: checked when it WRITES, for the life it was scheduled in: a second respawn inside the delay is a new
    // life, which gets its own flash; this one must not paint it as well.
    const life = this._lifeSeq;
    this.delay(delayMs, () => { if (this._lightGen === lg && this._lifeSeq === life && this.alive) this._headset(seq, why); });
  }

  /** A11 presentation event: the bundle's `leds[kind]` burst (frames with holds) + `cues[kind]` sound.
   *  The burst is the hardware-tuned three-flash pattern (2026-09-03) and MUST NOT be repainted or
   *  extended -- a fourth flash in a second is the epilepsy line; so events closer than
   *  EVENT_MIN_GAP_MS apart drop their lights (the sound still plays). */
  _event(kind, pick = this._pickCue(kind), must = false) {
    const f = this.frames; if (!f) return;
    if (pick.frame) { if (must) this._sayMust(pick.frame, `event cue ${kind}${pick.tag}`); else this._write([pick.frame], `event cue ${kind}${pick.tag}`); }
    this._eventLeds(kind);
  }
  /** docs/announcer.md: an MC alert (or the node's own clock warning) as ONE announcer item: its cue, its LED burst
   *  and its HUD banner start together when the queue reaches it, never on top of another line. A lead change is
   *  its own kind (it outranks every other alert, Tony); every other alert is `alert`. */
  _announceAlert(evKind, text, { hud = true, subject = null, src = 'PHONE' } = {}) {
    // The three lanes: the lead and the hill are persistent OBJECTIVE badges; any other alert is a FEED row.
    if (evKind === 'lead_taken' || evKind === 'lead_lost') this._laneObj('lead', { kind: evKind, text: text || evKind, src });
    else if (evKind === 'hill_captured' || evKind === 'hill_lost') { if (!this.hl.modeHasHill()) { this.log(`${evKind} alert dropped: ${this.config.mode} has no hill (F535)`, 'li'); return; } this._laneObj('hill', { kind: evKind, src }); }   // Opus review: MC's hill alerts too
    else if (evKind !== 'kill' && hud) this._laneFeed({ kind: 'alert', alert: evKind, text: text || evKind, src });
    // A kill line is said for exactly two sources: MC's `feedback{kind:'kill'}` and an S57 DOWN_BY naming this player.
    // An alert that names `kill` is neither, so it must not borrow the kill pool.
    if (evKind === 'kill') { this.log('alert kill ignored: a kill confirm comes only from MC feedback or an S57 DOWN_BY naming me', 'li'); return null; }
    const kind = evKind === 'lead_taken' || evKind === 'lead_lost' ? evKind : 'alert';
    const pick = this._pickCue(evKind), cm = this.frames && this.frames.cue_ms;
    const lg = (this._lightGen = this._lightGen || 0);
    // Engine review Lows #11: the card is judged when the alert ARRIVES, as its badge is. A line queued while I was down may play
    // after the respawn (rule 3, `KEEP_AT_RESPAWN`), and a judgement at play time would show a card whose badge was dropped.
    const missed = this._alertsMissed();
    return this._ann.push({ kind, key: kind === 'alert' ? `alert:${evKind}` : 'lead', text: text || evKind, audioMs: clipMs(pick.frame, cm ? cm[evKind] : undefined),
      ...(hud ? {} : { bannerMs: 0 }),
      ok: () => this._lightGen === lg,
      play: ({ muted, replay }) => {
        if (!replay) this._event(evKind, muted ? { frame: null, tag: '' } : pick, kind !== 'alert');   // a lead change is must-hear; X9: a card shown again fires no second burst
        if (hud && !missed) this.show('card', { kind: 'alert', at: this.now(), data: { kind: evKind, text: text || evKind, player_id: subject } });
        else if (hud) this.log(`down: card (${evKind}) not shown (it arrived while I was down)`, 'li');
        this._changed();
      } });
  }
  /** docs/announcer.md: a pool voice line ("Shields online", "Healed", "Armour up", "Shields charging") at the lowest
   *  priority with a short TTL. A bundle with no line for it still gets its LED burst at once. */
  _announceStatus(evKind) {
    const pick = this._pickCue(evKind);
    if (!pick.frame) { this._event(evKind, pick); return null; }
    const cm = this.frames && this.frames.cue_ms, lg = (this._lightGen = this._lightGen || 0);
    // One key for every pool line, `preemptKey`: the newest pool state takes over a pool line on air at once (no `$PLAYX`:
    // the gun's own queue slot holds it behind the line already playing), as F57's "the rarer cue wins" always had it.
    return this._ann.push({ kind: 'status', key: 'status', preemptKey: true, audioMs: clipMs(pick.frame, cm ? cm[evKind] : undefined),
      ok: () => this._lightGen === lg, play: ({ muted, replay }) => { if (!replay) this._event(evKind, muted ? { frame: null, tag: '' } : pick); this._changed(); } });   // X9: no second burst
  }
  /** A15 (Tony 2026-09-06: "the kill confirm sound and taunts should be selected on single kill at random"):
   *  an event whose sound is a `voice:<role>` with several takes ships them all in `cue_pools[kind]`;
   *  pick one at random per event so the gun does not say the same line every time. `cues[kind]` (one
   *  frame) is the pre-A15 shape and the fallback, so an older bundle plays exactly as before. */
  _pickCue(kind) {
    const f = this.frames; if (!f) return { frame: null, tag: '' };
    const single = f.cues && f.cues[kind];
    if (single === '') return { frame: null, tag: '' };   // deliberately mute (announcer off): the pool does not override the profile
    const pool = f.cue_pools && f.cue_pools[kind];
    if (Array.isArray(pool) && pool.length > 1) {
      const i = Math.min(pool.length - 1, Math.max(0, Math.floor(this.rng() * pool.length)));
      return { frame: pool[i], tag: ` (${i + 1}/${pool.length})` };
    }
    return { frame: (f.cues && f.cues[kind]) || null, tag: '' };
  }
  /** `' + spawn line (VAN 2/3)'` for a write reason: the take's id (token 4 of the $PLAY) and its place in the pool. */
  _lineTag(pick) {
    if (!pick || !pick.frame) return '';
    const id = (pick.frame.split(',')[4] || pick.frame.split(',')[1] || '').trim();
    return ` + spawn line (${id}${pick.tag ? ' ' + pick.tag.trim().slice(1, -1) : ''})`;
  }
  /** A15.3: one random frame of `frames[kind]` (a LIST of full frames -- `pset_pool`: one $PSET per death-scream
   *  take). `{frame: null}` when the bundle has no such pool (pre-A15.3), so nothing extra is written. */
  _pickFrame(kind) {
    const pool = this.frames && this.frames[kind];
    if (!Array.isArray(pool) || !pool.length) return { frame: null, tag: '', id: '' };
    const i = pool.length > 1 ? Math.min(pool.length - 1, Math.max(0, Math.floor(this.rng() * pool.length))) : 0;
    const frame = pool[i];
    const id = kind === 'pset_pool' ? (frame.split(',')[10] || '').trim() : '';   // $PSET token 10 = deathScream
    return { frame, tag: pool.length > 1 ? ` ${i + 1}/${pool.length}` : '', id };
  }
  /** A17: one random take of `frames.sir_pool` -- a LIST of frames (a whole `$SIR` table), not one frame.
   *  `[]` when the bundle has no pool (pre-A17), so nothing extra is written. Never returns the take we
   *  wrote last: the point is that the same weapon does not land the same clip twice running. */
  _pickTable(kind) {
    const pool = this.frames && this.frames[kind];
    if (!Array.isArray(pool) || !pool.length) return [];
    let i = pool.length > 1 ? Math.min(pool.length - 1, Math.max(0, Math.floor(this.rng() * pool.length))) : 0;
    if (pool.length > 1 && i === this._lastSirTake) i = (i + 1) % pool.length;
    this._lastSirTake = i;
    return Array.isArray(pool[i]) ? pool[i] : [];
  }
  /** How this bundle protects a fresh life. 'tmp' (F121 rebuild, levers §23): spawn/revive write `$TMP` t8 = -100
   *  right after `$SPAWN`, and `_armLife` writes `spawn_protect_off` (plus a `sir_pool` take when needed). 'twin'
   *  (A44, an older MC): spawn/revive carry the fn-28 twin and `_armLife` writes the take. null: a pre-A44 bundle
   *  that arms inside the revive write itself. A 'twin' bundle must keep its own path: the twin in its revive
   *  overwrites the live table every life, so skipping the take would leave the player immortal. */
  _protectMode() {
    const f = this.frames;
    if (!f || !Array.isArray(f.sir_pool) || !f.sir_pool.length) return null;
    if (typeof f.spawn_protect_off === 'string' && f.spawn_protect_off.startsWith('$TMP,')) return 'tmp';
    const rows = (f.revive || []).filter(x => typeof x === 'string' && x.startsWith('$SIR,'));
    return rows.length > 0 && rows.every(x => x.split(',')[4] === '28') ? 'twin' : null;
  }
  /** F209: true when spawn/revive leave the gun protected and `_armLife` must end it. */
  _protectsSpawn() { return this._protectMode() !== null; }
  /** F289: the ms of spawn protection the PHONE still has to end, or 0. Only the phone lifts it (no gun-side timer is
   *  known for `$TMP` t8), so a phone that dies inside the window leaves the gun unhittable. MC flags such an OFFLINE
   *  player as possibly protected from this (`respawn` fact `protect_ms`, status `protected`). */
  _protectOwedMs() {
    // A56 polish H2: an overshield grant's protection is owed until its end is written (F289).
    const now = this.now(), os = this.pu.protectUntil && this.alive ? Math.max(1, this.pu.protectUntil - now) : 0;   // H1: `now()` first
    const p = this._armPending, mode = this._protectMode();
    if (!p || !(this.alive || p.flip) || !(mode === 'twin' || (mode === 'tmp' && p.off !== false))) return os;
    return Math.max(os, 1, p.until != null ? p.until : SPAWN_PROTECT_MAX_MS);
  }
  /** F209: a spawn/revive write just made the gun live with hit reception still silent. `flip`: an infection flip
   *  respawns the gun while the engine counts the player down. */
  _armAfterSpawn(flip = false, kind = 'timed') {
    const rp = this._respawnProfile();
    if (!rp) { this._armPending = this._protectsSpawn() ? { at: this.now(), flip, until: SPAWN_PROTECT_MAX_MS, shotEnds: true, off: this._protectMode() === 'tmp', shield: false } : null; return; }
    // 2026-09-19: the profile decides. Protection ends on the clock alone, never on a shot. With no protection the
    // pending entry still exists (until 0) so `_armLife` writes the table take, if one is owed, straight away.
    const station = kind === 'station';
    const until = station ? rp.station_protect_ms : rp.protect_ms;
    this._armPending = this._protectsSpawn() || until > 0
      ? { at: this.now(), flip, until, shotEnds: false, off: until > 0, shield: station && until > 0 && !!rp.shield_on } : null;
    this._triggerPending = station ? null : { at: this.now(), due: this.now() + (rp.trigger_ms || 0), flip };
    // Only once the phase is live: the T-0 spawn runs this before `_set('live')`, and `_armLife` cancels a not-live arm,
    // which would leave the head's silent table on the gun for the life. The next tick arms that one instead.
    if (this._armPending && until <= 0 && this.phase === 'live' && this.bleUp && !this.rc.ownsRearm) this._armLife('no protection');
  }
  /** 2026-09-19: write the live `$SIR` table before go-live (PRE_ARM_TABLE_MS), once per match, on a profile bundle.
   *  The head left the silent fn-28 twin on the gun for the countdown; every trigger is still held, so arming the
   *  table now costs nothing and makes every player hittable the moment the T-0 spawn maps the triggers. */
  _preArmTable() {
    if (this._preArmed === this.matchId || !this._respawnProfile() || !this.frames) return;
    this._preArmed = this.matchId;
    // F645 (game 2026-11-01): one gun kept a try-out's friendly-fire-off `$GSET` through the head, and in an FFA
    // (every gun on team 1) it then dropped every hit with no `$HIR` for a whole match. Nothing after the head
    // re-sent it. Send the head's own `$GSET` again here, before any trigger is mapped.
    const gset = this._headGset();
    if (gset) {
      // Review 2026-11-06: `_preArmed` is set before this write settles, so a failed write was never sent again and the gun
      // kept the try-out's setting for the match. A failure before T-0 lets the spawn burst carry it (`_gsetArmed`); one
      // that settles after go-live sends it once more.
      const mid = this.matchId; this._gsetArmed = mid;
      Promise.resolve(this._write([gset], 'friendly-fire setting again (F645)')).then(ok => {
        if (ok !== false || this._gsetArmed !== mid || this.matchId !== mid) return;
        this._gsetArmed = null;
        if (this.phase === 'live') this._write([gset], 'friendly-fire setting again after a failed T-3 write (F645)');
        else this.log('T-3 $GSET write failed: the T-0 spawn carries it (F645)', 'le');
      });
    }
    if (this._sirLive) return;
    const take = this._pickTable('sir_pool');
    if (!take.length) return;
    const r = this._write(take, `pre-arm hit table (T-${Math.round(PRE_ARM_TABLE_MS / 1000)})`);
    const gen = this._sirGen; this._sirLive = true;
    Promise.resolve(r).then(ok => {
      if (ok !== false || gen !== this._sirGen) return;
      this._sirLive = false;
      // 2026-09-19: the T-0 spawn reads `_sirLive` before this promise settles, so a slow failure can land
      // AFTER `_spawn` already ran on the (wrong) assumption the table was live -- with `rpSpawn` clearing
      // `_armPending` at go-live, nothing would otherwise retry, and the gun keeps the head's silent fn-28
      // twin all life. Repair it the same way any other lost protection write is repaired.
      if (this.phase === 'live' && this.alive && !this._armPending) { this._armPending = this._repairArm(); this.log('pre-arm hit table write failed after go-live -- repairing', 'le'); }
      else this.log('pre-arm hit table write failed: the T-0 spawn carries it', 'le');
    });
  }
  /** F645: the head's `$GSET` frame (friendly fire is token 1), or null when the head has none. */
  _headGset() {
    const f = ((this.frames && this.frames.head) || []).find(x => typeof x === 'string' && x.startsWith('$GSET,'));
    return f || null;
  }
  /** 2026-09-19: the bundle's respawn profile, or null on an older bundle (the legacy path). */
  _respawnProfile() {
    const rp = this.frames && this.frames.respawn_profile;
    return rp && Array.isArray(rp.spawn) && Array.isArray(rp.revive) && Array.isArray(rp.revive_station) && typeof rp.trigger_live === 'string' ? rp : null;
  }
  /** The pending entry a repair path (a lost write, the reconcile end, the operator resync) arms with: at once, and
   *  it always writes `spawn_protect_off` on a 'tmp' bundle, so a repair always ends protection. A station shield
   *  still showing goes off with it. */
  _repairArm() {
    const p = this._armPending;
    return { at: this.now(), flip: false, until: 0, shotEnds: false, off: this._protectMode() === 'tmp', shield: !!(p && p.shield) };
  }
  /** 2026-09-19: a timed respawn's weapon delay has run out. Map the trigger (`respawn_profile.trigger_live`). The
   *  write is repeatable, so a failed one is retried once while the life is still the same one. */
  _triggerLive(why) {
    const p = this._triggerPending; this._triggerPending = null;
    const rp = this._respawnProfile();
    if (!p || !rp) return;
    // ARCH-2: REDEPLOYED ends a beat after this (`_redeployUntil`). Only once the burst has reached the gun: past the hold
    // cap the weapon delay can run out first, and `_lifeBurstLate` runs it again from the send.
    this._takeoverLatch();
    const rd = this._redeployCard, br = this._burstReached;
    if (rd && rd.life === this._lifeSeq && rd.liveAt == null && br && br.life === rd.life) rd.liveAt = this.now();
    if (this.phase !== 'live' || this.ended || !(this.alive || p.flip)) { this.log(`weapon systems live (${why}) cancelled: not live`, 'li'); return; }
    const life = this._lifeSeq;
    this._writeMust([rp.trigger_live], `weapon systems live (${why})`, () => this._lifeSeq === life && !this._standDown(p.flip ? ['phase', 'ble'] : ['phase', 'ble', 'alive']), true);   // actExempt: $BMAP,0,0 is safe to repeat past a shot/hit
    this._changed();
  }
  /** 2026-09-19: a registered hit clears a painted headset colour, so the station shield is painted again after a
   *  hit that lands while it shows, at most once per SHIELD_REASSERT_MS. */
  _shieldReassert() {
    const p = this._armPending, rp = this._respawnProfile(), now = this.now();
    if (!p || !p.shield || !rp || !rp.shield_on || now - this._shieldAt < SHIELD_REASSERT_MS) return;
    this._shieldAt = now;
    this._write([rp.shield_on], 'protection light after hit');
  }
  /** F209: end spawn protection. Called on the gun's first shot (ammo.js `onAmmo`, via `_roundsLeft`) or at SPAWN_PROTECT_MAX_MS (`tick`), and
   *  by the reconcile end and the operator resync. Never arms a gun that died, ended or is no longer live.
   *  'tmp' bundle: one write of [a `sir_pool` take, if the gun's table is not the live one or class sounds are on]
   *  then `spawn_protect_off`. The take goes FIRST so its rows land while t8 still holds hits at 0 damage.
   *  'twin' bundle: the take alone, as A44 shipped it. */
  _armLife(why) {
    const p = this._armPending; this._armPending = null;
    if (!p) return;
    if (this.phase !== 'live' || this.ended || !(this.alive || p.flip)) { this.log(`arm hit reception (${why}) cancelled: not live`, 'li'); return; }
    const tmp = this._protectMode() === 'tmp';
    const pool = Array.isArray(this.frames.sir_pool) ? this.frames.sir_pool : [];
    const needTake = pool.length > 0 && (!tmp || !this._sirLive || pool.length > 1);   // > 1 takes = A17 class sounds: a fresh draw per life
    const take = needTake ? this._pickTable('sir_pool') : [];
    const rp = this._respawnProfile();
    // 2026-09-19: `off` says whether this life was protected (a timed life with protection 0 writes no `$TMP` at all);
    // a shielded station life ends with the headset back on its rest frame.
    const off = p.off !== false && tmp ? [this.frames.spawn_protect_off] : [];
    // F348: `shield_off` is the station's protection LIGHT going dark (a headset frame), never the shield POOL.
    const lightOff = p.shield && rp && rp.shield_off ? [rp.shield_off] : [];
    const frames = [...take, ...off, ...lightOff];
    if (!frames.length) { this._changed(); return; }
    // F11 fix (playtest review 2026-09-13): `link.write` resolves `false` on a GATT error instead of
    // rejecting, so a failed write here used to leave the gun on fn 28 (no real $SIR table) for the
    // whole life -- immortal. Re-arm the pending take on a `false` resolve so the next tick's cap
    // (or the next shot) retries. Gated the same way the write itself was gated, so a life that ended
    // or moved on while the write was in flight is never re-armed; the retry itself only fires once the
    // link is back up (`tick()` gates the cap path on `bleUp`), so this cannot spin on a dead link.
    const r = this._write(frames, off.length ? `end spawn protection (${why})${take.length ? ` + hit table ${take.length}r` : ''}${lightOff.length ? ' + protection light off' : ''}` : `arm hit reception (${why})`);
    // Claimed at CALL time, as `_write` marks the opposite: the writes go out in call order, so a later head or
    // `$CLEAR` clears this again. A failed write takes the claim back, unless such a write already has.
    const gen = this._sirGen;   // read AFTER the call: the take's own rows bumped it
    if (take.length) this._sirLive = true;
    Promise.resolve(r).then(ok => {
      if (ok !== false) return;
      if (take.length && gen === this._sirGen) this._sirLive = false;
      if (this._armPending || this.phase !== 'live' || this.ended || !(this.alive || p.flip)) return;
      this.log(`arm hit reception (${why}) write failed -- re-arming to retry`, 'li');
      this._armPending = { ...p, at: this.now(), until: p.shotEnds ? p.until : 1000, offTried: true };   // `offTried`: `_protectAgain` never writes -100 after an OFF attempt   // keep the original flip (an infection flip's retry must not read as "not live"); a profile life retries 1 s on
      // 2026-09-19: this retry may be ending real t8 protection (`off.length`), so hold the trigger past
      // it -- it must never go live while t8 is still -100. Push the due out to at least the retry plus
      // TRIGGER_AFTER_PROTECT_MS, never pull it earlier (the delay may already be later than that).
      if (!p.shotEnds && off.length && this._triggerPending) {
        this._triggerPending.due = Math.max(this._triggerPending.due, this._armPending.at + this._armPending.until + TRIGGER_AFTER_PROTECT_MS);
      }
    });
  }
  /** A15.3 (Tony 2026-09-06: "The long vs short pain should be used depending on the amount of damage. A big sniper
   *  shot -> long pain. A normal round -> short pain."): the $PSET pain fields ship EMPTY and WE play the grunt on
   *  each registered hit -- `pain_melee` on a melee word (proto 13), `pain_long` when the hit took at least
   *  `voice.pain_long_min` (40: shotgun / snipers / power weapons), else `pain_short`; one random take of that pool.
   *  Gated to one grunt per PAIN_GAP_MS (a burst of rifle hits must not queue six grunts in the gun); never on a
   *  lethal hit (the native death scream plays). `dmg` is what the pools actually lost (crit included).
   *
   *  A17 (Tony 2026-09-07: "only use the character hit sounds when real health is taken down"): the grunt is the
   *  CHARACTER being hurt, so it only plays when the hit reached HEALTH. `pool` is the innermost pool that moved
   *  (`_onHp`, mirroring `poolgauge.changed_pool`): a hit absorbed entirely by armour or shield is a hit on
   *  EQUIPMENT and the player hears the firmware's material sound for that pool ($PSET hitArrmor / hitShield,
   *  `hitaudio.MATERIAL_POOLS`) instead -- metal, not a voice. Short vs long is still chosen by damage exactly as
   *  above, from the same pain pools. This matches what `low_health` already does: the hurt loop fires only once
   *  armour is gone and HP is actually dropping. A bundle from an older MC passes no pool and grunts as before. */
  _pain(dmg, proto, pool) {
    const f = this.frames; if (!f) return;
    if (pool && pool !== 'health') return;   // A17: armour/shield took it -- equipment, not the character
    // A17.3 (Tony, bench 2026-09-07, asked explicitly and answered "total"): `dmg` is the TOTAL pools lost,
    // armour and shield included -- NOT the HP portion. A big hit sounds big regardless of what stopped it.
    // The consequence is deliberate and looks like a bug: the hit that breaks THROUGH armour sums the armour
    // absorbed plus the HP taken, so armour 30->0 with HP 45->35 is dmg 40 and trips the long pain for a hit
    // that cost 10 HP. That is the intended reading -- a round that strips your plating and reaches you IS a
    // heavy hit -- and it is the one place where the A17 gate ("armour absorbing is equipment, not the
    // character") and the pain SIZING deliberately disagree. Do not "fix" this to `prevHp - hp`.
    const kind = proto === 13 ? 'pain_melee' : dmg >= ((f.voice && f.voice.pain_long_min) || 40) ? 'pain_long' : 'pain_short';
    if (!((f.cues && f.cues[kind]) || (f.cue_pools && f.cue_pools[kind]))) return;   // pre-A15.3 bundle: the firmware's own pains
    const now = this.now();
    if (this._lastPainAt != null && now - this._lastPainAt < PAIN_GAP_MS) return;   // drop, never queue
    // docs/announcer.md: a grunt is stale PAIN_STALE_MS after its hit. One that would wait longer than that in the gun's
    // FIFO (behind the shield-break line of the same hit, for example) is dropped, not queued.
    this._audioSync(now);
    if (this._gun.freeAt(now) - now > PAIN_STALE_MS) { this.log(`pain ${kind.slice(5)} dropped: the gun is busy for ${this._gun.freeAt(now) - now} ms`, 'li'); return; }
    this._lastPainAt = now;
    const pick = this._pickCue(kind);
    if (pick.frame) this._write([pick.frame], `pain ${kind.slice(5)} (${(pick.frame.split(',')[4] || '').trim()}${pick.tag}) ${dmg} dmg into ${pool || 'pools'}`);
  }
  /** The lights of an event without its sound (feedback plays the medal lines itself). */
  _eventLeds(kind) {
    const f = this.frames; if (!f) return;
    const seq = f.leds && f.leds[kind];
    if (!seq || !seq.length) return;
    const now = this.now();
    if (this._lastEventLed != null && now - this._lastEventLed < EVENT_MIN_GAP_MS) return;
    this._lastEventLed = now;
    let t = 0;
    const gen = (this._hsGen = this._hsGen || 0);   // an event's static $HLED must not land over a later headset sequence (death blink, hit flash); seed the counter so the check is not undefined === 0 after a reload
    const lg = (this._lightGen = this._lightGen || 0);   // teardown snapshot: every delayed step below (headset AND gun) checks this
    for (const step of seq) {
      const frame = step[0], hold = Math.max(0, Math.round((step[1] || 0) * 1000));
      if (frame.startsWith('$HLED')) {
        if (!this.alive) { t += hold; continue; }   // down: the out-blink owns the headset (polish 2026-09-04)
        if (t === 0) this._write([frame], `event led ${kind}`); else this.delay(t, () => { if (this._hsGen === gen && this._lightGen === lg && this.alive) this._write([frame], `event led ${kind}`); });
      } else if (t === 0) this._write([frame], `event led ${kind}`); else this.delay(t, () => { if (this._lightGen === lg) this._write([frame], `event led ${kind}`); });
      t += hold;
    }
    const g = f.gun;
    // A16 §3.1: generalises the old health-band tail restore below — the burst must end on whatever the
    // readout is CURRENTLY showing (the live band, if its hold is still running) and never on the top band.
    // A16.3: `_roAnimating` counts alongside the hold here too -- a burst landing mid drop/gain animation
    // must restore the frame the animation actually left on the strip, not jump to rest underneath it.
    if (g && g.readout && this._gunTaken) {
      this.delay(t, () => {
        if (this._lightGen !== lg || !this.alive) return;
        const rest = this._gunRestFrame || g.rest;   // F86: the flip's rest, when the gun was taken on another team
        if ((this._readoutHoldActive || this._roAnimating) && this._readoutFrame && this._readoutFrame !== rest) { this._write([this._readoutFrame], `readout after ${kind}`); }
        else if (rest) { this._readoutFrame = rest; this._readoutHoldActive = false; this._write([rest], `readout rest after ${kind}`); }
      });
    } else if (g && g.in_play === 'health' && this._gunTaken) this.delay(t, () => { if (this._lightGen !== lg) return; const r = this._gunRest(); if (r && this.alive) { this._gunBand = r; this._write([r], `gun health after ${kind}`); } });   // A11.7: the burst ended on the full-health frame; restore the real band
  }
  _cue(key) {
    const f = this.frames && this.frames.cues && this.frames.cues[key];
    if (f && !this.cuesFired.has(key)) { this.cuesFired.add(key); this._write([f], `cue ${key}`); }
  }
  /** F348: the pool write that makes a Shields life start at full shield: one additive `$LIFE,0,0,<max>,*` placed after
   *  the burst's `$SPAWN` (which leaves the pool at 0), clamped by the gun at `$PSET` t5. Only a shields game
   *  (`shieldRegenOn`, armour 0): Standard ships shield 0, and an armoured game keeps its IR-filled shield.
   *  `[]` when SPAWN_SHIELD_FULL is off. A spawn read-back that follows the burst should read shield = maxShield. */
  _spawnShieldFill() {
    if (!SPAWN_SHIELD_FULL || !this.shieldRegenOn) return [];
    return [`$LIFE,0,0,${this.maxShield},*`];
  }
  /** X3: a spawn or revive burst, with the fill LAST after the klaxon and spawn line.
   *  @param {(() => void) | null} [onStop] `_writeLife`'s */
  _writeSpawnBurst(frames, fill, why, life, tail = [], armed = null, sirTake = false, onStop = null) {
    this._writeLife([...frames, ...fill, ...tail], why, life, null, armed ? [...armed, ...fill, ...tail] : null, armed ? this._stunArmAtSend(armed) : null, sirTake, onStop);   // F438: `tail` (a self-hit drain) rides last, so an F416 re-send carries it too
    this._shieldFillAt = fill.length ? this.now() : 0;   // F348: the pool is 0 until the gun answers the fill
  }
  _spawn(withCountdown) {
    if (!this.frames) return;
    if (withCountdown && !this.cuesFired.has('countdown')) this._cue('countdown');
    // A15.2 (Tony 2026-09-06, bench-verified): the $PSET cry field ships EMPTY so the firmware says nothing at $SPAWN,
    // and WE play one take of the spawn pool in the SAME write ($SPAWN then $PLAY plays clean; a $PLAYX between
    // them clipped the firmware's line). A pre-A15.2 bundle has no cues.spawn: nothing is appended.
    const sp = this._pickCue('spawn');
    // A15.3: the death scream stays NATIVE but is rolled per LIFE -- one of the bundle's pre-composed $PSET frames
    // (one per scream take) goes out first, in the same write (bench 2026-09-06: a $PSET re-sent in play keeps $SIR,
    // does not heal, the gun fires). No pset_pool (pre-A15.3): nothing prepended, the head's $PSET stands.
    const ps = this._pickFrame('pset_pool');
    const life = this._lifeSeq = (this._lifeSeq || 0) + 1;   // pl3: a lost write is only this life's news
    // 2026-09-19: with a respawn profile the T-0 spawn is neither profile: no t8, the trigger live, and the live table
    // already on the gun (`_preArmTable` at T-3). A late start that missed T-3 carries the table IN FRONT of `$SPAWN`.
    const rpSpawn = this._respawnProfile();
    const late = rpSpawn && !this._sirLive ? this._pickTable('sir_pool') : [];
    // F645 (review): a start that missed T-3 (a late spawn, a hot-join) never ran `_preArmTable`, so the head's `$GSET`
    // rides in front of this burst instead.
    const gsetLate = this._preArmed !== this.matchId || this._gsetArmed !== this.matchId ? this._headGset() : null;   // review 2026-11-06: or its T-3 write failed
    const gsetPre = gsetLate ? [gsetLate] : [];
    if (rpSpawn && !late.length && !this._sirLive) this.log('*** T-0 spawn: no live hit table to write (no sir_pool) ***', 'le');
    const fill = this._spawnShieldFill();   // F348: a Shields life starts at full shield
    // X3: the fill goes last. Bench 2026-10-02 (0.4.16, Tony): the klaxon is on the INTERRUPT slot (token 1), and sent
    // after the spawn line it cut the taunt after one word ("no where to hide" played as "no.."). So the klaxon goes
    // FIRST, and the line, on the queue slot (token 4), plays whole after it.
    // F437 + F416 (2026-10-02): as two frames, the queue-slot line waited about 0.4 s on the phone for the klaxon (F419's
    // play-queue.js `drain`), so the burst's `_writeLife` settled late and F416's last re-send failure opened a fresh check
    // after its verdict. So the two go as ONE two-slot frame (`twoSlotPlay`, Callsign's game-end form: both slots play),
    // after `$SFLASH`, before the fill. A pair that does not fit one frame falls back to the klaxon, then the line.
    // ⚠ The fallback brings back the 0.4 s settle (F416's risk); no bundle today takes it (review 2026-10-02).
    const kx = this.frames.cues && this.frames.cues.klaxon && !this.cuesFired.has('klaxon') ? this.frames.cues.klaxon : null;
    if (kx) this.cuesFired.add('klaxon');
    const both = kx && sp.frame ? twoSlotPlay(kx, sp.frame) : null;
    const sounds = both ? [both] : [...(kx ? [kx] : []), ...(sp.frame ? [sp.frame] : [])];
    this._writeSpawnBurst([...gsetPre, ...late, ...(ps.frame ? [ps.frame] : []), ...(rpSpawn ? rpSpawn.spawn : this.frames.spawn), SFLASH, ...sounds], fill, 'spawn' + (gsetPre.length ? ' + $GSET (missed T-3)' : '') + (late.length ? ` + hit table ${late.length}r (late)` : '') + (kx ? (both ? ' + klaxon (one two-slot frame)' : ' + klaxon') : '') + this._lineTag(sp) + (ps.frame ? ` + scream ${ps.id}${ps.tag}` : '') + (fill.length ? ` + shield pool ${this.maxShield}` : ''), life, [], null, late.length > 0);   // quirk (a): the take is claimed when the burst reaches the gun
    this.hurtFired = false;        // the low-health alert is once per LIFE
    this._hurtSent = false;
    this._pendingHurtWrite = false;
    this.am.forgetCounts(); this.activeSlot = 0; this.am.forgetShown(); this.am.forgetHeat();   // config echoes carry WEAP clip caps, not spawn mags — never let them set the denominator   // assumption (hardware-UNVERIFIED): a fresh spawn puts the gun on slot 0
    this.am.acctWroteRows(rpSpawn ? rpSpawn.spawn : this.frames.spawn);   // bug 3a: the gun echoes each `$AMMO` row (brx1, 2026-10-02); the echo is bookkeeping
    this._holdAccuracyWrites('spawn');   // the spawn write owns `$AMMO` until the gun has answered it
    this._lastTeamRepaintAt = this.now();   // F68: the spawn flash IS this life's first paint; the backstop clock runs from it
    this._accuracyOffset = 0; this._nativeAccUntil = 0; this._nativeAccWhy = null;   // `$SPAWN` clears every `$TMP`
    this._recoilArm('spawn');   // S42: a fresh life starts at the weapon's ceiling
    this._poisonClear('spawn'); this._smokeClear('spawn'); this.gunAcc = null; this._accZeroAt = null; this._smokeHirAt = null; this._dotEcho = null; this._dotKill = null;   // S16/S53: a new life carries neither
    this._resetLifeLedger();   // S56: nor does the "what hit me" ledger
    this.pu.reset();           // A56: a new match starts with no item held, taken or announced
    if (ps.frame) this.pu.setPset(ps.frame);   // A56: the overshield raises THIS frame's shield max, and restores it
    // Spawn shield is ALWAYS 0 on hardware -- $PSET t5 is a capacity filled by an fn-11
    // grant, never a starting pool (bench 2026-08-27). `_writeSpawnBurst` set `_shieldFillAt` (F348).
    this.spawned = true; this.alive = true; this.hp = this.maxHp; this.armor = this.maxArmor; this.shield = 0; this.killedBy = null; this.downReason = null; this.deadAt = 0; this.am.dropReload(); this.am.cancelSwap(); this.held = {}; this._buttonUp = {};
    this.poolSrc = 'model';        // R2-3: those two numbers are config.health, not the gun's answer
    this._prevHp = this.hp; this._prevArmor = this.armor; this._prevShield = this.shield;
    this._spawnAt = this.now(); this._gunLifeAt = this._spawnAt; this._armedThisLife = false;   // B5/F272: settle and silence clocks start with this life
    this._shotDueAt = null; this._noFirePulls = 0; this.am.endDrySpell();   // F208: a fresh life owes no shots; the RELOAD nag: and it starts loaded, so no dry spell is running
    // S29: a fresh life starts at shield 0 without the shield having BROKEN, so no heartbeat and no
    // refill in flight; the recharge delay runs from here, which is why a life's first fill lands
    // SHIELD_REGEN_DELAY_MS in and never inside the spawn write.
    this._shieldRegen = null; this._shieldDown = false; this._shieldLoopAt = 0; this._shieldGaveUp = false; this._shieldQuietAt = this.now();
    if (rpSpawn) { this._armPending = null; this._triggerPending = null; }   // 2026-09-19: nothing to end at go-live
    else this._armAfterSpawn();   // F209 (an older bundle): hits stay silent until the gun fires or the cap runs out
    this._gunTake();   // A11.7
    if (this.frames.headset) this._headsetDelayed(this.frames.headset.start, 'start');   // led-language.md §3.1/§5: scheduled +1.0 s after $SPAWN, not inline (A11.6: white flash marks the start, then dark/team)
    this.moment = { kind: 'go', at: this.now() };
    this._set('live');
  }

  // ---------- King of the Hill listener ----------
  _onHillBeacon(ownerTeam, magnitude, now) { return this.hl.onBeacon(ownerTeam, magnitude, now); }
  /** S57 (docs/ir-callouts.md): a proto-15 `$HIR` whose magnitude is 21-36 — the IR callout bus, dispatched by
   *  the `case 'HIR'` parser BEFORE it ever reaches the beacon code above, and it never touches `this.beacon`
   *  or `_onHillBeacon`. `player` is the word's raw t[3] (the KILLER for `DOWN_BY`, the VICTIM for a bare
   *  `DOWN`); `magnitude` decodes which, plus the victim's team, by plain arithmetic (base + team id 0-3) — the
   *  word's own team field (t[4], not read here) is a transmit-side friendly-fire lever (contracts.md/the doc's
   *  "bench facts"), not information for this phone. Presentation only: never books a death/kill, never moves
   *  the score. Dedupe is `magnitude:player` (never the sensor — F85: one physical word lands on more than one
   *  ~14 ms apart), inside CALLOUT_DEDUPE_MS; short enough that a real double kill (the same key again a
   *  second or so later) still counts twice. */
  _onIrCallout(player, magnitude, now) {
    if (magnitude >= IR_CALLOUT.FLAG_TAKEN) return;   // 29-39: FLAG_TAKEN/FLAG_CAPTURED reserved — ignored outright, v1 sends and handles neither (Tony, 2026-09-23)
    if (!this.alive || this.phase !== 'live') return;    // a dead gun would not report it anyway (the doc), and callouts are a live-match thing only
    if (Number.isNaN(player) || Number.isNaN(magnitude)) return;
    const key = `${magnitude}:${player}`;
    if (this._calloutSeen && this._calloutSeen.has(key) && now - this._calloutSeen.get(key) < CALLOUT_DEDUPE_MS) {
      // A same-killer double kill of one team inside the dedupe: the second DOWN_BY is not a new callout, but its
      // victim's DOWN is coming, so it still opens a pairing slot (sensor copies, ~14 ms apart, do not).
      if (magnitude < IR_CALLOUT.DOWN && now - this._calloutSeen.get(key) >= CALLOUT_PAIR_MIN_MS) {
        (this._downByOpen || (this._downByOpen = [])).push({ at: now, team: magnitude - IR_CALLOUT.DOWN_BY, quiet: true });
        this._calloutSeen.set(key, now);
      }
      return;
    }
    (this._calloutSeen || (this._calloutSeen = new Map())).set(key, now);
    const isDownBy = magnitude < IR_CALLOUT.DOWN;
    const victimTeam = magnitude - (isDownBy ? IR_CALLOUT.DOWN_BY : IR_CALLOUT.DOWN);
    const myNum = this.player && this.player.player_num;
    // S57 names (Tony 2026-09-24): the victim's phone sends DOWN_BY (the killer) and, CALLOUT_NAME_GAP_MS later, DOWN
    // (the victim). A DOWN that pairs with the OLDEST open DOWN_BY for the same victim team inside CALLOUT_PAIR_MS is
    // the same death: it only adds the victim's name to that callout, with no second callout and no cue. A DOWN_BY
    // left unpaired past the window is dropped; a lone DOWN (its DOWN_BY lost, or a killer unknown) is a callout.
    this._downByOpen = (this._downByOpen || []).filter(e => now - e.at <= CALLOUT_PAIR_MS);
    const entry = isDownBy ? { at: now, team: victimTeam } : null;
    if (entry) this._downByOpen.push(entry);
    else {
      // Round 2 M2: of the open DOWN_BYs for this team old enough to be this word's pair, the one whose age is closest to
      // the sender's own gap (CALLOUT_NAME_GAP_MS), not simply the oldest: with an 800 ms window, the oldest may be an
      // earlier death whose name word was lost.
      let i = -1;
      this._downByOpen.forEach((e, k) => {
        if (e.team !== victimTeam || now - e.at < CALLOUT_PAIR_MIN_MS) return;
        if (i < 0 || Math.abs(now - e.at - CALLOUT_NAME_GAP_MS) < Math.abs(now - this._downByOpen[i].at - CALLOUT_NAME_GAP_MS)) i = k;
      });
      if (i >= 0) {
        // docs/announcer.md: the DOWN_BY's callout gets the name wherever it is: on air (named in place), waiting (it plays
        // named) or already shown and back in the queue (a card a kill confirm displaced shows again, named).
        const open = this._downByOpen.splice(i, 1)[0], it = open.item;
        if (open.lane && player !== myNum) this._laneName(open.lane, this.nameOf(player));
        if (it && player !== myNum) {
          const victim = this.nameOf(player);
          it.callout = { ...it.callout, victim };
          if (it.shown && this.callout === it.shown) { this.show('callout', it.shown = { ...this.callout, victim }); this._changed(); }
        }
        return;
      }
    }
    if (isDownBy && player === myNum) { entry.item = this._irKillConfirmed(victimTeam, now, entry); return; }   // row 1: I made this kill
    if (!isDownBy && player === myNum) { this.log(`S57: DOWN naming me, magnitude ${magnitude}, ignored`, 'li'); return; }   // row 4: my own DOWN (my own phone already knows); logged, so a mis-decoded or mis-sent word is visible (field 2026-09-24: 28 where 22 was expected)
    // FFA, and LMS or extraction played with one team (Q13, the mirror of compile.py `team_damage_on`): every gun
    // shares one `$TID`, so a bare team match never means friendly (A5.2/contracts.md) and is ENEMY DOWN.
    const c = this.config;
    const solo = !!c && (c.mode === 'ffa' || (['lms', 'extraction'].includes(c.mode) && new Set((c.teams || []).map(t => Number(t.tid))).size < 2));
    const teammate = !!c && !solo && this.teamTid != null && victimTeam === this.teamTid;
    // QA-05: a DOWN_BY word names the KILLER, never the victim, so `by` carries that name for the HUD card
    // ("YELLOW DOWN · BY GHOST"). Read-only presentation, present only when the word named a killer.
    const by = isDownBy ? this.nameOf(player) : null;
    const kind = teammate ? 'teammate_down' : 'enemy_down';
    const row = this._laneFeed({ kind, name: isDownBy ? null : this.nameOf(player), team: TEAM_KEY[victimTeam] || null, by, src: 'IR' });
    if (entry) entry.lane = row;   // the victim's DOWN word names this row when it pairs (below)
    const line = teammate ? null : `$PLAY,,4,6,${IR_CALLOUT.ENEMY_DOWN_CUE},,,,*`;   // row 3: a teammate gets the HUD chip only, no sound
    const it = this._ann.push({ kind, src: 'ir', audioMs: line ? clipMs(line) : 0,
      callout: { kind, name: isDownBy ? null : this.nameOf(player), team: TEAM_KEY[victimTeam] || null, at: now, ...(by ? { by } : {}) },
      ok: () => this.alive && this.phase === 'live',
      play: ({ muted }, self) => {
        this.show('callout', self.shown = { ...self.callout, at: self.startedAt });   // the SAME instant the queue stamped (MC's `ir_at` names it): never a second clock read
        if (line && !muted) this._write([line], 'S57 ENEMY DOWN');
        this._changed();
      } });
    if (entry) entry.item = it;
    this._changed();
  }
  /** S57 kill confirm, first to arrive, once (Tony): an IR `DOWN_BY` naming me and MC's `feedback{kind:'kill'}`
   *  both confirm the SAME kill. Each channel stamps only ITS OWN timestamp (`_irKillCueAt` here,
   *  `_mcKillCueAt` in `feedback()`) and reads only the OTHER's -- so two of the same channel's kills close
   *  together (a real double kill) never suppress each other, only a genuinely different channel racing the
   *  same kill does. Whichever lands first plays the cue; `feedback()` reads `_irKillCueAt` back to skip its
   *  own plain kill line within CALLOUT_WINDOW_MS (medal cues still play — they carry information this word
   *  does not). The IR word never touches the score: only MC's feedback does that. No victim name is ever
   *  known here — read `victimName`'s comment: the `kill` moment's HUD banner names Mission Control as
   *  its source (hud/lanes.js, the kill card), which would be a lie for a pure IR confirm, so this uses
   *  `state().callout` instead of that moment. */
  /** S57 polish: pair the two kill-confirm channels ONE-TO-ONE, never by a bare timestamp. `open` is the other channel's
   *  list of unmatched confirms; the oldest one inside CALLOUT_WINDOW_MS whose victim team agrees (or is unknown on
   *  either side) is consumed and the caller skips its plain cue. A double kill where only one IR word lands still
   *  plays MC's cue for the second kill: the one IR confirm pairs with one MC confirm, not with both. */
  _takeKillMatch(open, team, now) {
    for (let i = open.length - 1; i >= 0; i--) if (now - open[i].at > CALLOUT_WINDOW_MS) open.splice(i, 1);
    // `== null`, not falsy: tid 0 is RED (the F413 default), a real team, not an unknown one
    const i = open.findIndex(x => x.team == null || team == null || x.team === team);
    if (i < 0) return null;
    return open.splice(i, 1)[0];   // the matched confirm: its `item` is the announcer item that said it (docs/announcer.md)
  }
  _irKillConfirmed(victimTeam, now, pair = null) {
    const callout = { kind: 'kill_confirmed', name: null, team: TEAM_KEY[victimTeam] || null, at: now };
    const tid = Number.isInteger(victimTeam) ? victimTeam : null;   // pair on the numeric tid: MC's team_id is not a colour key
    const mcAlreadyConfirmed = this._takeKillMatch(this._mcKillOpen, tid, now);
    let it = null;
    // The HERO lane: MC's confirm for this kill already made the row, so the IR word only adds its source to it
    if (mcAlreadyConfirmed && mcAlreadyConfirmed.lane) this._laneUpdate(mcAlreadyConfirmed.lane, { src: 'MC · IR' });
    if (pair) pair.lane = mcAlreadyConfirmed ? mcAlreadyConfirmed.lane || null : null;
    if (!mcAlreadyConfirmed) {
      const entry = { at: now, team: tid, lane: this._laneKill({ victim: null, team: callout.team, src: 'IR' }) };
      if (pair) pair.lane = entry.lane;
      this._irKillOpen.push(entry);
      const pick = this._pickCue('kill');
      const lg = (this._lightGen = this._lightGen || 0);
      this._write([SFLASH], 'S57 IR kill confirmed');   // the sight flash is the gun's light: at once
      // docs/announcer.md: the line and the KILL CONFIRMED card are one top-priority announcer item
      it = this._ann.push({ kind: 'kill_confirmed', src: 'ir', audioMs: pick.frame ? 120 + clipMs(pick.frame) : 0, bannerMs: 2000, callout, resume: IR_RESUME,
        ok: () => this._lightGen === lg,
        onDrop: () => { this._irKillOpen = this._irKillOpen.filter(x => x !== entry); },   // unheard: MC's twin must speak for itself
        play: ({ muted }, self) => {
          this.show('callout', self.shown = { ...self.callout, at: self.startedAt });   // the SAME instant the queue stamped (MC's `ir_at` names it): never a second clock read
          if (pick.frame && !muted) this.delay(120, () => { if (this._lightGen === lg && !self.cut) this._sayMust(pick.frame, `S57 IR kill confirmed cue${pick.tag}`); });
          this._changed();
        } });
      entry.item = it;
    } else if (!mcAlreadyConfirmed.killLine) {
      // C1 (Tony's match 2026-09-24, "first kill had no confirm at all"): MC's item for this kill says no kill line (a
      // medal replaced it, or it was too late to say anything). The IR word says the confirmation itself, voice only:
      // MC's card is the kill's one card, so this adds no card and no flash.
      const pick = this._pickCue('kill');
      const lg = (this._lightGen = this._lightGen || 0);
      if (pick.frame) it = this._ann.push({ kind: 'kill_confirmed', src: 'ir-voice', audioMs: 120 + clipMs(pick.frame), bannerMs: 0, resume: IR_RESUME,
        ok: () => this._lightGen === lg,
        play: ({ muted }, self) => { if (!muted) this.delay(120, () => { if (this._lightGen === lg && !self.cut) this._sayMust(pick.frame, `S57 IR kill confirmed cue${pick.tag} (MC's item for this kill said no kill line)`); }); } });
      this.log('S57: IR kill confirmed; MC confirmed it too, but wrote no kill line for it, so the IR word says it', 'li');
    } else {
      // MC's item owns this kill. On air, the chip still reflects the word (hud.js keeps MC's named card over it); still
      // queued, nothing is shown, or the IR card would flash first and MC's card flash again for the same kill.
      const mc = this._ann.find(x => x.kind === 'kill_confirmed' && x.src === 'mc');
      if (!mc || mc === this._ann.current) { if (mc) this.show('callout', callout); }
      this.log('S57: IR kill confirmed; MC\'s item for this kill says (or said) the kill line, so the IR word adds no sound', 'li');
    }
    this._changed();
    return it;
  }
  _onControlAdvert(now) { return this.hl.onAdvert(now); }
  _accrueHold(h, now) { return this.hl.accrue(h, now); }
  _reportPossession(now, force = false) { return this.hl.report(now, force); }
  _resetHill() { return this.hl.reset(); }
  _hillTick(now) { return this.hl.tick(now); }

  /** S45: does THIS game recharge shields? The game's armour is 0, so the shield IS the buffer -- a mirror of
   *  `compile.is_shields_preset`, down to the reason it reads the GAME's `health.max_armor` and never
   *  `this.maxArmor`: an individually handicapped player (armoured down to 0 for that one player) must not
   *  flip the branch for themselves or for anyone else. The preset is a fact about the game's design.
   *
   *  It is the opt-in on purpose, kept even now that `health.max_shield` is a real host field
   *  (`compile.HEALTH_PRESETS`): Standard ships shield 0, so `this.maxShield > 0` alone is already false
   *  there, but a host could still set a non-zero shield on an armoured game (Advanced), and armour ==0
   *  is the fact that says the shield is meant to be the buffer, not merely present on the wire. */
  get shieldRegenOn() {
    const h = this.config && this.config.health;
    return !!h && Number(h.max_armor) === 0 && this.maxShield > 0;
  }
  /** S29: the recharge, and the heartbeat that runs while there is nothing to recharge yet. Called from tick().
   *
   *  The shape, all four moments: the shield breaks (`shield_down`), the heartbeat loops while it is gone,
   *  SHIELD_REGEN_DELAY_MS of no damage starts a refill (`shield_charging`, once, on the first grant), grants
   *  land every SHIELD_REGEN_STEP_MS until the gun says the pool is full, and that frame says `shield_online`.
   *  Any damage restarts the clock and abandons the refill (`_onHp`). */
  _shieldTick(now) {
    if (!this.shieldRegenOn) return;
    // A56 (lead 2026-09-24): never write a refill while an overshield is up or the shield sits above the preset max. The
    // grant is additive and clamps AT the max, so a refill would cut the overshield down (and it must never top one up).
    if (this.pu.overshield || this.shield > this.maxShield) { this._shieldRegen = null; return; }
    // The same stand-down the other writers use. A dead, unspawned, resyncing, reconciling or stunned gun is
    // not ours to grant to, and a lost link means the write goes nowhere: in all of them the refill is
    // abandoned rather than paused, so it re-earns its delay once the player is back.
    if (this._standDown(GATE.shieldRegen, now)) {
      // ⚠ Polish review 2026-09-18: restamping the quiet clock is what makes "abandoned, not paused" TRUE.
      // Clearing `_shieldRegen` alone put the next tick straight back at the top with the delay long since
      // served, so the refill resumed instantly and said `shield_charging` a SECOND time for one refill. A
      // stun, a resync, a reconcile and a BLE blip are all ordinary mid-match events. Only an abandoned
      // refill restamps: a stand-down that interrupts the WAIT does not keep pushing the clock out.
      if (this._shieldRegen) this._shieldQuietAt = now;
      this._shieldRegen = null; return;
    }
    if (this.shield >= this.maxShield) { this._shieldRegen = null; return; }   // nothing to do (the charged edge is `_onHp`'s)
    // The heartbeat runs while the shield is gone and the refill is not due yet. Asked BEFORE the refill
    // starts and answered here rather than at the top, because a heartbeat written in the same tick as
    // `shield_charging` is exactly the "it stops when the recharge starts" that Tony asked for, broken.
    if (this._shieldGaveUp || now - this._shieldQuietAt < SHIELD_REGEN_DELAY_MS) {
      // ⚠ `_shieldDown` says the shield BROKE this life, which is the right latch for the break cue and the
      // wrong one for the heartbeat: a hit that abandons a refill half way up leaves 40 of 70 on the pool,
      // and the gun went on saying the shield was gone. The heartbeat follows the POOL. And a refill that
      // GAVE UP is one nothing can fix, so replaying N74 every 1.94 s for the rest of the life is noise.
      // docs/announcer.md: a beat that would still be sounding when the refill starts is not begun, so "Shields charging"
      // finds the gun free (the heartbeat is a clip in the gun's FIFO, and it would hold that line back).
      const period = this._shieldLoopPeriod();
      if (this._shieldDown && this.shield === 0 && !this._shieldGaveUp && !this._shieldRegen
        && !(period > 0 && !this._shieldGaveUp && now + period > this._shieldQuietAt + SHIELD_REGEN_DELAY_MS)) this._shieldLoopTick(now);
      return;
    }
    if (!this._shieldRegen) {
      const step = this._shieldRegenStep(), need = Math.max(1, Math.ceil((this.maxShield - this.shield) / step));
      // `from`/`step`/`fullAt` are published (`state().shieldRegen`) so the phone draws the fill from them (F349)
      this._shieldRegen = { startedAt: now, nextAt: now, grants: 0, from: this.shield, step, fullAt: now + (need - 1) * SHIELD_REGEN_STEP_MS };
      this.log(`shield recharge: ${this.shield}/${this.maxShield} after ${Math.round((now - this._shieldQuietAt) / 1000)}s without damage`, 'lk');
      // C4 (Tony's match 2026-09-24: a 72 ms refill spoke 4.1 s of audio): say it only when the refill will take longer
      // than SHIELD_CHARGING_MIN_MS, reckoned from the grants it needs at SHIELD_REGEN_STEP_MS each.
      const refillMs = Math.ceil(Math.max(0, this.maxShield - this.shield) / this._shieldRegenStep()) * SHIELD_REGEN_STEP_MS;
      if (refillMs > SHIELD_CHARGING_MIN_MS) this._announceStatus('shield_charging');
      else this.log(`shield recharge: ${refillMs} ms to refill, too short to announce`, 'li');
    }
    const r = this._shieldRegen;
    if (now < r.nextAt) return;
    if (r.grants >= SHIELD_REGEN_GRANTS + SHIELD_REGEN_MAX_GRANTS_SLACK) {
      // The gun has taken a full pool's worth of grants and still does not report full. Stop rather than
      // write at it forever: either the echoes are lost (the pool is fine and the next `$HP` will say so) or
      // the ceiling is not what the head said, and neither is fixed by more writes.
      //
      // `_shieldGaveUp` is what makes that STICK. Clearing `_shieldRegen` alone put the next tick straight
      // back at the top with the delay long since served and a fresh grant counter -- the cap counted to ten
      // and then started again, forever, which is the failure it exists to prevent. The player earns another
      // refill by taking a hit or starting a life, both of which restamp the quiet clock.
      this._shieldRegen = null; this._shieldGaveUp = true;
      this.log(`shield recharge gave up after ${r.grants} grants -- the gun still reports ${this.shield}/${this.maxShield}`, 'le');
      return;
    }
    r.grants++; r.nextAt = now + SHIELD_REGEN_STEP_MS;
    this._write([`$LIFE,0,0,${r.step},*`], `shield regen grant ${r.grants}`);
  }
  /** F349: one recharge grant, so a full pool takes SHIELD_REGEN_GRANTS writes. The gun clamps the last at t5. */
  _shieldRegenStep() { return Math.max(1, Math.ceil((this.maxShield || 0) / SHIELD_REGEN_GRANTS)); }
  /** S45: the heartbeat, replayed for as long as the shield is down and the recharge has not started. A LOOP
   *  the node drives, because the gun has no looping `$PLAY` -- the same shape as the hill possession tick,
   *  and for the same reason: a clip relaunched faster than it runs stacks and drifts (F74). The period is
   *  the clip's own length, so each replay lands as the last one ends. `''` = the host turned the loop off. */
  _shieldLoopPeriod() {
    const cm = this.frames && this.frames.cue_ms;
    return cm && Object.prototype.hasOwnProperty.call(cm, 'shield_loop') ? cm.shield_loop : SHIELD_LOOP_MS;
  }
  _shieldLoopTick(now) {
    const f = this.frames && this.frames.cues && this.frames.cues.shield_loop;
    if (!f) return;
    const period = this._shieldLoopPeriod();
    if (!(period > 0)) return;
    if (this._shieldLoopAt && now - this._shieldLoopAt < period) return;
    // C3 (Tony's match 2026-09-24): the heartbeat is a body sound outside the announcer queue, but it shares the gun's
    // one FIFO. It never starts while the gun still holds a clip (a must-hear line included, for that line's length) or
    // while any announcer item waits; once written it is a clip in the model, so a kill confirm flushes it.
    if (this._gun.outstanding(now) > 0 || this._ann.queue.length) return;
    // F439 (brx1 bench 2026-10-02, UNPROVEN): a beat went out in the same instant as the low-health alert, before that
    // line reached the model, and Tony heard it AFTER the death scream. So no beat while a play write waits or is in
    // flight, while the critical line waits, while dead, or before the scream ends. The next life restarts it.
    if (!this.alive || now < (this._screamUntil || 0) || this._pendingHurtWrite || this._gun.holding()) return;
    this._shieldLoopAt = now;
    this._write([f], 'shield down heartbeat');   // recorded in the gun's audio FIFO by `_audioWrite`
  }
  /** S29: the pool reached its ceiling -- the refill is over and the shield is no longer down. The CUE for
   *  this moment is `_onHp`'s (`shield_online`), because only the gun's own frame proves the pool is full. */
  _shieldCharged() {
    if (this._shieldRegen) this.log(`shield recharged to ${this.maxShield} in ${this.now() - this._shieldRegen.startedAt} ms`, 'lk');
    this._shieldRegen = null; this._shieldDown = false; this._shieldLoopAt = 0; this._shieldGaveUp = false;
  }

  // ---------- F272: affirmative gun lock-up detector ----------
  /** Count one proof-of-life read only after the serialized BLE writer says it landed. A rejected/false write
   *  is transport failure, not an unanswered gun, and can never contribute to a lock verdict. */
  _sendGunProbe(n, now) {
    const token = ++this._gunProbeSeq;
    const pending = this._gunProbe = { token, n, requestedAt: now, writing: true };
    const retry = message => {
      if (!this._gunProbe || this._gunProbe.token !== token) return;
      this._gunProbe = null; this._gunProbeRetryAt = this.now() + GUN_RECOVERY_RETRY_MS;
      this.log(message, 'le');
    };
    const settle = ok => {
      if (!this._gunProbe || this._gunProbe.token !== token) return;
      if (ok === false || this.phase !== 'live' || !this.spawned || !this.alive || !this.bleUp || this.gunLocked) {
        if (ok === false) retry(`gun liveness probe ${n} did not reach the gun — not counted`);
        else this._gunProbe = null;
        return;
      }
      this._gunProbeRetryAt = 0; pending.writing = false; pending.sentAt = this.now();
    };
    const failed = e => retry(`gun liveness probe ${n} write failed — not counted: ${e && e.message || e}`);
    // Use the common solicitation path: an answering $HP proves liveness, but it is not evidence that an
    // independently unanswered trigger suddenly worked, so F208/F264's no-fire evidence must survive it.
    const started = () => {
      if (!this._gunProbe || this._gunProbe.token !== token) return;
      this._queryAt = this.now(); this._probeSeen = {};
    };
    const r = this._askGun(`gun liveness probe ${n}/2`, { deferClock: true, onStart: started });
    if (r === null) { this._gunProbe = null; return; }
    if (r && typeof r.then === 'function') r.then(settle, failed);
    else { if (r !== false) started(); settle(r); }   // a synchronous writer has no queue to invoke `onStart` for it
  }

  _gunLockTick(now) {
    if (this.gunLocked) return;
    if (this.phase !== 'live' || !this.spawned || !this.alive || !this.bleUp || this.rc.infersNothing || this.resync || this.tutorial || this._cure || this._operatorResyncPending) {
      this._gunProbe = null; return;
    }
    const p = this._gunProbe;
    if (!p) {
      if (now < this._gunProbeRetryAt) return;
      if (this._queryAt && now - this._queryAt <= QUERY_REPLY_MS) return;   // let an F264 read finish before owning the shared reply token
      const silentSince = Math.max(this.lastGunFrameAt || 0, this._gunLifeAt || 0);
      if (silentSince && now - silentSince >= GUN_SILENT_MS) this._sendGunProbe(1, now);
      return;
    }
    if (p.writing) return;
    if (p.n === 1) {
      if (now - p.sentAt >= GUN_PROBE_GAP_MS) this._sendGunProbe(2, now);
      return;
    }
    if (now - p.sentAt < GUN_PROBE_REPLY_MS) return;
    this._gunProbe = null;
    this.gunLocked = { at: now, match_id: this.matchId };
    this.moment = { kind: 'gun_locked', at: now };
    this.log('*** gun locked: two all-zero LIFE probes went unanswered — player must power-cycle ***', 'le');
    if (this.onGunLock) { try { this.onGunLock(this.gunLocked); } catch (_) { /* evidence is best-effort, never the verdict's problem */ } }   // F695
    this._changed();
  }

  /** A power-cycle erased the head. Keep the player model alive and the durable instruction visible until the
   *  serialized writer confirms the replacement head landed; only that success books the recovery DOWN and
   *  starts its respawn clock. Failed transport retries are paced and capped; another relink resets the budget. */
  _beginGunRecovery() {
    this._gunRecovery = { attempts: 0, writing: false, nextAt: this.now() };
    this._gunRecoveryWrite();
  }

  _gunRecoveryWrite() {
    const recovery = this._gunRecovery;
    if (!recovery || recovery.writing || !this.gunLocked || !this.bleUp || this.phase !== 'live' || !this.frames) return;
    if (recovery.attempts >= GUN_RECOVERY_MAX_WRITES) return;
    const token = ++this._gunRecoverySeq;
    recovery.attempts++; recovery.writing = true; recovery.token = token;
    const failed = detail => {
      if (!this._gunRecovery || this._gunRecovery.token !== token) return;
      this._gunRecovery.writing = false;
      this._gunRecovery.nextAt = this._gunRecovery.attempts < GUN_RECOVERY_MAX_WRITES ? this.now() + GUN_RECOVERY_RETRY_MS : null;
      this.log(`locked-gun recovery head did not land (${detail}); ${this._gunRecovery.nextAt == null ? 'retry budget spent — power-cycle/relink again' : 'will retry'}`, 'le');
      this._changed();
    };
    const landed = ok => {
      if (!this._gunRecovery || this._gunRecovery.token !== token) return;
      if (ok !== true) { failed(`writer returned ${String(ok)}`); return; }
      // Only a confirmed head may start the respawn clock. Until this point the player remains alive in the
      // engine model but unable to play, with the lock takeover explaining the required recovery action.
      if (this.alive) this._death(true, 'gun_recovery');
      this._gunRecovery = null; this.gunLocked = null;
      this.log('locked gun relinked — full head restored; normal respawn path running', 'le');
      this._changed();
    };
    const r = this._writeHead('locked-gun recovery head');
    if (r && typeof r.then === 'function') r.then(landed, e => failed(e && e.message || e)); else landed(r);
  }

  _gunRecoveryTick(now) {
    const r = this._gunRecovery;
    if (r && !r.writing && r.nextAt != null && now >= r.nextAt) this._gunRecoveryWrite();
  }

  // ---------- clock tick (call every ~250 ms) ----------
  tick() {
    const now = this.now();
    this._awakeAt = now;             // §3.11: the heartbeat IS the proof the webview is running (see resume())
    this._cardTick(now);              // F400 final: the switch card's span, on EVERY tick so a death mid-card closes it at once
    this._takeoverLatch(now);         // ARCH-2: a takeover drawn over REDEPLOYED ends it for good, seen on every tick
    if (this._rebootQ && this._rebootQ.waitBusy) { if (now - this._rebootQ.at >= QUERY_REPLY_MS) this._rebootSend(this._rebootQ); }   // F532: the shared query was busy
    else if (this._rebootQ && (this._rebootQ.sentAt != null ? now - this._rebootQ.sentAt > QUERY_BODY_MS : now - this._rebootQ.at > HEAD_WRITE_CAP_MS)) this._rebootRetry(this._rebootQ, 'no $QUERY status answer');
    this._gunRecoveryTick(now);       // F272: paced, bounded full-head retry while the durable instruction stays up
    this._gunLockTick(now);           // F272: silence -> two proved writes -> durable lock-up verdict
    // B4: the link watchdog. `bleUp` otherwise only ever goes false from the native disconnect callback —
    // a link the OS still calls "connected" but that has gone silent (no $HIR, no $BUT, not even the
    // ~30 s $VOLTS telemetry) would sit at `bleUp:true` for the rest of the match. Fire once the silence
    // clears LINK_STALE_MS and let `onGunStale` (BrxLink) force the radio to actually let go and retry —
    // falling back to a local `onBleDropped()` when nothing is wired (demo/tests), so the drop is at
    // least surfaced even without a real link to cycle.
    // ⚠ `this.linkWatchdog` ships FALSE (see LINK_WATCHDOG_ENABLED): until F163 is benched, silence is
    // left alone rather than paid for with a RECONCILE_MS disarm.
    if (this.linkWatchdog && this.bleUp && this.lastGunFrameAt && now - this.lastGunFrameAt >= LINK_STALE_MS) {
      const silentMs = now - this.lastGunFrameAt;
      this.lastGunFrameAt = now;   // don't refire every tick while the forced reconnect runs its course
      this.log(`gun link silent ${Math.round(silentMs / 1000)}s — forcing a reconnect`, 'le');
      if (this.onGunStale) this.onGunStale(); else this.onBleDropped();
    }
    this._expireMagazineQuery(now);
    this._checkEcho();
    this._operatorResyncTick(now);   // F287: also cancels outside LIVE, so a phase change cannot strand it
    if (this.loadoutAck && now - this.loadoutAck.t > 4000) { this.loadoutAck = null; this._changed(); }
    if (this.pendingVoice && !this.pendingVoice.sent && now - this.pendingVoice.at >= VOICE_DEBOUNCE_MS) this._flushVoice();
    if (this.pendingVoice && this.pendingVoice.sent && now - this.pendingVoice.at > 6000) { this._voiceSent.delete(this.pendingVoice.id); this.pendingVoice = null; this._changed(); }   // MC never answered: show the voice MC holds
    if (this.voiceAck && now - this.voiceAck.t > 4000) { this.voiceAck = null; this._changed(); }
    if (this._pickDue && now - this._pickDue.at >= PICK_DEBOUNCE_MS) this._flushPick('debounce');   // A26: the last row tapped in the window goes now
    if (this.pendingPick && now - this.pendingPick.at > 6000) { this.pendingPick = null; this._changed(); }   // MC never answered — drop the optimistic row
    // F147: past TRYOUT_ARM_MAX_MS with no confirming $ALCD/$LCD, resolve it HONESTLY (polish-loop pass 2)
    // rather than silently claiming the same gun-confirmed EQUIPPED — `tryoutUnconfirmed` is what tells
    // hud.js to keep saying so (EQUIPPED · UNCONFIRMED, muted, its own glyph) instead of a settled ✓.
    // Pass 3 (MEDIUM): carries `{tab, kind}` (never just a bare flag) so hud.js can tell WHICH row this
    // was ever about — otherwise a perk picked after a timed-out weapon arm inherited the same badge on a
    // row that was never arming anything (`tryoutUnconfirmed` used to outlive the weapon it described).
    // The real duration has never been bench-timed, same as the live SWITCHING timeout this mirrors.
    if (this.tryoutArming && now - this.tryoutArming.at > TRYOUT_ARM_MAX_MS) {
      this.tryoutUnconfirmed = { tab: this.tryoutArming.tab, kind: this.tryoutArming.kind };
      this.tryoutArming = null;
      this.log('try-out arm timed out — resolved UNCONFIRMED (no confirming ammo report)', 'li'); this._changed();
    }
    if (this.phase === 'armed' && this.start) {
      const rem = this.goLiveT - now;
      // Runway cues are EDGE-triggered: fire only when crossing the threshold from above. With a runway shorter
      // than a threshold the stale cue is skipped — firing them all at arm time stacked three copies of the
      // counting track on the gun ("10, 9, 8, 10, …", bench 2026-08-25).
      const prevRem = this._prevRem != null ? this._prevRem : rem;
      this._prevRem = rem;
      const edge = (ms) => prevRem > ms && rem <= ms;
      if (edge(30000)) this._cue('runway_30');
      if (edge(20000)) this._cue('runway_20');
      if (edge(10000)) this._cue('runway_10');
      if (rem <= 9000 && rem > 3000) { const s = Math.ceil(rem / 1000); const k = `tick${s}`; if (!this.cuesFired.has(k) && this.frames && this.frames.cues && this.frames.cues.tick) { this.cuesFired.add(k); this._write([this.frames.cues.tick], 'tick'); } }
      if (rem <= 3000) this._cue('countdown');
      if (rem <= PRE_ARM_TABLE_MS && this.bleUp && !this.resync) this._preArmTable();   // 2026-09-19: hittable at go-live, not after it
      if (rem <= 0 && this.bleUp && !this.resync) this._spawn(false);
      this._changed();
    }
    if (this.phase === 'live') {
      if (this.endT && now >= this.endT) { this._endLocal('time-expiry'); return; }
      const hillBadge = this._lanes?.obj?.hill;
      if (hillBadge && this._laneAge(hillBadge.at, now) >= LANE_HILL_CLEAR_MS) {
        const { hill: _hill, ...obj } = this._lanes.obj;
        this._lanes.obj = obj;
        this._changed();
      }
      // F272 recovery is a hard gameplay stand-down. The model intentionally stays alive until the replacement
      // head is confirmed, but no poison/shield/recoil/poll/death clock may run behind that instruction.
      this.hl.ownTick(now);   // own_change reports what the phone hears, so it runs before the gun-lock stand-down
      if (this.gunLocked) return;
      // Recovery: a cold boot / resync can land us DOWN (alive false) with no death time — deadAt is not
      // persisted, and resync observes a dead gun without stamping one. Without a deadAt the respawn logic
      // (timer, scanner hint, revive gate) all bail, so a recovered player is stuck with no way back
      // (bench 2026-09-04: "it isn't sensing the respawn station"). Stamp it: they are down as of now.
      this.rc.tick(now);   // S7.1: the reconcile window ends on the clock
      // F493: a burst still queued holds both; past the cap it lets go, and the timers run from then.
      if (this._lifeBurst && !this._lifeBurst.sent && !this._lifeBurstWaiting(now)) this._lifeBurstSent(this._lifeBurst, `not sent in ${LIFE_BURST_HOLD_MAX_MS} ms`, true);
      const burstQueued = this._lifeBurstWaiting(now);
      if (this._armPending && !burstQueued && this.bleUp && !this.rc.ownsRearm && now - this._armPending.at >= (this._armPending.until != null ? this._armPending.until : SPAWN_PROTECT_MAX_MS)) this._armLife(this._armPending.shotEnds === false ? 'protection over' : 'cap');   // F209; 2026-09-19 profiles
      if (this._triggerPending && !burstQueued && this.bleUp && !this.rc.ownsRearm && now >= this._triggerPending.due) this._triggerLive('weapon delay over');   // 2026-09-19
      this._noFireTick(now);   // F208
      this._cureTick(now);     // F264: and once `no_fire` is concluded, ASK the gun, then act on the answer
      this._pollTick(now);     // F264: ...and ask it every QUERY_POLL_MS anyway, so nobody has to pull a dead trigger first
      this._spawnProbeTick(now);   // F264: ...and once a life, read back the biggest write of that life
      this._poolRepairTick(now);   // F341: ...and when the pools it read back are wrong, repair them and read again
      // B5's settle window HOLDS an unattributed zero-HP frame rather than manufacturing a phantom death
      // out of a stale echo. A REAL death inside that window with no latch — grenade or station damage
      // (neither carries an $HIR to latch onto), or an $HIR simply lost — was then dropped forever:
      // `_onHp` had already written hp 0 while `alive` stayed true and `deadAt` stayed 0, the respawn
      // clock requires `!alive`, and a dead gun sends no further zero-HP frames. The player spent the
      // rest of the life a zombie at 0 HP: no DOWN screen, no respawn, no death fact for MC to score.
      // So re-examine it once the window has expired — the evidence (hp 0, on the wire) never went away,
      // only the reason to distrust it. The spawn-camp case is untouched: a FRESH latch clears
      // `_deathPending()` outright, so `_onHp` still takes that death immediately with the shooter
      // named. Held off during resync/reconcile, where the engine deliberately infers nothing and the
      // gun's own report is what moves state; the next tick after either ends catches it.
      if (this.hp === 0 && this.alive && !this.resync && !this.rc.infersNothing && !this._deathPending(true)) this._death(false);
      if (!this.alive && !this.deadAt && !this.resync && !this.rc.infersNothing) { this.deadAt = now; this.log('recovered while down — respawn clock started', 'li'); }
      if (this.endT) {   // A11.4 clock callouts from the node's own synced end time: edge-triggered, once each
        const left = this.endT - now, prev = this._prevLeft != null ? this._prevLeft : left; this._prevLeft = left;
        for (const [ms, k] of [[60000, 'time_60'], [30000, 'time_30'], [10000, 'time_10']]) {
          if (prev > ms && left <= ms && !this.cuesFired.has(k)) { this.cuesFired.add(k); this._announceAlert(k, k === 'time_60' ? 'ONE MINUTE LEFT' : k === 'time_30' ? '30 SECONDS' : '10 SECONDS'); }
        }
      }
      if (!this.alive && this.deadAt && this.timedRespawn && this._respawnLeftMs(now) === 0 && this.bleUp && !this.resync && !this.rc.infersNothing) {
        const rs = !!this._resyncRevive; this._resyncRevive = false; this._revive(rs);   // §3.10: a resync re-arm is flagged respawn{resync:true}
      }
      // utility.md §4: a scanner respawn with the presence gate revives the moment the player has dwelt at
      // their team's respawn station past the delay. The trigger gate (default) waits for $BUT,0,1 instead.
      if (this.respawnType === 'scanner' && this.respawnGate === 'presence') {
        const st = this._stationRevivable(now); if (st) { this._resyncRevive = false; this._revive(false, st.id); }
      }
      if (this.stunned && now >= this.stunned.until) this._stunRestore('expired');   // F15: the stun timer -- restore the LIVE counts
      this._poisonTick(now);           // S16: the poison tick clock (spec/node.md §3.17)
      if (this.smoke && now >= this.smoke.until) this._smokeClear('expired');   // S53: the gun's own ~6 s timer has given accuracy back
      this._reassertDeathBlink(now);   // A11.6: keep the headset out-blink lit through a long DOWN (colour opt-in only)
      this._teamRepaintTick(now);      // F68: a periodic repaint that survives a miss the wire never reports (S42)
      this._recoilTick(now);           // S42: recoil recovery + the one accuracy writer/verify loop
      this._downRearm(now);            // §3.2: one $HLOOP rearm after the hands-off window (belt-and-braces; the native flash is already running)
      this._gunReadoutTick(now);       // A16 §3.1: revert the gun-body readout to rest once its hold has run out
      this.am.reloadTick(now);         // F123: end a takeover the gun stopped feeding — and BOOK whether the mag actually came back
      this._shieldTick(now);           // S29: the shield recharge, and the heartbeat while the shield is gone
      this.pu.tickAnnounce(now);       // A56: the powerup spawn announcements (inert without items)
      this._audioSync(now);
      if (this._ann.tick(now)) this._changed();   // docs/announcer.md: the next queued line or banner, once the one on air is done
      this.pu.tick(now);               // A56: the claim's dwell, the overshield grant's protection end, an unanswered switch-back
      this._hillTick(now);             // the possession tick on OUR 3 s clock, and the >= 2-missed-beacon presence expiry
      this._reportPossession(now);     // and the possession CLOCK, which is what the mode is scored on
      if (this.moment && now - this.moment.at > 4000) { this.moment = null; }
      if (this.card && now - this.card.at > 4000) { this.card = null; }
      if (this.callout && now - this.callout.at > CALLOUT_WINDOW_MS) { this.callout = null; }   // S57: the HUD chip's own lifetime, independent of `moment`'s
      if (this.hillCallout && now - this.hillCallout.at > CALLOUT_WINDOW_MS) { this.hillCallout = null; }   // QA-05: the same lifetime
      this.am.switchTick(now);         // bind the trigger once a swap's time is up; close SWITCHING after its window
      this._ventFlush();               // a held re-equip whose lock has gone (a new life, an ended match)
      this._bindTick(now);             // Tony 2026-11-08: the gun's trigger binding follows the phone (Codex: a lost write heals)
      this._changed();
    }
    if (this.resync) this._resyncTick();
  }

  /** `selfHit` (F438): the pools held just before our own shot killed us. The revive writes the same burst a timed
   *  respawn does, ending in a `$LIFE` that drains back to those pools, and to MC and the HUD it never happened: no
   *  respawn fact, no REDEPLOYED moment, and the life's ledger and spawn-kill clock carry on. */
  _revive(resync, stationId = null, operator = false, /** @type {any} */ selfHit = null) {
    this.am.dropReload(); this.held = {}; this._buttonUp = {};   // a reload that started in the last life does not follow you into this one, and no button is held across a death
    if (!this.frames) return;
    // F529 (Codex review): the last head write failed, so the gun may hold no head; every respawn writes it first.
    if (this._rebootQ && this._rebootQ.down) this._rebootQ = null;   // F532 down: the revive settles the check (the head goes first below while unproven)
    if (this._headCleared && this.bleUp && this.frames.head) this._writeHead('head (before the revive: the last one failed)');
    if (!selfHit) this.pu.onReviveStart();   // a live respawn also retires a delayed empty switch-back; F438 r4: a self-kill never happened, so it loses no pickup
    const down = this.frames.headset && this.frames.headset.down;
    if (down && down.stop) this._write([down.stop], 'down stop');   // §3.2: `$HLOOP,0,0,*` before $SPAWN — belt-and-braces, $SPAWN clears the loop on its own
    this._downRearmSent = false;   // §3.2: fresh rearm gate for the next life
    const sp = selfHit ? { frame: null, tag: '' } : this._pickCue('respawned');   // A15.2: the spawn line rides in the revive write (one line, never two); F438 polish: a self-hit revive says nothing
    const ps = this._pickFrame('pset_pool');   // A15.3: a fresh death scream for this life, written before $SPAWN
    if (ps.frame) this.pu.setPset(ps.frame);   // A56: ...and, at the preset shield max, it undoes an overshield's raised one
    // A17: a fresh $SIR table too, so the sound a given WEAPON makes on us changes between lives. It rides the
    // REVIVE write and not the first spawn deliberately -- the player is already down and waiting here, whereas the
    // spawn write is on the critical path and the headset needs its settling gap (F13). Re-sending $SIR rows is the
    // F11 REPAIR path, so this cannot cost us the table; the rows differ only in their sound tokens.
    // F209: a protected bundle does NOT write the take here; `_armLife` writes it once the gun can fire.
    const sir = this._protectsSpawn() ? [] : this._pickTable('sir_pool');
    // F206: the gun keeps ONE team byte, and the `pset_pool` $PSET above carries the ARMING team. A player
    // an infection flip has TURNED revives with the flip's own burst, which ends on the team they joined;
    // `frames.revive` would put them back on the arming team.
    // 2026-09-19: the respawn profile. A station revive protects, maps the trigger at once and shows the shield; every
    // other revive (timed, operator, resync, a turned player) is a timed life that holds the trigger for the weapon delay.
    const rp = this._respawnProfile();
    const tf = (rp && rp.team_flip) || this.frames.team_flip;
    const flipped = this._turned && tf && tf[String(this.teamTid)];
    const kind = rp && stationId != null && !flipped ? 'station' : 'timed';
    const revive0 = flipped || (rp ? (kind === 'station' ? rp.revive_station : rp.revive) : this.frames.revive);
    // Polish 2026-10-03: a self-kill costs nothing, so it gives nothing either. The burst's own `$AMMO` rows carry the
    // live counts, in the same write (`pu.reconcileRearm`'s reason: a separate restore lets the full magazine echo first).
    // Pickup slots are left to the held heavy below: a slot the node holds nothing in keeps compile's empty row.
    const puSlots = new Set(((this.config && this.config.powerups) || []).map(p => +p.slot));
    const keepAmmo = selfHit && !selfHit.refill ? Object.fromEntries(Object.entries(selfHit.ammo || this.am.liveAmmo()).filter(([sl]) => !puSlots.has(+sl))) : null;   // F640 (3): a head heal hands in the counts it saved
    const revive = keepAmmo ? revive0.map(f => { const t = f.startsWith('$AMMO,') ? f.split(',') : null; const k = t && keepAmmo[+t[1]]; return k ? `$AMMO,${t[1]},${k[0]},${k[1]},${t.slice(4).join(',')}` : f; }) : revive0;
    // F438 r4: a self-hit revive keeps a held heavy (the node still tracks it), its charges in its own `$AMMO` row (`burstWithHeld`, as the reconcile re-arm), never the zero.
    const keep = selfHit ? this.pu.held : null;
    const armed = keep ? burstWithHeld(revive, keep) : revive;
    // Cross-lane review 2026-10-04 #5: a lethal self-hit inside a stun. F438 says the self-kill never happened, so the stun
    // it interrupted goes on: the revive does NOT end it. The revive's `$SPAWN` re-arms the gun, so every `$AMMO` row of
    // its burst goes out at 0/0 (the stun's own disarm, in the same write) and the gun stays disarmed until the stun's
    // expiry restore, which writes `stunned.ammo` (and the held heavy's count as it is then). Ending the stun here instead
    // would hand a stunned player a working gun early, purely for having shot themselves.
    const stunHolds = !!(selfHit && this.stunned);
    // F687 (bench 2026-11-22, P19): the gun plays its own spawn sound on `$SPAWN`, so a head heal (a rebooted gun, a failed
    // head write) gave a player who never died a respawn sound. A `$PLAYX` right after `$SPAWN` silences it (bench
    // 2026-08-25), and no `$PLAY` follows for PLAY_SETTLE_MS (F678: a stop swallows a line written right behind it).
    const quiet = !!(selfHit && selfHit.heal);
    const held = stunHolds ? zeroAmmoRows(armed) : armed;
    const burst = quiet ? withStopAfterSpawn(held) : held;
    const life = this._lifeSeq = (this._lifeSeq || 0) + 1;   // pl3: a lost write is only this life's news
    const fill = this._spawnShieldFill();   // F348: a Shields life starts at full shield
    // F438: the revive leaves full health and armour and the fill's shield; the drain takes back the difference, per pool
    // (a negative floors at 0 and never spills, docs/manual/dev.md `$LIFE`). Never a heal: a self-kill costs what it cost.
    const selfDrain = selfHit ? [selfHit.health - this.maxHp, selfHit.armor - this.maxArmor, selfHit.shield - (fill.length ? this.maxShield : 0)].map(d => Math.min(0, d)) : null;
    // F438 r4: an overshield survives a self-kill. The burst's pool `$PSET` lowers the shield max, so the raised one
    // and the absolute pools (token 4 = 2, as the grant) go last in place of the drain.
    const osPset = selfHit ? this.pu.overshieldPset() : null;
    const drain = osPset ? [osPset, `$LIFE,${selfHit.health},${selfHit.armor},${selfHit.shield},2,*`]
      : selfDrain && selfDrain.some(d => d < 0) ? [`$LIFE,${selfDrain[0]},${selfDrain[1]},${selfDrain[2]},*`] : [];
    // docs/announcer.md: the dead queue ends here. Only my kill confirm and the lead change survive it, and they wait for
    // the spawn line; a `$PLAYX` in the revive write cuts the line on air (its unsaid rest is kept if it is one of those).
    // F687 review: a heal's stop cuts the line on air when it reaches the gun, so the announcer hears of it then (`_writeLife` `onStop`).
    if (!quiet && (!selfHit || burst.includes(PLAYX))) this._ann.respawn(this.now(), burst.includes(PLAYX));   // F438 polish: no death, so no dead queue to end, unless the burst's own stop cuts a line
    const pre = [...(ps.frame ? [ps.frame] : []), ...sir], post = sp.frame ? [sp.frame] : [];
    this.activeSlot = 0;   // Codex 2026-11-08: the burst's `$BMAP,0` binds the new life's slot (engine.js `_bindRows`), set before it
    if (quiet) this._gun.hold(this.now() + PLAY_SETTLE_MS);
    this._writeSpawnBurst([...pre, ...burst, ...post], fill, 'revive' + (flipped ? ' (turned)' : '') + this._lineTag(sp) + (ps.frame ? ` + scream ${ps.id}${ps.tag}` : '') + (sir.length ? ` + hit audio ${sir.length}r` : '') + (fill.length ? ` + shield pool ${this.maxShield}` : '') + (drain.length ? ' + F438 self-hit drain' : ''), life, drain, stunHolds ? [...pre, ...(quiet ? withStopAfterSpawn(armed) : armed), ...post] : null, false, quiet ? () => this._ann.respawn(this.now(), true) : null);   // X3: the line before the fill; r1 C1: the armed burst for an F416 re-send
    this.hurtFired = false; this._hurtSent = false;
    this._pendingHurtWrite = false;
    // pl3 (2026-09-17): a swap or a heat reading from the last life must not follow the player into this one. An
    // operator respawn of a LIVE player skips `_death`, which is the only other place `switching` was cleared, so a
    // stale swap could flip the slot a second later, and a stale lockout reading kept OVERHEAT up. stage.py `_after_spawn` clears the same.
    this.am.cancelSwap(); this.am.forgetHeat();
    // ARCH-2 review r2: the cancelled swap's switch card ends with it, so it never outranks this life's REDEPLOYED
    { const S = this._cardSpans, last = S && S[S.length - 1]; if (last && last.to == null) last.to = this.now(); }
    this._activeCard = null;   // ...and so does its ACTIVE bubble (gate r1: a self-hit revive leaves `moment` as it was)
    this._holdAccuracyWrites('revive');   // the revive write owns `$AMMO` until the gun has answered it
    this._lastTeamRepaintAt = this.now();   // F68: as at spawn — the respawn flash is this life's first paint
    this.am.forgetCounts(); this.activeSlot = 0;   // both maps: a stun before the first shot of a NEW life must snapshot this life's reserve, not the last one's (polish review 2026-09-11)   // assumption (hardware-UNVERIFIED): a revive puts the gun back on slot 0
    this._accuracyOffset = 0; this._nativeAccUntil = 0; this._nativeAccWhy = null;   // the revive's `$SPAWN` clears every `$TMP`
    // #5: under a stun the account keeps the LIVE counts with no echo window, as `_stun`'s own disarm leaves it: the gun's
    // echo of the zeros is dropped while stunned (ammo.js `onAmmo`), and `liveAmmo()` must still read the real counts.
    if (stunHolds) this.am.restore(keepAmmo);
    else this.am.acctWroteRows(burst, keep ? sl => sl === keep.slot : null);   // bug 3a: every `$AMMO` row of the burst echoes (brx1, 2026-10-02); `keepHeld` books the heavy's
    if (keepAmmo) for (const [sl, [mag, res]] of Object.entries(keepAmmo)) this.am.setPrev(sl, mag, res);   // polish 2026-10-03: the counts the burst carried
    if (keep) this.pu.keepHeld(keep, stunHolds); else this.pu.onRevive(revive);   // A56: a heavy held at the death is gone; slot 0 is re-equipped behind the revive burst (F438 r4: a self-kill keeps it)
    this._recoilArm('revive');   // S42: a respawn resets to the weapon's ceiling
    // F438 polish r1: a self-hit revive is the same life, so an enemy's poison keeps ticking and a smoke keeps its clock.
    // ⚠ Unbenched: the revive's `$SPAWN` clears every `$TMP`, so the gun may have dropped the smoke's accuracy hold already.
    if (!selfHit) { this._poisonClear('respawn'); this._smokeClear('respawn'); this.gunAcc = null; this._accZeroAt = null; this._smokeHirAt = null; this._dotEcho = null; this._dotKill = null; }   // S16/S53: a new life carries neither
    if (!selfHit) this._resetLifeLedger();   // S56: nor does the "what hit me" ledger (F438: a self-hit revive is the same life)
    this.alive = true; this.hp = this.maxHp; this.armor = this.maxArmor; this.shield = 0; this.deadAt = 0; this.killedBy = null; this.downReason = null;
    if (selfHit) { this.hp = selfHit.health; this.armor = selfHit.armor; this.shield = osPset ? selfHit.shield : Math.min(selfHit.shield, fill.length ? this.maxShield : 0); }   // F438: what the drain leaves (F438 r4: the overshield's too)
    this.poolSrc = 'model';        // R2-3: a fresh life, and again from config.health until the gun speaks
    this._prevHp = this.hp; this._prevArmor = this.armor; this._prevShield = this.shield;
    this._spawnAt = this.now(); this._gunLifeAt = this._spawnAt; this._armedThisLife = false;   // B5/F272: settle and silence clocks start with this life
    this._shotDueAt = null; this._noFirePulls = 0; this.am.endDrySpell();   // F208: a fresh life owes no shots; the RELOAD nag: and it starts loaded, so no dry spell is running
    // S29: a fresh life starts at shield 0 without the shield having BROKEN, so no heartbeat and no
    // refill in flight; the recharge delay runs from here, which is why a life's first fill lands
    // SHIELD_REGEN_DELAY_MS in and never inside the spawn write.
    this._shieldRegen = null; this._shieldDown = false; this._shieldLoopAt = 0; this._shieldGaveUp = false; this._shieldQuietAt = this.now();
    this._armAfterSpawn(false, kind);   // F209; 2026-09-19: the profile this revive used
    if (!selfHit) this._timedLifeAt = kind === 'timed' && stationId == null ? this.now() : null;   // a legacy bundle's station revive is not a timed one   // 2026-09-19: the spawn-kill window runs from a timed respawn   // F438: a self-hit revive is no respawn
    const queuedBurst = this._lifeBurstWaiting() ? this._lifeBurst : null;   // F493: the gun take and the respawn flash go from its send
    this._gunTake(queuedBurst);   // A11.7
    if (!selfHit) {   // F438: a self-hit revive tells MC and the HUD nothing; the gun's lights below still follow its `$SPAWN`
    // F289: sent at once, so MC knows of the window even if the phone dies inside it. F496: under F493 the window starts
    // when the burst reaches the gun, which may be later than now, but `protect_ms` is the WHOLE window (`p.until`, never
    // the time left), so it stays honest as a length. MC reads it only as a flag (`protect_owed`). Holding the fact back
    // to the send would leave MC blind to a respawn whose burst is stuck in the play queue when the phone dies.
    const protectMs = this._protectOwedMs();
    this.emitFact({ type: 'respawn', match_id: this.matchId, ...(resync ? { resync: true } : {}), ...(stationId != null ? { station: stationId } : {}), ...(operator ? { operator: true } : {}), ...(protectMs ? { protect_ms: protectMs } : {}) });   // A47: `operator` = MC's FORCE RESPAWN (scoring keeps the streak)
    this.moment = { kind: 'redeploy', at: this.now() };
    // ARCH-2: the REDEPLOYED takeover, kept apart from `moment` (a kill overwrites that slot). Its end is read from live
    // facts on each `state()` (`_redeployUntil`), never predicted here: a burst that goes out late moves it by itself.
    const tp = this._triggerPending;
    this._redeployCard = { life, at: this.now(), timed: !!tp, trigMs: tp ? tp.due - tp.at : 0, liveAt: null, over: false };
    if (this._lanes) this._lanes.hero = null;   // F368 (review r2 M1): a kill from the old life never draws in, nor joins, this one
    this.log(operator ? 'respawned by the operator' : resync ? 'resync respawn' : stationId != null ? `respawned at station ${stationId}` : 'respawned', 'lk');
    }
    this._eventLeds('respawned');   // A11 lights only (after the revive frames, so the burst ends on the fresh team colour); the sound went out with the revive write above
    // F493 trace port (2026-10-10): a burst still queued behind the scream carries the flash, which `_lifeBurstSent` times
    // from the burst's send. Timed from here, it reached a still-dead gun BEFORE `$SPAWN`, which then cleared it.
    if (this.frames.headset) {
      this.carrying = null; this._activeRole = null;
      // A.10 (bench 2026-10-16): on a fast respawn the gun's native death loop can start AFTER the stop sent before the
      // burst, and the headset flashed dead all life (3 of 5 at ~100 ms). The delayed headset write leads with the stop
      // again, about 1 s after `$SPAWN`. `$HLOOP` drives only the down loop, so a shield life gets the stop alone.
      const hs = this.frames.headset, stop = hs.down && hs.down.stop ? [[hs.down.stop, 0]] : [];   // no hold: a gap would move the +1.0 s respawn flash (led-language §3.1)
      const shield = !!(this._armPending && this._armPending.shield);
      const seq = [...stop, ...(shield ? [] : (hs.respawn || []))];
      const why = shield ? 'down stop' : 'respawn';
      if (seq.length) { if (queuedBurst) queuedBurst.flash = { seq, life, lg: this._lightGen || 0, why }; else this._headsetDelayed(seq, why); }
    }   // 2026-09-19: the shield IS the respawn light   // led-language.md §3.1/§5: +1.0 s after $SPAWN; A11.6: white flash then dark/team
    this._changed();
  }

  /** The history entry for the match that just ended (A24: `outcome`, `team_scores`, `best_streak`, `medals` and this
   *  node's own hill hold ride along, so a recap read off the phone days later is the same story MC told).
   *  Written at the whistle, when `result` is usually still in flight — every A24 field is then `null`, and the app
   *  PATCHES the entry by `match_id` from `onResult`. Null, never a guess: a match played before the phone learned
   *  this field has them MISSING, never wrong. */
  historyEntry() {
    const R = (this.result && this.result.match_id === this.matchId) ? this.result : null;
    const my = R && R.my && typeof R.my === 'object' ? R.my : null;
    const sc = this.score || null;
    const pick = (a, b) => (a != null ? a : (b != null ? b : null));
    let hold = null;
    try { hold = ((this._holdMatch == null || this._holdMatch === this.matchId) && this.hold && Object.keys(this.hold).length) ? JSON.parse(JSON.stringify(this.hold)) : null; } catch (_) { hold = null; }   // T2 r1: never another match's
    return {
      t: this.now(), match_id: this.matchId,
      kills: pick(my && my.kills, sc && sc.kills), deaths: this.deaths,
      assists: pick(my && my.assists, sc && sc.assists),
      accuracy: pick(my && my.accuracy, sc && sc.accuracy),
      shots: this.shots, mode: this.config ? this.config.mode : null,
      // A24 fields — every one of them null until MC says otherwise
      outcome: R ? (R.outcome || null) : null,
      win_by: R ? (R.win_by || null) : (this.config && this.config.scoring ? this.config.scoring.win_by || null : null),
      team_scores: R && Array.isArray(R.team_scores) ? R.team_scores : null,
      best_streak: pick(my && my.best_streak, sc && sc.best_streak),
      medals: (my && Array.isArray(my.medals) ? my.medals : (sc && Array.isArray(sc.medals) ? sc.medals : null)),
      possession: hold,
    };
  }

  /** `noMatch` (F529, brx3 and brx5): the match never went live here, or MC aborted it, so no result will ever come. The
   *  gun is torn down as usual, but no results screen, no RESULT PENDING, no history entry and no possession report. */
  _endLocal(why, { noMatch = false } = {}) {
    if (this.ended) return;
    this._rebootQ = null; this._magQuery = null; this._rcAgain = false;   // no query callback outlives the match
    if (this.result && this.result.match_id === this.matchId) noMatch = false;   // Codex review: MC already scored it, so it was real
    this._gun.cancelAll();
    this.ended = true; this._spawnCheck = null; this._panicked = null;   // F416 r3: the check ends with the match
    this.endAck = false; this._armPending = null; this._triggerPending = null; this._gunProbe = null; this._gunProbeRetryAt = 0; this._gunRecovery = null; this.gunLocked = null;   // F209/F272: never arm or keep a lock verdict for an ended match
    this.endedAt = this.now();   // the results screen's settle window runs from HERE, not from the result's arrival
    this._linkedSinceEnd = false;   // A81: set by markReached() once MC has this phone's post-whistle report
    this._lightGen = (this._lightGen || 0) + 1;   // no delayed $GLED/$HLED/cue step from before teardown may land after it
    this._ann.clear(); this._gun.clear();         // nor a queued announcer line or banner, nor the old audio model
    this._pendingHurtWrite = false;   // review 2026-09-19: a queued low-health alert must not survive match end
    try { if (this.onEnd && !noMatch) this.onEnd(this.historyEntry()); } catch (_) { /* history is best-effort */ }
    // The tally that decides the match is the one sent AT the whistle: it is exempt from the A6.1 end freeze
    // and clamped on MC's side instead (`mc/API.md`), so send it before the phase leaves `live`.
    if (!noMatch) this._reportPossession(this.now(), true);
    if (this.matchId && !this.endedMatches.includes(this.matchId)) this.endedMatches.push(this.matchId);
    if (this.bleUp) this._writeTeardown('end', why); else { this.pendingTeardown = 'end'; this.log(`end (${why}) owed to the gun — link down`, 'le'); }
    this.spawned = false; this.alive = false; this.downReason = null; this.resync = null; this.rc.clear(); this.start = null; this._resyncRevive = false; this.am.dropReload(); this.am.cancelSwap(); this.held = {}; this._buttonUp = {};
    this.stunned = null;   // F15: the end frames own the gun now
    this._poisonClear('match end'); this._smokeClear('match end');   // S16/S53: no life left to tick or to tell about
    this._life = this._freshLedger(); this._lastLife = null;   // S56: nor a "what hit me" ledger to carry into the next lobby
    this._recoil = null;   // S42: no more life to drive accuracy for
    this.pu.reset();       // A56: the end frames own the gun; no item survives the match
    this.ready = false;
    this.moment = noMatch ? null : { kind: 'match_over', at: this.now() };
    if (noMatch) { this.ended = false; this.endedAt = 0; this._noMatchEnd = this.matchId; this._skipKitLock = true; }   // the next game's lobby, not a results screen that never fills
    this._set('kitted');
    this.log(`match ended: ${why}${noMatch ? ' (it never went live, or MC aborted it: no result)' : ''}`, 'lk');
  }

  // ---------- F15: the host-driven stun (EMP) ----------
  /** The proven chain (FOLLOWUPS F15): a proto-8 IR word -> the victim's `$SIR,8,0,,24` row (a STATUS function: `$HIR`
   *  fires, pools do not move, no `$HP` follows) -> `$AMMO,<slot>,0,0,1,*` for every live slot -> restore. The native
   *  stun is not relied on (2/5 singles, lasts until death). Only under `config.stun` (`stunEnabled`): the stock
   *  `<8,0>` row is the charge rifle's plain damage, and a plain hit must not disarm anyone.
   *  - EXTEND, never double-restore: a second EMP inside the window pushes `until` out and writes nothing.
   *  - The restore re-sends the LIVE counts snapshotted here (last `$ALCD` per slot, else the frame's spawn
   *    values), because a `$WEAP`/`$AMMO` re-push resets ammo to the frame's numbers (F87) and a stun must not refill.
   *  - Death cancels (`_death` -> `_stunRestore('died')`, no write): `frames.revive` carries its own `$AMMO`.
   *  - A rejoin's reconcile does not end a stun (r1 S2): its window end arms nothing while the stun runs, and a stun that
   *    expires inside the window defers to that end (r1 S3). A link that is down at expiry gets no write --
   *    the relink's reconcile re-arms it.
   *  - Persisted (O9, `_save`/`_loadTimed`): a restart mid-stun keeps the time that is still left; the relink's
   *    reconcile then holds the gun disarmed and the stun's own expiry re-arms it. */
  _stun(empMs = null) {
    if ((empMs == null && !this.stunEnabled) || this.phase !== 'live' || !this.spawned || !this.alive || this.tutorial) return;
    const now = this.now(), ms = empMs == null ? this.stunMs : empMs;   // an EMP perk word carries the perk's own length
    this._nativeAccuracyHold('EMP fn-23', now + SMOKE_MS);
    if (this.stunned) {
      this.stunned.until = Math.max(this.stunned.until, now + ms);
      this.log(`⚡ stun extended: ${Math.ceil((this.stunned.until - now) / 1000)} s left`, 'li');
      this._changed(); return;
    }
    const live = this.am.liveAmmo();
    this.am.endLever('undo');   // review 2026-11-06 r2: the disarm cuts the gun's own reload, so nothing is put back
    if (this.am.reloading) this.am.reloading.cut = true;   // Codex 2026-11-08: and the phone's takeover of it holds no ALT, in the stun or after
    this.stunned = { at: now, until: now + ms, ammo: live };
    // F15 (Tony, 2026-09-18): one cue on the gun that just went dark, with the disarm -- never repeated on an extend above,
    // and never per tick (F274). F681 (bench 2026-11-22): X17 in the same write as the `$AMMO` zeros was never heard (3 of 3),
    // and alone it was. So the zeros go first and X17 follows PLAY_SETTLE_MS after them (`settleRows`), in the play queue's
    // order, so no queued write with gun rows can pass the disarm.
    this.am.noteDisarm(Object.keys(live));   // the restore's answers can still carry these zeros (bench 2026-11-08, SR11)
    const stun = this.stunned;   // review: a stun that ended inside the wait (a death, an operator respawn) gets neither part
    this._write([...Object.keys(live).map(slot => `$AMMO,${slot},0,0,1,*`), STUN_PLAY], `stun: disarm ${ms} ms`,
      { settleRows: true, shouldSend: () => this.stunned === stun });
    this._holdAccuracyWrites('stun disarm');   // a `$WEAP` + `$AMMO` restore would re-arm the gun mid-stun
    this.moment = { kind: 'stunned', at: now, data: { ms } };
    this._event('stunned');   // A11 presentation hook: no-op until a profile carries a `stunned` cue/burst
    this.log(`⚡ stunned ${ms} ms — by ${this.latch ? this.nameOf(this.latch.shooter_num) || TEAM_NAME[this.latch.shooter_team] || 'UNKNOWN' : 'UNKNOWN'}`, 'le');
    this._changed();
  }
  // ---------- The EMP perk (2026-10-24, Tony via brx1: in place of the Haze weapon) ----------
  /** `frames.emp` ({cooldown_s, duration_s}), present when a player in this match holds the perk, else null. */
  _empSpec() {
    const e = this.frames && this.frames.emp;
    return e && typeof e === 'object' && e.cooldown_s > 0 && e.duration_s > 0 ? e : null;
  }
  /** A `$HIR` on the EMP perk's cell, in a match whose guns carry its row. */
  _empWord(proto, subtype) { return proto === EMP_THROW.PROTO && subtype === EMP_THROW.SUBTYPE && !!this._empSpec(); }
  /** This player picked the EMP. A late joiner can hold the pick in a match whose guns carry no <8,1> row (no `frames.emp`). */
  _empPicked() { const lo = this.player && this.player.loadout; return !!(lo && lo.perk === 'emp'); }
  /** This player holds the EMP and the bundle says the match carries it. */
  _empHeld() { return this._empPicked() && !!this._empSpec(); }
  /** The jam a victim's phone holds: `emp.duration_s`, but never shorter than the gun's own fn-23 blind (SMOKE_MS, about 6 s
   *  on the bench), or the trigger would come back while every shot still misses. */
  _empStunMs() { const e = this._empSpec(); return Math.max(e ? e.duration_s * 1000 : 0, SMOKE_MS); }
  /** An EMP word from my own team in a team match. The wire decides: `$HIR` t4 is the thrower's immune team (its own tid),
   *  so a roster gone stale after a team flip cannot override it. Only a missing t4 falls back to the roster row for t3, the
   *  player id. FFA, and LMS or extraction with one team, have no teammates (`_onIrCallout`'s `solo`). */
  _empFriendly(num, team) {
    const c = this.config;
    if (!c || c.mode === 'ffa' || (['lms', 'extraction'].includes(c.mode) && new Set((c.teams || []).map(t => Number(t.tid))).size < 2)) return false;
    if (Number.isFinite(team)) return this.teamTid != null && team === this.teamTid;
    const r = this.roster.find(x => x.player_num === num), mine = this.player && this.player.team_id;
    return !!(r && r.team_id != null && mine != null && r.team_id === mine);
  }
  /** Ms until the next throw; 0 = ready. The cooldown runs on the match clock (perk-design.md §1): a death never resets it. */
  _empLeftMs(now = this.now()) { const e = this._emp; return e && e.match === this.matchId ? Math.max(0, e.readyAt - now) : 0; }
  /** LEFT pressed. A live, spawned, unstunned holder with the throw ready writes one `$IRTX` (protocol/brx-protocol.md
   *  §3.2 `$IRTX`: Direction, BulletType, PlayerId, ImmuneTeamColor, Damage, IsCriticalShot, PowerLevel = the subtype,
   *  IrRange, ToggleIRLoop 1 = once, TimeFireLoop, FlashLED). Field 4 is our own tid: with friendly fire off a teammate's
   *  gun ignores it. Anything else writes nothing and logs why. */
  _empThrow() {
    if (!this._empPicked()) return;
    const now = this.now(), left = this._empLeftMs(now), num = this.player.player_num, tid = this.teamTid;
    const why = !this._empSpec() ? 'not in this match' : this.phase !== 'live' ? 'not live' : (!this.alive || !this.spawned) ? 'down' : this.stunned ? 'stunned'
      : this.tutorial ? 'try-out' : !this.bleUp ? 'no gun link' : left > 0 ? `recharging, ${Math.ceil(left / 1000)} s left`
      : (num == null || tid == null) ? 'no player id or team' : null;
    if (why) { this.log(`EMP not thrown: ${why}`, 'li'); return; }
    const T = EMP_THROW;
    // The cooldown starts with the write, so a second press while it is in flight sends nothing. A failed write gives it back
    // only when the frame never left the phone: BrxLink can resolve false after sending it (lost chunk acks), and then the
    // word may have landed. Never into another match.
    const spent = this._emp = { match: this.matchId, readyAt: now + this._empSpec().cooldown_s * 1000 };
    let sent = false;
    const refund = () => {
      if (sent || this._emp !== spent || spent.match !== this.matchId) return;
      this._emp = null; this.log('EMP throw failed on the link; the throw is back', 'le'); this._changed();
    };
    const r = this._write([`$IRTX,${T.DIRECTION},${T.PROTO},${num},${tid},${T.MAGNITUDE},0,${T.SUBTYPE},100,1,,0,*`], 'EMP throw',
      { onFrameSent: () => { sent = true; } });
    if (r && typeof r.then === 'function') r.then(ok => { if (ok === false || ok === null) refund(); }, refund);
    else if (r === false || r === null) { refund(); return; }   // a writer that returns nothing (the demo gun) delivered
    this.log(`⚡ EMP thrown; next in ${this._empSpec().cooldown_s} s`, 'le');
    this._changed();
  }
  /** The HUD's EMP chip: null when this player does not hold the perk. */
  _empView(now) {
    if (!this._empPicked()) return null;
    if (!this._empSpec()) return { off: true, ready: false, leftMs: 0, cooldownMs: 0 };   // a late joiner: this match's guns carry no EMP row
    const left = this._empLeftMs(now);
    return { ready: left === 0, leftMs: left, cooldownMs: this._empSpec().cooldown_s * 1000 };
  }
  /** End the stun. Only an EXPIRY on a live, linked gun writes the restore; every other reason (death, reconcile)
   *  leaves the re-arm to the path that owns it. */
  _stunRestore(why) {
    const st = this.stunned; if (!st) return;
    this.stunned = null;
    if (why === 'expired') this._stopStunClip();
    if (why === 'expired' && this.rc.active) {
      // r1 S3: the window is still holding the gun disarmed, and shots inside it are ignored. A restore now would re-arm the
      // gun inside the window; the window's end re-arms with the live counts and serves both, so they are written once.
      this.moment = { kind: 'stun_over', at: this.now() };
      this._event('stun_over');
      this.log(`stun over (${why}); the reconcile window's end re-arms`, 'li');
      this._changed(); return;
    }
    if (why === 'expired' && this.alive && this.bleUp) {
      const life = this._lifeSeq;
      // A56: a pickup slot is restored to the held heavy's count as it is NOW (0 for one not held), never the snapshot's.
      const pu = new Set(((this.config && this.config.powerups) || []).map(p => +p.slot));
      const rows = Object.entries(st.ammo).map(([slot, [mag, res]]) => `$AMMO,${slot},${mag},${res},1,*`);
      this._writeMust(this.am.acctWroteRows(this.pu.restoreRows(rows, pu)), 'stun over: restore live ammo',   // bug 3a: the restore's echo is bookkeeping
        () => this._lifeSeq === life && !this._standDown(['phase', 'ble', 'alive', 'reconciling', 'stunned']));
      this._holdAccuracyWrites('stun restore');
      this.moment = { kind: 'stun_over', at: this.now() };
      this._event('stun_over');
    }
    this.log(`stun over (${why})`, 'li');
    this._changed();
  }
  /** F678 (brx1's call, 2026-11-16): the stun clip X17 (7.9 s) can outlast the stun, and a "Shields charging" line
   *  queued behind it then waits past its status TTL and is dropped. So an expiry stops X17 with one `$PLAYX,0,*` while
   *  it still plays. X17 rides the interrupt slot (token 1), so on the gun it starts when it is sent and cuts the clip
   *  playing then; the model queues it behind that clip instead (it over-counts on purpose). So "X17 still plays" is:
   *  less than its length has passed since it was sent, and no interrupt-slot clip came after it (that one cut it). A
   *  hit sound queues behind it, so it does not count. Never a stop for another clip. The model then drops X17 and the
   *  clip it cut, and the clips still queued play on from now (`cutAt`). The stop goes straight to the link (no `$PLAY`,
   *  so the play queue never holds it). stage.py `_stop_stun_clip` mirrors it.
   *  F678 (bench 2026-11-22, REFUTED as first built): the stop swallowed the "Shields charging" line written a few ms after
   *  it. So no `$PLAY` goes for PLAY_SETTLE_MS after the stop (`hold`): from the call, and again from when it is sent. */
  _stopStunClip() {
    if (!this.bleUp || this._stunClipIx() < 0) return;
    // Codex review: a `$PLAY` already on the link ahead of the stop can land first and cut X17, so the test runs again at
    // the send point (`shouldSend`), and the model drops X17 only when the stop goes (`onFrameSent`).
    let cut = false;
    const sent = () => { if (cut) return; cut = true; this._gun.hold(this.now() + PLAY_SETTLE_MS); const ix = this._stunClipIx(); if (ix >= 0) this._gun.cutAt(ix, this.now()); };
    this._gun.hold(this.now() + PLAY_SETTLE_MS);   // the restore and the next line are written in this same tick
    this._mustWrite = true;   // the model is kept by `sent`, not by `_audioWrite`'s front-clip stop
    let r;
    try { r = this._write([PLAYX], 'stun over: stop the stun clip X17', { shouldSend: () => this._stunClipIx() >= 0, onFrameSent: sent }); }
    finally { this._mustWrite = false; }
    // a writer that reports no frame (the demo gun, a test's) delivered when it did not say false: as `_write`'s `wire.play`
    if (r && typeof r.then === 'function') r.then(ok => { if (ok !== false && ok !== null) sent(); }, () => {});
    else if (r !== false && r !== null) sent();
  }
  /** F678: the model index of X17 while it still plays on the gun, else -1 (`_stopStunClip`). */
  _stunClipIx() {
    const now = this.now(), g = this._gun;
    g._prune(now);
    const ix = g.clips.map(c => c.id).lastIndexOf(clipId(STUN_PLAY));
    return ix < 0 || g.clips[ix].at + g.clips[ix].ms <= now || g.clips.slice(ix + 1).some(c => c.irq) ? -1 : ix;
  }
  // ---------- S16: damage over time, on the node (spec/node.md §3.17) ----------
  /** The tick numbers for an IR protocol, from the bundle's game-wide `dot` table (MC keys it by the protocol the
   *  SHOOTER's `$WEAP` t3 puts on the wire; JSON keys are strings). Null for any other protocol, and for a bundle
   *  that predates S16. PURE. */
  _dotSpec(proto) {
    const tbl = this.frames && this.frames.dot;
    const d = tbl && !Number.isNaN(proto) ? tbl[String(proto)] : null;
    if (!d) return null;
    const per = Number(d.per_tick), tickMs = Number(d.tick_ms), durMs = Number(d.duration_ms);
    return per > 0 && tickMs > 0 && durMs >= tickMs ? { per, tickMs, durMs } : null;
  }
  /** A `$HIR` on a poison protocol (Tony 2026-09-18/19: every hit poisons). The FIRST hit starts the stack and plays
   *  `poisoned`; any later hit, from the same shooter or another, REFRESHES it to full duration and names the new
   *  applier (kill credit goes to the most recent one). Stacks never add, and a refresh keeps the tick cadence: under
   *  sustained fire a reset cadence would push the next tick out on every round and the poison would never tick. */
  _poisonHit(proto) {
    const spec = this._dotSpec(proto); if (!spec) return;
    if (this._standDown(['phase', 'spawned', 'bundle', 'alive', 'tutorial'])) return;
    const now = this.now();
    const by = { num: this.latch ? this.latch.shooter_num : 0, team: this.latch ? this.latch.shooter_team : 0 };
    const p = this.poison;
    if (p) {
      p.until = now + spec.durMs; p.by = by; p.proto = proto; p.per = spec.per; p.tickMs = spec.tickMs; p.durMs = spec.durMs;
      this.log(`☣ poison refreshed by #${by.num}: ${spec.durMs} ms from now`, 'li');
      this._changed(); return;
    }
    // A11: the gun plays nothing for the `$LIFE` ticks, so the node speaks for the poison. Polish 2026-10-03: not yet.
    // This `$HIR` comes before its `$HP`, and if that `$HP` is lethal the gun is already screaming: H12 rides the
    // interrupt slot and would cut the scream. `_poisonCue` sends it once an `$HP` says we live, or at the first tick
    // for a hit that moved no pool (no `$HP` follows one).
    this.poison = { proto, per: spec.per, tickMs: spec.tickMs, durMs: spec.durMs, at: now, until: now + spec.durMs, nextAt: now + spec.tickMs, by, ticks: 0, cuePending: true };
    this.log(`☣ poisoned by #${by.num}: ${spec.per} every ${spec.tickMs} ms for ${spec.durMs} ms`, 'le');
    this._changed();
  }
  /** The clock, from `tick()` while LIVE. One tick per call at most: a webview that stalled drops the ticks it
   *  missed rather than firing them in a burst. The stack ends straight after its last tick. */
  _poisonTick(now) {
    const p = this.poison; if (!p || now < p.nextAt) return;
    this._poisonCue();   // a hit that moved no pool: no `$HP` came to confirm the life, and the gun says nothing at a tick
    if (p.nextAt <= p.until && (now <= p.until || now - p.nextAt < p.tickMs)) this._poisonStrike(p, now);   // a clock that stalled past `until` fires nothing; the last tick is due exactly AT `until`, so a `tick()` up to one interval late still fires it
    if (this.poison !== p) return;   // the strike ended it (nothing does today; a guard for the next change)
    p.nextAt += p.tickMs;
    if (p.nextAt <= now) p.nextAt = now + p.tickMs;
    if (p.nextAt > p.until) this._poisonClear('expired');
  }
  /** ONE tick: a negative `$LIFE` on the OUTERMOST non-empty pool, shield, then armour, then health. A negative is
   *  per pool with no spill and floors at 0 (bench 2026-09-09), so the node walks the pools itself, and a tick that
   *  empties a pool loses its remainder. Mode 0 only, never a mode 1/2 set: those revive a dead gun (levers §16).
   *  The cue rides every tick except a lethal one, where the firmware's own death scream owns the speaker. */
  _poisonStrike(p, now) {
    const why = this._standDown(GATE.bundleWrite);
    if (why) {
      this.log(`☣ poison tick skipped (${why})`, 'li');
      return;
    }
    const n = p.per;
    const pool = this.shield > 0 ? 'shield' : this.armor > 0 ? 'armor' : 'health';
    const frame = pool === 'shield' ? `$LIFE,0,0,-${n},*` : pool === 'armor' ? `$LIFE,0,-${n},0,*` : `$LIFE,-${n},0,0,*`;
    const lethal = pool === 'health' && this.hp <= n;
    // The echo is matched on WHAT moved, not on timing alone: under sustained fire a `$HIR` lands between a tick
    // write and its `$HP`, or just before the write, so "no newer `$HIR`" misread both ways (review 2026-09-19).
    this._dotEcho = { at: now, pool, n };
    // Only a HEALTH tick can kill. An armour or shield tick must not claim a death that lands in the next 1.5 s.
    // `dmg`: what a lethal tick takes. The gun answers a lethal `$LIFE` with `$LCD`, never `$HP` (bench 2026-09-09), so
    // no echo books it; `_death` books it to the ledger instead (the death screen's final tick, S56).
    if (pool === 'health') this._dotKill = { at: now, num: p.by.num, team: p.by.team, dmg: Math.min(n, this.hp), booked: false };
    p.ticks++;
    this._write([frame], `poison tick ${p.ticks}: -${n} ${pool}${lethal ? ' (lethal)' : ''}`);
    if (!lethal && this._gun.outstanding(now) <= 0 && !this._ann.queue.length && !this._ann.audioBusy(now)) this._event('poison_tick');
    this._changed();
  }
  /** The `poisoned` cue a new stack holds until we know we live (see `_poisonHit`). `_death` clears the stack first. */
  _poisonCue() {
    const p = this.poison; if (!p || !p.cuePending || !this.alive) return;
    p.cuePending = false;
    this._event('poisoned');
  }
  /** The stack ends: expiry, death, respawn, match end. A stack never survives a life (Tony, 2026-09-18). */
  _poisonClear(why) {
    if (!this.poison) return;
    this.poison = null;
    this.log(`☣ poison over (${why})`, 'li');
    this._changed();
  }

  // ---------- S56: "what hit me" -- per-life damage taken/dealt ledger (HUD information, no game rule) ----------
  /** A fresh per-life ledger: `taken`/`dealt` keyed by shooter_num / victim player_id, `shotGroups` so a
   *  dual-emitter pair's second word adds to the hit its first word already opened instead of booking a
   *  second one, `wsEverDown` (read by `dealtPartial`) and `startedAt`/`deathAt` (read by `_lifeForFact`,
   *  stamped on the same synced clock as every fact). */
  _freshLedger() {
    return { taken: new Map(), dealt: new Map(), shotGroups: new Map(), wsEverDown: this.wsState !== 'bound', startedAt: this.now(), deathAt: null,
      shots: 0, kills: 0, finalHit: null };   // death screen: rounds fired, kills MC confirmed, and the last hit booked
  }
  /** Reset at every new life: `_spawn` (go-live), `_revive` (timed/station/resync/operator), an infection
   *  flip (inside `_death`, right after the snapshot below), and `_endLocal` (match end). */
  _resetLifeLedger() { this._life = this._freshLedger(); }
  /** Book a `hit_taken`'s damage against its shooter. The SECOND word of a dual-emitter pair (`shotGroup`
   *  shared with the first -- see the pairing in `_onHp`) is the same physical shot, not a second hit: its
   *  damage is added to the row the first word opened, `hits` is left alone, and the weapon breakdown
   *  accumulates onto that same entry instead of opening a new one. `resolved` is `_resolveHitWeapon`'s
   *  return; an ambiguous or null resolution books under `weapon_id: null` (an "unclaimed" row), same as an
   *  unknown magnitude -- there is nothing more specific to say in either case. */
  _lifeBookHit(num, team, dmg, shotGroup, resolved, hit = {}) {
    if (!this._life) return;
    const wid = resolved && !resolved.ambiguous && resolved.weapon_id != null ? resolved.weapon_id : null;
    const wname = wid != null ? resolved.name : null;
    const ambiguous = !!(resolved && resolved.ambiguous);
    // Death screen: a catalogue match is a PICKUP (not the shooter's own kit), and an ambiguous row keeps its
    // candidates' names, keyed by the candidate SET so two different ambiguities from one source stay apart.
    const pickup = !!(resolved && resolved.source === 'catalog' && wid != null);
    const cands = ambiguous ? (resolved.candidates || []).slice().sort() : [];
    const candKey = cands.join('|');
    const names = cands.map(id => this.weaponNameOf(id));
    const groups = this._life.shotGroups;
    const prior = groups.get(shotGroup);
    if (prior) { prior.entry.dmg += dmg; prior.weapon.dmg += dmg; if (this._life.finalHit && this._life.finalHit.group === shotGroup) this._life.finalHit.dmg += dmg; return; }
    let entry = this._life.taken.get(num);
    if (!entry) { entry = { num, name: this.nameOf(num), teamKey: TEAM_KEY[team] || null, dmg: 0, hits: 0, weapons: [] }; this._life.taken.set(num, entry); }
    entry.dmg += dmg; entry.hits += 1;
    let weapon = entry.weapons.find(w => w.weapon_id === wid && w.ambiguous === ambiguous && (w.candKey || '') === candKey);
    if (!weapon) { weapon = { weapon_id: wid, name: wname, ambiguous, pickup, dmg: 0, ...(ambiguous ? { names, candKey } : {}) }; entry.weapons.push(weapon); }
    weapon.dmg += dmg;
    groups.set(shotGroup, { entry, weapon });
    this._life.finalHit = { num, dmg, group: shotGroup, sensor: hit.sensor != null ? hit.sensor : null, crit: !!hit.crit, dot: false,
      weapon: wid != null || ambiguous ? { name: wname, ambiguous, pickup, ...(ambiguous ? { names } : {}) } : null };
  }
  /** A poison/DOT tick's damage (the `$HP` that answers our own `$LIFE` write -- `dotEcho` in `_onHp`) counts
   *  against the poisoner the same as any other hit, but `_dotSpec`'s table carries no weapon reference for
   *  it -- there is nothing honest to name a breakdown row after. Left OUT of `weapons` rather than invented;
   *  only the source's total/hit count carry a tick's damage. (Judgement call: FOLLOWUPS can add a name once
   *  `frames.dot` carries a `weapon_id`, per `DotSpec` in the wire contract.) */
  _lifeBookDot(num, team, dmg) {
    if (!this._life || dmg <= 0) return;
    let entry = this._life.taken.get(num);
    if (!entry) { entry = { num, name: this.nameOf(num), teamKey: TEAM_KEY[team] || null, dmg: 0, hits: 0, ticks: 0, weapons: [] }; this._life.taken.set(num, entry); }
    entry.dmg += dmg; entry.ticks = (entry.ticks || 0) + 1;   // a tick is not a hit: the death screen counts hits
    this._life.finalHit = { num, dmg, group: null, sensor: null, crit: false, dot: true, weapon: null };   // a lethal tick is the final hit
  }
  /** Which per-life ledger a fact timestamped `t` belongs to: the running life, the one just finished (still
   *  open to a straggling MC relay, see `dealtPartial`), or neither -- an older life is gone, so its facts
   *  are dropped rather than misattributed. `t` is stamped on the engine's synced clock, the same one
   *  `_freshLedger`/`_death` stamp `startedAt`/`deathAt` on; no `t` at all books to the running life. */
  _lifeForFact(t) {
    if (t == null) return this._life;
    if (t >= this._life.startedAt) return this._life;
    if (this._lastLife && this._lastLife.deathAt != null && t >= this._lastLife.startedAt && t <= this._lastLife.deathAt) return this._lastLife;
    return null;
  }
  /** MC's best-effort relay of a hit WE landed (`feedback{kind:'hit'}`: `{victim, victim_num, victim_display,
   *  dmg, weapon_id?}`), forwarded from the victim's own `hit_taken` fact -- so it can arrive late, out of
   *  order, or never arrive at all, and is never waited on. `weapon_id` absent means MC could not resolve it
   *  either (the victim had no claim, or it was ambiguous): booked as an unclaimed row, same as `_lifeBookHit`. */
  _bookDealtHit(body, t) {
    if (!body || body.victim == null) return;
    const dmg = Number(body.dmg) || 0;
    if (dmg <= 0) return;
    const life = this._lifeForFact(t);
    if (!life) return;   // too old for this life or the one behind it -- nobody left to credit it to
    const weaponId = body.weapon_id != null ? body.weapon_id : null;
    const weaponName = weaponId != null ? this.weaponNameOf(weaponId) : null;
    let entry = life.dealt.get(body.victim);
    if (!entry) { entry = { victim: body.victim, name: null, dmg: 0, hits: 0, weapons: [] }; life.dealt.set(body.victim, entry); }
    const name = (typeof body.victim_display === 'string' && body.victim_display) ? body.victim_display
      : (body.victim_num != null ? this.nameOf(body.victim_num) : null);
    if (name) entry.name = name;   // a later, better name replaces a null from an earlier num-only relay
    // A two-word weapon's shot reaches MC as TWO hit_taken facts (body word + headset word), so it is relayed twice.
    // Count it once: by the victim's `shot_group` when the relay carries it, else (a batched relay has none) by a
    // second relay for the same victim inside DUAL_RELAY_MS while this gun's active weapon is a two-word one.
    const sg = body.shot_group != null ? body.shot_group : null;
    const own = this.weaponRow(this._activeWeaponId());
    const sameShot = sg != null ? entry.lastGroup === sg
      : (t != null && entry.lastT != null && Math.abs(t - entry.lastT) <= DUAL_RELAY_MS && !!(own && own.dual_emitter));
    entry.dmg += dmg; if (!sameShot) entry.hits += 1;
    entry.lastGroup = sg; entry.lastT = t;
    let weapon = entry.weapons.find(w => w.weapon_id === weaponId);
    if (!weapon) { weapon = { weapon_id: weaponId, name: weaponName, ambiguous: false, dmg: 0 }; entry.weapons.push(weapon); }
    weapon.dmg += dmg;
  }
  /** The read-only view `state()` publishes: sorted arrays and totals off the live Maps above, computed fresh
   *  on every call (nothing else needs the sorted order, so nothing keeps it in sync). `finished` is true only
   *  for `_lastLife` -- the running life's `dealtPartial` never carries the death grace, only `wsEverDown`. */
  _ledgerSnapshot(life, finished) {
    if (!life) return { taken: [], dealt: [], takenTotal: 0, dealtTotal: 0, dealtPartial: false, shots: 0, kills: 0, aliveMs: 0, finalHit: null };
    const taken = [...life.taken.values()].map(e => ({ ...e, weapons: e.weapons.map(w => ({ ...w, ...(w.names ? { names: w.names.slice() } : {}) })) })).sort((a, b) => b.dmg - a.dmg);
    const dealt = [...life.dealt.values()].map(e => ({ ...e, weapons: e.weapons.map(w => ({ ...w })) })).sort((a, b) => b.dmg - a.dmg);
    const grace = finished && life.deathAt != null && (this.now() - life.deathAt) < DEALT_GRACE_MS;
    const fh = life.finalHit;
    return { taken, dealt, takenTotal: taken.reduce((s, e) => s + e.dmg, 0), dealtTotal: dealt.reduce((s, e) => s + e.dmg, 0), dealtPartial: !!(life.wsEverDown || grace),
      // death screen: rounds fired, kills MC confirmed (best-effort, like dealt), time alive, and the last hit taken
      shots: life.shots || 0, kills: life.kills || 0, aliveMs: Math.max(0, (life.deathAt != null ? life.deathAt : this.now()) - life.startedAt),
      finalHit: fh ? { ...fh, weapon: fh.weapon ? { ...fh.weapon, ...(fh.weapon.names ? { names: fh.weapon.names.slice() } : {}) } : null } : null };
  }

  // ---------- S53: the smoke tell (fn 23) ----------
  /** Every `$ALCD` that names the active slot feeds this. A DROP to 0 (from anything else, or from nothing yet this
   *  life) is half of a smoke landing. A report above 0 once a smoke is on means the gun has given accuracy back, so
   *  the tell ends with it. The recoil writer never writes 0, so a drop to 0 is never the node's own write. */
  _smokeObserve(acc, slot) {
    if (Number.isNaN(acc) || slot !== this.activeSlot) return;
    const prev = this.gunAcc; this.gunAcc = acc;
    const now = this.now();
    if (acc === 0 && prev !== 0) {
      this._accZeroAt = now;
      this._nativeAccuracyHold('possible fn-23', now + SMOKE_PAIR_MS);
      this._smokeCheck();
    }
    else if (acc > 0 && this.smoke && now - this.smoke.at > SMOKE_PAIR_MS) this._smokeClear(`the gun reports accuracy ${acc}`);
  }
  /** A `$HIR` and an accuracy drop to 0 within SMOKE_PAIR_MS of each other, in either order, is a smoke. The
   *  EMP (proto 8 under `config.stun`) is fn 23 too, but it has its own STUNNED takeover, so it is not a smoke. */
  _smokeCheck() {
    const a = this._accZeroAt, h = this._smokeHirAt;
    if (a == null || h == null || Math.abs(a - h) > SMOKE_PAIR_MS) return;
    this._accZeroAt = null; this._smokeHirAt = null;   // one pair, one smoke
    if (this._standDown(['phase', 'spawned', 'alive', 'tutorial', 'stunned'])) return;
    if (this.latch && this.latch.ir_proto === 8 && (this.stunEnabled || this._empWord(8, this.latch.ir_subtype))) return;
    const now = this.now();
    this._nativeAccuracyHold('smoke', now + SMOKE_MS);
    if (this.smoke) { this.smoke.until = now + SMOKE_MS; this._changed(); return; }
    this.smoke = { at: now, until: now + SMOKE_MS };
    this._event('smoked');   // A11 presentation hook: no-op until a profile carries a `smoked` cue
    this.log(`🌫 smoked: accuracy 0 for about ${SMOKE_MS / 1000} s`, 'le');
    this._changed();
  }
  _smokeClear(why) {
    if (!this.smoke) return;
    const smokeUntil = this.smoke.until;
    this.smoke = null;
    if (why === 'expired' || why.startsWith('the gun reports')) {
      // Another fn-23 owner may have landed after this smoke (for example EMP). Ending the tell may
      // release only its own deadline; a later native recovery must keep t4 protected.
      if (this._nativeAccUntil <= smokeUntil) { this._nativeAccUntil = 0; this._nativeAccWhy = null; }
      if (this._recoil && !this._recoil.disabled) this._recoil.dirty = true;
    }
    this.log(`smoke over (${why})`, 'li');
    this._changed();
  }
  /** S53/S55: the input to the HUD's ONE accuracy pill -- why the player cannot hit, and how long for.
   *  Smoke has priority over the built recoil reason; future flinch/stance mechanics can join the same shape.
   *  The HUD renders the reason it is handed and never guesses one. */
  _aimView(now) {
    if (this.smoke) return { reason: 'smoke', acc: this.gunAcc != null ? this.gunAcc : 0, leftMs: Math.max(0, this.smoke.until - now), totalMs: SMOKE_MS };
    const r = this._recoil;
    if (!r || !r.model || r.disabled || r.state === 'crisp') return null;
    if (r.recovery && r.releasedAt && r.releasedAt >= r.lastShotAt) {   // F662 R2: released, so the timer is the clock
      return { reason: 'recoil', acc: r.value, leftMs: Math.max(0, r.recoverMs - (now - r.releasedAt)), totalMs: r.recoverMs };
    }
    const quiet = this._recoilQuietMs(r) + (r.recovery ? this._recoilRecoverMs(r) : 0);   // F663: a reset_on_release weapon's fallback clock is shorter
    return { reason: 'recoil', acc: r.value, leftMs: Math.max(0, quiet - (now - r.lastShotAt)), totalMs: quiet };
  }
  /** Bench 2026-09-17: a slot's time between rounds, `$WEAP` token 14 (split index 15) from the head the gun
   *  was given. Null for a stub frame with no tokens, or no frame for that slot. PURE. */
  _fireIntervalMs(slot) {
    const f = ((this.frames && this.frames.head) || []).find(x => typeof x === 'string' && x.startsWith(`$WEAP,${slot},`));
    const p = f ? f.split(',') : null;
    const ms = p && p.length > 16 ? Number(p[15]) : NaN;
    return Number.isFinite(ms) && ms > 0 ? ms : null;
  }
  /** The HUD's shot-ready cue for the ACTIVE slot: {at, ms, leftMs} after a shot from a weapon with at least
   *  SHOT_CUE_MIN_MS between rounds, else null (automatic weapon, unknown interval, dead, another slot). PURE. */
  shotCooldown(now = this.now()) {
    const s = this.am.lastShot;
    if (!s || s.ms == null || s.ms < SHOT_CUE_MIN_MS || !this.alive || this.phase !== 'live' || s.slot !== this.activeSlot) return null;
    // F573 review: a bolt's next round waits on the lever and the bolt, not t14, so a t14 cue would shine early; the BOLT cue covers it
    const ws = this.player && this.player.loadout && this.player.loadout.weapons; const w = ws && ws[s.slot];
    const row = w && this.weaponRow(w.weapon_id);
    if (row && row.reload_type === 'bolt') return null;
    return { at: s.at, ms: s.ms, leftMs: Math.max(0, s.at + s.ms - now) };
  }

  /** F665: the buttons the head binds to the melee slot (`$BMAP,<button>,4,…`; MC binds the gyro, button 8). PURE. */
  _meleeButtons() {
    return ((this.frames && this.frames.head) || []).filter(f => typeof f === 'string' && /^\$BMAP,\d+,4,/.test(f)).map(f => +f.split(',')[1]);
  }
  /** F665: the HUD's melee-ready icon. Null when the head has no melee line with a time between swings, or no button bound
   *  to melee, so the icon is
   *  never drawn without a known cooldown. Otherwise {at, ms, leftMs}: `at` is the last swing (null before one), and
   *  `leftMs` is how long the gun still refuses the next one. The cooldown runs on through DOWN and a respawn: the gun's
   *  own timer does not stop for either. PURE. */
  meleeCooldown(now = this.now()) {
    if (this.phase !== 'live') return null;
    const ms = this._fireIntervalMs(4);
    if (ms == null || !this._meleeButtons().length) return null;
    const s = this.am.lastSwing;
    if (!s) return { at: null, ms, leftMs: 0 };
    const sms = s.ms != null ? s.ms : ms;
    return { at: s.at, ms: sms, leftMs: Math.max(0, s.at + sms - now) };
  }

  // ---------- S42/F259: node-driven recoil -- the accuracy ceiling/floor is OURS, not the gun's ----------
  // F230 (bench 2026-09-17): only one of three guns decayed live accuracy under sustained fire, so the
  // native t21->t22 walk is not a lever a game can be balanced on. Every weapon ships t21==t22==100
  // (native walk off) and this module drives absolute `$TMP` t4 from the shot stream the node already
  // watches (ammo.js `onAmmo`'s mag decrement). A t4 write changes real hit rate, survives `$WEAP`, and changes
  // neither magazine nor reserve; `$SPAWN` and `$CLEAR` reset it (bench 2026-09-18).
  //
  // F259 (Tony, at the bench 2026-09-18): recoil is a SHORT LADDER OF STATES, not a per-shot walk.
  // Accuracy is CRISP, then DEGRADED once the burst reaches `afterShots` rounds, then HEAVY once it
  // reaches `heavyAfter` -- Tony, after the first version ran on hardware: "maybe we can update it to do
  // 2 steps instead of 1? normal degraded and very degraded". The trigger going quiet for `settleMs`
  // puts it back to crisp in ONE step from wherever it got to, because the player releases once.
  //
  // ⚠ THE PROPERTY TO PROTECT: the number of writes is proportional to the number of STATE CHANGES and
  // never to the number of rounds. A burst of any length costs at most three short t4 writes -- two down
  // and one back -- where the old ladder cost about twenty `$WEAP` + `$AMMO` pairs. A third rung would
  // cost one more write a burst; a rung per round is the traffic bug.
  //
  // Both steps land DURING the burst, which is the point of recoil -- neither is deferred to the
  // trigger going quiet.
  //
  // Seam for stance/flinch (S42, not built here): a future stance module can move the threshold
  // `_recoilStep` reads from the motion sensor; a future flinch module can read `this._recoil.value`
  // (today's live accuracy) to decide how hard to jolt. Neither touches the writer or the verify/retry
  // loop below.
  //
  // S54 (2026-09-23): `_onButton` also reads the trigger's own `$BUT,0,0` release edge. A burst that is still
  // CRISP is cleared the moment the trigger comes up, at no cost in writes. A DEGRADED or HEAVY weapon recovers on
  // the settle clock, in one write, UNLESS its catalogue `recoil` block sets `reset_on_release` (F663, Tony
  // 2026-11-02): then the release itself restores crisp, in one write (`_recoilRelease`). Either way a burst costs
  // at most three writes.
  get recoilEnabled() { return !this.config || this.config.recoil !== false; }   // S42: default ON -- only an explicit `false` turns it off
  /** {weapon_id} for the ACTIVE slot, straight off the loadout -- the same lookup ammo.js `reloadPulled` and
   *  `weaponName` already use. */
  _activeWeaponId() {
    const ws = this.player && this.player.loadout && this.player.loadout.weapons;
    const w = ws && (ws[this.activeSlot] || ws[0]);
    return w ? w.weapon_id : null;
  }
  /** docs/announcer.md "The three lanes" (F351/F352): what the HUD shows at the moment each event ARRIVES, apart from
   *  the announcer queue, which still says one line at a time. `hero` = my kills in a spree (a kill while the hero is
   *  still up extends it); `obj` = the OBJECTIVE badges, one per key (`lead`, `hill`), each up until the next one of
   *  its key replaces it; `feed` = downs, pickups and every other alert, newest first. Presentation only: nothing here writes
   *  the gun, says a line or touches the score. */
  _lanesOf() { return this._lanes || (this._lanes = { hero: null, obj: {}, feed: [] }); }
  /** When the hero leaves: LANE_HERO_MS after the last kill, or later while that kill's own announcer slot is on air. */
  _heroUntil(now = this.now()) {
    const h = this._lanes && this._lanes.hero; if (!h) return 0;
    const a = this._ann.current, onAir = a && now < a.until && (a.kind === 'kill_confirmed' || a.kind === 'medal') && a.startedAt >= h.t0 ? a.until : 0;
    const until = Math.max(h.lastAt + LANE_HERO_MS, onAir, h.heldTo || 0);
    // F368 (review H2): a card still due when a takeover is up WAITS behind it (hud/lanes.js `_lanes`), and is drawn with a
    // full hold once the takeover ends. So while it waits, and for LANE_HERO_MS after, the card stays open: a new kill
    // JOINS it (x2, the first kill kept) instead of opening a new card over a kill nobody has seen yet. PURE (ARCH-2 review
    // r3: `state()` reads this): `_takeoverLatch` writes the hold (`heldTo`).
    if (now < until && this.phase === 'live' && this.alive && this._takeover(now)) return now + LANE_HERO_MS;   // review r2 M1: a takeover while down holds no card open
    return until;
  }
  /** ARCH-2 (architecture review 2026-10-10): THE takeover that holds the centre, `{kind, at, until}` or null. The HUD
   *  draws it from `state().presented.takeover` and the lanes hold a kill card behind it (hud/lanes.js `_lanes`, and
   *  `_heroUntil` here), so the rule exists once. In the HUD's drawing order, each overlay replacing the ones below it:
   *  GUN STOPPED (`gun_locked`, in any phase), then, only while live and alive (the DOWN screen owns a dead phone),
   *  SYNCING (`reconcile`), RELOADING (`reload`), SWITCHING (`switch`), the ACTIVE bubble after it (`switched`, F400
   *  final) and REDEPLOYED (`redeploy`). `at`: when it began, where the HUD keys a fresh draw on it, else null.
   *  `until`: when it ends, on the engine clock, or null while an event ends it (the gun's ammo, a relink, a queued burst).
   *  PURE (review r2: `state()` calls it, and an early read once ended a card). `_takeoverLatch` writes the end. */
  _takeover(now = this.now()) {
    if (this.gunLocked) return { kind: 'gun_locked', at: null, until: null };
    if (this.phase !== 'live' || !this.alive) return null;
    const rd = this._redeployCard, card = rd && !rd.over && rd.life === this._lifeSeq ? rd : null;
    let top = null, hold;
    if (this.rc.active) top = { kind: 'reconcile', at: null, until: null };
    else if (this.bleUp && this.am.reloadingMs() != null && !this.am.reloading.bolt) top = { kind: 'reload', at: this.am.reloading.at, until: null };   // BOLT: a cue, not a takeover
    else if (this.bleUp && this.am.switchingMs() != null) top = { kind: 'switch', at: this.am.switching.at, until: null };
    else if (this.bleUp && (hold = this.am.reloadHoldAt()) != null) top = { kind: 'reload', at: hold, until: null };   // follow-up 3: the trigger waits for the gun's reload
    else if (this._switchCardUp(now)) {
      const S = this._cardSpans, last = S && S[S.length - 1], a = this._activeCardNow(now);
      top = last && last.to == null ? { kind: 'switched', at: last.from, until: last.until }
        : { kind: 'switched', at: a.at, until: a.until };   // the bubble `_cardTick` has not seen yet
    }
    if (card && !top && !this.night) {   // the night draws no REDEPLOYED card (hud/moments.js `_redeploy`)
      const until = this._redeployUntil(card, now);
      if (until == null || now < until) return { kind: 'redeploy', at: card.at, until };
    }
    return top;
  }
  /** ARCH-2: the takeovers' writes, kept out of `state()`. Once this life's REDEPLOYED is not the takeover while I am live and alive (it ended, the night hides it, or a
   *  takeover was drawn over it and its overlay replaced the card), it is over for good: a late send that moves its cap
   *  (`_lifeBurstSent`) or a takeover that ends never brings back a card nobody sees. Run on every tick, on every change
   *  (`_changed`) and before an event moves the facts the end is read from, never from `state()`. */
  _takeoverLatch(now = this.now()) {
    // F368 / review r3: the hold of a kill card that waits behind a takeover (`_heroUntil` only reads it): open while the
    // takeover is up, then a full LANE_HERO_MS from the first latch that sees it gone.
    const h = this._lanes && this._lanes.hero;
    if (h) {
      if (now < this._heroUntil(now) && this.phase === 'live' && this.alive && this._takeover(now)) { h.heldTo = now + LANE_HERO_MS; h.waiting = true; }
      else if (h.waiting) { h.heldTo = Math.max(h.heldTo || 0, now + LANE_HERO_MS); h.waiting = false; }
    }
    const rd = this._redeployCard;
    if (!rd || rd.over || rd.life !== this._lifeSeq || this.phase !== 'live' || !this.alive) return;
    const tk = this._takeover(now);
    if (!tk || tk.kind !== 'redeploy') rd.over = true;
  }
  /** ARCH-2: when REDEPLOYED gives up the centre: 400 ms after the trigger goes live, and at least 1.7 s after the revive
   *  (lanes.js `redeployOutMs`). Read from what really happened, never from a plan: a timed life is live when
   *  `_triggerLive` writes `$BMAP,0,0` after the burst reached the gun (it stamps `liveAt`); a station life holds no
   *  trigger, so it is live once its burst reaches the gun (`_burstReached`). Null (open) until then: the card must not
   *  end while the trigger is held, whether the burst still waits in the play queue or the link is down.
   *  Review r1: the CAP keeps an open card from hanging: LIFE_BURST_HOLD_MAX_MS, then the weapon delay's own end
   *  (`redeployOutMs`), from the burst's send or, while it has not gone, from the revive. A death or the match end ends
   *  it sooner (`_takeover`). PURE. */
  _redeployUntil(rd, now = this.now()) {
    const br = this._burstReached, reached = br && br.life === rd.life ? Math.max(rd.at, br.at) : null;
    // emulator 2026-11-09: the gun's spawn wait, from when the gun read this burst's `$SPAWN` (`_gunSpawnAt`: the frame's send
    // plus its air time), never earlier than the burst's reach plus that air time
    const sa = this._gunSpawnAt, spawnAt = reached == null ? null : Math.max(reached + GUN_SPAWN_AIR_MS, sa != null && sa >= reached ? sa : -Infinity);
    const gunAt = spawnAt != null ? this._gunReadyAt(spawnAt) : null;
    const liveAt0 = rd.timed ? rd.liveAt : reached, liveAt = liveAt0 != null && gunAt != null ? Math.max(liveAt0, gunAt) : liveAt0;
    const cap = (reached != null ? reached : rd.at) + LIFE_BURST_HOLD_MAX_MS + redeployOutMs(rd.trigMs);
    if (liveAt == null) return now < cap ? null : cap;
    return Math.min(cap, rd.at + redeployOutMs(liveAt - rd.at));
  }

  /** F400 final (Tony, 2026-09-26): "Not stacked. The weapon switch overlay is on top. When it finishes then the rest
   *  of ui is shown ... Anything which has a temporary show should have their timer adjusted since the user was in
   *  that overlay. This should be true for regular alt weapon switches too." The card is SWITCHING (`switching`, ALT's
   *  or a pickup's), then its ACTIVE bubble (the `switched` moment, PU_ACTIVE_CARD_MS; hud/moments.js `_swap('switched')`).
   *  `_cardTick` records each card as a span `{from, to, until}`; a lane's clock does not run inside one. */
  _cardTick(now = this.now()) {
    const S = this._cardSpans || (this._cardSpans = []), last = S[S.length - 1], open = last && last.to == null ? last : null;
    const live = this.phase === 'live' && this.alive, m = this._activeCardNow(now);
    // Review r2: the bubble keeps its OWN deadline once seen. ARCH-2 gate r1: it is read off its own record
    // (`_activeCard`), never the shared `moment` slot, which a hit or a gain overwrites inside it.
    const mEnd = live && m ? m.until : null;
    const sw = live && this.am.switchingMs() != null, bubble = mEnd != null || (live && open && open.until != null && now < open.until);
    if (sw || bubble) {
      const span = open || (S.push({ from: sw ? this.am.switching.at : m.at, to: null, until: null }), S[S.length - 1]);
      span.until = sw ? null : mEnd != null ? mEnd : span.until;
    } else if (open) open.to = open.until != null ? Math.min(now, open.until) : now;
    // Keep a closed span while anything that can still be on screen started before its end (review r1: a fixed cap
    // could drop a span a live item still needed, and its age would jump).
    const L = this._lanes, ats = [...(L ? [...(L.feed || []), ...Object.values(L.obj || {})] : []), this.pu.grant, this.pu.back].filter(Boolean).map(x => x.at).filter(at => now - at < 60000);   // a lead badge stays all match; no lane window is over 8 s
    const oldest = ats.length ? Math.min(...ats) : Infinity;
    while (S.length && S[0].to != null && S[0].to <= oldest) S.shift();
  }
  /** Is the switch card on screen? PURE (the open span, or a swap `_cardTick` has not seen yet). */
  _switchCardUp(now = this.now()) {
    if (this.phase !== 'live' || !this.alive) return false;
    if (this.am.switchingMs() != null) return true;
    const S = this._cardSpans, last = S && S[S.length - 1];
    if (last && last.to == null && (last.until == null || now < last.until)) return true;
    // ARCH-2 gate (#40c): the swap's window ran out before this tick's `_cardTick`, which closed the span, and the
    // ACTIVE bubble came later in the same tick. It is up all the same until the next tick opens its span.
    return !!this._activeCardNow(now);
  }
  /** ARCH-2 gate r1: this life's ACTIVE bubble while it lasts (`_activeCard`, PU_ACTIVE_CARD_MS), or null. PURE. */
  _activeCardNow(now = this.now()) {
    const a = this._activeCard;
    return a && a.life === this._lifeSeq && now < a.until ? a : null;
  }
  /** Milliseconds of the switch card between `at` and `now`: the time a lane item waited under it. PURE. */
  _lanePaused(at, now = this.now()) {
    let ms = 0;
    for (const c of this._cardSpans || []) {
      const to = Math.min(now, c.to != null ? c.to : c.until != null ? c.until : now);
      ms += Math.max(0, to - Math.max(c.from, at));
    }
    return ms;
  }
  /** A lane item's age with the switch card's time taken out. PURE. */
  _laneAge(at, now = this.now()) { return now - at - this._lanePaused(at, now); }
  /** `state().lanes`: each feed row and badge stamped later by the card time it waited, so the HUD's own
   *  `now - at` gives it its full time after the card (hud/lanes.js `_lanes`). PURE. */
  _lanesShown(now) {
    const L = this._lanes; if (!L) return null;
    const shift = x => { const p = this._lanePaused(x.at, now); return p ? { ...x, at: x.at + p } : x; };
    const obj = {}; for (const k of Object.keys(L.obj || {})) obj[k] = shift(L.obj[k]);
    return { ...L, obj, feed: (L.feed || []).map(shift), heroUntil: this._heroUntil(now) };
  }
  /** #5 THE presentation gate (architecture review 2026-10-04). Tony, 2026-10-02: "any hud alerts a down player doesnt
   *  get tho". Every VISUAL channel is written here and only here: each lane item (the HERO kill card and its medals, the
   *  OBJECTIVE lead and hill badges, every FEED row: MC alerts, the clock, S57 downs, powerup notices), the announcer's
   *  card, the S57 callout, the hill transition card and the DOWN screen's ITEM LOST line. `PRESENT` (top of this file)
   *  holds each channel's rule. On an 'alive' channel an item that arrives while I am DOWN is dropped, never kept for the
   *  respawn; `_death` empties the lanes but the standing lead badge, so what was up at the death goes with the life.
   *  The VOICE is deliberately outside this gate: an announcer line keeps docs/announcer.md "My death wins" rule 3 (while
   *  dead, everything queues and is said after the scream) and rule 8 (a hill change while dead is said, its badge is
   *  not drawn). So a line's `play` can run while I am down: its card comes through here, and is dropped.
   *  `item`: a lane takes `{what, write(L, now)}` (the objective lane also `key` and `kind`); every other channel takes
   *  its value. Returns what was written (a lane's own return), or null when dropped. */
  show(channel, item) {
    const rule = PRESENT[channel];
    if (!rule || channel === 'hint') throw new Error(`show: '${channel}' is not a channel that is written (the hint is computed in pu.view, powerup-player.js)`);
    const lane = channel === 'hero' || channel === 'objective' || channel === 'feed';
    if (rule === 'alive' && this._alertsMissed()) {
      // Review r2: the standing LEAD badge survives my death, so a lead change I miss while down must retire it, or it
      // says TAKES THE LEAD after the respawn when we lost it. The change itself is still not drawn (I was down).
      const L = this._lanes, lead = L && L.obj && L.obj.lead;
      if (channel === 'objective' && item.key === 'lead' && lead && lead.kind !== item.kind) { const { lead: _gone, ...rest } = L.obj; L.obj = rest; this._changed(); }
      this.log(`down: ${lane ? item.what : `${channel}${item && item.kind ? ` (${item.kind})` : ''}`} not shown (a down player misses HUD alerts)`, 'li');
      return null;
    }
    if (lane) { const r = item.write(this._lanesOf(), this.now()); this._changed(); return r; }
    if (channel === 'card') this.moment = item;   // C2: `moment` carries the card too, for the readers that have always looked there
    this[channel] = item;
    return item;
  }
  /** May `channel` draw right now? PURE. 'alive': live and alive. 'down': live and down (the DOWN screen). */
  _presentable(channel) {
    const live = this.phase === 'live';
    return PRESENT[channel] === 'down' ? live && !this.alive : live && this.alive;
  }
  /** `state().presented`: what the HUD draws, one entry per channel (null: draw nothing). The HUD reads this, and no
   *  longer works out from `alive` whether a channel may draw. PURE. */
  _presented(lanes, powerup, now = this.now()) {
    const on = ch => this._presentable(ch);
    // polish r1 L3: each lane by its own rule; null when none of the three may draw (the HUD clears the lanes on null)
    const hero = on('hero'), obj = on('objective'), feed = on('feed');
    return {
      lanes: lanes && (hero || obj || feed) ? { ...lanes, hero: hero ? lanes.hero : null, obj: obj ? lanes.obj : {}, feed: feed ? lanes.feed : [] } : null,
      card: on('card') ? this.card || null : null,
      callout: on('callout') ? this.callout || null : null,
      hillCallout: on('hillCallout') ? this.hillCallout || null : null,
      hint: on('hint') && powerup ? powerup.hint : null,
      puLost: on('puLost') ? this.puLost || null : null,
      takeover: this._takeover(now),   // ARCH-2: its own rule (GUN STOPPED draws in any phase), so not through `on`
    };
  }
  /** Is an alert arriving now one a down player misses (live, spawned, not alive)? The write side of the 'alive' rule. */
  _alertsMissed() { return this.phase === 'live' && this.spawned && !this.alive; }
  _laneKill(k) {
    return this.show('hero', { what: 'kill card', write: (L, now) => {
      if (!L.hero || now >= this._heroUntil(now)) L.hero = { id: (this._laneSeq = (this._laneSeq || 0) + 1), t0: now, kills: [], lastAt: now };   // `id`: the HUD's key
      const row = { victim: k.victim || null, team: k.team || null, medals: (k.medals || []).slice(), src: k.src, at: now };
      L.hero = { ...L.hero, kills: [...L.hero.kills, row], lastAt: now };
      return row;
    } });
  }
  _laneUpdate(row, patch) { if (!row || !this._lanes || !this._lanes.hero) return; Object.assign(row, patch); this._lanes.hero = { ...this._lanes.hero }; this._changed(); }
  /** The victim's own DOWN word names a hero row (only when MC has not named it) or a feed row, in place. */
  _laneName(row, name) {
    if (!row || !name || !this._lanes) return;
    if (this._lanes.hero && this._lanes.hero.kills.includes(row)) { if (!row.victim) this._laneUpdate(row, { victim: name }); return; }
    if (this._lanes.feed.includes(row)) { row.name = name; this._lanes.feed = [...this._lanes.feed]; this._changed(); }
  }
  _laneObj(key, v) {
    this.show('objective', { what: `${key} badge (${v.kind})`, key, kind: v.kind,
      write: (L, now) => { L.obj = { ...L.obj, [key]: { ...v, id: (this._laneSeq = (this._laneSeq || 0) + 1), at: now } }; } });
  }
  _laneFeed(v) {
    return this.show('feed', { what: `feed row (${v.alert || v.kind})`, write: (L, now) => {
      const row = { ...v, id: (this._laneSeq = (this._laneSeq || 0) + 1), at: now };   // `id`: the HUD's key (two rows can share a ms)
      L.feed = [row, ...L.feed].slice(0, LANE_FEED_MAX); return row;
    } });
  }
  /** S42 × A44/A47/F15: stand the accuracy writer down while a write that carries its own `$AMMO` is in
   *  flight (spawn, revive, operator RESYNC GUN, stun disarm, stun restore, reconcile re-arm). Any verify
   *  still open is DROPPED here -- an `$ALCD` answering THAT write proves nothing about ours -- and ONLY
   *  THEN is the model re-marked dirty, because dropping the verify is what makes the last write
   *  unconfirmed again: the gun may or may not have taken it, and none of these other writes carries a
   *  `$WEAP` (that only rides `frames.head`), so nothing else threatens a value already confirmed sitting
   *  on the gun. Polish review 2026-09-18: this used to mark dirty unconditionally, including when the
   *  writer was already idle (no verify open, nothing to lose) -- a redundant re-send of the SAME value
   *  every hold. */
  /** F226 (bench 2026-11-01, 0.4.32, Charge Rifle): a charge from a cell below one full charge (`rounds_per_charge`)
   *  fires nothing, and the gun answers with an `$ALCD` at the same magazine and a heat at or past the lockout (156).
   *  The lever then does nothing for several seconds (a lever 8 s later reloaded); `$AMMO` refills the cell and ends
   *  the lock (bench 2026-09-17). So the phone does the reload for the player, once per lock: the spawn cap from the
   *  reserve, never more than the reserve holds, booked as the phone's own write (`acctWrote`) like every phone `$AMMO`.
   *  An empty reserve writes nothing: the HUD's NOT ENOUGH ENERGY says why. */
  _chargeLock(slot, prevMag, mag, res, heat) {
    const L = this._chargeLockFix;
    const hot = heat != null && !Number.isNaN(heat) && heat >= HEAT_LOCKOUT;
    if (L && L.slot === slot && (!hot || (prevMag != null && mag !== prevMag))) this._chargeLockFix = null;   // the lock is over
    if (!hot || prevMag == null || mag !== prevMag) return;
    if (this.phase !== 'live' || !this.alive || this.stunned || this.rc.disarmed || this.tutorial || this.resync || !this.bleUp) return;
    if (slot !== this.activeSlot || slot > 1) return;
    const ws = this.player && this.player.loadout && this.player.loadout.weapons; const w = ws && ws[slot];
    const row = w && this.weaponRow(w.weapon_id); const cost = row && row.rounds_per_charge != null ? +row.rounds_per_charge : 1;
    if (!(cost > 1) || !(mag < cost)) return;
    if (this._chargeLockFix && this._chargeLockFix.slot === slot && this._chargeLockFix.life === this._lifeSeq) return;   // once per lock
    // Polish r2 (Opus): the gun has one heat value. While the Energy Rifle's lock is on, a hot reading on this slot is that lock,
    // not a starved charge, and the F226 `$WEAP` would vent it for free (the free vent holds every other `$WEAP` then).
    if (this.am?.ventLocked()) { this.log(`charge lock on slot ${slot}: the gun reads the Energy Rifle's lock, not a starved charge: no reload (F226)`, 'li'); return; }
    this._chargeLockFix = { slot, life: this._lifeSeq, at: this.now() };
    const cap = this.am.ammoBySlot()[slot];
    if (!(res > 0) || !(cap > mag)) { this.log(`charge lock on slot ${slot}: cell ${mag}, reserve ${res ?? '?'}: nothing to reload (F226)`, 'li'); this._changed(); return; }
    const give = Math.min(cap - mag, res), to = mag + give, left = res - give;
    this.log(`charge lock on slot ${slot}: cell ${mag} below a ${cost}-round charge, heat ${heat}: reloading for the player ${mag} → ${to}, reserve ${res} → ${left} (F226)`, 'li');
    // Bench 2026-11-14 (brx2, emulator; SR7): an `$AMMO` refill inside the lock keeps the heat, so the gun stayed locked. A `$WEAP`
    // re-send of the slot clears the heat and the lock at once; the `$AMMO` goes straight after it (between them the gun shows
    // the row's own reserve, t40).
    const weap = ((this.frames && this.frames.head) || []).find(f => typeof f === 'string' && f.startsWith(`$WEAP,${slot},`));
    const a0 = this.am.acct[slot], until0 = a0 ? a0.echoUntil : 0;
    // Polish r1 (Codex): the `$WEAP`'s reset echo (its clip, t17) comes back before the `$AMMO`'s, so the window must expect it.
    // Booked as an `$AMMO`-only write, a reset above `to` closed the window and the restore at `to` read as rounds fired.
    const resetMag = weap ? +weap.split(',')[17] : NaN;
    this.am.acctWrote(slot, to, left, !!weap, Number.isFinite(resetMag) ? resetMag : null);
    // Codex pass 2026-11-07 r3 (brx1): a write that failed before its frame left gave the gun nothing (`_chargeLockUnwrite`)
    const life = this._lifeSeq, gen = this.am.acct[slot] && this.am.acct[slot].echoGen;
    let sent = false;
    const rows = weap ? [weap, `$AMMO,${slot},${to},${left},1,*`] : [`$AMMO,${slot},${to},${left},1,*`];
    // Polish r1 (Opus): sent once the `$AMMO` has left. A re-sent `$WEAP` (a late chunk error) fires the hook twice.
    let weapLeft = false;
    const wr = this._write(rows, 'F226: charge lock, reload for the player', { onFrameSent: f => {
      if (typeof f === 'string' && f.startsWith('$AMMO,')) sent = true; else if (typeof f === 'string' && f.startsWith('$WEAP,')) weapLeft = true;
    } });
    // Polish r4 (brx1's steer, after the re-send drew a High in rounds 2, 3 and 4): when the `$WEAP` left, the gun holds at least
    // the row's reset, so the books are not put back at the starved cell. Nothing is re-sent: the gun's next report is the truth
    // (`acctAmmo`: the gun wins), the reconcile and the stale-pool cure are the backstops, and the player can still lever.
    const failed = () => {
      if (!weapLeft) { if (!sent) this._chargeLockUnwrite(slot, mag, res, to, life, gen, until0); return; }
      this.log(`*** charge lock on slot ${slot}: the $WEAP went but the $AMMO may not have landed: no re-send; the gun's next report sets the counts (F226) ***`, 'le');
    };
    Promise.resolve(wr).then(ok => { if (ok === false) failed(); }, failed);
    this._holdAccuracyWrites('F226 reload');   // the `$AMMO` owns the counts until the gun answers it
    // F226 review (Opus): `$AMMO` ends the lock, and a full cell is no starved cell, so a lockout still on the books (or one an
    // echo at the old heat refreshes) would put the full-screen OVERHEAT word up. The next real report sets the heat again.
    if (this.am.heatLock && this.am.heatLock.slot === slot) this.am.heatLock = null;
    this.am.autoReload(slot, mag, to, cap);
  }
  /** Codex pass 2026-11-07 r3: the charge-lock `$AMMO` never left, so the cell is still starved. Put the account back, end
   *  the reload the HUD shows as not taken, and free the once-per-lock latch so the next locked report writes again. A
   *  newer write that owns the slot, or a new life, leaves everything as it is. */
  _chargeLockUnwrite(slot, mag, res, to, life, gen, until0 = null) {
    if (life !== this._lifeSeq || !this.am.acctUnwrite(slot, mag, res, to, gen, until0)) return;
    const r = this.am.reloading;
    if (r && r.auto && r.slot === slot && r.mag === to) { r.mag = mag; this.am.endReload('dropped'); }
    if (this._chargeLockFix && this._chargeLockFix.slot === slot) this._chargeLockFix = null;
    this.log(`charge lock on slot ${slot}: the reload write failed before it left: the cell is still ${mag} (F226)`, 'le');
    this._changed();
  }
  /** F650: the head's `$WEAP` reload sounds for a slot (t31-t33, `ReloadPart1..3`), empty ids dropped. */
  _reloadSounds(slot) {
    const f = ((this.frames && this.frames.head) || []).find(x => typeof x === 'string' && x.startsWith(`$WEAP,${slot},`));
    if (!f) return [];
    const t = f.split(',');
    return [t[32], t[33], t[34]].map(x => (x || '').trim()).filter(x => /^[A-Z][A-Z0-9]*$/.test(x));
  }
  /** F650: the lever started the phone's reload of the weapon in hand. The gun plays nothing for it, so the phone plays the
   *  weapon's first reload part now; the last part goes with the `$AMMO` (`_softReloadWrite`). */
  _softReloadStart(r) {
    this.log(`lever: the phone reloads slot ${r.slot} itself ${r.chain ? `a shell every ${r.ms} ms` : `in ${r.ms} ms`} (the gun's lever goes to the slot that fired last) (F650)`, 'li');
    const snd = this._reloadSounds(r.slot)[0];
    if (snd) this._write([`$PLAY,,4,6,${snd},,,,*`], 'F650: reload sound (start)');
  }
  /** F650: the phone's reload lands. Writes `$AMMO` for the weapon in hand from that slot's own counts, the rounds taken
   *  from its own reserve, and returns the new magazine, or null when the write must not go out. */
  _softReloadWrite(r) {
    const slot = r.slot;
    if (this.phase !== 'live' || !this.alive || this.stunned || this.rc.disarmed || this.tutorial || this.resync || !this.bleUp) { this.log(`F650: reload of slot ${slot} dropped: the gun is not in play`, 'li'); return null; }
    if (this.activeSlot !== slot || r.life != null && r.life !== this._lifeSeq) { this.log(`F650: reload of slot ${slot} dropped: the weapon is no longer in hand`, 'li'); return null; }
    if (r.chain && r.inFlight) return 'wait';   // Codex (chain review): one shell on the link at a time, settled before the next is booked
    // Review 2026-11-06 M1: a round the gun fires just before this `$AMMO` lands reads below the written count inside its
    // echo window, and was booked from the written magazine (a whole magazine of shots and a recoil burst). While the
    // trigger is down, or a pull is younger than ACC_ECHO_MS, wait: its round ends the reload as the player's shot
    // (`onAmmo` 'fired'). Bounded: ACC_ECHO_MS after the reload was due, the write goes. An empty slot fires nothing.
    { const now = this.now(), m = this.am.acctLive(slot) ?? this.am.prevAmmo[slot];
      if (m > 0 && now - (r.at + r.ms) < ACC_ECHO_MS
        && (this.held[BTN_TRIGGER] != null || (this._pull && now - this._pull.at < ACC_ECHO_MS))) return 'wait'; }
    const cap = this.am.ammoBySlot()[slot];
    const mag = this.am.acctLive(slot) ?? this.am.prevAmmo[slot] ?? r.mag, res = this.am.prevReserve[slot];
    if (!(cap > 0) || mag == null || !(res > 0)) { this.log(`F650: reload of slot ${slot} dropped: counts unknown (mag ${mag}, reserve ${res ?? '?'})`, 'li'); return null; }
    const give = Math.max(0, Math.min(cap - mag, res, r.chain ? 1 : Infinity)), to = mag + give, left = res - give;   // Tony 2026-11-07: a chain, one shell
    if (!give) return mag;
    const a0 = this.am.acct[slot], until0 = a0 ? a0.echoUntil : 0;   // Codex pass r3: the echo window before this write
    this.am.acctWrote(slot, to, left);
    // Review (Opus, H1): the `$AMMO` goes as a write of its own. Sent in one write with the `$PLAY`, it waited in the play
    // queue behind the start part (and could be dropped by it) while the HUD already showed the full magazine.
    let sent = false, refused = false;
    // Codex (chain review): a chain's shell still queued when the chain stopped (a trigger pull, ALT) is not sent, and is rolled back
    const shouldSend = () => { if (r.stopped) { refused = true; return false; } return true; };
    if (r.chain) r.inFlight = true;
    const w = this._write([`$AMMO,${slot},${to},${left},1,*`], 'F650: the phone reloads the weapon in hand', { onFrameSent: () => { sent = true; }, shouldSend });
    // Codex pass 2026-11-07: a write that failed before its frame left (a chunk error with the link still up) gave the gun
    // nothing, so the books go back to what the gun holds (`_softReloadUnwrite`).
    const life = this._lifeSeq, gen = this.am.acct[slot] && this.am.acct[slot].echoGen;
    const failed = () => { if (!sent) this._softReloadUnwrite(slot, mag, res, to, left, life, gen, until0); };
    const settled = () => { r.inFlight = false; const am = this.am; if (am && r.chain && r.releasedAt != null && am.reloading === r) am.reloadTick(this.now()); };   // polish r1: a release while it flew ends the chain now
    Promise.resolve(w).then(ok => { if (ok === false || refused) failed(); settled(); }, () => { failed(); settled(); });
    const end = this._reloadSounds(slot).slice(1);
    if (end.length) this._write([`$PLAY,,4,6,${end[end.length - 1]},,,,*`], 'F650: reload sound (end)');
    this._holdAccuracyWrites('F650 reload');   // the `$AMMO` owns the counts until the gun answers it
    this.am.setPrev(slot, to, left);
    this.am.publish(slot, to, left);   // the ammo block shows the new magazine before the gun's echo
    this.am.endDrySpell();             // the weapon in hand is loaded: the RELOAD nag counts from one again
    this.log(`F650: slot ${slot} reloaded by the phone ${mag} → ${to}, reserve ${res} → ${left}`, 'li');
    return to;
  }
  /** Codex pass 2026-11-07: the phone's reload `$AMMO` never left. Put the slot's books back to the counts before it, unless a
   *  newer fact (a round, another write, a new life) has moved them since: the HUD and the next round then read what the gun holds. */
  _softReloadUnwrite(slot, mag, res, to, left, life, gen, until0 = null) {
    // r3: the gun's own report since may already show the reserve it still holds
    if (life !== this._lifeSeq || (this.am.prevReserve[slot] !== left && this.am.prevReserve[slot] !== res)) return;
    // r3: rounds the gun reported while the write was on the link were booked from the written magazine; the gun fired from
    // `mag`. Only the gun's own rounds can have moved the count (a newer write changes the generation, checked below).
    const cur = this.am.prevAmmo[slot], moved = cur !== to;
    if (moved && !(cur <= mag)) return;
    if (!this.am.acctUnwrite(slot, mag, res, to, gen, until0, moved)) return;   // r2: a newer write owns the slot, even at the same counts
    if (moved) {
      const over = to - mag;
      this.shots = Math.max(0, this.shots - over);
      if (this._life) this._life.shots = Math.max(0, (this._life.shots || 0) - over);
    }
    this.am.setPrev(slot, moved ? cur : mag, res);
    if (this.activeSlot === slot) this.am.publish(slot, moved ? cur : mag, res);
    this.log(`F650: the reload write for slot ${slot} failed before it left: back to ${moved ? cur : mag}, reserve ${res}`, 'le');
    this._changed();
  }
  _holdAccuracyWrites(why) {
    this._accHoldUntil = this.now() + ACC_HOLD_MS;
    this._accHoldWhy = why;   // published as `state().accHold`: a reader should never have to guess which write took the gun
    const r = this._recoil; if (!r) return;
    const droppedVerify = r.pendingWriteAt !== 0;
    r.pendingWriteAt = 0; r.retried = false;
    if (!r.disabled && droppedVerify) r.dirty = true;
    this.log(`accuracy writes held ${ACC_HOLD_MS} ms — ${why}`, 'li');
  }
  /** The three-state shape, read from the catalogue ROW (`weaponRow(id)`'s shape: the `recoil` block
   *  plus `dmg`, top-level or nested under `stats` -- the wire ships it under `stats`, test catalogues
   *  often ship it flat, so both are read).
   *
   *  S54/F268/F280 (Tony, 2026-09-23): the rungs are keyed off ROUNDS PER TRIGGER PULL, scaled by
   *  calibre, not off the ladder's own depth or the magazine size. A row's `crisp`/`degraded`/`heavy`/
   *  `after_shots`/`after_heavy`/`settle_ms` fields still win outright when the catalogue declares them
   *  (S54); a row that omits any of them derives it here:
   *    crisp       the ladder's CEILING (`r.ceiling` if `r.crisp` is absent) -- where every weapon starts.
   *    heavy       the ladder's FLOOR (`r.floor` if `r.heavy` is absent) -- where it bottoms out.
   *    degraded    halfway between the two, rounded DOWN (a 100/85 pair reads as 92).
   *    after_shots a reference weapon doing `RECOIL_REF_DMG` a hit fires `RECOIL_CLEAN_ROUNDS` (5) clean
   *                rounds and degrades on the next one; a weapon with a different `dmg` scales the clean
   *                count by `k = RECOIL_REF_DMG / dmg` (bigger rounds kick in sooner), floored at 2 clean
   *                rounds so no weapon degrades on its opening shot.
   *    after_heavy `RECOIL_HEAVY_EXTRA_ROUNDS` (3) more clean rounds beyond that, scaled by the same `k`,
   *                then heavy on the next one. Floored at `after_shots + 1`, so the second rung can never
   *                land before or beside the first.
   *    settle_ms   RECOIL_SETTLE_MIN_MS or `recover_ms`, whichever is longer. See that constant: a shorter
   *                floor would let a gap between two rounds read as a player lowering the weapon.
   *
   *  A weapon that cannot degrade (floor == ceiling, most of the catalogue, and every one-press burst
   *  trigger such as the Burst Rifle, which cannot be held in full auto) arms NOTHING: there is no state
   *  for it to change, so there is no write for it to make. Returns null for those.
   *
   *  ⚠ An `after_heavy` at or below `after_shots` is not rejected: the burst that crosses the first
   *  threshold crosses the second in the same breath, so the weapon drops straight to `heavy` in ONE
   *  write and `degraded` never appears. That is coherent, it costs no extra write, and it is the
   *  catalogue's choice to make. PURE. */
  _recoilProfile(row) {
    const r = row && row.recoil;
    if (!r) return null;
    const crisp = +(r.crisp != null ? r.crisp : r.ceiling);
    const bottom = +(r.heavy != null ? r.heavy : r.floor);   // the ladder's floor: `heavy` once the catalogue declares it
    if (!(crisp > 0) || !(bottom < crisp)) return null;
    const stats = row.stats || {};
    const dmg = +((stats.dmg != null ? stats.dmg : row.dmg)) || 0;
    const k = dmg > 0 ? RECOIL_REF_DMG / dmg : 1;
    const clean = Math.max(2, Math.round(RECOIL_CLEAN_ROUNDS * k));   // clean rounds before the burst earns a rung
    const derivedAfter = clean + 1;                                    // the round that DOES earn one
    const after = Math.round(+(r.after_shots != null ? r.after_shots : derivedAfter));
    const settle = Math.max(RECOIL_SETTLE_MIN_MS, +(r.settle_ms != null ? r.settle_ms : r.recover_ms) || 0);
    if (!(after > 0)) return null;
    const mid = Math.round(+(r.degraded != null ? r.degraded : Math.floor((crisp + bottom) / 2)));
    // The two rungs must be DISTINCT VALUES, or the second write wastes a BLE frame sending the value the
    // gun already holds. A ladder too short to split in two collapses back to one step.
    const two = mid > bottom && mid < crisp;
    const extra = Math.round(RECOIL_HEAVY_EXTRA_ROUNDS * k);
    const derivedHeavyAfter = Math.max(after + 1, clean + extra + 1);
    return { crisp, degraded: two ? mid : bottom, afterShots: after, settleMs: settle,
      resetOnRelease: r.reset_on_release === true,   // F663: only an explicit `true` turns it on
      recovery: recoilRecovery(r.recovery),          // F662 R2: hold-length recovery, null when absent or malformed
      heavy: two ? bottom : null,
      heavyAfter: two ? Math.round(+(r.after_heavy != null ? r.after_heavy : derivedHeavyAfter)) : 0 };
  }
  /** (Re)arm the accuracy model for the ACTIVE weapon: spawn, revive, a confirmed weapon swap and the
   *  reconcile re-arm all call this, because each one is a point where the gun's OWN live accuracy is known
   *  to be (or is assumed to be, for an off-slot swap -- a bench gap, not a design one) back at that
   *  weapon's CRISP value, with no burst behind it. A weapon with no usable `recoil` profile, or
   *  `config.recoil === false`, arms nothing. */
  _recoilArm(why) {
    const priorOffset = this._accuracyOffset;
    this._recoil = null;
    const id = this._activeWeaponId(); const row = id && this.weaponRow(id);
    const p = this.recoilEnabled ? this._recoilProfile(row) : null;
    const baked = this._headAccuracy(this.activeSlot);
    const base = baked != null ? baked : 100;
    const target = p ? p.crisp : base;
    const offset = target - base;
    // t4 survives `$WEAP`, so moving from a recoiling weapon to a flat/recoil-off one still needs an
    // owner long enough to clear the inherited modifier. With nothing inherited there is no model and
    // no write, preserving the cheap path for the catalogue's many flat weapons.
    const force = why === 'reconcile';   // an app restart cannot know the durable t4 already on the gun
    if (!p && !force && priorOffset === offset) return;
    this._recoil = { weaponId: id, slot: this.activeSlot, crisp: target, degraded: p ? p.degraded : target,
      afterShots: p ? p.afterShots : 0, settleMs: p ? p.settleMs : RECOIL_SETTLE_MIN_MS,
      resetOnRelease: !!(p && p.resetOnRelease), recovery: p ? p.recovery : null, releasedAt: 0, recoverMs: 0,
      heavy: p ? p.heavy : null, heavyAfter: p ? p.heavyAfter : 0, model: !!p, base,
      value: target, state: 'crisp', burst: 0, dirty: force || priorOffset !== offset,
      lastShotAt: 0, lastWriteAt: 0, lastWriteValue: null, pendingWriteAt: 0,
      lastSeenAcc: null, retried: false, disabled: false, giveUp: false };
    // The gun is at whatever t21 the COMPILED frame baked in, which is 100 on every weapon today: compile.py
    // never writes t21/t22, because every captured frame ships t21 == t22 == 100 (native walk off, F230). So
    // arming asserts nothing and writes nothing. The moment the catalogue declares a `crisp` that is not the
    // frame's own value, the gun and this model would disagree for a whole burst before anything corrected
    // it -- so compare, and mark dirty when they differ. Costs one write a life in that case and nothing today.
    if (p && baked != null && baked !== this._recoil.crisp) {
      this._recoil.dirty = true;
      this.log(`recoil: the compiled $WEAP holds accuracy ${baked}, the weapon's crisp value is ${this._recoil.crisp} — asserting it (${why})`, 'li');
    }
  }
  /** t21 off the compiled `$WEAP` for a slot, or null when there is no frame or the token is not a number.
   *  The one reading of what accuracy the gun is holding before this module writes anything. PURE. */
  _headAccuracy(slot) {
    const f = (this.frames && this.frames.head || []).find(x => typeof x === 'string' && x.startsWith(`$WEAP,${slot},`));
    const p = f ? f.split(',') : null;
    if (!p || p.length <= ACC_CEILING_IDX) return null;
    const n = Number(p[ACC_CEILING_IDX]);
    return Number.isFinite(n) ? n : null;
  }
  /** A shot just left the active slot's magazine (ammo.js `onAmmo`'s account drop, `n` rounds this frame --
   *  almost always 1, but a lost `$ALCD` can report more than one gone at once). Counts it against the
   *  burst; the `afterShots`-th round degrades the weapon and the `heavyAfter`-th round degrades it again,
   *  and every other round costs nothing -- the state is already where the burst puts it, so nothing is
   *  dirty and nothing is written. A burst therefore writes once per STATE CHANGE and never per round,
   *  bounding BLE traffic without touching the magazine. */
  _recoilStep(n) {
    const r = this._recoil; if (!r || !r.model || r.disabled || n <= 0) return;
    const now = this.now();
    r.lastShotAt = now;
    r.burst += n;
    // The BURST decides the state, never the state that came before it. A frame reporting several rounds
    // gone at once (a lost `$ALCD`) must land on the rung those rounds earned in ONE write, rather than
    // walk down a write at a time -- the walk is exactly what F259 took out.
    const want = r.heavy != null && r.burst >= r.heavyAfter ? 'heavy'
      : r.burst >= r.afterShots ? 'degraded'
      : 'crisp';
    if (want === r.state) return;
    r.state = want; r.value = want === 'heavy' ? r.heavy : want === 'degraded' ? r.degraded : r.crisp; r.dirty = true;
    // Flush from HERE rather than waiting for the next tick. The `$ALCD` that booked this round is the
    // freshest accuracy evidence available, and `_recoilFlush` still applies every ordering guard.
    this._recoilFlush(now);
  }
  /** tick(): the settle clock (the trigger quiet for a full `settleMs`, which is long enough that a burst
   *  weapon's own gap between rounds is never read as a release) and the one writer/verify flush. Called
   *  every tick whether or not a shot happened, because settling and the verify-grace expiry are both
   *  TIME, not event, driven. A burst that never reached the threshold is forgotten here too, so three
   *  rounds now and three in a minute are not one six-round burst.
   *
   *  The recovery is ONE step from wherever the burst left the weapon -- degraded or heavy -- straight
   *  back to crisp. The player releases the trigger once, so the gun is told once. */
  _recoilTick(now) {
    const r = this._recoil; if (!r || !this.alive) return;   // a dead gun has no accuracy worth spending a write on (a write would not revive it either, bench 2026-09-17 -- just wasted BLE traffic)
    if (r.model && !r.disabled && this._recoilQuiet(r, now)) {
      r.burst = 0;
      if (r.state !== 'crisp') { r.state = 'crisp'; r.value = r.crisp; r.dirty = true; }
    }
    this._recoilFlush(now);
  }
  /** How long the trigger must be quiet before the tick forgets the burst. `settleMs` for every weapon, and for an
   *  F663 `reset_on_release` weapon the shorter of that and the LOST-RELEASE fallback: twice the slot's fire
   *  interval plus RECOIL_RELEASE_MARGIN_MS (see that constant for the 2026-11-01 numbers behind it). The
   *  release edge itself (`_recoilRelease`) normally gets there first. PURE. */
  _recoilQuietMs(r) {
    if (!r.resetOnRelease && !r.recovery) return r.settleMs;
    const ms = this._fireIntervalMs(r.slot);
    return ms == null ? r.settleMs : Math.min(r.settleMs, 2 * ms + RECOIL_RELEASE_MARGIN_MS);
  }
  /** F662 R2 (brx3's spec, Tony 2026-11-02 "lets go with that"): how long a released degraded or heavy weapon waits before
   *  it is crisp again: `per_round_ms` for every round of the hold past the clean count (`afterShots`), clamped to
   *  `min_ms`..`max_ms`. On the Assault Rifle (after_shots 6, 25/100/500): 7 to 10 rounds 100 ms, 12 rounds 150 ms,
   *  20 rounds 350 ms, 26 or more 500 ms. PURE. */
  _recoilRecoverMs(r) {
    const c = r.recovery;
    return Math.min(c.maxMs, Math.max(c.minMs, c.perRoundMs * Math.max(0, r.burst - r.afterShots)));
  }
  /** Has the trigger been quiet long enough to forget the burst? F662 R2 (a `recovery` weapon off crisp): the timer from
   *  the release, when a release was seen after the last round. A LOST release (the F663 fallback) is inferred at
   *  `_recoilQuietMs` after the last round, and the timer runs from there. Every other weapon: `_recoilQuietMs`. PURE. */
  _recoilQuiet(r, now) {
    if (r.recovery && r.state !== 'crisp') {
      if (r.releasedAt && r.releasedAt >= r.lastShotAt) return now - r.releasedAt >= r.recoverMs;
      return now - r.lastShotAt >= this._recoilQuietMs(r) + this._recoilRecoverMs(r);
    }
    return now - r.lastShotAt >= this._recoilQuietMs(r);
  }
  /** The trigger's `$BUT,0,1`. F662 R2: a pull before the recovery timer runs out cancels it, so the rung and the count
   *  carry into the new pull. A timer that ran out since the last tick restores crisp here first, as the tick would
   *  have (Codex review 2026-11-07: the pull cancelled an expired timer the tick had not seen). */
  _recoilPull() {
    const r = this._recoil; if (!r || !r.recovery) return;
    const now = this.now();
    if (r.model && !r.disabled && r.state !== 'crisp' && this._recoilQuiet(r, now)) {
      r.burst = 0; r.state = 'crisp'; r.value = r.crisp; r.dirty = true;
      if (this.alive) this._recoilFlush(now);
    }
    r.releasedAt = 0;
  }
  /** The trigger's `$BUT,0,0`. S54 (every weapon): a burst still CRISP is forgotten, at no cost in writes.
   *  F663 (Tony 2026-11-02, "simply letting go of trigger immediately resets it"): a `reset_on_release` weapon
   *  also goes back to crisp from DEGRADED or HEAVY, in one write flushed at once. The write takes the normal
   *  path, so every `_recoilFlush` guard still holds it: smoke (fn 23) keeps t4 until its window ends, and a
   *  stun, reload, swap or spawn hold delays it. The dirty value is written when the guard lifts. Bench
   *  2026-09-24 (F308): the release always arrived after the burst's last `$ALCD`, 0 to 60 ms later. */
  _recoilRelease() {
    const r = this._recoil; if (!r || !r.model || r.disabled) return;
    if (r.recovery) {
      // F662 R2: a crisp burst is forgotten as S54 does; a degraded or heavy one starts the hold-length timer, and the
      // tick restores crisp when it runs out (`_recoilQuiet`). A pull before then cancels it (`_recoilPull`).
      if (r.state === 'crisp') { r.burst = 0; return; }
      r.releasedAt = this.now(); r.recoverMs = this._recoilRecoverMs(r);
      return;
    }
    if (!r.resetOnRelease) { if (r.state === 'crisp') r.burst = 0; return; }
    r.burst = 0;
    if (r.state === 'crisp') return;
    r.state = 'crisp'; r.value = r.crisp; r.dirty = true;
    if (this.alive) this._recoilFlush(this.now());
  }
  /** The single writer. Verifies a write already in flight before considering a new one (so a value
   *  that changes again before the verify window closes is simply picked up here, never queued behind
   *  it), then the guards: never mid-reload, never mid-swap, never while the gun is OVERHEATED
   *  (`$ALCD` token 5 at or above `HEAT_LOCKOUT`, bench 2026-09-17: firing stops at 99 and only the
   *  reload lever vents it), and never inside the minimum write gap.
   *
   *  ⚠ The overheat guard read `this.overheatLocked` until 2026-09-17, and NOTHING set that flag, so
   *  the guard was dead code and the writer was free to write through a lockout. Found by the HUD
   *  session reading this file, not by a test: the test asserted the flag, which is the mistake. It
   *  now reads the gun's own heat, and its test drives a real `$ALCD` heat frame. */
  _recoilFlush(now) {
    const r = this._recoil; if (!r) return;
    if (now < this._nativeAccUntil) return;   // S55: native fn-23 smoke/EMP owns t4; never cancel it early
    if (r.pendingWriteAt) {
      if (now - r.pendingWriteAt < ACC_VERIFY_GRACE_MS) return;
      this._recoilVerify(now);
    }
    if (r.disabled || !r.dirty) return;
    // F259 step 2: the minimum gap throttles a RE-SEND (a retry, a re-assertion after a hold), never a state
    // change. See ACC_WRITE_MIN_GAP_MS: the state machine bounds a burst to three writes by itself.
    if (r.value === r.lastWriteValue && now - r.lastWriteAt < ACC_WRITE_MIN_GAP_MS) return;
    // The writer's stand-down set (`STAND_DOWN`), unchanged by the 2026-09-17 maint pass:
    //   reconciling / resync  §3.10: the node infers nothing in these windows, and both re-arm the gun themselves.
    //   switching / reloading the gun is mid-takeover; keep one conservative ordering rule for gun writes.
    //   heat                  merge 2026-09-17: `overheatLocked` was a seam nothing set. The node DOES track the
    //                         lockout (ammo.js `heatBlocksFire`, heat >= HEAT_LOCKOUT on the active slot), and a locked
    //                         gun cannot fire, so the write is both pointless and badly timed.
    //   stunned / accHold     A44/A47/F15: a spawn, revive, operator resync or stun write owns `$AMMO` in flight.
    //   ble                   polish review: no recoil write to a gun whose link just dropped.
    if (this._standDown(['reconciling', 'resync', 'switching', 'reloading', 'stunned', 'heat', 'accHold', 'shotInFlight', 'ble'], now)) return;
    this._recoilWrite(now);
    if (r.giveUp) { r.disabled = true; r.giveUp = false; }
  }
  /** Judge the write `_recoilFlush` is holding open once its grace window has closed (or a fresher
   *  `$ALCD` already answered it -- `_recoilObserve` keeps `lastSeenAcc` current either way). A first
   *  mismatch retries once; a second gives up for the rest of the life: restore crisp t4 and stop
   *  driving accuracy, logged so a field session can see it. */
  _recoilVerify(now) {
    const r = this._recoil; r.pendingWriteAt = 0;
    if (r.lastSeenAcc === r.lastWriteValue) { r.retried = false; return; }
    if (!r.retried) {
      r.retried = true; r.dirty = true;
      this.log(`recoil write unverified (wrote ${r.lastWriteValue}, gun answered ${r.lastSeenAcc}) — retrying`, 'li');
    } else {
      this.log(`recoil write failed twice (wrote ${r.lastWriteValue}, gun answered ${r.lastSeenAcc}) — restoring the crisp value and stopping for this life`, 'le');
      r.value = r.crisp; r.state = 'crisp'; r.burst = 0; r.dirty = true; r.giveUp = true;
    }
  }
  /** Write the absolute `$TMP` t4 modifier against the active weapon's compiled base accuracy. Every
   *  other modifier token stays blank. Bench 2026-09-18 proved this changes real hit rate, does not touch
   *  magazine/reserve, survives `$WEAP`, has no self-decay, and is cleared by `$SPAWN`. */
  _recoilWrite(now) {
    const r = this._recoil; if (!r) return;
    r.dirty = false;
    const modifier = Math.round(r.value - r.base);
    const frame = `$TMP,,,,${modifier},,,,,,,,*`;   // t4 only; twelve commas keep every other modifier blank
    this._write([frame], `accuracy ${r.state} ${r.value}/${r.base}${r.retried ? ' (retry)' : ''}`);
    this._accuracyOffset = modifier;
    r.lastWriteAt = now; r.pendingWriteAt = now; r.lastWriteValue = r.value;
  }
  /** Every `$ALCD` that names a slot feeds this, whether or not a write is pending -- `lastSeenAcc`
   *  stays the freshest live-accuracy report the gun has sent. A frame that MATCHES a pending write
   *  confirms it immediately (bench 2026-09-17: a write applies in 30-90 ms, well inside the grace
   *  window, so a sustained-fire chain does not have to wait out the full grace on every step); a
   *  frame that does not match leaves the write pending -- an early stale answer must not be judged a
   *  failure while the grace window (`_recoilFlush`'s fallback) is still open. */
  _recoilObserve(acc, slot) {
    const r = this._recoil; if (!r || Number.isNaN(acc) || slot !== this.activeSlot) return;
    r.lastSeenAcc = acc;
    if (this.now() < this._nativeAccUntil) return;
    if (r.pendingWriteAt && acc === r.lastWriteValue) { r.pendingWriteAt = 0; r.retried = false; }
  }

  /** S55: native fn-23 smoke/EMP temporarily owns the same absolute modifier. Cancel an open verify,
   *  keep the latest recoil target dirty, and reassert it only after the native recovery window. */
  _nativeAccuracyHold(why, until) {
    if (until >= this._nativeAccUntil) { this._nativeAccUntil = until; this._nativeAccWhy = why; }
    const r = this._recoil;
    if (r) { r.pendingWriteAt = 0; r.retried = false; if (!r.disabled) r.dirty = true; }
  }

  /** Loadout ammo for slot 0 straight from the bundle's spawn frames (display truth for the lobby plate). */
  _loadAmmo() {
    const f = this.frames && this.frames.spawn && this.frames.spawn.find(x => x.startsWith('$AMMO,0,'));
    if (!f) return [null, null];
    const t = f.split(',');
    return [+t[2] || null, +t[3] || null];
  }

  /** Player tapped OK on the result screen → fall through to the 'MATCH COMPLETE' over screen. */
  ackEnd() { if (this.ended) { this.endAck = true; this._changed(); } }

  _writeTeardown(kind, why) {
    this._gun.cancelAll();
    this._armPending = null; this._triggerPending = null;   // F209
    this._pendingHurtWrite = false;   // review 2026-09-19: panic/end teardown must cancel a queued low-health alert too
    this._headCleared = true;   // F529 HIGH: the end and panic frames both `$CLEAR` the gun's head
    if (kind === 'panic') { this._shieldFillAt = 0; if (this.frames && this.frames.panic) this._write(this.frames.panic, `panic (${why})`); else this._write(PANIC_SEQUENCE, `panic (${why})`); return; }
    if (this.frames) {
      this._write(this.frames.end, `end (${why})`);
      this.shield = 0; this._shieldFillAt = 0;
      // A11.4 HUD-driven ending: in infection a survivor whose clock ran out KNOWS it survived -- it never
      // turned -- so it plays "the survivors have held their ground" itself; everyone else gets game_over.
      const c = this.frames.cues || {};
      const survived = why === 'time-expiry' && this.config && this.config.mode === 'infection' && !this._turned && c.survivors_win;
      const f = survived ? c.survivors_win : c.game_over;
      if (f) this._write([f], survived ? 'cue survivors_win' : 'cue game_over');
    }
  }

  // ---------- control ----------
  control({ cmd, seq, match_id, player_id }) {
    switch (cmd) {
      case 'end': case 'recall':
        // A34: MC ends a phone it finds still LIVE in a RETIRED match from that phone's own heartbeat, and names
        // the match. An end for some OTHER match must never stop the one this node is actually playing (a
        // reconnect can deliver a stale end after a newer start). No match_id = the operator's END/RECALL as before.
        if (match_id && this.matchId && match_id !== this.matchId) { this.log(`control ${cmd} for ${match_id} — not this match (${this.matchId}) — ignored`, 'li'); return; }
        // F529 (bench 2026-10-16): MC's abort retires the match, and a heartbeat sent just before the abort still says
        // ARMED in it, so A34 answers with an end that lands on top of the abort. That match never started here.
        if (match_id && match_id === this._abortedMatch && !this.start) { this.log(`control ${cmd} for ${match_id} — this phone aborted that start — ignored`, 'li'); return; }
        if (this.phase === 'live' || this.phase === 'armed' || this.phase === 'lobby'
          || (this.phase === 'idle' && (['live', 'armed', 'lobby'].includes(this._pendingPhase)
            || (this.gunLocked && this.gunLocked.match_id === this.matchId)))) {
          const wasLive = this.phase === 'live' || (this.phase === 'idle' && (this._pendingPhase === 'live' || !!this.gunLocked));
          this._endLocal(cmd, { noMatch: !wasLive });   // F529: an armed or lobby phone never played, so no result comes
        }
        // Silently ignoring it is why "END MATCH EARLY did not reach the HUDs" was undiagnosable:
        // both phones were already in `kitted`, where this is a no-op, and nothing said so anywhere.
        else this.log(`control ${cmd} ignored — phase is ${this.phase}`, 'li');   // correct on an unkitted phone: info, not error
        return;
      case 'abort_start': {
        // Restore r2: a restarted phone is `idle` while its restored phase waits for the gun, and must obey this as a phone
        // that never restarted does with its gun down. A restored ARMED goes back to LOBBY with no schedule (saved, so a
        // second restart keeps it); a restored LIVE ends the match, so the relink sends the end frames.
        const pend = this.phase === 'idle' ? this._pendingPhase : null;
        // F529 (brx3): MC re-sends a missed abort with its match_id, and its seq restarts with MC, so the id decides.
        const held = (this.start && this.start.match_id) || this.matchId;
        if (match_id && held && match_id !== held) { this.log(`control abort_start for ${match_id} — not this match (${held}) — ignored`, 'li'); return; }
        if ((this.phase === 'armed' || pend === 'armed') && (seq == null || (this.start && this.start.seq === seq))) {
          this._abortedMatch = (this.start && this.start.match_id) || this.matchId; this.start = null; this.cuesFired = new Set();
          if (pend) { this._pendingPhase = 'lobby'; this._save(); this._changed(); } else { this._write([PLAYX], 'abort'); this._set('lobby'); }
        // Codex review: a named re-send may carry no seq.
        } else if ((this.phase === 'live' || pend === 'live') && this.start && (this.start.seq === seq || (seq == null && match_id && match_id === held))) { this._pendingPhase = null; this._endLocal('abort_start(live)=recall', { noMatch: true }); }   // F529: MC aborted it, so no result comes
        return;
      }
      case 'resync': case 'respawn': case 'relink':
        // A47 (bench 2026-09-17): the operator's menu on MC's LIVE board, aimed at ONE player. It must name THIS
        // match and, when it names a player, this player: a late push from an older match or a mis-bound phone
        // must never respawn anyone. The LIVE confirm on MC is the operator's confirm, so there is no tap here.
        if (!match_id || match_id !== this.matchId) { this.log(`operator ${cmd} for ${match_id || 'no match'} — not this match (${this.matchId || 'none'}) — ignored`, 'li'); return; }
        if (player_id && this.player && this.player.player_id && player_id !== this.player.player_id) { this.log(`operator ${cmd} for player ${player_id} — not this player — ignored`, 'li'); return; }
        return this._operator(cmd);
      case 'panic':
        this._rebootQ = null; this._rcAgain = false;   // F532: no reboot check survives a panic
        this._gun.cancelAll();
        this._lightGen = (this._lightGen || 0) + 1;   // same as _endLocal: cut off any pending delayed light/cue step immediately, not just once delivered
        this._ann.clear(); this._gun.clear();
        this._gunProbe = null; this._gunProbeRetryAt = 0; this._gunRecovery = null; this.gunLocked = null; this.downReason = null; this._pendingPhase = null;
        if (this.bleUp) this._writeTeardown('panic', 'control'); else { this.pendingTeardown = 'panic'; this.log('panic owed to the gun — link down', 'le'); }
        this._resyncRevive = false;   // a panic does NOT retire the match_id — a NEWER start (higher seq) is still accepted later
        // …but a WS welcome re-delivering the SAME schedule must not re-arm a gun the operator just cleared.
        this._panicked = this.start ? { match_id: this.start.match_id, seq: this.start.seq } : null;
        this.spawned = false; this.alive = false; this.start = null; this.resync = null; this.rc.clear(); this.ready = false; this._spawnCheck = null;   // F416 r3
        if (this.phase !== 'idle' && this.phase !== 'connected' && this.phase !== 'kitted') this._set('kitted');
        else this._changed();   // a cold-restored IDLE latch still owes its clear to storage and the HUD
        return;
      default: return;
    }
  }

  /** A47: one operator action from MC. Every refusal is logged, so "the operator pressed it and nothing
   *  happened" is readable from the phone's log.
   *  - `resync`: `_operatorResync` -- the live gun's state again, with no death and no pool change.
   *  - `respawn`: `_revive` -- the normal revive (full pools, A44 spawn protection, trigger mapped), no death, no kill.
   *  - `relink`: `onRelink` -- the HUD's RELINK GUN (app.js wires it to `link.relink()`). */
  _operator(cmd) {
    const why = this._operatorAct(cmd);
    // F287: RESYNC is not successful merely because its `$LIFE` probe reached the wire. Its result is
    // emitted when that probe answers and the burst starts, or false on dead/no-answer/cancellation.
    if (cmd === 'resync' && !why) return;   // its continuation (including a synchronous write failure) owns the result
    if (why === OP_RESPAWN_HELD) return;    // F530 reviews: a FORCE RESPAWN held to the F13 floor reports when it fires
    this._operatorResult(cmd, why);
  }
  _operatorResult(cmd, why, /** @type {any} */ context = null) {
    // pl3 (2026-09-17): MC learns the outcome through the persisted fact path, so an operator press that did
    // nothing is visible on the board and not only in the phone's log. `why` is the refusal the log shows.
    this.emitFact({ type: 'operator_result', cmd, ok: !why, ...(why ? { why } : {}),
      match_id: context ? context.matchId : this.matchId,
      player_id: context ? context.playerId : (this.player && this.player.player_id != null ? this.player.player_id : null) });
  }
  /** Runs one operator command. Returns null when it acted (for relink: when the relink started), else the short
   *  refusal reason it logged. */
  _operatorAct(cmd) {
    if (cmd === 'relink') {
      // Restore r2: a restored phase waiting for the gun counts, as the gun is exactly what this relinks.
      const p = this.phase === 'idle' && this._pendingPhase ? this._pendingPhase : this.phase;
      if (!(p === 'lobby' || p === 'armed' || p === 'live')) { const why = `phase is ${this.phase}`; this.log(`operator relink ignored — ${why}`, 'li'); return why; }
      if (typeof this.onRelink !== 'function') { const why = 'this build has no relink hook'; this.log(`operator relink ignored — ${why}`, 'le'); return why; }
      this.log('operator relink: dropping and reconnecting the gun', 'lk');
      try { Promise.resolve(this.onRelink()).catch(e => this.log(`operator relink failed: ${e && e.message || e}`, 'le')); } catch (e) { this.log(`operator relink failed: ${e && e.message || e}`, 'le'); return `relink failed: ${e && e.message || e}`; }
      return null;
    }
    // pl3: `resync` is the restart evidence protocol (§3.10). It owns the gun's state until it concludes, and an
    // operator write in the middle would feed it evidence the gun never produced on its own.
    // The first blocking name in `STAND_DOWN` order, turned into the line the operator reads. The table's
    // order IS this message's order, so the refusals come out exactly as they did before the 2026-09-17 pass.
    const blocked = this._standDown(['phase', 'spawned', 'bundle', 'ble', 'reconciling', 'resync', 'tutorial']);
    const why = blocked ? operatorRefusalFor(blocked, this) : null;
    if (why) { this.log(`operator ${cmd} ignored — ${why}`, 'le'); return why; }
    if (cmd === 'respawn') {
      this.log(`operator respawn (${this.alive ? 'alive' : 'down'} at hp ${this.hp})`, 'lk');
      // F530 (re-bench 2026-10-16): F13, a `$SPAWN` within about 2 s of a death wedges the headset in the death flash (2/5 even
      // with the late `$HLOOP,0,0`). A respawn that lands that early waits for the F13 floor, the bundle's down-rearm time.
      const down = this.frames && this.frames.headset && this.frames.headset.down;
      // `_opReviveFloorMs`: a test override. Never under 2 s (Opus review): a bundle cannot lower the F13 protection.
      const floor = this._opReviveFloorMs != null ? this._opReviveFloorMs : Math.max(2000, down && down.rearm_after_ms != null ? down.rearm_after_ms : 2500);
      const wait = !this.alive && this.deadAt ? floor - (this.now() - this.deadAt) : 0;
      if (wait > 0) {
        if (this._opReviveHeld) { this.log('operator respawn ignored — one is already held for the F13 floor', 'li'); return 'already held for the F13 floor'; }
        const life = this._lifeSeq, lg = this._lightGen || 0;
        const ctx = { matchId: this.matchId, playerId: this.player && this.player.player_id != null ? this.player.player_id : null };
        this._opReviveHeld = true;
        this.log(`operator respawn held ${Math.round(wait)} ms: the F13 floor after a death`, 'li');
        this.delay(wait, () => {
          this._opReviveHeld = false;
          // Codex review: a reconcile that opened meanwhile (a relink, a webview that slept) owns the gun's re-arm.
          const why = this._lifeSeq !== life || this.alive ? 'the player was revived meanwhile'
            : this.phase !== 'live' || this.ended || (this._lightGen || 0) !== lg ? 'the game moved on before the hold ended'
            : this.rc.active ? 'the gun relinked during the hold (press again)' : null;
          if (why) { this.log(`operator respawn hold ended: ${why}, no revive`, 'li'); this._operatorResult('respawn', why, ctx); return; }
          this._stunRestore('operator respawn'); this._resyncRevive = false; this._revive(false, null, true);
          this._operatorResult('respawn', null, ctx);
        });
        return OP_RESPAWN_HELD;
      }
      this._stunRestore('operator respawn');   // no write: the revive's own $AMMO re-arms
      this._resyncRevive = false;
      this._revive(false, null, true);
      return null;
    }
    return this._operatorResync();
  }
  /** A47 RESYNC GUN: re-send what a live gun needs to play, and nothing that heals, kills or re-heads it:
   *  `$TID`, the current `$AMMO` per slot (the stun snapshot's counts, never a refill), the trigger mapping
   *  `$BMAP,0,0`, then one `sir_pool` take through `_armLife` (retried on a failed write; on a 'tmp' bundle it also
   *  writes `spawn_protect_off`, so a resync always ends spawn protection). The rejoin reconcile
   *  is not reused: it disarms for RECONCILE_MS, re-arms with the SPAWN counts and writes no `$TID`/`$BMAP`.
   *  The head's own `$GSET` goes first (F645). Never `$SPAWN`, `$PSET` or a head: a config to a gun in play clears `spawned`. A take already pending
   *  (spawn protection, A44) is left to its own trigger. A down player is refused: FORCE RESPAWN is the cure. */
  _operatorResync() {
    // Two refusals of RESYNC GUN's own, kept out of `_operatorAct`'s subset because each names its own cure.
    // The predicate comes from `STAND_DOWN` like every other; only the message is local.
    if (this._standDown(['alive'])) { this.log('operator resync ignored — the player is down (FORCE RESPAWN revives)', 'le'); return 'the player is down'; }
    if (this._standDown(['stunned'])) { this.log('operator resync ignored — stunned (the stun restore re-arms)', 'le'); return 'stunned'; }
    if (this._operatorResyncPending) { this.log('operator resync ignored — already waiting for the gun', 'li'); return 'already waiting for the gun'; }
    // F287: the operator is here because the gun is suspect. Send the safe dead-gun probe ALONE and keep
    // the entire re-arm burst behind the `$HP` answer. No answer means no write; a `$HP,0` takes the normal
    // death path and likewise receives nothing.
    const probe = (this._probeSeq || 0) + 1;
    const pending = this._operatorResyncPending = { probe, queuedAt: this.now(), startedAt: null, sentAt: null, answer: null,
      life: this._lifeSeq, matchId: this.matchId,
      playerId: this.player && this.player.player_id != null ? this.player.player_id : null };
    this._cure = null; this.cure = null;   // the operator's explicit read owns this one probe/reply window
    this._pollAt = this.now();       // this read is also this cadence's divergence poll
    this._operatorResyncSendProbe(pending);
    return null;
  }
  _operatorResyncSendProbe(pending) {
    const written = this._askGun('operator resync: read the gun first',
      { deferClock: true, onStart: () => this._operatorResyncProbeStarted(pending) });
    if (written === null) { pending.queuedAt = this.now(); return; }
    pending.writing = true;
    this._probedLife = this._lifeSeq || 0;   // this accepted probe serves this life's read-back
    const settled = ok => this._operatorResyncProbeSent(pending, ok);
    if (written && typeof written.then === 'function') Promise.resolve(written).then(settled)
      .catch(e => this._operatorResyncProbeSent(pending, false, e));
    else { this._operatorResyncProbeStarted(pending); settled(written); }
  }
  _operatorResyncProbeStarted(p) {
    if (this._operatorResyncPending !== p || p.startedAt != null) return;
    p.startedAt = this.now();
    this._queryAt = p.startedAt; this._probeSeen = {};
  }
  _operatorResyncProbeSent(p, ok, error = null) {
    if (this._operatorResyncPending !== p) return;
    if (ok === false) {
      this._operatorResyncPending = null;
      const why = error ? `probe write failed: ${error && error.message || error}` : 'probe write failed';
      this.log(`operator resync stopped — ${why}; no re-arm burst sent`, 'le');
      this._operatorResult('resync', why, p); this._changed();
      return;
    }
    this._operatorResyncProbeStarted(p); p.sentAt = this.now();
    if (!p.answer) { this._queryAt = p.sentAt; this._probeSeen = {}; }
    // BrxLink can deliver the immediate `$HP` before its write Promise settles. Keep that proof, then
    // consume it now that the serialized batch is known to have completed.
    if (p.answer) this._operatorResyncAnswer('HP', p.answer, true);
  }
  _operatorResyncWrite(p) {
    if (!p || this._lifeSeq !== p.life || this._standDown(GATE.operatorResync)) {
      this.log('operator resync stopped — the game moved on before the gun answer could be used', 'li');
      if (p) this._operatorResult('resync', 'the game moved on before the gun answered', p);
      return;
    }
    const life = p.life;
    this._writeLost = null;   // the live reply is the evidence that retires a lost spawn/revive write
    this._writeBug = null;
    this._spawnCheck = null;  // ...and the F416 check with it, so the HUD's FORCE RESPAWN warning and MC agree
    const tid = this._liveTid();
    const ammo = this.am.acctWroteRows(Object.entries(this.am.liveAmmo()).map(([slot, [mag, res]]) => `$AMMO,${slot},${mag},${res},1,*`));   // bug 3a: their echo is bookkeeping
    const bmap = ((this.frames && this.frames.revive) || []).find(f => typeof f === 'string' && f.startsWith('$BMAP,0,0')) || '$BMAP,0,0,,,,,*';
    // Review 2026-09-19: a timed respawn's weapon delay holds the trigger with `$BMAP,0,98` (`_triggerPending`).
    // RESYNC must not overwrite that with `$BMAP,0,0` (weapon systems live) mid-hold -- `_triggerLive` writes
    // the real one once the delay is over. `$TID`/`$AMMO` are independent of the hold and still go out.
    if (this._triggerPending) this.log('operator resync: weapon delay still holds the trigger -- $BMAP,0,0 held back', 'li');
    // F645: the head's `$GSET` too. A gun that lost it (friendly fire off in an FFA) took no hit all match, and
    // a resync that re-sent only `$TID` and the table did not cure it.
    const gset = this._headGset();
    this._writeMust([...(gset ? [gset] : []), ...(tid != null ? [`$TID,${tid},*`] : []), ...ammo, ...(this._triggerPending ? [] : [bmap])], 'operator resync',
      () => this._lifeSeq === life && !this._standDown(GATE.operatorResync));
    this._holdAccuracyWrites('operator resync');   // A47: the resync's own `$AMMO` (and its one retry) owns the counts
    if (this._protectsSpawn()) {
      if (this._armPending) this.log('operator resync: hit reception is still spawn-protected — the take follows the first shot or the cap', 'li');
      // F121 rebuild: the table is re-sent whatever `_sirLive` says. The operator is here because the gun is not
      // behaving, and a gun that rebooted has lost its table without any write of ours to say so (F11).
      else { this._sirLive = false; this._armPending = this._repairArm(); this._armLife('operator resync'); }
    } else {
      this._write(this._pickTable('sir_pool'), 'operator resync: hit audio');   // a pre-A44 bundle: the take, when it has one
    }
    this.log(`operator resync done — hp ${this.hp}, tid ${tid != null ? tid : '?'}`, 'lk');
    this._operatorResult('resync', null, p);
    this._changed();
  }
  _operatorResyncAnswer(kind, t = null, solicited = false) {
    const p = this._operatorResyncPending;
    if (!p || kind !== 'HP' || p.probe !== this._probeSeq) return;
    if (p.sentAt == null) {
      if (p.startedAt != null) p.answer = t;   // during THIS probe's send; pre-start HP belongs to older traffic
      return;
    }
    if (this.now() - p.sentAt > QUERY_REPLY_MS) { this._operatorResyncTick(this.now()); return; }
    this._operatorResyncPending = null;
    const answerHp = t && t[1] !== undefined ? (+t[1] || 0) : this.hp;
    if (!this.alive || answerHp <= 0) {
      this.log('operator resync stopped — the gun answered dead; no re-arm burst sent', 'le');
      this._operatorResult('resync', 'the gun answered dead', p);
      this._changed();
      return;
    }
    this._operatorResyncWrite(p);
  }
  _operatorResyncTick(now) {
    const p = this._operatorResyncPending;
    if (!p) return;
    if (this._lifeSeq !== p.life || this._standDown(GATE.operatorResync)) {
      this._operatorResyncPending = null;
      this.log('operator resync stopped — the game moved on before the gun answered', 'li');
      this._operatorResult('resync', 'the game moved on before the gun answered', p);
      this._changed();
      return;
    }
    if (p.sentAt == null) {
      if (!p.writing && !this._magQuery) this._operatorResyncSendProbe(p);
      if (now - p.queuedAt <= OPERATOR_PROBE_WRITE_MS) return;
      this._operatorResyncPending = null;
      this.log('operator resync stopped — probe write did not finish; no re-arm burst sent', 'le');
      this._operatorResult('resync', 'probe write did not finish', p); this._changed();
      return;
    }
    if (now - p.sentAt <= QUERY_REPLY_MS) return;
    this._operatorResyncPending = null;
    this.log('operator resync stopped — no answer from the gun; no re-arm burst sent', 'le');
    this._operatorResult('resync', 'the gun did not answer', p);
    this._changed();
  }

  // ---------- feedback (§3.6) ----------
  feedback(body, envT) {
    const t = body.t != null ? body.t : envT;
    // S56 "what hit me": MC's relay of a hit WE landed is a stats-only message -- no cue, no LED, no moment.
    // The victim's OWN phone already played the hit/kill feedback for it; this is purely the ledger `state()`
    // publishes, so it returns here rather than falling into the generic cue/SFLASH write below. It runs BEFORE
    // the age gate: that gate stops a stale kill SOUND, and a victim that flushes its facts late still landed the hit
    // (`_lifeForFact` decides which life it belongs to).
    if (body.kind === 'hit') { this._bookDealtHit(body, t); this._changed(); return; }
    if (body.kind === 'kill') { const life = this._lifeForFact(t); if (life) life.kills += 1; }   // death screen: booked before the age gate, like a hit
    if (t != null && this.now() - t > C.FEEDBACK_MAX_AGE_MS) { this.log('feedback too old — ignored', 'li'); return; }
    const pick = body.cue ? { frame: body.cue, tag: '' } : this._pickCue(body.kind);   // A15: a random take from the pool (kill confirms + taunts)
    const cue = pick.frame;
    this._write([SFLASH], `feedback ${body.kind}`);   // the sight flash is the gun's light, not the announcer: it lands at once
    // A11.4 Halo-style medals: a kill can carry several ("killtacular" + "killing_spree"); each plays
    // its cue from THIS node's bundle, back to back, and replaces the plain kill line. A cue that is
    // "" is deliberately mute (announcer off) and is skipped; a missing one is skipped too.
    const medalCues = (Array.isArray(body.medals) ? body.medals : [])
      .map(m => ({ m, f: this.frames && this.frames.cues && this.frames.cues[m] })).filter(x => x.f);
    const lg = (this._lightGen = this._lightGen || 0);   // teardown snapshot: neither a medal line nor the feedback cue may land after the match ended
    // S57 (docs/ir-callouts.md): kill confirm, first to arrive, once. An IR DOWN_BY naming us plays the kill
    // cue over `_irKillConfirmed`, and it usually beats MC here (IR is local, this is a BLE round trip). When it
    // already has, this plain kill line is redundant and is skipped; medal cues still play regardless, because
    // they carry information the IR word does not, and the score below moves exactly as it always did -- only
    // MC's feedback ever touches it. The two channels pair ONE-TO-ONE (`_takeKillMatch`), never by a timestamp.
    // S57: MC names the victim's team by its team_id; resolve it to the tid through this match's own teams, since the IR
    // word names it by tid (a team_id is a free config string, not always the colour key TEAM_KEY assumes)
    const vtRow = body.victim_team != null ? ((this.config && this.config.teams) || []).find(x => x.team_id === body.victim_team) : null;
    const vt = vtRow && Number.isInteger(vtRow.tid) ? vtRow.tid : null;
    const irMatch = body.kind === 'kill' ? this._takeKillMatch(this._irKillOpen, vt, this.now()) : null;
    const irAlreadyConfirmed = !!irMatch;
    let laneRow = null;
    if (body.kind === 'kill') {   // the HERO lane: MC names the IR word's row in place, or makes its own
      if (irMatch && irMatch.lane) this._laneUpdate(laneRow = irMatch.lane, { victim: this.victimName(body), medals: Array.isArray(body.medals) ? body.medals.slice() : [], src: 'IR · MC' });
      else laneRow = this._laneKill({ victim: this.victimName(body), team: body.victim_team, medals: Array.isArray(body.medals) ? body.medals : [], src: 'MC' });
    }
    let mcEntry = null;
    if (body.kind === 'kill') {
      if (this.score) this.score = { ...this.score, kills: (this.score.kills || 0) + 1 };
      else this.score = { kills: 1 };
      this.scoreAt = this.now();
      if (!irAlreadyConfirmed) this._mcKillOpen.push(mcEntry = { at: this.now(), team: vt, lane: laneRow });   // an unmatched MC confirm waits for its IR twin
    } else if (!cue) { this._eventLeds(body.kind); this._changed(); return; }
    // docs/announcer.md: the lines, the LED burst and the kill card are ONE announcer item (`kill_confirmed`, the top
    // priority), so a lead change or anything else MC sends with this kill waits for it instead of playing on top.
    // The matched IR confirm's own item: an IR confirm that is dropped unplayed leaves the pairing list (`onDrop`), so a
    // match here was either heard already or is still waiting, never lost.
    const ir = irMatch && irMatch.item && (irMatch.item === this._ann.current || this._ann.queue.includes(irMatch.item)) ? irMatch.item : null;
    let irAt = irMatch && irMatch.item && irMatch.item.startedAt != null ? irMatch.item.startedAt : null, plain = !!cue && !irAlreadyConfirmed;
    if (ir && ir !== this._ann.current) {
      // Its IR twin is still WAITING: it was never heard or shown, so MC's item replaces it and speaks the kill itself.
      this._ann.remove(ir); irAt = null; plain = !!cue;
      this.log('announcer: MC named the kill before its queued IR confirm played: one item, MC\'s', 'li');
    } else if (ir && !medalCues.length) {
      // The IR confirm is ON AIR: MC's named card replaces its card in place (no second line, no second flash), and
      // holds the slot for the card's own hold. Nothing new to say, so nothing waits.
      this.show('card', { kind: 'kill', at: this.now(), data: { victim_team: body.victim_team, victim: this.victimName(body), medals: [], ir_paired: true, ir_at: irAt } });
      this._ann.extend(ir, this.now() + KILL_CARD_MS);
      this._eventLeds(body.kind);
      this._changed();
      return;
    } else if (ir) this._ann.release(ir);   // on air with medals to say: they follow the IR line the moment it ends
    if (!plain && !medalCues.length && body.kind !== 'kill') { this._changed(); return; }
    if (cue && !plain && !medalCues.length) this.log('feedback: kill line skipped: the IR confirm for this kill already said it (S57)', 'li');
    const isKill = body.kind === 'kill';
    let medals = medalCues, medalList = Array.isArray(body.medals) ? body.medals.slice() : [], owed = null;
    if (isKill) {
      // Round 2 M1, a spree: older MC kills still WAITING fold into this one item, so the queue never stacks a line per
      // kill. The newest medal line only (a triple supersedes the double), the newest card. FIRST BLOOD is never folded:
      // it is said first, then the newest tier (it is a different fact, and the `medal` rank makes it wait behind a lead
      // change, so a second kill often lands while it waits). The card lists every folded medal. The folded items leave
      // WITHOUT `onDrop`: their pairing entries stay, marked as said, so their IR twins do not speak for them either.
      const waiting = this._ann.queue.filter(q => (q.kind === 'kill_confirmed' || q.kind === 'medal') && q.src === 'mc');
      if (waiting.length) {
        waiting.forEach(q => { this._ann.remove(q); if (q.entry) q.entry.killLine = true; });
        const folded = waiting.flatMap(q => q.medals || []);
        // HUD QA R2-11: fold only WITHIN a medal kind. The newest multi-kill and the newest streak are different facts
        // (KILLTROCITY is not KILLING SPREE), so each keeps its own line.
        const all = [...folded, ...medals], newest = kind => all.filter(x => MEDAL_KIND[x.m] === kind).pop();
        medals = [all.find(x => x.m === 'first_blood'), newest('multi'), newest('streak')].filter(Boolean);
        medalList = [...new Set([...waiting.flatMap(q => q.medalList || []), ...medalList])];
        owed = (waiting.find(q => q.killF) || {}).killF || null;   // X8: a folded item that still owed its plain kill line
        this.log(`announcer: ${waiting.length} waiting kill confirm(s) folded into this one (${medals.length ? medals[0].m : 'the plain line'})`, 'li');
      }
    }
    const lines = medals.length ? medals.map(x => ({ f: x.f, why: `medal ${x.m}`, k: x.m })) : plain ? [{ f: cue, why: `feedback cue ${body.kind}${pick.tag}`, kill: true, k: body.kind }] : [];
    // X8: a spree fold never loses a kill: when a folded item still owed its plain line and this item says none, it says it first
    if (owed && !lines.some(x => x.kill)) lines.unshift({ f: owed, why: 'feedback cue kill (folded in a spree)', kill: true, k: 'kill' });
    // C1 (Tony's match 2026-09-24): an IR twin skips its own kill line only when THIS item really says one. A medal
    // replaces MC's plain line, so a medal-only item leaves the confirmation to the IR word.
    if (mcEntry) mcEntry.killLine = lines.some(x => x.kill);
    const cm = this.frames && this.frames.cue_ms;
    // Round 3 M4: each line starts when the one before it has ENDED (plus ANNOUNCE_GAP_MS), never on a fixed 2 s grid: a
    // 2.5 s medal on a 2 s grid queued in the gun past the item's slot, and the next kill's stop cut its tail. So the
    // item's sound is the SUM of its clips and the gaps actually used.
    const lens = lines.map(x => clipMs(x.f, cm ? cm[x.k] : undefined));
    const at = []; lens.reduce((t, ms, i) => { at[i] = t; return t + ms + ANNOUNCE_GAP_MS; }, 120);
    const audioMs = lines.length ? at[lines.length - 1] + lens[lines.length - 1] : 0;
    // docs/announcer.md: once this kill's line was said (its IR twin started and was not muted), what is left to say is
    // medal lines only. They rank `medal`, after a lead change, so the lead MC sent with this kill is not held behind them.
    const killSaid = isKill && medals.length > 0 && irAt != null && !(irMatch && irMatch.item && irMatch.item.muted) && !lines.some(x => x.kill);
    const killF = (lines.find(x => x.kill) || {}).f || null;   // X8: the plain line this item owes, for a later spree fold
    /** The lines from `from` on: when each starts after the item does, and the sound they make together. */
    const timing = from => { const a = []; let t = 120; for (let i = from; i < lines.length; i++) { a.push(t); t += lens[i] + ANNOUNCE_GAP_MS; } return { at: a, audioMs: a.length ? a[a.length - 1] + lens[lines.length - 1] : 0 }; };
    /** docs/announcer.md: cut by a stop at my death or respawn, only the lines not yet finished are said again. */
    const resume = (now, it, startedSaid) => {
      const from0 = it.from || 0, t0 = timing(from0), el = now - it.startedAt;
      const i = t0.at.findIndex((a, j) => (startedSaid ? a : a + lens[from0 + j]) > el);
      if (i < 0) return null;
      // the copy owes only its unsaid lines: a later spree fold must not say again what this one already said
      const rest = lines.slice(from0 + i);
      return { from: from0 + i, audioMs: timing(from0 + i).audioMs, medals: (it.medals || []).filter(x => rest.some(l => l.k === x.m)), killF: rest.some(l => l.kill) ? it.killF : null };
    };
    const item = this._ann.push({ kind: isKill ? (killSaid ? 'medal' : 'kill_confirmed') : 'alert', src: 'mc', key: isKill ? null : `fb:${body.kind}`, audioMs, entry: mcEntry, medals, medalList, killF, resume,
      bannerMs: isKill ? Math.max(KILL_CARD_MS, audioMs) : 0,
      ok: () => this._lightGen === lg,
      onDrop: () => { if (mcEntry) this._mcKillOpen = this._mcKillOpen.filter(x => x !== mcEntry); },   // unheard: no IR twin may pair with it
      play: ({ muted }, self) => {
        // hardware-proven gap (seed): the flash, then the line; medal lines back to back, MEDAL_GAP_MS apart
        if (muted && mcEntry) mcEntry.killLine = false;   // said nothing after all: a later IR twin speaks for itself
        // My own kill is must-hear, every line of it (round 3 M3): each medal line goes out after the one before it has
        // ended, so its flush finds nothing of ours to cut.
        // `cut`: my death stopped it; `from`: a cut item said again starts at its first line not yet said
        const from = self.from || 0, t0 = timing(from);
        if (!muted) lines.slice(from).forEach((x, i) => this.delay(t0.at[i], () => { if (this._lightGen === lg && !self.cut) this._sayMust(x.f, x.why); }));
        if (medals.length) this.medals = medalList;
        this._eventLeds(medals.length ? medals[0].m : body.kind);   // A11.8: the headset's small LED flash (+ any burst) for the top medal
        // `ir_paired` (presentation only): an IR KILL CONFIRMED card already flashed for this kill, so the HUD must not
        // flash and buzz a second time for it (QA polish round 2). `ir_at` is that card's own `callout.at`, so the HUD
        // matches the exact card and an IR card whose MC twin never came can never stand in for it.
        if (isKill) this.show('card', { kind: 'kill', at: this.now(), data: { victim_team: body.victim_team, victim: this.victimName(body), medals: medalList, ir_paired: irAt != null, ir_at: irAt } });
        this._changed();
      } });
    if (mcEntry) mcEntry.item = item;
    this._changed();
  }

  /** A11.4 named game event from MC (lead change, next kill wins, flag captured, bomb planted, VIP down…):
   *  play this node's own cue + LED burst for it and show the text as a HUD alert. Stale ones are dropped
   *  like feedback. `hud: false` on the body suppresses the banner (sound/lights still play). */
  alert(body, envT) {
    if (!body || !body.kind) return;
    const t = body.t != null ? body.t : envT;
    if (t != null && this.now() - t > C.FEEDBACK_MAX_AGE_MS) { this.log(`alert ${body.kind} too old — ignored`, 'li'); return; }
    if (this.phase !== 'live' && this.phase !== 'armed') return;
    const me = this.player && this.player.player_id;
    if (body.kind === 'infected' && this._turned && body.player_id_subject && body.player_id_subject === me) return;   // already played on the flip (HUD-driven); MC's copy is for the others
    // docs/announcer.md: the cue, the LED burst and the banner are one announcer item; the state below is not
    this._announceAlert(body.kind, body.text, { hud: body.hud !== false, subject: body.player_id_subject || null, src: 'MC' });
    // A11.6 carrier blink: MC names who holds it (`carrier`) and whose flag it is (`flag_tid`)
    if (body.kind === 'objective_taken' && me && body.carrier === me) this._carrier(true, body.flag_tid != null ? body.flag_tid : (this.team ? this.team.tid : 0));
    if ((body.kind === 'objective_scored' || body.kind === 'flag_returned') && this.carrying != null && (!body.carrier || body.carrier === me)) this._carrier(false);
    // A19 (S10): a held headset ROLE named by MC — `role: {name, on, tid?}` — goes through the same mechanism the
    // carrier blink and the infection flip already use. The names are the five §3.3 states; anything else is
    // logged and IGNORED, so a newer MC can never paint an arbitrary state on the lamp (the lamp shows only what
    // this bundle's `headset.role` table can express).
    if (body.role && typeof body.role === 'object') {
      const r = body.role;
      if (['carrier', 'infected', 'vip', 'beacon', 'extracted'].includes(r.name)) this._setRole(r.name, !!r.on, r.tid != null ? r.tid : null);
      else this.log(`alert role ${String(r.name)} unknown — ignored`, 'li');
    }
    this.log(`alert ${body.kind}`, 'lk');
    this._changed();
  }

  // ---------- BRX frames (§3.2) ----------
  feedFrame(f) {
    this._awake();                   // §3.11: a frame off the gun is proof too — the JS ran to parse it
    this._gunProbe = null; this._gunProbeRetryAt = 0;   // F272: any MCU frame answers/cancels a pre-verdict liveness probe
    this.lastGunFrameAt = this.now(); // B4: ANY frame is proof the link is alive — feeds the staleness watchdog in tick()
    const t = toks(f), cmd = t[0];
    // A full head emits zero-pool LCD/HP echoes while it is still crossing the serialized writer. They remain
    // useful proof that the MCU is talking (accounted above), but are not combat state: only a confirmed head
    // settlement may book the deliberate desync recovery death and start its respawn clock.
    if (this._gunRecovery && (cmd === 'HP' || cmd === 'LCD' || cmd === 'ALCD')) return;
    // F208: the gun answered. F264: ...answered WHAT, though. A pool frame the node ASKED for (`$QUERY,*`, the
    // cure or the 20 s divergence poll) proves the gun is reporting its pools, so `lastPoolAt` is honest -- and it
    // proves nothing about the trigger pull that is still unanswered, so the no-fire count must survive it.
    // Reset the count on a solicited reply and the poll would quietly retire the only detector this fault has.
    // ⚠ `$LCD` ONLY. A `$QUERY` reply's pool frame is an `$LCD` (protocol row; the F264 log: `tx $QUERY` -> `rx
    // $LCD,45,70,0,0,32,192`), never an `$ALCD` or an `$HP`. Widen this to `$ALCD` and a shot that lands inside a
    // poll's 1.5 s window reads as OUR reply, its pull is never cleared, and three such coincidences would
    // manufacture the very `no_fire` the poll exists to resolve.
    const solicited = cmd === 'LCD' && this._spawnLcdEcho(t) ? false : this._solicited(cmd);
    // EFF-3 (efficiency review 2026-10-10): an ANSWERED `$LIFE` read IS this cadence's divergence poll, whoever asked.
    // F272's liveness probe, the cure and the poll write the same frame and this one path judges every answer, so a
    // quiet gun F272 reads every 8 s needs no poll on top (measured: 9 reads a minute down to 7). A solicited `$HP` only ever
    // answers `_askGun` (`$QUERY` never opens the `$HP` token). An UNANSWERED probe stamps nothing: the poll stays due.
    if (solicited && cmd === 'HP') this._pollAt = this.now();
    if (solicited) this.lastPoolAt = this.now();
    else if (cmd === 'HP' || cmd === 'LCD' || cmd === 'ALCD') {
      this.lastPoolAt = this.now(); this._shotDueAt = null; this._noFirePulls = 0;   // F208: the gun answered the trigger
      // F264: ...and an UNSOLICITED pool frame is the gun working again, unasked. That retires the verdict, so
      // `GUN NOT ANSWERING - FORCE RESPAWN` cannot sit on the operator's board for the rest of a match over a gun
      // that came back. Crying wolf is its own failure: the next real one would be read as the same stale chip.
      if (this.cure) { this.log(`cure verdict '${this.cure.verdict}' cleared — the gun is reporting again`, 'li'); this.cure = null; }
    }
    // F532 (bench 2026-10-16): `$PHONE` wakes a power-cycled gun, and the reconcile's read then answers `$HP,0,0,0`, as a dead
    // gun does. Inside the relink reconcile, for a player the phone knew alive, one `$QUERY` decides which it is.
    // F640 (2): the operator's RESYNC reads the gun with the same `$LIFE`, so a rebooted gun answers it the same way. The
    // pools it saves are the ones the phone holds now (it has no relink); the resync ends here, the check decides the rest.
    // Review: only THIS resync's probe counts (older traffic before it started is not its answer), a check already pending
    // owns every all-zero read until it settles (a cure or liveness `$LIFE` must not book the death it is deciding), and a
    // resync's check may wait out a busy shared `$QUERY` (`_rebootSend` waits on the tick).
    const rsp = cmd === 'HP' && solicited && !(this.rc && this.rc.active) ? this._operatorResyncPending : null;
    const rs = rsp && rsp.probe === this._probeSeq && rsp.startedAt != null ? rsp : null;
    if (cmd === 'HP' && solicited && this.phase === 'live' && (this.rc.active || rs || this._rebootQ) && t.slice(1, 4).every(v => (+v || 0) === 0)) {
      if (rs && !this._rebootQ) this._rcPools = { health: this.hp, armor: this.armor, shield: this.shield };
      if (this._rebootQ || this._rebootCheck('an all-zero read', rs) !== false) {
        if (rs) {
          this._operatorResyncPending = null;
          this.log('operator resync: the gun read all zeros, so a reboot check decides (no death unless the gun died)', 'li');
        }
        this._changed(); return;
      }
      if (rs) this._rcPools = null;
    }
    switch (cmd) {
      case 'HP': this._onHp(+t[1] || 0, +t[2] || 0, t[3] !== undefined && t[3] !== '' ? (+t[3] || 0) : this.shield, solicited); this._poolVerify(this.hp, this.armor, this.shield, solicited); if (solicited || this._operatorResyncPending) this._operatorResyncAnswer('HP', t, solicited); if (solicited) this._cureAnswer('HP', t); break;
      case 'LCD': {
        // F532 HIGH (re-bench 0.4.23): a head written to heal a live gun starts with `$START`, which answers `$LCD,0,0,0,0,0,0`
        // inside the $QUERY's reply window; read as the gun's pools it booked a desync death on top of the heal.
        const he = this._headEcho;
        if (this.phase === 'live' && he && this.now() < he.until && t.slice(1, 7).every(v => (+v || 0) === 0)
          && !(this.latch && this.latch.at >= he.since) && !this._rebootQ) {   // Opus review: a pending reboot check owns its answer
          this._headEcho = null;
          this.log('an all-zero $LCD inside a head heal: the head\'s own echo, not the gun\'s pools (F532)', 'li'); break;
        }
        // F532 (bench 2026-10-16): a power-cycled gun answers all zeros (a real death `$LCD` carries the slot's magazine and
        // reserve). Inside the relink reconcile that is checked with one `$QUERY`, and is never a death on its own.
        if (this.phase === 'live' && (this.rc.active || this._rebootQ) && t.slice(1, 7).every(v => (+v || 0) === 0) && (this._rebootQ || this._rebootCheck('an all-zero read') !== false)) break;   // a pending check owns its own answer
        if (this._rebootQ) { const q = this._rebootQ; if (q.down) this._rebootDownProven(q); this.log('reboot check: the gun answered with its magazine, so it is set up and the read was real', 'li'); this._rebootQ = null; if (q.op) this._operatorResult('resync', 'the gun answered dead', q.op); }   // a death $LCD books below
        // C.4b (bench 2026-10-16, HIGH): a `$SPAWN`'s own `$LCD` carries slot 0's refilled magazine and reserve. A live spawn
        // whose echo reads 0/0 is a gun with no `$WEAP` (a head that was cut short): the player would play with no ammo.
        // Once per life, the head goes back and the life is re-armed at its pools (`_headHeal`, no death). Reviews: only the
        // first positive `$LCD` after the burst reached the gun is its echo; never under a stun (it zeroes the ammo on
        // purpose), a reconcile; never when the burst itself wrote slot 0 at 0/0; two heals a start.
        // Codex re-check: `_lifeBurst` clears once the burst reaches the gun, so the reach time comes from `_burstReached`.
        const lb = this._lifeBurst && this._lifeBurst.life === this._lifeSeq ? this._lifeBurst : null;
        const br = this._burstReached && this._burstReached.life === this._lifeSeq ? this._burstReached : null;
        const echoFrom = lb ? lb.reachedAt : br ? br.at : this._spawnAt;   // a queued burst: from when it reached the gun (null: not yet)
        if (this.phase === 'live' && this.alive && echoFrom != null && this.now() >= echoFrom
          && this._spawnEchoLife !== this._lifeSeq && (+t[1] || 0) > 0 && this.now() - echoFrom <= SPAWN_ECHO_MS
          && !(/slot confirmation/.test(this._magQuery?.why || '') && this._magQuery.at != null && this._magQuery.at >= echoFrom)
          && !this.stunned && !this.rc.active && (t[4] === undefined || t[4] === '' || +t[4] === 0)) {   // Codex re-check: slot 0 only, and a skipped frame keeps the latch
          this._spawnEchoLife = this._lifeSeq;
          const wrote = this.am.liveAmmo()[0];
          if ((+t[5] || 0) === 0 && (+t[6] || 0) === 0 && this.frames && this.frames.head && !(wrote && +wrote[0] === 0 && +wrote[1] === 0)) {
            if ((this._spawnEchoHeals || 0) >= 2) this.log('C.4b: the spawn echo still shows no weapon after two heals: FORCE RESPAWN or power-cycle the gun', 'le');
            else {
              this._spawnEchoHeals = (this._spawnEchoHeals || 0) + 1;
              this.log(`C.4b: the spawn echo shows no weapon (slot 0 at 0/0): the head is gone (heal ${this._spawnEchoHeals} of 2)`, 'le');
              this._spawnCheck = null;   // Opus review: F416's re-send repeats the burst, not the head, so the heal takes over
              this._headCleared = true; this._healPools = { health: this.hp, armor: this.armor, shield: this.shield, refill: true };   // the gun lost the ammo, not the player: refill it
              this._headHeal('spawn echo with no weapon');
            }
          }
        }
        if (this._selfHitLcd(+t[1] || 0)) break;   // F438 polish r2: the lethal self-hit's own `$LCD,0` twin
        // Config read-back waits for the status body separately. Its $LCD has finished using the shared reply slot.
        if (this._magQuery?.why === 'config read-back' && this._magQuery.at != null
            && this.now() - this._magQuery.at <= QUERY_REPLY_MS && this._probeShapeOk(t)) this._magQuery = null;
        if (solicited && this._magQuery && this._probeShapeOk(t) && /^\d+$/.test(t[4] || '')) {
          const q = this._magQuery; this._magQuery = null;
          if (q.onReply && +t[1] > 0 && this.alive && this.phase === 'live') q.onReply(+t[4]);
          else if (+t[1] > 0 && q.onTimeout) q.onTimeout();
        }
        this.hp = +t[1] || 0; this.armor = +t[2] || 0;
        if (this.hp > 0) { this._gunHpPosAt = this.now(); this._writeBug = null; }   // polish r1 (Codex): the F416 hold ends here too
        // Late-start quirk (b): the previous pools follow the `$LCD` too, as stage.py's do (its previous pools ARE the live
        // ones). On a late start the divergence poll reads the unspawned gun's `$HP,0,0,0` (B5 holds it), then the
        // `$QUERY`'s `$LCD` reports the full pools. Left at 0, the spawn read-back's `$HP,45,70,0` read as a GAIN: a
        // phantom "armour up" line and a +70 float. Shield stays: the node does not read it from an `$LCD` (see the NOTE below).
        this._prevHp = this.hp; this._prevArmor = this.armor;
        this.poolSrc = 'gun';            // R2-3: the pool in the next heartbeat is the GUN's, not our model's
        if (this.hp > 0) this._armedThisLife = true;   // B5: the gun has now confirmed a life on the wire -- the settle window is over
        // NOTE: the node does not write this.shield from $LCD token 3. F518 (bench 2026-10-16) confirmed that a
        // `$QUERY` reply's t3 is the live shield, but the `$HP` stream already carries it. Reading t3 here is an
        // untested change to the shield model, so it needs its own tests first.
        // Bug 3a: `$LCD,hp,armor,shield,SLOT,mag,res` books its magazine and reserve on its OWN slot token (t[4]), never
        // on `activeSlot` (brx1, 2026-10-02: a healthy spawned gun's `$QUERY` reads `$LCD,45,0,105,0,52,360`, slot 0).
        // An `$LCD` never moves the trigger (ammo.js `onAmmo`, `lcd`): its slot is the last shot's (bench 2026-10-17).
        // The F416 spawn check compares its slot against `activeSlot` as the node's own view.
        // Letting every report move the trigger would make that
        // comparison agree with itself, and the bench P0 (an unspawned gun on the head's last `$WEAP`, slot 2) would show
        // the wrong weapon instead of being caught. Only a round moves the trigger.
        // A frame with no slot token reads slot 0.
        if (t[5] !== undefined && !(this._spawnCheck && this._spawnCheck.queryAt && !this._spawnCheck.done)) this.am.onAmmo(+t[5] || 0, t[6] !== undefined ? +t[6] : null, t[4] !== undefined && t[4] !== '' ? +t[4] : 0, null, true);   // a spawn query's answer is F416's to judge
        if (this.awaitingEcho && !this.headEcho) this.headEcho = f;
        // F549 r2 (Codex sol, 2026-10-24): an `$LCD` is never config proof. The head's only `$LCD` is `$START`'s zeroed one;
        // any other in the window answers something else, and a late `$QUERY` reply carries the OLD config. Only the slot-0 `$ALCD` proves it.
        // The zeroed `$LCD` is `$START`'s answer (protocol `$START`): the gun is clear, so a later `$ALCD` is the new head's.
        if (this.awaitingEcho && t.length >= 7 && t.slice(1, 7).every(x => x === '0')) this.headStartSeen = true;
        const wasResync = !!this.resync;
        this._spawnCheckSeen(this.hp, this.armor, 0, t);   // F416: only a queried `$LCD` proves the weapon state
        if (this.resync) this._resyncEvidence('lcd');
        // F264: a SOLICITED zero is a `desync` death by the §3.3 definition -- the node learned the `$HP,0` out of
        // band, from its own question, rather than from a live hit sequence. There is ONE death path and this is
        // it: the cure books nothing itself. (§3.3's wording names the reconcile and the resync; the poll is the
        // third way in and wants folding into the spec.)
        if (this.phase === 'live' && this.hp === 0 && this.alive && !this._deathPending()) this._death(wasResync || this._probeZero(solicited));
        if (solicited) this._cureAnswer('LCD', t);
        this._poolVerify(this.hp, this.armor, this.shield, false);   // F341: a `$SPAWN`'s own `$LCD` carries the pools it armed
        break;
      }
      case 'ALCD': {
        if (this.awaitingEcho && !this.headEcho) this.headEcho = f;
        // F549 r2 review (Codex sol): an `$ALCD` before `$START` ran is the OLD weapon's (a late round or reload on a re-push).
        // Once `$START` answered, or the whole head is out, the gun holds no old weapon, so a slot-0 report is the new head's.
        const w0 = this._headWeap0;   // F636: or the head's own slot-0 numbers, after its `$WEAP,0` started to go out
        const newHead = this.headStartSeen || this.headWriteDone
          || !!(w0 && w0.sent && alcdProof(t) && +t[1] === w0.mag && +t[4] === w0.res);
        if (this.awaitingEcho && newHead && alcdProof(t)) this.echoProof = true;   // F549: slot 0 loaded; a shot on it proves it too
        // A36: …and keep the SLOT-0 one, whether or not it was first. Token 3 is the weapon slot;
        // the head writes slot 0, 1 and 4, so the primary's frame is the only one whose mag/reserve
        // MC can compare against `$WEAP,0`.
        //
        // ⚠ `$ALCD` is an AMMO-EVENT stream (protocol §"$ALCD": "one frame per round fired and per
        // round reloaded ... only streams on ammo events"), NOT a guaranteed answer to a `$WEAP`
        // write -- LaserTagMods' `$WEAP` echo has never been seen from our v4.32 units (protocol
        // §"Echoes reported by LaserTagMods"). So this frame may well be the head's arming report
        // and may equally be the player pulling the trigger inside the 1500 ms window, in which case
        // it carries a magazine one BELOW the compiled one and MC would turn a correct push red
        // (F-3). `butSinceHead` is the cut: a `$BUT` is the gun saying a control was touched, and
        // after one the ammo stream belongs to the player, not to the head. No echo then, which MC
        // reads as NOT ECHOED -- no claim, rather than a wrong one. F549 (field 2026-10-17): every healthy gun did send
        // the slot-0 `$ALCD` after a head; a gun that sent none acks `no_config` (`_checkEcho`). A slot-0 round after a `$BUT` is
        // no echo, but it still proves slot 0 loaded (`echoProof` above).
        if (this.awaitingEcho && newHead && !this.ammoEcho && !this.butSinceHead
            && (t[3] === undefined || t[3] === '' || +t[3] === 0)) this.ammoEcho = f;
        // S42: token 2 is the live per-shot accuracy `$ALCD` reports (docs/weapon-design.md §4.4,
        // bench 2026-09-17) — the ONLY answer the accuracy writer's verify step ever gets.
        // F229 (bench 2026-09-17): token 5 is HEAT. Firing stops at 99, the gun does not cool on its
        // own, and only the reload lever vents it (about 35 a pull). `am.onAmmo` below records it per slot,
        // and ammo.js `heatBlocksFire()` is the one reading of it (the accuracy writer's guard included).
        this._smokeObserve(t[2] !== undefined && t[2] !== '' ? +t[2] : NaN, t[3] !== undefined && t[3] !== '' ? +t[3] : 0);   // S53: before the recoil reader, which ignores why accuracy moved
        this._recoilObserve(t[2] !== undefined && t[2] !== '' ? +t[2] : NaN, t[3] !== undefined && t[3] !== '' ? +t[3] : 0);
        {
          const slot = t[3] !== undefined && t[3] !== '' ? +t[3] : 0, prevMag = this.am.prevAmmo[slot];
          const mag = +t[1] || 0, res = t[4] !== undefined ? +t[4] : null, heat = t[5] !== undefined && t[5] !== '' ? +t[5] : null;
          this.am.onAmmo(mag, res, slot, heat);
          this._chargeLock(slot, prevMag, mag, res, heat);   // F226: after the account has the frame
          this._ventFlush();   // Tony 2026-11-14: a reading that shows the lock vented releases a held re-equip
        }
        break;
      }
      case 'HIR': {
        if (t[2] !== '15') this._audioHit(t[2], t[7], this.now());   // docs/announcer.md: the gun's own hit sound joins its FIFO
        if (t[2] === '15') {
          // S57 (docs/ir-callouts.md): magnitudes 21-36 are the IR callout bus, not a beacon — checked BEFORE
          // any of the beacon handling below, so a callout word never reaches `_onHillBeacon` and never writes
          // `this.beacon`. Everything else on protocol 15 (6/8/50/53 today) falls through unchanged.
          const calloutMag = parseInt(t[5], 10);
          if (calloutMag >= IR_CALLOUT.DOWN_BY && calloutMag <= IR_CALLOUT.LAST) {
            this._onIrCallout(parseInt(t[3], 10), calloutMag, this.now());
            break;
          }
          // A grenade/station BEACON (F70/F72), not a shot: $HIR,<sensor>,15,<ownerId=0>,<ownerTeam>,<magnitude>,0,<sub>.
          // It rides the same $HIR command as a hit, but registers through the silent $SIR fn-28 row
          // (F73) specifically so the player feels nothing — no latch, no hit_taken, no pool change.
          // It repeats every ~5 s for as long as anyone stands on the point, so this is a STANDING
          // snapshot (read from state(), like `stations`), not a one-shot moment/event: re-deriving
          // it on every beacon must not re-trigger anything downstream.
          //
          // F85: the gun has multiple IR sensors (0-3 headset, 4 body) and ONE physical transmission
          // can land on more than one of them, each reported as its own $HIR ~14 ms apart. Dedupe on
          // IDENTITY (protocol 15 is implicit here + owner team + magnitude), never on time alone: a
          // real capture bench-measured two DIFFERENT beacon words (the outgoing owner's word, then the
          // new owner's) arriving in the SAME MILLISECOND on different sensors, and a time-only window
          // would drop one of those — silently swallowing the capture. Sensor is deliberately NOT part
          // of the key: a differing sensor is exactly what a duplicate looks like. The window (150 ms)
          // sits comfortably above the 14 ms observed spread and well clear of the ~5 s beacon period,
          // so a normal repeat of the same word is never mistaken for a duplicate of itself.
          const ownerTeam = parseInt(t[4], 10), magnitude = parseInt(t[5], 10);
          if (!Number.isNaN(ownerTeam)) {
            const now = this.now(), key = `${ownerTeam}:${Number.isNaN(magnitude) ? 'null' : magnitude}`;
            const isDupe = key === this._lastBeaconKey && (now - this._lastBeaconAt) < BEACON_DEDUPE_MS;
            if (!isDupe) {
              this.beacon = { owner_team: ownerTeam, magnitude: Number.isNaN(magnitude) ? null : magnitude, sensor: parseInt(t[1], 10), at: now };
              this._lastBeaconKey = key; this._lastBeaconAt = now;
              // Hill state + its callouts run HERE, on the frame that proves the change and in the same
              // handler — never on a timer poll, and never waiting for a second word (see `_onHillBeacon`).
              // Inside the dedupe so one transmission heard on two sensors cannot announce or tick twice.
              this._onHillBeacon(ownerTeam, magnitude, now);
            }
          }
          break;
        }
        const num = parseInt(t[3], 10), team = parseInt(t[4], 10);
        // $HIR,<sensor>,<irProto>,<shooterId>,<shooterTeam>,<damage>,,<subtype> — with t[0] the command
        // word, sensor is t[1] and irProto is t[2]. `ir_proto` read t[1], so it had been reporting
        // the SENSOR all along; every hit_taken fact ever recorded carries that mix-up.
        // S56: `mag` is token 5 as the shooter's OWN `$WEAP` t5 (or t12/t37 for a two-word weapon's second
        // word), latched raw and unmapped to any pool -- `_resolveHitWeapon` matches it against the roster's
        // `RosterWeapon.hir` to name what hit us. Never confused with the `dmg` `_onHp` computes from the
        // pool delta a moment later: that number is armour/shield-adjusted, this one is the wire magnitude.
        // F438: our OWN word (a bounce off a wall into our own headset, bench 2026-10-02) still latches, so the `$HP` that
        // follows can be recognised and given back, but it is not "under fire", never stuns and never poisons.
        // `_shieldReassert` still runs: the gun's native hit flash wiped the protection light whoever fired.
        if (!Number.isNaN(team)) { this.latch = { shooter_num: Number.isNaN(num) ? 0 : num, shooter_team: team, at: this.now(), ir_proto: parseInt(t[2], 10), ir_subtype: parseInt(t[7], 10), crit: parseInt(t[6], 10), sensor: parseInt(t[1], 10), mag: parseInt(t[5], 10) }; if (!this._nonDamaging(this.latch)) { this._dmgLatch = this.latch; if (!this._ownShot(this.latch)) this._foreignDmgAt = this.now(); } if (!this._ownShot(this.latch)) this.lastHitAt = this.now(); this._shieldReassert(); }
        const own = !Number.isNaN(team) && this._ownShot(this.latch);
        if (t[2] === '8' && !own) {   // F15: an EMP word (proto 8) -- a no-op unless config.stun is on; no $HP follows a status row, so nothing below sees it
          if (this._empWord(8, parseInt(t[7], 10))) {   // the EMP perk's <8,1> throw: never a teammate's, never inside spawn protection
            if (this._empFriendly(num, team)) this.log('EMP word from a teammate: ignored', 'li');
            else if (this._protectOwedMs() > 0) this.log('EMP word inside spawn protection: no jam', 'li');
            else this._stun(this._empStunMs());
          } else this._stun();
        }
        if (t[2] === '7') {               // S55: the Haze's fn-23 cell; repeated hits arrive while accuracy is already 0
          const until = this.now() + SMOKE_MS;
          this._nativeAccuracyHold('smoke', until);
          if (this.smoke) this.smoke.until = until;
        }
        if (!Number.isNaN(team) && !own) this._poisonHit(parseInt(t[2], 10));   // S16: a protocol in `frames.dot` starts or refreshes the stack
        this._smokeHirAt = this.now(); this._smokeCheck();               // S53: half of a smoke landing (the other half is the $ALCD drop to 0)
        break;
      }
      case 'VOLTS': { const b = parseInt(t[3], 10); if (!Number.isNaN(b)) this.battery = b; this.lastVoltsAt = this.now(); break; }
      case 'VERSION': { if (t[1]) this.fw = t[1]; break; }
      // F264: the status array that leads a `$QUERY` reply. Its fields are the pool MAXIMA and the TEAM, none of
      // which this cure reads -- the `$LCD` behind it carries the live pools and the magazine. Reading the team back
      // here is transport-hardening.md §6's arming read-back, which is a separate piece of work and touches MC.
      // F264 (bench 2026-09-19): the status array that trails a `$QUERY` reply. Its own fields are the pool MAXIMA
      // and the TEAM, none of which this cure reads, and reading the team back here is transport-hardening.md §6's
      // arming read-back, which is separate work. What it IS good for is a signature: a DEAD gun sends this body
      // about 2 s late and WITHOUT a trailing `*`, while a live gun's is about 30 ms behind and well formed. So a
      // malformed body is a dead-gun HINT. It is logged and nothing else: a frame with no health number in it is
      // not positive evidence, and the node books deaths only from positive evidence (§3.3). The `$LCD` that
      // arrived first already carried the number and has already decided.
      case 'QUERY': {
        const queryOpen = this.configQuery && (this.configQuery.reply_at === null
          ? this.now() - this.configQuery.queued_at <= HEAD_WRITE_CAP_MS
          : this.now() - this.configQuery.reply_at <= CONFIG_QUERY_MS);
        if (queryOpen && String(f).trim().endsWith('*')) {
          const values = t.slice(1, 6).map(v => /^\d+$/.test(v) ? Number(v) : NaN);
          if (values.length === 5 && values.every(Number.isSafeInteger)) {
            const q = this.configQuery; this.configQuery = null;
            if (this._magQuery?.why === 'config read-back') this._magQuery = null;
            this.report('ack_config', { config_id: q.config_id, ok: true, gun_echo: q.gun_echo,
              gun_config: { player_id: values[0], team: values[1], hp: values[2], armor: values[3], shield: values[4] } });
          }
        }
        // F532: the reboot check's answer. All zeros (hpMax 0) or empty weapon fields (t8 0, t9 empty) = the head is gone.
        if (this._rebootQ) {
          const gone = (+t[3] || 0) === 0 || ((+t[8] || 0) === 0 && !(t[9] || '').trim());
          const q = this._rebootQ; this._rebootQ = null;
          if (q.down) { if (!gone) this._rebootDownProven(q); this.log(`reboot check (down): ${gone ? 'no setup, the respawn writes the head' : 'the gun is still set up'}`, 'li'); }
          else if (gone) { this._rebootHeal(`${q.why}, then a $QUERY with no setup`); if (q.op) this._operatorResult('resync', null, q.op); }
          else { this.log(`reboot check: the gun is still set up (${q.why} was real)`, 'li'); this._rebootDeath(q); if (q.op) this._operatorResult('resync', 'the gun answered dead', q.op); }
          break;
        }
        // ⚠ NOT gated on `this._cure`. The body arrives about 2 s late, which is AFTER QUERY_REPLY_MS has already
        // closed the cure's own window, so gating it on a live cure would make this hint permanently unreachable.
        if (!this._queryAt || this.now() - this._queryAt > QUERY_BODY_MS) break;
        if (!String(f).trim().endsWith('*')) this.log('cure: the $QUERY body came back late and unterminated — the dead-gun signature (bench 2026-09-19). Not parsed, and not evidence on its own', 'le');
        break;
      }
      case 'BUT': {
        this.butSinceHead = true;      // A37/F-3: the ammo stream from here on is the player's, not the head's
        if (this.resync) this._resyncButton(+t[1], +t[2]);
        this._onButton(+t[1], +t[2]);
        break;
      }
      default: break;
    }
    this._changed();
  }

  // ---------- utility items: station presence (docs/spec/utility.md) ----------
  /** The app's latest presence snapshot (beacon.js Presence entries, strongest first). Re-renders only when the
   *  respawn station the HUD shows actually changed (id / present / rounded RSSI), not on every advert. */
  setStations(list) {
    this.stations = Array.isArray(list) ? list : [];
    this.pu.onStations(this.now());                // A56: a powerup station's advert says whether its item is there
    this._onControlAdvert(this.now());          // K1: a kind-5 advert is the hill's other source (utility.md §5)
    const v = stationView(this._respawnStation()); const sig = v ? `${v.id}:${v.present}:${v.rssi}:${v.team}` : '';
    if (sig !== this._stationSig) { this._stationSig = sig; this._changed(); }
  }
  /** `config.stations`, when the bundle carries it, is the allow-list of station ids valid in this game --
   *  a stray phone from another game can neither revive anyone nor claim to be a control point. */
  _stationAllowed(e) {
    const list = this.config && Array.isArray(this.config.stations) && this.config.stations.length ? this.config.stations : null;
    // F658 review r2: the id AND the kind. A static hill from an earlier set-up follows the live game and speaks its byte,
    // so an id-only check let it in whenever its id matched this game's respawn or powerup station. A bare id (an older
    // MC) or a row with no kind still admits by id alone.
    return !list || list.some(x => (x && typeof x === 'object') ? x.id === e.id && (!x.kind || x.kind === e.kind) : x === e.id);
  }
  /** My team's respawn station: a present one first, else the strongest (the HUD shows how close you are).
   *  A station admits me when it is neutral or on my gun's $TID team, and only when my config enables it. */
  _respawnStation() {
    const tid = this.team ? this.team.tid : null;
    // F658 (A86): only a station this match's config.stations lists as a respawn station (beacon.js respawnStation)
    return respawnStation(this.stations, this.config, tid);
  }
  /** Every control point heard right now (F556: the possession clock counts each one, not only the one the HUD reads). */
  _controlStations() {
    return this.stations.filter(e => e && e.kind === 'control' && this._stationAllowed(e)
      && !(Number.isFinite(e.ageMs) && e.ageMs > CONTROL_STALE_MS));
  }
  /** The control point this player reads: one we are standing on first, else the strongest in range.
   *  Unlike a respawn station a control point is NOT team-filtered -- an enemy-held point is exactly the
   *  one you need to hear about. A stale advert is ignored (see CONTROL_STALE_MS). */
  _controlStation() {
    // ⚠ `ageMs`, never `this.now() - e.seenAt`. `Presence` stamps `seenAt` (and now `ageMs`) with the RAW
    // `Date.now()`; a node's `now()` is that plus the MC clock offset, so subtracting one from the other
    // made every advert look stale — or none of them ever — depending on which way MC's clock leaned, with
    // no log line to explain it. The age is computed on one clock where the stamp was made.
    const live = this._controlStations();
    // Latch the point we are already reading (item 2): `stations` arrives in RSSI order, so picking by
    // signal alone flips between two points as a player walks between them, and each flip looked like a
    // change of hands. Stay on the latched point while it is live; move only when it is gone, or when we
    // are actually STANDING on a different one.
    // F525 (Tony 2026-10-12): a SILENT latched point keeps `present` through Presence's exit grace, so it beat a
    // fresh point the player stands on for up to 4 s. The latch now holds a present point only while it is heard,
    // or while no other present point is heard. Time only, never signal strength, so no phone's radio gains an edge
    // (the binary circle). "Heard" is an advert inside the sight window, the span Presence already uses to judge a
    // credible sighting: it bridges ordinary advert gaps (a 250 ms period, a phone's scan pauses), well inside the 4 s
    // exit grace. stage.py `_control_station` mirrors this.
    const latched = this._controlSite != null ? live.find(e => e.id === this._controlSite) : null;
    const heard = e => !(Number.isFinite(e.ageMs) && e.ageMs > PRESENCE_SIGHT_WINDOW_MS);
    const present = live.find(e => e.present);
    const fresh = live.find(e => e.present && heard(e) && e !== latched);
    if (latched && latched.present && (heard(latched) || !fresh)) return latched;
    if (latched && !latched.present && !present) return latched;
    return (latched && latched.present ? fresh : present) || live[0] || null;
  }

  // ---------- A56 (S58): powerups (docs/spec/powerups.md) ----------
  // The item is armed at start (MC compiles a pickup weapon into a spare slot, empty and out of the ALT cycle) and
  // UNLOCKED with small mid-life writes -- never a config re-push, which would clear `spawned` (utility.md §5g.6).
  // The player's side of it all (the claim, the grant, the held heavy, the overshield, the cards) is `this.pu`, a
  // PlayerPowerups (powerup-player.js); the engine calls its entry points and reads its accessors, nothing else.
  /** F208: a trigger press the gun should answer with a shot. Only counted where a shot must follow: live, alive,
   *  loaded, and not swapping, reloading, stunned, resyncing, reconciling or overheat-locked. A press while
   *  one is due keeps the first. */
  _awaitShot() {
    if (this._standDown(['phase', 'spawned', 'ble', 'alive', 'reconciling', 'resync', 'tutorial', 'switching', 'reloading', 'stunned', 'heat', 'weaponHold'])) return;
    // The slot's live count once the gun has reported it this life, else the spawn magazine. An empty mag
    // dry-fires. F259: the ACCOUNT, not the last `$ALCD` -- a press whose round is still in flight has
    // already spent that round, and reading the gun's slower number would book a press an empty gun cannot
    // answer.
    const seen = this.am.acctLive(this.activeSlot);
    const mag = seen != null ? seen : this.am.ammoBySlot()[this.activeSlot];
    if (!(mag > 0)) {
      this.am.dryPull();
      return;
    }
    this.am.endDrySpell();   // the RELOAD nag: a loaded pull ends the dry spell even if the gun never answers it
    this.am.acctPress();   // F259: the earliest evidence a round is leaving -- the gun has not fired yet
    if (this._shotDueAt == null) { this._shotDueAt = this.now(); }
  }
  /** F208: called from tick(). A press with no pool report TRIGGER_NO_FIRE_MS later counts as unanswered. */
  _noFireTick(now) {
    if (this._shotDueAt == null || now - this._shotDueAt < TRIGGER_NO_FIRE_MS) return;
    this._shotDueAt = null;
    if (this._standDown(['alive', 'switching', 'reloading', 'stunned', 'heat'], now)) return;   // the reason changed while it was due -- overheat is a real cause too (592e444eff: heat 99->108, 10 pulls, no $ALCD)
    this._noFirePulls++;
    if (this._noFirePulls === NO_FIRE_PULLS) this.log(`gun not firing: ${NO_FIRE_PULLS} trigger pulls with no shot, the pool is stale`, 'le');
  }
  /** F264: ASK the gun where it stands. ONE `$LIFE,0,0,0,*`, 13 bytes, answered immediately with `$HP` whether
   *  the gun is alive or dead (bench 2026-09-19). This is every probe site except the cure's second step.
   *
   *  ⚠ READING IS NOT INFERRING. Every other write in this file stands down inside `reconciling` and `resync`
   *  because the node must not GUESS there (§3.10). A probe is the opposite of a guess: it is how the node stops
   *  guessing. So the probe sites deliberately run inside those windows, and only the ACTING stands down. If you
   *  are about to "fix" a probe that fires during a reconcile, read this first. */
  _askGun(why, options = undefined) {   // NOT `_probe`: that name is taken by the first-connect BLE ritual above (line ~1023), and a second `_probe` on this class silently overrode it
    this._expireMagazineQuery(this.now());
    // A magazine query owns the $LCD reply. The $LIFE probe owns $HP, so it can still read back a spawn on time.
    if (!(options && options.deferClock)) { this._queryAt = this.now(); this._probeSeen = {}; }
    this._lifeAskAt = this.now();   // F542 review: a `$QUERY` that starts after this must leave the `$HP` token open
    this._probeSeq = (this._probeSeq || 0) + 1;
    return this._write([PROBE_LIFE], why, options);
  }
  /** Ask for the MAGAZINE, which only a `$QUERY` reply's `$LCD` carries. Sent from the
   *  cure's alive branch or F416's positive-health spawn check. Bench 2026-09-19:
   *  a DEAD gun holds its print loop about 2 s on a `$QUERY`. Callers must prove the gun alive and
   *  cancel delayed reads when the life, link or match ends. */
  _askMagazine(why) {
    this._expireMagazineQuery(this.now());
    if (this._magQuery) return false;
    const q = this._magQuery = { at: null, queuedAt: this.now(), why };
    // Review 2026-10-04: `$QUERY` answers with `$LCD`, never `$HP`, so it opens only the `$LCD` token. An `$HP` inside
    // its window is the gun talking on its own (a hit), never our answer.
    const started = () => {
      if (this._magQuery !== q || q.at != null) return;
      // F542 review: a `$LIFE` probe asked inside the reply window still waits for its own `$HP`; keep that token open.
      const lifeOpen = this._lifeAskAt != null && this.now() - this._lifeAskAt < QUERY_REPLY_MS && !(this._probeSeen && this._probeSeen.HP);
      q.at = this.now(); this._queryAt = q.at; this._probeSeen = lifeOpen ? {} : { HP: true };   // the query always opens `$LCD`
    };
    const sent = this._write([QUERY_FRAME], why, { onStart: started, shouldSend: () => this._magQuery === q && this.alive && this.phase === 'live' });
    const settled = result => {
      if (this._magQuery !== q || q.at != null || (result !== false && result != null)) return;
      this._magQuery = null;
      if (q.onTimeout) q.onTimeout();
    };
    if (sent && typeof sent.then === 'function') sent.then(settled, () => settled(false));   // a rejected write is a failed one: release the owner now
    else { if (sent !== false) started(); else settled(sent); }
    return sent;
  }
  _expireMagazineQuery(now) {
    const q = this._magQuery;
    if (!q || now - (q.at == null ? q.queuedAt : q.at) <= (q.at == null ? HEAD_WRITE_CAP_MS : QUERY_REPLY_MS)) return;
    this._magQuery = null;
    if (q.onTimeout) q.onTimeout();
  }
  /** Read a live gun's trigger slot through the existing solicited `$LCD` token. */
  _askSlot(why, onReply, onTimeout) {
    if (this.ended || this.phase !== 'live' || !this.alive || this.hp <= 0 || !this.bleUp || !this.spawned
      || this._lifeBurstQueued() || this._triggerPending
      || this.rc.active || this.resync || this.stunned || this._spawnCheck || this._cure
      || this._operatorResyncPending || this._rebootQ || this.gunLocked || this._magQuery) return false;
    const sent = this._askMagazine(why);
    if (sent === false) return false;
    this._magQuery.onReply = onReply; this._magQuery.onTimeout = onTimeout;
    return true;
  }
  /** F264: is this pool frame the answer to a probe we sent? True at most ONCE per probe PER FRAME KIND, inside
   *  QUERY_REPLY_MS, and then consumed. `$LIFE` answers with one `$HP`; `$QUERY` answers with a status array and
   *  one `$LCD`. A second frame of the same kind in the same window is the gun talking on its own and resets the
   *  no-fire count as it always did.
   *
   *  ⚠ `$ALCD` is NEVER solicited: no probe answers with one, and if it could, a shot landing inside a poll's
   *  1.5 s window would read as OUR reply, its pull would never clear, and three such coincidences would
   *  manufacture the very fault the poll exists to resolve. NOT pure: it consumes the token. */
  _solicited(kind) {
    if (kind !== 'HP' && kind !== 'LCD') return false;
    if (this._probeSeen[kind] || !this._queryAt || this.now() - this._queryAt > QUERY_REPLY_MS) return false;
    this._probeSeen[kind] = true;
    return true;
  }
  _spawnLcdEcho(t) {
    if (!this._magQuery || !/slot confirmation/.test(this._magQuery.why)) return false;
    const lb = this._lifeBurst && this._lifeBurst.life === this._lifeSeq ? this._lifeBurst : null;
    const br = this._burstReached && this._burstReached.life === this._lifeSeq ? this._burstReached : null;
    const from = lb ? lb.reachedAt : br ? br.at : this._spawnAt;
    if (this._magQuery.at != null && from != null && this._magQuery.at >= from) return false;
    return this.phase === 'live' && this.alive && from != null && this.now() >= from
      && this._spawnEchoLife !== this._lifeSeq && this.now() - from <= SPAWN_ECHO_MS
      && (+t[1] || 0) > 0 && (+t[4] || 0) === 0 && !this.stunned && !this.rc.active;
  }
  /** F264 x review 2026-10-04: is a zero that took a probe's token (`solicited`) learned out of band, a desync death?
   *  Not when a damaging word that no earlier `$HP` paired landed inside 1000 ms: `_solicited` pairs by TIME, not
   *  content, so a live lethal hit inside a probe's reply window takes the token, and its fresh `$HIR` says the zero
   *  came from a live hit sequence. Polish r1: a hit already paired with its own `$HP` says nothing about a later zero,
   *  so that zero stays a desync. `paired` is the damaging word the previous `$HP` saw. PURE. */
  _probeZero(solicited, paired = this._hpPaired) {
    return !!solicited && !this._unpairedWord(paired);
  }
  /** Polish r1: the damaging word (`_dmgLatch`) inside 1000 ms that no `$HP` has paired yet (`paired` is the one the last
   *  `$HP` saw), else null. A grant or no-pool word is never `_dmgLatch`. Identity, not time (polish r3's rule for F438):
   *  frames in the same millisecond must not pair by accident. PURE. */
  _unpairedWord(paired) {
    const dl = this._dmgLatch;
    return dl && dl !== paired && this.now() - dl.at <= 1000 ? dl : null;
  }
  /** F264: does a `$QUERY` reply's `$LCD` fit the token map we have? The map is confirmed by SHAPE only, on an
   *  unconfigured gun (transport-hardening.md §6, levers claim 19), so a reply that does not fit is treated as NO
   *  REPLY rather than trusted. `$LCD,<hp>,<armor>,<t3>,<t4>,<mag>,<reserve>` -- six tokens, health and armour
   *  present and non-negative. Token 3 is the live shield (F518) and token 4 is unmeasured; neither is read. PURE. */
  _probeShapeOk(t) {
    if (t.length < 7) return false;                       // cmd + 6 tokens
    const hp = +t[1], armor = +t[2];
    return Number.isFinite(hp) && hp >= 0 && Number.isFinite(armor) && armor >= 0;
  }
  /** F264: what a cure probe came back with. The frame handler above has ALREADY landed the gun's real pools and
   *  magazine, and has booked the death when the gun said 0 -- there is ONE death path and this is not a second
   *  one. This only records the verdict, says it in the log with the values, and re-asserts the arming when the
   *  gun says it is alive.
   *
   *  ⚠ The re-assert sends the GUN'S OWN just-reported counts, not the node's. That is the whole point: the node's
   *  belief is the thing under suspicion, and a `$AMMO` built from it would hand a free magazine to a player whose
   *  reload timed out. It is deliberately NOT `_operatorResync` (which re-sends the node's counts and an 11-row
   *  `$SIR` take): two frames, both from the gun's own words, nothing that heals. */
  _cureAnswer(kind, t) {
    const c = this._cure;
    if (!c) return;
    if (kind === 'LCD' && !this._probeShapeOk(t)) {
      this.log(`cure: a $QUERY reply the token map does not fit (${t.join(',')}) — treating it as no reply (levers claim 19)`, 'le');
      return;                                             // c stays in flight: the window may still bring a good one
    }
    // The question this probe asked IS the no-fire claim, so the claim is spent. Leave the count standing and
    // `poolStale()` says `no_fire` for the rest of the life whatever the gun does next, and MC holds GUN NOT
    // FIRING up over a gun that has just told us exactly where it stands. A new stall builds from fresh pulls.
    this._shotDueAt = null; this._noFirePulls = 0;
    const mag = kind === 'LCD' && t[5] !== undefined && t[5] !== '' ? (+t[5] || 0) : null;
    const reserve = kind === 'LCD' && t[6] !== undefined && t[6] !== '' ? (+t[6] || 0) : null;
    if (this.hp === 0) {
      this._cure = null;
      this.cure = { verdict: 'dead', at: this.now() };
      this.log(`cure: the gun says it is DEAD (${kind === 'HP' ? '$LIFE,0,0,0 answered $HP,0' : '$QUERY answered $LCD health 0'}) and the node had missed it — the death is booked, the respawn revives it (F264)`, 'lk');
      this._changed();
      return;
    }
    // STEP 2, and only now. `$LIFE` has proved the gun ALIVE, so the 2 s print-loop hold a `$QUERY` costs a DEAD
    // gun cannot apply (bench 2026-09-19: a live gun's body is about 30 ms behind). The magazine is the one thing
    // `$HP` cannot carry and the one thing that tells an empty gun from a stuck one, so ask for it now, once.
    if (kind === 'HP' && c.step === 'life') {
      c.step = 'mag'; c.asks = 1; c.askedAt = this.now();
      this.log(`cure: the gun is ALIVE at hp ${this.hp} — asking for the magazine, the one thing $HP cannot carry`, 'lk');
      this._askMagazine('cure: the gun is alive, read the magazine');
      return;
    }
    this._cure = null;
    this.cure = { verdict: 'alive', at: this.now() };
    // THE FALSE POSITIVE THIS EXISTS FOR (Tony, 2026-09-18). `_awaitShot` only owes a shot when the node's OWN
    // account says the magazine has rounds, so an ordinary empty gun never reaches `no_fire` at all. It gets here
    // when that BELIEF is wrong: the account says loaded, the gun is empty and perfectly healthy, and the player
    // pulls three times. Reviving there would hand a live player a free respawn and wipe a gun that was never
    // broken. So: re-assert, never revive.
    this.log(`cure: the gun is ALIVE at hp ${this.hp}, magazine ${mag == null ? 'not reported' : mag}${reserve == null ? '' : `/${reserve}`} (the node believed ${this.am.acctLive(this.activeSlot)}) — re-asserting the gun's own counts, never a revive (F264)`, 'lk');
    this._cureReassert(mag, reserve, kind === 'LCD' && t[4] !== undefined && t[4] !== '' ? +t[4] : this.activeSlot);   // bug 3a: the slot the `$LCD` named
    this._changed();
  }
  /** F264: put the gun's own just-reported counts back on it, and the trigger mapping with them. Two frames, and
   *  every number in them came off the gun in the frame being answered, so this can never be a refill. No
   *  `$SPAWN`, no `$PSET`, no `$SIR` (F264 proved a `$SIR` resync does not restart a gun in this state, and
   *  nothing reads the table back anyway -- transport-hardening.md §6). */
  _cureReassert(mag, reserve, slot = this.activeSlot) {
    const frames = [];
    // Bug 3a: the counts go back on the slot the `$LCD` reported them for (its token 4), never on `activeSlot`, and
    // the gun's echo of the row is bookkeeping (`acctWrote`).
    if (mag != null && reserve != null && Number.isFinite(slot)) { this.am.acctWrote(slot, mag, reserve); frames.push(`$AMMO,${slot},${mag},${reserve},1,*`); }
    const bmap = ((this.frames && this.frames.revive) || []).find(f => typeof f === 'string' && f.startsWith('$BMAP,0,0')) || '$BMAP,0,0,,,,,*';
    frames.push(bmap);
    this._write(frames, 'cure: re-assert the arming from the gun\'s own reply');
    this._holdAccuracyWrites('cure re-assert');   // the re-assert's `$AMMO` owns the counts until the gun answers it
  }
  /** F264: THE CURE. `poolStale()` has already concluded `no_fire`; ask the gun where it stands rather than guess.
   *
   *  ⚠ THE NODE NEVER REVIVES ON NO EVIDENCE. If both probes go unanswered it does NOTHING, records `no_answer`
   *  so the operator's board says so, and logs the values. The old draft of this sent the revive head blind;
   *  Tony's call (2026-09-18) is that a free life for a gun that was merely empty is worse than a wait.
   *
   *  Never acts during a stand-down. `_noFireTick` stands down on alive/switching/reloading/stunned/heat; this
   *  adds `reconciling` and `resync` (§3.10) and the link, the phase, the spawn and the bundle. OVERHEAT is a real
   *  cause of unanswered pulls and must never reach a write.
   *
   *  Bounded: once per life (`_cureLife`) and a CURE_COOLDOWN_MS floor between cures across lives. Write cost: 2
   *  frames per probe, at most CURE_ASKS probes, then at most 2 more for the re-assert. */
  _cureTick(now) {
    if (this._operatorResyncPending || this.gunLocked) return;
    const c = this._cure;
    if (c) {
      if (now - c.askedAt < QUERY_REPLY_MS) return;                      // the probe is still in its window
      if (c.step === 'life' && this._magQuery) return;
      const blocked = this._standDown(GATE.cure, now);
      if (blocked) { this._cure = null; this.log(`cure abandoned — ${blocked}`, 'li'); return; }
      if (c.step === 'mag') {
        // The gun has ALREADY proved it is alive; only the magazine went unanswered. That is evidence, not
        // silence, so it never becomes `no_answer`: re-assert what we can and say the magazine is unknown.
        this._cure = null;
        this.cure = { verdict: 'alive', at: now };
        this.log(`cure: the gun answered $LIFE alive at hp ${this.hp} but never answered $QUERY — re-asserting the trigger map only, magazine unknown (F264)`, 'le');
        this._cureReassert(null, null);
        this._changed();
        return;
      }
      if (c.asks < CURE_ASKS) { if (this._magQuery) return; c.asks++; c.askedAt = now; this._askGun(`cure: probe ${c.asks} of ${CURE_ASKS}`); return; }
      this._cure = null;
      this.cure = { verdict: 'no_answer', at: now };
      this.log(`*** cure: ${CURE_ASKS} $LIFE,0,0,0 probes went unanswered on a gun the node believes is alive `
        + `at hp ${this.hp} with ${this.am.acctLive(this.activeSlot)} in the magazine. The node cannot tell a dead gun `
        + `from a stuck one, so it is doing NOTHING and asking for a human: FORCE RESPAWN, or RELINK (F264) ***`, 'le');
      this._changed();
      return;
    }
    if (this._gunProbe || this._magQuery) return;   // an existing read owns the shared reply token
    const stale = this.poolStale(now);
    if (!stale || stale.why !== 'no_fire') return;
    if (this._standDown(GATE.cure, now)) return;
    if (this._cureLife === (this._lifeSeq || 0)) return;                 // one cure per life
    if (this._cureAt && now - this._cureAt < CURE_COOLDOWN_MS) return;   // ...and a floor between them, across lives
    this._cureLife = this._lifeSeq || 0; this._cureAt = now;
    this._cure = { askedAt: now, asks: 1, step: 'life' };
    this.cure = { verdict: 'asking', at: now };
    this._askGun(`cure: ${NO_FIRE_PULLS} trigger pulls with no answer — asking the gun where it stands`);
    this._changed();
  }
  /** F264: the divergence poll, so the node catches a diverged gun without a player pulling a dead trigger three
   *  times. LIVE MATCH ONLY, link up, spawned, alive, and never inside a reconcile, a resync or a try-out -- those
   *  three have their own one-off probes, which is a better use of the frames than a heartbeat on top of them.
   *  A cure already in flight IS the poll for now. `$LIFE` alone: 3 frames a minute, 39 bytes. */
  _pollTick(now) {
    if (this._cure || this._operatorResyncPending || this._gunProbe || this.gunLocked) return;
    if (this._standDown(GATE.bundleWrite, now)) return;
    if (this._pollAt && now - this._pollAt < QUERY_POLL_MS) return;
    this._pollAt = now;   // an in-flight $QUERY also reads these pools, so it serves this poll
    this._askGun('divergence poll');
  }
  /** F264 (Tony, 2026-09-18): READ BACK THE BIGGEST WRITE OF A LIFE. The spawn/revive burst is 17 frames, and the
   *  first proven stall began 4.6 s after one. A probe once the burst has had time to land and echo proves the gun
   *  actually took it, instead of the node assuming so for the rest of the life. Once per life, 1 frame. */
  _spawnProbeTick(now) {
    if (this._cure || this._operatorResyncPending || this._gunProbe || this.gunLocked || !this._spawnAt || this._probedLife === (this._lifeSeq || 0)) return;
    // F493 r2: while this life's burst still waits in the play queue the gun has not spawned, so a read-back would find the
    // last life's 0 pool and book it as a second death. The read-back runs SPAWN_PROBE_MS after the send (`_lifeBurstSent`).
    if (this._lifeBurstQueued()) return;
    // A burst that landed after the read-back was due (the gate above held it) gets the full SPAWN_PROBE_MS from its send.
    // One that landed earlier keeps the recorded clock: the gun takes frames in order, so the read-back still follows it.
    const br = this._burstReached, held = br && br.life === (this._lifeSeq || 0) && br.at - this._spawnAt >= SPAWN_PROBE_MS;
    if (now - (held ? br.at : this._spawnAt) < SPAWN_PROBE_MS) return;
    if (this._standDown(['phase', 'spawned', 'bundle', 'ble', 'alive', 'tutorial'], now)) return;   // reading is allowed inside a reconcile/resync; see `_askGun`
    const sent = this._askGun('spawn read-back: did the gun take the burst?');
    if (sent === null || sent === false) return;
    this._probedLife = this._lifeSeq || 0;
    this._pollAt = now;                          // the read-back IS this cadence's poll: do not send two in a breath
    this._poolCheck = { life: this._lifeSeq || 0 };   // F341: the answer is COMPARED, not just awaited (`_poolVerify`)
  }
  /** F341: the pool ceilings this life armed: the compiled `$PSET`'s hp and armour (`maxHp`/`maxArmor`), and its shield
   *  max, raised while an overshield holds (A56 writes a `$PSET` with a higher t5). PURE. */
  _poolCeilings() {
    const os = this.pu.overshield && Number.isFinite(+this.pu.overshield.max) ? +this.pu.overshield.max : 0;
    return { hp: this.maxHp, armor: this.maxArmor, shield: Math.max(this.maxShield, os) };
  }
  /** F341: is a pool report ABOVE the armed ceilings? Armour and shield count only in a game that arms some: armour
   *  granted in a no-armour game is a state the HUD shows (Visor polish r2 M1), a shield grant in a no-shield game is
   *  one too (an IR or host grant, X7), and a doubled `$PSET` doubles the hp anyway. PURE. */
  _poolsOver(hp, armor, shield, c = this._poolCeilings()) {
    return hp > c.hp || (c.armor > 0 && armor > c.armor) || (c.shield > 0 && shield > c.shield);
  }
  /** HUD QA R2-02: is a RISE above what this life armed? The same test as `_poolsOver` (X7 made them one rule). PURE. */
  _gainOverCeiling(hp, armor, shield, c = this._poolCeilings()) {
    return this._poolsOver(hp, armor, shield, c);
  }
  /** F341: does a pool report fit what this life armed? Called with every `$HP` and `$LCD` in a live life.
   *  - A pool ABOVE its ceiling is always wrong: the gun clamps every grant at its `$PSET`, so only a `$PSET` the gun
   *    misread gets one there. That starts a repair (`_poolRepair`), and only that does.
   *  - The spawn read-back's answer (`_poolCheck`) BELOW the spawn pools with no `$HIR` since the spawn is logged, never
   *    repaired: grenade and station damage carry no `$HIR`, and a hit's `$HP` can beat its `$HIR`, so a write there
   *    could heal real damage (polish review 2026-09-24).
   *  - The answer to a repair's own read-back confirms it, or schedules the next attempt.
   *  Never writes: the tick does, outside the stand-downs. */
  _poolVerify(hp, armor, shield, solicited) {
    if (this.phase !== 'live' || !this.spawned || !this.alive || this.tutorial || !(hp > 0)) return;
    const life = this._lifeSeq || 0, now = this.now();
    const c = this._poolCeilings();
    const over = this._poolsOver(hp, armor, shield, c);
    // review M1: a report back in range (an operator RESYNC GUN, a later good read) clears POOLS WRONG; an over one keeps it
    if (this.poolWrong && this.poolWrong.life === life) {
      if (over) return;   // the verdict stands: the operator's FORCE RESPAWN, not a loop
      this.log(`gun pools back in range (${hp}/${armor}/${shield}): POOLS WRONG cleared (F341)`, 'lk');
      this.poolWrong = null; this._changed();
    }
    if (solicited && this._poolCheck && this._poolCheck.life === life) {
      this._poolCheck = null;
      const hit = !!(this.latch && this._spawnAt && this.latch.at >= this._spawnAt);
      if (!over && !hit && (hp !== c.hp || armor !== c.armor)) {
        this.log(`spawn read-back: the gun reads ${hp}/${armor}/${shield}, not the spawn pools ${c.hp}/${c.armor}, with no $HIR since the spawn `
          + '(a grenade, a station or a lost $HIR can do that; nothing is written) (F341)', 'le');
      }
    }
    const rp = this._poolRepair && this._poolRepair.life === life ? this._poolRepair : null;
    if (rp && rp.readAt && solicited) {
      rp.readAt = 0;
      if (!over) {
        this.log(`pool repair held: the gun reads ${hp}/${armor}/${shield} (attempt ${rp.attempts} of ${POOL_REPAIR_TRIES})`, 'lk');
        this._poolRepair = null; this._changed();
        return;
      }
      rp.dueAt = now;   // it did not hold: the next attempt, or the verdict, on the next tick
    }
    if (!over || rp) return;
    this.log(`*** gun pools ${hp}/${armor}/${shield} are above the armed ceiling ${c.hp}/${c.armor}/${c.shield} -- repairing ($*, the life's $PSET, $LIFE set) (F341) ***`, 'le');
    this._poolRepair = { life, attempts: 0, dueAt: now, readAt: 0, wrote: false };
  }
  /** F341: one repair step per tick. Waits out a reconcile, a resync, a dropped link, and any other probe in flight (the
   *  cure, an operator resync, the F272 liveness probe: they share the one reply window). Drops the repair on a new
   *  life or a death (the next `$SPAWN` burst carries its own `$PSET`).
   *  A write is `$*` (the parser reset), the life's `$PSET` verbatim (`pu.psetWithShieldMax`, with the shield max it holds now;
   *  `_write` puts the `$TID` behind it, F206), then `$LIFE,<hp>,<armor>,<shield>,1,*`: an absolute set clamped at the
   *  new maxima (mode 1), at the gun's LATEST pools clamped to the ceilings, so a hit taken meanwhile is kept. The model
   *  takes those numbers at once, so the `$HP` the set echoes reads as no damage.
   *  ⚠ A mode-1 `$LIFE` revives a dead gun. So a write needs a live answer: a read-back that goes unanswered is the
   *  verdict (`pool_wrong`), never another write (the F264 rule: no action on no evidence). */
  _poolRepairTick(now) {
    const rp = this._poolRepair;
    if (!rp) return;
    if (rp.life !== (this._lifeSeq || 0) || !this.alive || this.phase !== 'live') { this._poolRepair = null; return; }
    const held = this._standDown(['spawned', 'bundle', 'ble', 'alive', 'reconciling', 'resync', 'tutorial'], now)
      || this._cure || this._operatorResyncPending || this._gunProbe;
    if (held) {   // a read-back in flight cannot be answered through a drop or another probe: ask again afterwards, never a verdict
      if (rp.readAt) { rp.readAt = 0; rp.wrote = true; rp.dueAt = now; }
      return;
    }
    if (this._armPending && !rp.wrote && !rp.readAt) return;   // spawn protection is still up: a `$PSET` mid-window is untested (powerups.md)
    const verdict = why => {
      this._poolRepair = null;
      this.poolWrong = { life: rp.life, at: now, hp: this.hp, armor: this.armor, shield: this.shield };
      this.log(`*** gun pools still wrong (${why}): the player may be unkillable. Operator: FORCE RESPAWN (F341) ***`, 'le');
      this._changed();
    };
    if (rp.readAt) {
      if (now - rp.readAt < QUERY_REPLY_MS) return;
      verdict(`the read-back after repair ${rp.attempts} went unanswered`);
      return;
    }
    if (now < rp.dueAt) return;
    if (rp.wrote) {   // the repair has had POOL_REPAIR_READ_MS to land: ask
      if (this._magQuery) return;
      rp.wrote = false; rp.readAt = now;
      this._askGun(`pool repair read-back ${rp.attempts}/${POOL_REPAIR_TRIES}`);
      return;
    }
    const c = this._poolCeilings();
    if (!this._poolsOver(this.hp, this.armor, this.shield, c)) {   // the gun's latest word is in range again
      this.log(`pool repair not needed: the gun now reads ${this.hp}/${this.armor}/${this.shield}`, 'li');
      this._poolRepair = null;
      return;
    }
    if (rp.attempts >= POOL_REPAIR_TRIES) { verdict(`${POOL_REPAIR_TRIES} repairs did not hold, it reads ${this.hp}/${this.armor}/${this.shield}`); return; }
    rp.attempts++;
    // X5: a no-armour game (ceiling 0) keeps the armour the gun reports, as `_poolsOver` does; X6: a spawn fill still in
    // flight counts as a full shield, so a repair that starts before its echo does not take the life's shield away.
    const shieldNow = this._shieldFillPending() ? Math.max(this.shield, this.maxShield) : this.shield;
    const t = { hp: Math.min(this.hp, c.hp), armor: c.armor > 0 ? Math.min(this.armor, c.armor) : this.armor, shield: Math.min(shieldNow, c.shield) };
    const pset = this.pu.psetWithShieldMax(c.shield);
    this._write([PARSER_RESET, ...(pset ? [pset] : []), `$LIFE,${t.hp},${t.armor},${t.shield},1,*`],
      `pool repair ${rp.attempts}/${POOL_REPAIR_TRIES}: ${this.hp}/${this.armor}/${this.shield} above ${c.hp}/${c.armor}/${c.shield} -> ${t.hp}/${t.armor}/${t.shield}`);
    this.hp = t.hp; this.armor = t.armor; this.shield = t.shield;
    this._prevHp = t.hp; this._prevArmor = t.armor; this._prevShield = t.shield;
    rp.wrote = true; rp.dueAt = now + POOL_REPAIR_READ_MS;
    this._changed();
  }
  /** F208: is the pool on the HUD still the gun's word? null when fresh, else `{why, ms}`. `why`: 'silent' (no frame
   *  of any kind for GUN_QUIET_STALE_MS) or 'no_fire' (NO_FIRE_PULLS unanswered pulls in a row) or 'write_lost' (pl4: this life's spawn/revive write
   *  resolved false; RESYNC GUN clears it). `ms`: time since the
   *  gun last reported a pool (`$HP`/`$LCD`/`$ALCD`), null if it never has. Only in a live match with the link up. PURE. */
  poolStale(now = this.now()) {
    if (this.phase !== 'live' || !this.bleUp) return null;
    const ms = this.lastPoolAt ? now - this.lastPoolAt : null;
    if (this.lastGunFrameAt && now - this.lastGunFrameAt >= GUN_QUIET_STALE_MS) return { why: 'silent', ms };
    if (this.alive && this._noFirePulls >= NO_FIRE_PULLS) return { why: 'no_fire', ms };
    if (this.alive && this.poolWrong && this.poolWrong.life === this._lifeSeq) return { why: 'pool_wrong', ms };   // F341: the gun's pools are not the armed ones
    if (this.alive && this._writeLost != null && this._writeLost === this._lifeSeq) return { why: 'write_lost', ms };   // pl4: a spawn/revive write was lost
    return null;
  }
  /** The station a scanner revive may use RIGHT NOW, or null: dead, past the delay, link up, not resyncing, present. */
  _stationRevivable(now) {
    if (this.alive || !this.deadAt || this.respawnType !== 'scanner' || !this.bleUp || this.resync || this.rc.infersNothing || this.phase !== 'live') return null;
    if (this._respawnLeftMs(now) > 0) return null;
    const st = this._respawnStation();
    return st && st.present ? st : null;
  }
  /** Trigger pulled: on a DEAD gun in scanner mode with the trigger gate, this is the revive request. */
  _triggerPulled() {
    if (this.respawnType !== 'scanner' || this.respawnGate !== 'trigger') return;
    const st = this._stationRevivable(this.now());
    if (!st) { if (!this.alive && this.phase === 'live') this.log('trigger while down: not at a respawn station', 'li'); return; }
    this._resyncRevive = false; this._revive(false, st.id);
  }
  /** The headset out-blink frame list from the bundle (A11.6), or [] when the game opted out ('native'). */
  _headsetDeath() { const h = this.frames && this.frames.headset; return (h && h.death) || []; }
  /** Re-assert the out-blink while a player stays DOWN, so a count-limited blink (~160 s) can't die before
   *  they reach a station (scanner respawn can be a long walk). No-op when the game has no death frame, and
   *  never within a few seconds of the death/revive writes (F13: the headset is a relay, back-to-back writes
   *  to it stick). Called from tick(). */
  /** §3.2 (led-language.md, bench 2026-09-07): the firmware runs its OWN bright out-flash on the headset's
   *  small LED for the whole life, for free — UNLESS an `$HLED,,6` blank was sent during it, which disables
   *  the loop. We write NOTHING to the headset at death any more (the old node-driven pulse was ≥2x dimmer
   *  and cost ~80 writes/min). This is belt-and-braces only: `down.rearm` (`$HLOOP,1,2500,*`) restores the
   *  flash at native drive or better for any life where a blank slipped through (an older node, a teardown
   *  race, a mode that still paints effect 6). One write per death, past the hands-off window, never during
   *  resync — same gate as the deleted `_deathFlash`. */
  _downRearm(now) {
    const down = this.frames && this.frames.headset && this.frames.headset.down;
    if (!down || !down.rearm || this.alive || !this.deadAt || this.resync || this._downRearmSent || this._opReviveHeld) return;   // F530: an operator revive held to this floor lands now
    if (now - this.deadAt < (down.rearm_after_ms != null ? down.rearm_after_ms : 2500)) return;
    this._downRearmSent = true;
    this._write([down.rearm], 'down rearm');
  }
  /** The `death: <colour>` opt-in ONLY (a big-LED blink held alongside the native flash) re-asserts through
   *  a long DOWN so a count-limited blink (~160 s) can't die before a scanner-mode walk reaches a station.
   *  Never during resync (the gun is disarmed/unverified there), and a no-op when the game didn't opt in. */
  _reassertDeathBlink(now) {
    if (this.alive || !this.deadAt || this.resync || !this._headsetDeath().length) return;
    if (now - this.deadAt < 5000) return;                          // the _die write is still fresh
    if (now - this._deathBlinkAt < HEADSET_REBLINK_MS) return;     // not due yet
    this._headset(this._headsetDeath(), 'death (re-assert)');
    this._deathBlinkAt = now;
  }

  /** What the DOWN screen should tell a scanner-mode player (utility.md §4.3). */
  respawnHint(now) {
    if (this.alive || !this.deadAt || this.phase !== 'live') return null;
    if (this.timedRespawn) return 'timer';
    if (this.respawnType === 'none') return 'out';
    // Scanner: guide to a station from the instant of death (Tony 2026-09-04: a blank STAND BY for the
    // whole respawn delay leaves a first-timer with no idea what to do). The delay only gates the actual
    // revive (_stationRevivable), never the instructions. 'hold' = at your station, revive arms in a beat.
    const st = this._respawnStation();
    if (!st) return 'find_station';
    if (!st.present) return 'approach';
    if (this._respawnLeftMs(now) > 0) return 'hold';
    return this.respawnGate === 'trigger' ? 'pull_trigger' : 'reviving';
  }

  /** Every `$BUT` edge — PRESS **and** RELEASE (protocol §$BUT: id 0 trigger · 1 alt-fire · 2 reload
   *  handle · 3 select · 4/5 left/right; state 1 press / 0 release).
   *
   *  F123: until 2026-09-11 this read `state === 1` only and threw every release on the floor, so a HELD
   *  button was invisible to the node — and the shotgun's reload is a HELD per-shell chain, which is why
   *  `easy_reload` (a momentary `$BMAP,1,97` remap of ALT) could not reload it and nothing here could see
   *  that it hadn't. The release edge was already on the wire the whole time; the frame ring from the
   *  2026-09-11 game has `$BUT,0,1` → `$ALCD` → `$BUT,0,0` 224 ms later.
   *
   *  `held` is the map of buttons still down (id → the `now()` of the press). A repeat press with no
   *  release between keeps the FIRST edge, so `heldMs` measures the hold and not the last repeat. */
  _onButton(id, state) {
    if (!Number.isFinite(id)) return;
    const now = this.now();
    // Polish r1 (brx4): a press inside BUTTON_BOUNCE_MS of the release is contact bounce, so that release was bounce too. The press
    // is ignored and the release undone: the button is held again from its first press (a held lever keeps its Shotgun chain,
    // `reloadUnreleased`). The next release is then a real one. A clock step back (`now` before the release) is no bounce.
    const up = this._buttonUp[id];
    if (state === 1 && (id === BTN_ALT || id === BTN_RELOAD) && this.held[id] == null && up != null && now >= up.at && now - up.at < BUTTON_BOUNCE_MS) {
      delete this._buttonUp[id];
      if (up.since != null) this.held[id] = up.since;
      if (id === BTN_RELOAD) this.am?.reloadUnreleased();
      this.log(`${id === BTN_ALT ? 'ALT' : 'lever'} bounce ignored: a press ${now - up.at} ms after its release`, 'li');
      return;
    }
    if (state === 0) this._buttonUp[id] = { at: now, since: this.held[id] != null ? this.held[id] : null };
    if (state === 1) {
      if (this.held[id] == null) this.held[id] = now;
      this.lastButton = { id, state: 1, at: now, heldMs: null };
      if (this._meleeButtons().includes(id)) { this._meleePressAt = now; this._meleeNotReadyCue(now); }   // F665: a swing's `$ALCD` must follow a melee press
      // Field 2026-08-30: the HUD only ever learned the live slot from $ALCD, which the gun sends on a
      // SHOT -- so after an ALT swap it kept showing the old weapon "until you press trigger". The
      // button event is the earliest evidence a swap started; $ALCD's slot still gets the last word.
      if (id === BTN_ALT) this.am.altPressed();
      else if (id === BTN_RELOAD) this.am.reloadPulled({ lever: true });
      else if (id === BTN_TRIGGER) {
        // Bug 3 X2 (utility.md line 137: the revive gate is a dead gun plus a trigger pull): a pull on a DEAD gun is never a
        // round. When it revives the player at a station (`_triggerPulled`), the
        // revive's own `$AMMO` rows have just opened the account, so asking `_awaitShot` would book a round the dead gun
        // never fired and hold the account one short.
        const wasAlive = this.alive;
        // F542 review: a pull while this life's burst still waits in the play queue is before its `$SPAWN`, so the gun
        // still wants a pull after it (F436): it does not arm ALT or a pickup equip for the life.
        const queued = !!(this._lifeBurst && this._lifeBurst.life === this._lifeSeq);
        // Tony 2026-11-07 (option a): a trigger pull ends the phone's shell-by-shell chain; the shells already written stay
        { const r = this.am.reloading; if (wasAlive && r && r.soft && r.chain) this.am.endReload('fired'); }
        this._pull = { at: this.now(), slot: this.activeSlot }; if (!queued) this._pulledLife = this._lifeSeq; this._triggerPulled(); this.am.heatLockPress(); if (wasAlive) this._awaitShot();
        this._recoilPull();   // F662 R2: a pull cancels a pending hold-length recovery
      }   // a DEAD gun still reports the pull (bench 2026-09-04): the station-revive gate
      else if (id === BTN_SELECT) this.pu.onSelect();   // A56: a PRESS only; `$PHONE` also sends `$BUT,3,0`, a release, which never acts
      else if (id === BTN_LEFT) this._empThrow();       // the EMP perk; the head maps LEFT to 98, so the gun does nothing itself
      return;                                                // `feedFrame` fires the one `_changed()` for this frame
    }
    if (state !== 0) return;
    const since = this.held[id];
    delete this.held[id];
    const heldMs = since != null ? now - since : null;
    this.lastButton = { id, state: 0, at: now, heldMs };
    // A release is OBSERVATIONAL only. It must not cancel a reload: on a magazine weapon the handle is
    // let go instantly and the reload still completes ~1.4 s later. Whether a reload actually happened is
    // decided by the gun's ammo (ammo.js `onAmmo` / `reloadDeadline`), never by a button edge or a timer.
    if (id === BTN_RELOAD) this.am.reloadReleased(now);
    // S54/F663: the gun streams `$BUT,0,0` on every trigger release in app mode (docs/manual/dev.md), so a released
    // trigger is direct evidence this pull is over. A weapon without `reset_on_release` still recovers from DEGRADED or
    // HEAVY only on the settle clock; one with it recovers here. Bench 2026-09-24 (F308): no release was lost and each
    // came after its burst's last `$ALCD`. The 2026-11-01 frame tails lost 7 of 1068: `_recoilQuietMs` is the fallback.
    if (id === BTN_TRIGGER) {
      // the release of a pull that fired (a round booked since its press): the gun's rebind delay counts from it (`_gunSwapReadyAt`)
      const s = this.am.lastShot;
      if (s && s.life === this._lifeSeq && since != null && s.at >= since) this._gunLiveEnd = { at: now, shotAt: s.at, life: this._lifeSeq };
      this._recoilRelease();   // S54 + F663: see `_recoilRelease`
    }
  }
  /** How long each still-down button has been held, in ms. PURE — read from `state()` on every render. */
  heldMs() {
    const now = this.now(), out = {};
    for (const id of Object.keys(this.held)) out[id] = now - this.held[id];
    return out;
  }

  /** S50: is ALT a reload for THIS player? `loadout.overrides.easy_reload` is the live shape (the
   *  per-player accessibility block, `docs/spec/loadout.md` §2); the `alt_reload` perk effect is the
   *  pre-move shape and stays readable so an older bundle still works. */
  _easyReload() {
    const lo = (this.player && this.player.loadout) || {};
    if (lo.overrides && lo.overrides.easy_reload) return true;
    const pk = lo.perk ? this.perkRow(lo.perk) : null;
    return !!(pk && pk.effects && pk.effects.alt_reload);
  }


  /** Easy Reload on a one-weapon kit: compile.py keeps ALT on fn 97, the gun's own reload, and the lever on 98 (bench
   *  2026-11-14), so the lever is the phone's reload (ammo.js `reloadPulled`). PURE. */
  _altReloads() { return this._easyReload() && this._slotCount() < 2; }

  _slotCount() {
    const ws = this.player && this.player.loadout && this.player.loadout.weapons;
    return ws ? ws.length : 0;
  }
  /** The swap window in ms (ammo.js `switchWindowMs`: the bundle's swap_ms, else the stock 850 and a switch_mult perk). */
  switchWindowMs() { return this.am.switchWindowMs(); }



  /** F147: one ammo report (ammo.js `onAmmo`) while a try-out weapon write waits for the gun's own confirmation. */
  _tryoutAmmo(slot, mag) {
    // F147 (tightened, polish-loop passes 1+2): the gun's own confirmation that a try-out weapon write
    // actually took — a fresh magazine at the new weapon's full clip, on the SLOT that weapon is landing
    // in. Pass 2 bug: `$LCD` reports whichever slot is ACTIVE, so a routine report for the gun's CURRENT
    // (old) weapon — a different slot entirely — used to foreclose confirmation just by arriving first;
    // an other-slot report is now simply ignored, neither confirming nor foreclosing. Within the right
    // slot: only the FIRST report counts, it must be an exact clip match, AND it must differ from the
    // baseline (the old weapon's last-known magazine on that same slot before the write) — a same-slot
    // resend that just repeats what was already there proves nothing new happened. `clip == null` is the
    // ack-time placeholder (`_loadoutAck`) with no weapon confirmed yet: nothing to match against, so no
    // report can pass or fail it until `_tutorial` fills the clip in. A report that fails the check never
    // gets a second chance — it marks the arming unconfirmable-by-ammo, and the TRYOUT_ARM_MAX_MS timeout
    // is what resolves it (honestly, as unconfirmed — see `tick()`).
    if (this.tryoutArming && this.tryoutArming.clip != null && slot === this.tryoutArming.gunSlot) {
      if (!this.tryoutArming.seen && mag === this.tryoutArming.clip && mag !== this.tryoutArming.baseline) { this.tryoutArming = null; this.tryoutUnconfirmed = null; }
      else this.tryoutArming.seen = true;
    }
  }
  /** The engine's side of an ammo report (ammo.js `onAmmo`): F209's first shot ends spawn protection, a round moves the
   *  `_writeMust` act counter (pl4), and the rounds the gun reports count into the match's and the life's `shots`. */
  _roundsLeft(slot, prev, mag) {
    if (this._armPending && this._armPending.shotEnds !== false && (slot === 0 || slot === 1 || this.pu.isHeldSlot(slot)) && prev != null && mag < prev) this._armLife('first shot');   // A56: a heavy's round proves it too   // 2026-09-19: a profile life never ends on a shot
    if (prev != null && mag < prev && slot === this._bmapSent) { this._weapOut = null; this._gunSel = slot; }   // brx5 2026-11-09: the bound slot fired: the gun's weapon and its selection are that slot
    if (prev != null && mag < prev) this._actSeq++;   // pl4: `_writeMust` never repeats counts past a shot
    if (prev != null && mag < prev && this.phase === 'live') { this.shots += (prev - mag); if (this._life && this.alive) this._life.shots += (prev - mag); }   // death screen: this life's rounds too
  }
  /** §3.10: a magazine that moved is resync evidence (ammo.js `onAmmo`). */
  _resyncAmmo(prev, mag) {
    if (this.resync && prev != null && mag < prev) this._resyncEvidence('alcd-dec');
    if (this.resync && prev != null && mag > prev) this._resyncEvidence('alcd-inc');
  }

  /** F438: a word whose shooter id (`$HIR` token 3, the shooter's `$PSET` id) is our own `player_num`. Wire id 0 is
   *  "no identity" (A5.1) and never us, and a node with no player assigned has no self to hit. */
  _ownShot(latch) {
    const me = this.player && this.player.player_num;
    return !!latch && me != null && Number(me) > 0 && Number(latch.shooter_num) === Number(me);
  }

  /** F438 (bench 2026-10-02, Tony: "a player's OWN shot must never hurt or kill them"): a sniper's round bounced off a
   *  wall into his own headset with friendly fire off, and the gun's own gates (its 124 ms self-hit window, FF-off) let
   *  it through: he went down "by" his own sticker name. The firmware half is a bench item; this is the node's half.
   *  Returns true when this `$HP` is handled here and `_onHp` must do nothing else with it:
   *   - the gun's ECHO of a restore or revive we wrote (`_selfEcho`, no newer `$HIR` since): pools only, no cue (and
   *     after a lethal self-hit a repeated all-zero `$HP` is the old zero, not a pool);
   *   - a SELF-HIT (the damaging word paired with this `$HP` by the usual 1000 ms gate is our own): it never happened.
   *     Non-lethal: one `$LIFE` gives back exactly what this `$HP` took. Lethal: the timed respawn's own revive write
   *     at once, ending in a `$LIFE` that drains back to the pre-hit pools, so a self-kill never heals. No fact reaches
   *     MC (no hit_taken, no death, no respawn), no cue, no flash, no ledger entry, no poison. Never when another
   *     player's damaging word landed inside the same 1000 ms: that drop may be theirs (polish r1).
   *  A lethal self-hit the node cannot revive (link down, match over, no revive burst) falls through to the normal
   *  death, which `_death` books as a down by nobody, never by us. */
  _selfHitHp(hp, armor, shield) {
    const now = this.now(), L = this.latch, se = this._selfEcho, rep = { health: hp, armor, shield };
    // Polish r2: the pools the GUN last reported. After a restore the model already holds the pre-hit pools, but the gun
    // holds them only once our `$LIFE` lands; a second self-hit or a poison tick before then is measured from the gun's.
    const gun = this._selfGunPools || { health: this.hp, armor: this.armor, shield: this.shield };
    const fall = () => {   // the normal path measures from the model, so give it the gun's pools first
      if (this._selfGunPools) { this.hp = gun.health; this.armor = gun.armor; this.shield = gun.shield; this._prevHp = this.hp; this._prevArmor = this.armor; this._prevShield = this.shield; this._selfGunPools = null; }
      return false;
    };
    // Polish r2 (LOW): our own poison tick's answer is the tick, even inside a restore's echo window (S16 `dotEcho`).
    if (this._dotEcho && now - this._dotEcho.at <= DOT_ECHO_MS && dotEchoMatches(this._dotEcho, gun, rep)) return fall();
    if (se) {
      // Polish r3: "a new word" is a different latch OBJECT, never a later timestamp: frames handled in the same millisecond
      // (`Date.now()`) made an enemy's `$HP` read as our echo and a second self-hit go unpaid.
      if (now - se.at > SELF_HIT_ECHO_MS || L !== se.latch) this._selfEcho = null;   // expired, or a new word: judge it below
      else if (hp === 0 && armor === 0 && shield === 0) {
        // F438 polish r1/r2: the gun repeats its zero before it has processed the revive. Taking it as the pools left hp 0,
        // and the next tick's B5 re-examination booked a death. With no newer `$HIR`, and no live pool reported since the
        // revive, it can only be the old zero. After a live pool, or after a non-lethal restore, a zero is real (a
        // grenade or poison has no `$HIR` of ours), so the window closes and the normal path judges it.
        if (se.lethal && !se.sawLife) { this.log('self-hit: a stale zero from before the revive, ignored', 'li'); return true; }
        this._selfEcho = null;
      } else {
        this.hp = hp; this.armor = armor; this.shield = shield; this._prevHp = hp; this._prevArmor = armor; this._prevShield = shield;
        this._selfGunPools = null;   // the model is the gun's word again
        if (hp > 0) se.sawLife = true;
        this._spawnCheckSeen(hp, armor, shield);   // F416: a revive's echo still proves the revive landed
        if (hp === se.health && armor === se.armor && shield === se.shield) { this._selfEcho = null; this._shieldFillAt = 0; this.log(`self-hit: the gun is back at ${hp}/${armor}/${shield}`, 'li'); }
        this._changed();
        return true;
      }
    }
    if (!(this.phase === 'live' && this.spawned && this.alive && !this.tutorial) || !L || now - L.at > 1000) return fall();
    const dl = this._dmgLatch, hl = dl && now - dl.at <= C.DEATH_LATCH_MS ? dl : L;   // `_onHp`'s own pairing (F354)
    if (!this._ownShot(hl)) return fall();
    // Polish r2: one word is given back once. A later drop paired with the same word (a grenade's zero after the revive)
    // is not that shot's damage.
    if (hl === this._selfHitUsed) return fall();
    // F438 polish r1: another player's damaging word inside the same pairing window may have done some or all of this
    // damage, and the pool drop cannot say which. A real hit is never swallowed, so this one takes the normal path.
    if (this._foreignDmgAt != null && now - this._foreignDmgAt <= 1000) return fall();
    const took = gun.health + gun.armor + gun.shield - (hp + armor + shield);
    if (took <= 0) return fall();   // nothing taken: not a hit
    const target = { health: this.hp, armor: this.armor, shield: this.shield };   // the pre-hit pools (a restore still in flight included)
    const r = this._resolveHitWeapon(hl);
    const what = r && r.name ? r.name : `proto ${hl.ir_proto}/subtype ${hl.ir_subtype}`;
    this._selfHitUsed = hl;
    if (hp > 0) {
      // Per pool, and only what THIS frame took from what the gun held: a pool that rose in the same frame keeps its rise,
      // and a restore still in flight is never paid twice (polish r2: two quick self-hits healed 30 -> 39).
      const give = [gun.health - hp, gun.armor - armor, gun.shield - shield].map(d => Math.max(0, d));
      // Polish 2026-10-03: a refused write leaves our own damage on the gun. Not re-sent blind (`$LIFE` adds, and a write
      // that reports failure may still have landed), but never silent: the bug report shows it.
      Promise.resolve(this._write([`$LIFE,${give[0]},${give[1]},${give[2]},*`], 'F438 self-hit restore'))
        .then(ok => { if (ok === false) this.log(`self-hit: the restore write failed: +${give.join('/')} not given back`, 'le'); }, () => {});
      this._selfGunPools = rep;
      this._selfEcho = { at: now, latch: L, ...target };
      this.log(`self-hit: own shot (${what}) took ${took}, restored`, 'li');
      this._changed();
      return true;
    }
    const rp = this._respawnProfile(), burst = this.frames && (rp ? rp.revive : this.frames.revive);
    const why = !this.bleUp ? 'link down' : this.ended ? 'match over' : (this.resync || this.rc.infersNothing) ? 'resync' : !(burst && burst.length) ? 'no revive burst' : null;
    if (why) { this.log(`self-hit: own shot was lethal, no revive (${why}): booked as a down by nobody`, 'le'); return fall(); }
    this._selfGunPools = null;
    this._revive(false, null, false, target);
    this._selfEcho = { at: now, lethal: true, latch: L, ...target };
    this.log(`self-hit: own shot was lethal, revived at ${target.health}/${target.armor}/${target.shield}`, 'le');
    this._changed();
    return true;
  }

  /** F438 polish r2: a lethal hit sends `$HP,0` and then `$LCD,0,...` at once (docs/manual/dev.md). The `$HP` revived
   *  us; its `$LCD` twin must not book the death. True = drop this `$LCD` (no pool write): exactly ONE zero, inside the
   *  lethal echo window, with no newer `$HIR` and no live pool reported since, so a later real zero (a grenade or a
   *  poison kill, which carry no `$HIR` of ours) still kills. ⚠ Known gaps, accepted (polish r3): an `$LCD,0` that
   *  arrives BEFORE its `$HP,0` books an ordinary death (named nobody, `_ownShot` in `_death`) before any revive; a lost
   *  `$HIR` + `$HP` + `$LCD` triple, or a lethal grenade whose `$LCD` is lost, leaves the zero to the F264 poll. */
  _selfHitLcd(hp) {
    const se = this._selfEcho, L = this.latch;
    if (!se || !se.lethal || this.now() - se.at > SELF_HIT_ECHO_MS || L !== se.latch) return false;   // polish r3: identity, not time
    if (hp > 0) { se.sawLife = true; return false; }
    if (se.lcdDropped || se.sawLife) return false;
    se.lcdDropped = true;
    this.log('self-hit: the lethal shot\'s own `$LCD,0` twin, ignored', 'li');
    return true;
  }

  /** `_onHp` step, before the self-hit check and the pool bookkeeping: F348, the spawn fill still unanswered
   *  (`_shieldFillAt`). Returns true when this frame answers the fill, and ends the fill. The fill stays pending until a
   *  `$HP` shows the shield, with no time limit. Review 2026-10-04: with a fixed 5 s window, a lost fill echo made the
   *  life's first hit a "+90 SHIELD" gain (measured from the 0 the node still held), so MC never heard the hit and the
   *  shooter lost its damage.
   *  Two answers:
   *   - The fill's own echo, or a grant's: the shield rose and nothing says a hit landed. The pools are taken as reported.
   *   - A hit off the filled shield, after the fill echo was lost: the gun took the fill, then the hit. The node takes the
   *     full shield as the pool held before this frame, so the steps after this one measure the hit from it. This is the
   *     case when the full shield shows damage and either the shield rose with a word inside 1000 ms or health or armour
   *     fell (a hit, or our poison tick), or no pool rose and the word's magnitude fits the full shield better than the
   *     held one (a hit that broke the whole shield).
   *  Polish r1: "a word" is a DAMAGING word (`_dmgLatch`: never a grant or no-pool cell) that no `$HP` has paired yet
   *  (`paired`, the damaging word the last `$HP` saw). An old word already paired with its own `$HP` said nothing about
   *  this frame: a recharge grant's echo or a heal after it read as a phantom hit of 78 or 65.
   *  A frame that shows neither keeps the fill pending: a hit that landed before the gun took the fill, or a fill that
   *  never reached the pool. The recharge then fills the pool, and its first grant's `$HP` ends the fill.
   *  ⚠ Known gap: a hit that drains the filled shield and reaches health, with its `$HIR` lost, is measured from the held
   *  shield (the smaller damage). Nothing in the `$HP` alone can tell it from a hit on a gun that never took the fill. */
  _hpFillCheck(hp, armor, shield, paired) {
    if (!this._shieldFillAt) return false;
    const word = this._unpairedWord(paired);
    const full = Math.max(this.shield, this.maxShield), total = hp + armor + shield;
    const held = Math.max(0, this.hp + this.armor + this.shield - total), off = Math.max(0, this.hp + this.armor + full - total);
    const rose = shield > this.shield;
    const filled = off > 0 && (rose ? !!word || hp < this.hp || armor < this.armor
      : hp <= this.hp && armor <= this.armor && !!word && Number.isFinite(word.mag) && Math.abs(off - word.mag) < Math.abs(held - word.mag));
    if (!filled && !rose) return false;   // still pending
    this._shieldFillAt = 0;
    if (!filled) return true;              // the fill's own answer: `_hpGainMoment` takes it
    this.log(`spawn shield fill: its \`$HP\` was lost, so this frame is measured from the full shield (${full}), not ${this.shield}`, 'lk');
    this.shield = full; this._prevShield = full;
    return true;
  }

  /** `_onHp` step: the pool bookkeeping. Reads the pools held before this frame, works out which pool moved and by how
   *  much, and writes the reported pools. Pure apart from those writes (and the first-frame seed of `_prevHp`). Returns
   *  the frame's context, the one object every later step reads and fills in:
   *    hp, armor, shield, solicited   the frame as reported
   *    fillAnswer                     this frame answered the spawn fill (`_hpFillCheck`)
   *    before, pools0                 the total and the pools held before this frame
   *    prev                           {hp, armor, shield}: the last frame's pools (`_prevHp` etc), captured before `_hpSettle` moves them on
   *    movedPool                      'health', 'armor', 'shield' or null (read by the paint)
   *    dmg                            the pool total lost, never negative
   *    dotEcho, hurtNow               filled in by `_hpDotEcho` and `_hpLowHealth`
   *    dl, hl, hitWeapon              filled in by `_hpDamageWord` and `_hpHitTaken` */
  _hpTakePools(hp, armor, shield, solicited, fillAnswer = false) {
    const before = this.hp + this.armor + this.shield;
    const pools0 = { health: this.hp, armor: this.armor, shield: this.shield };   // S16: what `dmg` measures from, read by the echo match
    if (this._prevHp === undefined) { this._prevHp = this.hp; this._prevArmor = this.armor; this._prevShield = this.shield; }
    // A16 §3.1/§5: which pool actually moved -- health, then armour, then shield (mirrors poolgauge.changed_pool:
    // BRX depletes shield -> armour -> health, so when a hit spills across two pools the INNER one is the
    // news). Computed here, BEFORE `_prevHp` etc are overwritten by `_hpSettle`, and read by `_gunPoolPaint`.
    const prev = { hp: this._prevHp, armor: this._prevArmor, shield: this._prevShield };   // the last frame's pools, read by the steps (never the live fields)
    const movedPool = hp !== prev.hp ? 'health' : armor !== prev.armor ? 'armor' : shield !== prev.shield ? 'shield' : null;
    this.hp = hp; this.armor = armor; this.shield = shield;
    if (hp > 0) { this._gunHpPosAt = this.now(); this._writeBug = null; }   // bench 2026-11-14: the gun did spawn, so a later 0 pool is a death
    const dmg = Math.max(0, before - (hp + armor + shield));
    return { hp, armor, shield, solicited, fillAnswer, before, pools0, prev, movedPool, dmg, dotEcho: false, hurtNow: false, dl: null, hl: null, hitWeapon: null };
  }

  /** `_onHp` step: what the new pools set off at once, in this order: the deferred poison cue, the overshield's end, and
   *  the action count a hit moves. */
  _hpPoolEffects(h) {
    if (h.hp > 0) this._poisonCue();   // polish 2026-10-03: the hit that poisoned us did not kill, so say it now
    this.pu.onShieldFrame(h.shield);   // A56: the overshield ends when the shield is back to where it started
    if (h.dmg > 0) this._actSeq++;   // pl4: nor past a hit
  }

  /** `_onHp` step: S16, the poison tick's own echo. Sets `h.dotEcho`; when it is the echo, the echo is spent and the
   *  tick's damage is booked to the poisoner. Nothing else happens on a frame that is not the echo.
   *
   *  S16: the `$HP` that answers our own poison tick is the TICK, not a hit -- no `hit_taken` fact (MC would score a
   *  hit nobody fired), no pain grunt, no hit flash. It is the tick's echo when it lands inside DOT_ECHO_MS of the
   *  write AND the tick's pool is the only pool that moved, by exactly the tick. A negative floors at 0, so the tick
   *  moves the pool by `min(n, what the pool held before this frame)`. A real hit moves a different amount or a
   *  different pool, so it reads as a hit whichever order its `$HIR` and `$HP` take around the tick. */
  _hpDotEcho(h) {
    h.dotEcho = !!(h.dmg > 0 && this._dotEcho && this.now() - this._dotEcho.at <= DOT_ECHO_MS
      && dotEchoMatches(this._dotEcho, h.pools0, { health: h.hp, armor: h.armor, shield: h.shield }));
    if (!h.dotEcho) return;
    this._dotEcho = null;
    // S56: a poison tick is not a `hit_taken` fact (see `_hpHitTaken`), but it is still damage the ledger
    // owes the poisoner -- `this.poison.by` is still the applier here, ahead of any `_death`/`_poisonClear`.
    if (this.poison && this.poison.by) { this._lifeBookDot(this.poison.by.num, this.poison.by.team, h.dmg); if (this._dotKill) this._dotKill.booked = true; }
  }

  /** `_onHp` step: S29, the shield. Damage restarts the recharge clock; the shield's `>0 -> 0` edge is the break cue.
   *  The cue is skipped (an early return) in a stand-down or when this frame is not that edge. */
  _hpShield(h) {
    // S29: damage RESTARTS the recharge clock and abandons a refill already running -- Callsign does the same
    // (`DetectRecoverShieldCommand._lastHitTime`), and it is the whole mechanic: the shield comes back only
    // when you break contact. Stamped on the pools moving, not on the `$HIR`, so a hit whose `$HIR` was lost
    // or merged (protocol §2) still counts -- the pool falling is the damage, the latch is only who did it.
    if (h.dmg > 0) { this._shieldQuietAt = this.now(); this._shieldRegen = null; this._shieldGaveUp = false; }
    // S29 (Tony, by ear 2026-09-18): the shield BREAKING is its own cue. The edge is `>0 -> 0`, so a spawn
    // (which starts at 0 and never crosses) cannot fire it, and neither can a second `$HP` repeating the 0.
    // ⚠ `reconciling`/`resync`/`ble` are in the stand-down too (polish review 2026-09-18): the node infers
    // nothing in those windows (§3.10), and the gun's first word back after a relink is it catching us up on
    // a break that happened while we were away. Announcing it then names a hit the player took minutes ago.
    if (this._standDown(['phase', 'spawned', 'ble', 'alive', 'reconciling', 'resync', 'tutorial'])
        || !(this.maxShield > 0 && h.prev.shield > 0 && h.shield === 0)) return;
    this._shieldDown = true;
    this._shieldLoopAt = this.now();   // the heartbeat starts one period LATER, so it does not land under the break cue
    this.log(`shield depleted (${this.maxShield} gone) -- health is all that is left`, 'lk');
    this._event('shield_down');
  }

  /** `_onHp` step: the victim-side low-health alert, once per life. Sets `h.hurtNow` on the hit that crosses the
   *  threshold and arms the line (`_hurtLineArm`). Any other damaging frame only restarts a waiting line's quiet time.
   *
   *  Callsign sends $PLAY,VA8B + $HLED,7,4,90,90,10,15 shortly after ARMOUR reaches 0 and HP starts dropping (capture
   *  2026-08-23-two-tagger-combat: 2 deaths, 2 alerts, both at $HP,34,0,0). We sent neither, which is why our headsets
   *  stayed dark.
   *
   *  A17.2 (Tony, bench 2026-09-07: "low_health shouldn't be used there. it should be used when total
   *  hp is under 20"): it now fires on an ACTUAL HEALTH THRESHOLD, not on armour running out. The old
   *  condition (armour 0 AND any HP lost) fired on the FIRST health hit of a life -- at 44/45 HP if
   *  that is where you were -- so an alert named "low health" meant "your armour just failed". A17 made
   *  that impossible to ignore rather than causing it: health hits are now silent from the gun, so this
   *  alert became the ONLY sound on the armour->health transition and read as the hit sound itself.
   *  The `maxArmor > 0` guard is gone with it: a HP threshold is meaningful whether or not the loadout
   *  ever had armour, which is what that guard was working around. */
  _hpLowHealth(h) {
    if (!(this.phase === 'live' && this.spawned && this.alive && !this.tutorial
        // `dmg > 0` mirrors stage.py, which imposes it structurally (its check is nested inside
        // `if dmg > 0`). Without it a ZERO-damage $HP frame -- a heal or regen tick, or a plain resend --
        // could trip the alert while merely LEAVING you under the threshold, and a heal is the opposite
        // of the news this alert exists to carry. A genuinely damaging drop always has dmg > 0, so
        // nothing real is lost. Found by review 2026-09-07: the two mirrors had diverged here.
        && !this.hurtFired && h.dmg > 0 && isLowHealth(h.hp))) {
      if (this._pendingHurtWrite && h.dmg > 0) this._hurtQuietAt = this.now();   // F375: a hit while the line waits restarts the quiet time
      return;
    }
    this.hurtFired = true; h.hurtNow = true;
    const c = this.frames && this.frames.cues;
    const fr = c ? [c.hurt, c.hurt_led].filter(Boolean) : [];
    // logged explicitly: after the last field session we could not tell whether the alert had
    // fired at all, because the frame ring then held only 60 frames and had rolled past it.
    this.log(`low-health alert: hp ${h.hp} < ${LOW_HEALTH_HP} — ${fr.length} frame(s)`, 'lk');
    if (fr.length) this._hurtLineArm(fr);
  }

  /** The low-health line's debounce. Office test 2026-09-19 (Pixel 4/5): a killing hit landing within the same second
   *  as this alert let the voice line reach the gun BEFORE `_death`'s $PLAYX (F149) could stop it -- the write was
   *  already away over BLE by the time the death frame arrived a few tens of ms later. HURT_DEBOUNCE_MS holds the write
   *  here instead of sending it at once; `_death` cancels it outright (never sent) when it lands inside the window, and
   *  falls back to the existing $PLAYX stop once the debounce has already fired.
   *  F375 (field 2026-09-24, Tony: "health critical" played AFTER the death scream): the hold now ends only when BOTH
   *  are true: no damaging `$HP` for HURT_DEBOUNCE_MS (every hit restarts it: a burst still landing means a death may
   *  be coming), and the gun model holds no clip that can still play (the line never queues behind another clip, where
   *  a scream can overtake it). Why: the gun screams on the lethal `$HP,0` before the phone hears it, so a line written
   *  in that gap queues BEHIND the scream, and `_death`'s stop then cuts the scream. */
  _hurtLineArm(fr) {
    this._pendingHurtWrite = true; this._hurtQuietAt = this.now();
    const lg = (this._lightGen = this._lightGen || 0);   // teardown snapshot: match end/panic/BLE drop must not let this land late
    const hg = (this._hurtGen = (this._hurtGen || 0) + 1);   // a timer left over from an earlier life never sends this one
    const crossedAt = this.now();
    const line = { fr, lg, hg, crossedAt, due: crossedAt + HURT_DEBOUNCE_MS };
    this.delay(HURT_DEBOUNCE_MS, () => this._hurtLineTry(line));
  }

  /** One try at the armed low-health line (`_hurtLineArm`): drop it, wait again, or send it. `line` is
   *  {fr, lg, hg, crossedAt, due}; `due` moves on with each wait. */
  _hurtLineTry(line) {
    if (!this._pendingHurtWrite || this._hurtGen !== line.hg) return;   // cancelled by a death that landed first
    if (this._lightGen !== line.lg || !this.alive || this.ended || !isLowHealth(this.hp)) { this._pendingHurtWrite = false; return; }   // match ended/panicked/relinked (review 2026-09-19), or no longer critical
    const now = this.now(); this._audioSync(now);
    const busy = this._gun.playingUntil(now), want = Math.max(this._hurtQuietAt + HURT_DEBOUNCE_MS, busy > now ? busy : 0);
    if (want > line.due && want > now) {   // `want > due`: a clock that does not move cannot loop; `want > now`: a late timer does not wait again
      if (want - line.crossedAt > HURT_MAX_WAIT_MS) { this._pendingHurtWrite = false; this.log(`low-health line dropped: no quiet gun within ${HURT_MAX_WAIT_MS} ms (F375)`, 'lk'); return; }
      const wait = want - Math.max(line.due, now); line.due = want; this.delay(wait, () => this._hurtLineTry(line)); return;
    }
    this._hsGen = (this._hsGen || 0) + 1;
    this._write(line.fr, 'low health', undefined, false, () => { this._pendingHurtWrite = false; this._hurtSent = true; });   // cancels a pending hit-flash rest step (polish 2026-09-04)
  }

  /** `_onHp` step: a registered hit WIPES the headset: the native flash runs, then it goes dark and our team
   *  colour never comes back (bench 2026-09-03, hled_spawned.py). Re-send it so other players keep seeing the team for
   *  the rest of the life. Skipped (early return) unless this frame is a live, non-lethal hit that is not a poison
   *  echo, and on the hit that fired the low-health alert -- that alert IS the headset for the next ~3 s and a repaint
   *  would cut it short. A static frame, one write per hit, never hammered. Empty cue = LEDs off or unknown colour. */
  _hpHeadsetReassert(h) {
    if (!(this.phase === 'live' && this.spawned && this.alive && h.hp > 0 && h.dmg > 0 && !this.tutorial && !h.dotEcho)) return;
    if (h.hurtNow) return;
    const hs = this.frames && this.frames.headset;
    if (!hs) {
      const tl = this.frames && this.frames.cues && this.frames.cues.team_led;   // pre-A11.6 bundle
      if (tl) this._write([tl], 'team led');
      return;
    }
    // A16 §3.3: whatever role is held (carrier/infected/vip/beacon/extracted) survives the hit — the
    // rate gate (§C) applies to this re-assert and to the plain hit flash, never to the alert/team-flip
    // writes that first turned the role on.
    const role = this._activeRole, roleSeq = role && this._roleSeq(role.name, role.tid);
    if (roleSeq) this._headsetFlash(roleSeq, `role ${role.name} after hit`);                            // the role blink survives a hit
    else if (hs.hit && hs.hit.length) this._headsetFlash(hs.hit, 'hit');                                // A11.6: flash, then back to rest
    else if (hs.rest && hs.in_play === 'team') this._write([hs.rest], 'team led');                     // no flash configured: just restore
  }

  /** `_onHp` step: F354, the word this frame's damage belongs to. Sets `h.dl` (the last damaging word) and `h.hl` (the
   *  word the damage is booked to). Reads the engine; writes only the context.
   *
   *  F354: the damage belongs to the last word that CAN do damage (`_dmgLatch`), not to a smoke or EMP word that
   *  landed between that word and this `$HP` -- those move no pool, so this drop is never theirs. With no fresh
   *  damaging word inside DEATH_LATCH_MS (its `$HIR` was lost) the raw latch still names the shooter, as before. The
   *  gate is unchanged: a word of any kind within 1000 ms makes this drop a hit (stage.py `_last_hir_at` gate), so no
   *  `hit_taken`, damage row or assist is lost when a no-pool word lands after a damaging word 1-2 s old. */
  _hpDamageWord(h) {
    const dl = this._dmgLatch;
    h.dl = dl;
    h.hl = dl && this.now() - dl.at <= C.DEATH_LATCH_MS ? dl : this.latch;
  }

  /** `_onHp` step: the hit. Returns early unless this frame is a hit: live and spawned, a word of any kind within
   *  1000 ms, damage, no tutorial and not a poison echo. A hit emits the `hit_taken` fact, books the per-life ledger,
   *  and (when it did not kill) says `hit_taken` and the pain grunt. Sets `h.hitWeapon` for the HUD moment.
   *
   *  `sensor` is $HIR tok1: 0-3 are ALL HEADSET sensors (it has four; 0 = front and 1 = back are bench-mapped, 2 and 3
   *  are not), 4 = gun body. It was parsed and dropped, so MC could not see WHICH sensor caught a hit — answering that
   *  took the phone's raw frame ring (field 2026-09-01). One field, and the question becomes readable live. */
  _hpHitTaken(h) {
    const { hl, dl, dmg, hp, hurtNow } = h;
    if (!(this.phase === 'live' && this.spawned && hl && this.latch && this.now() - this.latch.at <= 1000 && dmg > 0 && !this.tutorial && !h.dotEcho)) return;
    const prior = this._lastHitFact, now = this.now();
    const shot_group = this._hpShotGroup(hl, dmg, prior, now);
    const resolved = this._hpResolveWeapon(hl, hp, h.pools0);
    h.hitWeapon = resolved && resolved.weapon_id != null ? { id: resolved.weapon_id, name: resolved.name, source: resolved.source }
      : resolved && resolved.ambiguous ? { ambiguous: true, names: resolved.candidates.map(id => this.weaponNameOf(id)) }
      : null;
    this.emitFact({ type: 'hit_taken', match_id: this.matchId, shooter_num: hl.shooter_num,
      shooter_team: hl.shooter_team, dmg, ir_proto: hl.ir_proto, ir_subtype: hl.ir_subtype,
      sensor: hl.sensor, shot_group, ...(resolved && !resolved.ambiguous && resolved.weapon_id != null ? { weapon_id: resolved.weapon_id } : {}) });
    this._lastHitFact = { at: now, shooter_num: hl.shooter_num, shooter_team: hl.shooter_team, ir_proto: hl.ir_proto,
      ir_subtype: hl.ir_subtype, crit: hl.crit, dmg, shot_group, ...(hl !== dl && this._nonDamaging(hl) ? { noPool: true } : {}) };   // A65: booked to a no-pool word (its damaging word was lost)
    this.lastHitAt = this.now();
    this._lifeBookHit(hl.shooter_num, hl.shooter_team, dmg, shot_group, resolved, { sensor: hl.sensor, crit: hl.crit });   // S56: the per-life "what hit me" ledger
    // F57 (bench 2026-09-09, "the critical sounds are a bit bugged when it was at 1 red"): the hit that CROSSES the
    // low-health threshold used to fire `low_health` AND the pain grunt in the same millisecond, and the gun plays
    // one clip at a time, so they cut each other off -- exactly once per life, at the moment the warning is the
    // whole point. The warning IS the reaction to that hit, so the grunt is suppressed on it (the A17 "never on
    // the lethal hit" precedent: two cues, one speaker, the rarer one wins). The pain gate is stamped too, so a
    // follow-up hit inside PAIN_GAP_MS cannot cut the warning short either; past the gap the grunt is back.
    if (this.alive && hp > 0) { this._event('hit_taken'); if (hurtNow) this._lastPainAt = this.now(); else this._pain(dmg, hl.ir_proto, h.movedPool); }   // A11: a death is its own event; A15.3: our pain grunt by damage; A17: only when it reached HEALTH; F57: not on the low-health crossing
  }

  /** The hit's shot_group: the previous hit's group when this word is the second word of the same dual-emitter shot
   *  (same shooter, protocol, subtype and crit, inside 150 ms, and the bundle's dual row's body then headset values),
   *  else a new group. A new group consumes `_hitGroupSeq`. */
  _hpShotGroup(hl, dmg, prior, now) {
    // T2 (r1): read off `frames` here, never cached. A cache set when a config arrived went stale on a restart (no config)
    // and on a welcome that replaced the frames while the engine waited for the gun.
    const dual = this.frames && Array.isArray(this.frames.dual_emitters) ? this.frames.dual_emitters : [];
    const candidates = dual.filter(s => Number(s.proto) === hl.ir_proto && Number(s.subtype) === hl.ir_subtype);
    // An equal-value row (body === headset, the Shotgun's 20/20) pairs by the same rule. Review 2026-10-04: an
    // `equalDual` test that tried to refuse a fast (cycle <= 150 ms) equal row never decided anything, because this
    // match already paired every equal pair, and no such row exists or is planned (weapons.json, docs/weapon-design.md).
    // It is gone. A fast equal row would need `cycle_ms > 150` here, or two pulls 100 ms apart would read as one shot.
    const valuesMatch = candidates.some(s => Number(s.body) === prior?.dmg && Number(s.headset) === dmg);
    const paired = prior && now - prior.at <= 150 && prior.shooter_num === hl.shooter_num
      && prior.ir_proto === hl.ir_proto && prior.ir_subtype === hl.ir_subtype
      && prior.crit === hl.crit && valuesMatch;
    return paired ? prior.shot_group : `${this._hitGroupEpoch}:${++this._hitGroupSeq}`;
  }

  /** S56 "what hit me": the weapon a hit's word names, or null. Resolved off THIS word's own `mag` -- a dual-emitter
   *  pair's second word carries a different magnitude from the first (e.g. body vs headset), and the roster's `hir`
   *  list covers both, so resolving per word rather than once per shot_group still converges on the one weapon. NEVER
   *  guessed: an ambiguous resolution never reaches the fact (MC would rather show nothing than the wrong gun), only
   *  the HUD's own "could be either of" line.
   *  Integration pass 2026-09-23: on the killing blow the gun can report the victim's REMAINING pool in token 5
   *  instead of the weapon's own value (the overkill clamp, protocol/brx-protocol.md `$HIR` token 5), and that
   *  number can match some other catalogue weapon ("AMR · PICKUP"). The clamp is recognisable: token 5 equals the
   *  whole pool held before the hit. Only then does the word keep just an exact loadout match; otherwise it takes
   *  the weapon this shooter was already resolved to this life, else it names nothing. */
  _hpResolveWeapon(hl, hp, pools0) {
    const clamped = hp <= 0 && hl.mag === pools0.health + pools0.armor + pools0.shield;
    return clamped ? this._lethalWeapon(hl.shooter_num, this._resolveHitWeapon(hl)) : this._resolveHitWeapon(hl);
  }

  /** `_onHp` step: the HUD moment. The gun's own LED strip cannot hold a steady colour in game (the firmware
   *  animates it, and winning that fight needs ~30Hz repaints which STROBE), so the phone carries the detailed
   *  feedback — it is the one surface we fully control. See experiment-log 2026-09-02.
   *  Returns early outside live play; inside it, the spawn fill's answer ends the fill window first. Then, in order of
   *  precedence: a rarer moment still unrendered keeps the slot, a poison echo sets nothing, a hit that did not kill
   *  sets `hit`, and a rise in any pool (not a refill from zero) goes to `_hpGainMoment`. */
  _hpMoment(h) {
    if (!(this.phase === 'live' && this.spawned && this.alive && !this.tutorial)) return;
    // F348 / polish r2: `_hpFillCheck` ended the fill before any step ran, so a revive's `redeploy` moment (the gate
    // below) cannot keep the spawn-fill accounting alive after the gun has answered.
    const fillAnswer = h.fillAnswer;
    const m = this.moment;
    const busy = m && ['kill', 'redeploy', 'down', 'match_over'].includes(m.kind)
      && (this.now() - m.at) < RARE_GUARD_MS;
    if (busy) return;          // let the rarer moment survive long enough to be rendered
    if (h.dotEcho) return;     // S16: a poison tick is not a hit; the HUD's poison pill carries it
    const { hp, armor, shield, hl } = h;
    if (h.dmg > 0 && hp > 0) {
      // A death sets its own 'down' moment; a hit that kills must not flash "hit" first.
      this.moment = { kind: 'hit', at: this.now(),
        data: { dmg: h.dmg, shooter_team: hl ? hl.shooter_team : 0,
                // the KEY, not the tid: the engine already owns tid->key (TEAM_KEY), and a second
                // copy of that mapping in the HUD is a divergence waiting to happen
                shooter_key: TEAM_KEY[hl ? hl.shooter_team : 0] || 'red',
                // S56 "what hit me": {id, name, source} resolved, {ambiguous: true, names} two-or-more
                // candidates share the magnitude, or null (no claim, or an unknown magnitude) -- set by
                // `_hpHitTaken`, which always runs first (same `dmg > 0` gate) when this fires.
                sensor: hl ? hl.sensor : null, hp, armor, shield, weapon: h.hitWeapon } };
      return;
    }
    // Pools went UP: a heal, an armour pickup, or a shield grant. `before > 0` keeps the
    // spawn/respawn refill out of it — that has its own 'redeploy' moment.
    if (h.before > 0) this._hpGainMoment(h, fillAnswer);
  }

  /** The `gain` moment for a frame whose pools rose. Returns early, with no moment, when nothing rose, for the spawn
   *  fill's echo (it charges the shield instead), for the overshield grant's echo, and for a pool above the armed
   *  ceiling. Otherwise it sets `gain` for the largest rise and says the pool's line. */
  _hpGainMoment(h, fillAnswer) {
    const { hp, armor, shield } = h;
    const gains = [['health', hp - h.prev.hp], ['armor', armor - h.prev.armor],
                   ['shield', shield - h.prev.shield]].filter(g => g[1] > 0);
    if (!gains.length) return;
    // F348: the gun's answer to the spawn fill. The life started full; this is not a pickup or a recharge.
    if (gains[0][0] === 'shield' && fillAnswer) {   // `fillAnswer` ended the window: from here `this.shield` says whether the loop runs
      if (shield >= this.maxShield) this._shieldCharged();
      this.log(`spawn shield fill: ${shield}/${this.maxShield}`, 'li');
      return;
    }
    if (gains.some(g => g[0] !== 'shield') && this.pu.overshield && this.now() - this.pu.overshield.at <= OVERSHIELD_ECHO_MS
        && hp === this.pu.overshield.hp && armor === this.pu.overshield.armor) {
      // HUD QA R2-21: the overshield grant's echo carries the pools the grant wrote. A rise TO exactly those pools is the
      // gun catching up with the node's own numbers, never a pickup: no "+55 HEALTH" float. Any other rise (a real heal
      // inside the echo window) still floats.
      this.log(`pool rise to ${hp}/${armor}/${shield} in the overshield grant's echo: no gain moment`, 'li');
      return;
    }
    if (this._gainOverCeiling(hp, armor, shield)) {
      // F341 x HUD QA R2-02: a pool ABOVE the armed ceiling is a misread `$PSET` (`$HP,4545,7070`), never a pickup.
      // No "+7000 ARMOUR" float and no "armour up" line: `_poolVerify` repairs it, and the HUD marks the vitals.
      this.log(`pool rise to ${hp}/${armor}/${shield} is above the armed ceiling: no gain moment, no voice line (F341)`, 'li');
      return;
    }
    gains.sort((a, b) => b[1] - a[1]);
    this.moment = { kind: 'gain', at: this.now(),
      data: { pool: gains[0][0], amount: gains[0][1], hp, armor, shield } };
    // S29/S45: a RECHARGE is several `$LIFE` grants (F349: 4, a second apart) and the gun plays one clip at a time,
    // so the per-grant `shield_up` line cannot be allowed to fire twelve times over the top of it. The
    // recharge owns its own audio: `shield_charging` when `_shieldTick` writes the first grant, then
    // silence, then `shield_online` on the grant that reaches the ceiling (F57's rule -- two cues, one
    // speaker, the rarer one wins). `shield_up` survives for what it was always for: a grant that is
    // NOT our recharge, an IR pickup or a host grant.
    //
    // What makes "full" an EDGE is this method, not a comparison of its own: nothing here runs unless a
    // pool actually ROSE this frame, so a `$HP` that merely reports a shield already at the ceiling is
    // silent, and a spawn cannot fire it either (a spawn shield is always 0, bench 2026-08-27, so the
    // first grant of a life is a real charge). `maxShield > 0` is the load-bearing half: a head with no
    // shield configured must not have every grant read as "full", and 0 >= 0 would say exactly that.
    const full = this.maxShield > 0 && shield >= this.maxShield;
    const pool = gains[0][0];
    const shieldFilled = full && gains.some(g => g[0] === 'shield');   // F685 review: also when another pool rose more
    if (shieldFilled) this._shieldCharged();
    // F685 review: the gun no longer says the heal line (t15 ships empty), so any health rise is a heal and says
    // `healed`, even when the armour rose more (a combined grant). The moment above still shows the largest rise.
    const kind = gains.some(g => g[0] === 'health') ? 'healed' : pool === 'armor' ? 'armour_up'
      : full ? 'shield_online' : this._shieldRegen ? null : 'shield_up';   // mid-recharge: `shield_charging` already spoke
    // Tony 2026-09-24: no voice line when the shield comes back online. Its lights stay; the line is gone.
    // F685 review: a frame that fills the shield keeps the shield_online lights, whichever pool names the line
    if (kind === 'shield_online' || shieldFilled) this._eventLeds('shield_online');
    if (kind && kind !== 'shield_online') this._announceStatus(kind);   // A11; docs/announcer.md: a pool voice line waits its turn
  }

  /** One `$HP` pool report from the gun (`feedFrame`'s HP case; `solicited` = it answers our own probe). A flat
   *  sequence of steps, each a method with one job, in the order their side effects must run. The frame's context
   *  (`_hpTakePools`) carries the values the steps share; no step stores them on the engine.
   *    1. the gun's word on the pools: the powerup timing, the pool source, the B5 life evidence
   *    1b. `_hpFillCheck`       F348: the spawn fill's answer, and a hit off a filled shield whose echo was lost
   *    2. `_selfHitHp`          F438: our own shot, or the gun's echo of us giving it back (ends the frame)
   *    3. `_hpTakePools`        the pool bookkeeping, and the frame's context
   *    4. `_hpPoolEffects`      the poison cue, the overshield frame, the action count
   *    5. `_hpDotEcho`          S16: the poison tick's own echo
   *    6. `_hpShield`           S29: the recharge clock and the break cue
   *    7. `_hpLowHealth`        the low-health alert and its line
   *    8. `_hpHeadsetReassert`  the headset after a hit
   *    9. `_hpDamageWord`       F354: the word the damage belongs to
   *   10. `_hpHitTaken`         the `hit_taken` fact, the ledger, the pain grunt
   *   11. `_hpMoment`           the HUD moment
   *   12. `_hpSettle`           the previous pools, the audio model, the readout paint
   *   13. `_hpDeathCheck`       F416, the resync evidence, and a death */
  _onHp(hp, armor, shield, solicited = false) {
    this.pu.onHp();   // A56 polish M1: the pools a `$HIR` moved have been reported
    this.poolSrc = 'gun';                     // R2-3: same as $LCD -- this pool is the gun's own word
    if (hp > 0) this._armedThisLife = true;   // B5: the gun has now confirmed a life on the wire -- the settle window is over
    // A guard for direct callers: `feedFrame` always passes a number (it substitutes `this.shield` itself). Damage
    // drains shield -> armor -> HP (bench 2026-08-27); omitting shield from the total made every shield-absorbed hit
    // compute dmg === 0, which the hit guard (`_hpHitTaken`) then dropped entirely. See FOLLOWUPS Q12.
    if (shield === undefined) shield = this.shield;
    const paired = this._hpPaired;   // polish r1: the damaging word an earlier `$HP` paired (this frame pairs it below)
    const fillAnswer = this._hpFillCheck(hp, armor, shield, paired);   // F348: the spawn fill's answer, before anything measures the pools
    if (this._selfHitHp(hp, armor, shield)) return;   // F438: our own shot, or the gun's echo of us giving it back
    // Order dependencies left: `_hpLowHealth` sets `h.hurtNow` (read by the re-assert and the hit), `_hpDamageWord` sets
    // `h.hl` and `_hpHitTaken` sets `h.hitWeapon` (both read by `_hpMoment`); `_hpDotEcho` sets `h.dotEcho` for all after it.
    const h = this._hpTakePools(hp, armor, shield, solicited, fillAnswer);
    h.paired = paired;
    this._hpPoolEffects(h);
    this._hpDotEcho(h);
    // Polish r2: this frame pairs the damaging word only now, past the self-hit and poison-echo checks. Our own shot's
    // frame (it returned above) or our poison tick's answer is not the enemy word's `$HP`, so it never consumes it.
    if (!h.dotEcho) this._hpPaired = this._dmgLatch;
    this._hpShield(h);
    this._hpLowHealth(h);
    this._hpHeadsetReassert(h);
    this._hpDamageWord(h);
    this._hpHitTaken(h);
    this._hpMoment(h);
    this._hpSettle(h);
    this._hpDeathCheck(h);
  }

  /** `_onHp` step: the frame is done with. The reported pools become the previous ones, the audio model catches up,
   *  and a frame with health left repaints the readout. */
  _hpSettle(h) {
    this._prevHp = h.hp; this._prevArmor = h.armor; this._prevShield = h.shield;
    this._audioSync();
    if (h.hp > 0) this._gunPoolPaint(h.movedPool);   // A16 §3.1 (readout) / A11.7 legacy (a hit does not clear a held paint, bench 2026-09-04; only the band change is written)
  }

  /** `_onHp` step, the last: a spawn check's answer and the resync evidence come first, then a zero is weighed as a
   *  death. No death unless the frame is a zero while alive and live, and outside the B5 settle window. */
  _hpDeathCheck(h) {
    const wasResync = !!this.resync || this.rc.outOfBand;
    this._spawnCheckSeen(h.hp, h.armor, h.shield);   // F416: the answer to a spawn check, before any death is weighed
    if (this.resync) this._resyncEvidence('hp');
    // F264: `solicited` means this `$HP` answers our own `$LIFE,0,0,0,*` probe, so the node learned the zero out
    // of band rather than from a live hit sequence -- a desync death by §3.3's definition, same as a reconcile's.
    if (h.hp === 0 && this.alive && this.phase === 'live' && !this._deathPending()) this._death(wasResync || this._probeZero(h.solicited, h.paired));   // a death learned during resync/reconcile is a desync death
  }

  /** B5 (phantom death on spawn race): a zero-HP frame the instant after a `_spawn`/`_revive` write can be a
   *  STALE echo the gun queued before it processed `$SPAWN` -- it reflects the life that just ended, not this
   *  one. The write sets `alive`/`hp` locally right away, but nothing proves the GUN has caught up until it
   *  reports hp>0 on the wire. So for a short settle window after that write, an unattributed zero is presumed
   *  stale and dropped rather than manufacturing a shooter-0 death (which then swallows the REAL kill a moment
   *  later, since `alive` is already false when it arrives). Two ways out of the window, either is real evidence:
   *  the gun has reported hp>0 since the write (`_armedThisLife`), or there is a FRESH latch -- a spawn-camp kill
   *  is a real hit and must still count, immediately, with the shooter attributed. Past the window with neither,
   *  fall through to `_death`'s existing stale-latch handling (shooter unknown) -- that is attribution loss, a
   *  different and already-handled case, not this one. */
  _deathPending(reexamine = false) {
    // S7.1 reconcile (a BLE-drop rejoin, not a spawn/revive write) trusts a real $HP,0 outright -- that
    // path already restores hp/alive from the gun's own state rather than a local write, so there is no
    // queued-before-$SPAWN echo to guard against, and "never infer death" there means never guess one
    // from silence, not suppress one the gun just reported.
    if (this.rc.outOfBand) return false;
    const now = this.now();
    // A FRESH latch is a real hit: always a death. F493 r4: not a latch from before this life's spawn. An operator respawn
    // soon after a death still has the killing hit's latch inside DEATH_LATCH_MS, and an unspawned gun cannot be hit. A
    // latch in the spawn's own millisecond still counts (a self-hit revive and its hit share one, F438).
    if (this.latch && now - this.latch.at <= C.DEATH_LATCH_MS && !(this._spawnAt != null && this.latch.at < this._spawnAt)) return false;
    // F493 r3: this life's burst still waits in the play queue, so the gun has not spawned and still holds the last
    // life's 0 pool (a divergence poll or a liveness probe can read it). With no hit behind it, it is held, never booked.
    // If the burst is lost, `_writeLife` opens F416's check instead.
    if (this._lifeBurstQueued()) { this._heldZeroLife = this._lifeSeq; return true; }
    // F493 r4: a zero held that way was the last life's pool, so the B5 re-examine (the tick) never books it once the burst
    // is out. A pool frame from the gun after the burst is new evidence and is judged by the rules below.
    if (this._heldZeroLife === this._lifeSeq) { if (reexamine) return true; this._heldZeroLife = null; }
    if (this._armedThisLife) return false;
    // ...and once it went out, the settle window runs from its send when that was later than `_spawnAt`.
    const br = this._burstReached, from = br && br.life === (this._lifeSeq || 0) && this._spawnAt != null ? Math.max(this._spawnAt, br.at) : this._spawnAt;
    return from != null && now - from < C.DEATH_LATCH_MS;
  }

  _death(desync, reason = null) {
    // F209: one death per life. Every caller checks `alive` too; this makes it hold for any future caller, so a
    // burst of lethal frames can never book a second death fact, a second deaths++ or a new respawn clock.
    if (!this.alive) return;
    if (reason !== 'gun_recovery' && this._spawnIntercept()) return;   // F416: an unspawned gun's 0 pool is not a death
    this._magQuery = null;
    this._armPending = null; this._triggerPending = null; this._lifeBurst = null;   // F209: never arm a dead gun; the revive protects and arms again (F493: and an old burst holds nothing)
    // The gun screams on its own (A15.3, `$PSET` t10). F439: it interrupts what plays; the model takes it in below.
    const screamId = this._psetSounds && (this._psetSounds[10] || '').trim();
    const screamMs = screamId && CLIP_MS[screamId] > 0 ? CLIP_MS[screamId] : 0;
    { const now = this.now(); this._audioSync(now); this._gun._prune(now); }
    // 2026-09-19: killed this soon after a timed respawn = spawn-killed; the down-screen warning gets louder (never quieter).
    if (this._timedLifeAt != null && this.now() - this._timedLifeAt <= SPAWN_KILL_WINDOW_MS && this._downWarn < DOWN_WARN_MAX) { this._downWarn++; this.log(`killed ${Math.round((this.now() - this._timedLifeAt) / 100) / 10}s after a timed respawn: down warning level ${this._downWarn}`, 'li'); }
    this._timedLifeAt = null;
    this._shieldRegen = null; this._shieldDown = false;   // S29: a dead gun is not refilled, and the heartbeat stops with the life
    this._shieldFillAt = 0;   // X3: a dead gun holds no shield, so a fill still unanswered no longer blocks the audio model
    this.am.dropReload(); this.am.cancelSwap(); this.held = {}; this._buttonUp = {}; this._activeCard = null;   // the gun stops the reload/swap when you drop; so does the HUD (and its ACTIVE bubble, ARCH-2 gate r1)
    if (this._lanes) this._lanes.hero = null;   // F368 (review r2 M1): the kill card ends with the life; the down screen owns the phone
    // Tony, 2026-10-02: "any hud alerts a down player doesnt get tho". The lane items up at the death go with the life
    // (the kill card above, the hill badge, the feed rows), and `show` drops any that arrive while I am
    // down, so nothing draws after the respawn. The voice lines keep docs/announcer.md "My death wins" rules 3 and 8.
    // The standing lead badge stays: it says who leads until the next lead change replaces it, and was not an alert that
    // arrived while I was down. A lead change that arrives while I am down is dropped like any other alert.
    if (this._lanes) this._lanes = { ...this._lanes, hero: null, obj: this._lanes.obj && this._lanes.obj.lead ? { lead: this._lanes.obj.lead } : {}, feed: [] };
    // #5 polish r1 M1: the other 'alive' channels go with the life too. Their own 3-4 s clocks are longer than a fast
    // (operator) respawn, so a card from this life would otherwise still be drawn in the next one.
    this.card = null; this.callout = null; this.hillCallout = null;
    // S16: a death straight after our own poison tick, with no newer `$HIR` behind it, is the TICK's kill, and the
    // kill goes to the player who last applied the poison (Tony, 2026-09-18). A newer latch means a real hit landed
    // after the tick, and that hit is the kill.
    // Integration pass 2026-09-23: "newer" means a newer DAMAGING hit (`_lastHitFact`, stamped only when a hit moved
    // a pool), not any latch: a smoke, EMP or Breacher word latches too, and one landing between the lethal tick and
    // its `$LCD` used to hand the kill to a player who did no damage.
    const dk = this._dotKill && this.now() - this._dotKill.at <= DOT_KILL_MS && (!this._lastHitFact || this._lastHitFact.at < this._dotKill.at) ? this._dotKill : null;
    this._dotKill = null; this._dotEcho = null;
    this._poisonClear('died'); this._smokeClear('died');   // S16/S53: neither survives a life
    // S56: snapshot the life just ended (`state()`'s `lastLife`, kept until the NEXT death) before resetting
    // for whatever comes next -- a normal down, or (below) an infection flip, which is itself a new life and
    // must not carry the old one's numbers.
    if (dk && !dk.booked && dk.dmg > 0) this._lifeBookDot(dk.num, dk.team, dk.dmg);   // the lethal tick: answered by $LCD, so no echo booked it
    this._life.deathAt = this.now(); this._lastLife = this._life; this._resetLifeLedger();
    // F354: the kill goes to the last DAMAGING hit while it is inside DEATH_LATCH_MS. A smoke or EMP word latches too,
    // and one landing between the killing blow and its `$HP,0` used to hand the kill to a player who did no damage.
    // In order: a damaging word NEWER than the last `hit_taken` (its `$HP` came after `hl`'s 1000 ms gate, so it
    // never became a fact), then `_lastHitFact`, then the raw latch, else unknown.
    const now = this.now(), lh = this._lastHitFact, dl = this._dmgLatch;
    const dlFresh = !dk && !!dl && now - dl.at <= C.DEATH_LATCH_MS && (!lh || dl.at > lh.at);
    const lhFresh = !dk && !dlFresh && !!lh && now - lh.at <= C.DEATH_LATCH_MS;
    const latchFresh = !!this.latch && now - this.latch.at <= C.DEATH_LATCH_MS;
    const blow = dlFresh ? dl : lhFresh ? lh : null;   // the killing blow, when a damaging hit names it (the melee flag reads it)
    // A65 (F354, Tony 2026-09-25: "killed by blue makes sense"): the damaging hit was lost and the only fresh word is
    // a non-damaging one (smoke, EMP). Its shooter did no damage, so the kill goes to that word's TEAM and no player:
    // `shooter_num` 0 with `credit: "team"`. Our own team's word (and FFA, one $TID for everyone) credits nobody.
    // The lost hit shows up two ways: the lethal drop booked a `hit_taken` to the no-pool latch (`lh.noPool`), or no hit
    // was booked at all and only the raw latch is fresh.
    const noPoolSrc = dk ? null : blow ? (blow.noPool ? blow : null) : (latchFresh && this._nonDamaging(this.latch) ? this.latch : null);
    const teamOnly = !!noPoolSrc && noPoolSrc.shooter_num !== 0;
    const rosterTeam = ((this.config && this.config.teams) || []).some(tm => Number(tm.tid) === noPoolSrc?.shooter_team);   // MC credits only a team on this match's roster
    const teamCredit = teamOnly && rosterTeam && noPoolSrc.shooter_team !== this.teamTid && !(this.config && this.config.mode === 'ffa');
    const src = teamOnly ? null : dk ? { shooter_num: dk.num, shooter_team: dk.team } : blow || (latchFresh ? this.latch : null);
    const fresh = !!src;
    const shooter_num = src ? src.shooter_num : 0;
    const shooter_team = src ? src.shooter_team : teamOnly ? noPoolSrc.shooter_team : (this.latch ? this.latch.shooter_team : 0);
    // F81: wire id 0 is "no identity" (A5.1) -- a grenade hill's ambient damage word (F69) or a gun whose `$PSET`
    // never landed (F80). Its team field is the hill's OWNER, so naming that team as the killer told the player a
    // specific lie ("KILLED BY GREEN" when nobody shot them). MC already refuses to credit wire 0; the phone now
    // says the killer is unknown. A stale latch (older than DEATH_LATCH_MS) is the same case: nobody we can name.
    // F438 (bench 2026-10-02): our OWN id is nobody we can name either. A self-hit the node could not revive (or one whose
    // `$HP` missed the 1000 ms pairing gate) still downs the player, but "down by <your own name>" is never the story.
    // The fact keeps the raw id: MC's `_kill_pair` already credits nobody for killer == victim.
    const unknown = !fresh || shooter_num === 0 || this._ownShot(src);
    this.alive = false; this.deaths++; this.deadAt = this.now(); this.downReason = reason; this._downRearmSent = false;   // §3.2: fresh rearm gate for this life
    // F149 (field 2026-09-12, "the low-health breathing loop played AFTER a death"): `cues.hurt` (A17.2) is a
    // several-second voice sample, and a death can land while it is still playing -- the killing hit itself
    // was often a SEPARATE $HP frame moments after the one that first crossed under 15 HP. Death has nothing
    // of its own to interrupt it with: A15.3 keeps the death sound NATIVE on purpose (`cues.died` is never
    // populated, contracts.md A11.2/golden_bundle.json), so `_event('died')` below writes nothing. `$PLAYX,0,*`
    // is the one bench-proven stop-playback frame (protocol.md; the same trick `hl.say`'s preempt already
    // uses) -- write it once, only when THIS life actually fired the alert, so an ordinary death never sends
    // an extra frame. ⚠ NOT bench-verified: whether this also clips the firmware's own native scream, which
    // fires off the same $HP,0 packet -- needs a real gun (FOLLOWUPS F149).
    if (this._pendingHurtWrite) { this._pendingHurtWrite = false; this.log('low-health alert cancelled — a death landed inside the debounce window (2026-09-19)', 'lk'); }
    const cancelledMustHear = this._gun.cancelAll();
    // Tony 2026-09-25 (F149 / F351 / X4): "your death wins. delaying the death scream would be bad. while you are dead you
    // can listen to the queue of KCs and game alerts".
    // F439 (bench 2026-10-02, 0.4.16, step 11.8, run 3 of three fast kills): the low-health line went out, the death came
    // about 1 s later, `_death` sent one stop "for a clip ahead of the scream", and Tony heard neither the line nor the
    // scream (brx1 the same day: the same stop, aimed at a shield heartbeat, and no scream). The native scream does not
    // queue: it starts AT ONCE and cuts the clip playing, like a token-1 clip (F375's own reading, above: a line written
    // in the gap after the lethal hit queues BEHIND the scream). So no clip is ever "ahead" of it, and a death stop
    // lands on the scream itself. With the scream known: NO stop. The model drops the clip playing, puts the scream at
    // the front from now, and the clips queued behind wait behind it ("you can listen to the queue"). An announcer line
    // the scream cut is said again after it (`_ann.death`); a line still queued on the gun is not cut.
    // ⚠ Rests on one bench run plus F375, not a direct measurement: the new bench step confirms it.
    // With no scream known, F149's one stop for a low-health line that went out stays: there is no scream to cut.
    const stops = screamMs ? 0 : (this._hurtSent ? 1 : 0);   // F375: only a line that went out
    const cur = this._ann.current;
    // every take of a body kind: the cue itself and its pool (`cue_pools`: four `pain_short` takes, two `pain_long`)
    const cues = (this.frames && this.frames.cues) || {}, pools = (this.frames && this.frames.cue_pools) || {};
    const bodyIds = new Set(BODY_CUES.flatMap(k => [cues[k], ...(Array.isArray(pools[k]) ? pools[k] : [])]).filter(Boolean).map(f => clipId(f)).filter(Boolean));
    const isBody = c => !!c && !c.item && bodyIds.has(c.id);
    // F439 r3: a body clip written within DEATH_LATE_WRITE_MS of the death reached the gun after the scream began (the
    // brx1 heartbeat in the death second played AFTER the scream): it waits behind the scream and gets a body stop. An
    // announcer clip in the same window keeps the interrupt reading.
    const late = c => isBody(c) && this.now() - c.at <= DEATH_LATE_WRITE_MS;
    const interrupted = screamMs ? this._gun.interrupt(screamMs, `native death scream ${screamId}`, this.now(), screamId, late) : null;
    if (screamMs) this._screamUntil = this.now() + screamMs;
    this._ann.death(this.now(), cancelledMustHear || (screamMs ? !!cur && !!interrupted && interrupted.item === cur : stops > 0));
    if (stops) {
      this._mustWrite = true;
      try { this._write([PLAYX], 'death: one stop for the low-health line (no native scream known, F149)'); }
      finally { this._mustWrite = false; }
      this._gun.cutFront(this.now());
    }
    // F439 (brx1 bench 2026-10-02, UNPROVEN): nothing plays after the scream but the lines meant to follow it (my kill
    // confirm, announcer items). The scream cut only the clip playing, so a BODY clip queued behind it (the heartbeat,
    // the critical line, a shield cue) would play next. One stop per such clip, from the scream's end plus
    // DEATH_BODY_STOP_MARGIN_MS, one write each, PLAY_GAP_MS apart, and only for the body clips in front of the first
    // announcer clip (a stop never cuts a line meant to follow the scream). A revive cancels them.
    // F439 r3: the body clips are found lazily, one front clip at a time, so a body write that resolves after the death
    // (in flight at it) is still covered. A clip with no item that is not a body clip (a `$SIR` row sound) is waited
    // out, not stopped; an announcer clip ends the stops. At most MUST_HEAR_MAX_STOPS stops.
    if (screamMs) {
      const deathLife = this._lifeSeq, deathLightGen = this._lightGen;
      const bodyStop = (i, waited = null) => {
        if (this._lifeSeq !== deathLife || this._lightGen !== deathLightGen || this.ended || this.alive) return;
        if (i >= MUST_HEAR_MAX_STOPS) return;
        const now = this.now(); this._audioSync(now);
        const front = this._gun.clips[0];
        if (!front || front.item || !(front.start <= now)) return;   // a quiet gun, or a line meant to follow the scream
        // a row sound (or the scream itself, on a timer that ran early): wait it out, once per clip, so a clock that does
        // not move cannot loop
        if (!bodyIds.has(front.id)) { if (front !== waited) this.delay(front.end - now + DEATH_BODY_STOP_MARGIN_MS, () => bodyStop(i, front)); return; }
        if (front.end - now < DEATH_BODY_STOP_MIN_LEFT_MS) { this.log(`death: no stop for ${front.why}: ${front.end - now} ms left, a stop could land on the clip behind it`, 'li'); return; }
        this._mustWrite = true;
        try { this._write([PLAYX], `death: stop ${i + 1} for a body cue queued behind the scream (${front.why})`); }
        finally { this._mustWrite = false; }
        this._gun.cutFront(now);
        this.delay(PLAY_GAP_MS, () => bodyStop(i + 1));
      };
      this.delay(this._screamUntil + DEATH_BODY_STOP_MARGIN_MS - this.now(), () => bodyStop(0));
    }
    this._stunRestore('died');   // F15: death cancels the stun -- no restore write; the revive's own $AMMO re-arms the next life
    this.pu.onDeath();             // A56: a weapon item's charges are lost and the overshield is gone
    // A16 §5 (AMENDED 2026-09-11 by F113): death clears the readout AND blanks the strip.
    this._readoutFrame = null; this._readoutHoldActive = false; this._readoutLastWriteAt = null; this._readoutLastPool = null;
    // A16.3: death cancels any drop/gain animation outright (bar-spec: "Cancel everything ... on death") --
    // the killing hit itself never reaches here (`_gunPoolPaint` is only called `if (hp > 0)`), but a hit
    // just before it can still be mid-animation when death registers.
    this._roGen = (this._roGen || 0) + 1; this._roLevel = null; this._roPool = null; this._roAnimating = false; this._roBlinkAt = 0; this._roBlinkOn = false;
    this._gunBlankOnDeath();   // F113: ...and then turn the strip OFF, rather than leaving it frozen mid-animation
    this._activeRole = null;   // A16 §3.3: cleared BEFORE the infection check below, which may assign a fresh 'infected' role in the same call
    this.killedBy = teamCredit
      ? { num: 0, team: shooter_team, name: null, teamName: TEAM_NAME[shooter_team] || `TEAM ${shooter_team}`, teamKey: TEAM_KEY[shooter_team] || 'red', teamOnly: true }   // A65: KILLED BY <TEAM>
      : unknown
      ? { num: 0, team: null, name: null, teamName: null, teamKey: null, unknown: true }
      : { num: shooter_num, team: shooter_team, name: this.nameOf(shooter_num), teamName: TEAM_NAME[shooter_team] || `TEAM ${shooter_team}`, teamKey: TEAM_KEY[shooter_team] || 'red' };
    if (dk) this.killedBy.dot = true;   // S16: the DOWN screen says POISONED BY
    // Tony 2026-09-24: "melee kills should be a medal". The killing blow is the last DAMAGING hit (`_lastHitFact`,
    // stamped only when a hit moved a pool), not the raw latch: a smoke or EMP word landing between the melee blow and
    // the `$HP,0` re-latches without doing damage (the same trap `dk` avoids above). Proto 13 is melee.
    const melee = !teamOnly && !!blow && blow.ir_proto === 13;
    this.emitFact({ type: 'death', match_id: this.matchId, shooter_num, shooter_team, ...(teamCredit ? { credit: 'team' } : {}), ...(desync ? { desync: true } : {}), ...(dk ? { dot: true } : {}), ...(melee ? { melee: true } : {}) });
    const flipTable = (this._respawnProfile() && this._respawnProfile().team_flip) || (this.frames && this.frames.team_flip);   // 2026-09-19: the timed-profile bursts
    let irFlip = false;   // S57: true once this death turns out to BE an infection flip, not a real death (see below)
    if (this.config && this.config.mode === 'infection' && flipTable) {
      const tids = Object.keys(flipTable).filter(k => Number(k) !== this.teamTid);
      // Whether a mid-match $TID write changes the gun's own friendly-fire resolution is UNTESTED (modes §9); MC scores via team_change regardless.
      if (tids.length) {
        irFlip = true;
        const tid = Number(tids[0]); this._write(flipTable[tids[0]], 'team_flip'); this._armAfterSpawn(true); const protectMs = this._protectOwedMs(); this.emitFact({ type: 'team_change', match_id: this.matchId, tid, ...(protectMs ? { protect_ms: protectMs } : {}) });   // F289: a flip respawns the gun protected too
        this._turned = true;
        this._announceAlert('infected', null, { hud: false });   // A11.4: HUD-driven -- this gun just turned; MC's broadcast only tells the OTHERS
        // A16 §3.3/finding #4: infection is not a real death (the player "re-takes the body" immediately),
        // so the turned player's held headset colour is assigned right here, through the role mechanism,
        // instead of the one-shot events table that a hit later wipes with nothing to restore it.
        this._setRole('infected', true, tid);
        const tm = ((this.config && this.config.teams) || []).find(x => Number(x.tid) === tid);
        this.team = tm ? { ...tm } : { ...(this.team || {}), tid, team_id: `tid-${tid}`, name: TEAM_NAME[tid] || `TEAM ${tid}` };
      }
    }
    // S57 (docs/ir-callouts.md): tell every gun in range, once, over IR -- presentation only, one write, never
    // retried. Skipped on an infection flip (`irFlip` above): that is not a real death for this player, so
    // there is nothing to call out. `player` is the killer for DOWN_BY, or our own num for a bare DOWN (killer
    // unknown, or we killed ourselves — S16 DOT deaths DO have a killer, the poisoner, and get DOWN_BY too,
    // since `killedBy` already carries the applier there); the magnitude always carries OUR OWN team, because
    // the sender is always the victim. `frames.callout_team` (MC's pick, an id nobody plays) rides in the
    // word's team field so friendly-fire-off still delivers it to enemies; falling back to our own tid keeps
    // an OFF gun immune to its own team's word instead, so teammates stay silent (the doc's "all four team ids
    // in use" case) -- see `_onIrCallout`'s comment for why that field is otherwise unread on receipt.
    if (!irFlip && reason !== 'gun_recovery' && this.phase === 'live' && this.bleUp) {   // a gun-recovery DOWN is a power-cycle, not a kill: announcing it would tell every gun someone was shot
      const myNum = this.player && this.player.player_num, myTid = this.teamTid;
      if (myNum != null && myTid != null) {
        const selfOrUnknown = this.killedBy.unknown || this.killedBy.teamOnly || this.killedBy.num === myNum;   // A65: a team credit names no player
        const player = selfOrUnknown ? myNum : this.killedBy.num;
        const magnitude = (selfOrUnknown ? IR_CALLOUT.DOWN : IR_CALLOUT.DOWN_BY) + myTid;
        const calloutTeam = typeof (this.frames && this.frames.callout_team) === 'number' ? this.frames.callout_team : myTid;
        const sent = this._write([`$IRTX,${IR_CALLOUT.DIRECTION},${IR_CALLOUT.PROTO},${player},${calloutTeam},${magnitude},0,${IR_CALLOUT.SUBTYPE},100,1,,0,*`], 'S57 IR callout');
        // S57 names (Tony 2026-09-24): a DOWN_BY names only the killer, so a second word, DOWN naming ME, follows it
        // for every receiver to pair (see `_onIrCallout`). Once, through the normal write path, never retried.
        if (!selfOrUnknown) {
          const down = `$IRTX,${IR_CALLOUT.DIRECTION},${IR_CALLOUT.PROTO},${myNum},${calloutTeam},${IR_CALLOUT.DOWN + myTid},0,${IR_CALLOUT.SUBTYPE},100,1,,0,*`;
          const lg = this._lightGen, life = this._lifeSeq;
          // The gap runs from when the FIRST word was actually written (the link's write resolves once the frame is on
          // the wire), never from this call: queued behind the death burst, a gap timed from here left 186 ms between
          // the two on the wire, inside the headset's 199 ms one-shot guard, and the name word never arrived.
          // F493 trace port (2026-10-10): a revive inside the gap (an operator respawn about 100 ms after the death) ends
          // this life, so the word is dropped: written after it, it told every gun in range that a living player was down.
          const after = () => this.delay(CALLOUT_NAME_GAP_MS, () => {
            if (this._lifeSeq !== life || this.alive) { this.log('S57: the victim\'s name word dropped: a revive came first', 'li'); return; }
            if (this._lightGen === lg && this.phase === 'live' && this.bleUp) this._write([down], 'S57 IR callout: the victim\'s name');
          });
          if (sent && typeof sent.then === 'function') sent.then(after, after); else after();
        }
      }
    }
    this.am.cancelSwap();          // a swap indicator must not outlive the player
    this.moment = { kind: 'down', at: this.now() };
    this._event('died');   // A11
    if (this._headsetDeath().length) { this._headset(this._headsetDeath(), 'death'); this._deathBlinkAt = this.now(); }   // A11.6 out-blink (empty = the 'native' opt-out; nothing to paint)
    this.carrying = null;
    this.log(`☠ down — by ${this.killedBy.name || this.killedBy.teamName || 'UNKNOWN'}`, 'le');
    this._changed();
  }

  // ---------- §3.10 resync: trigger first, then reload, then trigger ----------
  // S7.1 reconnect reconcile (disarm, keep the real pools, re-arm, never infer death): `this.rc`, reconcile.js.

  _beginResync(why) {
    if (!(this.phase === 'lobby' || this.phase === 'armed' || this.phase === 'live')) return;
    if (this.phase === 'lobby') { this.log(`resync (${why}): LOBBY → re-write head`, 'li'); this._applyConfig({ config: this.config, frames: this.frames, roster: this.roster }, 'hydrate'); return; }
    if (this.phase === 'armed') { this.log(`resync (${why}): ARMED → re-write head, T-0 spawns as scheduled`, 'li'); if (this.frames) this._writeHead('resync head (armed)'); return; }
    this.resync = { step: 1, since: this.now(), prompt: 'pull the trigger', reserve: this.reserve, probes: 0 };
    this.log(`resync (${why}): evidence protocol started`, 'li');
    this._changed();
  }
  _resyncEvidence(kind) {
    const r = this.resync; if (!r) return;
    if (kind === 'hp' || kind === 'lcd') {
      // Polish 2026-09-04: `alive` is not persisted and a reload mid-match restores it false. A state line
      // with hp > 0 IS the evidence the gun is up; without this, tick() stamped deadAt on a healthy gun and
      // auto-revive wrote $SPAWN + $AMMO (full heal, refill, a bogus respawn fact) 10 s later.
      if (this.hp > 0 && !this.alive) this.alive = true;
      this._resyncDone('state line'); return;
    }
    if (kind === 'alcd-dec') { this._resyncDone('alive (shot went out)'); if (!this.alive) { this.alive = true; } return; }
    if (kind === 'alcd-inc' && r.step === 2) { r.step = 3; r.since = this.now(); r.prompt = 'pull the trigger'; this._changed(); }
  }
  _resyncButton(id, state) {
    const r = this.resync; if (!r || state !== 1) return;
    if (id === 0 && r.step === 1) { r.step = 2; r.since = this.now(); r.prompt = 'now the reload handle'; r.trigNoAlcd = true; this._changed(); return; }
    if (id === 2 && r.step === 2) { r.reloadAt = this.now(); return; }
    if (id === 0 && r.step === 3) { r.trig3At = this.now(); return; }
  }
  _resyncTick() {
    const r = this.resync, now = this.now();
    // step 2: a reload pull happened but no $ALCD followed within 1.5 s
    if (r.step === 2 && r.reloadAt && now - r.reloadAt > 1500) {
      const reserveKnown = r.reserve != null ? r.reserve : (this.reserve != null ? this.reserve : 1);
      if (reserveKnown > 0 || r.probes >= 1) return this._resyncNotLive('reload silent');
      // reserve == 0: ambiguous (out of ammo vs unconfigured) — wait one more probe window, then escalate (non-LMS)
      r.probes++; r.reloadAt = null; r.since = now; r.escalateAt = now + C.RESYNC_PROBE_S * 1000; r.prompt = 'out of reserve? wait…'; this._changed(); return;
    }
    if (r.step === 2 && r.escalateAt && now >= r.escalateAt) {
      if (this.respawnType === 'none') { r.escalateAt = null; r.prompt = 'out of reserve — stay put'; this._changed(); return; }   // LMS: stay last-known
      return this._resyncNotLive('reserve 0 timeout');
    }
    // step 3: trigger pulled after a good reload, no $ALCD within 1.5 s → dead
    if (r.step === 3 && r.trig3At && now - r.trig3At > 1500) {
      this.resync = null;
      if (this.alive) { this.log('resync: dead (trigger after reload, no fire)', 'le'); this._death(true); }
      this._changed(); return;
    }
    if (now - r.since > C.RESYNC_PROBE_S * 1000) { r.since = now; /* keep prompting; never write */ this._changed(); }
  }
  _resyncNotLive(why) {
    const lms = this.respawnType === 'none';
    this.log(`resync: not a live configured gun (${why})${lms ? ' — LMS: marked dead, nothing written' : ''}`, 'le');
    this.resync = null;
    if (lms) { if (this.alive) this._death(true); this._changed(); return; }
    if (this.phase === 'live') {
      if (this.alive) this._death(true);
      if (this.frames) this._writeHead('resync head');
      // normal respawn timer then revive (flagged resync)
      this._resyncRevive = true;
      this._changed(); return;
    }
    if (this.phase === 'armed' && this.frames) this._writeHead('resync head (armed)');
    this._changed();
  }
  /** Every head write goes through here: the head starts with $CLEAR, so its $LCD,0,0,… echo must read as a
   *  reset (prev=0 per slot), never as a magazine dump into `shots`. */
  /** Every head write starts with $CLEAR → the gun is back on weapon slot 0 (so $LCD, which carries no slot, books to slot 0). */
  _writeHead(label, options = undefined) {
    this._armPending = null; this._triggerPending = null;   // F209: a head is fn 28 throughout (and holds the trigger); only a spawn/revive starts a new arm
    this.am.forgetCounts(); this.activeSlot = 0; this._headCleared = false;
    this.am.acctWroteRows(this.frames.head, null, true);   // bug 3a: the gun echoes each `$WEAP` reset and `$AMMO` row (brx1, 2026-10-02); the echo is bookkeeping
    this._recoil = null;   // S42: a fresh head is a fresh weapon table -- `_spawn`/`_revive` re-arm it for the life that actually follows
    // B1 guard: the gun's COMBAT team is whatever `$TID` this head carries, and only a config re-push
    // can change it. Remember it so `_assign` can catch a roster re-team that the head never followed.
    const tidFrame = (this.frames.head || []).find(f => typeof f === 'string' && f.startsWith('$TID,'));
    this._headTid = tidFrame ? Number(tidFrame.split(',')[1]) : this._headTid;
    const r = this._write(this.frames.head, label, options);
    // F529 review (Codex): a head write that FAILS leaves the gun without its head, so the mark comes back for the next
    // start. Only the newest write decides: an older one failing after a newer one went out says nothing.
    const gen = this._headMarkGen = (this._headMarkGen || 0) + 1;
    const failed = () => {
      if (gen !== this._headMarkGen) return;
      this._headCleared = true;
      // Codex re-review: an ARMED phone retries at once (twice at most per start), as the armed resync does. Past T-0
      // nothing here can heal it inside a life, so it says so loudly: F529 records that gap for a decision.
      if (this.phase === 'armed' && this.bleUp && (this._headRetries || 0) < 2) { this._headRetries = (this._headRetries || 0) + 1; this.log(`${label} write failed while armed: retrying the head`, 'le'); this._writeHead('head retry (armed)'); }
      else if (this.phase === 'live') { this.log(`${label} write failed while live`, 'le'); this._headHeal(label); }   // Tony 2026-10-16: "if gun setup fails, we should try to fix that"
      else this.log(`${label} write failed: the next start writes the head again`, 'le');
    };
    Promise.resolve(r).then(ok => { if (ok === false) failed(); }, failed);   // a rejected write failed too (and must not go unhandled)
    return r;
  }
  /** F529 (Tony 2026-10-16: "if gun setup fails, we should try to fix that"): a head write failed while LIVE. Write it again
   *  (twice at most) and, once one lands, re-arm the life at the pools it held (the F438 give-back revive: no death, no
   *  respawn fact). When the retries are spent, fall back to the resync recovery (`_resyncNotLive`: a desync death, the
   *  head, the normal respawn). Past that, only a new start resets the count, so a writer that always fails stops here. */
  _headHeal(label) {
    if (this.phase !== 'live' || !this.bleUp || !this.frames || this._gunRecovery) return;   // F272's recovery owns its own bounded retries
    // Review: pools (and tries) a heal of an EARLIER life left behind (its settle bailed on the life change) are not this life's.
    if (this._healPools && this._healPools.life != null && this._healPools.life !== this._lifeSeq) { this._healPools = null; this._headHealTries = 0; }
    const n = this._headHealTries = (this._headHealTries || 0) + 1;
    if (n === 3) {
      if (this._healPools?.reboot) {
        this.log(`${label} write failed twice after a reboot check: keeping the last known pools for relink or RESYNC`, 'le');
        return;
      }
      this._healPools = null;
      if (this.respawnType === 'none') { this.log(`${label} write failed while live, twice retried: no respawn in this mode, so no recovery death (relink or RESYNC the gun)`, 'le'); return; }   // Opus review: a setup fault must not eliminate an LMS player
      this.log(`${label} write failed while live, twice retried: the resync recovery takes over`, 'le'); this._resyncNotLive('head write failed'); return;
    }
    if (n > 3) { this.log(`${label} write failed while live: retries spent (relink or RESYNC the gun)`, 'le'); return; }
    // Opus review: the pools of the FIRST failure: a partly landed head may already have moved the gun's own echo.
    if (!this._healPools) this._healPools = { health: this.hp, armor: this.armor, shield: this.shield, life: this._lifeSeq };
    // F640 (3): the head write forgets the counts and books the head's spawn rows, so the revive after it would refill the
    // magazine. Save the counts the phone holds before the first write; a spawn-echo heal (`refill`) wants the refill.
    // Shots fired between a failed first try and a later one that lands come back with it: a bounded give-back.
    if (!this._healPools.refill && !this._healPools.ammo) this._healPools.ammo = /** @type {any} */ (this.am).liveAmmo();
    const pools = this._healPools, life = this._lifeSeq;
    this.log(`${label}: writing the head (heal try ${n})`, 'li');   // F532 re-bench: neutral; a real write failure logs its own line
    // F532 HIGH: the healing head's own $LCD,0 echo is no death. One echo, until shortly after the head is on the wire (Codex:
    // the write can queue), and never after a damaging hit since the heal began (a real death with an empty magazine).
    const echo = this._headEcho = { since: this.now(), until: this.now() + HEAD_WRITE_CAP_MS };
    const r = this._writeHead(`head heal (live, try ${n})`);
    const sent = () => { if (this._headEcho === echo) echo.until = this.now() + HEAD_HEAL_ECHO_MS; };
    Promise.resolve(r).then(sent, sent);
    Promise.resolve(r).then(ok => {
      // Codex review: a retry that settles after a relink must not revive over the reconcile or a resync that owns the gun.
      if (ok === false || this.phase !== 'live' || this._lifeSeq !== life || !this.bleUp || this.rc.ownsRearm || this.resync) return;
      this._headHealTries = 0; this._healPools = null;
      if (this.alive) this._revive(false, null, false, { ...pools, heal: true });   // re-arm the life on the fresh head, at its own pools (F687: silently)
    }, () => {});
  }
  /** F532 (bench A.12, 2026-10-16): the relink reconcile's read came back all zeros. A power-cycled gun does that once the
   *  relink's `$PHONE` wakes it, and so does a gun that really died, so ask ONCE with `$QUERY` (brx1's call: a dead gun's
   *  2 s print hold is a small price inside the reconcile). A dead gun answers at once with its death `$LCD` (the slot's
   *  magazine and reserve), which books the death as before. Missing replies cannot prove a death, so they heal the head
   *  at the pools saved when the link returned (`case 'QUERY'`, `tick`). */
  /** F640 (2): `op`, an operator RESYNC whose read started this check: it may wait out a busy shared `$QUERY`, and MC hears
   *  its outcome when the check settles. */
  _rebootCheck(why, /** @type {any} */ op = null) {
    if (this._rebootQ) return;
    if (this._magQuery && this.alive && !op) return false;   // F532 down review: a down check waits out a busy query in `_rebootSend`
    if (!this._rcPools || (this.alive && this._rcPools.health <= 0)) return false;
    const q = this._rebootQ = { at: this.now(), firstAt: this.now(), sentAt: null, why, life: this._lifeSeq, asks: 1, op };
    // F532 down (bench 2026-10-17): a gun power-cycled while its player is DOWN came back with no head, and the respawn armed
    // nothing. Until the answer proves the gun is set up, the head counts as gone, so a respawn that comes first writes it
    // (the F529 path in `_revive`). A down player has no pools to re-arm, so the check never heals or revives.
    if (!this.alive) { q.down = true; q.headWas = this._headCleared; q.gen = this._headMarkGen; this._headCleared = true; }
    this.log(`reboot check: ${why} on the relink — asking $QUERY`, 'li');
    this._rebootSend(q);
  }
  /** F532 review: no evidence yet (the write failed, the shared query was busy, or no status array came). Ask again, up to
   *  REBOOT_ASKS in all, before healing: a gun that really died answers a re-ask, and silence after that is a lost frame
   *  (Tony: no death on a rebooted gun). `_rebootQ` stays set while it waits, so the reconcile does not move on. */
  _rebootRetry(q, why) {
    if (this._rebootQ !== q) return;
    if (q.asks >= REBOOT_ASKS) { this._rebootHeal(`${why}, ${q.asks} asks`); return; }
    q.asks++; q.sentAt = null; q.at = this.now() + QUERY_REPLY_MS;
    this.log(`reboot check: ${why}; asking again (${q.asks}/${REBOOT_ASKS})`, 'li');
    this.delay(QUERY_REPLY_MS, () => { if (this._rebootQ === q && q.life === this._lifeSeq && this.bleUp && this.phase === 'live') this._rebootSend(q); });
  }
  _rebootSend(q) {
    q.at = this.now();
    // After F542: another owner (a relink's config read-back) can hold the shared `$QUERY`. That is not an ask: wait for it
    // on the tick (never a callback chain) and ask when it is free, within REBOOT_WAIT_MS of the first ask, then heal.
    this._expireMagazineQuery(q.at);
    if (this._magQuery) {
      if (q.at - q.firstAt > REBOOT_WAIT_MS) { this._rebootHeal('the shared $QUERY stayed busy'); return; }
      q.waitBusy = true; q.sentAt = null; return;
    }
    q.waitBusy = false;
    const w = this._askMagazine('reboot check');
    // The wait runs from a successful write. A failed write gives no evidence about the gun's pools.
    if (w && typeof w.then === 'function') w.then(ok => {
      if (this._rebootQ !== q) return;
      if (ok === false) this._rebootRetry(q, '$QUERY not sent');
      else q.sentAt = this.now();
    }, () => { if (this._rebootQ === q) this._rebootRetry(q, '$QUERY not sent'); });
    else if (w === false) this._rebootRetry(q, '$QUERY not sent');
    else q.sentAt = q.at;
  }
  /** F532 reviews: the all-zero read was the gun's own: book it as the death it said, at hp 0, on the life it was read in. */
  _rebootDeath(q) {
    if (this.phase !== 'live' || !this.alive || this._lifeSeq !== q.life) return;
    this.hp = 0; this.armor = 0; this.shield = 0; this._prevHp = 0; this._prevArmor = 0;
    this._death(true);
  }
  /** F532: the gun's setup is missing or unconfirmed. End the reconcile, then re-arm at the pools saved on relink. */
  /** F532 down: the gun proved it is set up, so the head mark goes back to what it was, unless a head write moved it since. */
  _rebootDownProven(q) { if (this._headMarkGen === q.gen) this._headCleared = q.headWas; }
  _rebootHeal(why) {
    if (this._rebootQ && this._rebootQ.down) { this.log(`reboot check (down): no answer (${why}); the respawn writes the head`, 'li'); this._rebootQ = null; return; }
    this.log(`gun setup missing or unconfirmed (${why}): writing the head and re-arming at ${this._rcPools ? this._rcPools.health : this.hp} HP, no death`, 'le');
    const op = this._rebootQ && this._rebootQ.op;
    this.rc.clear(); this._rebootQ = null;
    if (op) this._operatorResult('resync', null, op);   // F640 (2): the resync re-heads the rebooted gun
    this._headCleared = true;
    this._headHealTries = 0;
    if (this._rcPools) { this.hp = this._rcPools.health; this.armor = this._rcPools.armor; this.shield = this._rcPools.shield; this._healPools = { ...this._rcPools, reboot: true, life: this._lifeSeq }; }
    this._headHeal('rebooted gun');
  }
  /** F529 HIGH: the gun's head is gone (a teardown `$CLEAR`ed it, or its re-write failed), so write it again. With the link
   *  down, the relink's armed resync writes it. */
  _headBack() { if (this._headCleared && this.phase !== 'live' && this.bleUp && this.frames && this.frames.head) this._writeHead('head (the last teardown cleared it)'); }

  /** B1 belt-and-braces (2026-09-12): the gun resolves combat on the `$TID` in its written head; the
   *  roster team rides in `assign`. MC now refuses a team change once armed/live and re-pushes a fresh
   *  head in the lobby, so these never disagree — but if one ever does (an older/buggy MC, a lost
   *  config), the node must SAY SO rather than play a match where the beacon shows one team and the gun
   *  shoots for another. Detection only: the node cannot rewrite a locked head itself. */
  _checkTeamVsHead() {
    if (this.phase !== 'armed' && this.phase !== 'live') return;   // a lobby re-team arrives WITH its config
    if (this._headTid == null || !this.team || this.team.tid == null) return;
    if (Number(this.team.tid) === this._headTid) return;
    this.log(`WARNING: roster team tid ${this.team.tid} but the gun head holds $TID ${this._headTid} — combat resolves on the gun's team until a config re-push (RECALL to fix)`, 'le');
    this.moment = { kind: 'team_tid_mismatch', at: this.now(), teamTid: Number(this.team.tid), headTid: this._headTid };
  }
  _resyncDone(why) { this.log(`resync: ${why}`, 'lk'); this.resync = null; this._changed(); }

  // ---------- app lifecycle (§3.11) ----------
  resume() {
    this.log('app resumed', 'li');
    if (this.phase === 'live') {
      if (this.endT && this.now() >= this.endT) { this._endLocal('expired-while-suspended'); return; }
      // node.md §3.10: a LIVE resume RECONCILES (disarm, keep the restored pools, re-arm if alive) — the same
      // path the BLE relink takes. It must NOT be `_beginResync`: that is the retired trigger-first evidence
      // protocol, which mis-concluded "dead" and let auto-respawn heal the player on restart (bench 2026-09-04).
      // The evidence protocol survives ONLY for lobby/armed, where there is no live state to get wrong.
      //
      // ...but ONLY on evidence the webview was actually frozen. `resume()` is wired to `visibilitychange`
      // and `pageshow` (app.js), so it also fires on a notification shade, a lock-screen glance and an app
      // switch of half a second. Reconciling on those wrote `$AMMO,0,0,0,1` mid-fight — disarming the player
      // for RECONCILE_MS, and then re-armed from `frames.spawn`, which was a FULL MAGAZINE until F164: pull
      // the shade down, get your ammo back (review 2026-09-12). No gap, no write at all. A link that went down while
      // we were away needs nothing here either: `onBleConnected` runs this same reconcile on the relink.
      const gap = this._awakeAt ? this.now() - this._awakeAt : Infinity;
      if (!this.bleUp) this.log('resume: gun link down — the relink will reconcile', 'li');
      else if (gap < RESUME_GAP_MS) this.log(`resume: ${gap} ms since the last tick — the app never stopped, nothing to reconcile`, 'li');
      else this.rc.begin();
    }
    if (this.start) this.resumeSchedule();
    this._awake();   // both `visibilitychange` and `pageshow` can fire for one foreground: the second must not read the first's gap and reconcile again
    this._changed();
  }

  // ---------- status body (contracts §4) ----------
  /** Locked-gun recovery (F272), derived once for statusBody().gun_locked and state().gunRecovery:
   *  null (no lock, no recovery) | 'rearming' (a head write is out or a retry is due) | 'retry_exhausted' (budget spent)
   *  | 'power_cycle' (locked, no recovery running: the player must power-cycle).
   *  F694 (field 2026-12-06): a locked gun whose link is down while BrxLink's headset probe reads `joining` has been
   *  power-cycled already: the gun answered the probe, and the phone waits for the headset before it re-arms. That
   *  is 'rearming' (KEEP POWER ON), not 'power_cycle': four players force-closed the app on the power-cycle text in
   *  that wait. MC sees no `gun_locked` in this phase, as for any recovery that runs (statusBody). */
  _gunRecoveryPhase() {
    const r = this._gunRecovery;
    if (r) return r.nextAt == null && !r.writing ? 'retry_exhausted' : 'rearming';
    if (!this.gunLocked) return null;
    // F694: only a gun that ANSWERED `?` has restarted; a `$VERSION` timeout also reads `joining`, and a wedged gun times out
    const hj = this.headsetJoin;
    return !this.bleUp && hj && hj.state === 'joining' && hj.answered ? 'rearming' : 'power_cycle';
  }
  /** Ms to go-live while armed, clamped at zero; null outside the armed phase or without a go-live time. */
  _tMinusMs(now) { return this.phase === 'armed' && this.goLiveT ? Math.max(0, this.goLiveT - now) : null; }
  /** Ms left of the respawn delay since death, clamped at zero. The caller owns the gate (alive, deadAt, phase, timedRespawn). */
  _respawnLeftMs(now) { return Math.max(0, this.respawnDelayMs - (now - this.deadAt)); }

  statusBody(preflight = {}) {
    const now = this.now();
    const stale = this.poolStale(now);
    return {
      hp: this.hp, armor: this.armor, shield: this.shield, ammo: this.ammo, alive: this.alive, shots: this.shots,
      // A37/R2-3: which of the two the hp/armor above are. MC's pool proof judges `"gun"` ONLY.
      pool_src: this.poolSrc,
      // F208: present only while the pool is stale ('silent' | 'no_fire'), with the ms since the gun last reported it.
      ...(stale ? { pool_stale: stale.why, ...(stale.ms != null ? { pool_stale_ms: stale.ms } : {}) } : {}),
      // F264: what the NODE ITSELF then did about it, so the operator's board reads more than "stale". A phone log
      // is not loud: the node logged `no_fire` twice on 2026-09-18 and the player still stood there 94 s. `asking`
      // = a probe is out; `dead` = the gun answered health 0 and the death is booked; `alive` = the gun answered
      // above 0 and the arming was re-asserted, no revive; `no_answer` = nothing came back and the node has
      // deliberately done NOTHING. `no_answer` is the one that needs a human: FORCE RESPAWN.
      ...(this.cure ? { cure: this.cure.verdict } : {}),
      // F289: true-only while the phone still owes the write that ends spawn protection.
      ...(this._protectOwedMs() ? { protected: true } : {}),
      // During an active relink/head retry the player is already doing the right thing: KEEP POWER ON. Clear
      // MC's positive POWER-CYCLE claim until recovery either succeeds or spends its retry budget.
      ...(this.gunLocked && ['power_cycle', 'retry_exhausted'].includes(this._gunRecoveryPhase()) ? { gun_locked: true } : {}),
      // Gate: phase live (MC's board shows a deadline only in play, whatever the respawn type); state().respawnIn gates on timedRespawn instead.
      ...(this.phase === 'live' && !this.alive && this.deadAt ? { deadline_s: Math.ceil(this._respawnLeftMs(now) / 1000) } : {}),
      ...(this.battery != null ? { battery: this.battery } : {}), ...(this.fw ? { fw: this.fw } : {}),
      arm_state: this.phase, ...(this._tMinusMs(now) != null ? { t_minus_ms: this._tMinusMs(now) } : {}),
      ...(configGameByte(this.config) ? { game_byte: configGameByte(this.config) } : {}),   // X2: a fresh MC that adopts this orphan match keeps its stations on this byte
      synced: this.isSynced(), wsReason: this.wsReason || null, ...(this.matchId ? { match_id: this.matchId } : {}),
      // A36: WHICH HEAD THIS PHONE IS HOLDING, on every heartbeat. `ack_config` says which config a
      // gun took at the moment it took it; this says which one it is still on for the rest of the
      // game, which is the difference that made a whole field night of stale pushes invisible.
      ...(this.config && this.config.config_id ? { config_id: this.config.config_id } : {}),
      // Bench 2026-09-17: the gun keeps dropping the link, so MC can show one steady HEADSET OFF line
      // instead of GUN LINK LOST and HEADSET CONFIRMING in turn. Always sent, so false clears it.
      preflight: { gun_linked: this.bleUp, headset_ok: this.headsetOk(), gun_flapping: !!this.gunFlapping, ...preflight },
    };
  }

  // ---------- render snapshot ----------
  state() {
    const now = this.now();
    const lanes = this._lanesShown(now), powerup = this.pu.view(now), heavy = this.pu.heavyOnTrigger();   // each read once: `presented` below draws from the same objects
    return {
      clockSkew: now - this.wallNow(),   // ARCH-1: the engine clock minus the phone clock; the HUD reads every stamp below on `engineNow(st)`
      phase: this.phase, bleUp: this.bleUp, gunFlapping: this.gunFlapping, headsetJoin: this.headsetJoin, wsState: this.wsState, wsReason: this.wsReason || null, gun: this.gun, night: this.night,   // QA-08: the HUD reads MC's refusal reason (the chip and the READY note both asked for it and got undefined)
      nightOps: !!(this.config && this.config.night),
      player: this.player, team: this.team, teamKey: this.teamKey, teamName: this.team ? (this.team.name || TEAM_NAME[this.team.tid] || '').toUpperCase() : '',
      callsign: this.player ? this.player.display : '', playerNum: this.player ? this.player.player_num : null,
      mode: this.config ? String(this.config.mode || '').toUpperCase() : '', weapon: this.weaponName,
      lowHealth: this.alive && isLowHealth(this.hp),   // DRY-5: the one low-health rule, published once (the HUD's LOW tag, vignette and low bar read it)
      hp: this.hp, armor: this.armor, shield: this.shield, maxHp: this.maxHp, maxArmor: this.maxArmor, maxShield: this.maxShield, ammo: this.ammo, reserve: this.reserve, mag: (heavy ? heavy.charges : (this.am.ammoBySlot()[this.activeSlot] ?? this.mag)),   // A56: a held item's denominator is its charges
      // S29 shield meter (2026-09-24): a READ-ONLY view of the recharge so the phone can draw the engine's real
      // timing (the delay since `quietAt`). null in a game with no shield. It changes no rule.
      // `down` = the shield BROKE this life (a spawn at 0 has not); `paused` = `_shieldTick`'s own stand-down, when no refill runs.
      shieldRegen: this.maxShield > 0 ? { on: this.shieldRegenOn, delayMs: SHIELD_REGEN_DELAY_MS, quietAt: this._shieldQuietAt || 0,
        charging: !!this._shieldRegen, down: !!this._shieldDown, gaveUp: !!this._shieldGaveUp,
        // F349: the running recharge's clock, so the meter fills smoothly: `from` at `startedAt`, max at `fullAt`
        ...(this._shieldRegen ? { startedAt: this._shieldRegen.startedAt, from: this._shieldRegen.from, step: this._shieldRegen.step, fullAt: this._shieldRegen.fullAt } : {}),
        paused: !!this._standDown(GATE.shieldRegen) } : null,
      // Bench 2026-09-17: `heat` is the active slot's last $ALCD heat token, null until one has been seen
      // this life (a non-heat weapon never sends a non-zero one).
      heat: this.am.heatOf(this.activeSlot),
      // THE MECHANIC (`am.heatBlocksFire`): can this gun shoot right now? Trusted for HEAT_STALE_MS. Nothing on
      // the HUD reads it -- it is published for the bench (MC only ever sees `statusBody`), and pinned by engine.test.mjs.
      overheating: this.am.heatBlocksFire(),
      // THE DISPLAY (`am.overheatOnHud`): the OVERHEAT word, the overlay AND the hot heat bar, all from this one
      // field, for OVERHEAT_SHOWN_MS after the last evidence of the lockout.
      overheatShown: this.am.overheatOnHud(now),
      ventLocked: /** @type {Ammo} */ (this.am).ventLocked(),   // heat HUD: the Energy Rifle's lock, so the HUD never calls it NOT ENOUGH ENERGY
      heatEverSeen: this.am.heatedEver(this.activeSlot),
      // S42 × A44/A47/F15 (maint review 2026-09-17): the accuracy writer's own stand-down, made visible.
      // `{until, why}` while a spawn, revive, operator resync or stun write owns `$AMMO`; null once it lifts.
      // Nothing acts on it -- it exists so a bench or a log reader can see the writer standing down AND the cause.
      accHold: now < this._accHoldUntil ? { until: this._accHoldUntil, why: this._accHoldWhy } : null,
      shotCooldown: this.shotCooldown(now),
      melee: this.meleeCooldown(now),   // F665: the melee-ready icon (dim for the cooldown, one shimmer when ready)   // bench 2026-09-17: the ammo gauge's dim + ready shine
      scoreRows: this.score && Array.isArray(this.score.rows) ? this.score.rows : null,   // MC's mid-match leaderboard, for the HUD's results overlay
      loadMag: this._loadAmmo()[0], loadReserve: this._loadAmmo()[1],
      alive: this.alive, deaths: this.deaths, shots: this.shots, battery: this.battery,
      kills: this.score ? this.score.kills : null, assists: this.score ? this.score.assists : null, accuracy: this.score ? this.score.accuracy : null, scoreAt: this.scoreAt,
      lastMcMsgAt: this.lastMcMsgAt,   // F265: `hud/score.js _boardStale` freshness signal — see the field's own comment above
      // F208/F264: null, or {why: 'silent'|'no_fire', ms} / {verdict: 'asking'|'dead'|'alive'|'no_answer', at}.
      // Published for MC and the bench (`statusBody` carries `pool_stale`/`cure` too); F288 also renders
      // `no_fire` / `no_answer` on the live phone HUD so the player can bring the host the proven failure.
      poolStale: this.poolStale(now), cure: this.cure, gunLocked: !!this.gunLocked,
      spawnLost: !!(this._spawnCheck && this._spawnCheck.lost && this._spawnCheck.life === this._lifeSeq && this.alive),   // stays up until the gun answers: never silent   // F416: the HUD's GUN MAY NOT BE SPAWNED
      radioQuiet: this.radioQuiet(now),   // F416 part 2: scanwatch.js keeps the station scan shut
      gunRecovery: this._gunRecoveryPhase() === 'power_cycle' ? null : this._gunRecoveryPhase(),   // the HUD's moments.js reads null as 'power_cycle'
      respawnType: this.respawnType, respawnAuto: this.timedRespawn, killedBy: this.killedBy, downReason: this.downReason, underFire: this.alive && this.lastHitAt > 0 && (now - this.lastHitAt) < 2000, respawnIn: (!this.alive && this.deadAt && this.timedRespawn) ? Math.ceil(this._respawnLeftMs(now) / 1000) : 0,   // gate: timedRespawn (the countdown the HUD owns); statusBody().deadline_s gates on phase live
      // utility.md: the respawn station this player would use, how close it reads, and what the DOWN screen should say
      station: stationView(this._respawnStation()), respawnGate: this.respawnGate, respawnHint: this.respawnHint(now),
      // 2026-09-19 respawn profiles: `weaponArming` = ms until a timed life's trigger goes live (null once it has);
      // `shielded` = a station life's protection is showing; `downWarn` = the down-screen warning level 1..3.
      // F493: while the burst waits in the play queue, the whole delay is still to come.
      weaponArming: this._weaponArmingMs(now),   // F497: with a queued burst, the planned wait too
      shielded: !!(this._armPending && this._armPending.shield && this.alive), downWarn: this._downWarn,
      // F72: the most recent grenade/station beacon (proto-15 $HIR) — owner team + magnitude (8 hill, 6 respawn),
      // null once nobody has reported one this life. Not `station` above: that is BLE advert presence, this is IR.
      beacon: this.beacon || null,
      callout: this.callout || null,   // S57: {kind: 'kill_confirmed'|'enemy_down'|'teammate_down', name, team, at, by?, victim?} — `victim` arrives with the paired DOWN word — cleared in tick() above; `by` = the killer a DOWN_BY word named (QA-05)
      hillCallout: this.hillCallout || null,
      // docs/announcer.md "The three lanes": {hero: {id, t0, kills: [{victim, team, medals, src, at}], lastAt}, heroUntil,
      // obj: {lead?, hill?: {id, kind, text?, src, at}}, feed: [{id, kind, alert?, name?, team?, by?, text?, sub?, color?, src, at}]}
      // `id` is unique per item (`_laneSeq`), the HUD's key: two items can share a ms
      lanes,
      // #5: what the HUD draws, through the one presentation gate (`show`, `PRESENT`): {lanes, card, callout, hillCallout,
      // hint, puLost}, each null when its channel draws nothing (a down player gets no HUD alerts; ITEM LOST is the DOWN screen's)
      presented: this._presented(lanes, powerup, now),
      switchCard: this._switchCardUp(now),   // F400 final: the switch card's clock; the HUD reads it as the `switch`/`switched` takeover (`presented.takeover`)
      announcer: this._ann.view(now),   // docs/announcer.md: {kind, at, ms, queued: [kind…]}: what is on air and what waits (null when idle)
      // A56 (docs/spec/powerups.md): null unless the config carries powerup items. `powerup` = {hint, held, overshield};
      // `powerupSpawn` = {name, color, at} for the "<ITEM> AVAILABLE" card; `powerupGrant` = {name, color, kind, at, replaced?};
      // `powerupSwap` = {name, color, replaced, at} for the swap card. The two cards are set by the announcer queue (docs/announcer.md).
      powerup, puLost: this.puLost || null, powerupSpawn: this.pu.spawnCard || null, powerupGrant: this.pu.grant || null, powerupSwap: this.pu.swapCard || null,
      // A56 claim: {station, claiming, ready, progress} while this phone stands in range of an item that is there. app.js
      // turns it into the player advert's `claiming` / `claim_ready` bits with the station id in `value`.
      powerupClaim: this.pu.claimView(now),   // QA-05: {kind: 'hill_captured'|'hill_lost', at}, the transition `hl.say` just announced; presentation only, cleared in tick()
      // The control point as the hill logic reads it: {owner (2 = neutral), at, from_neutral}, null once
      // presence has expired (>= 2 missed beacons). Two sources write it, never both in one game: a
      // grenade's IR beacon (derived from `beacon` above), or a phone CONTROL POINT's BLE advert, which adds
      // `source: 'station'`, `site`, `progress` 0-100, `holding`, `contested`, `rising`/`falling` and
      // `onPoint` (K1, utility.md §5). A reader that only knows `owner` behaves identically on both.
      hill: this.hill || null,
      // F666 (Domination's row of hills): every control point, heard or remembered, sorted by id (hill.js `hillsView`)
      hills: this.hl.hillsView(this.now()),
      // The possession CLOCK (`mc/API.md`'s `possession` fact): per point, per team, cumulative ms owned as
      // THIS node observed it, plus how long it could hear the point at all. Worth having in `state()` even
      // before the wire carries it — a person can read the number off a phone at the end of a match.
      possession: this._holdMatch == null || this._holdMatch === this.matchId ? { by_site: this.hold, observed_ms: this.observed, source: this._holdSource || null } : { by_site: {}, observed_ms: {}, source: null },   // T2 r1
      tMinusMs: this._tMinusMs(now),
      clockMs: this.endT ? Math.max(0, this.endT - now) : (this.timeLimitMs || 0),
      ready: !!this.ready, tutorial: this.tutorial, tutorialWeapon: this.tutorialWeapon,
      tryoutArming: !!this.tryoutArming,   // F147: true between a try-out weapon write and the gun's own confirming ammo report
      tryoutUnconfirmed: this.tryoutUnconfirmed,   // polish-loop pass 3: {tab, kind} | null — the last arm settled with no confirming report — honest, not a real ✓, and identified so it never bleeds onto an unrelated row

      // follows the LIVE slot, not always the primary (field 2026-08-30)
      weaponId: heavy ? heavy.weapon_id : (() => { const ws = this.player && this.player.loadout && this.player.loadout.weapons; const w = ws && (ws[this.activeSlot] || ws[0]); return w ? w.weapon_id : null; })(),
      // A48 (merge 2026-09-17): the catalogue now names the weapon's class and, for a charge weapon, what one
      // full charge costs. Both go to the HUD so it stops guessing either from the weapon id. Null when the
      // bundle is pre-A48 or the id is not in the catalogue -- the HUD keeps a named fallback for that.
      // `caution` is NOT here: the loadout card (hud.js) and MC's Kit/Catalog already read it off the
      // catalogue row directly, so a copy on the live state would be a second source of the same string.
      ...(row => ({
        weaponClass: row && row.weapon_class ? String(row.weapon_class) : null,   // `weapon_class` is the WIRE name (contracts §3 Weapon / WeaponView); weapons.json's own key is `class`
        roundsPerCharge: row && row.rounds_per_charge != null ? +row.rounds_per_charge : null,
      }))(this.weaponRow(this._activeWeaponId())),
      resync: this.resync ? { step: this.resync.step, prompt: this.resync.prompt } : null,
      reconciling: this.rc.active,
      stunned: this.stunned ? { until: this.stunned.until, leftMs: Math.max(0, this.stunned.until - now) } : null,
      emp: this._empView(now),   // the EMP perk's chip: {ready, leftMs, cooldownMs}, or null without the perk
      // S16: the poison pill's input. `by` names the applier, who gets the kill if a tick finishes the player.
      poison: this.poison ? { leftMs: Math.max(0, this.poison.until - now), durMs: this.poison.durMs, perTick: this.poison.per, tickMs: this.poison.tickMs, ticks: this.poison.ticks,
        by: { num: this.poison.by.num, team: this.poison.by.team, name: this.nameOf(this.poison.by.num), teamKey: TEAM_KEY[this.poison.by.team] || null } } : null,
      aim: this._aimView(now),   // S53/S55: why accuracy is held down ({reason, acc, leftMs}), or null   // F15: the HUD's STUNNED takeover reads this
      // read ONCE: two calls could straddle the expiry and disagree (switching:true, switchingMs:null)
      ...(ms => ({ switching: ms != null, switchingMs: ms }))(this.am.switchingMs()),
      switchWindowMs: this.switchWindowMs(), lastSwitchMs: this.am.lastSwitchMs, activeSlot: this.activeSlot,
      swapWindowMs: this.am.switching ? this.am.swapWindowMs() : null,   // the open swap's own window: the SWITCHING bar fills over it
      switchFrom: this.am.swapFrom, switchTo: this.am.swapTo,
      // F123: `reloading` is no longer a timer's opinion — it runs until the GUN's ammo says the reload is
      // done (or stopped). `reloadOverrun` is true once the nominal time has passed and the magazine still
      // has not come back (normal on hardware: F27 measures handle-to-refill at ~1.25x the catalog figure).
      // `reloadOutcome` is the last takeover's verdict, and `ok:false` is the F123 symptom made visible.
      // The four move together: between the deadline and the tick that books the timeout `am.reloading` is
      // still set while `reloadingMs()` is already null, and a reader saw `reloading:false` beside a live
      // total and gain. `ms == null` is the single gate for all of them.
      ...((ms, hold) => ({ reloading: ms != null, reloadMs: ms, reloadTotalMs: ms != null ? this.am.reloading.ms : null,
                   // BOLT: the small cue under the ammo block (hud/live.js), only under the slot it is about (review: a bolt pull
                   // inside an ALT swap reloads the old slot while the HUD has moved on)
                   bolt: ms != null && !!this.am.reloading.bolt && this.am.reloading.slot === this.activeSlot,
                   // WHICH takeover this is. The HUD latches `reloadOverrun` for the life of one reload, and
                   // without an identity it could not tell a second reload from the first: a $ALCD (fired) and
                   // a $BUT,2,1 in ONE BLE batch end and re-open the takeover between two renders, and the new
                   // one opened already pulsing on the old one's latch (review 2026-09-12).
                   // bench 2026-11-14: one card for a whole chain. Follow-up 3: the same card while the end bind waits for the gun
                   reloadAt: (r => (ms != null && r ? (r.t0 ?? r.at) : hold))(this.am.reloading),
                   reloadOverrun: ms != null ? ms > this.am.reloading.ms : hold != null,   // the wait has no known end: no countdown
                   reloadGained: ms != null ? Math.max(0, this.am.reloading.mag - this.am.reloading.from) : null }))(this.am.reloadingMs(), this.am.reloadHoldAt()),
      reloadOutcome: this.am.reloadOutcome,
      // F277 (field 2026-10-17): a reload that timed out with no gain is said on the ammo block for RELOAD_FAILED_SHOW_MS
      // review: only on the slot it was about, and a shot since retires it (the player has moved on)
      reloadFailed: (o => !!(o && !o.ok && o.why === 'timeout' && this.alive && !this.am.reloading && now - o.at < RELOAD_FAILED_SHOW_MS
        && o.slot === this.activeSlot && o.lastFired == null && !(this.am.lastShot && this.am.lastShot.at > o.at)))(this.am.reloadOutcome),
      // F542: the lever reloaded the slot that fired last, not the weapon in hand; PULL THE TRIGGER, THEN RELOAD on the ammo block
      fireFirst: this.am.fireFirstShown(now),
      held: this.heldMs(), lastButton: this.lastButton,
      hits: this.score ? this.score.hits : null,
      board: (() => { const s = this.config && this.config.scoring; const b = this.score ? this.score.board : null; const killScored = !!(s && (s.win_by == null || s.win_by === '' || s.win_by === 'kills')); return !killScored && b && typeof b === 'object' ? { ...b, cap: null } : b; })(),
      fragLimit: (() => { const s = this.config && this.config.scoring; return s && (s.win_by == null || s.win_by === '' || s.win_by === 'kills') ? s.frag_limit : null; })(),
      lives: (this.config && this.config.respawn && this.config.respawn.lives != null) ? Math.max(0, this.config.respawn.lives - this.deaths) : null,
      // A24: the pushed result and WHERE WE ARE IN WAITING FOR IT. `resultWait` is 'in' | 'pending' | 'unreached';
      // none of the three is an outcome, and there is deliberately no fourth value the HUD could read as "lost".
      result: this.result, resultAt: this.resultAt, resultWait: this.resultWait(now), endedAt: this.endedAt,
      moment: this.moment, card: this.card || null, ended: this.ended, endAck: this.endAck, matchId: this.matchId, synced: this.isSynced(), headEcho: this.headEcho, configRefused: !!this.configRefused,
      rejoin: !!(this.start && !this.bleUp && this.phase === 'idle'), pendingTeardown: this.pendingTeardown,
      // A10 self-serve kitting
      catalog: this.catalog, policy: this.policy, loadout: this.loadoutView(), browsing: this.browsing, loadoutAck: this.loadoutAck, pendingPick: this.pendingPick,
      canPickPrimary: this.canPick('primary'), canPickSecondary: this.canPick('secondary'), canPickPerk: this.canPick('perk'), tryoutSeen: this.tryoutSeen,
      voices: this.voiceList(), voice: this.shownVoice(), voicePending: !!this.pendingVoice, voiceAck: this.voiceAck, canPickVoice: this.canPickVoice(),
      game: this.game, kitOpen: this.kitOpen(), briefSeen: this.briefSeen, kitLocked: this.kitLocked,
      standby: !!this.standby,   // T2-B item 2: benched — the HUD shows SITTING OUT instead of the kit/lobby screen
      // S56 "what hit me": this life's damage taken/dealt breakdown, and the one just finished (kept until
      // the NEXT death). Each is `{taken, dealt, takenTotal, dealtTotal, dealtPartial}`; `taken`/`dealt` rows
      // are sorted by `dmg` descending. `dealtPartial` is true while MC's best-effort relay could still be
      // catching up (the link has dropped this life, or -- for `lastLife` only -- death was under 2 s ago).
      life: this._ledgerSnapshot(this._life, false),
      lastLife: this._lastLife ? this._ledgerSnapshot(this._lastLife, true) : null,
    };
  }
}
