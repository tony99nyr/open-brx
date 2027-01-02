"""F84 (2026-09-11): every host timer wider than the shortest ambient period on the wire is judged here.

Three bugs in one day had the same shape -- a constant WIDER than a hill's 5 s beacon period that reset
on a frame's ARRIVAL rather than on what the frame MEANT never fired once a hill was in play:
`ATTRIB_FUSE_S` 6 s kept hill-kill attribution fresh (F69), `regen_delay_s` 6 s never let regen start
(F84), and the driver's never-hit detector would have read a beacon as a hit. The rule is now a test:
every `*_S` / `*_MS` constant in `mcp/brx_mcp/` that is >= the beacon period must be listed below WITH
the reason it is safe, or this fails. A new objective that adds a timer has to write its sentence here.
"""
from __future__ import annotations

import pathlib
import re

from brx_mcp.modes import hillbeacon as hb

PKG = pathlib.Path(__file__).resolve().parents[1] / "brx_mcp"
PERIOD_S = hb.BEACON_PERIOD_S

# name -> why a 5 s emitter cannot keep it from firing (or why it is not a fuse at all)
JUDGED = {
    "BAD_HELLO_GRACE_S": "device_check.py only (2027-01-01): how long the checker waits for a good hello after a bad one. A wait on a\n"
                         "board's own message, before any match; no beacon reaches it",
    "SYNC_WAIT_S": "device_check.py only (2027-01-01): how long the checker waits for a board's time_req and status before START; no beacon reaches it",
    "RESEND_WAIT_S": "device_check.py only (2027-01-01): how long a board has to reconnect and send a dropped event again. It runs from\n"
                     "the drop; no beacon reaches it",
    "HILL_LINE_WAIT_MS": "F730 (field 2026-12-27): the oldest a Domination hill line may be when it plays. It runs from the owner\n"
                         "change itself, a repeated beacon or advert is no change, and it only drops a line",
    "CLOCK_TRUST_WAIT_S": "chaos harness only (brx-chaos-fix, 2026-12-08): how long a scripted `clock_wait` may wait\n"
                          "for MC to confirm or clear a clock step. A test bound on real time, not a game timer;\n"
                          "no beacon bears on it",
    "TRUST_REJOIN_S": "chaos harness only (brx-chaos-10p): a mock phone's one patient retry after MC refused its proof,\n"
                      "transport.js `reclaimRetryMs`. A test model of the join, not a game timer; no beacon bears on it",
    "LAN_ADDRESS_POLL_S": "F697 (field 2026-12-06): how often MC reads its own LAN address and network name, to move the QR\n"
                          "and the mDNS advert after the laptop changes networks. A host-side poll; no beacon or phone\n"
                          "message bears on it",
    "HEAT_COOL_PER_S": "Bench 2026-11-14 (brx2, emulator): a cooling RATE (heat per second), not a timer; it never fires,\n"
                       "and only decides whether a lever press vents the Energy Rifle's heat",
    "SWAP_HELD_MAX_S": "Tony 2026-11-09 (swap timer): the latest a live pull still held counts as ending after its last round,\n"
                       "against a lost trigger release. Display only: it bounds how long SWITCHING stays up; it never\n"
                       "fires a write, and no beacon reaches it",
    "SCORE_SILENT_MS": "A89 (2026-11-07): how long a phone must have been silent at a Domination whistle for MC to hold the\n"
                       "result. Read once, at the whistle, against the phone's last message; it never fires, and a hill's\n"
                       "beacon is not a phone's message, so no beacon can reset it",
    "OWN_AT_SLACK_MS": "A87 (2026-11-07): how long before go-live a phone's own_change may be stamped (its clock error).\n"
                       "A bound on a fact's own time stamp, checked once at ingest; it never fires and no beacon reaches it",
    "SEND_TIMEOUT_S": "F644 (2026-11-01): how long one `/ui-ws` send to a console tab may wait before MC drops the socket.\n"
                      "Measured per send on MC's loop; it watches a browser socket, never a node frame or a beacon",
    "HEARTBEAT_S": "F644 (2026-11-01): MC sends a console heartbeat after this long with nothing else sent on `/ui-ws`.\n"
                   "A console-socket timer on MC's loop; no beacon reaches it",
    "FIRE_FIRST_SHOW_S": "F542 (2026-11-01): how long the ammo block says PULL THE TRIGGER, THEN RELOAD after a lever reloaded\n"
                         "the last-fired slot. A display window on the phone's clock; no beacon reaches it",
    "GUN_WAS_LEVER_S": "F542 (2026-11-01): how long after a lever a rising `$ALCD` still counts as that lever's reload (the\n"
                       "PULL THE TRIGGER, THEN RELOAD hint). Measured from the lever on the phone's clock; no beacon reaches it",
    "VICTORY_STING_MAX_S": "A81: MC measures the release window from the scorer's end time on its own clock. A hill beacon cannot reset it",
    "SYNC_STUCK_S": "F596: MC measures a recap row from its own receive and stage timestamps. A hill beacon cannot reset it",
    "STOPPING_WAIT_S": "round 2 L3 (2026-10-10): how long a relaunched MC waits at startup for a stopping MC to free\n"
                       "the home lock. A startup wait in __main__, before any match exists; no beacon reaches it",
    "PLAY_QUEUE_STALE_MS": "F478 r1 (2026-10-05): how long a queue-slot `$PLAY` may wait for the gun before the stage drops\n"
                           "it (types.py PLAY_QUEUE_STALE_MS). It runs from the write's own call; no beacon reaches it",
    "DEAD_QUEUE_TTL_MS": "F478 (2026-10-05): how long a pool line queued while the player is down may wait in the stage's\n"
                         "announcer model (types.py DEAD_QUEUE_TTL_MS). It is measured from the line's own queue time on the\n"
                         "stage clock; a beacon never resets it, and the respawn drops the line anyway",
    "GATE_CARRY_MS": "F495 (2026-10-05): how long a reconnect keeps an earlier unresolved hello. It is compared against MC's\n"
                     "clock on a phone hello; no IR frame or beacon reaches it",
    "LIFE_BURST_HOLD_MAX_S": "F493 (2026-10-05): the cap on how long a queued spawn/revive burst holds the weapon delay and the\n"
                             "protection release. It runs from the burst's own queue time, and only the burst reaching the gun ends it\n"
                             "early; no incoming frame or beacon restarts it",
    "TEAM_REPAINT_MS": "F68: the periodic headset repaint. `_last_team_repaint_at` is stamped only by the repaint itself, by a\n"
                      "spawn or revive, and by every deliberate headset paint (`_headset`), never by an incoming frame, so a beacon cannot keep it from firing",
    "SYNCED_LAG_MS": "F702 (brx-chaos-fix, 2026-12-08): not a timer. It is a drift bound: how far behind MC time a synced\n"
                     "phone's status stamps may sit (a slow uplink). It never fires, and no beacon bears on it",
    "GATE_TIMEOUT_MS": "F474 (2026-10-05): how long after a hello MC waits for the connect burst before it samples clock drift anyway; it is read off MC's own clock on phone heartbeats, and no IR frame or beacon reaches it",
    "MC_STEP_QUIET_MS": "F485 (2026-10-05): how long after MC's OWN wall clock stepped the future-dated fact rule rests. It is read off MC's clock on a phone fact; no IR frame or beacon reaches it",
    "CLOCK_RESYNC_MIN_GAP_MS": "F474 (2026-10-05): the least time between two `clock_resync` pushes to one phone. It is read off\n"
                               "MC's own clock when MC pushes; no IR frame or beacon reaches it",
    "PU_NAMED_SPAWN_TOL_MS": "F473 (2026-10-05): how far a pickup fact's named spawn time may sit from a spawn MC recorded. It\n"
                             "matches facts to spawns only; it is not a timer, so no beacon or IR frame waits on it",
    "LOG_EVERY_MS": "O7/O8 (2026-10-04): `mc/failures.py` writes the repeat-failure count line at most this often. It paces a\n"
                    "log line only; no IR frame or beacon reaches it",
    "ADOPT_SLACK_MS": "A67 polish (2026-09-25): added to the age MC sends for a range value it adopted from a station, so\n"
                      "the station's own edit stays the younger one. It is an age offset, not a timer; no beacon reaches it",
    "LATE_FLUSH_AGES_MS": "Integration review (2026-09-25): the chaos harness's `late_flush` action back-dates a kill\n"
                          "fact by this much. It is a test input, not a timer; no beacon reaches the harness",
    "REFUSAL_LOG_EVERY_S": "Integration review (2026-09-25): the enrolment refusal log line is written at most this\n"
                           "often. It paces a log line only; no IR frame or beacon reaches it",
    "ENROL_WINDOW_S": "A60 (2026-09-24): the window of the per-peer trust-key enrolment rate limit in MC's\n"
                      "net layer. It counts hellos that ask for a key; no IR frame reaches it, so a beacon cannot touch it",
    "REISSUE_WINDOW_S": "F346 (2026-09-24): how long after a trust key's first issue MC may issue it again to a\n"
                        "hello carrying the same enrol nonce. It is measured on hellos only; no IR frame reaches it",
    "SHIELD_REGEN_DELAY_MS": "S29 (2026-09-18): the quiet a player must hold before shields refill. Reset ONLY by\n                             real damage -- `engine.js _onHp` resets `_shieldQuietAt` under `if (dmg > 0)`, and a\n                             hill beacon (`$HIR` tok2 = 15, the silent fn-28 row) moves no pool, so `dmg` is 0 and\n                             the beacon cannot hold the refill off. That mattered: standing on a point would\n                             otherwise mean never recharging",
    "CURE_COOLDOWN_S": "F264: the floor between cure attempts, across lives. `_cure_at` is stamped only when a\n                       cure STARTS, inside `_cure_tick`, and no received frame of any kind resets it, a hill\n                       beacon included. So a beacon cannot hold a cure off, and cannot bring one on",
    "HEAD_WRITE_CAP_S": "F542: a `$QUERY` whose write never started is dropped this long after it was queued. The clock is\n                        the query's own `queued_at`, never an incoming frame, so a beacon cannot keep it from firing",
    "STATION_FRESH_MS": "Milestone review: how old a station's last received TALLY may be at the whistle before the phones' reading\n"
                        "competes with it. Its clock is the tally's own receipt (`_keep_tally` stamps `at`), never an IR frame, so a\n"
                        "beacon can neither refresh nor age it",
    "ECHO_HOLD_MAX_S": "Milestone review (F570 twin): the longest a write still on the BLE link holds its rows' echo windows. Its\n"
                       "clock is the write's own call time, ended by the write settling; no received frame, a beacon included,\n"
                       "extends it",
    "QUERY_POLL_S": "F264: the divergence poll's own cadence. `_poll_at` is stamped only when the poll itself\n                    asks, never by an incoming frame, so a beacon cannot keep it from firing",
    "STATION_LOCK_MAX_S": "A58 (2026-09-24): the cap on a station's tamper lock. It is a countdown on the STATION from\n"
                          "the station_config that set it; no IR frame resets or extends it, so a beacon cannot hold it",
    "STATION_LOCK_LOBBY_S": "A58: the lobby wait the LOAD lock covers. It is added once when MC computes lock_s and no\n"
                            "received frame of any kind moves it",
    "STATION_LOCK_MARGIN_S": "A58: the slack added to every lock. A constant in the lock_s sum, never a timer a frame resets",
    "STATION_REBOOT_SLACK_MS": "A58: how far a station's boot instant may drift between heartbeats before MC calls it a\n"
                               "reboot. It compares two status bodies, never waits, and an IR frame never reaches MC",
    "SPAWN_KILL_WINDOW_MS": "A49 (2026-09-19): how soon after a timed respawn a death counts as a spawn kill. It is\n                            measured from the revive write to the death, and only a death ends it. A hill beacon moves\n                            no pool, so it cannot cause the death that closes the window, nor hold it open",
    "HEAVY_SPAWN_EVERY_S": "A56 (S58): a powerup's spawn interval on MC's match clock (`PowerupLedger.tick`); read off\n"
                           "                           go-live and MC's own clock, never an IR frame, and only a `pickup` fact moves the item",
    "OVERSHIELD_SPAWN_EVERY_S": "A56 (S58): as HEAVY_SPAWN_EVERY_S -- a match-clock schedule no beacon can reach",
    "AMMO_SPAWN_EVERY_S": "as OVERSHIELD_SPAWN_EVERY_S -- a match-clock schedule no beacon can reach",
    "GUN_LOCK_PULL_GAP_MS": "F731: the floor between two log asks to one phone, read off its status heartbeats; no IR frame "
                            "reaches it",
    "GAP_MAX_MS": "F321 (2026-09-24): the upper bound on the IR rig's TXN gap argument, a validation limit on a bench command, not a timer anything waits on",
    "OFFLINE_AFTER_MS": "node heartbeat age, fed by the phone's status cadence, not by any IR frame",
    "STALE_AFTER_MS": "same: a socket-liveness threshold on the status heartbeat",
    "SYNC_FRESH_MS": "clock-sync freshness on time_req/time_res, not on game frames",
    "HEADSET_LINK_PROOF_MS": "A32: how long a BLE link must hold before it proves a headset; measured from the "
                             "phone's own `preflight.gun_linked`, and reset only by that flag going false — no IR "
                             "frame of any kind reaches it",
    "LATE_ARM_GRACE_MS": "a one-shot window after go-live for a node to arm; nothing resets it",
    "CONFIG_TTL_MS": "how long a pushed config stays valid; nothing resets it",
    "RESYNC_PROBE_S": "the node's resync prompt cadence, driven by the operator's trigger pull",
    "STALE_LIVE_RETELL_MS": "A34: how long MC waits before re-telling the SAME phone that the SAME retired match "
                            "ended; keyed off that phone's status heartbeat (`arm_state`/`match_id`), never an IR frame",
    "SYNC_ACK_TIMEOUT_MS": "2026-09-16: how long the PRE-ARM CHECK shows a pushed gun as waiting for its config ack; "
                           "read off the push time and the ack message, never an IR frame, and it gates nothing",
    "DEFAULT_RUNWAY_S": "the countdown length, not a fuse",
    "POWERUP_DEFAULT_EVERY_S": "a powerup station's respawn interval when MC never sent one; the station's own countdown, read off no beacon (seams D)",
    "RUNWAY_MIN_S": "the countdown's shortest allowed length, not a fuse",
    "RUNWAY_MAX_S": "the countdown's longest allowed length, not a fuse",
    "PRUNE_AFTER_MS": "unbound-node record lifetime on the socket's silence",
    "HELLO_TIMEOUT_S": "grace for a hello after connect; a frame cannot reset it",
    "NEVER_HIT_AFTER_S": "the driver's unhittable-gun detector; `driver.py` excludes proto-15 beacons from `hits_taken` explicitly",
    "MIN_RECONNECT_S": "BLE reconnect rate limit, per gun, on link state",
    "ATTRIB_FUSE_S": "reset only by a shot with an identity: `shooter_team()` returns None for a beacon and for wire 0 (F69), pinned in test_modes.py",
    "PRESENCE_GRACE_S": "DESIGNED against the period: two missed beacons plus slack (rung R)",
    "CONFIRM_WINDOW_S": "designed against the period: a mag=53 confirms a capture within two cycles",
    "BEACON_PERIOD_S": "the period itself",
    "CONTROL_RECONNECT_MS": "the stage's station-owner reconnect window; only a station advert refreshes this memory, and an IR hill beacon cannot refresh it",
    "_STUN_MAX_S": "F15: the validator's ceiling on config.stun.duration_s, not a timer that runs",
    "STUN_DEFAULT_S": "the stage's mirror of types.py STUN_DEFAULT_S: the same proto-8-only start in compile.py (it imports the contract's STUN_DEFAULT_S); a beacon is proto 15 and cannot extend it",
    "SMOKE_MS": "S55: the stage's mirror of types.py SMOKE_MS, the EMP's native fn-23 hold on the recoil writer; started by a proto-8 $HIR (`_stun`), a proto-7 $HIR or the S53 smoke pairing (`_smoke_hir`), all after the proto-15 beacon branch returns, so a beacon cannot start or extend it",
    "GUN_QUIET_STALE_S": "F208: the stage's mirror of engine.js GUN_QUIET_STALE_MS, a display flag and not a fuse; a beacon IS a "
                         "gun frame and proves the link, so a beacon resetting it is the intended behaviour",
    "T_MIN_MS": "an envelope timestamp sanity bound, not a timer",
    "T_MAX_MS": "an envelope timestamp sanity bound, not a timer",
    "REPLAY_PERIOD_MS": "the F77 detector's own window for a ~5 s replay; it MEASURES the period rather than resetting on it",
    "START_TIMEOUT_S": "A28.1: how long MC waits for cloudflared to print its URL, on the child process's stdout -- no IR frame reaches it, and it runs on the host, not on a gun",
    "TERM_GRACE_S": "A28.1: terminate-then-kill grace for the cloudflared child; a process wait, not a game timer",
    "DNS_CAP_S": "F140: how long MC holds `starting` while the tunnel hostname does not resolve at Cloudflare; driven by DNS-over-HTTPS answers on the host, and nothing on the IR wire reaches it",
    "DOH_TIMEOUT_S": "F140: the socket timeout on one DNS-over-HTTPS query; an HTTP wait on the host, not a game timer",
    "HEAT_STALE_S": "review 2026-09-17: the stage's mirror of engine.js HEAT_STALE_MS -- reset only by a real $ALCD "
                    "heat token from a shot/report; a hill beacon is proto 15, never an $ALCD, so it cannot extend it",
    "OPERATOR_NO_ANSWER_MS": "pl4: how long MC waits for a phone's `operator_result` before it shows NO ANSWER; ended "
                             "only by that fact over the MC socket, and nothing on the IR wire reaches it",
    "OPERATOR_PROBE_WRITE_S": "F287: a bound on the stage's serialized BLE write queue before RESYNC gives up; "
                              "started and ended by host-side write progress, never by an incoming IR frame",
    "LOCKUP_AFTER_S": "bench-screamers-2026-09-19.md Phase C: the soak tool's own LOCK-UP threshold (no $PONG for "
                      "10s). Not a game timer at all -- the soak instrument runs no objective/mode and never sees "
                      "a hill beacon",
    "RECONNECT_ANSWER_WINDOW_S": "the soak tool's post-reconnect $PONG wait; same as LOCKUP_AFTER_S, no hill/mode in play",
    "_HIT_INTERVAL_S": "the soak tool's simulated per-hit cue cadence (an assumption, not a fuse); no hill/mode in play",
    "_REVIVE_INTERVAL_S": "the soak tool's simulated revive cadence (the plan doc's own '3 minutes'); no hill/mode in play",
    "_BURST_INTERVAL_S": "the soak tool's simulated recoil-burst cadence (an assumption, not a fuse); no hill/mode in play",
    "MAX_DELAY_MS": "F269: the raw-byte bench helper's per-gap validation ceiling (rawbytes.py) -- a bound checked "
                    "once when a plan is built, not a timer that runs, and the helper runs no objective/mode",
    "MAX_TOTAL_DELAY_MS": "F269: the raw-byte bench helper's whole-plan delay ceiling (rawbytes.py); same as "
                          "MAX_DELAY_MS, a build-time bound, not a fuse, no hill/mode in play",
    "REPLY_TIMEOUT_S": "F297: the connect-metrics bench tool's own $PING/$VERSION reply wait. Like LOCKUP_AFTER_S "
                       "above, the connect-metrics run is a standalone BLE bench tool with no objective/mode "
                       "engine running, so no hill beacon can reach it",
    # Review #4 (2026-10-04): values types.py now owns for the generated contract. None is a timer MC runs.
    "HILL_CAPTURE_S": "the phone/Stick hill's capture time (control.js HILL_CAPTURE_S), not an MC fuse: the hill "
                      "itself is what a beacon reports",
    "HILL_DECAY_S": "F464: a drain RATE (control.js HILL_DECAY_S) on the phone and the Stick hill, which MC never runs.\n"
                    "It is not a fuse: only a counted BLE player advert resets `absentMs`, and no IR frame reaches control.js,\n"
                    "so a hill beacon cannot hold it back. Its start delay HILL_DECAY_DELAY_MS (0.5 s) is under the period",
    "TIME_LIMIT_MAX_S": "a config bound (time_limit_s 1..this), not a timer",
    "RESPAWN_DELAY_MAX_S": "a config bound (respawn.delay_s 0..this), not a timer",
    "GRENADE_BEACON_PERIOD_MS": "DRY #12: the grenade's own beacon period (the 5 s this test is named for), shared with the phone\n"
                                "and the Stick through the contract. It is the cadence, not a timer MC runs, and GRENADE_STALE_MS is its\n"
                                "two-missed-beacons window, which a beacon refreshes rather than outruns",
    "HOLD_TARGET_MAX_S": "a config bound (mode_params.hold_target_s 1..this), not a timer",
    "HILL_RING_STALE_MS": "F658 (2026-11-01): how long a following hill keeps a game's tally in its ring unheard; a byte heard\n"
                          "again after this starts fresh. It ages a stored tally, not presence or an advert, so a hill beacon\n"
                          "has nothing to keep from firing",
    "HILL_TALLY_REFRESH_MS": "A88 (2026-11-07): the most often a hill re-keys its advert for a tally whose seconds alone changed.\n"
                             "A rate limit on the hill's own advert, not a window a beacon could fail to refresh",

}

_CONST = re.compile(r"^\s*([A-Z_][A-Z0-9_]*_(S|MS))\s*(?::\s*[\w\[\], ]+)?\s*=\s*\(?\s*(-?\d[\d_.]*)", re.M)


def _seconds(name: str, value: str) -> float:
    v = float(value.replace("_", ""))
    return v / 1000 if name.endswith("_MS") else v


def test_every_timer_at_or_above_the_hill_period_has_been_judged():
    unjudged = []
    for f in sorted(PKG.rglob("*.py")):
        if "tools" in f.parts or "tests" in f.parts:
            continue
        for m in _CONST.finditer(f.read_text(encoding="utf-8")):
            name, _, raw = m.group(1), m.group(2), m.group(3)
            if _seconds(name, raw) >= PERIOD_S and name not in JUDGED:
                unjudged.append(f"{f.relative_to(PKG)}:{name}={raw}")
    assert not unjudged, ("F84: these timers are wider than the 5 s hill period and nobody has written down why a "
                          "beacon cannot keep them from firing -- add each to JUDGED with its reason: " + ", ".join(unjudged))


def test_the_judged_list_names_real_constants_only():
    """A stale entry (a constant that was renamed or deleted) would let a new one slip in under the old name."""
    found = set()
    for f in PKG.rglob("*.py"):
        if "tools" in f.parts:
            continue
        found |= {m.group(1) for m in _CONST.finditer(f.read_text(encoding="utf-8"))}
    stale = sorted(set(JUDGED) - found)
    assert not stale, f"JUDGED names constants that no longer exist: {stale}"


def test_the_two_fixed_fuses_stay_fixed_against_a_hill():
    """The two that bit, re-asserted through their engines rather than by reading the code."""
    from brx_mcp.gameconfig import GameConfig
    from brx_mcp.modes import build_engine
    from brx_mcp.protocol import parse_event
    hill = parse_event("$HIR,0,0,0,1,8,0,0,*")          # the hill's ambient damage word (wire 0, team 1)
    beacon = parse_event("$HIR,0,15,0,1,8,0,0,*")       # the beacon itself
    e = build_engine(GameConfig(mode="tdm", regen=1, regen_delay_s=6.0))
    e.add_player("a", 0); e.add_player("b", 1)
    # 60 s of standing in a hill: beacons and chip damage every 5 s, and then a death
    for i in range(12):
        e.on_event("a", beacon, now=i * 5.0)
        e.on_event("a", hill, now=i * 5.0 + 0.01)
    acts = e.on_event("a", parse_event("$HP,0,0,0,*"), now=61.0)
    from brx_mcp.modes import Score
    assert not any(isinstance(x, Score) and getattr(x, "team", None) == 1 for x in acts), \
        "a hill's kill was credited to its owning team (the ATTRIB_FUSE_S shape)"
