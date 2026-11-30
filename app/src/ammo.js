import { isEnergyClass } from './weaponclass.js';
import { RELOAD_NAG_FIRST, RELOAD_NAG_EVERY } from './transport/contract.gen.js';   // seams review 2026-10-10 #3: the engine tunables, one copy shared with the bench stage (mcp/brx_mcp/mc/types.py)
// ammo.js -- the gun's AMMUNITION as the node keeps it: the magazine account, the counts per weapon slot, the ammo
// block the HUD shows, the heat lockout, the reload takeover, the RELOAD nag and the ALT swap (F259, F164, F394, pl4,
// F123, F379).
//
// Why a module: the magazine had no single interface. The account (`_shotAcct`), the last counts per slot
// (`_prevAmmo`/`_prevReserve`), the echo window and the HUD's ammo block were engine fields, read raw by the spawn,
// the revive, the stun, the reconcile, the operator RESYNC GUN, the F416 spawn check and the powerup module. Now one
// class owns them; the engine holds one instance (`engine.am`), calls its entry points and asks it by name.
//
// PUBLIC SURFACE
//   TRIGGER_NO_FIRE_MS · ACC_ECHO_MS · OVERHEAT_CAP_MS · HEAT_STALE_MS · OVERHEAT_SHOWN_MS · ENERGY_REFILL_MAX_MS · ENERGY_REFILL_LAG_MS
//   Ammo(host)
//     account     acctLive(slot, now) · acctOutstanding(slot, now) · acctEchoing(slot, now) · pressedRounds(slot) ·
//                 acctWrote(slot, mag, res, weap, resetMag) · acctWroteRows(frames, skip, weap) · restampEchoes(frames, gens) · echoGens(frames) · echoUntils(frames, gens) · restoreEchoes(before, gens) · acctPress() · acctAmmo(slot, mag, prev)
//     counts      liveAmmo() · spawnAmmo() · ammoBySlot() · lastMag(slot) · setPrev(slot, mag, res) · setMag(slot, mag) · saved() · restore(saved) ·
//                 forgetCounts()
//     the HUD     publish(slot, mag, reserve) · showSlot(slot) · forgetShown()
//     heat        noteHeat(slot, heat) · heatVents(slot) · ventLocked() · heatNow() · heatCools(slot) · leverVents(now) · heatLockFrame(slot, heat, prev, mag) · heatLockPress() · heatBlocksFire(now) ·
//                 overheatOnHud(now) · heatOf(slot) · heatedEver(slot) · forgetHeat() · heatSaved() · heatRestore(h)
//     reload      reloadPulled({lever}) · reloadReleased(now) · softWake(r) · reloadDeadline() · endReload(why) · reloadTick(now) ·
//                 reloadingMs() · reloadOpen · dropReload()
//     gun lever   noteGunLever() · leverPart(part) · leverUndoNote(now) · leverWaitNote(now) · endLever(part) · leverUndoGain(slot, mag) ·
//                 gunReloadHolds(now) · waitForGunReload(due) · gunReloadEnded(why) · bindWhenGunReady(slot, why)
//     a report    onAmmo(mag, reserve, slot, heat, lcd) · dryPull() · endDrySpell()
//     ALT         altPressed() · switchTick(now) · bindIfDue(now) · bindWake(due) · reloadHoldAt() · switchingMs() · switchWindowMs() · altCycle() · nextAltSlot() ·
//                 swapOpen · altSwap() · swapFrom · swapTo · setSwitching(card) · cancelSwap() · swapWindowMs() ·
//                 equipped(slot, mag, res)
//     state       acct · prevAmmo · prevReserve · magBySlot · heatBySlot · heatAt · everHeated · heatLock · ventLock · ventLockAt · reloading ·
//                 reloadOutcome · switching · lastLoadout · bindDue · gunLever · lastSwitchMs · dryPulls · lastShot · lastSwing (read them;
//                 change them through the methods above)
//
// HOST INTERFACE (engine.js `ammoHost`; every member looks the engine up at call time)
//   services    now() · log(line, cls) · changed() · event(kind) · fireIntervalMs(slot) · recoilStep(n) · recoilArm(why) ·
//               reloadGlance() · delay(ms, fn) (the engine's timer: a swap's bind and a phone reload's write go out when due)
//   lookups     weaponRow(id) · perkRow(id) · perkEffects(id) · slotCount() · easyReload() · altReloads() · switchWindowMs() (the Engine's public
//               `switchWindowMs`, which asks this module back: the swap's own clock reads it there, so a test that
//               stubs the Engine's window is still honoured)
//   read-only   activeSlot · frames · phase · alive · tutorial · resync · stunned · player · ammo · mag · reserve ·
//               lifeSeq · pulledLife (the life of the last trigger pull: ALT needs a pull since the spawn) ·
//               rc (the Reconcile instance: disarmed) · pu (the PlayerPowerups instance: onAltPressed · onAssumedSwap ·
//               onConfirmedSwap · isHeldSlot · repairUnpulled · lostEquip · onAmmo · repairLostEquip) ·
//               recoil (the engine's live accuracy model, or null)
//   writes      setAmmo(ammo, mag) · setReserve(reserve)   the ammo block's numbers (`engine.ammo`, `.mag`, `.reserve`)
//               setActiveSlot(slot)                       the trigger slot (`engine.activeSlot`)
//               setMoment(moment)                         the HUD moment (`engine.moment`)
//               clearPull()                               a phone equip retires the last trigger pull (`engine._pull`)
//   the engine's side of one report (`onAmmo`), each one engine method:
//               tryoutAmmo(slot, mag)                     F147: a try-out weapon write's confirming report
//               roundsLeft(slot, prev, mag)               F209 first shot, the pl4 act counter, the match and life `shots`
//               resyncAmmo(prev, mag)                     §3.10 resync evidence

/** F208: a trigger press on a live, loaded gun gets its `$ALCD` inside ~5 ms (2026-08-26 burst rifle capture).
 *  With no pool report 1500 ms after the press, the pull went unanswered (the same window resync uses). */
export const TRIGGER_NO_FIRE_MS = 1500;
// Tony 2026-11-08: the phone owns the weapon swap. ALT is unbound on the gun (`$BMAP,1,98`), and the phone binds the trigger
// to a slot with `$BMAP,0,<slot>` (bench 2026-11-08, bm1-3: 0 fired the AR, 1 the USP-S, with no ALT). A round from a slot the
// phone did not bind is re-bound at most this often, so a full-auto burst does not flood the link.
export const REBIND_MIN_GAP_MS = 500;
// F259 (bench 2026-09-18): how long the node owns a slot's magazine after it writes one, when the gun has
// not yet echoed the number back. A `$WEAP` + `$AMMO` pair makes the gun send `$ALCD <clip>` then
// `$ALCD <n>`, and that second frame is a decrement of `clip - n` that is NOT fire. The window normally
// closes on the gun reporting `n` (one round trip: the bench measured a write landing in 30-90 ms), so this
// is only the backstop for a write the gun never answers.
//
// Polish review 2026-09-18: it was 400 ms, and BELOW ACC_VERIFY_GRACE_MS on the reasoning that the window
// must not outlive the verify judging the same write. That coupling was wrong -- the verify judges the two
// ACCURACY tokens, this window judges the MAGAZINE, and they are different facts about one write -- and the
// deadline reinstated the whole 2026-09-18 oscillation on any link slower than itself: the `$WEAP` reset
// frame then arrives after the window has lapsed, lands on the ordinary path as a magazine RISE (the HUD
// jumps to the clip, the reload takeover is fed), and the restore behind it books the synthetic drop as a
// burst. The window now closes on the VALUE -- `acctAmmo` shuts it the moment the gun reports the number
// the node wrote -- so on a working link it lasts one round trip and this number is never reached. It is
// only the horizon past which the node stops waiting for a write the gun never answers.
//
// ⚠ It is a DIAL, and the only number here with no measurement behind it. What it trades: while the window
// is open the node shows its own account instead of the gun, and a round that leaves inside it is not
// booked into `shots`, because its `$ALCD` still reads above what we wrote and cannot be told from the
// reset (F266). 700 ms covers a link seven times slower than anything the bench has seen (30-90 ms) and
// costs about seven rounds of a 100 ms weapon in the worst case.
//
// 700 rather than 1200: a gun can stop talking ENTIRELY. One went silent for 100 s mid-match with its ammo
// frozen at 32 while the node went on reporting the last pools it had heard, so "the gun never answers" is
// neither hypothetical nor rare. When the node is blind it should admit it sooner, and every millisecond of
// horizon is a millisecond the HUD shows an account instead of the gun. Sitting just under
// TRIGGER_NO_FIRE_MS would have been a coincidence, not a reason.
export const ACC_ECHO_MS = 700;
/** F665: a slot-4 `$ALCD` counts as a melee swing only this soon after a melee press. The game 2026-11-01 logs measured
 *  3 to 18 ms; the margin covers a slow BLE notify without taking a spawn row's read-back for a swing. */
export const MELEE_PRESS_MS = 300;
// F570 review: a write still on the link holds its echo windows at most this long, so a promise that never settles cannot hold
// one for ever (a head is about 30 frames, a few seconds); `restampEchoes` closes it ACC_ECHO_MS after the write lands.
export const ECHO_HOLD_MAX_MS = 8000;
// Bench 2026-09-17 (Tony): weapon heat ($ALCD token 5) rises while firing a heat weapon, and the gun will not
// fire once it reaches the lockout line. Below it, heat is build-up, not a fault; the HUD shows the level either
// way, but only calls it OVERHEAT at or past this line. pl4 (brx-weapons bench, same day): the line is 99, not
// "above 100". The Charge Rifle (about +8 a shot) stopped at about 103-108 and locked for ~4.8 s; the Energy
// Rifle (about +3 a shot) stopped firing AT 99, never above 100, and locked for 10-23 s. `heat >= 99` holds
// both; the old `> 100` never saw the Energy Rifle's lockout at all.
export const HEAT_LOCKOUT = 99;
// ---- the three heat windows move together (maint review 2026-09-17) --------------------------------
// OVERHEAT_SHOWN_MS < HEAT_STALE_MS < OVERHEAT_CAP_MS, and engine.test.mjs asserts that order.
//   OVERHEAT_SHOWN_MS  the DISPLAY window: how long the HUD keeps the word and the bar hot after the last
//                      evidence of the lockout (`overheatOnHud`).
//   HEAT_STALE_MS      the MECHANIC's window: how long a heat reading is still trusted to mean "this gun
//                      cannot fire" (`heatBlocksFire`), which exempts a dry pull from `no_fire`.
//   OVERHEAT_CAP_MS    the hard ceiling on the display window, so the word can never sit for a whole life.
// The display must clear BEFORE the mechanic's trust lapses (the lockout itself ends long before a player
// stops trying), and the cap must sit above both or it would cut the other two short.
// ----------------------------------------------------------------------------------------------------
// pl4: the longest OVERHEAT can stay up after the lockout's first reading, whatever else is seen. Above the
// longest measured lockout (Energy Rifle, 23 s) with margin, so the word can never stick for a whole life.
export const OVERHEAT_CAP_MS = 30000;
// Review 2026-09-17: a locked-out weapon sends NO $ALCD while it cools (bench match 592e444eff: "10 pulls,
// no $ALCD"), so a heat reading above HEAT_LOCKOUT can sit unrefreshed forever once the player stops
// pulling the trigger -- OVERHEAT would stick and `no_fire` would never take over from it. The bench-measured
// lockout hold is ~4.8 s and heat decays ~30/unit-per-s once it starts cooling, so the mechanic itself clears
// in a few seconds -- but the field capture pinned in pool-stale.test.mjs (the 02dd94 log) shows a player
// dry-firing a LOCKED weapon for ten pulls (~2 s cadence, ~20 s) before giving up, and the exemption must
// hold for every one of those pulls or the old false-positive "gun not firing" report comes straight back.
// HEAT_STALE_MS sits above that real window with margin, so a genuine lockout (or a player still trying it)
// is never cleared early, and only a reading old enough to be certainly abandoned counts as untrustworthy.
export const HEAT_STALE_MS = 25000;
/** Bench 2026-11-14 (brx2, emulator): the gun's one heat value cools about 33 a second while it is not locked. Per ms. */
export const HEAT_COOL_PER_MS = 0.033;
/** Polish r4 (brx2's emulator 2026-11-15): the Energy Rifle's lock starts at a reading of 100 or more (101 seen; rounds still fired
 *  at 99). Its latch (`ventLock`) engages there, and ends only at a reading of 0 or a round fired (a part vent to 66 or 31 fires
 *  nothing). HEAT_LOCKOUT stays 99 for the other heat weapons. */
export const VENT_LOCK_AT = 100;
// pl3 (2026-09-17): HEAT_STALE_MS above is for `no_fire` only. It must outlast a player who dry-fires a locked
// weapon for ~20 s. The HUD's OVERHEAT word must not: the lockout itself ends long before that. The reading that
// tips a weapon over the line arrives with the shot that caused it. The bench-measured lockout holds ~4.8 s,
// and at ~30/s of decay a reading near 106 falls back under the line in well under a second after that. So a
// lockout is over about 5 s after its last reading, and 6 s keeps the word up for the whole lockout with ~1 s of margin.
// pl4: the window runs from the last EVIDENCE of the lockout, not only the last reading: a reading at or past the
// line, or a trigger press that got no shot (the Energy Rifle locks for up to 23 s and sends no $ALCD while it
// does). A shot or a reading below the line ends it at once; OVERHEAT_CAP_MS bounds it.
export const OVERHEAT_SHOWN_MS = 6000;
const RELOAD_GRACE_MS = 600;     // a reload the gun never echoed still clears the takeover this long after reload_s
// F27 (HANDOFF): handle-pull -> mag-refill on HARDWARE runs consistently LONGER than the catalog
// `reload_ms` — AR 1701 vs 1400, burst 2160 vs 1700, charge 3220 vs 2500, i.e. ~1.22-1.29x. A flat
// 600 ms grace covers the first two and misses the charge rifle by 120 ms, which would end the takeover
// on the frame BEFORE the gun's own echo and book a real reload as failed. The ceiling is therefore
// proportional as well as flat, and `_reloadDeadline` takes the larger of the two.
const RELOAD_OVERRUN = 0.5;
/** Review 2026-11-06: the gun's own refill lands at most this many times the catalogue reload (F27 above: 1.22 to 1.29). */
const GUN_RELOAD_MAX_X = 1.3;      // ...and half the nominal reload on top, which clears every measured overrun
/** pl4 (bench 2026-09-17, Energy Rifle): an energy weapon refills on a HOLD of the lever, the whole cell in one
 *  step, 3.5-3.9 s after the pull starts (catalogue 2400 ms: 2400 + max(600, 1200) = 3600 ms missed the slow
 *  end). An energy weapon's watchdog waits at least this long from the pull, plus RELOAD_GRACE_MS.
 *  F500 (bench 2026-10-16, timed from the lever press): a tap refills as a hold does, at reload_ms + 0.5-0.6 s
 *  (Energy Rifle 3.03 s, Plasma Sniper 2.49 s, Rail Gun 3.03 s). The floor stays: it only books a failed recharge
 *  later, and pl4's 3.9 s slow end is not yet disproved. */
export const ENERGY_REFILL_MAX_MS = 3900;
/** F669 (bench F500: Energy Rifle 3.03 s on a 2.4 s reload; brx2's emulator about 3.0 s): the gun's own energy refill lands
 *  this long after the catalogue reload, so the RELOADING countdown of a gun reload books it too. A phone reload is not. */
export const ENERGY_REFILL_LAG_MS = 600;
/** How long the gun's own reload of a slot can run before its refill lands, so how long it ignores ALT: up to GUN_RELOAD_MAX_X
 *  times the nominal reload (F27), and an energy recharge up to ENERGY_REFILL_MAX_MS plus the grace (pl4). PURE. */
function gunHoldMs(ms, energy) { return Math.max(Math.round(ms * GUN_RELOAD_MAX_X), energy ? ENERGY_REFILL_MAX_MS + RELOAD_GRACE_MS : 0); }
// Field 2026-10-17 (F542 cause 2): an old-slot round this long after ALT is no longer one that was in flight at the press.
// A desk bound, not a bench figure: BLE delivers a notification well inside it (bench row in reviews-2026-10-17/bench.md).
const ALT_LATE_ROUND_MS = 250;
// E10 review: a rise on the other slot this soon after a lever pull is that pull's reload (the F542 hint below).
const GUN_WAS_LEVER_MS = 6000;
const FIRE_FIRST_SHOW_MS = 3000;   // F542: how long the ammo block says PULL THE TRIGGER, THEN RELOAD (as RELOAD DID NOT TAKE)
const SWITCH_MAX_MS = 850;       // the stock $WEAP tok15 (bench 2026-09-04: 850 ms, linear, no floor) — a fallback; the bundle carries the real value in frames.swap_ms

export class Ammo {
  /** @param {any} host the engine's side (engine.js `ammoHost`) */
  constructor(host) {
    this.host = host;
    /** @type {any} per weapon slot, the node's OWN magazine account: {mag, fired, at, res, echoUntil, echoExpect, echoPending, echoStale, echoLastWeap, echoLastReset} */
    this.acct = {};
    /** @type {any} per weapon slot ($ALCD token 3): the last magazine seen */
    this.prevAmmo = {};
    /** @type {any} per weapon slot: the last reserve seen ($ALCD token 4); the stun restore needs the LIVE pair, not the frame's (F15/F87) */
    this.prevReserve = {};
    /** @type {any} per weapon slot: the biggest magazine shown this life, the ammo block's denominator when the bundle has none */
    this.magBySlot = {};
    // Bench 2026-09-17: $ALCD token 5 is weapon heat (protocol.py `parse_alcd`), non-zero only on an
    // overheat weapon (§7j). Read straight off the wire, per slot -- no synthetic decay or reload-clear
    // here, because the gun's own next $ALCD already reports the true post-reload/post-cooldown value.
    // OVERHEATING is heat >= HEAT_LOCKOUT (pl4: 99; the charge rifle read 106 mid-lockout, 0 cool;
    // mcp/brx_mcp/protocol.py's own `overheating: bool(heat)` is untested between 1-99 and would light
    // up on the very first rising frame of ordinary fire, which is not what "OVERHEAT" means on the bench).
    this.heatBySlot = {};
    this.heatLock = null;   // pl4: {slot, at, lastAt} from the first reading at or past HEAT_LOCKOUT; see `overheatOnHud`
    // Polish r1 (brx4; bench SR8): the slot whose Energy Rifle lock is on. It holds below HEAT_LOCKOUT: a lever press vents
    // 100 to 65, and the gun still will not fire at 65. A reading of 0 or a round fired ends it (`noteHeat`, `heatLockFrame`).
    /** @type {number | null} */ this.ventLock = null;
    this.ventLockAt = 0;    // heat HUD (SR8 on 0.4.43): when `ventLock` engaged, so `overheatOnHud` keeps OVERHEAT_CAP_MS on it
    // Per slot, the `now()` of the last heat token recorded -- lets `heatBlocksFire()` treat a reading as
    // stale once nothing has refreshed it for HEAT_STALE_MS (review 2026-09-17: see the constant's comment).
    this.heatAt = {};
    // Per slot, true once that slot has reported heat > 0 this life -- the HUD's heat bar exists only for a
    // weapon that actually heats (a bullet weapon's $ALCD always carries heat 0, which is a real "no heat",
    // not "unknown"; reading `heatBySlot[slot] != null` alone would show the bar on every weapon after its
    // first shot).
    this.everHeated = {};
    // {at, ms, slot, from, cap, mag, lastGainAt} from the reload-handle pull ($BUT,2) until the gun's OWN
    // $ALCD says the mag came back (review 2026-09-03 #15; reconciled against real ammo for F123).
    this.reloading = null;
    this.reloadOutcome = null;     // F123: how the LAST takeover ended — {ok, filled, from, to, cap, gained, slot, ms, why, at}; null before the first reload of a life
    this.switching = null;          // {at, from, to, ms} while an ALT swap shows SWITCHING (field 2026-08-30), or a pickup's card
    this.lastSwitchMs = null;       // measured duration of the last completed swap
    this.lastLoadout = 0;             // the loadout slot (0 or 1) the phone last put on the trigger: ALT from a heavy goes to the other
    this.bindDue = null;              // {slot, at, life}: the trigger is held (`$BMAP,0,98`) until `switchTick` binds `slot` at `at`
    this.rebindAt = 0;                // when the phone last re-bound the trigger after a round from an unbound slot
    this.rebound = null;              // bench 2026-11-29: {life, bound, fired} of that re-bind, until the bound slot fires
    this.dryPulls = 0;              // the RELOAD nag: trigger pulls into an empty magazine this dry spell (the RELOAD nag's counter)
    // Bench 2026-09-17: the last round that left a weapon slot, {slot, at, ms, life}, where `ms` is that slot's
    // `$WEAP` token 14 from the head (null when the head carries no full frame). Display only: the HUD cue.
    this.lastShot = null;
    // F665: the last melee swing, {at, ms, life}, where `ms` is the melee slot's `$WEAP` token 14 (the gun refuses a
    // second swing inside it). Display only: the HUD's melee-ready icon.
    this.lastSwing = null;
    this.leverAt = null;            // E10: the last lever pull while live and alive, refused or not
    this.fireFirst = null;          // F542: {slot, at, life} of the last lever the gun spent on the LAST-FIRED slot (the HUD hint)
    // What the phone noted at a lever about the gun's own reload (`noteGunLever`): {life, undo, wait}, each half ended on its own
    // (`endLever`). undo (Tony 2026-11-08): {bound, snap, until, energy}, the counts of the slot not in hand, so a gun refill of
    // it is put back. wait (bench 2026-11-29, step 25): {slot, bound, until, chain, cap, shellMs, leverHeld, capUntil, owed}
    // while the gun's own reload may run, so a bind to another slot waits.
    this.gunLever = null;
    this.lastDry = null;            // {slot, at, life}: the last dry pull, which moves the slot the gun's lever reloads (`leverWaitNote`)
  }

  // ---- state resets ----
  /** A new life or a new head: no slot has reported yet, and the trigger is back on slot 0 (engine.js sets `activeSlot`).
   *  Bug 3a: an echo window still open is KEPT (its count and expected number only). The gun is still reading back a
   *  write the node made before this point, such as the head's `$WEAP` rows when the start follows the config at once,
   *  and that echo landing after the spawn must be bookkeeping too, or it moves the trigger. */
  forgetCounts() {
    const now = this.host.now(), open = {};
    for (const [slot, a] of Object.entries(this.acct)) {
      if (a && a.echoPending > 0 && now < a.echoUntil) open[slot] = { mag: a.mag, fired: 0, at: 0, res: a.res, echoUntil: a.echoUntil, echoExpect: a.echoExpect, echoPending: a.echoPending, echoWeap: !!a.echoWeap, echoStale: a.echoStale ? a.echoStale.map(e => ({ ...e })) : null, echoLastWeap: !!a.echoLastWeap, echoLastReset: a.echoLastReset != null ? a.echoLastReset : null };
    }
    this.prevAmmo = {}; this.prevReserve = {}; this.acct = open; this.lastLoadout = 0; this.bindDue = null;
  }
  /** A new match: config echoes carry `$WEAP` clip caps, not spawn mags, so no old denominator survives, and no old
   *  shot-ready cue. */
  forgetShown() { this.magBySlot = {}; this.lastShot = null; this.lastSwing = null; }
  /** F665: a melee swing is its own `$ALCD` on slot 4, 3 to 18 ms after the press of the button the head binds to melee
   *  (game 2026-11-01 logs: `$BUT,8,1` then `$ALCD,1,100,4,0,0`, 13 of 13 presses). The magazine reads 1 before and after,
   *  so the count proves nothing; the press does. Without a press in MELEE_PRESS_MS the frame is our own write read
   *  back (a spawn row, a late echo of the head), never a swing. The time is THIS frame, the gun's report of the swing,
   *  so the HUD's ready moment can only be late, never early. */
  _meleeSwing(slot, lcd) {
    if (slot !== 4 || lcd || this.host.phase !== 'live' || !this.host.alive) return;
    const now = this.host.now(), press = this.host.meleePressAt;
    if (press == null || now - press > MELEE_PRESS_MS) return;
    this.lastSwing = { at: now, ms: this.host.fireIntervalMs(4), life: this.host.lifeSeq };
  }
  /** What a slot holds now, after a write the node made (the reconcile re-arm, a powerup equip, a self-hit revive). A
   *  `res` left undefined keeps the slot's last reserve. */
  /** A disarm (`$AMMO,<slot>,0,0` from a stun or a reconcile) left these slots at 0 on the gun, outside the account. */
  noteDisarm(slots) { this.disarmNote = this.disarmNote || {}; for (const sl of slots) this.disarmNote[+sl] = 0; }
  setPrev(slot, mag, res) { this.prevAmmo[slot] = mag; this.prevReserve[slot] = res; }   // the magazine alone is `setMag`
  setMag(slot, mag) { this.prevAmmo[slot] = mag; }   // the magazine only (the reconcile re-arm of a held heavy)
  /** The slot's last magazine seen, or null before one (F147: a try-out's baseline). PURE. */
  lastMag(slot) { return this.prevAmmo[slot] != null ? this.prevAmmo[slot] : null; }
  /** F416 round 2: the rounds the trigger has asked for on `slot` that may still come back (0 once the press expires). */
  pressedRounds(slot) { const a = this.acct[slot]; return this.acctOutstanding(slot) && a ? a.fired : 0; }
  /** A new life, a death or the match end: no takeover follows the player, and no verdict from the last one. */
  dropReload() { this.reloading = null; this.reloadOutcome = null; this.gunLever = null; }   // a death or a new life ends the gun's reload too
  /** A loaded pull, a new life: the RELOAD nag's dry spell is over. */
  endDrySpell() { this.dryPulls = 0; }
  /** A new life: no slot has a heat reading or a lockout. */
  forgetHeat() { this.heatBySlot = {}; this.heatAt = {}; this.everHeated = {}; this.heatLock = null; this.ventLock = null; this.ventLockAt = 0; }

  /** {slot: [mag, reserve]} the gun holds NOW: the node's magazine account per slot (F259 -- never the last
   *  `$ALCD`, which can be a round behind), else the frame's spawn values (F87: never a refill).
   *  The stun snapshot and the operator RESYNC GUN both restore from this, and neither consults the
   *  `shotInFlight` guard, so the VALUE has to be right on its own. */
  liveAmmo() {
    const spawn = this.spawnAmmo(), live = {};
    for (const slot of Object.keys(spawn)) {
      const mag = this.acctLive(+slot), res = this.prevReserve[slot];
      live[slot] = [mag != null ? mag : spawn[slot][0], res != null ? res : spawn[slot][1]];
    }
    return live;
  }
  /** {slot: [mag, reserve]} straight from the bundle's spawn $AMMO frames -- the counts a slot that has never fired holds. */
  spawnAmmo() {
    const out = {};
    for (const f of (this.host.frames && this.host.frames.spawn) || []) {
      if (f.startsWith('$AMMO,')) { const t = f.split(','); out[+t[1]] = [+t[2] || 0, +t[3] || 0]; }
    }
    return out;
  }

  /** True per-slot mags from the bundle's spawn $AMMO frames — the display/warn denominator. */
  ammoBySlot() {
    const out = {};
    for (const f of (this.host.frames && this.host.frames.spawn) || []) {
      if (f.startsWith('$AMMO,')) { const t = f.split(','); out[+t[1]] = +t[2] || null; }
    }
    return out;
  }

  // ---------- one ammo report ($ALCD, or the magazine on an $LCD) ----------
  /** $ALCD,<mag>,100,<slot>,<reserve>,<heat> — counts are per weapon SLOT; a weapon swap is never a shot.
   *  `heat` is null on a frame with no heat token ($LCD's ammo echo) -- leaves the slot's last-known heat alone.
   *  `lcd` is true for the magazine on an `$LCD` (`$LCD,hp,armor,shield,SLOT,mag,res`): a REPORT the node asked for
   *  or the `$SPAWN` answered with, never a round, so it books the counts on its own slot and moves nothing (bug 3a). */
  onAmmo(mag, reserve, slot = 0, heat = null, lcd = false) {
    slot = Number.isFinite(slot) ? slot : 0;
    if (this.acct[slot]) this.acct[slot].heard = true;
    this._meleeSwing(slot, lcd);   // F665: before the stun return below, because a stunned player can still swing
    // Review 2026-09-17: heat is recorded BEFORE the stunned return below. A stun window can land while a
    // heat weapon is mid-cooldown, and skipping the token here (as the ammo/reserve fields correctly do)
    // would only add to how long a stale-but-locked reading can sit unrefreshed -- see HEAT_STALE_MS.
    this.noteHeat(slot, heat);
    this.heatLockFrame(slot, heat, this.host.stunned || this.host.rc.disarmed ? null : this.prevAmmo[slot], mag);   // F164: a disarm echo's drop is not "it fired", so it must not end a lockout
    // F15: a stunned gun cannot fire, so any $ALCD in the window is the gun echoing OUR `$AMMO,<slot>,0,0` (whether
    // it does is hardware-UNVERIFIED; this guard makes it safe either way). Counting it would book a magazine of
    // phantom shots, and recording it would make the restore re-send 0 -- a gun disarmed for the rest of the life.
    if (this.host.stunned) return;
    // F164 follow-up: the same guard for a reconcile. `rc.begin` disarms with `$AMMO,<slot>,0,0`, and the
    // gun's echo reads as a whole magazine leaving: it booked `shots`, the life's rounds, a shot cue and a recoil
    // burst. Nothing in the window is fire (the gun is disarmed), and `rc.end` re-arms from the counts it
    // snapshotted before the disarm, so the frame is dropped whole. `prevAmmo` and the account stay where they
    // were; the re-arm re-seats both.
    if (this.host.rc.disarmed) return;
    if (!lcd && this.disarmNote && !this.acctEchoing(slot)) delete this.disarmNote[slot];   // the gun's own word after the disarm replaces its note
    // F259 (bench 2026-09-18): the same shape as the stun guard above, and for the same reason. Inside the
    // ECHO WINDOW this frame is the gun reading back the node's OWN `$WEAP` reset -- it is not evidence of
    // anything. Not a shot (it booked 26 phantom rounds into engine.js `shots` per write), not a try-out
    // confirmation (the reset magazine IS the clip a try-out looks for), not a reload, not resync proof,
    // and not a magazine worth showing: Tony watched the HUD jump to 32 every time he fired. The node
    // already knows the count, because it wrote it -- so book NOTHING, leave `prevAmmo` where it was so
    // the next real frame measures from before the write, and put the ACCOUNT on the screen.
    // Bug 3a (brx1's frame captures, 2026-10-02, Tactix-9498, v4.32): a real gun echoes EVERY `$AMMO` row the node
    // writes as its own `$ALCD`, carrying that row's slot token, with no button pressed. After a spawn burst it sent
    // `$ALCD,8,100,0,24,0`, `$ALCD,1,100,4,0,0`, `$ALCD,2,100,2,1,0`: slot 0, then 4, then 2. So a frame that lands
    // inside the slot's echo window AT the number the node wrote is our own write read back (`ownEcho`). It is
    // bookkeeping and nothing else: it never moves the trigger, never moves the ALT pointer, and never confirms an ALT
    // swap (bug 3b: a re-arm's echo on the ALT target closed the card early and timed it wrong). Measured before
    // `acctAmmo` closes the window.
    const echoing = this.acctEchoing(slot), expect = echoing ? this.acct[slot].echoExpect : null;
    const ownEcho = echoing && mag === expect;
    // Bug 3a: the magazine on an `$LCD` inside the slot's echo window is the gun answering before our own row has
    // echoed (the `$SPAWN`'s `$LCD`, which can still carry the head's clip): the node wrote the number, so the frame
    // is not news, and it must not use up the echo the `$ALCD` will bring. The ACCOUNT goes on the screen, as for the
    // `$WEAP` reset below.
    if (lcd && this.acctEchoing(slot)) {
      if (slot === this.host.activeSlot) { const a = this.acct[slot]; this.publish(slot, this.acctLive(slot), a ? a.res : null); }
      return;
    }
    // F394: a frame for a slot that is NOT on the trigger, inside its window, is our own write landing (a switch-back
    // resend, a stun restore of the other slot), even below the number written. The one exception is the slot ALT is
    // switching TO, where a frame below it is the player's confirming round (polish round 2); AT the number it is still
    // only the echo (bug 3b). An `$LCD` for another slot is a report, booked and nothing more (bug 3a).
    const offSlotEcho = slot !== this.host.activeSlot && (lcd || ownEcho
      || (echoing && mag < expect && !(this.switching && slot === this.switching.to)));
    // Bench 2026-11-08 (SR5b, SR5c, Tactix-E20D on v4.32): the gun answers our `$AMMO,1` write with an `$ALCD` that names
    // the slot fired LAST (slot 0) at that slot's own counts, 51 to 137 ms after the write, and no slot-1 echo follows. In
    // every capture of the day each `$AMMO,1` write got this answer. So a loadout frame at an unchanged count while the OTHER
    // loadout slot's echo window is open is that write's echo: it answers the write (the gun now holds the written count)
    // and moves nothing. It fell through to `setActiveSlot` and put the AR on the HUD while the gun held the USP-S.
    const w = slot === 0 ? 1 : slot === 1 ? 0 : null;
    // Bench 2026-11-08 (SR11): in a two-slot burst (a reconcile re-arm, a stun restore) the slot-0 write is answered as slot 1
    // at the count slot 1 held BEFORE its own write, while slot 1's window is open; a late echo of a disarm looks the same.
    // Read as news it booked a magazine of phantom rounds. So after a disarm (`noteDisarm`), a 0 for the slot while its
    // restore's window is open is stale: it books nothing, moves nothing and spends no echo (the window closes on the
    // restore's real echo, or on its own). Only with reserve 0 against a written reserve, so a real last round still counts.
    // Never in a `$WEAP`-bearing window: a frame above the count there is the reset echo (bug 3 r1 H1).
    const sa = this.acct[slot];
    // Codex 2026-11-08: the disarm's 0 always carries reserve 0 (`$AMMO,<slot>,0,0`); a real last round keeps its reserve.
    if (!lcd && echoing && sa && !sa.echoWeap && sa.prevDisarm && mag === 0 && reserve === 0 && sa.res != null && sa.res !== 0) {
      this.host.log(`slot ${slot} reported its count from before our write (${mag}): stale, booked nothing`, 'li');
      return;
    }
    if (w != null && !lcd && !echoing && this.prevAmmo[slot] != null && mag === this.prevAmmo[slot] && this.acctEchoing(w)
      && this.acct[w].echoPending > 0 && !(this.switching && slot === this.switching.to)) {
      const a = this.acct[w];
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      // Codex 2026-11-08: only while no frame for the written slot has come since the write; a newer count there stands.
      if (a.echoExpect != null && a.heard === false) this.prevAmmo[w] = a.echoExpect;
      a.echoPending--;
      if (!(a.echoPending > 0)) { a.echoPending = 0; a.echoUntil = 0; a.echoExpect = null; a.echoWeap = false; a.echoStale = null; }
      this.host.log(`the gun answered the slot ${w} write with slot ${slot} at the same count; the trigger stays on slot ${this.host.activeSlot}`, 'li');
      return;
    }
    const expectedBefore = slot < 2 && this.host.pu.isHeldSlot(this.host.activeSlot)
      ? this.liveAmmo()[slot]?.[0] : null;   // a first $ALCD can still prove a shot against the spawn count
    let prev = this.acctAmmo(slot, mag, this.prevAmmo[slot]);
    if (prev === null) {
      const a = this.acct[slot];
      // F394: only the slot on the trigger owns the ammo block. A switch-back resend for slot 0 while the player
      // is on the secondary put the primary's number over the secondary's pips (sitting B, 2026-09-25).
      if (slot === this.host.activeSlot) this.publish(slot, this.acctLive(slot), a ? a.res : null);
      return;
    }
    if (offSlotEcho) {   // another slot's echo, or another slot's `$LCD` report: book its counts, move nothing
      this.prevAmmo[slot] = mag;
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      return;
    }
    // F665 (game 2026-11-01 logs: every melee press is `$BUT,8,1` then `$ALCD,1,100,4,0,0`): melee is its own button, never
    // the trigger. A swing used to fall through to `setActiveSlot(4)` and `publish`, so after every swing the HUD named the
    // rifle PICKUP and showed the melee row's magazine (01), and a melee count drop was booked as a shot. It books its
    // count and moves nothing; `_meleeSwing` above has already timed it for the melee-ready icon.
    if (slot === 4) { this.prevAmmo[4] = mag; if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[4] = reserve; return; }
    if (this.host.pu.repairUnpulled(slot, mag, prev)) return;   // a stale pickup count is not a round
    this.host.tryoutAmmo(slot, mag);   // F147: a try-out weapon write's confirming report (engine.js `_tryoutAmmo`)
    // F209 (engine.js `_roundsLeft`): a round leaving slot 0 or 1 is the gun's own proof it can fire, so hit reception arms now.
    // F209/S7.1: a reconcile disarms with its own `$AMMO` write (`rc.begin`), and the gun's echo
    // of that looks exactly like "a round left the mag". The `if (this.host.rc.disarmed) return` near the top of this
    // function drops that echo before it gets here, so it cannot arm hit reception early; `rc.end`
    // re-arms explicitly once it is done.
    this.host.roundsLeft(slot, prev, mag);   // F209 first-shot arming, pl4 `_actSeq`, the match and life `shots`
    // Bench 2026-09-17: the shot-ready cue times from THIS frame, the gun's own report of the round, so the
    // cue can only be late, never early. Slots 0/1 and a held heavy's pickup slot (bench 2026-10-02: the Rockets never
    // shone); slot 4 is melee and has no gauge.
    // review 2026-11-06 r2: a round proves the gun is not reloading (it refuses the trigger while it does), so the ALT hold ends
    if (prev != null && mag < prev && this.host.phase === 'live' && (slot === 0 || slot === 1 || this.host.pu.isHeldSlot(slot))) this.endLever('undo');
    // Bench 2026-11-29 (step 25): the gun's own reload is over at its refill, or at a round (it refuses the trigger while it
    // reloads). A refill of the slot in hand at the lever is that lever's own reload, so it gets no F542 hint below.
    const g = this.leverPart('wait'), gunReloads = !!(g && !ownEcho && !lcd && prev != null);
    const ownLeverRefill = gunReloads && g.bound === slot && mag > prev;
    if (gunReloads && mag !== prev && (slot === 0 || slot === 1 || (mag < prev && this.host.pu.isHeldSlot(slot)))) {
      // review r3 (Codex): the report of a round fired before the lever proves nothing about the reload
      if (mag < prev && slot === g.slot && g.owed > 0) g.owed = Math.max(0, g.owed - (prev - mag));
      // A chain (the Shotgun) loads a shell a reload time while the lever is held (SR16), so a shell short of full keeps it on
      else if (g.chain && mag > prev && slot === g.slot && !(g.cap != null && mag >= g.cap)) g.until = Math.min(g.capUntil, this.host.now() + g.shellMs);
      else this.gunReloadEnded(mag < prev ? `a round from slot ${slot}` : `slot ${slot} refilled`);
    }
    if (prev != null && mag < prev && this.host.phase === 'live' && (slot === 0 || slot === 1 || this.host.pu.isHeldSlot(slot))) this.lastShot = { slot, at: this.host.now(), ms: this.host.fireIntervalMs(slot), life: this.host.lifeSeq };
    this.host.resyncAmmo(prev, mag);   // §3.10: a magazine move is resync evidence (engine.js `_resyncAmmo`)
    // F123: the takeover is reconciled against the REAL magazine, one $ALCD at a time. A rise feeds it
    // (and pushes the deadline out, which is what lets a shell-by-shell chain run to the end instead of
    // clearing on shell #1); reaching the spawn cap finishes it; a round leaving the mag ends it, because
    // the player has started shooting again. It is no longer cleared by "the mag went up" alone.
    // The old slot's reload landing after an ALT swap books on that slot and moves nothing (see `reloadPulled` `swapTo`).
    // Tony 2026-11-08 (bench lv1-8): a refill of the slot a lever went to although the trigger was bound elsewhere is undone,
    // even if a swap has since bound the trigger to it (`leverUndoGain`).
    { const u = this.leverPart('undo');
      if (u && slot < 2 && slot !== u.bound && u.snap[slot] && !ownEcho && !lcd && prev != null && mag > prev && this.gunLever.life === this.host.lifeSeq && this.host.now() < u.until) {
        this.prevAmmo[slot] = mag; if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
        this.leverUndoGain(slot, mag);
        if (slot === this.host.activeSlot) this.publish(slot, this.prevAmmo[slot], this.prevReserve[slot]);
        this.host.changed();
        return;
      } }
    const r0 = this.reloading;
    const oldSlotReload = !!r0 && r0.swapTo != null && slot === r0.slot && slot !== r0.swapTo && prev != null && mag > prev && !ownEcho && !lcd;
    // F542 (bench 2026-11-01, Tony on 0.4.32): ALT does swap, but until the new weapon fires once the lever reloads the
    // slot that FIRED LAST, and that reload's `$ALCD` names the last-fired slot (the `$LCD` slot is the last shot's too,
    // 644d8a89). So a rise on the other loadout slot, when that slot fired last this life, is that reload: it books on its
    // own slot and never moves the trigger, the ALT pointer or the ammo block. A round still moves the trigger below.
    const ls = this.lastShot;
    const lastFiredReload = !oldSlotReload && !ownEcho && !lcd && prev != null && mag > prev && slot < 2 && this.host.activeSlot < 2
      && slot !== this.host.activeSlot && !!ls && !ls.afterEquip && ls.life === this.host.lifeSeq && ls.slot === slot;
    if (lastFiredReload && this.reloading && this.reloading.slot !== slot && !this.reloading.soft) {
      // The phone opened its takeover on the weapon in hand; the gun reloaded the last-fired slot. End it there, cleanly.
      const r = this.reloading;
      r.slot = slot; r.from = prev; r.mag = mag; r.cap = this.spawnAmmo()[slot]?.[0] ?? null; r.bolt = false;
      this.endReload('last_fired');
    }
    if (this.reloading && this.reloading.soft && prev != null && !ownEcho && !lcd && mag > prev && slot !== this.reloading.slot && slot < 2) {
      // F650: the gun's own lever reloaded the slot its latch names (unknown after a spawn). The phone's reload of the weapon
      // in hand goes on; the trigger and the ammo block stay put.
      this.prevAmmo[slot] = mag;
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      this.leverUndoGain(slot, mag);   // Codex pass r3: the gun's reload of it landed (or a chain's shell)
      this.host.log(`the gun's lever reloaded slot ${slot}; the phone reloads slot ${this.reloading.slot}`, 'li');
      this.host.changed();
      return;
    }
    if (this.reloading && prev != null && !ownEcho && !lastFiredReload) {
      if (mag > prev) {
        if (slot !== this.reloading.slot) {
          const r = this.reloading;
          this.host.log(`reload moved from slot ${r.slot} to gun slot ${slot}`, 'li');
          r.slot = slot; r.from = prev; r.cap = this.spawnAmmo()[slot]?.[0] ?? null; r.mag = prev;
          // BOLT review: the slot the gun really reloads decides the cue, not the slot the pull was judged on
          { const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[slot], row = w && this.host.weaponRow(w.weapon_id);
            r.bolt = !!(row && row.reload_type === 'bolt'); if (r.bolt) r.cap = prev + 1; }
          // Tony 2026-11-08: the phone owns the swap, so the gun's reload of another slot never moves the trigger.
        }
        this.reloading.mag = mag; this.reloading.lastGainAt = this.host.now();
        if (this.reloading.cap != null && mag >= this.reloading.cap) this.endReload('filled');
      } else if (mag < prev) {
        // Book the outcome from the PRE-SHOT magazine. Overwriting `r.mag` with the post-shot count first
        // made a shotgun chain that loaded two shells and then fired read as `gained:0, ok:false` — the exact
        // false verdict F123 exists to prevent. The shot is not part of what the reload achieved.
        this.endReload('fired');
      }
    }
    // the RELOAD nag: the magazine came back, so the dry spell is over and the RELOAD nag counts from one again. Keyed on
    // the gun's own rising count rather than on `endReload`, because that is what "the player reloaded" means
    // on the wire -- a shell-by-shell shotgun chain, a swap onto a loaded slot and a spawn refill all land here.
    if (prev != null && mag > prev && !lastFiredReload && !oldSlotReload) this.dryPulls = 0;   // F542 review: another slot's reload leaves the weapon in hand dry
    if (oldSlotReload) {
      this.prevAmmo[slot] = mag;
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      this.host.log(`reload landed on slot ${slot} after the swap to slot ${r0.swapTo}; the trigger stays`, 'li');
      this.host.changed();
      return;
    }
    if (lastFiredReload) {
      this.prevAmmo[slot] = mag;
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      this.leverUndoGain(slot, mag);   // review 2026-11-06: the gun's reload of it landed (Codex pass r3: or a chain's shell); after the books, so an undo (Tony 2026-11-08) wins
      const soft = !!(this.reloading && this.reloading.soft);   // F650: the phone is reloading the weapon in hand; no hint
      if (!soft && !ownLeverRefill && this.leverAt != null && this.host.now() - this.leverAt < GUN_WAS_LEVER_MS) this.fireFirst = { slot, at: this.host.now(), life: this.host.lifeSeq };
      this.host.log(soft ? `the gun's lever also reloaded slot ${slot}, the slot fired last; the phone reloads slot ${this.host.activeSlot}`
        : `reload landed on slot ${slot}, the slot fired last; the trigger stays on slot ${this.host.activeSlot} until it fires`, 'li');
      this.host.changed();
      return;
    }
    // Bench 2026-11-08 (SR5, slot A full): the AR fired last and was full, ALT went to the USP-S, and the lever answered
    // `$ALCD,32,100,0,362`: slot 0 at the same count. It fell through to the end and put the AR on the HUD while the gun
    // held the USP-S. A report from the other loadout slot with no round and no gain is no news about the trigger: it books
    // that slot's counts and moves neither the trigger nor the ALT pointer. A swap's own target is left to the code below.
    if (!ownEcho && !lcd && prev != null && mag === prev && slot < 2 && this.host.activeSlot < 2 && slot !== this.host.activeSlot
      && !(this.switching && slot === this.switching.to)) {
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;   // no progress: the ALT hold stays as it is (Codex 2026-11-08)
      this.host.log(`slot ${slot} reported at the same count; the trigger stays on slot ${this.host.activeSlot}`, 'li');
      return;
    }
    // A loadout shot without ALT or SELECT proves that a recent phone equip did not put the held weapon on the trigger.
    // A read-back with no count drop could be an old echo, so only a shot warrants another equip.
    const lostPuEquip = this.host.pu.lostEquip(slot, mag, prev, expectedBefore, null);
    const puBack = this.host.pu.onAmmo(slot, mag, prev);   // A56: the held item's magazine; empty ends the item and switches back
    const moves = !ownEcho && !lcd;   // bug 3b: never the echo of our own write
    // Tony 2026-11-08: the phone owns the swap. The trigger is where the phone bound it (`$BMAP,0,<slot>`), so a round from
    // another slot is an alarm and a re-bind, never a reason to move the HUD. A round from the old slot that was in flight
    // at the ALT press (F379) is the old binding's, and books quietly.
    const bound = this.host.activeSlot, sw = this.switching;
    const inFlight = !!(sw && !sw.pu && slot === sw.from && this.host.now() - sw.at < ALT_LATE_ROUND_MS);
    if (moves && prev != null && mag < prev && slot !== bound && (slot < 2 || this.host.pu.isHeldSlot(slot)) && !inFlight && puBack == null && !lostPuEquip) {   // a lost heavy equip is the pickup's own repair (F436)
      this.host.log(`gun fired slot ${slot}, bound ${bound}`, 'le');
      // Bench 2026-11-29 (step 25): the first re-bind is the plain `$BMAP`, which cures a lost bind. The same wrong slot again
      // after it is a gun that took a bind in its own reload, which only the bound slot's `$WEAP` cures (engine.js `_rebind`).
      const rb = this.rebound, again = !!(rb && rb.life === this.host.lifeSeq && rb.bound === bound && rb.fired === slot);
      // The press this round answered was booked on the bound slot, so give it back: a re-equip writes that slot's count.
      { const a = this.acct[bound]; if (a && a.fired > 0) { a.fired--; if (!a.fired) a.at = 0; } }
      if (this.host.now() - this.rebindAt >= REBIND_MIN_GAP_MS) {
        this.rebindAt = this.host.now(); this.rebound = { life: this.host.lifeSeq, bound, fired: slot };
        this.host.rebind(`gun fired slot ${slot}, bound ${bound}`, again ? slot : null);
      }
    } else if (moves && prev != null && mag < prev && slot === bound) this.rebound = null;   // the bound slot fired: the gun is right
    this.prevAmmo[slot] = mag;
    if (puBack != null) {   // A56: the heavy ran dry; keep its empty count until the delayed switch-back
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      this.publish(puBack, this.prevAmmo[puBack], this.prevReserve[puBack]);
      return;
    }
    // Tony 2026-11-08: the trigger stays where the phone bound it. Another slot's report books its counts and stays off the
    // ammo block (F394).
    if (slot !== this.host.activeSlot) {
      if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
      this.host.pu.repairLostEquip(lostPuEquip, slot, mag);   // F436: the heavy's equip re-sent, while the same item is held
      return;
    }
    // S42/F259: recoil is stepped by `_acctSpent`, off the ACCOUNT above, never off this raw decrement.
    // The node's own `$WEAP` reset and `$AMMO` restore arrive here as a 26-round drop that no player fired
    // (bench 2026-09-18), and reading the frame delta booked it as a burst -- see the echo-window note.
    if (reserve != null && !Number.isNaN(reserve)) this.prevReserve[slot] = reserve;
    this.publish(slot, mag, reserve);
    this.host.pu.repairLostEquip(lostPuEquip, slot, mag);   // F436: the equip re-sent, while the same item is held
    // heat itself is recorded at the top of this function, before the stunned return.
  }
  /** THE RELOAD NAG (Tony, bench 2026-09-18). Reached from `_awaitShot` ONLY, one line below its stand-down table, so every other
   *  reason a pull produced no round -- overheat, a swap, a reload already running, a stun, being down, not
   *  live, the link gone -- has already returned and the empty magazine is the only thing left that can have
   *  stopped it. That is the whole point of hanging it here rather than counting `$BUT` edges: a nag on an
   *  overheated gun would name the wrong fix.
   *
   *  A dry reserve stays SILENT. "Reload" said to a player with nothing to reload to is a lie, and they can
   *  hear the difference the moment they try. The reserve is the slot's OWN last `$ALCD` figure and nothing
   *  else: an unknown reserve counts as no reserve, the same way ammo.js `reloadPulled` refuses a reload it cannot
   *  prove is possible.
   *
   *  ⚠ It used to fall back to `this.reserve`, the last figure reported on ANY slot, which the doc comment
   *  described and then contradicted (polish review 2026-09-18). Melee is the live case: it is slot 4, it
   *  arrives on its own `$ALCD`, and `onAmmo` makes whatever spoke last the active slot -- so after a swing
   *  every pull was nagged to RELOAD against the primary's reserve. */
  dryPull() {
    const slot = this.host.activeSlot;
    this.lastDry = { slot, at: this.host.now(), life: this.host.lifeSeq };   // the gun's lever now reloads this slot (gunmodel.js, sr1c)
    const reserve = this.prevReserve[slot];
    if (!(reserve > 0)) return;
    if (this.fireFirstShown()) return;   // F542 review: PULL THE TRIGGER, THEN RELOAD is the advice for these pulls; no RELOAD over it
    this.dryPulls = (this.dryPulls || 0) + 1;
    if (this.dryPulls < RELOAD_NAG_FIRST || (this.dryPulls - RELOAD_NAG_FIRST) % RELOAD_NAG_EVERY !== 0) return;
    this.host.log(`dry pull ${this.dryPulls} on an empty magazine with ${reserve} in reserve: RELOAD`, 'li');
    this.host.event('reload_nag');
  }

  // ---------- heat: $ALCD token 5 (bench 2026-09-17, pl4) ----------
  /** Record one `$ALCD` heat token for `slot` (null when the frame carries none: `$LCD`'s ammo echo leaves the last
   *  reading alone). Recorded before any guard that drops the frame, so a stun cannot leave a stale lockout. */
  noteHeat(slot, heat) {
    if (heat == null || Number.isNaN(heat)) return;
    this.heatBySlot[slot] = heat; this.heatAt[slot] = this.host.now();
    if (heat > 0) this.everHeated[slot] = true;
    // Polish r1: an Energy Rifle lock latches. Polish r4 (brx2's emulator): it starts ABOVE 99; rounds still fire at 99.
    if (heat >= VENT_LOCK_AT && this.heatVents(slot)) { if (this.ventLock == null) this.ventLockAt = this.host.now(); this.ventLock = slot; }
    else if (heat <= 0) { this.ventLock = null; this.heatLock = null; }      // vented: the gun has one heat value, so no slot is hot
  }
  /** Polish r1 (brx4): is the weapon in `slot` one whose lock only the lever vents (an energy weapon that does not cool, the
   *  Energy Rifle; bench SR8)? Other heat weapons keep the trust window. PURE. */
  heatVents(slot) {
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[slot];
    const row = w && this.host.weaponRow(w.weapon_id);
    return !!w && isEnergyClass(row && row.weapon_class, w.weapon_id) && !this.heatCools(slot);
  }
  /** Polish r1 (brx4): is the Energy Rifle's lock on? It holds until a reading of 0 or a round fired, whatever the heat
   *  reads in between (bench SR8: no fire at 65). PURE. */
  ventLocked() { return this.ventLock != null; }
  /** The slot's last heat reading, or null before one this life. PURE. */
  heatOf(slot) { return this.heatBySlot[slot] != null ? this.heatBySlot[slot] : null; }
  /** Has the slot reported heat above 0 this life? The HUD's heat bar exists only for a weapon that heats. PURE. */
  heatedEver(slot) { return !!this.everHeated[slot]; }
  /** THE MECHANIC. Bench 2026-09-17 (match 592e444eff): a charge rifle in OVERHEAT lockout will not fire no
   *  matter how many times the trigger is pulled -- that is the mechanic working, not a stale pool. True once
   *  the active slot's last-reported heat ($ALCD token 5) has passed HEAT_LOCKOUT -- UNLESS that reading is
   *  itself stale (review 2026-09-17): the gun sends no $ALCD while locked out or cooling, so a reading
   *  taken while OVERHEAT would otherwise sit above the line forever. Past HEAT_STALE_MS with nothing new
   *  for this slot, treat it as no longer trustworthy and let `poolStale`'s 'no_fire'/'silent' path take over.
   *
   *  ⚠ Named apart from `overheatOnHud` by the 2026-09-17 maint review, which found the two used as if they
   *  were one truth. THIS one decides whether the gun can shoot: it gates the accuracy writer and exempts a
   *  dry pull from `no_fire`, on the 25 s HEAT_STALE_MS trust window. It is NOT what the HUD draws. */
  heatBlocksFire(now = this.host.now()) {
    // Bench 2026-11-14 (brx2, emulator; SR7/SR8): the gun has ONE heat value, shared by both weapons, so a lock blocks pulls on
    // either slot. The Energy Rifle's lock does not cool: it holds until the lever vents it, so its reading is trusted until a
    // newer one (pulls inside it were counted as rounds and tripped the stale-pool cure). A charge weapon's lock cools by
    // itself, so its reading keeps the HEAT_STALE_MS trust window (match 592e444eff).
    if (this.ventLocked()) return true;   // polish r1: a part-vented Energy Rifle (65) is still locked
    const h = this.heatNow();
    if (!h || h.v < HEAT_LOCKOUT) return false;
    return this.heatCools(h.slot) ? now - h.at < HEAT_STALE_MS : true;
  }
  /** The gun's one heat value: the newest reading on any slot this life, or null. PURE. */
  heatNow() {
    let best = null;
    for (const k of Object.keys(this.heatAt)) if (this.heatBySlot[k] != null && (best == null || this.heatAt[k] > this.heatAt[best])) best = k;
    return best == null ? null : { slot: +best, v: this.heatBySlot[best], at: this.heatAt[best] };
  }
  /** Does a lock from this slot's weapon cool by itself? A charge weapon's does (`rounds_per_charge`); the Energy Rifle's holds
   *  until the lever vents it (bench 2026-11-14). PURE. */
  heatCools(slot) {
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[slot];
    const row = w && this.host.weaponRow(w.weapon_id);
    return !!(row && row.rounds_per_charge != null && +row.rounds_per_charge > 1);
  }
  /** Bench 2026-11-14 (SR8): on the Energy Rifle the lever VENTS the heat while there is any (35 a press; a held lever vents to
   *  0, then refills the cell), and the magazine does not move. Such a lever is no reload. PURE. */
  leverVents(now = this.host.now()) {
    // Polish r1 (Opus): the lock holds at 65 and does not cool, so the next press vents too. Polish r4 (brx2's emulator replay
    // m6): the heat is the gun's ONE value, so while the Energy Rifle's lock is on, the lever vents whatever slot is in hand.
    // With the Charge Rifle in hand the phone started its own reload (a free 9 -> 40, the trigger held past the vent).
    if (this.ventLocked()) return true;
    if (!this.heatVents(this.host.activeSlot)) return false;
    const h = this.heatNow();
    if (!h) return false;
    const v = h.v >= HEAT_LOCKOUT ? h.v : h.v - (now - h.at) * HEAT_COOL_PER_MS;
    return v > 0;
  }
  /** pl4: one `$ALCD` for `slot`. A reading at or past the line starts or refreshes the lockout; a reading below
   *  it, or a round leaving the slot without such a reading, ends it. `prev` is the slot's last mag (null = none). */
  heatLockFrame(slot, heat, prev, mag) {
    const now = this.host.now(), hot = heat != null && !Number.isNaN(heat) && heat >= HEAT_LOCKOUT, L = this.heatLock;
    // F226 review: while the phone's own reload shows, a hot reading on its slot is the gun's echo of the phone's `$AMMO` at the
    // old heat; the `$AMMO` ended the lock (bench 2026-09-17), so it must not put OVERHEAT back up over a full cell.
    if (hot && this.reloading && this.reloading.auto && this.reloading.slot === slot) return;
    if (hot) { if (L && L.slot === slot) L.lastAt = now; else this.heatLock = { slot, at: now, lastAt: now }; return; }
    // Polish r1: it fired, so it is not locked. Polish r2 (Codex): a drop inside an echo window is our own write coming back (a
    // stun's late disarm echo after its restore), not a round.
    if (this.ventLock != null && prev != null && mag < prev && !this.acctEchoing(slot)) this.ventLock = null;
    if (!L || L.slot !== slot) return;
    if ((heat != null && !Number.isNaN(heat)) || (prev != null && mag < prev)) this.heatLock = null;   // cooled, or it fired
  }
  /** pl4: a trigger press on the locked slot. A press the gun can answer gets its `$ALCD` inside ~5 ms and ends the
   *  lockout there, so until then the press is evidence the lockout is still on. */
  heatLockPress() {
    const L = this.heatLock;
    if (L && L.slot === this.host.activeSlot && this.host.phase === 'live' && this.host.alive) L.lastAt = this.host.now();
  }
  /** THE DISPLAY. pl4: the HUD's OVERHEAT word, overlay and hot heat bar -- all three read this one field, so
   *  they cannot disagree (maint review 2026-09-17: the bar read the mechanic and could stay hot for up to 19 s
   *  after the word cleared). True while the active slot's lockout has evidence inside OVERHEAT_SHOWN_MS and
   *  began less than OVERHEAT_CAP_MS ago. Display only: no game rule reads it. PURE.
   *  Heat HUD (bench SR8 on 0.4.43): the Energy Rifle's lock (`ventLock`) holds below HEAT_LOCKOUT (a part vent reads 65, then
   *  30) and the trigger is dead on either slot (one heat value). OVERHEAT stays up for the whole lock, so the player sees why
   *  the trigger does nothing. It ends with the lock (a reading of 0 or a round fired), and OVERHEAT_CAP_MS still bounds it. */
  overheatOnHud(now = this.host.now()) {
    if (!this.host.alive) return false;   // never on a down player (the heat bar and the hero row read this too)
    if (this.ventLock != null && now - this.ventLockAt < OVERHEAT_CAP_MS) return true;
    const L = this.heatLock;
    return !!(L && L.slot === this.host.activeSlot && now - L.lastAt < OVERHEAT_SHOWN_MS && now - L.at < OVERHEAT_CAP_MS);
  }

  // ---------- the reload takeover (F123) ----------
  /** Is a reload takeover open (whatever the deadline says)? The engine's stand-down table and the HUD lanes ask. */
  get reloadOpen() { return !!this.reloading; }
  /** The reload lever came up. OBSERVATIONAL only: a magazine weapon's handle is let go at once and the reload still
   *  completes about 1.4 s later, so a release never ends a takeover. */
  /** The lever let go. Bench 2026-11-14 (SR16): the gun's own Shotgun chain is hold-to-chain, one shell a reload time while the
   *  lever is held, one shell for a tap. The phone's chain does the same: a release after its first shell ends it here, and a
   *  release before it lets that shell land first (`reloadTick`). */
  reloadReleased(now) {
    // review r2 (Codex): the gun's own held chain loads on until the lever lets go; its wait ends one shell hold after that
    { const g = this.leverPart('wait'); if (g && g.chain && g.leverHeld) { g.leverHeld = false; g.until = Math.min(g.capUntil, Math.max(g.until, now + g.shellMs));
        const b = this.bindDue; if (b && b.reloadWait) { b.at = g.until; this.bindWake(b); } } }
    const r = this.reloading; if (!r) return;
    r.releasedAt = now;
    // Polish r1 (brx4): a press inside the bounce window undoes this release (`reloadUnreleased`), so a chain ends only once the
    // window has passed (`reloadTick`). The wake brings that tick forward from the 250 ms app tick.
    if (r.soft && r.chain && this.host.delay) this.host.delay(this.bounceMs(), () => { if (this.reloading === r) this.reloadTick(this.host.now()); });
  }
  /** Polish r1 (brx4): the lever's last release was contact bounce (engine.js `_onButton`), so the lever is still held. */
  reloadUnreleased() {
    { const g = this.leverPart('wait'); if (g && g.chain) g.leverHeld = true; }   // review r3: the gun's own chain still loads
    const r = this.reloading; if (r) r.releasedAt = null;
  }
  /** The engine's BUTTON_BOUNCE_MS (40 when no host gives it). PURE. */
  bounceMs() { return this.host.bounceMs != null ? this.host.bounceMs : 40; }
  /** Reload handle pulled: the gun refuses fire for the weapon's reload time (catalog reload_s; 1.5 s when unknown). */
  /** A reload pull: the lever (`lever`), or ALT on Easy Reload. Bench 2026-11-14: Easy Reload's lever is on fn 98 (ALT holds
   *  the gun's reload), so a lever pull there is the phone's reload of the weapon in hand, with every refusal ALT's has. */
  reloadPulled({ lever = false } = {}) {
    if (this.host.phase !== 'live' || !this.host.alive || this.host.tutorial || this.host.resync || this.host.rc.disarmed) return;   // resync/reconcile: the gun is disarmed and unverified, no takeover
    // brx2 2026-11-09 (emulator; SR23): after `$SPAWN` the gun reads no lever (nor ALT, so no Easy Reload) for its spawn wait,
    // and reloads nothing: a reload started here would book rounds the gun never loaded. From the wait's end it is a lever again.
    const wait = this.host.gunButtonsWaitMs ? this.host.gunButtonsWaitMs() : 0;
    if (wait > 0) { this.host.log(`reload pull ignored: the gun's spawn wait (${Math.ceil(wait)} ms left)`, 'li'); return; }
    // SR8: the gun's reload button (fn 97) vents an Energy Rifle's heat and reloads nothing. That is the lever, or ALT on Easy
    // Reload (`altReloads`: the lever is on 98 there and is the phone's reload). Polish r1 (Codex + Opus): ALT's vent opened a
    // reload that ended "did NOT take", and Easy Reload's lever, which vents nothing, was refused.
    const easyAlt = !!(this.host.altReloads && this.host.altReloads());
    if ((lever ? !easyAlt : easyAlt) && this.leverVents()) { const h = this.heatNow(); this.host.log(`${lever ? 'lever' : 'ALT'} vents the heat (${h ? h.v : '?'}); no reload`, 'li'); return; }
    this.leverAt = this.host.now();   // E10 review: a refused pull (a full slot on the phone) still makes the gun reload its own slot
    // A20/F15: a STUNNED gun is disarmed ($AMMO,<slot>,0,0) and `onAmmo` drops every $ALCD for the whole
    // window, so a takeover started here could never be reconciled: it would run to its deadline and book
    // `ok:false` on a reload the player never asked the gun for. Refuse the pull instead.
    if (this.host.stunned) { this.host.log('reload pull ignored — the gun is stunned', 'li'); return; }
    this.noteGunLever();   // the counts, so a gun refill of a slot not in hand is put back; and while the gun reloads, a bind waits
    // Polish r3 (Codex): a press while the phone's own reload of the weapon in hand runs keeps that reload. Each press started
    // a new one and moved its deadline, so pressing faster than the reload time never reloaded (Easy Reload's lever included).
    // The gun's own reload ignores a press while it loads. A LEVER press on a chain holds it again; polish r4 (Codex): an ALT
    // press must not, because ALT's release never reaches `reloadReleased`, so the chain would load to full with both let go.
    { const cur = this.reloading;
      if (cur && cur.soft && cur.slot === this.host.activeSlot && cur.life === this.host.lifeSeq) {
        if (cur.chain && lever) cur.releasedAt = null;
        this.host.log(`reload pull: the phone's reload of slot ${cur.slot} already runs; it keeps its time`, 'li');
        return;
      } }
    const cap = this.ammoBySlot()[this.host.activeSlot] ?? this.host.mag;                 // the spawn $AMMO cap, not the biggest count seen so far
    // Review 2026-11-06 (the swap torture run): a lever the phone refuses still reloads the slot that fired last on the gun
    // (F542), and the gun ignores ALT while that runs (`altPressed`).
    if (cap && this.host.ammo >= cap && (this.host.reserve || 0) > 0) return;   // nothing to reload — the gun ignores the pull
    if (!(this.host.reserve > 0)) return;                  // dry reserve: no reload happens (whatever is in the mag)
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons; const w = ws && (ws[this.host.activeSlot] || ws[0]);
    const row = w && this.host.weaponRow(w.weapon_id); let secs = row && row.reload_s != null ? +row.reload_s : 1.5;
    // The perk's reload multiplier is applied to the gun's $WEAP reload token by MC (compile.py apply_perks), so the
    // takeover must shrink with it too: fast_hands halves the reload (Tony, 2026-10-25).
    const fx = this.host.player && this.host.player.loadout && this.host.player.loadout.perk ? this.host.perkEffects(this.host.player.loadout.perk) : null;   // the Shields variant included
    const rm = fx && fx.reload_mult ? +fx.reload_mult : 1;
    // compile applies reload_mult to slot 0 only (slot 1 gets swap_mods), and never to a bolt (`_ammo`, F573 review)
    if (rm > 0 && rm !== 1 && this.host.activeSlot === 0 && !(row && row.reload_type === 'bolt')) secs *= rm;
    const now = this.host.now();
    // `from`/`cap`/`mag` are what make this a RECONCILIATION and not an animation: `ms` is only the
    // nominal length, and the takeover ends on what the gun's own $ALCD says the magazine did.
    // Bench 2026-10-17: inside an ALT swap the gun reloads the old slot only once the swap ends, so the deadline waits out the window.
    // Tony 2026-11-08: the phone owns the swap, so the trigger is already on the swap's target; the lever reloads it like any
    // weapon in hand (the phone's reload when the gun's lever goes to the slot fired last, `softReloadNeeded`).
    const swapTo = null;
    const chain = !!(row && row.reload_type === 'chain');   // Codex (chain review): a shell's time is the perk-adjusted reload_s, no 300 ms floor
    this.reloading = { at: now, t0: now, shells: 0, ms: Math.max(chain ? 1 : 300, Math.round(secs * 1000)) + (swapTo != null ? this.host.switchWindowMs() : 0), slot: this.host.activeSlot,
                       // BOLT: one lever chambers one round, so the bolt is done at the magazine plus one, whatever the spawn cap
                       from: this.host.ammo, cap: row && row.reload_type === 'bolt' ? (this.host.ammo || 0) + 1 : cap || null, mag: this.host.ammo, lastGainAt: now, releasedAt: null,
                       energy: !!(w && isEnergyClass(row && row.weapon_class, w.weapon_id)),   // DRY-1: the catalogue row decides, as on the HUD (weaponclass.js)
                       bolt: !!(row && row.reload_type === 'bolt'),   // BOLT (Tony 2026-10-17): a lever per shot; the HUD shows a BOLT cue, not RELOADING
                       swapTo,   // a lever inside an ALT swap reloads the OLD slot, and the swap still completes
                       soft: swapTo == null && (this.softReloadNeeded() || (lever && !!this.host.altReloads && this.host.altReloads())), life: this.host.lifeSeq,   // F650: the phone reloads the weapon in hand itself
                       chain };   // Tony 2026-11-07: a phone reload of a chain goes shell by shell
    // F669: the gun's own energy refill lands ENERGY_REFILL_LAG_MS after the catalogue reload; the countdown runs to it
    if (this.reloading.energy && !this.reloading.soft && !chain && !this.reloading.bolt) this.reloading.ms += ENERGY_REFILL_LAG_MS;
    if (this.reloading.soft) {   // Codex pass r2
      this.host.holdTrigger('the phone reloads the weapon in hand');   // brx1 2026-11-08: no round lands mid-reload
      this.host.softReloadStart(this.reloading);
      this.softWake(this.reloading);
    }
    this.reloadOutcome = null;
    this.host.reloadGlance();   // A16 §3.1: reload gets a glance at the current readout
    this.host.changed();
  }
  /** F650 (Tony, game 2026-11-01): until the weapon in hand fires, the gun's lever reloads the slot that fired LAST (F542),
   *  so after a swap it refilled the other weapon or did nothing. The lever must always reload the weapon in hand, so the
   *  phone does it with `$AMMO` (`softReloadWrite`) whenever the gun's last-fired slot is not that weapon or is unknown
   *  off slot 0 (after a spawn the gun is on slot 0). Only with two loadout weapons, the trigger on one of them. PURE. */
  softReloadNeeded() {
    const active = this.host.activeSlot;
    if (!(active === 0 || active === 1) || this.host.slotCount() < 2) return false;
    // Tony 2026-11-07 (option a, "the shotgun needs to reload shell by shell"): a chain weapon in hand is loaded by the phone
    // too, one `$AMMO` a shell every `reload_s` (`reloadTick`), so one lever always loads the weapon in hand. (Review H2 kept
    // the gun's own reload here, and the gun's lever went to the slot fired last.)
    return this.leverGoesElsewhere();
  }
  /** F542: the gun's lever goes to another slot than the weapon in hand: the slot that fired last, or slot 0 when that is
   *  unknown (after a spawn the gun is on slot 0). Only with two loadout weapons, the trigger on one of them. PURE. */
  leverGoesElsewhere() {
    const active = this.host.activeSlot;
    if (!(active === 0 || active === 1) || this.host.slotCount() < 2) return false;
    const ls = this.lastShot, known = !!(ls && !ls.afterEquip && ls.life === this.host.lifeSeq && ls.slot < 2);
    return known ? ls.slot !== active : active !== 0;
  }
  /** A slot's nominal reload time in ms: the catalogue `reload_s` (1.5 s when unknown), with the perk's reload
   *  multiplier on slot 0 as compile applies it (never on a bolt). PURE. */
  reloadMsOf(slot) {
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[slot];
    const row = w && this.host.weaponRow(w.weapon_id); let secs = row && row.reload_s != null ? +row.reload_s : 1.5;
    const fx = this.host.player && this.host.player.loadout && this.host.player.loadout.perk ? this.host.perkEffects(this.host.player.loadout.perk) : null;
    const rm = fx && fx.reload_mult ? +fx.reload_mult : 1;
    if (rm > 0 && rm !== 1 && slot === 0 && !(row && row.reload_type === 'bolt')) secs *= rm;
    return Math.max(300, Math.round(secs * 1000));
  }
  /** At a lever pull, note what the gun's own reload may do (`gunLever`), one record with two halves. A lever while a half
   *  is pending keeps that half (the gun ignores the lever while it reloads). */
  noteGunLever() {
    const now = this.host.now(), life = this.host.lifeSeq, g = this.gunLever && this.gunLever.life === life ? this.gunLever : null;
    const undo = g && g.undo && now < g.undo.until ? g.undo : this.leverUndoNote(now);
    const wait = g && g.wait && now < g.wait.until ? g.wait : this.leverWaitNote(now);
    this.gunLever = undo || wait ? { life, undo, wait } : null;
  }
  /** One half of the lever note (`undo` or `wait`), or null. PURE. */
  leverPart(part) { const g = this.gunLever; return (g && g[part]) || null; }
  /** End one half of the lever note; the note goes once neither half is left. */
  endLever(part) {
    const g = this.gunLever; if (!g) return;
    g[part] = null;
    if (!g.undo && !g.wait) this.gunLever = null;
  }
  /** Tony 2026-11-08 (bench lv1-8, brx1): the lever cannot be unbound, and the gun's own reload may refill a slot the trigger
   *  is not bound to (the slot fired last, or an empty bound slot: F668 has two readings). So at every lever pull the phone
   *  notes both loadout slots' counts and the slot in hand, and any refill of ANOTHER slot that lands in the reload's time
   *  is put back (`leverUndoGain`). The slot is the one the refill's `$ALCD` names, never a guess from the last round. A
   *  refill of the slot in hand is the gun's own right reload and stays. The note's `undo` half, or null. PURE. */
  leverUndoNote(now) {
    const a = this.host.activeSlot;
    if (!(a === 0 || a === 1) || this.host.slotCount() < 2) return null;
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons;
    const snap = {}; let ms = 0, energy = false;
    for (const k of [0, 1]) {
      if (k === a || this.prevAmmo[k] == null || this.prevReserve[k] == null) continue;
      snap[k] = { mag: this.prevAmmo[k], res: this.prevReserve[k] };
      const w = ws && ws[k], row = w && this.host.weaponRow(w.weapon_id);
      ms = Math.max(ms, this.reloadMsOf(k));
      // Round 3: an energy weapon's recharge lands late (pl4: 3.5 to 3.9 s against a 2.4 s catalogue reload)
      energy = energy || !!(w && isEnergyClass(row && row.weapon_class, w.weapon_id));
    }
    return Object.keys(snap).length ? { bound: a, snap, until: now + gunHoldMs(ms, energy), energy } : null;
  }
  /** A rise the gun reported on `slot` while the lever's undo is open: a slot other than the one in hand at the lever gets
   *  its noted counts back, one `$AMMO` per refill (a chain's every shell). PURE of the gun: it writes only through the host. */
  leverUndoGain(slot, mag) {
    const g = this.leverPart('undo');
    if (!g || this.gunLever.life !== this.host.lifeSeq || slot === g.bound || !g.snap[slot]) return;
    const n = g.snap[slot];
    if (!(mag > n.mag)) return;
    this.host.undoGunReload(slot, n.mag, n.res);
    this.host.log(`lever on slot ${g.bound}: the gun refilled slot ${slot} (${n.mag} → ${mag}); put back to ${n.mag}`, 'li');   // bench 2026-11-14: logged when it happens
    // A magazine refills once, so its undo is done; a chain (the Shotgun) loads shell by shell, so its note stays
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[slot], row = w && this.host.weaponRow(w.weapon_id);
    if (!(row && row.reload_type === 'chain')) { delete g.snap[slot]; if (!Object.keys(g.snap).length) this.endLever('undo'); }
  }

  /** F650 review (Opus, M1): during the phone's own reload, is the gun really reloading the other slot (the slot that
   *  fired last, with room and reserve)? Only then does the gun ignore ALT. PURE. */
  gunReloadsOther(r = this.reloading) {
    if (!r || !r.soft) return false;
    const ls = this.lastShot;
    if (!(ls && !ls.afterEquip && ls.life === this.host.lifeSeq && ls.slot < 2 && ls.slot !== r.slot)) return false;
    const cap = this.ammoBySlot()[ls.slot], mag = this.prevAmmo[ls.slot], res = this.prevReserve[ls.slot];
    return !(cap && mag != null && mag >= cap) && res !== 0;
  }
  /** When a running takeover gives up waiting for the gun.
   *
   *  F123: `reloadingMs()` used to be a PURE TIMER, so a reload that never happened animated exactly like
   *  one that did — the 2026-09-11 field report ("the hud animates reloading, but the gun doesnt actually
   *  reload") is that timer. The deadline is now measured from the last time the MAGAZINE MOVED, not from
   *  the pull, which covers both real behaviours in one rule:
   *    · a magazine weapon gains its rounds in one $ALCD, late (F27) — the flat+proportional ceiling covers it;
   *    · a shell-by-shell chain (the shotgun: 6 × ~420 ms) feeds one round at a time, and each shell pushes
   *      the deadline out again, so the bar runs for as long as the gun is really loading and no longer.
   *  No per-weapon "is this a chain reload" flag is needed on the phone for this: the gun tells us. */
  reloadDeadline() {
    const r = this.reloading; if (!r) return 0;
    const d = Math.max(r.at, r.lastGainAt || 0) + r.ms + Math.max(RELOAD_GRACE_MS, Math.round(r.ms * RELOAD_OVERRUN));
    return r.energy ? Math.max(d, r.at + ENERGY_REFILL_MAX_MS + RELOAD_GRACE_MS) : d;   // pl4: a recharge can land late
  }
  /** Book the end of a takeover and record WHAT THE GUN DID, so a failed reload can never read as a success.
   *  `why`: 'filled' (mag reached the spawn cap) · 'fired' (a round left the mag, the reload is over) ·
   *  'swapped' (an ALT swap took the weapon away) · 'released' (a phone chain's lever let go) · 'timeout' (the gun stopped feeding) · 'dropped' (link lost) ·
   *  'last_fired' (F542: the gun reloaded the slot that fired last, not the one in hand). */
  endReload(why) {
    const r = this.reloading; if (!r) return;
    this.reloading = null;
    // Tony 2026-11-08: the phone's reload held the trigger (engine.js `_boundSlot`); it binds the slot in hand again. A swap
    // that ends it holds the trigger itself and binds when its own time is up.
    if (r.soft && why !== 'swapped' && why !== 'dropped') {
      this.bindWhenGunReady(this.host.activeSlot, 'the phone reload ended');
      // brx-desk-swap follow-up 3: while that bind waits for the gun's own reload, the trigger is held, so the RELOADING card
      // stays up (`reloadHoldAt`) and the HUD does not show the weapon ready
      const b = this.bindDue; if (b && b.reloadWait) b.reloadCard = r.t0 ?? r.at;
    }
    // Codex (chain review): a shell still queued for the link is not sent. A release ends the chain after its last shell, so
    // that shell still goes (bench 2026-11-14, SR16: a tap loads one shell).
    if (r.chain && why !== 'filled' && why !== 'released') r.stopped = true;
    const gained = Math.max(0, (r.mag ?? r.from) - r.from);
    this.reloadOutcome = { ok: gained > 0, filled: r.cap != null ? r.mag >= r.cap : gained > 0,
                            from: r.from, to: r.mag, cap: r.cap, gained, slot: r.slot,
                            ms: this.host.now() - r.at, why, at: this.host.now() };
    // A shot mid-reload is the PLAYER cancelling it, not the gun failing to feed — 'reload did NOT take'
    // read as a defect in the log of every chain weapon anybody fires out of (review 2026-09-12).
    if (why === 'fired' && !this.reloadOutcome.filled) this.host.log(`reload cancelled by a shot: ${r.mag} of ${r.cap ?? r.mag} loaded`, 'li');
    else if (!gained) this.host.log(`reload did NOT take (${why}) — mag still ${r.mag}`, 'le');
    // a chain loads a shell a lever time (the gun's own: one shell a tap, bench 2026-11-14 SR16), so fewer shells is no fault
    else if (!this.reloadOutcome.filled) this.host.log(r.chain ? `reload: ${gained} shell(s) loaded, ${r.from} → ${r.mag} of ${r.cap} (${why === 'timeout' ? 'the gun stopped feeding' : why})` : `reload partial: ${r.from} → ${r.mag} of ${r.cap} (${why})`, 'li');
    // E10 review: GUN WAS ON under the RELOAD takeover is never seen and holds the lanes, so a moved reload shows it at its end
    // F542: a lever the gun spent on the full LAST-FIRED slot is silent, so the takeover on the weapon in hand times out.
    // That is no failed reload: the hint says why, in place of RELOAD DID NOT TAKE (engine.js `state().reloadFailed`).
    const ls = this.lastShot;
    if (why === 'timeout' && !gained && r.slot === this.host.activeSlot && r.slot < 2 && ls && !ls.afterEquip && ls.life === this.host.lifeSeq && ls.slot < 2 && ls.slot !== r.slot) {
      this.reloadOutcome.lastFired = ls.slot;
      this.fireFirst = { slot: ls.slot, at: this.host.now(), life: this.host.lifeSeq };
    }
    this.host.changed();
  }
  /** tick(): end a takeover the gun has stopped feeding. The decision lives HERE, not in `reloadingMs()`,
   *  which stays pure — but both read the same deadline, so a render between ticks can never disagree. */
  reloadTick(now) {
    // F226: the phone's own reload (`autoReload`) needs no gun evidence: the gun's echo of the phone's `$AMMO` is bookkeeping.
    if (this.reloading && this.reloading.auto && now >= this.reloading.at + this.reloading.ms) { this.endReload('filled'); return; }
    // Bench 2026-11-14 (SR16): a chain goes on only while the lever is held. Polish r1 (brx4): a release after the first shell
    // ends it once the bounce window has passed and no shell is on the link, and always before the next shell is written (a
    // release that came while a shell was in flight wrote one more shell).
    { const r = this.reloading;
      // polish r4 (Opus): a clock step back (`now` before the release) is past the window too, as in engine.js `_onButton`
      if (r && r.soft && r.chain && r.shells > 0 && r.releasedAt != null && !r.inFlight && (now < r.releasedAt || now - r.releasedAt >= this.bounceMs())) {
        this.endReload(r.cap != null && r.mag >= r.cap ? 'filled' : 'released'); return;
      } }
    // F650: the phone's own reload writes its `$AMMO` at the weapon's reload time. Its echo is bookkeeping (`acctWrote`).
    if (this.reloading && this.reloading.soft && now >= this.reloading.at + this.reloading.ms) {
      const r = this.reloading, to = this.host.softReloadWrite(r);
      if (to === 'wait') return;   // review 2026-11-06 M1: a pull in flight; its round ends the reload, else the write goes
      if (to == null) { this.endReload('dropped'); return; }
      r.mag = to; r.shells = (r.shells || 0) + 1;
      // Tony 2026-11-07 (option a): a chain loads one shell a `reload_s` until the tube is full or the reserve is out. The next
      // shell is due one reload time from this one; a trigger pull (engine.js `_onButton`), ALT, a stun, death or a drop ends it.
      // Codex (chain review): the next shell is due one reload time after THIS one was due, not after the tick that wrote it (the
      // app ticks every 250 ms), so the chain keeps the reload's pace; a tick far behind does not let shells catch up in a burst.
      // Bench 2026-11-14 (SR16): the chain goes on only while the lever is held, as the gun's own does.
      const more = r.chain && (r.cap == null || to < r.cap) && this.prevReserve[r.slot] > 0;
      // Polish r2 (Codex + Opus): a release still inside the bounce window may be bounce (`reloadUnreleased`), so the chain goes
      // on; the release's own wake ends it once the window has passed.
      const held = r.releasedAt == null || (now >= r.releasedAt && now - r.releasedAt < this.bounceMs());   // polish r4: a step back is no hold
      if (more && held) { r.at = Math.max(r.at + r.ms, now - Math.floor(r.ms / 2)); r.lastGainAt = now; this.softWake(r); this.host.changed(); return; }
      this.endReload(more ? 'released' : 'filled'); return;
    }
    if (this.reloading && now > this.reloadDeadline()) this.endReload('timeout');
  }
  /** Bench 2026-11-14: the phone's reload wrote on the 250 ms tick, so a chain's shells jittered 250 to 500 ms apart. A timer
   *  now runs `reloadTick` when the next write is due; the tick stays the fallback (a write that must wait, a timer early). */
  softWake(r) {
    if (!this.host.delay) return;
    this.host.delay(Math.max(0, r.at + r.ms - this.host.now()), () => { if (this.reloading === r) this.reloadTick(this.host.now()); });
  }
  /** F226 (bench 2026-11-01): a charge from a cell below one full charge locks the gun, and the lever does nothing
   *  for several seconds. The phone writes the reload itself (engine.js `_chargeLock`); this shows it on the HUD as a
   *  reload for the weapon's reload time, then books it as filled. `to` is what the phone wrote. */
  autoReload(slot, from, to, cap) {
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons; const w = ws && ws[slot];
    const row = w && this.host.weaponRow(w.weapon_id); const secs = row && row.reload_s != null ? +row.reload_s : 1.5;
    const now = this.host.now();
    this.reloading = { at: now, ms: Math.max(300, Math.round(secs * 1000)), slot, from, cap: cap || null, mag: to, lastGainAt: now,
                       releasedAt: null, energy: true, bolt: false, swapTo: null, auto: true };
    this.reloadOutcome = null;
    this.host.reloadGlance();
    this.host.changed();
  }
  /** Milliseconds into the current reload, or null when none is running (PURE, read by state()). */
  reloadingMs() {
    if (!this.reloading) return null;
    const now = this.host.now();
    return now > this.reloadDeadline() ? null : now - this.reloading.at;
  }

  // ---------- the ALT swap (field 2026-08-30, ALT r4, F379, F394, F400) ----------
  /** The ALT swap in flight, or null: a pickup's switch card (`pu`) is not one (F416 round 2's motion check). PURE. */
  altSwap() { return this.switching && !this.switching.pu ? this.switching : null; }
  /** The HUD's SWITCHING from and to: the open swap's own, else the next slot in the ALT cycle; null with no swap. PURE. */
  get swapFrom() { return this.switching ? this.switching.from : null; }
  get swapTo() { return this.switching ? (this.switching.to != null ? this.switching.to : this.nextAltSlot()) : null; }
  /** Is an ALT swap (or a pickup's switch card) open, whatever its window says? The stand-down table asks. */
  get swapOpen() { return !!this.switching; }
  /** F400: a pickup's switch card is this same `switching`, opened by the powerup module. */
  setSwitching(card) { this.switching = card; }
  /** A death, a revive or a lost link: no swap indicator outlives the life or the link. */
  cancelSwap() { this.switching = null; this.bindDue = null; }   // the next spawn burst or relink binds the trigger (engine.js `_bindRows`)
  /** The RELOADING card's identity (`state().reloadAt`, `_takeover`) while the bind that ends a phone reload waits for the
   *  gun's own reload with the trigger held, else null. A reload still open (one past its deadline, not booked yet
   *  included) shows its own card, never an older hold. PURE. */
  reloadHoldAt() { const b = this.bindDue; return !this.reloading && b && b.reloadCard != null && b.life === this.host.lifeSeq ? b.reloadCard : null; }
  /** A phone equip put `slot` on the trigger (powerup-player.js): it ends a reload, closes a swap, moves the trigger
   *  and shows the new counts before the gun's first `$ALCD`. A pull before it cannot prove the new count was spent,
   *  and a later loadout round is no ALT evidence (F379 r2): a phone equip moves the trigger, not ALT. */
  equipped(slot, mag, res) {
    if (this.reloading) this.endReload('swapped');
    this.endLever('undo');   // review 2026-11-06 r2: a phone equip moves the trigger; the undo has nothing left to guard
    // F542 review: after a phone equip the gun's last-fired latch is unknown, so the last-fired reload rule waits for a fresh
    // round. A switch-back from a heavy then an ALT the gun ignores (F436) must still snap back with GUN WAS ON on the lever.
    // The round itself stays: the shot-ready cue and the ALT gate still read it (golden trace `ammo-heavy-alt`).
    if (this.lastShot) this.lastShot = { ...this.lastShot, afterEquip: true };
    this.lastDry = null;   // review r2 (Codex): nor does a dry pull before the equip name the slot the lever reloads
    this.switching = null; this.bindDue = null; this.host.setActiveSlot(slot); this.host.clearPull();
    if (slot === 0 || slot === 1) this.lastLoadout = slot;
    // A pickup's `$WEAP` puts the slot on the trigger by itself (bench 2026-09-24, with `$BMAP,0,0` in the head), so no `$BMAP`
    // is written here; a later cure or relink binds this slot (engine.js `_bindRows`).
    this.publish(slot, mag, res);
  }
  /** F542: is PULL THE TRIGGER, THEN RELOAD on the ammo block? The lever reloaded the slot that fired last, not the weapon
   *  in hand: while alive, in that life, on another slot than the trigger's (a lever inside the swap back to the last-fired
   *  slot reloads the weapon the swap moves to), with no takeover open, for FIRE_FIRST_SHOW_MS, and until a round. PURE. */
  fireFirstShown(now = this.host.now()) {
    const o = this.fireFirst;
    return !!(o && this.host.alive && o.life === this.host.lifeSeq && o.slot !== this.host.activeSlot && !this.reloading
      && now - o.at < FIRE_FIRST_SHOW_MS && !(this.lastShot && this.lastShot.at > o.at));
  }
  /** ALT pressed. Tony 2026-11-08: the PHONE owns the weapon swap. The gun's ALT is unbound (`$BMAP,1,98`, engine.js
   *  `_bindRows`), so it never swaps by itself: the phone moves the trigger at once, holds it (`$BMAP,0,98`) for the target
   *  slot's `$WEAP` tok15 and then binds it there (`$BMAP,0,<slot>`, `switchTick`). Bench 2026-11-08 (a prototype over CDP):
   *  13 swaps, 32 of 32 rounds from the bound slot, through a held trigger, double ALT and dry pulls on an empty slot.
   *  Every guess the old code made about whether the gun took a press (the lockout, the held trigger, the reload refusal,
   *  the write answer, the dry pulls) is gone with the gun's own ALT. */
  altPressed() {
    if (this.host.phase !== 'live' || !this.host.alive || this.host.tutorial) return;
    // F465 (bench 2026-10-16, by design): ALT on a STUNNED gun is a swap. The stun disarms both slots, so the trigger stays
    // blocked until the stun's restore whatever slot it is bound to.
    if (this.host.slotCount() < 2) {
      // Bench 2026-09-17 (match 592e444eff): with an empty slot 1, compile.py maps ALT to fn 98 (inert)
      // UNLESS the player is running easy_reload, which keeps ALT -> fn 97 (RELOAD) on purpose
      // (loadout.md §2 `alt_reload`). Calling `reloadPulled()` for anyone else opened a RELOADING
      // takeover the gun could never complete, since no $ALCD ever answers a no-op button.
      // S50 (merge 2026-09-18): Easy Reload left the perk slot for `loadout.overrides`, where the rest of
      // the per-player accessibility block lives. `compile.py` reads `overrides.easy_reload` and keeps
      // ALT on fn 97 for that player, so the node must ask the same question: reading the retired perk
      // slot left the feature dead on the phone for anyone whose host switched it on. The old perk row
      // is still honoured for a bundle compiled before the move.
      if (this.host.easyReload()) this.reloadPulled();
      return;
    }
    // A reload of the weapon in hand ends with the swap (the gun's own lever reload of the last-fired slot goes on, F542).
    if (this.reloading) this.endReload('swapped');
    this.host.pu.onAltPressed();
    const now = this.host.now(), from = this.host.activeSlot, to = this.nextAltSlot(), ms = this.altLockMs(to);
    // A second ALT inside the window retargets: only the last target is bound, `ms` after the last press.
    const held = !!this.bindDue;
    this.switching = { at: now, from, to, ms };
    const due = this.bindDue = { slot: to, at: now + ms, life: this.host.lifeSeq };
    this.bindWake(due);
    this.lastLoadout = to;
    this.host.setActiveSlot(to); this.host.clearPull();
    this.host.pu.onAssumedSwap(to);   // A56: ALT takes the trigger off a held heavy (the heavy keeps its charges)
    this.host.recoilArm('swap');   // S42: the new slot's weapon gets its own profile
    this.showSlot(to);   // F394: the new slot's counts come from the node
    if (!held) this.host.holdTrigger(`ALT: swap to slot ${to}`);
    this.host.swapSound(to);
    this.host.log(`ALT: swap from slot ${from} to slot ${to}; the trigger binds in ${ms} ms`, 'li');
    this.host.changed();
  }
  /** The ALT cycle: the two loadout slots. A heavy is never in it (Tony, 2026-09-24): ALT from a heavy goes to the loadout
   *  slot other than the one the phone last put on the trigger, as the gun's own ALT did. */
  altCycle() { return this.host.slotCount() >= 2 ? [0, 1] : [0]; }
  nextAltSlot() {
    const c = this.altCycle(), a = this.host.activeSlot, cur = c.includes(a) ? a : this.lastLoadout, i = c.indexOf(cur);
    return i < 0 ? c[0] : c[(i + 1) % c.length];
  }
  /** How long the ALT indicator has been up, or null once it has expired.
   *  PURE — it is read from state() on every render and must never mutate engine state. */
  switchingMs() {
    // Through the host, not `this.switchWindowMs()`: the engine's `switchWindowMs` is the one door (tests stub it there).
    if (!this.switching) return null;
    const ms = this.host.now() - this.switching.at;
    return ms > this.swapWindowMs() ? null : ms;
  }
  /** The swap window: MC's `frames.swap_ms` (the tok15 the gun was actually given, perks applied — bench 2026-09-04);
   *  an older MC without it falls back to the stock 850 scaled by an equipped `switch_mult` perk. */
  switchWindowMs() {
    if (this.host.frames && Number(this.host.frames.swap_ms) > 0) return Number(this.host.frames.swap_ms);
    const fx = this.host.player && this.host.player.loadout && this.host.player.loadout.perk ? this.host.perkEffects(this.host.player.loadout.perk) : null;
    const sm = fx && fx.switch_mult ? +fx.switch_mult : 1;
    return Math.round(SWITCH_MAX_MS * (sm > 0 ? sm : 1));
  }
  /** How long a swap to slot `to` holds the trigger: that slot's own `$WEAP` tok15 (the head row carries it with perks
   *  applied), else the swap window. The gun's own ALT locked out for exactly this (bench 2026-11-08, SR1: 47 of 48 runs, AR
   *  850, USP-S 500), so the phone's swap takes as long as the gun's did. PURE. */
  altLockMs(to) {
    const row = ((this.host.frames && this.host.frames.head) || []).find(f => typeof f === 'string' && f.startsWith(`$WEAP,${to},`));
    const ms = row ? Number(row.split(',')[16]) : NaN;
    return ms > 0 ? ms : this.host.switchWindowMs();
  }
  /** The SWITCHING display's window: an ALT swap's own (`ms`), else the host's swap window (a pickup's card). Tony 2026-11-09
   *  (option 1): an ALT swap stays up until the gun can fire its target (engine.js `_gunSwapReadyAt`), never before. PURE. */
  swapWindowMs() {
    const sw = this.switching, own = sw && sw.ms > 0 ? sw.ms : this.host.switchWindowMs();
    return sw && !sw.pu && this.host.gunSwapReadyAt ? Math.max(own, this.host.gunSwapReadyAt(sw) - sw.at) : own;
  }
  /** Bind the trigger to the swap's target once `bindDue` is reached. */
  bindIfDue(now) {
    const b = this.bindDue;
    if (!b || now < b.at) return;
    if (b.life === this.host.lifeSeq && this.gunReloadHolds(now)) { this.waitForGunReload(b); return; }
    this.bindDue = null; if (b.life === this.host.lifeSeq) this.host.bindTrigger(b.slot, b.why || `ALT: swap to slot ${b.slot}`);
  }
  /** Bind the trigger to `slot` now, or, while the gun's own reload may run, hold it (98) until that ends. */
  bindWhenGunReady(slot, why) {
    if (!this.gunReloadHolds()) { this.host.bindTrigger(slot, why); return; }
    const due = this.bindDue = { slot, at: this.host.now(), life: this.host.lifeSeq, why };
    this.waitForGunReload(due);
  }
  // ---------- bench 2026-11-29 (step 25): a bind during the gun's own lever reload ----------
  // The fault (3 of 3 at the bench, Energy Rifle and Assault Rifle; the frozen emulator with the same frames): the gun reloads
  // slot A after a lever, the phone binds the trigger to slot B (`$BMAP,0,B`, an ALT swap or the end of a phone reload), and
  // the player pulls before the gun's reload ends. The gun refuses that pull, but it takes the bind: the refill lands on
  // slot B, slot A's reload is lost, and from then on every pull fires slot A while the gun holds `$BMAP,0,B`. A repeat
  // bind, a 98 to B toggle and an A to B toggle do not cure it (gunmodel.js has the rule). Pulls while the trigger is held
  // (98), a bind to A itself, and a bind to B with no pull before the refill all leave the gun right. So while the gun's
  // reload of A may run, a bind to another slot waits, with the trigger held, for its refill or its time (`gunReloadEnded`).
  // The gun fires nothing while it reloads anyway, so the wait costs the player no round.
  /** At a lever pull: the gun reloads the slot that fired last (slot 0 after a spawn, F542), when that slot has room and
   *  reserve on the phone's counts. The note's `wait` half, or null. PURE. */
  leverWaitNote(now) {
    const a = this.host.activeSlot;
    if (this.host.slotCount() < 2 || !(a === 0 || a === 1)) return null;
    // the slot fired last, or pulled dry last (the gun's latch moves on both), else slot 0 (after a spawn or an equip)
    const life = this.host.lifeSeq, ls = this.lastShot, d = this.lastDry;
    const shot = ls && !ls.afterEquip && ls.life === life && ls.slot < 2 ? ls : null, dry = d && d.life === life && d.slot < 2 ? d : null;
    const s = dry && (!shot || dry.at > shot.at) ? dry.slot : shot ? shot.slot : 0;
    // review r3 (Codex): a round the trigger asked for whose `$ALCD` has not come yet already left the magazine
    const owed = this.pressedRounds(s), cap = this.ammoBySlot()[s], seen = this.prevAmmo[s], mag = seen == null ? null : seen - owed, res = this.prevReserve[s];
    // the gun reloads nothing (full, dry reserve, or counts the phone has not seen), so it answers nothing; nor in a heat lock
    if (cap == null || mag == null || res == null || mag >= cap || !(res > 0) || (this.heatLock && this.heatLock.slot === s)) return null;
    const ws = this.host.player && this.host.player.loadout && this.host.player.loadout.weapons, w = ws && ws[s], row = w && this.host.weaponRow(w.weapon_id);
    const shellMs = gunHoldMs(this.reloadMsOf(s), !!(w && isEnergyClass(row && row.weapon_class, w.weapon_id)));
    // a bind that waits wakes at `until` (`waitForGunReload`)
    const chain = !!(row && row.reload_type === 'chain');
    // a held chain may load every missing shell (SR16), so its wait holds while the lever does, up to one hold a shell
    return { slot: s, bound: a, until: now + shellMs, chain, cap, shellMs, leverHeld: chain, capUntil: now + shellMs * (cap - mag), owed };
  }
  /** Does the gun's own reload hold a bind: it may still run. A bind to the reloading slot itself is safe on the emulator,
   *  but the phone's guess of that slot can be wrong, and the gun fires nothing while it reloads, so every bind waits. PURE. */
  gunReloadHolds(now = this.host.now()) {
    const g = this.leverPart('wait');
    return !!(g && this.gunLever.life === this.host.lifeSeq && (now < g.until || (g.leverHeld && now < g.capUntil)) && this.host.alive);
  }
  /** Keep the trigger held for a due bind until the gun's reload ends: the SWITCHING card follows `due.at`. */
  waitForGunReload(due) {
    const g = this.leverPart('wait'); if (!g) { this.bindWake(due); return; }   // no wait: bind on the due time
    due.at = Math.max(due.at, g.leverHeld ? g.capUntil : g.until);
    if (!due.reloadWait) { due.reloadWait = true; due.waitFrom = this.host.now(); this.host.log(`the bind of slot ${due.slot} waits for the gun's own reload of slot ${g.slot} (bench 2026-11-29)`, 'li'); }
    this.bindWake(due);
  }
  /** The gun's reload is over (its refill or a round): a bind that waited for it goes out now. At `until` the
   *  bind's own wake binds it (`gunReloadHolds` is false from then). */
  gunReloadEnded(why) {
    if (!this.leverPart('wait')) return;
    this.endLever('wait');
    const b = this.bindDue;
    if (b && b.reloadWait) { this.host.log(`the gun's reload ended (${why}); bind slot ${b.slot}`, 'li'); b.at = this.host.now(); this.bindIfDue(b.at); }
  }
  /** Bench 2026-11-14: the bind waited for the next 250 ms tick, so it reached the gun +4..+251 ms after it was due. A timer
   *  now writes it on time. The tick still binds as the fallback, and a retarget or a cancel retires this wake. */
  bindWake(due, again = true) {
    if (!this.host.delay) return;
    this.host.delay(Math.max(0, due.at - this.host.now()), () => {
      if (this.bindDue !== due) return;
      if (this.host.now() < due.at) { if (again) this.bindWake(due, false); return; }   // a timer that fires a little early waits once more
      this.bindIfDue(this.host.now());
    });
  }
  /** tick(): bind the trigger to the swap's target once its time is up (`bindDue`), and close the SWITCHING display when its
   *  window ends. A pickup's card (`switching.pu`) only closes: the powerup equip already moved the trigger. */
  switchTick(now) {
    this.bindIfDue(now);
    if (this.switching && now - this.switching.at > this.swapWindowMs()) {
      const sw = this.switching, pu = !!sw.pu, to = sw.to;
      this.switching = null;
      if (!pu) this.lastSwitchMs = now - sw.at;
      if (!pu && this.host.swapHeldCapped && this.host.swapHeldCapped()) this.host.log('swap timer: a held pull hit the 5 s cap (SWAP_HELD_MAX_MS): its trigger release was probably lost', 'le');
      if (!pu && to === this.host.activeSlot) this.showSlot(to);   // a press booked at the swap has settled since (F259 account)
      // `pu` rides along so the HUD can tell a pickup's ACTIVE bubble from ALT's own (docs/spec/powerups.md "The switch card").
      this.host.setMoment({ kind: 'switched', at: now, data: { slot: to, assumed: true, pu } });   // `assumed`: the HUD's READY (no gun report confirms a swap the phone owns)
      this.host.log(pu ? `pickup switch card to slot ${to} closed after ${this.swapWindowMs()}ms` : `swap to slot ${to} done`, 'li');
    }
  }
  // ---------- F259: the node's own magazine account ----------
  // The gun's `$ALCD` is the truth about the magazine, but it is always a little late: the round has
  // already left by the time the frame lands. Every `$AMMO` the node writes carries a count, so a write
  // that uses the last `$ALCD` verbatim hands the gun back a round the player has already spent. That is
  // what F259 measured on the bench: the accuracy writer fired every 250-500 ms during a fight, each write
  // restored a stale count, and the magazine NEVER emptied.
  //
  // So the node keeps its own account per weapon slot: `{mag, fired, at}`. `mag` is the magazine the node
  // accepts as true, `fired` is the rounds the trigger has asked for that no `$ALCD` has confirmed yet, and
  // the number any restore should carry is `mag - fired` (`acctLive`). The trigger press is the EARLIEST
  // evidence a round is leaving -- the node sees `$BUT,0,1` before the gun fires -- and engine.js `_awaitShot` already
  // models which presses produce no round (empty, overheat, swapping, reloading, stunned, unspawned).
  //
  // ⚠ The gun always wins. Outside the ECHO WINDOW below, every `$ALCD` re-seats `mag` on the gun's own
  // number, so a drifting account is corrected within one frame instead of fighting the hardware.
  //
  // ⚠⚠ THE ECHO WINDOW (bench 2026-09-18, the oscillation this account nearly caused). When the node writes
  // `$WEAP` + `$AMMO`, the gun answers with TWO frames: `$ALCD <clip>` (the `$WEAP` reset) and then
  // `$ALCD <n>` (our own restore landing). The second is a DECREMENT of `clip - n` -- 26 rounds, on the gun
  // Tony was holding -- and anything reading the raw frame-to-frame delta books it as fire. That fed the
  // recoil burst counter, which crossed its threshold, which wrote again, which reset again: nine seconds of
  // flapping after the player had stopped shooting, and a magazine jumping 11 to 32 and back on the HUD.
  // So from the instant the node writes a magazine count until the gun confirms it (or ACC_ECHO_MS passes),
  // the NODE owns that slot's magazine and every `$ALCD` for it is bookkeeping, not evidence. It cannot be
  // narrower: the reset frame and the restore frame are both inside it, and judging them one at a time is
  // what went wrong. It closes on the gun reporting the number we wrote, so in practice it lasts one round
  // trip, not the full deadline.
  //
  // ⚠ The two signals are SEPARATE, and keeping them apart is the whole design:
  //   the RESTORE VALUE (`acctLive` = mag - fired) is press-aware, because a write must never hand back a
  //     round the trigger has already asked for;
  //   ROUNDS SPENT (`_acctSpent`) is the drop in the account's magazine across one `$ALCD`, and a press does
  //     NOT contribute. Stepping recoil off a press would put the write on the wire before the gun had
  //     fired, and its `$AMMO` would then take the round off a magazine the gun was about to decrement
  //     itself -- charging the player twice, which is the first bug's mirror image.
  // Because the account is what moves, the node's own writes are invisible to recoil BY CONSTRUCTION rather
  // than by a guard someone has to remember, and full-automatic fire -- one press, many rounds -- still
  // steps on every round.

  /** The magazine count a write should restore for `slot`, or null before the gun's first `$ALCD` of the
   *  life (nothing to account from -- `_recoilWrite` falls back to the frame's spawn counts).
   *  A press the gun never answered expires after TRIGGER_NO_FIRE_MS, the same window `_noFireTick` uses
   *  to call a pull unanswered, so a mis-modelled press cannot hold the account down for the whole life.
   *  PURE. */
  acctLive(slot, now = this.host.now()) {
    const a = this.acct[slot];
    if (!a) return null;
    const fired = a.at && now - a.at < TRIGGER_NO_FIRE_MS ? a.fired : 0;
    return Math.max(0, a.mag - fired);
  }
  /** Has the trigger asked for a round the gun has not reported yet? Bounded by the same TRIGGER_NO_FIRE_MS
   *  expiry `acctLive` uses, so a press the gun never answers cannot hold the writer down for a whole life.
   *  PURE. */
  acctOutstanding(slot, now = this.host.now()) {
    const a = this.acct[slot];
    return !!(a && a.fired > 0 && a.at && now - a.at < TRIGGER_NO_FIRE_MS);
  }
  /** Is the node still waiting for the gun to echo a magazine IT wrote for this slot? See the echo-window
   *  note above: while it is, the gun's `$ALCD` says only where the node's own write has got to. PURE. */
  acctEchoing(slot, now = this.host.now()) {
    const a = this.acct[slot];
    return !!(a && a.echoPending > 0 && now < a.echoUntil);
  }
  /** The node has just written `$AMMO,<slot>,<mag>` and knows exactly what the gun will hold. Take the
   *  account there directly and open the echo window, so neither a preceding `$WEAP` reset nor this restore
   *  can come back as fire. Accuracy no longer calls this; spawn/stun/resync and other ammo owners do.
   *  `weap`: the same write carried a `$WEAP` for this slot (a pickup equip, the head), so a reset echo ABOVE the
   *  written count is coming too (bug 3 r1 H1). An `$AMMO`-only write has no such echo.
   *  @param {number | null} [resetMag] the magazine the `$WEAP`'s reset echoes (its clip, t17), when known */
  acctWrote(slot, mag, res, weap = false, resetMag = null) {
    const a = this.acct[slot] || (this.acct[slot] = { mag, fired: 0, at: 0, res: null, echoUntil: 0, echoExpect: null, echoPending: 0, echoWeap: false });
    const now = this.host.now();
    // Bench 2026-11-08 (SR11): was the gun disarmed on this slot (`noteDisarm`, outside the account) just before this write?
    // Then a 0 for the slot while this window is open is the disarm's, not a magazine emptied (`onAmmo`).
    // Codex 2026-11-08: a write while the restore's echo is still pending keeps the disarm's history.
    a.prevDisarm = !!(this.disarmNote && this.disarmNote[slot] != null) || !!(a.prevDisarm && a.echoPending > 0 && this.host.now() < a.echoUntil);
    if (this.disarmNote) delete this.disarmNote[slot];
    a.mag = mag; a.fired = 0; a.at = 0; a.heard = false;   // `heard`: a frame for this slot since this write (`onAmmo`)
    if (res != null) a.res = res;   // the `$WEAP` resets the RESERVE too, so the screen needs the node's number for that as well
    // ⚠ Polish review 2026-09-18: writes are COUNTED, not just timed. The verify can retry while the first
    // write's frames are still in the air, and then there are two `$WEAP` resets coming back for one window.
    // Closing on the first restore left the second reset to land on the ordinary path as a magazine rise --
    // the same leak the window exists to stop. Each write adds one, each restore answers one.
    if (!(now < a.echoUntil)) { a.echoPending = 0; a.echoWeap = false; a.echoStale = null; }   // the last window lapsed unanswered: do not carry its count
    // Cross-lane review 2026-10-04 #6: a write at a NEW count while an older one is still unanswered (the stunned reconcile's
    // zero re-equip, then the stun restore's charges). The older write's echo still comes back first, below the new count,
    // and must be read as that write landing, not as rounds fired. Each older write is kept, oldest first, as {mag, weap,
    // reset}: `weap` when it carried a `$WEAP`, whose reset echo (above its count) comes back before its `$AMMO` echo
    // (r1 M1: the zero re-equip's reset can read the same as the newer write's count). See `acctAmmo`.
    // r2 H2: one entry per older write, even at the same count, or the second of two equal echoes reads as a shot.
    // r2 H1: `resetAt`, the magazine a `$WEAP` write's reset echo reads (its clip, token 17), when the caller knows it.
    else if (a.echoPending > 0 && a.echoExpect != null) (a.echoStale || (a.echoStale = [])).push({ mag: a.echoExpect, weap: !!a.echoLastWeap, resetAt: a.echoLastReset, reset: false });
    a.echoLastWeap = !!weap; a.echoLastReset = weap && Number.isFinite(resetMag) ? resetMag : null;
    a.echoPending++;
    a.echoGen = (a.echoGen || 0) + 1;   // bug 3 r2 M2: the write that owns the window now (`restampEchoes`)
    if (weap) a.echoWeap = true;
    a.echoUntil = Math.max(now < a.echoUntil ? a.echoUntil : 0, now + ACC_ECHO_MS); a.echoExpect = mag;   // F570 review: a held window is never shortened
  }
  /** Codex pass 2026-11-07: an `$AMMO` this account booked at `to` (generation `gen`, read just after `acctWrote`) never
   *  left. Put the account back at `mag`, keeping any press since, and take that write's echo off the books. False when a
   *  newer write owns the slot, so the caller leaves everything as it is. */
  acctUnwrite(slot, mag, res, to, gen, until0 = null, moved = false) {
    const a = this.acct[slot];
    if (!a) return true;
    if (a.echoGen !== gen) return false;
    if (!moved) a.mag = mag;   // r3: `moved`, the gun's rounds since set the account from its own reports; keep them
    a.res = res;
    if (until0 != null && a.echoUntil > until0) a.echoUntil = until0;   // r3: the window as it stood before this write
    if (a.echoPending > 0 && a.echoExpect === to) {
      a.echoPending--;
      const o = a.echoStale && a.echoStale.length ? a.echoStale.pop() : null;
      if (o) { a.echoExpect = o.mag; a.echoLastWeap = o.weap; a.echoLastReset = o.resetAt; } else a.echoExpect = null;
    }
    return true;
  }
  /** Bug 3a: `acctWrote` for every `$AMMO,<slot>,<mag>,<res>` row in a write the node is about to send, so the gun's
   *  echo of each row (brx1, 2026-10-02: one `$ALCD` per row, with that row's slot token) is bookkeeping. `skip(slot)`
   *  leaves a slot whose account another owner books (the held heavy: powerup-player.js). `weap` counts a `$WEAP` row
   *  too, at its clip and reserve (tokens 17 and 18, the numbers its reset echoes): the head only, where no `$AMMO`
   *  follows it. Returns the frames. */
  acctWroteRows(frames, skip = null, weap = false) {
    const weapRows = (frames || []).filter(f => typeof f === 'string' && f.startsWith('$WEAP,')).map(f => f.split(','));
    const weapSlots = new Set(weapRows.map(t => +t[1]));
    const resetOf = Object.fromEntries(weapRows.filter(t => t[17] !== undefined && t[17] !== '').map(t => [+t[1], +t[17]]));   // r2 H1
    for (const f of frames || []) {
      if (typeof f !== 'string') continue;
      const t = f.split(','), slot = +t[1];
      const row = t[0] === '$AMMO' ? [t[2], t[3]] : weap && t[0] === '$WEAP' ? [t[17], t[18]] : null;
      if (!row || t[1] === '' || !Number.isFinite(slot) || (skip && skip(slot))) continue;
      const mag = +row[0] || 0, res = +row[1] || 0;
      // r2 H1: only an `$AMMO` row has a separate reset echo before it; a `$WEAP` row booked on its own (the head) IS the reset
      const rs = t[0] === '$AMMO' && resetOf[slot] != null && Number.isFinite(resetOf[slot]) ? resetOf[slot] : null;
      this.acctWrote(slot, mag, res, weapSlots.has(slot), rs);
      this.setPrev(slot, mag, res);   // what the slot holds now, should the echo never come back (the reconcile re-arm's pattern)
    }
    return frames;
  }
  /** Bug 3 r1 M1: a write that carried `$AMMO`/`$WEAP` rows has LANDED (the link resolved it). The echo window was
   *  stamped when the write was called, and the link sends 20-byte chunks at up to 50 ms per acknowledgement, so a
   *  long burst can outlast ACC_ECHO_MS before the gun has even read it. Restart the window for each slot the write
   *  named that still waits for its echo. */
  restampEchoes(frames, gens = null) {
    const now = this.host.now();
    for (const f of frames || []) {
      if (typeof f !== 'string' || !(f.startsWith('$AMMO,') || f.startsWith('$WEAP,'))) continue;
      const slot = +f.split(',')[1], a = this.acct[slot];
      // Bug 3 r2 M2: only the write that still owns the window restarts it; a newer write owns its own completion.
      if (gens && (!a || gens[slot] !== a.echoGen)) continue;
      if (a && a.echoPending > 0) a.echoUntil = now + ACC_ECHO_MS;
    }
  }
  /** F570: a write that carried `$AMMO`/`$WEAP` rows is still on the link: its windows stay open until `restampEchoes`, at most ECHO_HOLD_MAX_MS. */
  holdEchoes(frames, gens = null) {
    for (const f of frames || []) {
      if (typeof f !== 'string' || !(f.startsWith('$AMMO,') || f.startsWith('$WEAP,'))) continue;
      const slot = +f.split(',')[1], a = this.acct[slot];
      if (gens && (!a || gens[slot] !== a.echoGen)) continue;
      if (a && a.echoPending > 0) a.echoUntil = Math.max(a.echoUntil, this.host.now() + ECHO_HOLD_MAX_MS);
    }
  }
  /** F590: {slot: echoUntil} for each slot a write's rows name, taken before `holdEchoes`. PURE. */
  echoUntils(frames, gens = null) {
    const out = {};
    for (const slot of Object.keys(gens || this.echoGens(frames))) { const a = this.acct[slot]; if (a) out[slot] = a.echoUntil; }
    return out;
  }
  /** F590: a write that failed before it sent a frame lands nothing: put back what `holdEchoes` changed, for each window
   *  this write still owns (stage.py `_restore_echoes`). */
  restoreEchoes(before, gens = null) {
    for (const [slot, until] of Object.entries(before || {})) {
      const a = this.acct[slot];
      if (a && a.echoUntil > until && (!gens || gens[slot] === a.echoGen)) a.echoUntil = until;
    }
  }
  /** Bug 3 r2 M2: {slot: echoGen} for each slot a write's rows name, taken when the write is called. PURE. */
  echoGens(frames) {
    const out = {};
    for (const f of frames || []) {
      if (typeof f !== 'string' || !(f.startsWith('$AMMO,') || f.startsWith('$WEAP,'))) continue;
      const slot = +f.split(',')[1], a = this.acct[slot];
      out[slot] = a ? a.echoGen : undefined;
    }
    return out;
  }
  /** A trigger press that must produce a round (`_awaitShot` has already cleared every reason it would not).
   *  Books it against the account NOW, so a write between this press and the gun's `$ALCD` restores the
   *  post-shot count. Capped at the account's own magazine: a spammed trigger cannot book more rounds than
   *  the gun holds. */
  acctPress() {
    const a = this.acct[this.host.activeSlot]; if (!a) return;
    const now = this.host.now();
    // ⚠ Polish review 2026-09-18, and the reason this is not just `a.fired++`. `a.fired` is given back by
    // ONE thing only -- a confirmed magazine drop in `acctAmmo` -- and `acctLive` merely IGNORED a press
    // past TRIGGER_NO_FIRE_MS rather than dropping it, so the next pull that got through added to a count
    // that was still there. Five shipping weapons carry a 2-round magazine, so two unanswered pulls took the
    // account to zero while the gun was loaded. That matters because `liveAmmo` restores `mag - fired`
    // straight to the gun on a stun or an operator RESYNC GUN, and neither consults `shotInFlight`: the
    // player got `$AMMO,<slot>,0` and a gun that could not fire until the next reload.
    if (a.at && now - a.at >= TRIGGER_NO_FIRE_MS) { a.fired = 0; a.at = 0; }
    // ...and a pull the gun is still cycling through fires nothing at all, so it must not spend a round.
    // `$WEAP` token 14 (`_fireIntervalMs`) is the weapon's own time between rounds, and it is the only
    // signal the node has for "this pull CAN be answered". A weapon whose frame declares no interval keeps
    // the old behaviour and books every press.
    const iv = this.host.fireIntervalMs(this.host.activeSlot);
    if (iv && a.at && now - a.at < iv) return;
    a.fired = Math.min(a.mag, a.fired + 1); a.at = now;
    // ⚠ Deliberately does NOT step recoil. A press books the round for the RESTORE, which must never hand
    // back a round that is already leaving; the burst counter is driven by the gun's own `$ALCD` instead
    // (`acctAmmo` -> `_acctSpent`). Stepping here would put the degrade write on the wire BEFORE the gun
    // had fired, so its `$AMMO` would take the round off a magazine the gun was about to decrement itself,
    // and the player would be charged twice. The shot beats the write in practice -- the gun answers a
    // press in a few ms, and the bench measured a write landing in 30-90 ms.
  }
  /** Every `$ALCD` that reached `am.onAmmo` (so: not stunned) feeds the account FIRST, before anything else in
   *  that function books anything from the frame. Returns the magazine `onAmmo` should measure this frame
   *  against, or NULL when the frame is the node's own write coming back and nothing may be booked from it.
   *
   *  Inside the echo window there are exactly two cases:
   *    above what we wrote   the `$WEAP` reset, on its way back up to the compiled clip. Not news: null.
   *    at or below it        our `$AMMO` has landed. Close the window and measure from the number WE wrote.
   *
   *  ⚠ A round that leaves INSIDE the window is not booked (the window is one round trip, so at most one).
   *  Making it exact needs the node to tell a real round from the reset while both read above the written
   *  count, and the only signal for that is the write's flight time, which the node does not have. See the
   *  slow-link note in FOLLOWUPS: at the measured 30-90 ms the window is narrower than the gap between
   *  rounds and this does not arise -- `state().ammo` and `shots` both come out exact in the tests. */
  acctAmmo(slot, mag, prev) {
    const a = this.acct[slot];
    if (!a) { this.acct[slot] = { mag, fired: 0, at: 0, res: null, echoUntil: 0, echoExpect: null, echoPending: 0 }; return prev; }   // the first frame of a life seeds it
    if (this.acctEchoing(slot)) {
      // Cross-lane #6: the echo of an OLDER write still in the air (`acctWrote` keeps its count). Nothing is booked from
      // it: the gun holds that count only until the newer write lands. Echoes come back in write order, so the older
      // writes up to it have answered too. ⚠ A real round that leaves inside the window at exactly an older write's
      // count is missed, at most one, as for the window itself (see above).
      // r1 M1: the oldest older write a frame matches wins: its reset echo (a `$WEAP` write whose reset has not come back,
      // any frame above its count) or its own count. The writes before it lost their echoes.
      const st = a.echoStale || [];
      // r2 H1: with a known clip, only a frame AT that clip is the reset, so the newest write's echo at another count is not
      // taken for it. ⚠ When the clip equals the newest count and the older echoes were lost, the newest echo is still
      // taken for the reset; the older count then catches one real round: one round missed, never more (a test pins it).
      const isReset = e => e.weap && !e.reset && (e.resetAt != null ? mag === e.resetAt : mag > e.mag);
      const j = st.findIndex(e => isReset(e) || mag === e.mag);
      if (j >= 0) {
        const e = st[j];
        if (isReset(e)) { e.reset = true; st.splice(0, j); return null; }   // its reset: its own count is still owed
        st.splice(0, j + 1);
        if (a.echoPending > 1) a.echoPending--;   // it answered its own write; the newest write's echo is still owed
        return null;
      }
      // Bug 3 r1 H1: only a write that carried a `$WEAP` has a reset echo ABOVE the written count. In an `$AMMO`-only
      // window (a spawn, revive, stun restore, resync, cure or re-arm) a frame above it is the gun's own news, a refill
      // or a regen tick, so it closes the window and is booked as an ordinary report. Dropping it there ate the refill
      // and then took the first real round at the written count for the lost echo (a stun restore with no echo:
      // refill to 32, then 31, 30, 29 booked one round of three). If the echo is lost AND the gun never took the write,
      // one round can still be missed; the window closes on that frame, so never more than one.
      if (mag > a.echoExpect) {
        if (a.echoWeap) return null;
        a.echoPending = 0;
      } else {
        prev = a.mag;         // the restore has landed: measure from the number the node wrote, not from the reset
        a.echoPending--;      // ...and it answered one write. Another may still be in the air behind it.
        // Cross-lane r1 M1: the NEWEST write's echo has landed, and echoes come back in write order, so an older write's
        // echo still missing was lost. From here a frame at an older count is a real round: retire them.
        if (mag === a.echoExpect) a.echoStale = null;
      }
    }
    // Bug 3 r2 M2: a report after the window expired retires its pending echoes too, so a stale completion of the old
    // write (`restampEchoes`) finds nothing to reopen.
    if (!(a.echoPending > 0) || !this.acctEchoing(slot)) { a.echoPending = 0; a.echoUntil = 0; a.echoExpect = null; a.echoWeap = false; a.echoStale = null; }
    const before = a.mag;   // the ACCOUNT's magazine, which the echo window keeps clear of the node's own writes
    const d = prev != null && mag < prev ? prev - mag : 0;
    if (d) { a.fired = Math.max(0, a.fired - d); if (!a.fired) a.at = 0; }   // the gun has answered that many presses
    a.mag = mag;                                                             // the gun wins, always
    a.res = null;                                                            // this frame IS the gun, so it owns the reserve again
    this._acctSpent(slot, before);
    return prev;
  }
  /** The magazine, denominator and reserve the HUD shows. Split out so the echo path can publish the
   *  ACCOUNT while the gun is briefly reporting the magazine the node's own `$WEAP` reset gave it --
   *  Tony, bench 2026-09-18: "it shoots up to 32 while shooting ... it syncs on trigger release". Every
   *  ammo-shaped thing on the screen reads these three: the gauge, the pip count, the `mag` text and the
   *  low-ammo warning, so a warning blinking off because the gun momentarily said "full" is the same bug. */
  publish(slot, mag, reserve) {
    if (mag == null) return;
    this.magBySlot[slot] = Math.max(this.magBySlot[slot] || 0, mag);
    this.host.setAmmo(mag, this.magBySlot[slot]);
    if (reserve != null && !Number.isNaN(reserve)) this.host.setReserve(reserve);
  }
  /** F394: put `slot`'s own counts in the ammo block when the node moves the trigger with no `$ALCD` to say so.
   *  The gun reports nothing on ALT, so before this an assumed swap kept the OLD slot's number until the next
   *  shot while the pips took the new slot's size, and a reload pull was judged against the wrong magazine
   *  (sitting B, 2026-09-25). The counts are `liveAmmo`'s: the account, else the spawn row. */
  showSlot(slot) {
    const l = this.liveAmmo()[slot];
    if (l) this.publish(slot, l[0], l[1]);
  }
  /** Rounds that LEFT the gun: the drop in the ACCOUNT's magazine across one `$ALCD`, and nothing else.
   *  The only thing that drives the recoil burst counter.
   *
   *  ⚠ Not the raw frame-to-frame delta (`prevAmmo`), which counts the node's own `$WEAP` reset and `$AMMO`
   *  restore as a 26-round burst and made the writer oscillate on hardware. The echo window keeps `a.mag`
   *  clear of both, so a write is invisible here BY CONSTRUCTION, not by a guard someone has to remember. */
  _acctSpent(slot, before) {
    const a = this.acct[slot], r = this.host.recoil;
    // ⚠ The model is armed for a SLOT, so that is what the round has to have come out of. This asked
    // `slot === activeSlot`, and `activeSlot` is whatever spoke LAST: melee is slot 4 and arrives on
    // its own `$ALCD` without the model re-arming, so after every swing the next real round out of the
    // primary was judged against the wrong slot and dropped from the burst (polish review 2026-09-18).
    if (!a || !r || before == null || slot !== r.slot || this.host.phase !== 'live') return;
    const n = before - a.mag;
    if (n > 0) this.host.recoilStep(n);
  }

  /** F164: {slot: [mag, reserve]} for each slot the gun has reported this life (mag from the account, so a round in
   *  flight is not handed back), or null when none has. A null half is a count not seen yet. PURE. */
  saved() {
    const out = {};
    for (const slot of new Set([...Object.keys(this.acct || {}), ...Object.keys(this.prevReserve || {})])) {
      const mag = this.acctLive(+slot), res = this.prevReserve[slot];
      if (mag != null || res != null) out[slot] = [mag != null ? mag : null, res != null ? res : null];
    }
    return Object.keys(out).length ? out : null;
  }
  /** T2 r1: the heat state for the restart snapshot, or null with none. A locked-out gun sends no `$ALCD` while it cools,
   *  so a restart that forgot the lockout counted the player's dry pulls as GUN NOT FIRING (`heatBlocksFire`). The times
   *  are absolute, on the engine clock, so the snapshot only changes on a reading (EFF-1) and the engine rebases them. */
  heatSaved() {
    if (!Object.keys(this.heatBySlot).length && !this.heatLock && this.ventLock == null) return null;
    return { by: { ...this.heatBySlot }, at: { ...this.heatAt }, ever: { ...this.everHeated }, lock: this.heatLock ? { ...this.heatLock } : null,
             vent: this.ventLock, ventAt: this.ventLockAt };
  }
  /** T2 r1: put `heatSaved()`'s snapshot back. A malformed entry reads as no reading. */
  heatRestore(h) {
    const num = v => typeof v === 'number' && Number.isFinite(v), by = {}, at = {}, ever = {};
    for (const [slot, heat] of Object.entries((h && h.by) || {})) if (num(heat) && num(h.at && h.at[slot])) { by[slot] = heat; at[slot] = h.at[slot]; }
    for (const [slot, on] of Object.entries((h && h.ever) || {})) if (on === true) ever[slot] = true;
    const L = h && h.lock;
    this.heatBySlot = by; this.heatAt = at; this.everHeated = ever;
    this.heatLock = L && Number.isInteger(L.slot) && num(L.at) && num(L.lastAt) ? { slot: L.slot, at: L.at, lastAt: L.lastAt } : null;
    this.ventLock = h && Number.isInteger(h.vent) ? h.vent : null;
    this.ventLockAt = this.ventLock == null ? 0 : num(h.ventAt) ? h.ventAt : this.host.now();   // an older save has no `ventAt`
  }
  /** F164: seed the account and the last-seen counts from `saved()`'s shape, so `liveAmmo()` reads them. */
  restore(saved) {
    for (const [slot, pair] of Object.entries(saved)) {
      if (!Array.isArray(pair)) continue;
      const mag = pair[0] != null && Number.isFinite(+pair[0]) ? +pair[0] : null, res = pair[1] != null && Number.isFinite(+pair[1]) ? +pair[1] : null;
      if (mag != null) { this.acct[slot] = { mag, fired: 0, at: 0, res: null, echoUntil: 0, echoExpect: null, echoPending: 0 }; this.prevAmmo[slot] = mag; }
      if (res != null) this.prevReserve[slot] = res;
    }
  }
}
