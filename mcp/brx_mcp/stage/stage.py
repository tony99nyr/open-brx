"""GunStage: the engine behind the stage page. No HTTP in here, so tests drive it directly.

It owns ONE gun link (a `ConnectionManager` alias -- real bleak or `fake.FakeConnectionManager`), an
optional IR emitter (`irbridge.IRBridge`, or None), and the compiled bundle for the chosen profile.
Actions write the SAME frames the phone engine writes (`app/src/engine.js`): spawn/revive tails, the
`cues` + `leds` of an event with their holds, the A11.6 headset sequences under a generation counter,
the A11.7 gun-body health band. `poll()` reads what the gun says back and, with auto-react on, plays
the victim-side overlay the phone would (hit flash, low-health alert, death blink, respawn) -- so a
real IR shot from the emitter shows the whole picture, firmware + ours, on the bench.
"""
from __future__ import annotations

import re

import asyncio
import contextvars
import math
import pathlib
import random
import time
import dataclasses as _dc
from collections import deque
from typing import Any, Awaitable, Callable, Literal, NotRequired, TypeGuard, TypedDict

from .. import beacon as _beacon
from .. import poolgauge as _pg
from .. import sounds as _snd
from .. import voices as _voices
from ..gameconfig import VOICE_PACKS
from ..irbridge import encode_word
from ..mc import frames as _mc_frames
from ..mc import presentation as _pres
from ..mc.compile import _SIR_GRANT, _SIR_NO_POOL, HEALTH_PRESETS, Compiler, derived_health_preset, resolve_health_preset
from ..mc.state import default_config
from ..mc.types import HILL_CLAIMABLE_TIDS, STATION_ID_MAX
from ..mc.types import ADVERT_CONTROL_STATE, ADVERT_ROLE, STATION_TEAM_ANY
from ..mc.types import PLAY_FILLER_IDS
from ..mc.types import OBJECTIVE_MODES, OWNERSHIP_SCORED_MODES
from ..mc.types import BEACON_DEDUPE_MS, HILL_BEACON_PROTO, HILL_CAPTURE_MAG, HILL_MAG, HILL_REFUSED_TID, HILL_WAS_NEUTRAL_MAG
from ..mc.types import DEATH_LATCH_MS, FrameBundle, GameConfig, Player, RespawnProfile, SPAWN_KILL_WINDOW_MS, STATION_SOURCES
from ..mc.types import (  # seams review 2026-10-10 #3: the engine tunables, one copy shared with app/src
    ACC_CEILING_IDX,
    ACC_HOLD_MS,
    ACC_VERIFY_GRACE_MS,
    ACC_WRITE_MIN_GAP_MS,
    ANNOUNCE_AUDIO_LATE_DEFAULT_MS,
    ANNOUNCE_DEFAULT_CLIP_MS,
    ANNOUNCE_GAP_MS,
    CALLOUT_NAME_GAP_MS,
    CONTROL_RECONNECT_MS,
    CONTROL_STALE_MS,
    DEAD_QUEUE_TTL_MS,
    DEATH_BODY_STOP_MARGIN_MS,
    DEATH_BODY_STOP_MIN_LEFT_MS,
    DEATH_LATE_WRITE_MS,
    DOT_ECHO_MS,
    DOT_KILL_MS,
    EVENT_MIN_GAP_MS,
    GRENADE_STALE_MS,
    HILL_CALLOUT_MIN_MS,
    HILL_TICK_LOSING_MS,
    HILL_TICK_MS,
    HURT_DEBOUNCE_MS,
    HURT_MAX_WAIT_MS,
    LOW_HEALTH_HP,
    MEDAL_GAP_MS,
    MUST_HEAR_MAX_STOPS,
    PAIN_GAP_MS,
    PAIN_STALE_MS,
    PLAY_GAP_MS,
    PLAY_SETTLE_MS,
    PLAY_QUEUE_STALE_MS,
    PRESENCE_EXPIRY_MS,
    PRESENCE_SIGHT_WINDOW_MS,
    PROBE_LIFE,
    QUERY_FRAME,
    RARE_GUARD_MS,
    READOUT_COALESCE_MS,
    RECOIL_CLEAN_ROUNDS,
    RECOIL_HEAVY_EXTRA_ROUNDS,
    RECOIL_REF_DMG,
    RECOIL_RELEASE_MARGIN_MS,
    RECOIL_SETTLE_MIN_MS,
    RELOAD_NAG_EVERY,
    RELOAD_NAG_FIRST,
    SELF_HIT_ECHO_MS,
    SHIELD_CHARGING_MIN_MS,
    SHIELD_LOOP_MS,
    SHIELD_REGEN_DELAY_MS,
    SHIELD_REGEN_GRANTS,
    SHIELD_REGEN_MAX_GRANTS_SLACK,
    SHIELD_REGEN_STEP_MS,
    SMOKE_MS,
    SMOKE_PAIR_MS,
    STUN_DEFAULT_S,
    STUN_PLAY,
    TEAM_REPAINT_MS)

# Milestone round 4 (Codex): the groups the CURRENT write has sent. A context variable, so two writes on the link at once
# (each in its own task) never count each other's groups: a write that failed unsent while another sent still restores.
_WRITE_SENDS: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar("stage_write_sends", default=None)
_WRITE_FRAME_SENT: contextvars.ContextVar[Callable[[str], None] | None] = contextvars.ContextVar("stage_write_frame_sent", default=None)



def _recoil_recovery(v) -> dict | None:
    """engine.js `recoilRecovery` (F662 R2): a catalogue `recoil.recovery` block as numbers, or None. All three finite,
    0 < min_ms <= max_ms and per_round_ms >= 0, or the weapon keeps today's rule. PURE."""
    if not isinstance(v, dict):
        return None
    # real numbers only, as engine.js since the 2026-11-06 review: null, true and "500" are malformed, not 0, 1, 500
    vals = [float(x) for k in ("per_round_ms", "min_ms", "max_ms")
            if isinstance(x := v.get(k), (int, float)) and not isinstance(x, bool)]
    if len(vals) != 3:
        return None
    per, lo, hi = vals
    if not all(math.isfinite(x) for x in (per, lo, hi)):
        return None
    if per < 0 or not (lo > 0) or hi < lo:
        return None
    return {"per_round_ms": per, "min_ms": lo, "max_ms": hi}

class Advert(TypedDict):
    """One decoded phone beacon advertisement at the stage JSON boundary."""

    role: str
    id: int
    kind: str | None
    team: int
    state: int
    value: int
    seq: int
    game: int
    threshold: int
    taker: int
    scope_kinds: int   # A86: a player's scope (beacon.js `scopeKinds`/`scope`); 0 on a station
    scope: int


class StationEntry(Advert):
    present: bool
    rssi: int
    seen_at: float
    advertising: bool


class HillState(TypedDict):
    owner: int
    at: float
    from_neutral: bool
    source: NotRequired[str]
    site: NotRequired[int]
    progress: NotRequired[int]
    holding: NotRequired[int | None]
    contested: NotRequired[bool]
    rising: NotRequired[bool]
    falling: NotRequired[bool]
    on_point: NotRequired[bool]
    letter: NotRequired[str | None]   # Domination: MC's name for the point (hill.js `letterOf`)


class StunnedState(TypedDict):
    at: float
    until: float
    ammo: dict[int, list[int | None]]


class ArmPending(TypedDict):
    """engine.js `_armPending`, in seconds. `until`: protection ends this long after `at`. `shot_ends`: the
    gun's first shot ends it too (the legacy path only). `off`: write `spawn_protect_off` at the end.
    `shield`: a station life shows the headset shield, so `shield_off` goes out at the end."""
    at: float
    until: float
    shot_ends: bool
    off: bool
    shield: bool


class DotTickSpec(TypedDict):
    """engine.js `_dotSpec`'s return: one poison protocol's tick numbers, in the units the stage works in
    (SECONDS, not the bundle's milliseconds)."""
    per: int
    tick_s: float
    dur_s: float


class PoisonState(TypedDict):
    """S16 (spec/node.md §3.17): the poison stack in flight, engine.js `poison`. `by` is the applier who
    started or last refreshed the stack -- the one a lethal tick credits."""
    proto: int
    per: int
    tick_s: float
    dur_s: float
    at: float
    until: float
    next_at: float
    by: dict[str, int]
    ticks: int
    cue_pending: NotRequired[bool]   # polish 2026-10-03 (engine.js `cuePending`): `poisoned` waits for a pool frame that says we live


class DotEchoState(TypedDict):
    """engine.js `_dotEcho`: {at, pool, n} of the last poison tick write. `pool` is 'health'/'armor'/'shield'
    and `n` is the tick's size before the floor at 0."""
    at: float
    pool: str
    n: int


class DotKillState(TypedDict):
    """engine.js `_dotKill`: {at, num, team} of the last poison tick write, read by the death path within
    DOT_KILL_S -- the credit for a death the tick itself caused."""
    at: float
    num: int
    team: int


class Profile(TypedDict):
    mode: str
    preset: str | None
    gun: str
    headset: str
    night: bool
    tid: int
    environment: Literal["indoor", "outdoor"]
    voice: str
    voice_slots: dict[str, str]
    station_source: str | None
    stun: int | None
    shields: bool
    max_shield: int | None


class WalkStep(TypedDict):
    id: str
    title: str
    look: str
    action: str
    args: dict[str, object]
    needs_ir: bool
    available: bool


class WalkState(TypedDict):
    steps: list[WalkStep]
    i: int
    verdicts: dict[str, dict[str, object]]
    started: float
    done: bool
    profile: Profile
    summary: object


def _is_game_config(value: object) -> TypeGuard[GameConfig]:
    """Narrow the MC JSON payload before it reaches the typed compiler boundary."""
    if not isinstance(value, dict):
        return False
    required = ("config_id", "mode", "environment", "night", "time_limit_s", "respawn",
                "scoring", "health", "teams")
    return all(key in value for key in required) and isinstance(value.get("teams"), list)


def _int_value(value: object) -> int:
    """Apply the same integer coercion as ``int(value)`` after narrowing an untrusted page value."""
    if isinstance(value, (str, bytes, bytearray, int, float)):
        return int(value)
    raise TypeError(f"expected an integer value, got {type(value).__name__}")


def _set_profile_field(profile: Profile, key: str, value: object) -> None:
    """Assign a validated selector value without losing the profile's heterogeneous field types."""
    if key in ("mode", "gun", "headset", "voice"):
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        if key == "mode":
            profile["mode"] = value
        elif key == "gun":
            profile["gun"] = value
        elif key == "headset":
            profile["headset"] = value
        else:
            profile["voice"] = value
    elif key == "environment":
        if value not in ("indoor", "outdoor"):
            raise ValueError("environment must be indoor or outdoor")
        profile["environment"] = value
    elif key == "preset":
        if value is not None and not isinstance(value, str):
            raise ValueError("preset must be a string or null")
        profile["preset"] = value
    elif key == "night":
        profile["night"] = bool(value)
    elif key == "shields":
        profile["shields"] = bool(value)          # S29: the shields preset, so the bench can rehearse a recharge
    elif key == "max_shield":
        # S45: a bare numeric shield override, independent of `shields` -- rehearses a non-zero
        # `$PSET` t5 ceiling ON TOP of an ordinary armoured game, which `shields=True` alone cannot
        # express (it also zeroes armour). Applied after `shields` in `recompile()`.
        if value is not None and not isinstance(value, int):
            raise ValueError("max_shield must be an integer or null")
        profile["max_shield"] = value
    elif key == "tid":
        profile["tid"] = _int_value(value)
    elif key == "voice_slots":
        if not isinstance(value, dict):
            raise ValueError("voice_slots must be an object {role: sound id}")
        profile["voice_slots"] = value
    elif key == "station_source":
        if value is not None and not isinstance(value, str):
            raise ValueError("station_source must be a string or null")
        profile["station_source"] = value
    elif key == "stun":
        if value is not None and not isinstance(value, int):
            raise ValueError("stun must be an integer or null")
        profile["stun"] = value
    else:
        raise ValueError(f"unknown profile key {key!r}")

# Frames kept here on purpose (seams review 2026-10-10 #3, class c): SFLASH, PLAYX and PARSER_RESET are wire frames that
# other modules also spell (modes/driver.py, gameconfig.py END_SEQUENCE, app play-queue.js and brxlink.js), so the
# contract is not their one owner. test_stage_constants.py pins each one against engine.js.
TRIGGER_HOLD = "$BMAP,0,98,,,,,*"
ALT_UNBOUND = "$BMAP,1,98,,,,,*"
ALT_RELOAD = "$BMAP,1,97,,,,,*"    # engine.js ALT_RELOAD: Easy Reload keeps ALT on the gun's reload (fn 97)
SFLASH = "$SFLASH,*"
PLAYX = "$PLAYX,0,*"           # engine.js PLAYX: stop whatever line the gun is speaking (used only to PREEMPT our own hill callout)
MELEE_PRESS_S = 0.3                         # ammo.js MELEE_PRESS_MS: a swing's slot-4 `$ALCD` follows its press within this
MELEE_NOT_READY_DEFAULT = "N92"             # engine.js MELEE_NOT_READY_DEFAULT (F665, Tony kept it at bench MN1)
PLAY_GAP_S = PLAY_GAP_MS / 1000             # F347 (types.py PLAY_GAP_MS): keep successive `$PLAY` writes at least 150 ms apart.
PLAY_SETTLE_S = PLAY_SETTLE_MS / 1000       # F678/F681 (types.py PLAY_SETTLE_MS): no `$PLAY` this soon after a stop or a disarm
# F264 (PROBE_LIFE, types.py): a dead gun ignores $LIFE unless token 1 is 0, so a bare $LIFE,0,0,0,* asks
# a SILENT dead gun to speak without healing or harming anything. THE HAZARD: a non-zero token 1 is the
# REVIVE path. Mirror this constant, never a helper that takes arguments -- the first argument anyone
# passes will be a heal. `test_stage_cure.py` asserts the frame the stage writes is byte-exactly this.
# F341 (engine.js / brxlink.js `PARSER_RESET`): the gun's parser reset (v4.32 code read; screamers A4 is its pending bench proof).
PARSER_RESET = "$*"
# F15: STUN_PLAY (types.py, engine tunables) is the cue on the gun that just went dark, sent PLAY_SETTLE_S after the disarm's zeros (F681).
EVENT_MIN_GAP_S = EVENT_MIN_GAP_MS / 1000          # types.py EVENT_MIN_GAP_MS: never two LED bursts inside a second
PAIN_GAP_S = PAIN_GAP_MS / 1000               # types.py PAIN_GAP_MS (A15.3): at most one pain grunt per 600 ms -- dropped, never queued
HURT_DEBOUNCE_S = HURT_DEBOUNCE_MS / 1000          # types.py HURT_DEBOUNCE_MS: hold the low-health write here so a killing hit (or a match
                                # end/panic/BLE drop) landing in the same window can cancel it before it reaches the gun
HURT_MAX_WAIT_S = HURT_MAX_WAIT_MS / 1000          # types.py HURT_MAX_WAIT_MS (F375): the low-health line is dropped past this after the crossing
# S29 the shield recharge (engine.js SHIELD_REGEN_*): quiet since the last damage, the `$LIFE` grant and its
# cadence, the grant cap, and the period the shield-down heartbeat replays on. SECONDS here, ms on the phone.
SHIELD_REGEN_DELAY_S = SHIELD_REGEN_DELAY_MS / 1000          # types.py SHIELD_REGEN_DELAY_MS -- Callsign's own 6.2-6.6 s (capture 2026-09-18)
SHIELD_REGEN_STEP_S = SHIELD_REGEN_STEP_MS / 1000           # types.py SHIELD_REGEN_STEP_MS -- one grant a second: 0 -> full in about 3 s
# F348 (engine.js SPAWN_SHIELD_FULL): a shields life starts at FULL shield. `$SPAWN` leaves the pool at 0 on hardware, so
# every spawn and revive burst ends with one additive `$LIFE,0,0,<max>,*`; the gun's `$HP` answer is that fill, not a
# recharge, and says nothing. The fill stays pending until a `$HP` shows the shield, with no time limit
# (`_hp_fill_check`, engine.js `_hpFillCheck`, review 2026-10-04).
SPAWN_SHIELD_FULL = True   # a bool: gen_contract.py exports no booleans, so this stays a second copy, pinned in test_stage_constants.py
SELF_HIT_ECHO_S = SELF_HIT_ECHO_MS / 1000      # F438 (types.py SELF_HIT_ECHO_MS): a pool frame this soon after a self-hit restore/revive is its echo
SHIELD_LOOP_S = SHIELD_LOOP_MS / 1000                # types.py SHIELD_LOOP_MS -- N74's own length, so a replay cannot stack
MEDAL_GAP_S = MEDAL_GAP_MS / 1000              # types.py MEDAL_GAP_MS
TEAM_REPAINT_S = TEAM_REPAINT_MS / 1000           # types.py TEAM_REPAINT_MS (F68): the periodic repaint of what the headset should show
READOUT_COALESCE_S = READOUT_COALESCE_MS / 1000       # types.py READOUT_COALESCE_MS (A16 §3.1): a repaint within this of the last WRITE only restarts the hold
# S42/F259 node-driven recoil (engine.js `_recoil*`, the `$TMP` t4 accuracy writer). ⚠ UNITS: these stay in WHOLE
# MILLISECONDS on purpose, like the audio model's: the writer compares `now - lastShotAt >= settleMs` and friends at
# their exact boundaries, and the stage's float-seconds clock would land a hair either side of them. So the writer
# reads `self._now_ms()` and every one of these is a plain copy of the engine's number (divisor 1).
GUN_IN_PLAY = list(_pres.GUN_IN_PLAY)
HEADSET_IN_PLAY = ["dark", "team"]
MODES = ["tdm", "ffa", "infection", "lms", "extraction", "koth", "domination"]   # koth (F102) and domination (2026-11-02): the selector modes with an objective source

# ---- King of the Hill audio (a FAITHFUL port of engine.js's HILL_CUES block + `_onHillBeacon`… , commit 4348721)
# The phone is the source of truth here and the stage exists to PREDICT it, so nothing below is redesigned:
# where the JS looks wrong it is ported wrong on purpose and reported instead.
#
# ⚠ UNITS. engine.js runs on `Date.now()` (MILLISECONDS); `self.now` here is `time.monotonic` (SECONDS), so
# every constant engine.js writes as an integer of ms is a float of seconds here. Getting this wrong is
# silent -- a 12000 s presence window never expires and a 1000 s tick never fires -- and the bench would
# read completely differently from the phone while both suites stayed green.
# Seams D: the hill beacon words are the contract's (types.py): HILL_MAG 8, HILL_CAPTURE_MAG 50 (the NEW owner),
# HILL_WAS_NEUTRAL_MAG 53 (~5 s later), on $HIR protocol HILL_BEACON_PROTO 15; a neutral point broadcasts team 2.
HILL_TICK_S = HILL_TICK_MS / 1000              # types.py HILL_TICK_MS 3000: the possession tick's cadence -- OUR clock, never the beacon's
# Presence expires on >= 2 MISSED beacons, not one: the beacon is clean at desk range (20+ consecutive at a flat
# 5.0 s) but goes intermittent at the edge of range (rung R), so a single miss is normal reception. Only a
# magnitude-8 hill beacon refreshes it -- F84: a respawn station's ~2.5 s period would otherwise keep a 12 s
# window permanently fresh and a hill nobody holds would tick forever.
HILL_PRESENCE_S = GRENADE_STALE_MS / 1000 # engine.js GRENADE_STALE_MS 12000
BEACON_DEDUPE_S = BEACON_DEDUPE_MS / 1000   # the F85 identity window (see `_on_rx`), in seconds
# K1 / F102: the SAME hill state sourced from a phone CONTROL POINT's BLE advert (kind 5) instead of a
# grenade's IR word. ⚠ The two sources' windows are different ON PURPOSE (engine.js `_hillTick` takes its
# window from `hill.source`): a grenade beacons once per ~5 s, so its presence is 12 s / two missed beacons;
# a BLE station advertises continuously, so its point goes stale on the §3 presence rule, 4 s.
CONTROL_STALE_S = CONTROL_STALE_MS / 1000          # types.py CONTROL_STALE_MS 4000
PRESENCE_EXPIRY_S = PRESENCE_EXPIRY_MS / 1000      # beacon.js `Presence` expiry (F522): a silent entry is present this long
CONTROL_LATCH_HEARD_S = PRESENCE_SIGHT_WINDOW_MS / 1000   # engine.js `_controlStation` heard() (F525): a latched point is heard this long
CONTROL_RECONNECT_S = CONTROL_RECONNECT_MS / 1000     # types.py CONTROL_RECONNECT_MS: remember an owner from the last advert for 30 s
HILL_CALLOUT_MIN_S = HILL_CALLOUT_MIN_MS / 1000       # types.py HILL_CALLOUT_MIN_MS: a floor between the transition lines (two phones on one id)
HILL_TICK_LOSING_S = HILL_TICK_LOSING_MS / 1000       # types.py HILL_TICK_LOSING_MS 1500: OUR point draining is quicker than the ordinary tick
GUN_SPAWN_WAIT_S = 1.5   # app/src/gunmodel.js SPAWN_WAIT_MS (emulator 2026-11-09, bench SR23); test_stage_constants pins the pair
GUN_SPAWN_AIR_S = 0.06   # engine.js GUN_SPAWN_AIR_MS: the `$SPAWN` frame's air time after its send (late is safe, early is the bug)
ENERGY_REFILL_LAG_S = 0.6  # ammo.js ENERGY_REFILL_LAG_MS (F669): the gun's own energy refill lands this long after reload_s
BUTTON_BOUNCE_S = 0.04  # engine.js BUTTON_BOUNCE_MS: an ALT or lever press this soon after that button's release is bounce
SWAP_HELD_MAX_S = 5.0    # engine.js SWAP_HELD_MAX_MS: a live pull still held ends no later than this after its last round (a lost release)
RARE_GUARD_S = RARE_GUARD_MS / 1000            # types.py RARE_GUARD_MS: a pool RISE inside this of a kill/redeploy/down/match_over moment is dropped
RARE_MOMENTS = ("kill", "redeploy", "down", "match_over")
# S57 (docs/ir-callouts.md, engine.js `IR_CALLOUT`): a dying gun's one presentation word over protocol-15 `$IRTX`. The
# magnitude is `base + the VICTIM's team id`: DOWN_BY names the killer, DOWN the victim. Pinned in test_stage_ammo_ports.py.
IR_CALLOUT = {"PROTO": 15, "SUBTYPE": 0, "DIRECTION": 100, "DOWN_BY": 21, "DOWN": 25}
CALLOUT_NAME_GAP_S = CALLOUT_NAME_GAP_MS / 1000     # types.py CALLOUT_NAME_GAP_MS: the victim's DOWN word goes this long after its DOWN_BY was written
# S16 (types.py DOT_ECHO_MS/DOT_KILL_MS, already ms there): a tick is one `$LIFE` write the node makes itself,
# and the gun answers a non-lethal one with `$HP` (bench 2026-09-09). DOT_ECHO_S is how long after that write
# an `$HP` that moves the tick's pool by exactly the tick (`dot_echo_matches`) reads as the tick's own echo,
# never a hit. DOT_KILL_S is the same window for a death: this soon after our own HEALTH tick, with nothing
# newer latched, the kill is the tick's.
DOT_ECHO_S = DOT_ECHO_MS / 1000
DOT_KILL_S = DOT_KILL_MS / 1000


def dot_echo_matches(echo: "DotEchoState", before: dict[str, int], after: dict[str, int]) -> bool:
    """engine.js `dotEchoMatches`: is this pool change exactly the echo of the tick `echo`? The tick's pool
    moved by `min(n, before)` (a negative floors at 0) and the other two pools did not move. PURE."""
    for k in ("health", "armor", "shield"):
        moved = before[k] - after[k]
        if k == echo["pool"]:
            if moved <= 0 or moved != min(echo["n"], before[k]):
                return False
        elif moved != 0:
            return False
    return True
# ADVERT_CONTROL_STATE: advert byte 10 is FLAGS (independent bits), not a packed phase field --
# so `rising` and `falling` CAN both be set, and that reads as direction UNKNOWN (§5d.3), never as either.
# STATION_TEAM_ANY (the contract) is advert byte 9, "neutral / any team".
# The 16-byte advert layout the phone's scanner decodes is beacon.py's codec (the Python twin of app/src/beacon.js);
# the stage only adapts it to its own JSON-boundary dict shape.
ADVERT_KIND = _beacon.KIND
_UNSET = object()              # engine.js `undefined` (distinct from `null`/None) for `_hillOwnerWhenSilenced`


def claimable(tid) -> bool:
    """control.js `claimable`: can this tid OWN a point at all? 0/1/3 only -- 4-7 are colours, not teams
    ($TID is masked to 2 bits), 255 is "any", and 2 is refused by F82 (a neutral hill broadcasts it)."""
    return tid in HILL_CLAIMABLE_TIDS


def encode_advert_uuid(role: str, id: int = 0, kind: str | int = 0, team: int = STATION_TEAM_ANY, state: int = 0,
                       value: int = 0, seq: int = 0, game: int = 0, threshold: int = 0, taker: int = 0,
                       scope_kinds: int = 0, scope: int = 0) -> str:
    """beacon.js `encodeUuid`, byte for byte: what a phone station puts on the air."""
    r = ADVERT_ROLE.get(role) if isinstance(role, str) else int(role)
    if r not in _beacon.ROLE_NAME:
        raise ValueError("role required (station|player)")
    return _beacon.encode(_beacon.ROLE_NAME[r], int(id), kind, int(team), int(state), int(value), int(seq), int(game),
                          threshold, int(taker), int(scope_kinds), int(scope))


def decode_advert_uuid(s: str) -> Advert | None:
    """beacon.js `decodeUuid`: the advert as the phone's scanner reads it, or None when it is not ours.
    The stage feeds an injected advert through THIS, never straight into the hill model, so the byte
    positions (team 9, flags 10, value 11) are exercised exactly as on the phone."""
    a = _beacon.decode(s)
    return Advert(**_dc.asdict(a)) if a else None
# F658 (A86): beacon.js `ANY_GAME_STATION_KINDS`, `stationEnabled` and `respawnStation`, for the cases the phone shares with
# the stage (app/test/fixtures/respawn-station-cases.json). The stage models no respawn station of its own (`station_advert`
# takes control points only), so these are the rule as a pure twin, pinned against the phone by
# mcp/tests/test_respawn_station_cases.py.
ANY_GAME_STATION_KINDS = ("respawn",)


def heard_by_player(advert: dict, game: int) -> bool:
    """beacon.js `Presence.observe`'s game scope: a player on byte `game` hears a station of another non-zero byte only when
    its kind serves any game (a respawn station, enabled by the player's own config instead)."""
    g = int(advert.get("game") or 0)
    return not (game and g and g != game) or (advert.get("role", "station") == "station" and advert.get("kind") in ANY_GAME_STATION_KINDS)


def station_enabled(entry: dict, config: dict, kind: str) -> bool:
    """beacon.js `stationEnabled`: the player's own `config.stations` lists this id WITH this kind. No list, no station."""
    rows = config.get("stations") if isinstance(config, dict) else None
    return any(isinstance(x, dict) and x.get("id") == entry.get("id") and x.get("kind") == kind for x in (rows if isinstance(rows, list) else []))


def respawn_station(stations: list[dict], config: dict, tid: int | None) -> dict | None:
    """beacon.js `respawnStation`: an enabled respawn station, not disabled, neutral or on team `tid`; a present one first,
    else the first (the strongest: `stations` arrives strongest first)."""
    mine = [e for e in stations if e.get("kind") == "respawn" and e.get("state") != 0
            and (e.get("team") == STATION_TEAM_ANY or e.get("team") == tid) and station_enabled(e, config, "respawn")]
    return next((e for e in mine if e.get("present")), mine[0] if mine else None)
# The literal fallbacks, straight off engine.js `HILL_CUES` (ids confirmed by ear on hardware 2026-09-10, rung S).
# A8: MC ships all five from `presentation.EVENTS`, the one source; these frames are only the fallback for a bundle
# compiled before those rows existed. `s` is the clip's catalogue length (filled in below `clip_s`, as engine.js takes
# it from the generated `CLIP_MS`), which keeps the 0.114 s tick out from under a 1.9-3.0 s callout.
HILL_CUES: dict[str, dict[str, Any]] = {
    "hill_captured":  {"frame": "$PLAY,,4,6,VB0N,,,,*"},   # VB0N "Hill Captured"  1.924 s
    "hill_lost":      {"frame": "$PLAY,,4,6,VB0P,,,,*"},   # VB0P "Hill Lost!"     2.976 s
    "hill_contested": {"frame": "$PLAY,,4,6,VB0O,,,,*"},   # VB0O "Hill Contested" 2.078 s -- the STATION path only (`_on_control_advert`); never the IR path (F75, see `_hill_callout`)
    "hill_moved":     {"frame": "$PLAY,,4,6,VB0Q,,,,*"},   # VB0Q "Hill Moved"     2.424 s -- rotating-hill modes only (F83), no caller yet
    "hill_tick":      {"frame": "$PLAY,U100,4,6,,,,,*"},   # U100 possession tick  0.114 s
}
# A hill beacon carries NO point identifier, so several points in play are indistinguishable on the wire: in
# Domination two grenades held by different teams would read as one point changing hands every few seconds and
# announce continuously. Excluded until K1 supplies a discriminator, rather than shipped noisy.
HILL_AUDIO_EXCLUDED_MODES = {"domination"}
# IR words whose team field is an OWNER (a point/station), not a shooter -- `ir()` defaults these to our own tid.
OWNER_TEAM_IR_KINDS = ("beacon", "button", "hill", "hill_capture", "hill_was_neutral")

# IR words the emitter can send at the gun (bench-derived; see protocol/brx-protocol.md + experiment-log).
#   shot     plain hit, proto 0, mag = damage (25 = an assault-rifle hit against the 45/70 defaults)
#   kill     one heavy plain hit (mag 200) -- takes a full-health 45/70 gun down in one word
#   emp      the Sentinel EMP: proto 8, mag 15 (stuns a native gun; our $SIR,8 row registers a $HIR)
#   medic    the Medic heal pair: proto 1, sub 2, crit 1, mags 8 then 14
#   beacon   the grenade's Respawn-station beacon: proto 15, owner team, mag 6 (native games only)
#   button   the station's button word: beacon + crit 1
#   hill              a control point's ordinary 5.0 s beacon: proto 15, owner team, mag 8
#   hill_capture      the capture word: proto 15, mag 50, team = the INCOMING owner (lands ~50 ms after the shot)
#   hill_was_neutral  proto 15, mag 53 = "the state being left was neutral", ~5 s later; its team field is the
#                     OUTGOING owner and the node deliberately ignores it (see `_on_hill_beacon`)
IR_KINDS = ("shot", "kill", "emp", "medic", "beacon", "button", "hill", "hill_capture", "hill_was_neutral")


def ir_words(kind: str, team: int, damage: int | None = None) -> list[str]:
    """The 25-bit word(s) for an IR button. `team` = the SHOOTER's tid (0-3 on the wire)."""
    t = int(team) & 3
    if kind == "shot":
        return [encode_word(player=42, team=t, damage=int(damage or 25), proto=0)]
    if kind == "kill":
        return [encode_word(player=42, team=t, damage=int(damage or 200), proto=0)]
    if kind == "emp":
        return [encode_word(player=42, team=t, damage=15, proto=8, subtype=0)]
    if kind == "medic":
        return [encode_word(player=42, team=t, damage=8, proto=1, subtype=2, crit=1),
                encode_word(player=42, team=t, damage=14, proto=1, subtype=2, crit=1)]
    if kind == "beacon":
        return [encode_word(player=0, team=t, damage=6, proto=15)]
    if kind == "button":
        return [encode_word(player=0, team=t, damage=6, proto=15, crit=1)]
    if kind == "hill":
        return [encode_word(player=0, team=t, damage=HILL_MAG, proto=HILL_BEACON_PROTO)]
    if kind == "hill_capture":
        return [encode_word(player=0, team=t, damage=HILL_CAPTURE_MAG, proto=HILL_BEACON_PROTO)]
    if kind == "hill_was_neutral":
        return [encode_word(player=0, team=t, damage=HILL_WAS_NEUTRAL_MAG, proto=HILL_BEACON_PROTO)]
    raise ValueError(f"unknown IR kind {kind!r}; known: {IR_KINDS}")


def _append_verdict(rec: dict, name: str = "stage-verdicts.jsonl") -> None:
    """Default verdict sink: one JSON line per verdict in ~/.brx-mcp/<name> (or `BRX_MCP_HOME`)."""
    import json
    from ..storage import home_dir      # never a hardcoded dotfile path: a test run must land elsewhere
    p = home_dir() / name
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def _append_voice_verdict(rec: dict) -> None:
    _append_verdict(rec, "voice-verdicts.jsonl")


def _load_voice_verdicts() -> dict:
    """{voice: {id: {ok, note}}} from ~/.brx-mcp/voice-verdicts.jsonl (best-effort; the latest line per id wins)."""
    import json
    from ..storage import home_dir
    out: dict = {}
    try:
        p = home_dir() / "voice-verdicts.jsonl"
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                out.setdefault(r["voice"], {})[r["id"]] = {"ok": r.get("ok"), "note": r.get("note", "")}
            except Exception:
                continue
    except Exception:
        pass
    return out


MEDAL_STACKS = [("kill", []), ("first_blood", ["first_blood"]), ("double_kill", ["double_kill"]),
                ("triple_spree", ["triple_kill", "killing_spree"]), ("killtacular_unstoppable", ["killtacular", "unstoppable"])]


def _toks(frame: str) -> list[str]:
    return frame.strip().lstrip("$").rstrip("*").split(",")


def _tok_int(t: list[str], i: int) -> int | None:
    """`int(t[i])`, or None for a missing/blank/non-numeric token -- engine.js's `parseInt(...)` + `isNaN`
    guard made explicit, so a short frame is skipped rather than raising IndexError."""
    try:
        return int(t[i])
    except (IndexError, ValueError):
        return None


_UNDEF = object()   # JS `undefined`, kept apart from `null` (None) for `_js_plus`


def _js_plus(v: Any = _UNDEF) -> float | int:
    """JS unary `+` / `Number(v)`, for the recoil port: a number stays, a numeric string parses (blank is 0), `null` is 0,
    and `undefined` or anything else is NaN. A whole number comes back as an int, so a write or a log reads `70`, not
    `70.0`."""
    if v is None:
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        x = float(v)
    elif isinstance(v, str):
        s = v.strip()
        if not s:
            return 0
        try:
            x = float(s)
        except ValueError:
            return math.nan
    else:
        return math.nan
    return int(x) if math.isfinite(x) and x == int(x) else x


def _js_round(x: float) -> float | int:
    """JS `Math.round`: half rounds UP (towards +infinity), never Python's half-to-even. NaN stays NaN."""
    return math.floor(x + 0.5) if math.isfinite(x) else x


ANNOUNCE_DEFAULT_CLIP_S = ANNOUNCE_DEFAULT_CLIP_MS / 1000   # types.py ANNOUNCE_DEFAULT_CLIP_MS: a clip the catalogue does not know


def clip_s(sound_id: str | None) -> float:
    """A sound's real length in seconds, off the sound catalogue, else the announcer's 2.5 s default. engine.js `CLIP_MS`
    is generated from the same `duration_s` (`mcp/tools/gen_clip_ms.py`) for every on-gun id (F463), so both time a clip
    the same. The hill cues time like the phone (`_clip_ms_s`)."""
    e = _snd._catalog().get(sound_id or "")
    d = e.get("duration_s") if e else None
    return float(d) if isinstance(d, (int, float)) and d > 0 else ANNOUNCE_DEFAULT_CLIP_S


def two_slot_play(interrupt: str, queued: str) -> str | None:
    """engine.js `twoSlotPlay` (F437 + F416, 2026-10-02): the klaxon (interrupt slot, token 1) and the spawn line (queue
    slot, token 4) as ONE `$PLAY`, Callsign's game-end form. The first frame's volume and priority stand. None when the
    two do not fit one frame."""
    if not (isinstance(interrupt, str) and isinstance(queued, str) and interrupt.startswith("$PLAY,") and queued.startswith("$PLAY,")):
        return None
    a, b = interrupt.split(","), queued.split(",")
    if len(a) != len(b) or len(a) < 6:
        return None
    if not a[1].strip() or a[4].strip() or b[1].strip() or not b[4].strip() or a[5:] != b[5:]:
        return None
    t = list(a); t[4] = b[4]
    return ",".join(t)


def is_queue_slot_play(frame: str) -> bool:
    """engine.js `isQueueSlotPlay` (F419): a `$PLAY` on the gun's QUEUE slot (token 1 empty, the id in token 4)."""
    if not isinstance(frame, str) or not frame.startswith("$PLAY,"):
        return False
    t = frame.split(",")
    return not (t[1] if len(t) > 1 else "").strip() and bool((t[4] if len(t) > 4 else "").strip())


def _cue_id(frame: str) -> str | None:
    """The sound id a `$PLAY` cue carries: the announcer slot (token 4) for a voice line, else the SFX slot."""
    t = _toks(frame or "")
    if not t or t[0] != "PLAY":
        return None
    return (t[4] if len(t) > 4 and t[4] else (t[1] if len(t) > 1 and t[1] else None))


_CLIP_MS_JS = pathlib.Path(__file__).resolve().parents[3] / "app" / "src" / "clipms.gen.js"
_CLIP_MS: dict[str, int] | None = None


def _clip_ms_table() -> dict[str, int] | None:
    """The phone's own `CLIP_MS`, read from the generated file it imports (`mcp/tools/gen_clip_ms.py`), once.
    None when the file is not there (a checkout with no `app/`); `_clip_ms_s` then times off the catalogue."""
    global _CLIP_MS
    if _CLIP_MS is None and _CLIP_MS_JS.is_file():
        body = re.search(r"export const CLIP_MS = \{(.*?)\n\};", _CLIP_MS_JS.read_text(encoding="utf-8"), re.S)
        if body:
            _CLIP_MS = {k.strip("'"): int(v) for k, v in re.findall(r"('[^']+'|[A-Za-z_$][\w$]*): (\d+)", body.group(1))}
    return _CLIP_MS


def _clip_ms_s(frame: str) -> float:
    """engine.js `clipMs(frame)` in seconds: the generated `CLIP_MS` row (whole ms), else the 2.5 s default. A8 r1: the
    phone's table, not the whole catalogue, so an id outside it (X17, say) is 2.5 s here as on the phone."""
    table = _clip_ms_table()
    sid = _cue_id(frame)
    if table is None:
        return round(clip_s(sid) * 1000) / 1000.0
    ms = table.get(sid or "")
    return ms / 1000.0 if ms is not None and ms > 0 else ANNOUNCE_DEFAULT_CLIP_S


for _d in HILL_CUES.values():
    _d["s"] = _clip_ms_s(_d["frame"])   # engine.js `hillCue`: the fallback's length is its clip's


# ---- F478: the phone's model of the gun's audio (play-queue.js `GunAudio`, docs/announcer.md) ----------------------------
# Every constant below is engine.js's or announcer.js's own, in the same unit (ms): the model compares clip ends with the
# clock, and whole milliseconds keep those comparisons exact, as on the phone.
STATUS_TTL_MS = 1500                # announcer.js ANNOUNCE_TTL_MS.status: a pool line said late describes a pool that moved again
FILLER_IDS = PLAY_FILLER_IDS   # seams D: the contract list engine.js `_write` reads: sounds dropped, not delayed, by a busy PLAY queue
BODY_CUES = ("hurt", "pain_short", "pain_long", "pain_melee", "shield_up", "shield_down", "shield_charging", "shield_online",
             "shield_loop")         # engine.js BODY_CUES


def play_slot_frames(frame: str) -> list[str]:
    """engine.js `playSlotFrames` (F437): the clips one `$PLAY` puts on the gun, in play order. A two-slot frame (the
    interrupt id in token 1 and the queue id in token 4) is two clips, each as its own one-slot frame."""
    if not isinstance(frame, str) or not frame.startswith("$PLAY,"):
        return []
    t = frame.split(",")
    if not (t[1] if len(t) > 1 else "").strip() or not (t[4] if len(t) > 4 else "").strip():
        return [frame]
    a, b = list(t), list(t)
    a[4] = ""
    b[1] = ""
    return [",".join(a), ",".join(b)]


class GunAudio:
    """play-queue.js `GunAudio`, rule for rule (F478): the phone's ONE model of the gun's audio FIFO. The gun queues clips
    first in, first out; `$PLAYX,0,*` stops only the clip playing. Every sound-bearing write and every sound the gun makes
    on its own that the node can see (a hit's `$SIR` row sound, the native death scream) goes in with its length. Times
    and lengths are whole milliseconds on the stage's clock."""

    def __init__(self) -> None:
        self.clips: list[dict] = []

    def clear(self) -> None:
        self.clips = []

    def add(self, ms: int, why: str, now: int, cid: str | None = None) -> dict | None:
        """One clip entered the FIFO at `now`."""
        if not ms > 0:
            return None
        self._prune(now)
        tail = self.clips[-1]["end"] if self.clips else now
        start = max(now, tail)
        c = {"ms": ms, "why": why, "start": start, "end": start + ms, "id": cid, "at": now}
        self.clips.append(c)
        return c

    def playing_until(self, now: int) -> int:
        """When the last clip the gun can play ends."""
        self._prune(now)
        return max([now] + [c["end"] for c in self.clips])

    def outstanding(self, now: int) -> int:
        """Clips playing or waiting on the gun."""
        self._prune(now)
        return len(self.clips)

    def free_at(self, now: int) -> int:
        """When the gun would next be silent."""
        self._prune(now)
        return self.clips[-1]["end"] if self.clips else now

    def interrupt(self, ms: int, why: str, now: int, cid: str | None = None, late=lambda _c: False) -> dict | None:
        """F439: a clip that starts AT ONCE and cuts the clip playing (the native death scream). The clips queued behind
        wait behind it. `late(clip)` true = that clip reached the gun after the scream began: it is not cut, it waits."""
        self._prune(now)
        playing = self.clips[0] if self.clips and self.clips[0]["start"] <= now and not late(self.clips[0]) else None
        if playing is not None:
            self.clips.pop(0)
        c = {"ms": ms, "why": why, "start": now, "end": now + ms, "id": cid, "at": now}
        tail = c["end"]
        for q in self.clips:
            q["start"] = tail
            q["end"] = tail + q["ms"]
            tail = q["end"]
        self.clips.insert(0, c)
        return playing

    def add_play(self, frame: str, why: str, now: int, clip_len: Callable[[str], int]) -> None:
        """play-queue.js `addPlay`: the clips one `$PLAY` frame puts on the gun at `now`. F437: a two-slot frame is two clips."""
        for one in play_slot_frames(frame):
            c = self.add(clip_len(one), why, now, _cue_id(one))
            if c is not None and not is_queue_slot_play(one):
                c["irq"] = True   # F677 review: an interrupt-slot clip starts at once on the gun

    def stop(self, n: int, now: int) -> None:
        """play-queue.js `stop`, THE stop rule: `n` `$PLAYX,0,*` in one write. One removes the clip playing; two or more
        clear the model."""
        if n >= 2:
            self.clear()
        elif n == 1:
            self._prune(now)
            self.clips[:1] = []

    def copy(self, now: int) -> "GunAudio":
        """play-queue.js `copy`: the clips still sounding at `now`, for a prediction to play forward. PURE."""
        g = GunAudio()
        g.clips = [dict(c) for c in self.clips if c["end"] > now]
        return g

    def cut_at(self, ix: int, now: int) -> None:
        """play-queue.js `cutAt` (F678): one stop the node wrote cut clip `ix`, an interrupt-slot clip that plays on the gun
        now. It leaves the model, and so does the clip it cut when it was sent. A clip still queued then plays on, with
        the clips behind it, from `now`."""
        at = self.clips[ix]["at"]
        self.clips = [c for i, c in enumerate(self.clips) if i > ix or (i < ix and c["start"] > at)]
        tail = now
        for c in self.clips:
            c["start"] = tail
            c["end"] = tail + c["ms"]
            tail = c["end"]

    def _prune(self, now: int) -> None:
        self.clips = [c for c in self.clips if c["end"] > now]


class StatusAnnouncer:
    """announcer.js `Announcer`, for the one kind the stage speaks through it: `status`, the pool voice lines (healed,
    armour up, shield up, shields charging; engine.js `_announceStatus`). Every rule a status item meets is ported: one
    key (`status`) that a newer pool line pre-empts on a silent gun, a duplicate that is dropped, the 1.5 s TTL, the
    P1 wait for a silent gun with its 2 s audio-late mute, and the dead queue (`death`/`respawn`). The phone's other
    kinds (kill confirms, MC alerts, hill lines, S57 callouts) never reach the stage's announcer: it has no MC, and its
    hill callouts keep their own `_hill_busy_until` window. So the rank and surface rules that only order two kinds
    against each other have nothing to order here."""

    def __init__(self, gun: GunAudio, dead) -> None:
        self.gun = gun
        self.dead = dead            # engine.js `_ann.dead`: down while spawned, or the native scream still sounding
        self.current: dict | None = None
        self.queue: list[dict] = []
        self.seq = 0

    def clear(self) -> None:
        self.current = None
        self.queue = []

    def audio_busy(self, now: int) -> bool:
        """True while the item on air is still sounding."""
        return self.current is not None and now < self.current["audio_until"]

    def push(self, item: dict, now: int) -> dict | None:
        it = {**item, "at": now, "n": self.seq + 1, "audio_ms": max(0, item.get("audio_ms") or 0)}
        self.seq += 1
        if self.dead(now):
            it["dead_queued"] = True
        it["slot_ms"] = it["audio_ms"] + ANNOUNCE_GAP_MS if it["audio_ms"] else 0   # ANNOUNCE_BANNER_MS.status = 0
        cur = self.current
        if cur is not None and cur["key"] == it["key"] and now < cur["until"]:
            # The pool lines' preempt (`preemptKey`): the newest pool state takes over the line on air, but only on a
            # silent gun (P1: it does not stop the line it replaces, so it may not start while a clip is outstanding).
            if self.gun.outstanding(now) == 0:
                self.queue = [q for q in self.queue if q["key"] != it["key"]]
                self._start(it, now)
                return it
        if any(q["key"] == it["key"] for q in self.queue):
            return None             # the same kind (`status`) already queued: the duplicate is dropped
        self.queue.append(it)
        self.tick(now)
        return it

    def tick(self, now: int) -> dict | None:
        """Start the next item when the slot is free."""
        cur = self.current
        if cur is not None:
            dead_next = self.dead(now) and cur["audio_ms"] > 0 and now >= cur["audio_until"]
            if now < cur["until"] and not dead_next:
                return None
            self.current = None
        nxt = self._peek(now)
        if nxt is None:
            return None
        if nxt["audio_ms"] > 0 and (
                (self.dead(now) and self.gun.outstanding(now) > 0)
                or (nxt.get("wait_quiet") and self.gun.playing_until(now) > now)):
            return None
        if nxt["audio_ms"] > 0 and self.gun.outstanding(now) > 0:
            late = max(ANNOUNCE_AUDIO_LATE_DEFAULT_MS, DEAD_QUEUE_TTL_MS) if nxt.get("dead_queued") else ANNOUNCE_AUDIO_LATE_DEFAULT_MS
            if now - nxt["at"] <= late:
                return None         # P1: a line that is not must-hear never goes to a gun that still holds a clip
            nxt["force_mute"] = True
        self.queue.remove(nxt)
        self._start(nxt, now)
        return nxt

    def death(self, now: int) -> None:
        """I just died: everything waiting gets the dead-queue TTL. A status line on air is never cut by the scream's
        model (its clip carries no announcer item), so nothing goes back in the queue."""
        for q in self.queue:
            q["dead_queued"] = True

    def respawn(self, now: int) -> None:
        """My respawn: the dead queue ends. Only my kill confirm and the lead change survive it (`KEEP_AT_RESPAWN`), so
        every status line left is dropped. A status line still sounding plays on (no stop is written for it)."""
        c = self.current
        if c is not None and c["audio_ms"] > 0 and now < c["audio_until"]:
            self.current = None     # `_cutOnAir(force)`: a line already started counts as said
        self.queue = [q for q in self.queue if not q.get("dead_queued")]

    def _peek(self, now: int) -> dict | None:
        while self.queue:
            best = min(self.queue, key=lambda q: q["n"])
            ttl = max(STATUS_TTL_MS, DEAD_QUEUE_TTL_MS) if best.get("dead_queued") else STATUS_TTL_MS
            if now - best["at"] > ttl:
                self.queue.remove(best)
                continue
            return best
        return None

    def _start(self, it: dict, now: int) -> None:
        waited = now - it["at"]
        late = max(ANNOUNCE_AUDIO_LATE_DEFAULT_MS, DEAD_QUEUE_TTL_MS) if it.get("dead_queued") else ANNOUNCE_AUDIO_LATE_DEFAULT_MS
        muted = it["audio_ms"] > 0 and (waited > late or bool(it.get("force_mute")))
        if muted:
            it["audio_ms"] = 0
            it["slot_ms"] = 0
        it["started_at"] = now
        it["audio_until"] = now + it["audio_ms"]
        it["until"] = now + it["slot_ms"]
        self.current = it
        it["play"](muted)


def _ro_pools(bundle: FrameBundle) -> list:
    """The compiled `gun.readout.pools`, or [] -- used by `state()` to publish the real level table."""
    return ((bundle.get("gun") or {}).get("readout") or {}).get("pools") or []


class _Ignore:
    """F259 sentinel: `_acct_ammo` returning this means the frame is the node's own write coming back and
    `_on_ammo` must book nothing from it. Distinct from None, which is a legitimate "no previous magazine"."""


IGNORE = _Ignore()


def is_energy_class(weapon_class: str | None, weapon_id: str | None) -> bool:
    """app/src/weaponclass.js `isEnergyClass` (DRY-1): the catalogue's `weapon_class` decides; with no class (a pre-A48
    bundle) the id regex /energy|charge/i is the fallback. Held to app/test/fixtures/weapon-class-cases.json."""
    if weapon_class:
        return weapon_class == "energy"
    return bool(re.search(r"energy|charge", str(weapon_id or ""), re.I))


@_dc.dataclass(eq=False)
class _PlayEntry:
    """One `$PLAY` group on its way to the gun, from the call of its write (`_send_job`) until it settles: what `_plan_send` plays
    forward, as play-queue.js `sendAt` plays its `waiting` job and its `queue`. `state`: "queued" (waits for the play
    lock), "wait" (holds it, and sleeps until `send_at`), "rows" (a `settle_rows` write's rows are on the link), "hold"
    (its `$PLAY` waits out PLAY_SETTLE_S after them), "air" (its `$PLAY` is on the link)."""
    frames: list[str]
    why: str
    queued_at: float
    life: bool
    settle: bool   # play-queue.js `settleRows`: the rows before the `$PLAY` go first, and the `$PLAY` waits for them
    generation: int   # `_cancel_pending_play_writes` moves the stage's on: an older entry sends nothing more
    state: str = "queued"
    send_at: float = 0.0
    jumped: bool = False   # it holds the jump lock (F463 review): it goes ahead of the play lock's holder
    yields: bool = False   # while it waits, a jumping write may pass it: it and the rest of its write are passable


@_dc.dataclass(frozen=True)
class _WriteJob:
    """One prepared write. From engine.js `_write`'s `job`: the frames (`group`), the reason (`why`), the CALL time
    (`queuedAt`) and the spawn/revive burst flag (`life`). Stage-only: the inter-frame gap, the `sir_pool` take, whether
    the gun audio model books it (engine.js keeps `_mustWrite` on the engine instead), and the start callback, which
    rides the FIRST group (engine.js `onSent` rides the last)."""
    frames: list[str]
    why: str
    gap_ms: int
    take: bool
    on_start: "Callable[[], None] | None"
    queued_at: float
    model: bool
    life: bool
    should_send: "Callable[[], bool] | None" = None   # engine.js `shouldSend`: asked at the send point, after any wait
    settle_rows: bool = False   # play-queue.js `settleRows` (F681): the rows go first, the `$PLAY` PLAY_SETTLE_S after them


class GunStage:
    def __init__(self, mgr, bridge=None, *, compiler: Compiler | None = None,
                 sleep: Callable[[float], Awaitable[None]] | None = None, now: Callable[[], float] = time.monotonic,
                 verdict_sink: Callable[[dict], None] | None = None,
                 voice_verdict_sink: Callable[[dict], None] | None = None, voice_verdicts: dict | None = None,
                 rng: random.Random | None = None):
        self.mgr = mgr
        self.rng = rng or random.Random()      # A15: the $PSET roll on ARM and the per-event cue-pool pick (tests seed it)
        self.rolled: dict = {}                 # the last roll's {role: id} -- what the gun holds since the last ARM (or REROLL)
        self.bridge = bridge
        self.compiler = compiler or Compiler()
        self.sleep = sleep or asyncio.sleep
        self.now = now
        self.alias = "stage"
        self.address: str | None = None
        self.connected = False
        self.scan_results: list[dict] = []
        self.profile: Profile = {"mode": "tdm", "preset": None, "gun": "team", "headset": "dark",
                                 "night": False, "tid": 1, "environment": "outdoor",
                                 "voice": "male", "voice_slots": {},
                                        # F102: None = "as the config says" (a mode row's own source, or absent);
                                        # a value overrides it so the F70 gate can be tried both ways at the bench
                                 "station_source": None,
                                        # F15: None = no stun in this game (the config's own `stun` stands if it has one);
                                        # 0 = `{}` (the 10 s default); 1..60 = `{duration_s}`
                                 "stun": None,
                                        # S29/S45: the Shields preset (`compile.HEALTH_PRESETS["shields"]`:
                                        # 45 HP, 0 armour, 105 shield -- armour 0 is what `is_shields_preset`/
                                        # `shield_regen_on` key the recharge on). Off by default; on, the
                                        # bench rehearses a break -> heartbeat -> refill cycle at the real numbers.
                                 "shields": False,
                                        # S45: None = whatever `shields`/the mode default gives the shield
                                        # ceiling; a number overrides JUST the shield, atop ordinary armour.
                                 "max_shield": None}
        # 2026-09-07: `gun`/`headset` are DISPLAY-ONLY until the operator explicitly picks one via
        # set_profile(); an untouched selector tracks whatever the preset/config's own gun.in_play /
        # headset.in_play resolves to (recompile() syncs it there) instead of always re-patching this
        # literal onto the presentation -- the old unconditional patch made every compile diverge from
        # its own preset's default the moment GUN_DEFAULT changed underneath it, so EVERY game read
        # `preset: "custom"` even with nothing actually customised.
        self._gun_touched = False
        self._headset_touched = False
        self.auto_react = True
        self.log: deque = deque(maxlen=400)
        self.tele: dict[str, Any] = {"hp": None, "armor": None, "shield": None, "mag": None, "reserve": None,
                                     "last_hir": None, "last_rx": None}
        # the phone-side model (what engine.js keeps) so the overlay plays like the phone's
        self.spawned = False
        self._gun_tid: int | None = None       # F206: the last $TID written; `write` restores it after any $PSET
        self.alive = False
        self.hp = 45
        self.armor = 70
        self.shield = 0
        # A56: engine.js `_overshield` ({amount, base, ...}). The stage models no powerup station, so nothing sets
        # it yet (the grant is pinned in test_stage_mirror's KNOWN_UNMIRRORED); `_readout_max` reads it the phone's way.
        self._overshield: dict | None = None
        self._os_protect_until: float = 0.0   # engine.js `pu.protectUntil`: when an overshield grant's protection ends (0 = none owed); nothing sets it yet, as with `_overshield` above
        self.max_hp = 45
        self.max_armor = 70
        self.max_shield = 0        # S45 (engine.js `maxShield`): the `$PSET` t5 ceiling, read back off the compiled head
        self.carrying: int | None = None
        self._active_role: tuple[str, int | None] | None = None   # A16 §3.3: the one held role (name, tid) currently on the headset
        self._hs_gen = 0
        self._gun_band: str | None = None
        # A16 §3.1/§5: the transient gun-body pool readout state (mirrors engine.js's `_readout*` fields)
        self._readout_frame: str | None = None
        self._readout_last_write_at: float | None = None
        self._readout_last_pool: str | None = None
        self._readout_gen = 0
        # A16.3 (bar-spec.md, 2026-09-07): the 7-level drop-animation readout, per pool -- `_level_state`
        # keeps each configured pool's own last known level so a pool NOT currently on the strip resumes
        # from ITS OWN level (Node rules: "animate from the last DISPLAYED level"), not the strip's.
        # `_level_current`/`_level_partial` describe whatever IS on the strip right now (None: nothing --
        # reverted to rest, or a bundle with no `levels` at all, in which case the older `bands` path
        # below is what is actually driving the strip).
        self._level_state: dict[str, int] = {}
        self._level_current: int | None = None
        self._level_partial: bool = False
        self._level_gen = 0
        self._level_last_start: float | None = None   # review 2026-09-07: the rapid-retrigger guard's clock
        self._last_event_led: float | None = None
        self._hurt_fired = False
        self._pending_hurt_write = False   # review 2026-09-19: the low-health alert is sitting in its HURT_DEBOUNCE_S hold
        self._hurt_quiet_at = 0.0          # F375: the last damaging `$HP` while the alert waits (engine.js `_hurtQuietAt`)
        self._hurt_gen = 0                 # F375: a hold left over from an earlier life never sends this one (engine.js `_hurtGen`)
        self._last_seq = 0
        self._reacted_seq = 0          # highest rx seq already turned into a reaction -- distinct from
                                        # `_last_seq` (poll's own fetch cursor) so the instant on_frame
                                        # callback and a later poll() never react to the same frame twice
        self.scream_this_life: str | None = None   # A15.3: the death-scream id last written into a $PSET, or None
        self._last_play_at: float | None = None
        self._last_play_sent_at: float | None = None
        # F665 (engine.js `_meleePressAt`, `_meleeNotReady`; ammo.js `lastSwing`): the melee not-ready sound. N92 unless turned off.
        self._melee_press_at: float | None = None
        self._last_swing: dict | None = None        # {"at": s, "ms": int | None}: the last swing the gun reported
        self.melee_not_ready: str | None = MELEE_NOT_READY_DEFAULT
        self._melee_cue_pending = False   # a not-ready cue scheduled but not yet written (stage only: its writes are async)
        # F478 (engine.js `_gun`, `_ann`): the phone's model of the gun's audio FIFO and its announcer queue for the pool
        # lines. The F419 queue-slot wait, the pain grunt's PAIN_STALE_MS drop, the low-health line's quiet-gun wait, the
        # heartbeat and the poison tick sound all read it, as on the phone.
        self._gun_audio = GunAudio()
        self._ann = StatusAnnouncer(self._gun_audio, lambda now_ms: (self.spawned and not self.alive) or now_ms < self._scream_until_ms)
        self._sir_sound: dict[str, str] = {}      # engine.js `_sirSound`: the sound each `$SIR` cell plays on a hit
        self._pset_sounds: list[str] | None = None   # engine.js `_psetSounds`: the last `$PSET` written (t10 = the death scream)
        self._scream_until_ms = 0                 # engine.js `_screamUntil`: the native scream's end, in the model
        self._light_gen = 0                       # engine.js `_lightGen`: bumped by a teardown (end, panic, BLE drop, head)
        self._dead_at = 0.0                        # F530 (engine.js `deadAt`): when this life's death was booked
        self._op_revive_held = False               # F530 (engine.js `_opReviveHeld`): an operator respawn waiting for the F13 floor
        self._op_revive_floor_ms = None            # F530 (engine.js `_opReviveFloorMs`): a test override of that floor
        self._play_generation = 0
        self._play_hold_until = 0.0   # play-queue.js `holdUntil` (F678/F681): no `$PLAY` goes before this (self.now() seconds)
        self._play_lock = asyncio.Lock()
        self._play_entries: list[_PlayEntry] = []   # play-queue.js `waiting` + `queue`: each `$PLAY` group on its way, in lock order
        self._play_jump_lock = asyncio.Lock()   # F463 review: interrupt-slot writes that go ahead of a waiting cue
        self._play_lock_blockers = 0   # F463 review: writes waiting for the play lock that a jumping write may not pass
        self._play_sends = 0   # F463 review: every play write sent (a waiting write re-checks its waits after one)
        self._play_jump_open = asyncio.Event()   # F463 review: set while `_jump_is_open`
        self._play_gun_waiters = 0   # F463 review: queue-slot writes that hold the play lock while they wait (the gap or the gun's clip)
        self._play_cancel_event = asyncio.Event()
        # F209: {at, until, shot_ends, off, shield} from a spawn/revive write until `_arm_life` ends spawn protection
        # (engine.js `_armPending`; `at` and `until` are in seconds here)
        self._arm_pending: ArmPending | None = None
        # 2026-09-19 respawn profiles (engine.js `_triggerPending` / `_downWarn` / `_timedLifeAt` / `_shieldAt`)
        self._trigger_pending: dict | None = None  # {at, due} while a timed spawn/revive holds the trigger
        self._life_burst: dict | None = None       # F493 (engine.js `_lifeBurst`): {at, sent} while a spawn/revive burst waits
        self._down_warn = 1                        # the down-screen warning level, 1..DOWN_WARN_MAX
        self._timed_life_at: float | None = None   # now() of the last timed revive, for the spawn-kill window
        self._shield_at = float("-inf")            # the last shield re-assert after a hit
        self._gset_armed = False                   # engine.js `_gsetArmed` (review 2026-11-06): the T-3 $GSET write did not fail
        self._pre_armed = False                    # engine.js `_preArmed`: the T-3 table take is written once per match
        # F121 rebuild (engine.js `_sirLive` / `_sirGen`): is the gun's `$SIR` table the live one? Any write with a
        # `$SIR` row or `$CLEAR` makes it False and bumps the generation; a `sir_pool` take claims it.
        self._sir_live = False
        self._sir_gen = 0
        # F208 (engine.js `lastGunFrameAt` / `lastPoolAt` / `_shotDueAt` / `_noFirePulls`): the pool watchdog, see `pool_stale`
        self._last_gun_frame_at: float | None = None
        self._last_pool_at: float | None = None
        self._shot_due_at: float | None = None
        self._no_fire_pulls = 0
        self._dry_pulls = 0                        # the RELOAD nag (ammo.js `dryPulls`): pulls into an empty magazine this dry spell
        # F264 v2 (engine.js `_queryAt`/`_probeSeen`/`_cure`/`_cureLife`/`_cureAt`/`_pollAt`/`_probedLife`):
        # the cure. `_query_at` is when the last probe went out and `_probe_seen` says, PER FRAME KIND
        # (`$LIFE` answers with `$HP`, `$QUERY` answers with `$LCD`), whether that kind's one reply has
        # been taken -- so a SOLICITED reply can be told from the gun answering a trigger. `_cure` is
        # {asked_at, asks} while a cure's probe is outstanding; `_cure_life`/`_cure_at` are its two bounds
        # (once per life, a cooldown across lives). `_poll_at` is the divergence poll's own clock and
        # `_probed_life` is the once-per-life spawn read-back's. See `_cure_tick`.
        self._query_at: float = 0.0
        self._probe_seen: dict[str, bool] = {}
        self._probe_seq = 0
        # F542 (engine.js `_magQuery`): the one `$QUERY` in flight, {at, queued_at, why, on_reply, on_timeout}. `at` is
        # None until the write starts. The cure's magazine read owns it; `_ask_slot` (no caller since d7194e82) shares it.
        self._mag_query: dict | None = None
        self._life_ask_at: float | None = None   # engine.js `_lifeAskAt`: the last `$LIFE` probe (its `$HP` token stays open past a later `$QUERY`)
        self._operator_resync_pending: dict | None = None   # F287: `$LIFE` sent; burst waits for its `$HP`
        self._life = 0                             # the LIVE life: set by `_after_spawn`, read by the once-per-life cure bound
        self._life_queued = 0                      # engine.js `_lifeSeq`: bumped when a spawn/revive burst is QUEUED (`_life` follows once it is out)
        self._pulled_life: int | None = None       # engine.js `_pulledLife`: the life of the last trigger pull (F445: ALT needs one)
        self._last_shot_life: int | None = None    # ammo.js `lastShot.life`: the life of the last round from slot 0 or 1
        self._last_shot_slot: int | None = None    # ammo.js `lastShot.slot` (F542: the lever reloads it until the new weapon fires)
        self._last_shot_at: float | None = None    # ammo.js `lastShot.at`: when that round was reported (the swap timer)
        self._gun_live_end: dict | None = None     # engine.js `_gunLiveEnd`: {at, shot_at, life}, the release of the last pull that fired
        self._lever_at: float | None = None        # ammo.js `leverAt`: the last lever pull while live and alive, refused or not
        self._gun_lever: dict | None = None        # ammo.js `gunLever`: {life, undo, wait}, what a lever noted about the gun's own reload
        self._rebound: dict | None = None          # ammo.js `rebound` (bench 2026-11-29): {life, bound, fired} of the last re-bind
        self._last_dry: dict | None = None         # ammo.js `lastDry`: {slot, at, life} of the last dry pull
        self._pull_at: float | None = None         # engine.js `_pull.at`: the last trigger press (review 2026-11-06 M1)
        self._fire_first: dict | None = None       # ammo.js `fireFirst` (F542): {slot, at, life} behind PULL THE TRIGGER, THEN RELOAD
        self._burst_reached: dict | None = None    # engine.js `_burstReached`: {life, at} when this life's burst reached the gun
        self._cure: dict | None = None
        self._cure_life: int | None = None
        self._cure_at: float = 0.0
        self._poll_at: float = 0.0
        self._probed_life: int | None = None
        self._last_team_repaint_at: float | None = None   # engine.js `_lastTeamRepaintAt` (F68): the last headset paint, reset at spawn/revive and by every `_headset()`
        self._last_headset_flash_at: float | None = None   # engine.js `_lastHeadsetFlashAt`: the one-second gate on hit flashes
        self._spawn_at: float | None = None   # F264 (engine.js `_spawnAt`): now() of the last spawn/revive, for `_spawn_probe_tick`
        self._held_zero_life: int | None = None   # F493 r4 (engine.js `_heldZeroLife`): the life whose pre-spawn 0 pool was held
        self._armed_this_life = False         # F480, B5 (engine.js `_armedThisLife`): the gun has reported hp>0 since that write
        # F341 (engine.js `_poolCheck`/`_poolRepair`/`poolWrong`/`_psetNow`): the spawn read-back's answer is
        # COMPARED with the armed pools, a mismatch is repaired and read back, and POOL_REPAIR_TRIES repairs that
        # do not hold become `pool_stale` 'pool_wrong'. `_pset_now` is the `$PSET` this life wrote (its scream take).
        self._pool_check: dict | None = None
        self._pool_repair: dict | None = None
        self.pool_wrong: dict | None = None
        self._pset_now: str | None = None
        # F264: the cure's own VERDICT -- None, or {verdict: 'asking'|'dead'|'alive'|'no_answer', at}. Read
        # by `state()` so the console can tell "the node tried and got nothing" from a bare stale claim (a
        # phone log reached nobody on 2026-09-18).
        self.cure: dict | None = None
        # S29 the shield recharge (engine.js `_shieldRegen` / `_shieldQuietAt` / `_shieldLoopAt` / `_shieldDown`):
        # the refill in flight, the clock the delay runs from (a spawn, or the last damage), the last heartbeat,
        # and whether the shield BROKE this life (a spawn starts at 0 without breaking and must not heartbeat).
        self._shield_regen: dict | None = None
        self._shield_fill_at = 0.0          # F348: now() of the last spawn fill write, 0 once answered (engine.js `_shieldFillAt`)
        self._shield_quiet_at = 0.0
        self._shield_loop_at = 0.0
        self._shield_down = False
        self._shield_gave_up = False
        self._last_sir_take: int | None = None     # engine.js `_lastSirTake`
        self.refused = 0                            # frames dropped by the deny list in `write` (mirrors engine.refused)
        self._last_pain_at: float | None = None    # A15.3: the 600 ms pain gate (PAIN_GAP_S)
        self._last_hir_proto: int | None = None    # A15.3: the ir protocol of the last $HIR (melee = 13), read on the next $HP/$LCD
        self._dmg_hir: tuple[int, float, int, int] | None = None   # F354 (engine.js `_dmgLatch`): (proto, at, shooter id, `$HIR` seq) of the last word whose cell can do damage
        self._dmg_hir_mag: int | None = None   # that word's magnitude (`$HIR` t5, engine.js `_dmgLatch.mag`), read by `_hp_fill_check`
        self._hp_paired_seq: int | None = None   # polish r1 (engine.js `_hpPaired`): the `$HIR` seq of the damaging word the last `$HP` saw
        self._hir_seq = 0   # F438 polish r3: counts latched `$HIR` words; the stage's twin of engine.js latch-object identity
        self._foreign_dmg_at: float | None = None   # F438 polish r1 (engine.js `_foreignDmgAt`): another player's last damaging word
        # A65 (engine.js `latch` / `_lastHitFact.noPool`): the last registered word {num, team, at, no_pool}, and the word
        # the last booked hit was credited to (the damaging word while fresh, else the raw latch). `_death` reads both.
        self._hir_word: dict | None = None
        self._hit_word: dict | None = None
        self.team_credit_tid: int | None = None   # A65: the team the last death credited with no player, else None
        self._sir_fns_for: object = None           # F354: `_sir_fns()`'s cache, keyed on the bundle object (engine.js `_sirFnsFor`)
        self._sir_fns_map: dict[str, int] | None = None
        # F72/F85 + the hill: the phone's proto-15 model, field for field (engine.js `beacon`/`_lastBeacon*`/`hill`…)
        self.beacon: dict | None = None            # F72: {owner_team, magnitude, sensor, at} -- the last grenade/station beacon
        self._last_beacon_key: str | None = None   # F85: `<owner_team>:<magnitude>` of the last beacon ACCEPTED (not merely seen)
        self._last_beacon_at = 0.0                 # F85: self.now() of that acceptance
        self.hill: HillState | None = None         # {owner, at, from_neutral[, source: 'station', site, progress, …]} -- state from the wire; the cadence below is ours
        self._hill_busy_until = 0.0                # a hill callout owns the announcer until here: the tick waits, it never overlaps
        self._last_event_cue: str | None = None    # the last `_event_now` cue frame written (the poison onset times it)
        self._hill_scream_until = 0.0               # the native death scream owns the gun until this time
        self._hill_scream_pending: dict | None = None  # the hill lines have no announcer queue here: defer one until the scream ends
        self._hill_tick_at = 0.0                   # when the possession tick last played (0 = not ticking)
        self._hill_team2_warned = False            # F82 is logged once per game, not once per beacon
        # K1 / F102: the phone CONTROL POINT half (engine.js `_onControlAdvert` / `_controlStation`), field for field.
        # The stage cannot hear BLE adverts, so `stations` holds INJECTED adverts (`station_advert`), each decoded
        # through `decode_advert_uuid` exactly as the phone's scanner would decode the air.
        self.stations: dict[str, StationEntry] = {}  # 'station:<id>' -> the presence entry (beacon.js `Presence` shape + seen_at/advertising)
        self._control_site: int | None = None      # the point we are latched to, so walking between two does not read as a capture
        self._control_last_owner: dict | None = None  # the last owner across presence expiry
        self._control_spoken_owner: dict | None = None  # owner represented by the last spoken station hill line
        self._hill_pending_callout: dict | None = None  # a transition inside the 3 s floor, replaced by a newer owner edge
        self._control_sig = ""                     # last published advert signature (a change is worth a log line)
        self._hill_said_at = 0.0                   # when a captured/lost line last played, for HILL_CALLOUT_MIN_S
        self._hill_was_contested = False           # our point held AND contested at the last advert (the holder's stall, edge-triggered)
        self._hill_contested_at = -1e9             # when "Hill Contested" last played (the HILL_CALLOUT_MIN_S floor against a flapping bit)
        self._hill_contest_owed = False            # H-L: a stall edge the floor blocked, said once the floor passes if still a stall
        self._hill_owner_when_silenced: Any = _UNSET   # C: the owner as we last heard it while audio was ON (_UNSET = never)
        self._hill_source_warned = ""              # B: the refused objective source, logged once per game
        self._hill_mode_warned = ""                # F535: a mode with no hill, logged once per game
        self._hills_seen: dict[int, dict] = {}     # F666: each control point's last heard state (hill.js `_hillsSeen`)
        # F58(b): the pool-RISE events (`healed` / `armour_up` / `shield_up`) are dropped inside RARE_GUARD_S of a
        # rarer HUD moment (engine.js's one moment slot) -- so the stage keeps the moment kinds that matter to it.
        self._moment: tuple[str, float] | None = None
        # F54/F123: the reload glance. `reloading` is {at, s, slot, from, cap, mag, last_gain_at} from the handle
        # pull ($BUT,2,1) until the GUN'S OWN ammo says the magazine came back (or stopped coming); ammo/reserve
        # are what the gun last REPORTED ($ALCD), None until it has.
        self.reloading: dict | None = None
        self.reload_outcome: dict | None = None    # F123: how the last takeover ended (engine.js `_reloadOutcome`)
        self._button_up: dict[int, tuple[float, float | None]] = {}   # engine.js `_buttonUp`: $BUT id -> (release, press it ended)
        self.held: dict[int, float] = {}           # F123: $BUT id -> the now() of the press still down (engine.js `held`)
        self.last_button: dict | None = None       # the last $BUT edge either way (engine.js `lastButton`)
        self.switching: dict | None = None         # {at, from} while an ALT weapon swap is in flight (engine.js `switching`)
        self.last_switch_s: float | None = None    # ALT press -> the $ALCD that confirmed it (engine.js `lastSwitchMs`)
        self.ammo: int | None = None
        self.reserve: int | None = None
        self.mag: int | None = None                 # engine.js `mag`: the HUD denominator, the largest count published per slot
        self._mag_by_slot: dict[int, int] = {}      # ammo.js `magBySlot`; forgotten at the match spawn (`forgetShown`)
        self.active_slot = 0
        self._last_loadout = 0             # ammo.js `lastLoadout`: the last loadout slot bound
        self._bind_due: dict | None = None  # ammo.js `bindDue`: {slot, at, life}, with `at` in seconds
        self._bmap_sent: int | None = None  # engine.js `_bmapSent`: unknown until a binding write
        self._bind_tick_at = 0.0            # engine.js `_bindTickAt`, in seconds
        self._vent_bind = False             # engine.js `_ventBind`: a bind re-equip waited for the vent (Tony 2026-11-14)
        self._equip_sent: int | None = None  # engine.js `_equipSent`: the pickup slot the last sent `$WEAP` equip put on the trigger
        self._gun_spawn_at: float | None = None   # engine.js `_gunSpawnAt`: the last `$SPAWN` write
        self._gun_bind_at: dict | None = None     # engine.js `_gunBindAt`: {slot, at, pending}, when the gun reads the last trigger bind
        self._weap_out: int | None = None   # engine.js `_weapOut`: a `$WEAP` sent since the bound slot last fired (emulator 2026-11-09)
        self._gun_sel: int | None = None    # engine.js `_gunSel`: the slot the gun last fired while bound
        self._rebind_at = 0.0               # ammo.js `rebindAt`, in seconds
        self._disarm_note: dict[int, int] = {}   # ammo.js `disarmNote`: disarmed slots outside the account
        self._prev_ammo: dict[int, int] = {}       # per weapon slot ($ALCD token 3): last mag seen
        self._charge_lock_fix: dict | None = None  # F226: engine.js `_chargeLockFix`, one phone reload per charge lock
        self._shot_acct: dict[int, dict] = {}   # F259: per slot, the node's OWN magazine account -- see `_acct_live`
        self._last_spent: int = 0       # F259: rounds the LAST $ALCD actually cost, off the account (`_acct_spent`)
        # S42/F259 (engine.js `_recoil`): the ACTIVE weapon's accuracy model, or None (no profile, recoil off, no
        # life). `_recoil_arm` builds it at a spawn, a revive and a swap; a head and the match end drop it. Its `slot`
        # is the slot a round must come out of to count as fire (`_acct_spent`). Times in it are whole ms.
        self._recoil: dict | None = None
        self._accuracy_offset = 0          # engine.js `_accuracyOffset`: the t4 modifier last written; t4 survives `$WEAP`
        self._native_acc_until = 0         # engine.js `_nativeAccUntil` (ms): native fn-23 (EMP) owns t4 until this
        # S53 (engine.js `smoke`/`gunAcc`/`_accZeroAt`/`_smokeHirAt`, all ms): a fn-23 smoke, the last reported accuracy,
        # and the two halves of a smoke landing that `_smoke_check` pairs
        self.smoke: dict | None = None
        self.gun_acc: float | None = None
        self._acc_zero_at: int | None = None
        self._smoke_hir_at: int | None = None
        self._native_acc_why: str | None = None
        self._acc_hold_until = 0           # engine.js `_accHoldUntil` (ms): the writer stands down until this
        self._acc_hold_why: str | None = None
        self._prev_reserve: dict[int, int] = {}    # per weapon slot: last reserve seen -- the stun restore needs the LIVE pair (F15/F87)
        self.heat_by_slot: dict[int, int] = {}     # per weapon slot ($ALCD token 5): last heat seen (engine.js `heatBySlot`)
        self._vent_lock: int | None = None         # ammo.js `ventLock` (polish r1): the slot whose Energy Rifle lock is on
        self._heat_at: dict[int, float] = {}       # per slot, `self.now()` of the last heat token (ammo.js `heatAt`)
        # F15: {at, until, ammo: {slot: [mag, reserve]}} while an EMP has the gun disarmed; the ammo is the LIVE count to restore
        self.stunned: StunnedState | None = None
        # S16: the poison tick clock in flight (engine.js `poison`), and the two windows it hands to `_on_pools`/
        # the death path: `_dot_echo` is {at, pool, n} of the last tick write until DOT_ECHO_S has passed (an
        # $HP inside it that moves that pool by exactly the tick is the tick's own echo); `_dot_kill` is
        # {at, num, team} of the last HEALTH tick write, read within DOT_KILL_S to credit a death the tick
        # itself caused. `_last_hir_at` is a real $HIR's own clock, so a genuine hit landing after the tick is
        # the kill, never the tick.
        self.poison: PoisonState | None = None
        self._dot_echo: DotEchoState | None = None
        self._self_gun_pools: dict | None = None   # F438 polish r2 (engine.js `_selfGunPools`)
        self._self_hit_used: int | None = None   # F438 polish r2/r3 (engine.js `_selfHitUsed`): the `$HIR` seq of the last word given back
        self._self_echo: dict | None = None   # F438 (engine.js `_selfEcho`): the pools a self-hit restore/revive put back
        self._dot_kill: DotKillState | None = None
        self._last_hir_at: float | None = None
        # engine.js `_lastHitFact.at`: the clock of the last hit that MOVED a pool. A smoke, EMP or Breacher word stamps
        # `_last_hir_at` too, so the poison-kill rule reads this one (integration pass 2026-09-23).
        self._last_dmg_hit_at: float | None = None
        self._pending: list[asyncio.Task] = []
        self._loop: asyncio.AbstractEventLoop | None = None   # reactions run here; see _spawn_task (2026-09-07)
        # 2026-09-07 (bench): `state()` measured 527-658 ms on real hardware -- almost entirely
        # `voices.options()` / `board_view()` / `voice_view()` re-walking the ~2477-id sound catalog
        # (`sounds.on_gun_ids()` rebuilds its set from scratch every call), and the page polls
        # `/api/state` every 700 ms. `_cache` memoizes everything below that depends only on the
        # compiled bundle/profile -- cleared in ONE place, the top of `recompile()`, which is the only
        # place `self.bundle`/`self.config`/`self.profile["voice"/"voice_slots"]` are ever assigned
        # (grep confirms it). Genuinely live fields (telemetry, the log, `board_playing`,
        # `voice_verdicts`, `rolled`, `scream_this_life`) are never put in here -- they are merged back
        # in fresh on every call, on top of the cached base, so caching can never go stale.
        self._cache: dict = {}
        self._voices_options_cache: list[_voices.VoiceCatalogOption] | None = None  # process-static (VOICE_PACKS + catalog)
        self.config: GameConfig = default_config("tdm")
        self.bundle: FrameBundle
        self.player: Player
        self.walk: WalkState | None = None     # the guided walkthrough (walk_start / walk_verdict)
        self.verdict_sink = verdict_sink or _append_verdict
        self._external: GameConfig | None = None  # a GameConfig pulled from MC (load_config); None = selectors
        self._local_pres: dict | None = None   # a patched presentation for the selector-built game
        # the SOUNDBOARD (Tony 2026-09-06: "act as the character selection and let me hear and test all of these"):
        # a character chosen independently of the game voice, PLAY ALL through its lines, a verdict per line
        self.board_voice: str = self.profile["voice"]
        self.board_playing: str | None = None
        self._board_gen = 0
        self.voice_verdict_sink = voice_verdict_sink or _append_voice_verdict
        self.voice_verdicts: dict = voice_verdicts if voice_verdicts is not None else (_load_voice_verdicts() if voice_verdict_sink is None else {})
        self.recompile()

    # ---- profile / bundle -------------------------------------------------------------------------
    def set_profile(self, **kw) -> dict:
        voice_changed = False
        for k, v in kw.items():
            if k not in self.profile:
                raise ValueError(f"unknown profile key {k!r}")
            if k == "voice":
                v = str(v or "").lower()
                if v not in VOICE_PACKS:
                    raise ValueError(f"voice must be one of {sorted(VOICE_PACKS)}")
                if v != self.profile["voice"]:
                    self.profile["voice_slots"] = {}          # the slots were picked for the OLD family
                    voice_changed = True
            if k == "voice_slots":
                if v and not isinstance(v, dict):
                    raise ValueError("voice_slots must be an object {role: sound id}")
                v = _voices.check_slots(v if isinstance(v, dict) else None)
                voice_changed = voice_changed or v != self.profile["voice_slots"]
            if k == "mode" and v not in MODES:
                raise ValueError(f"mode must be one of {MODES}")
            if k == "gun" and v not in GUN_IN_PLAY:
                raise ValueError(f"gun must be one of {GUN_IN_PLAY}")
            if k == "headset" and v not in HEADSET_IN_PLAY:
                raise ValueError(f"headset must be one of {HEADSET_IN_PLAY}")
            if k == "preset" and v not in (None, "") and v not in _pres.PRESETS:
                raise ValueError(f"preset must be one of {sorted(_pres.PRESETS)}")
            if k == "station_source":
                v = v or None
                if v is not None and v not in STATION_SOURCES:
                    raise ValueError(f"station_source must be null (as the config says) or one of {sorted(STATION_SOURCES)}")
            if k == "stun":
                v = None if v in (None, "") else _int_value(v)
                if v is not None and not 0 <= v <= 60:
                    raise ValueError("stun must be null (off), 0 (the 10 s default) or a duration 1..60 s (F15/A20)")
            if k in ("night", "shields"):
                v = bool(v)
            if k == "tid":
                v = _int_value(v)
            if k == "preset" and v == "":
                v = None
            if k in ("mode", "preset") and self.profile.get(k) != v:
                self._external = None; self._local_pres = None    # the selectors take over from a pulled config
            if k == "mode" and self.profile.get(k) != v:
                self.profile["preset"] = None                     # a new mode starts on ITS default preset
            if k == "gun":
                self._gun_touched = True                          # an explicit pick: honour it over the preset from now on
            if k == "headset":
                self._headset_touched = True
            _set_profile_field(self.profile, k, v)
        self.recompile()
        self._log(f"profile: {self.profile}", "info")
        if voice_changed:
            self.rolled = {}
            self._log(f"voice: {self.speaker()} -- re-ARM to write the new $PSET", "warn")
        return self.state()

    def speaker(self) -> str:
        return _voices.family_name(_voices.family(self.profile["voice"]))

    def set_voice_slot(self, role: str, id: str | None = None) -> dict:
        """Pick which of the family's lines sits in ONE `$PSET` voice field (or the kill cue); null clears it.
        The head is only written by ARM, so the page says re-ARM."""
        if role not in _voices.VOICE_ROLES:
            raise ValueError(f"voice slot role must be one of {_voices.VOICE_ROLES}")
        slots = dict(self.profile["voice_slots"])
        if id in (None, ""):
            slots.pop(role, None)
        else:
            slots.update(_voices.check_slots({role: id}))
        return self.set_profile(voice_slots=slots)

    # ---- the SOUNDBOARD ------------------------------------------------------------------------------
    def voice_board(self, voice: str | None = None) -> dict:
        """Point the board at a character (any of VOICE_PACKS) without touching the game's voice."""
        v = str(voice or self.profile["voice"]).lower()
        if v not in VOICE_PACKS:
            raise ValueError(f"voice must be one of {sorted(VOICE_PACKS)}")
        if v != self.board_voice:
            self.voice_board_stop()
        self.board_voice = v
        self._log(f"soundboard: {_voices.family_name(_voices.family(v))} ({_voices.family(v)})", "info")
        return self.state()

    def board_lines(self) -> list[dict]:
        v = self.board_voice
        slots = self.profile["voice_slots"] if v == self.profile["voice"] else None
        return _voices.lines(v, slots)

    def voice_board_play(self, voice: str | None = None, from_slot: str | None = None) -> dict:
        """PLAY ALL: every line of the board's character in slot order, `duration + 0.5 s` apart, as a background
        task (the page polls `board.playing`); a second PLAY ALL or STOP cancels the running one."""
        if voice:
            self.voice_board(voice)
        lines = self.board_lines()
        if from_slot:
            idx = next((i for i, l in enumerate(lines) if l["slot"] == str(from_slot).upper() or l["id"] == str(from_slot).upper()), 0)
            lines = lines[idx:]
        self._board_gen += 1
        self._log(f"soundboard: playing {len(lines)} lines of {_voices.family_name(_voices.family(self.board_voice))}", "ok")
        self._spawn_task(self._board_run(self._board_gen, lines))
        return self.state()

    async def _board_run(self, gen: int, lines: list[dict]) -> None:
        try:
            for l in lines:
                if gen != self._board_gen:
                    return
                self.board_playing = l["id"]
                self._log(f"board {l['id']} {l['role_words']}: {l['words']}", "info")
                await self.write([_voices.play_line_frame(l["id"])], f"soundboard {l['id']}", gap_ms=0)
                await self.sleep(float(l.get("duration_s") or 1.0) + 0.5)
            if gen == self._board_gen:
                self._log("soundboard: done", "ok")
        finally:
            if gen == self._board_gen:
                self.board_playing = None

    def voice_board_stop(self) -> dict:
        if self.board_playing is not None:
            self._log("soundboard: stopped", "info")
        self._board_gen += 1
        self.board_playing = None
        return self.state()

    def voice_verdict(self, voice: str | None, id: str, ok: bool | None, note: str = "") -> dict:
        """✓ / ✗ for one line of a character, appended to ~/.brx-mcp/voice-verdicts.jsonl and kept in memory."""
        v = str(voice or self.board_voice).lower()
        if v not in VOICE_PACKS:
            raise ValueError(f"voice must be one of {sorted(VOICE_PACKS)}")
        sid = str(id or "").upper()
        line = next((l for l in _voices.lines(v) if l["id"] == sid), None)
        if line is None:
            raise ValueError(f"{id!r} is not a line of {v}")
        if ok not in (True, False, None):
            raise ValueError("ok must be true, false or null")
        rec = {"t": time.time(), "voice": v, "family": _voices.family(v), "id": sid, "slot": line["slot"], "role": line["role"],
               "words": line["words"], "ok": ok, "note": note or ""}
        self.voice_verdicts.setdefault(v, {})
        if ok is None:
            self.voice_verdicts[v].pop(sid, None)
        else:
            self.voice_verdicts[v][sid] = {"ok": ok, "note": note or ""}
        try:
            self.voice_verdict_sink(rec)
        except Exception as e:
            self._log(f"voice verdict not saved: {e}", "warn")
        self._log(f"voice {v} {sid}: {'PASS' if ok else 'cleared' if ok is None else 'FAIL'}{' -- ' + note if note else ''}", "ok" if ok else "warn" if ok is False else "info")
        return self.state()

    async def voice_line(self, id: str) -> dict:
        """Play ONE line of the voice (a hit sound or a personality moment) on the announcer slot."""
        sid = str(id or "").upper()
        if sid not in _snd.on_gun_ids():
            raise ValueError(f"{id!r} is not a sound on the gun")
        line = next((l for l in _voices.lines(self.profile["voice"], self.profile["voice_slots"]) if l["id"] == sid), None)
        why = f"voice line {sid}" + (f" ({line['role_words']}: {line['words']})" if line else f" ({_snd.describe(sid)})")
        await self.write([_voices.play_line_frame(sid)], why, gap_ms=0)
        return self.state()

    def load_config(self, config: object, source: str = "mc") -> dict:
        """Drive the stage from a FULL GameConfig (what a running MC has applied) instead of the selectors.
        Everything on the page -- event buttons, bursts, headset sequences, gun body -- is then exactly
        what that game's bundle carries. The selectors keep showing what the config says."""
        if not _is_game_config(config):
            raise ValueError("config must be a GameConfig object with a mode")
        self._external = config.copy()
        pres = _pres.resolve(config)
        self.profile.update(mode=config["mode"], preset=pres.get("preset") if pres.get("preset") in _pres.PRESETS else None,
                            gun=pres.get("gun", {}).get("in_play", "native"), headset=pres.get("headset", {}).get("in_play", "dark"),
                            night=bool(config.get("night", False)), environment=config.get("environment", "outdoor"))
        self._gun_touched = False; self._headset_touched = False   # showing this config's OWN truth until touched again
        self.recompile()
        self._log(f"config loaded from {source}: {config.get('mode')} / {pres.get('preset')} (id {config.get('config_id')})", "ok")
        return self.state()

    def patch_presentation(self, patch: dict) -> dict:
        """Merge a presentation patch (the PUT /api/config {"presentation": …} shape) into the current game
        and recompile -- so an event's sound / colours can be changed and tried in the same minute."""
        base = (self._external or self.config).get("presentation")
        merged = _pres.merge(base, patch)          # raises ValueError on anything the server would refuse
        if self._external is not None:
            self._external["presentation"] = merged
        else:
            self._local_pres = merged
        self.recompile()
        self._log(f"presentation patched: {patch}", "ok")
        return self.state()

    def recompile(self, roll: bool = False) -> None:
        """Rebuild the bundle. `roll=True` (ARM / REROLL only) draws the $PSET death scream / short pain
        from the family's equal takes (A15, Tony 2026-09-06: "they are all equal and should be picked at random to
        make the sounds more dynamic"); every other recompile is un-rolled so the pickers and the state stay put."""
        self._cache = {}    # every profile/bundle-derived state() cache below is now stale
        p = self.profile
        # 2026-09-07: only re-patch gun/headset onto the presentation when the OPERATOR actually chose
        # one (`_gun_touched`/`_headset_touched`, set by set_profile()) -- re-patching the selector's
        # literal unconditionally, on every recompile, made every game read `preset: "custom"` the
        # moment its value stopped matching the preset's own default (exactly what happened when
        # GUN_DEFAULT changed under it). An untouched selector leaves the preset's own choice alone.
        gun_patch: dict = {"in_play": p["gun"]} if self._gun_touched else {}
        hs_patch: dict = {"in_play": p["headset"]} if self._headset_touched else {}
        external = self._external
        if external is not None:
            cfg: GameConfig = external.copy()
            cfg["night"] = p["night"]
            ext_patch = {k: v for k, v in {"gun": gun_patch, "headset": hs_patch}.items() if v}
            cfg["presentation"] = _pres.merge(cfg.get("presentation"), ext_patch)
        else:
            cfg = default_config(p["mode"])
            cfg["environment"] = p["environment"]
            cfg["night"] = p["night"]
            patch: dict = {}
            if p["preset"]:
                patch["preset"] = p["preset"]
            if gun_patch:
                patch["gun"] = gun_patch
            if hs_patch:
                patch["headset"] = hs_patch
            base = getattr(self, "_local_pres", None) if not p["preset"] else None
            cfg["presentation"] = _pres.merge(base or cfg.get("presentation"), patch)
        if p["shields"]:
            # S45 (weapon-design.md §7.3): the Shields preset itself, now that `health.max_shield` is a
            # real config field -- used to be armour-0 over a made-up 30 HP with the shield pinned at
            # a fixed 70 no config field could move (`compile._to_gc` armed a constant then). The bench
            # now rehearses the actual balance, not just the recharge cycle.
            hp, armor, shield = HEALTH_PRESETS["shields"]
            cfg["health"] = {"max_hp": hp, "max_armor": armor, "max_shield": shield, "preset": "shields"}
        if p["max_shield"] is not None:
            # S45: a bare numeric override -- rehearses a shield ceiling beside ORDINARY armour
            # (`shields=True` above always zeroes it), for cases like "does the ceiling-crossing cue
            # fire" that do not care whether armour is the shields-preset's own 0.
            h = cfg["health"]
            hp2, armor2, shield2 = h["max_hp"], h["max_armor"], int(p["max_shield"])
            cfg["health"] = {"max_hp": hp2, "max_armor": armor2, "max_shield": shield2,
                             "preset": resolve_health_preset(hp2, armor2, shield2)}
        station_source = p["station_source"]
        if station_source:
            cfg["station_source"] = station_source      # F102: the operator's override of the objective source
        stun = p["stun"]
        if stun is not None:
            cfg["stun"] = {} if stun == 0 else {"duration_s": stun}  # F15: the EMP cell becomes a stun; compile ships fn-24
        teams = cfg["teams"]
        team = next((t for t in teams if int(t["tid"]) == int(p["tid"])), teams[0])
        self.profile["tid"] = int(team["tid"])
        player: Player = {"player_id": "stage", "player_num": 7, "display": "STAGE", "team_id": team["team_id"],
                          "node_id": None, "gun_id": None, "voice": p["voice"],
                          "voice_slots": dict(p["voice_slots"]), "ready": True,
                          "loadout": {"weapons": [{"weapon_id": "assault_rifle"}, {"weapon_id": "shotgun"}]}}
        self.player = player        # engine.js `this.player`: the kit the reload takeover is timed from
        self.config = cfg
        if roll:
            try:
                self.bundle = self.compiler.compile(cfg, player, teams, roll=self.rng)
            except TypeError:                                   # a compiler without the A15 roll: nothing to draw from
                self.bundle = self.compiler.compile(cfg, player, teams)
                self._log("this compiler has no $PSET roll (pre-A15): the family defaults are written", "warn")
            self.rolled = dict((self.bundle.get("voice") or {}).get("rolled") or {})
        else:
            self.bundle = self.compiler.compile(cfg, player, teams)
        # F213: mirror of engine.js `_headPool()` -- the pool ceiling the compiled `$PSET` actually
        # arms (per-player overrides + the body_armor perk's `max_armor_add` baked in by `_to_gc`),
        # not the bare `cfg["health"]` this stage's fixed player has no overrides to move away from
        # today. Reading it back keeps the stage honest if a perk/override ever reaches this harness.
        pool = _mc_frames.head_pool(self.bundle.get("head"))
        self.max_hp, self.max_armor = pool if pool is not None else (int(cfg["health"]["max_hp"]), int(cfg["health"]["max_armor"]))
        # S45: the shield CEILING, from the same head. There is no `cfg["health"]` fallback to take -- §2 Health
        # carries hp and armour only -- so an unreadable head means 0: no ceiling, and nothing can reach it.
        self.max_shield = _mc_frames.head_shield(self.bundle.get("head"))
        # an UNTOUCHED selector shows the truth: whatever the preset/config actually resolved to, not
        # a stale literal from before GUN_DEFAULT/HEADSET_DEFAULT last changed underneath it.
        eff = (cfg.get("presentation") or {})
        if not self._gun_touched:
            eg = (eff.get("gun") or {}).get("in_play")
            if eg in GUN_IN_PLAY:
                self.profile["gun"] = eg
        if not self._headset_touched:
            eh = (eff.get("headset") or {}).get("in_play")
            if eh in HEADSET_IN_PLAY:
                self.profile["headset"] = eh

    def roll_text(self) -> str:
        """`death scream V34 "AHHH", short pain V3H "MMMM"` for the log and the page."""
        return ", ".join(f"{_voices.ROLE_WORDS.get(r, r) if r in _voices.ROLE_WORDS else r.replace('_', ' ')} {i} \"{_snd.describe(i)}\""
                         for r, i in self.rolled.items())

    def reroll(self) -> dict:
        """Draw the $PSET takes again WITHOUT writing: the picks show on the page; ARM writes (and re-rolls)."""
        self.recompile(roll=True)
        self._log("rolled: " + (self.roll_text() or "nothing to roll (every field is pinned or has one take)") + " -- written to the gun on ARM", "info")
        return self.state()

    def _tryoutFrameSlot(self, frames) -> int:
        """Mirror of engine.js `_tryoutFrameSlot` (polish-loop pass 3, field 2026-09-12): the gun-wire slot a
        try-out's `$WEAP`/`$AMMO` frames actually target, read from the frames rather than guessed from the
        rack tab (a try-out always lands in slot 0). First frame naming a slot wins; frames with no slot token
        are skipped; falls back to 0. The stage has no try-out path of its own, so this exists to keep the
        mirror honest: the same frames must resolve to the same slot on both sides."""
        for f in frames or []:
            m = re.match(r"^\$(?:WEAP|AMMO),(\d+),", f)
            if m:
                return int(m.group(1))
        return 0

    def _pick_cue(self, kind: str) -> tuple[str | None, str]:
        """A15: one random take from `cue_pools[kind]` (kill confirms + taunts on a kill, the pains, …), else `cues[kind]`.
        Returns (frame, ' (V3K: Ooh, bet that hurt.)') so the log names the take."""
        cues = self.bundle.get("cues", {})
        if kind in cues and cues[kind] == "":
            return "", ""                                        # deliberately mute (announcer off): no pool override
        pool = (self.bundle.get("cue_pools") or {}).get(kind)
        if isinstance(pool, list) and len(pool) > 1:
            fr = self.rng.choice(pool)
            sid = _cue_id(fr)
            return fr, f" ({sid}: {_snd.describe(sid)})" if sid else ""
        return self.bundle.get("cues", {}).get(kind), ""

    def _pick_frame(self, kind: str) -> tuple[str | None, str, str]:
        """A15.3: one random full frame from `bundle[kind]` (a LIST of complete frames -- `pset_pool`: one
        `$PSET` per death-scream take). `(None, '', '')` when the bundle has no such pool (pre-A15.3
        compiler), so nothing extra is written. Mirrors engine.js `_pickFrame`."""
        pool = self.bundle.get(kind)
        if not isinstance(pool, list) or not pool:
            return None, "", ""
        i = self.rng.randrange(len(pool)) if len(pool) > 1 else 0
        frame = pool[i]
        tag = f" {i + 1}/{len(pool)}" if len(pool) > 1 else ""
        toks = _toks(frame)
        sid = toks[10] if kind == "pset_pool" and len(toks) > 10 else ""   # $PSET token 10 = deathScream
        return frame, tag, sid

    def _pain(self, dmg: int, proto: int | None, pool: str | None = None) -> None:
        """A15.3 (Tony 2026-09-06 bench): the three `$PSET` pain fields ship EMPTY and WE play the grunt on
        each SURVIVED hit -- `pain_melee` on a melee word (ir protocol 13), `pain_long` when the hit took at
        least `voice.pain_long_min` (shotgun / snipers / power weapons), else `pain_short`; one random take of
        that pool. Gated to one grunt per PAIN_GAP_S (dropped, never queued). Never called on the lethal hit
        (the caller returns on death before reaching this). Mirrors engine.js `_pain`.

        A17 (Tony 2026-09-07): the grunt is the CHARACTER being hurt, so it only plays when the hit reached
        HEALTH. `pool` is the innermost pool that moved; a hit absorbed by armour or shield is a hit on
        EQUIPMENT and the firmware's own material sound ($PSET hitArrmor / hitShield) is the feedback."""
        f = self.bundle
        if pool and pool != "health":
            self._log(f"pain: not played -- {pool} absorbed it (A17: the character grunts for HEALTH only)", "info")
            return
        # A17.3 (Tony, bench 2026-09-07, answered "total"): `dmg` is the TOTAL pools lost, armour and shield
        # included, NOT the HP portion. A big hit sounds big regardless of what stopped it -- so the hit that
        # breaks THROUGH armour sums absorbed armour plus HP taken and can trip the long pain for a small HP
        # loss. Deliberate; the one place the A17 gate and the pain SIZING disagree. Mirrors engine.js.
        long_min = ((f.get("voice") or {}).get("pain_long_min")) or 40
        kind = "pain_melee" if proto == 13 else ("pain_long" if dmg >= long_min else "pain_short")
        cues = f.get("cues", {})
        cue_pools = f.get("cue_pools") or {}
        if not (cues.get(kind) or cue_pools.get(kind)):
            return                          # pre-A15.3 bundle: the firmware's own pains play instead
        now = self.now()
        # F478: in whole ms, as engine.js `now - _lastPainAt < PAIN_GAP_MS`: a float clock read a hit exactly 600 ms on as inside
        if self._last_pain_at is not None and round((now - self._last_pain_at) * 1000) < round(PAIN_GAP_S * 1000):
            self._log(f"pain {kind[5:]}: dropped (another inside {int(PAIN_GAP_S * 1000)} ms)", "info")
            return
        # F478 (engine.js `_pain`, docs/announcer.md): a grunt is stale PAIN_STALE_MS after its hit. One that would wait
        # longer than that in the gun's FIFO (behind the hit's own row sound, or a line already playing) is dropped.
        now_ms = self._now_ms()
        self._audio_sync(now_ms)
        busy = self._gun_audio.free_at(now_ms) - now_ms
        if busy > PAIN_STALE_MS:
            self._log(f"pain {kind[5:]}: dropped -- the gun is busy for {busy} ms (PAIN_STALE_MS)", "info")
            return
        self._last_pain_at = now
        fr, tag = self._pick_cue(kind)
        if fr:
            self._spawn_task(self.write([fr], f"pain {kind[5:]}{tag} {dmg} dmg", gap_ms=0))

    @staticmethod
    def _line_tag(frame: str | None, tag: str) -> str:
        """` + spawn line (VAN: Hoorah!)` for a write reason (the pick's own tag, or the id + words of a single take)."""
        if not frame:
            return ""
        if tag:
            return " + spawn line" + tag
        sid = _cue_id(frame)
        return f" + spawn line ({sid}: {_snd.describe(sid)})" if sid else " + spawn line"

    def spawn_takes(self) -> list[dict]:
        """A15.2: the spawn pool `[{id, words}]` -- `bundle.voice.spawn` when the compiler says so, else read off the
        spawn cue / pool frames (a pre-A15.2 bundle: empty, the firmware's cry plays)."""
        v = self.bundle.get("voice") or {}
        ids = list(v.get("spawn") or [])
        if not ids:
            pool = (self.bundle.get("cue_pools") or {}).get("spawn")
            frames = pool if isinstance(pool, list) and pool else [self.bundle.get("cues", {}).get("spawn")]
            ids = [i for i in (_cue_id(f) for f in frames if f) if i]
        return [{"id": i, "words": _snd.describe(i)} for i in ids]

    def enemy_tid(self) -> int:
        mine = int(self.profile["tid"])
        others = [int(t["tid"]) for t in self.config["teams"] if int(t["tid"]) != mine]
        return others[0] if others else (2 if mine == 1 else 1)

    # ---- link -------------------------------------------------------------------------------------
    async def scan(self, duration_s: int = 6) -> list[dict]:
        self._log(f"scanning {duration_s} s…", "info")
        self.scan_results = await self.mgr.scan(duration_s)
        self._log(f"scan: {len(self.scan_results)} device(s)", "info")
        return self.scan_results

    async def connect(self, address: str) -> dict:
        if self.connected:
            await self.disconnect()
        await self.mgr.connect(address, self.alias, on_frame=self._on_frame)
        self.address = address
        self.connected = True
        self._hold_accuracy_writes("relink")   # engine.js holds t4 while `reconciling`; the stage has no reconcile, so it holds ACC_HOLD_MS
        self._last_gun_frame_at = self.now()     # F208 (engine.js `onBleConnected`): the quiet clock restarts at the link
        self._last_seq = 0
        self._reacted_seq = 0
        await self._relink_trigger()
        self._log(f"connected {address}", "ok")
        return self.state()

    async def disconnect(self) -> dict:
        self._cancel_pending_play_writes()
        if self.connected:
            try:
                await self.mgr.disconnect(self.alias)
            except Exception as e:   # the link may already be gone
                self._log(f"disconnect: {e}", "warn")
        self.connected = False
        self._gun_lever = None; self._end_reload("dropped"); self._bmap_sent = None; self._equip_sent = None
        self._operator_resync_pending = None
        self._mag_query = None; self.switching = None; self._bind_due = None   # F542 review (engine.js `onBleDropped`): no query or swap survives the link
        self._log("disconnected", "info")
        return self.state()

    # ---- writes -----------------------------------------------------------------------------------
    def _tid_after_pset(self, frames: list[str]) -> list[str]:
        """F206 (bench 2026-09-16): any `$PSET` clears the gun's team until a `$TID` follows; `$SPAWN` and `$SIR`
        do not. Mirrors engine.js `_tidAfterPset`: a `$PSET` with no later `$TID` in the same write gets the
        team (this write's last `$TID`, else the last one written, else the bundle head's) right behind it."""
        last_pset = max((i for i, f in enumerate(frames) if f.startswith("$PSET,")), default=-1)
        last_tid = max((i for i, f in enumerate(frames) if f.startswith("$TID,")), default=-1)
        if last_tid >= 0:
            try:
                self._gun_tid = int(frames[last_tid].split(",")[1])
            except ValueError:
                pass
        if last_pset < 0 or last_tid > last_pset:
            return frames
        tid = self._live_tid()
        if tid is None:
            return frames
        return frames[:last_pset + 1] + [f"$TID,{tid},*"] + frames[last_pset + 1:]

    def _live_tid(self) -> int | None:
        """engine.js `_liveTid`: the last `$TID` written, else the bundle head's. None when there is neither."""
        tid = self._gun_tid
        if tid is None:
            head = next((f for f in (getattr(self, "bundle", None) or {}).get("head", []) if f.startswith("$TID,")), None)
            tid = int(head.split(",")[1]) if head else None
        return tid

    def _bind_rows(self, frames: list[str]) -> list[str]:
        """engine.js `_bindRows`: bind trigger rows to the held slot and unbind ALT. PURE."""
        if self._alt_reloads() and any(f.startswith("$SPAWN,") for f in frames):   # engine.js `_bindRows` (bench 2026-11-14)
            frames = [f for f in frames if f != ALT_RELOAD] + [ALT_RELOAD]
        if not any(f.startswith("$BMAP,") for f in frames):
            return frames
        out = []
        for frame in frames:
            match = re.match(r"^\$BMAP,([01]),(\d+),", frame)
            if not match:
                out.append(frame)
                continue
            button, action = match.groups()
            if button == "1":
                out.append(frame if action in ("97", "98") else ALT_UNBOUND)
                continue
            if int(action) > 11:
                out.append(frame)
                continue
            want = self._bound_slot()
            out.append(frame if want == int(action) else f"$BMAP,0,{want},,,,,*")
        return out

    def _note_bind_sent(self, frames: list[str], result: Awaitable[None]) -> Awaitable[None]:
        """engine.js `_noteBindSent`: remember the last trigger row (and a pickup's lone `$WEAP` equip, Codex r2) and forget
        either if its write fails."""
        weaps = [f for f in frames if f.startswith("$WEAP,")]
        es = int(weaps[0].split(",")[1]) if len(weaps) == 1 and weaps[0].split(",")[1].isdigit() and int(weaps[0].split(",")[1]) >= 2 else None
        if es is not None:
            self._equip_sent = es
        # engine.js `_noteBindSent`: a `$WEAP` moves the gun's current weapon; a `$CLEAR` head resets the selection
        ws: int | None = None
        prev_out = self._weap_out
        if "$CLEAR,*" in frames:
            self._weap_out = None
            self._gun_sel = None
        elif weaps and weaps[-1].split(",")[1].isdigit():
            ws = int(weaps[-1].split(",")[1])
            self._weap_out = ws
        bm = next((f for f in reversed(frames) if re.match(r"^\$BMAP,0,\d+,", f)), None)
        fn = int(bm.split(",")[2]) if bm is not None else None
        if fn is not None:
            self._bmap_sent = fn
        # engine.js `_write`: the gun reads a trigger bind one air time after it leaves (the swap timer); pending until sent
        bind_at = {"slot": fn, "at": self.now() + GUN_SPAWN_AIR_S, "pending": True} if fn is not None and fn < 98 else None
        if bind_at is not None:
            self._gun_bind_at = bind_at
        if es is None and fn is None and ws is None:
            return result

        def sent() -> None:
            if bind_at is not None and bind_at["pending"]:
                bind_at["pending"] = False
                bind_at["at"] = max(bind_at["at"], self.now() + GUN_SPAWN_AIR_S)

        async def settled() -> None:
            try:
                await result
                sent()
            except BaseException:
                sent()
                if fn is not None and self._bmap_sent == fn:
                    self._bmap_sent = None
                if es is not None and self._equip_sent == es:
                    self._equip_sent = None
                if ws is not None and self._weap_out == ws:
                    self._weap_out = prev_out
                raise

        return settled()

    def _bind_tick(self, now: float) -> None:
        """engine.js `_bindTick`: repair the trigger binding outside a queued life burst.

        The stage has no tutorial, rejoin reconcile or reconnect resync state machine.
        """
        async def repair() -> None:
            # Let this tick's writers start before checking, including the weapon delay release below in poll().
            await asyncio.sleep(0)
            if not (self.connected and self.spawned and self.alive):
                return
            if self._life_burst is not None:
                return
            want, sent = self._bound_slot(), self._bmap_sent
            if sent == want or (want != 98 and want >= 2 and sent is not None and sent != 98 and self._equip_sent == want):
                return
            if now - self._bind_tick_at < self.BIND_RETRY_S:
                return
            self._bind_tick_at = now
            why = f"trigger binding repair ({'unknown' if sent is None else sent} -> {want})"
            if want == 98:
                await self.write([TRIGGER_HOLD], why)
            else:
                await self._bind_write(want, why, sent)

        self._spawn_task(repair())

    def _bound_slot(self) -> int:
        """engine.js `_boundSlot`: a weapon delay, swap or phone reload holds the trigger. PURE."""
        if self._trigger_pending or self._bind_due or (self.reloading and self.reloading.get("soft")):
            return 98
        slot = self.active_slot
        return slot if isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot <= 11 else 0

    def _hold_trigger(self, why: str) -> None:
        """engine.js `ammoHost.holdTrigger`: hold separately from the swap sound."""
        self._spawn_task(self.write([TRIGGER_HOLD], f"{why}: hold the trigger"))

    def _rebind(self, why: str, fired: int | None = None) -> None:
        """engine.js `_rebind` (bench 2026-11-29, step 25): a round from another loadout slot than the one bound. A repeat
        `$BMAP` cannot cure a gun that took a bind in its own reload; the bound slot's own `$WEAP` can (the frozen emulator).
        So hold the trigger, then bind with the re-equip (`_bind_write`)."""
        s = self.active_slot
        if fired in (0, 1) and s in (0, 1) and fired != s and self.connected and not self._trigger_pending:
            self._weap_out, self._gun_sel = fired, s   # the gun's weapon is the slot that fired; its selection is the bind it took

            life = self._life_queued

            async def hold_then_bind() -> None:
                await self.write([TRIGGER_HOLD], f"re-bind: {why}: hold the trigger")
                if self._life_queued == life and self.active_slot == s:   # an ALT or a new life in the await binds for itself
                    self._bind_trigger(s, f"re-bind: {why}")
            self._spawn_task(hold_then_bind())
            return
        self._bind_trigger(s, f"re-bind: {why}")

    def _bind_trigger(self, slot: int, why: str) -> None:
        """engine.js `_bindTrigger`: a weapon delay keeps ownership until its live write."""
        if self._trigger_pending:
            self._log(f"{why}: the weapon delay holds the trigger; it binds slot {self.active_slot} when it ends", "info")
            return
        if not self.connected:
            return
        # engine.js `_write` stamps the bind at the hand-off, inside this tick; the stage's write runs as a task, so stamp it here
        self._gun_bind_at = {"slot": slot, "at": self.now() + GUN_SPAWN_AIR_S, "pending": True}
        self._spawn_task(self._bind_write(slot, f"{why}: bind the trigger", self._bmap_sent))

    async def _bind_write(self, slot: int, why: str, sent: int | None) -> None:
        """engine.js `_bindWrite` (emulator 2026-11-09): while a `$WEAP` for another slot is out, a bind re-equips its slot
        (head `$WEAP`, `$AMMO` with the live counts, then the `$BMAP`) when it binds the slot the gun last fired while bound
        (`_gun_sel`, or an unknown one), only while the trigger is held (98)."""
        out, bind = self._weap_out, f"$BMAP,0,{slot},,,,,*"
        if not self._reequip_wanted(slot):
            await self.write([bind], why)
            return
        weap = self._reequip_row(slot, sent)
        if weap is None:
            self._log(f"{why}: the gun's weapon is slot {out}, not {slot}, but "
                      f"{'the head has no $WEAP for slot ' + str(slot) if sent == 98 else 'the trigger is not held'}: $BMAP only", "error")
            await self.write([bind], why)
            return
        lock = self._vent_holds()
        if lock is not None:
            if not self._vent_bind:   # once per lock: the bind repair retries this about twice a second
                self._log(f"{why}: the re-equip of slot {slot} waits, the gun is heat-locked (heat {lock[1]}); "
                          "a $WEAP now would vent it for free", "info")
            self._vent_bind = True
            return
        live = self._live_ammo().get(slot) or [0, 0]
        mag, res = int(live[0] or 0), int(live[1] or 0)
        t = weap.split(",")
        reset = int(t[17]) if len(t) > 17 and t[17].lstrip("-").isdigit() else None
        self._acct_wrote(slot, mag, res, weap=True, reset=reset)
        self._prev_ammo[slot] = mag; self._prev_reserve[slot] = res
        self._log(f"{why}: the gun's weapon is slot {out} (a $WEAP since the bound slot last fired): re-equip slot {slot} at {mag}/{res}", "info")
        await self.write([weap, f"$AMMO,{slot},{mag},{res},1,*", bind], f"{why} (re-equip)")

    def _vent_holds(self) -> tuple[int, int, float] | None:
        """engine.js `_ventHolds` (Tony 2026-11-14, the free vent): a `$WEAP` clears the gun's one heat value, so no mid-life
        `$WEAP` goes out while the newest reading is at or past the lockout on a weapon whose lock does not cool (the Energy
        Rifle). The F226 write clears a Charge Rifle lock, which cools: not held. PURE."""
        if not self.spawned:
            return None
        h = self._heat_now()
        if self._vent_locked():   # engine.js `_ventHolds` (polish r1): the Energy Rifle's lock latches below the lockout
            return h if h is not None else (self._vent_lock or 0, self.HEAT_LOCKOUT, self.now())
        return h if h is not None and h[1] >= self.HEAT_LOCKOUT and not self._heat_cools(h[0]) else None

    def _vent_flush(self) -> None:
        """engine.js `_ventFlush`: once the lock is gone, a held bind re-equip goes out at once. The stage has no pickup
        equip, so it holds no other write."""
        if not self._vent_bind or self._vent_holds() is not None:
            return
        self._vent_bind = False
        self._bind_tick_at = 0.0
        self._bind_tick(self.now())

    def _reequip_wanted(self, slot: int) -> bool:
        """engine.js `_reequipWanted`: a `$WEAP` for another slot is out, and `slot` is the slot the gun last fired while bound,
        or that slot is unknown. PURE."""
        out, sel = self._weap_out, self._gun_sel
        return out is not None and out != slot and (sel is None or sel == slot)

    def _reequip_row(self, slot: int, sent: int | None) -> str | None:
        """engine.js `_reequipRow`: the head `$WEAP` a bind to `slot` re-equips with, only while the trigger is held. PURE."""
        if not (self._reequip_wanted(slot) and sent == 98):
            return None
        return next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{slot},")), None)

    def _undo_gun_reload(self, slot: int, mag: int, res: int) -> None:
        """engine.js `_undoGunReload`: restore the last-fired slot's counts from the lever press."""
        if not (self.spawned and self.alive and self.connected) or self.stunned:
            return
        life = self._life_queued
        had = (self._prev_ammo.get(slot), self._prev_reserve.get(slot))
        a0 = self._shot_acct.get(slot)
        until0 = a0["echo_until"] if a0 else 0.0
        self._acct_wrote(slot, mag, res)
        gen = (self._shot_acct.get(slot) or {}).get("echo_gen")
        self._prev_ammo[slot] = mag; self._prev_reserve[slot] = res
        if self.active_slot == slot:
            self._publish_ammo(slot, mag, res)
        self._log(f"the gun's lever refilled slot {slot}, which the trigger is not bound to: put back {mag}/{res}", "info")

        async def send(tries: int) -> None:
            sent = False

            def on_frame_sent(_frame: str) -> None:
                nonlocal sent
                sent = True

            try:
                ok = await self.write([f"$AMMO,{slot},{mag},{res},1,*"], f"undo the gun's reload of slot {slot}",
                                      on_frame_sent=on_frame_sent)
            except Exception:
                ok = False
            if ok is not False or sent or self._life_queued != life:
                return
            # engine.js (Codex r2): only while nothing has moved since; a gun report since is the truth
            acct = self._shot_acct.get(slot)
            if not (self._prev_ammo.get(slot) == mag and self._prev_reserve.get(slot) == res and (not acct or acct.get("echo_gen") == gen)):
                return
            if tries > 0 and self.connected and not self.stunned:
                self._log(f"undo of slot {slot} failed before it left: once more", "info")
                await send(tries - 1)
                return
            if had[0] is None or had[1] is None or not self._acct_unwrite(slot, had[0], had[1], mag, gen, until0):
                return
            self._prev_ammo[slot] = had[0]; self._prev_reserve[slot] = had[1]
            if self.active_slot == slot:
                self._publish_ammo(slot, had[0], had[1])
            self._log(f"undo of slot {slot} failed: the gun keeps its refill, and so do the books", "error")

        self._spawn_task(send(1))

    def _swap_sound(self, slot: int) -> None:
        """engine.js `_swapSound`: play the target weapon's ReloadPart3 at split index 34."""
        row = next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{slot},")), None)
        tokens = row.split(",") if row else []
        sound = tokens[34].strip() if len(tokens) > 34 else ""
        if re.fullmatch(r"[A-Z][A-Z0-9]{1,4}", sound):
            self._spawn_task(self.write([f"$PLAY,,4,6,{sound},,,,*"], f"swap sound ({sound})"))

    async def write(self, frames: list[str], why: str, gap_ms: int = 60, exact: bool = False, take: bool = False,
                    on_start: Callable[[], None] | None = None, *, model: bool = True, life: bool = False,
                    should_send: Callable[[], bool] | None = None,
                    on_frame_sent: Callable[[str], None] | None = None, settle_rows: bool = False) -> bool | None:
        """engine.js `_write` around the send (F570, milestone review 2026-10-18): a write that carries `$AMMO`/`$WEAP` rows
        holds those rows' echo windows open while it is on the link (at most ECHO_HOLD_MAX_S), because the gun echoes each
        row as it reads it and a real link takes seconds for a head; when it settles they restart, so they close ACC_ECHO_S
        later, unless the write failed before it sent anything: then the hold is put back (F590). Only the write that still owns a window touches it (`_echo_gens`, bug 3 r2 M2)."""
        rows = [f for f in frames if f and (f.startswith("$AMMO,") or f.startswith("$WEAP,"))]
        gens = self._echo_gens(rows) if rows else None
        before = self._echo_untils(rows, gens)
        sent = [0]   # milestone round 4: THIS write's groups that went out (`_send` counts into it), never another write's
        token = _WRITE_SENDS.set(sent)
        frame_token = _WRITE_FRAME_SENT.set(on_frame_sent)
        if rows:
            self._hold_echoes(rows, gens)
        result: bool | None = False
        try:
            result = await self._write_frames(frames, why, gap_ms, exact, take, on_start, model=model, life=life,
                                              should_send=should_send, settle_rows=settle_rows)
            return result
        finally:
            _WRITE_SENDS.reset(token)
            _WRITE_FRAME_SENT.reset(frame_token)
            if rows and result is False and not sent[0]:
                # bug 3 r2 M1: a write that never left (the link was down) lands nothing, so it holds no window: put back what
                # the hold changed. (Round 3: a write that sent a group and then failed restarts them, as the phone does on
                # any settle, since those rows may still echo. F590: the phone now does the same, ammo.js `restoreEchoes`.)
                self._restore_echoes(before, gens)
            elif rows:
                self._restamp_echoes(rows, gens)

    def _echo_untils(self, rows: list[str], gens: dict | None) -> dict:
        """ammo.js `echoUntils` (F590): each owned window's close time before `_hold_echoes`."""
        return {sl: self._shot_acct[sl]["echo_until"] for sl in (gens if gens is not None else self._echo_gens(rows))
                if sl in self._shot_acct}

    def _restore_echoes(self, before: dict, gens: dict | None) -> None:
        """ammo.js `restoreEchoes` (F590): a write that never left lands nothing, so it holds no window."""
        for sl, until in before.items():
            a = self._shot_acct.get(sl)
            if a is not None and a["echo_until"] > until and (gens is None or gens.get(sl) == a.get("echo_gen")):
                a["echo_until"] = until

    async def _write_frames(self, frames: list[str], why: str, gap_ms: int = 60, exact: bool = False, take: bool = False,
                            on_start: Callable[[], None] | None = None, *, model: bool = True, life: bool = False,
                            should_send: Callable[[], bool] | None = None, settle_rows: bool = False) -> bool | None:
        """The one public write path (engine.js `_write`): filter, restore the team, then send a
        play write through the play queue as its groups (`_play_groups`, `_send_job`), and any other write at once.
        `model` False: a stop the caller books in the gun audio model itself (engine.js `_mustWrite`).
        `life`: a spawn/revive burst (`_write_life`, engine.js `job.life`), never dropped as stale (F493).
        `should_send` (engine.js `shouldSend`): False at the send point drops the write unsent, and it returns None.
        Returns False when any group could not be delivered (the link was down), else None."""
        frames = [f for f in frames if f]
        queued_at = self.now()   # engine.js `job.queuedAt`: the CALL time, which every chunk of this write keeps
        # DENY FIRST, THEN THE TEAM. Do not swap these two for tidiness -- the order is the behaviour, and
        # engine.js `_write` does it in exactly this order (`test_stage_mirror` fails if either source moves).
        # Insert the `$TID` first and a denied `$PSET` dropped afterwards leaves that `$TID` behind as an
        # orphan: `$TID` is a KNOWN command, so the deny filter has no reason to take it, and the gun reads a
        # team byte for a `$PSET` that never arrived. Filter first and there is no `$PSET` left to insert
        # behind. No `$PSET` is on the deny list today, so this is latent, not live -- it is written down
        # because the stage exists to PREDICT the phone, and a divergence that is harmless now becomes a
        # wrong bench answer the day someone adds a frame to the list.
        # A frame on the deny list (protocol.DENIED_COMMANDS -- persistent state, pairing, DFU, the IR
        # word-format switch, factory tests, `$DPLAY`'s blocking loop) is dropped and logged, whatever the
        # bundle or the bench script says (transport-hardening.md §4). The `exact` hatch does NOT reach it:
        # a bench rung may skip the team restore, never the deny list.
        from .. import protocol
        denied = [f for f in frames if protocol.is_denied(f)]
        if denied:
            self.refused += len(denied)
            self._log(f"REFUSED {len(denied)} frame(s) the node must never send: "
                      + " ".join(f.split(",")[0] for f in denied), "error", why)
            frames = [f for f in frames if f not in denied]
        if not frames:
            return
        # LAST, and after the deny filter above, for the orphan-`$TID` reason written there. `exact` (the
        # `raw` bench hatch only) writes the operator's frames untouched, so a rung can still send a lone
        # `$PSET` on purpose; every game write restores the team (F206).
        frames = frames if exact else self._tid_after_pset(frames)
        if any(f.startswith("$PLAY,") for f in frames):
            # play-queue.js `enqueue`: a write with a `$PLAY` goes through the play queue as one group per `$PLAY`
            return await self._send_job(_WriteJob(frames, why, gap_ms, take, on_start, queued_at, model, life, should_send,
                                                  settle_rows), self._play_groups(frames, why))
        frames = self._bind_rows(frames)   # a write with no `$PLAY` goes at once
        return await self._deliver_group(_WriteJob(frames, why, gap_ms, take, on_start, queued_at, model, life, should_send),
                                         _PlayEntry(frames, why, queued_at, life, False, self._play_generation), None)

    async def _send_job(self, job: "_WriteJob", groups: list[list[str]]) -> bool | None:
        """Deliver a play write. Its `groups` (`_play_groups`) all join the play queue at the call, as play-queue.js
        `enqueue` queues every job of the write at once, and the write takes its turn on the play lock ONCE and holds it
        across its groups, so no other write goes between them (F690). Each group keeps its own PLAY gap and gun wait. A
        group lets a jumping write pass it only when every group of the write still to go is passable, as `_jumpIndex`
        stops at the first job it may not pass. The groups keep the write's call time, and only the first carries
        `on_start`; a `take` goes with the first group that changes the `$SIR` table. When a `settle_rows` write's rows
        drop, its later groups never go (play-queue.js `_dropRest`)."""
        if not groups:
            return None   # its only sound was a filler it dropped
        take_pending = job.take
        parts: list[tuple[_WriteJob, _PlayEntry]] = []
        for index, group in enumerate(groups):
            # `write` has already filtered and transformed the frames, so a group does not restore `$TID` again,
            # claim the SIR pool twice, or repeat the start callback.
            changes_sir = any(f.startswith(("$SIR,", "$CLEAR")) for f in group)
            part = _dc.replace(job, frames=group, take=take_pending and changes_sir,
                               on_start=job.on_start if index == 0 else None, settle_rows=job.settle_rows and index == 0)
            take_pending = take_pending and not changes_sir
            # play-queue.js `settleRows`: the rows before the first `$PLAY` settle first, also when a dropped filler left none
            entry = _PlayEntry(group, job.why, job.queued_at, job.life, part.settle_rows and not group[0].startswith("$PLAY,"),
                               self._play_generation, yields=all(self._passable(g, job.life) for g in groups[index:]))
            parts.append((part, entry))
        entries = [e for _, e in parts]
        self._play_entries.extend(entries)
        held: asyncio.Lock | None = None
        try:
            held, jumped = await self._take_play_turn(job, groups)
            for e in entries:
                e.jumped = jumped
            delivered = None
            for part, entry in parts:
                if await self._deliver_group(part, entry, held) is False:   # bug 3 r2 M1: report an undelivered group
                    delivered = False
                self._play_entries.remove(entry)   # settled: `_plan_send` no longer plays it forward
                if entry.generation == -1:
                    break   # the rows of a `settle_rows` write dropped: no clip after them (play-queue.js `_dropRest`)
            return delivered
        finally:
            for e in entries:
                if e in self._play_entries:
                    self._play_entries.remove(e)
            if held is not None:
                held.release()

    def _jump_is_open(self) -> bool:
        """F463 review: a sound-only queue-slot cue is waiting for the gun (or the gap) and no write with gun rows waits
        for the play lock: an interrupt-slot write may go ahead (play-queue.js `_jumpIndex`)."""
        return self._play_gun_waiters > 0 and self._play_lock_blockers == 0

    def _note_play_waiters(self, delta: int, blockers: int = 0) -> None:
        self._play_gun_waiters += delta
        self._play_lock_blockers += blockers
        if self._jump_is_open():
            self._play_jump_open.set()
        else:
            self._play_jump_open.clear()

    async def _acquire_play_or_jump(self) -> tuple[asyncio.Lock, bool]:
        """An interrupt-slot write takes the play lock, or, as soon as a jump opens while it waits (`_jump_is_open`), the
        jump lock instead, so it never waits out a passable cue's sleep (play-queue.js `_replanWaiting`). Returns the lock
        it holds and whether it jumped. Jumping writes queue on their own lock, so two keep the PLAY gap between them."""
        if not self._play_lock.locked():   # uncontended: take it in this step, as a plain acquire does (no extra loop turn)
            await self._play_lock.acquire()
            return self._play_lock, False
        if self._jump_is_open():
            await self._play_jump_lock.acquire()
            return self._play_jump_lock, True
        acq = asyncio.ensure_future(self._play_lock.acquire())

        def give_back(f: asyncio.Future) -> None:   # a lock granted to an abandoned acquire goes back, whatever cancels us
            if not f.cancelled() and f.exception() is None:
                self._play_lock.release()

        try:
            while not self._jump_is_open():
                opener = asyncio.ensure_future(self._play_jump_open.wait())
                try:
                    await asyncio.wait({acq, opener}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    opener.cancel()
                if acq.done():
                    return self._play_lock, False
        except BaseException:
            acq.cancel()
            acq.add_done_callback(give_back)
            raise
        acq.cancel()
        acq.add_done_callback(give_back)   # granted in the same step the jump opened: give it back
        await self._play_jump_lock.acquire()
        return self._play_jump_lock, True

    @staticmethod
    def _passable(group: list[str], life: bool) -> bool:
        """play-queue.js `_passable`: a sound-only queue-slot cue that waits for the gun, which a jumping write may pass.
        Never a life burst or a group with gun rows. PURE."""
        return (any(is_queue_slot_play(f) for f in group) and PLAYX not in group and not life
                and all(f.startswith("$PLAY,") for f in group))

    async def _take_play_turn(self, job: "_WriteJob", groups: list[list[str]]) -> tuple[asyncio.Lock, bool]:
        """A play write's turn on the play lock, for all its groups (F690). F463 review (play-queue.js `_jumpIndex`): an
        interrupt-slot write (a stun's disarm and its clip) never waits behind a sound-only queue-slot cue that waits for
        the gun (`_passable`), so it does not queue for the play lock that cue holds. It may not pass a write that waits
        for the lock and carries gun rows or a life burst. The whole write jumps or none of it does, judged on its frames
        before a filler drop, as play-queue.js judges them. Jumping writes queue on their own lock, so two of them keep
        the PLAY gap between them. Returns the lock it holds and whether it jumped."""
        if not any(is_queue_slot_play(f) for f in job.frames):   # job.mustHear has no stage write path here
            return await self._acquire_play_or_jump()
        blocks = not all(self._passable(g, job.life) for g in groups)
        if blocks:
            self._note_play_waiters(0, blockers=1)
        try:
            await self._play_lock.acquire()
        finally:
            if blocks:
                self._note_play_waiters(0, blockers=-1)
        return self._play_lock, False

    async def _deliver_group(self, job: "_WriteJob", entry: "_PlayEntry", held: asyncio.Lock | None) -> bool | None:
        """One group with at most one `$PLAY`. `held`: the play turn its write holds (`_send_job`), for a group of a play
        write: the PLAY gap, the gun-audio wait and the stale drop, then the send. A group with no `$PLAY` left (its
        filler dropped, F689) still keeps the PLAY gap, as play-queue.js `_step` paces every job. None: a write with no
        `$PLAY`, sent at once."""
        frames, why, gap_ms, take, on_start, queued_at, model, life = (
            job.frames, job.why, job.gap_ms, job.take, job.on_start, job.queued_at, job.model, job.life)   # the old locals
        play_indexes = [i for i, frame in enumerate(frames) if frame.startswith("$PLAY,")]
        play_generation = entry.generation

        if held is not None:
            play_frame = frames[play_indexes[0]] if play_indexes else None
            if play_generation != self._play_generation:
                return
            now = self.now()
            # F463 review: a queue-slot cue that waits (the PLAY gap or the gun's clip) lets an interrupt-slot write go
            # ahead of it (`_acquire_play_or_jump`, play-queue.js `_jumpIndex`), and that write moves the gap and the gun's tail, so
            # both waits are checked again after each sleep (play-queue.js plans the job again).
            yields = entry.yields   # a write that may go ahead of this one is counted while it waits
            at: float | None = None
            while True:
                # play-queue.js `drain`: THE pacing rule (`_play_step`), on the live state. A `settle_rows` write sends its
                # rows first, so its own `$PLAY` meets the hold after them (`_play_step` rows=True).
                t = self.now()
                if at is None:
                    at = self._play_step(frames, t, self._last_play(), self._gun_audio, self._play_hold_until, rows=entry.settle)
                wait_s = at - t
                if wait_s <= 0:
                    break
                entry.state, entry.send_at = "wait", at   # F497 (play-queue.js `job.sendAt`): what `_plan_send` reads
                # Cancellable: a death or a teardown must not wait out a 3 s clip.
                cancel_event = self._play_cancel_event
                sleep_task = asyncio.ensure_future(self.sleep(max(0, wait_s)))
                cancel_task = asyncio.create_task(cancel_event.wait())
                wait_tasks = (sleep_task, cancel_task)
                if yields:
                    self._note_play_waiters(1)
                seen = self._play_sends
                try:
                    await asyncio.wait(wait_tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    if yields:
                        self._note_play_waiters(-1)
                    for task in wait_tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*wait_tasks, return_exceptions=True)
                if play_generation != self._play_generation:
                    return
                if self._play_jump_lock.locked() and held is not self._play_jump_lock:
                    async with self._play_jump_lock:   # a write that went ahead is still on the link: wait for it
                        pass
                    at = None
                    continue
                if self._play_sends != seen:
                    at = None   # a write went ahead of it: plan again (play-queue.js `_replanWaiting`)
                    continue
                hold = self._play_hold_until
                if not entry.settle and play_indexes and hold > at and hold > self.now():
                    at = hold   # play-queue.js `send` (F678): a hold that began after the plan moves it to the hold, and only that
                    continue
                break   # the waits it planned are served
            # F478 r1 (play-queue.js `PlayQueue.drain`, F419 review): a queue-slot cue that waited longer than
            # PLAY_QUEUE_STALE_MS since its call is dropped, never sent late. F493 r1: a spawn/revive burst (`life`) is
            # exempt, as engine.js's `job.life`: dropped, the gun never gets its `$SPAWN`.
            waited_ms = round((self.now() - queued_at) * 1000)
            if play_frame is not None and is_queue_slot_play(play_frame) and PLAYX not in frames and not life and waited_ms > PLAY_QUEUE_STALE_MS:
                self._log(f"audio: dropped, it waited {waited_ms} ms for the gun (stale past {PLAY_QUEUE_STALE_MS} ms)", "info", why)
                return
            if play_indexes:
                self._last_play_at = now
            entry.state = "air"
            frames = self._bind_rows(frames)   # engine.js `_write`: the play queue re-enters after its wait.
        # F121 rebuild (engine.js `_write`): a `$SIR` row or a `$CLEAR` leaves the gun's table something other
        # than a `sir_pool` take, so the next protection release must write one. Marked at call time. `take`:
        # this write IS a `sir_pool` take (`_arm_life`), which claims the table, as engine.js `_armLife` does.
        # Late-start quirk (a) (engine.js `_lifeBurstSent`): a take is claimed when the write is SENT, so a late T-0 burst
        # the play queue held back (it waits out the countdown cue's PLAY gap) still claims its table, and the first
        # revive re-arms nothing.
        if any(f.startswith("$SIR,") or f.startswith("$CLEAR") for f in frames):
            self._sir_gen += 1
            self._sir_live = take
        if job.should_send is not None and not job.should_send():
            return None   # engine.js `shouldSend`: the reason for the write went away while it waited
        for f in frames:
            self._log(f, "tx", why)
        if not self.connected:
            self._bmap_sent = None
            return False   # bug 3 r2 M1: nothing was delivered (`_write_ammo` reads this; every other caller ignores it)
        try:
            if entry.settle:
                # play-queue.js `settleRows` (F681): the rows go now, and the `$PLAY` behind them PLAY_SETTLE_S after (`hold`).
                # The play lock stays held, so no other `$PLAY` and no queued gun rows can come between them. A link drop on
                # the rows takes the drop path below, which resends the rows alone: no X17 (play-queue.js `_dropRest`).
                cut = play_indexes[0] if play_indexes else len(frames)
                frames, rest = frames[:cut], frames[cut:]
                entry.state = "rows"
                await self._note_bind_sent(frames, self._send(frames, gap_ms, on_start=on_start))
                frames, on_start = rest, None
                self._play_hold_until = max(self._play_hold_until, self.now() + PLAY_SETTLE_S)
                entry.state = "hold"
                if not frames:
                    return None   # a dropped filler left only the rows: the hold stands for the next group's `$PLAY`
                hold_seen = None
                while self._play_hold_until != hold_seen and self._play_hold_until > self.now():   # a hold that begins meanwhile moves it on (F678)
                    hold_seen = self._play_hold_until
                    await self.sleep(hold_seen - self.now())
                entry.state = "air"
                if play_generation != self._play_generation or not self.connected or (job.should_send is not None and not job.should_send()):
                    return None
            if model:
                self._audio_write(frames, why)   # F478: what the gun will play, as it is sent (engine.js `_audioWrite` / `notePlay`)
            result = self._send(frames, gap_ms, on_start=on_start)
            if any(f.startswith("$SPAWN,") for f in frames):
                self._gun_spawn_at = self.now() + GUN_SPAWN_AIR_S   # engine.js `_write`: the gun reads `$SPAWN` after its air time
            await self._note_bind_sent(frames, result)
            if play_indexes:
                self._last_play_sent_at = self.now()
                self._last_play_at = self._last_play_sent_at
                self._play_sends += 1
        except Exception as e:
            # 2026-09-04 walkthrough: the link dropped under the stage ("arm failed: Not connected" while the
            # page said LINKED). Mark it, reconnect once, retry once; only then surface the failure.
            self._log(f"link lost while writing ({e}) -- reconnecting", "warn")
            self.connected = False
            self._gun_lever = None; self._end_reload("dropped"); self._bmap_sent = None; self._equip_sent = None
            self._mag_query = None; self.switching = None; self._bind_due = None   # F542 review (engine.js `onBleDropped`): no query or swap survives the link
            rows_only = entry.state == "rows"   # a `settle_rows` write's rows dropped: they go again alone, with no `$PLAY`
            if rows_only:
                entry.generation = -1   # its `$PLAY` never goes (play-queue.js `_dropRest`), so `_plan_send` adds no clip for it
            try:
                await self._reconnect()
                if job.should_send is not None and not job.should_send():
                    await self._relink_trigger()
                    return False   # The drop cleared the write's reason, so only repair the trigger.
                frames = self._bind_rows(frames)
                result = self._send(frames, gap_ms, on_start=on_start)
                if any(f.startswith("$SPAWN,") for f in frames):
                    self._gun_spawn_at = self.now() + GUN_SPAWN_AIR_S   # engine.js `_write`: the gun reads `$SPAWN` after its air time
                await self._note_bind_sent(frames, result)
                if why != "reconcile: weapon systems live":
                    await self._relink_trigger()   # Repair after retry, so an old hold cannot replace the live binding.
                if play_indexes and not rows_only:
                    self._last_play_sent_at = self.now()
                    self._last_play_at = self._last_play_sent_at
                    self._play_sends += 1
            finally:
                if rows_only:   # play-queue.js `finish`: the hold after the rows stands whether they went or failed (F681)
                    self._play_hold_until = max(self._play_hold_until, self.now() + PLAY_SETTLE_S)
                    entry.state = "hold"

    def _play_groups(self, frames: list[str], why: str) -> list[list[str]]:
        """play-queue.js `enqueue` (F347): a play write splits into groups at each `$PLAY` after the first, the frames
        before it in the first group. A group whose sound is a filler (VAG, VAE, N74, U100) is DELAYED when it is not the
        first group, when a play write is already busy or queued, or inside the PLAY gap since the last sound, all judged
        at CALL time; a delayed filler `$PLAY` frame is dropped, and the rest of its group still goes as a group of its
        own, through the play queue (F689). An empty group goes nowhere."""
        idx = [i for i, f in enumerate(frames) if f.startswith("$PLAY,")]
        last = self._last_play()
        busy = self._play_lock.locked() or self._play_jump_lock.locked() or (last is not None and round((self.now() - last) * 1000) < round(PLAY_GAP_S * 1000))
        bounds = [0, *idx[1:], len(frames)]
        groups: list[list[str]] = []
        for g in range(len(bounds) - 1):
            group = frames[bounds[g]:bounds[g + 1]]
            sound = next(f for f in group if f.startswith("$PLAY,"))
            if (g > 0 or busy) and _cue_id(sound) in FILLER_IDS:
                group.remove(sound)
                self._log(f"audio: filler dropped inside the {round(PLAY_GAP_S * 1000)} ms PLAY gap", "info", why)
            if group:
                groups.append(group)
        return groups

    def _cancel_pending_play_writes(self) -> None:
        """Cancel play writes that still wait for the reserved gap when death arrives."""
        self._play_generation += 1
        self._play_cancel_event.set()
        self._play_cancel_event = asyncio.Event()
        self._last_play_at = self._last_play_sent_at

    async def _send(self, frames: list[str], gap_ms: int, on_start: Callable[[], None] | None = None) -> None:
        if (sent := _WRITE_SENDS.get()) is not None:
            sent[0] += 1   # milestone round 3: a group of this write started, so its rows may echo
        on_frame_sent = _WRITE_FRAME_SENT.get()
        if hasattr(self.mgr, "send_batch") and on_frame_sent is None:
            await self.mgr.send_batch(self.alias, frames, gap_ms=gap_ms, on_start=on_start)
        else:
            for i, f in enumerate(frames):
                if hasattr(self.mgr, "send_batch"):
                    await self.mgr.send_batch(self.alias, [f], gap_ms=gap_ms, on_start=on_start if i == 0 else None)
                else:                               # the fake manager: one send per frame
                    if i == 0 and on_start is not None:
                        on_start()
                    await self.mgr.send(self.alias, f, reply_window_ms=0)
                if on_frame_sent is not None:
                    on_frame_sent(f)

    async def _reconnect(self) -> None:
        if not self.address:
            raise RuntimeError("no gun address to reconnect to")
        try:
            await self.mgr.disconnect(self.alias)
        except Exception:
            pass
        await self.mgr.connect(self.address, self.alias, on_frame=self._on_frame)
        self.connected = True
        self._hold_accuracy_writes("relink")   # engine.js holds t4 while `reconciling`; the stage has no reconcile, so it holds ACC_HOLD_MS
        self._last_gun_frame_at = self.now()     # F208 (engine.js `onBleConnected`): the quiet clock restarts at the link
        self._last_seq = 0
        self._reacted_seq = 0
        self._log(f"reconnected {self.address}", "ok")

    async def _relink_trigger(self) -> None:
        """reconcile.js: restore the trigger on relink, including heads with no respawn profile."""
        if not (self.spawned and self.alive) or self._trigger_pending:
            return
        rp = self._respawn_profile()
        result = await self.write([rp["trigger_live"] if rp else "$BMAP,0,0,,,,,*"], "reconcile: weapon systems live")
        if rp and result is False and self.spawned and self.alive and not self._trigger_pending:
            self._trigger_pending = {"at": self.now(), "due": self.now(), "flip": False}

    async def _seq(self, steps: list, why: str, headset: bool = False) -> None:
        """[[frame, hold_s], …] with real holds, like engine.js `_event` / `_headset`."""
        gen = self._hs_gen
        for i, step in enumerate(steps):
            frame, hold = step[0], float(step[1] or 0)
            if headset and i > 0 and self._hs_gen != gen:
                return                       # a newer headset sequence took over
            await self.write([frame], why, gap_ms=0)
            if hold > 0:
                await self.sleep(hold)

    def _spawn_task(self, coro) -> None:
        """Schedule a reaction, from EITHER the asyncio loop thread or a BLE notification thread.

        ⚠ 2026-09-07, measured on hardware: this used to be a bare
        `asyncio.get_event_loop().create_task(coro)`. `_on_frame` — the instant path — runs INSIDE the
        BLE backend's notify callback, which is not the loop thread, and off-thread `get_event_loop()`
        does not return the running loop (3.12 raises). ble.py wraps the callback in try/except so a
        callback bug cannot drop the link, so the failure was SILENT: the instant reaction never ran and
        the frame was only handled later by the 0.2 s fallback poll. Cost: ~600 ms from the gun
        reporting a hit to the first frame we wrote, against ~150 ms for the gun to report it at all —
        i.e. our own bench tool was four times slower than the hardware it was measuring, and the
        'event-driven' rewrite that was supposed to fix it was never actually on the fast path.

        Now the loop is captured once (`bind_loop`) and a call from another thread is handed to it with
        `call_soon_threadsafe`. Same failure shape as everything else tonight: it reported success (a
        task object) while doing nothing.
        """
        loop = self._loop
        if loop is not None:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:                     # called from the BLE notify thread
                loop.call_soon_threadsafe(self._spawn_on_loop, coro)
                return
        self._spawn_on_loop(coro)

    def _spawn_on_loop(self, coro) -> None:
        t = (self._loop or asyncio.get_event_loop()).create_task(coro)
        t.add_done_callback(self._task_done)
        self._pending.append(t)
        self._pending = [x for x in self._pending if not x.done()]

    def _task_done(self, t: asyncio.Task) -> None:
        """Review 2026-09-07: `_spawn_task` fires reactions and forgets them -- nothing ever awaits
        `_pending`, so an exception inside one (a write, an animation step, `write()`'s second `_send()`
        after a failed reconnect, ...) used to vanish into Python's default 'Task exception was never
        retrieved' logging, never reaching `_log()` or the operator's page. That is the exact silent-
        failure shape the rest of tonight cost us. A cancellation (none of our own generation-counter
        cancels use `.cancel()` -- they just check-and-return -- but something outside could) is not a
        failure worth alarming the operator over."""
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            self._log(f"background task failed: {exc!r}", "warn")

    def bind_loop(self, loop=None) -> None:
        """Remember the loop reactions must run on. Called once from the server's lifespan (and by
        `connect()`), so `_spawn_task` can hand work over from the BLE notify thread."""
        try:
            self._loop = loop or asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None

    # ---- F209 spawn protection (engine.js `_protectMode` / `_armAfterSpawn` / `_armLife`) ---------------
    # F121 rebuild: the spawn and revive writes turn protection on (`$TMP` t8 = -100 right after `$SPAWN`), and
    # `spawn_protect_off` turns it off on the gun's first shot or SPAWN_PROTECT_MAX_S after the write, behind a
    # `sir_pool` take when the gun's table is not the live one. Death, end, panic and a head cancel it.
    SPAWN_PROTECT_MAX_S = 2.1   # engine.js SPAWN_PROTECT_MAX_MS
    # 2026-09-19 respawn profiles (engine.js `_armAfterSpawn` / `_triggerLive` / `_shieldReassert`). A bundle
    # with `respawn_profile` never ends protection on a shot. A TIMED spawn or revive holds the trigger until
    # `trigger_ms` and protects only when the game sets `protect_ms`. A STATION revive maps the trigger at once
    # and shows a shield on the headset until `station_protect_ms`. A bundle without the profile keeps the
    # legacy path above.
    SHIELD_REASSERT_S = 0.5     # engine.js SHIELD_REASSERT_MS
    SPAWN_KILL_WINDOW_S = SPAWN_KILL_WINDOW_MS / 1000   # engine.js SPAWN_KILL_WINDOW_MS (types.py)
    DOWN_WARN_MAX = 3           # engine.js DOWN_WARN_MAX
    # F493 (engine.js LIFE_BURST_HOLD_MAX_MS = PLAY_QUEUE_STALE_MS + 2000): the longest a queued spawn/revive burst
    # holds the weapon delay and the protection release (`_life_burst`).
    LIFE_BURST_HOLD_MAX_S = 8.0
    # engine.js PRE_ARM_TABLE_MS: the live table goes on the gun this long before go-live. The stage's T-3 is
    # the countdown cue, COUNTDOWN_LEAD_S before the spawn, so the two must stay the same number.
    PRE_ARM_TABLE_S = 3.0

    # ---- F208 pool staleness (engine.js `_awaitShot` / `_noFireTick` / `poolStale`) ---------------------
    # 'silent': no frame of any kind for GUN_QUIET_STALE_S (an idle gun sends a $VOLTS every ~60 s, one can go
    # missing). 'no_fire': NO_FIRE_PULLS trigger presses in a row, on a live loaded gun, with no pool report.
    GUN_QUIET_STALE_S = 185.0   # engine.js GUN_QUIET_STALE_MS
    TRIGGER_NO_FIRE_S = 1.5     # engine.js TRIGGER_NO_FIRE_MS
    NO_FIRE_PULLS = 3           # engine.js NO_FIRE_PULLS

    # ---- F264 v3 the cure (engine.js `_cureTick`/`_pollTick`/`_cureAnswer`/`_solicited`) -----------------
    # `no_fire` above has two proven causes and only one wants a revive: the gun died and the killing
    # `$HP`/`$LCD` never reached the node, or the node's own magazine account is ahead of the gun's after a
    # timed-out reload. A probe asks the gun which one it is, rather than guessing (see `_cure_tick`).
    # THE NODE NEVER ACTS ON NO EVIDENCE: an unanswered dead-gun probe gets NOTHING written, not a blind
    # revive -- Tony's call, 2026-09-18, after the first draft's blind fallback would have handed a free
    # life to a gun that was merely empty with a stale belief behind it.
    QUERY_REPLY_S = 1.5         # engine.js QUERY_REPLY_MS -- the same wire and the same measurement as TRIGGER_NO_FIRE_S
    OPERATOR_PROBE_WRITE_S = 5.0  # engine.js OPERATOR_PROBE_WRITE_MS -- bound the serialized write queue
    CURE_ASKS = 2               # engine.js CURE_ASKS -- probes before the node gives up and does nothing
    CURE_COOLDOWN_S = 30.0      # engine.js CURE_COOLDOWN_MS -- the floor between cures, ACROSS lives
    QUERY_POLL_S = 20.0         # engine.js QUERY_POLL_MS -- the divergence poll's own cadence, live match only
    SPAWN_PROBE_S = 2.5         # engine.js SPAWN_PROBE_MS -- the once-per-life spawn/revive read-back's delay
    POOL_REPAIR_TRIES = 2       # engine.js POOL_REPAIR_TRIES (F341) -- repairs before the `pool_wrong` verdict
    POOL_REPAIR_READ_S = 1.5    # engine.js POOL_REPAIR_READ_MS -- a repair write has this long before the read-back
    # F264 v3 (bench 2026-09-19, two taggers v4.32): a DEAD gun holds its `$QUERY` status-array print loop
    # for about 2 s before a late, UNTERMINATED body finally arrives (a live gun's own body lands ~30 ms
    # behind its `$LCD`). Gated on the probe clock alone, not on an active cure -- the body outlives
    # QUERY_REPLY_S, so the cure's own window may already have closed by the time it shows up.
    QUERY_BODY_S = 2.6          # engine.js QUERY_BODY_MS
    HEAD_WRITE_CAP_S = 20.0     # engine.js HEAD_WRITE_CAP_MS -- a `$QUERY` whose write never starts is dropped after this

    # ---- overheat (ammo.js `HEAT_LOCKOUT` / `HEAT_STALE_MS` / `heatBlocksFire`), review 2026-09-17 ---
    # Review found `_await_shot`/`_no_fire_tick` never excluded a real OVERHEAT lockout, unlike engine.js:
    # the exclusion needs the same heat tracking engine.js keeps, which the stage did not have at all.
    HEAT_LOCKOUT = 99           # engine.js HEAT_LOCKOUT (pl4: heat >= 99; the Energy Rifle stops AT 99)
    HEAT_STALE_S = 25.0         # engine.js HEAT_STALE_MS -- see its comment for the lockout/decay/field-window reasoning

    def _heat_blocks_fire(self) -> bool:
        """ammo.js `heatBlocksFire` (THE MECHANIC: can this gun shoot?): true once the active slot's last
        heat token has reached HEAT_LOCKOUT -- UNLESS that reading is stale (no new $ALCD for HEAT_STALE_S),
        since a locked-out weapon sends none while it cools and a stuck reading must not gate the trigger
        forever. ammo.js also has `overheatOnHud`, the 6 s DISPLAY window; the stage draws no HUD."""
        if self._vent_locked():
            return True   # ammo.js `heatBlocksFire` (polish r1): a part-vented Energy Rifle (65) is still locked
        h = self._heat_now()   # ammo.js `heatBlocksFire` (bench 2026-11-14, SR7/SR8): ONE heat value for both slots
        if h is None or h[1] < self.HEAT_LOCKOUT:
            return False
        return (self.now() - h[2]) < self.HEAT_STALE_S if self._heat_cools(h[0]) else True   # an Energy Rifle lock holds

    VENT_LOCK_AT = 100          # ammo.js VENT_LOCK_AT (polish r4, brx2's emulator): the Energy Rifle's lock starts above 99
    HEAT_COOL_PER_S = 33.0      # engine.js HEAT_COOL_PER_MS (bench 2026-11-14, brx2's emulator): cooling while not locked

    def _heat_now(self) -> tuple[int, int, float] | None:
        """ammo.js `heatNow`: the gun's one heat value, the newest reading on any slot: (slot, heat, at)."""
        best = None
        for k, at in self._heat_at.items():
            if self.heat_by_slot.get(k) is not None and (best is None or at > self._heat_at[best]):
                best = k
        return None if best is None else (best, self.heat_by_slot[best], self._heat_at[best])

    def _heat_cools(self, slot: int) -> bool:
        """ammo.js `heatCools`: a charge weapon's lock cools by itself; the Energy Rifle's holds until the lever vents it."""
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[slot] if slot < len(ws) else None) or {}
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}
        rpc = row.get("rounds_per_charge")
        return rpc is not None and float(rpc) > 1

    def _heat_vents(self, slot: int) -> bool:
        """ammo.js `heatVents` (polish r1): an energy weapon that does not cool (the Energy Rifle): only the lever vents it."""
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[slot] if 0 <= slot < len(ws) else None) or {}
        if not w.get("weapon_id"):
            return False
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}
        return is_energy_class(row.get("weapon_class"), w.get("weapon_id")) and not self._heat_cools(slot)

    def _lever_vents(self) -> bool:
        """ammo.js `leverVents` (bench 2026-11-14, SR8): on the Energy Rifle a lever with any heat vents it; no reload."""
        if self._vent_locked():
            return True   # polish r1, r4 (brx2's replay m6): the latched lock vents on the lever whatever slot is in hand
        slot = self.active_slot
        if not self._active_weapon_is_energy() or self._heat_cools(slot):
            return False
        h = self._heat_now()
        if h is None:
            return False
        v = h[1] if h[1] >= self.HEAT_LOCKOUT else h[1] - (self.now() - h[2]) * self.HEAT_COOL_PER_S
        return v > 0

    # ---- the stand-down table (engine.js `STAND_DOWN` / `_standDown`), maint review 2026-09-17 ----------
    # "The writer stands down" was re-typed at every call site on both sides and no two agreed. Each site
    # still names its OWN subset -- the sets differ on purpose -- but the predicates live here once.
    # ORDERED, and the order is the precedence `_stand_down` reports, so `_operator_resync` turns the first
    # blocking name into the same refusal, in the same order, as engine.js `_operatorAct`.
    # The stage carries the subset it HAS: no `phase` (its phase is `spawned`), no pushed `bundle`, no
    # rejoin reconcile, no restart evidence protocol and no try-out lock.
    # Its link is `connected`, which is engine.js's `bleUp`, so the shared name `ble` means the same thing.
    #
    # ⚠ F264: THIS TABLE GATES ACTING, NOT READING. engine.js's own copy adds `reconciling` and `resync`
    # because the node must not INFER inside those windows (spec/node.md §3.10); the stage has neither
    # concept, so it has nothing to add here for them. A `PROBE_LIFE`/`QUERY` probe is the OPPOSITE of an
    # inference, so `_ask_gun` sites (`_cure_tick`, `_poll_tick`, `_spawn_probe_tick`, `_operator_resync`)
    # deliberately run wherever the stage would otherwise be reading rather than acting, and only the
    # WRITES that follow a probe's answer stand down. Do not "fix" a probe site to also skip a stand-down
    # name it does not act on: reading is how the rule stops costing a life.
    _STAND_DOWN: tuple[tuple[str, Callable[[GunStage], bool]], ...] = (
        ("spawned", lambda s: not s.spawned),
        ("ble", lambda s: not s.connected),
        ("alive", lambda s: not s.alive),
        ("switching", lambda s: bool(s.switching) or (s._bind_due or {}).get("wait_from", math.inf) < s.now()),   # engine.js (bench 2026-11-29): a waiting bind holds the trigger
        ("reloading", lambda s: bool(s.reloading)),
        ("stunned", lambda s: bool(s.stunned)),
        ("heat", lambda s: s._heat_blocks_fire()),
        # S42: a spawn, revive, operator resync, stun or cure write owns the gun (`_hold_accuracy_writes`).
        ("accHold", lambda s: s._now_ms() < s._acc_hold_until),
        # 2026-09-19: a timed respawn holds the trigger for the weapon delay. A pull then fires nothing by
        # design, so it must not count towards F208's "the gun does not fire".
        ("weaponHold", lambda s: s._trigger_pending is not None),
        # F259: a round the trigger asked for that the gun has not reported yet. A write now would land after it
        # had left, and its count would hand the round back. Only the accuracy writer reads this one.
        ("shotInFlight", lambda s: s._acct_outstanding(s.active_slot)),
    )
    #: The names `_stand_down` answers to. test_stage_mirror.py reads every `_stand_down((...))` call site
    #: out of stage.py and asserts each name is in here, so a typo cannot silently drop a guard.
    STAND_DOWN_NAMES = tuple(n for n, _ in _STAND_DOWN)

    def _stand_down(self, names) -> str | None:
        """engine.js `_standDown`: the first name in table order that blocks, else None. Truthy means
        "stand down". `names` is THIS call site's subset. An unknown name is ignored here and caught by
        test_stage_mirror.py instead, so a typo can never raise at the bench mid-run. PURE."""
        for name, test in self._STAND_DOWN:
            if name in names and test(self):
                return name
        return None

    # ---------- F259: the node's own magazine account (ammo.js `acctLive` and friends) ----------
    # The gun's `$ALCD` is the truth about the magazine, but it is always a little late: the round has left
    # by the time the frame lands. Every `$AMMO` the node writes carries a count, so a restore that uses the
    # last `$ALCD` verbatim hands the gun back a round the player already spent. On the phone that made the
    # magazine never empty (F259, bench 2026-09-18); here it is the STUN restore that carries the count.
    # So the stage keeps the same account per slot: `{mag, fired, at, echo_until, echo_expect}`. `mag` is the
    # magazine it accepts as true, `fired` is the rounds the trigger has asked for that no `$ALCD` has
    # confirmed, and any restore should carry `mag - fired`.
    #
    # ⚠ THE ECHO WINDOW (bench 2026-09-18). When the node writes `$WEAP` + `$AMMO`, the gun answers with TWO
    # frames: `$ALCD <clip>` (the `$WEAP` reset) and `$ALCD <n>` (the restore landing). The second is a
    # decrement of `clip - n` -- 26 rounds on the gun Tony was holding -- and reading the raw frame delta
    # books it as fire. On the phone that fed the recoil burst counter and made the writer flap for nine
    # seconds after he stopped shooting. So from the instant the node writes a magazine until the gun
    # confirms it (or ACC_ECHO_S passes), the NODE owns that slot and every `$ALCD` is bookkeeping. Outside
    # that window the gun always wins.
    #
    # Polish review 2026-09-18: it was 0.4 s, and the window closed on the CLOCK. On a link slower than that
    # the `$WEAP` reset frame arrives after the window has lapsed, lands on the ordinary path as a magazine
    # RISE, and the restore behind it books the whole synthetic drop as fire -- the 2026-09-18 oscillation,
    # back again. The window now closes on the VALUE (`_acct_ammo` shuts it the moment the gun reports the
    # number the node wrote) and this is only the horizon past which the node stops waiting. It also COUNTS
    # unanswered writes: a verify retry can put a second `$WEAP`/`$AMMO` pair in the air behind the first.
    #
    # ⚠ A DIAL, and the only number here with no measurement behind it. 0.7 s covers a link seven times
    # slower than anything the bench has seen (30-90 ms). Shorter beats tidier: a gun can stop talking
    # ENTIRELY (one went silent for 100 s mid-match with its ammo frozen at 32), so when the node is blind it
    # should admit it sooner. Every millisecond of horizon shows an account instead of the gun.
    ACC_ECHO_S = 0.7        # engine.js ACC_ECHO_MS

    def _fire_interval_s(self, slot: int) -> float | None:
        """engine.js `_fireIntervalMs`: a slot's time between rounds, `$WEAP` token 14 (split index 15) off
        the head the gun was given. None for a stub frame with no tokens, or no frame for that slot. PURE."""
        for f in self.bundle.get("head") or []:
            if str(f).startswith(f"$WEAP,{slot},"):
                t = str(f).split(",")
                ms = _tok_int(t, 15)
                return ms / 1000.0 if ms and ms > 0 else None
        return None

    def set_melee_not_ready(self, v: str | None) -> str | None:
        """engine.js `setMeleeNotReady` (F665): the not-ready sound id, upper-cased, or None (off) for an empty or odd value."""
        i = str(v or "").strip().upper()
        self.melee_not_ready = i if re.fullmatch(r"[A-Z][A-Z0-9]{1,4}", i) else None
        self._log(f"melee not-ready sound: {self.melee_not_ready or 'off'} (F665)", "info")
        return self.melee_not_ready

    def _melee_buttons(self) -> list[int]:
        """engine.js `_meleeButtons`: the buttons the head binds to melee (`$BMAP,<button>,4,...`). PURE."""
        return [int(f.split(",")[1]) for f in self.bundle.get("head") or []
                if isinstance(f, str) and re.match(r"^\$BMAP,\d+,4,", f)]

    def melee_cooldown(self, now: float | None = None) -> dict | None:
        """engine.js `meleeCooldown`: None off a live life, or with no melee line or button. Else `left_s` is how long the
        gun still refuses the next swing. The cooldown runs on through DOWN. PURE."""
        if not self.spawned:
            return None
        ms = self._fire_interval_s(4)
        if ms is None or not self._melee_buttons():
            return None
        s = self._last_swing
        if not s:
            return {"at": None, "ms": ms, "left_s": 0.0}
        now = self.now() if now is None else now
        sms = s["ms"] if s["ms"] is not None else ms
        return {"at": s["at"], "ms": sms, "left_s": max(0.0, s["at"] + sms - now)}

    def _melee_swing(self, slot: int, lcd: bool) -> None:
        """ammo.js `_meleeSwing`: a slot-4 `$ALCD` within MELEE_PRESS_S of a melee-bound press is a swing, timed from this frame."""
        if slot != 4 or lcd or not (self.spawned and self.alive):
            return
        now = self.now()
        if self._melee_press_at is None or now - self._melee_press_at > MELEE_PRESS_S:
            return
        self._last_swing = {"at": now, "ms": self._fire_interval_s(4)}

    def _audio_busy_now(self, now_ms: int) -> bool:
        """engine.js `_audioBusyNow` (F665): a sound playing, waiting on the gun or held on the phone, or the play gap not yet
        run out. The not-ready sound plays at the press or not at all, so it never waits behind any of these."""
        last = self._last_play()
        return (self._melee_cue_pending or self._ann.audio_busy(now_ms) or len(self._ann.queue) > 0 or self._play_lock.locked()
                or self._gun_audio.outstanding(now_ms) > 0
                or (last is not None and round((self.now() - last) * 1000) < round(PLAY_GAP_S * 1000)))

    def _melee_not_ready_cue(self) -> None:
        """engine.js `_meleeNotReadyCue` (F665): a melee press inside the cooldown plays the not-ready sound once, now, while
        live and alive. A busy speaker drops it: a late sound is worse than none."""
        sid = self.melee_not_ready
        if not sid or not (self.spawned and self.alive):
            return
        cd = self.melee_cooldown()
        if not cd or not cd["left_s"] > 0:
            return
        left = round(cd["left_s"] * 1000)
        if self._audio_busy_now(self._now_ms()):
            self._log(f"melee not ready ({left} ms left): the speaker is busy, no sound", "info")
            return
        # Review: the engine claims the speaker as it writes; the stage's write runs later, so hold a claim until it runs,
        # or a second refused press before then would queue a sound that plays late. (Not `_last_play_sent_at`: the write's
        # own play gap would then delay this sound.)
        self._melee_cue_pending = True

        async def cue() -> None:
            try:
                await self.write([f"$PLAY,,4,6,{sid},,,,*"], f"F665: melee not ready ({left} ms left)", gap_ms=0)
            finally:
                self._melee_cue_pending = False
        self._spawn_task(cue())

    def _acct_live(self, slot: int, now: float | None = None) -> int | None:
        """ammo.js `acctLive`: the magazine a write should restore for `slot`, or None before the gun's
        first `$ALCD` of the life. A press the gun never answered expires after TRIGGER_NO_FIRE_S, the same
        window `_no_fire_tick` calls a pull unanswered. PURE."""
        a = self._shot_acct.get(slot)
        if a is None:
            return None
        now = self.now() if now is None else now
        fired = a["fired"] if a["at"] and now - a["at"] < self.TRIGGER_NO_FIRE_S else 0
        return max(0, int(a["mag"] - fired))

    def _acct_outstanding(self, slot: int, now: float | None = None) -> bool:
        """ammo.js `acctOutstanding`: has the trigger asked for a round the gun has not reported yet?
        Bounded by the same TRIGGER_NO_FIRE_S expiry `_acct_live` uses. PURE."""
        a = self._shot_acct.get(slot)
        if a is None or not a["fired"] or not a["at"]:
            return False
        now = self.now() if now is None else now
        return now - a["at"] < self.TRIGGER_NO_FIRE_S

    def _acct_echoing(self, slot: int, now: float | None = None) -> bool:
        """ammo.js `acctEchoing`: is the node still waiting for the gun to echo a magazine IT wrote?
        See the echo-window note above. PURE."""
        a = self._shot_acct.get(slot)
        if a is None or not a.get("echo_pending"):
            return False
        now = self.now() if now is None else now
        return now < a["echo_until"]

    def _acct_wrote(self, slot: int, mag: int, res: int | None = None, weap: bool = False, reset: int | None = None) -> None:
        """ammo.js `acctWrote`: the node has just written `$AMMO,<slot>,<mag>` and knows what the gun will
        hold. Take the account there and open the echo window, so the gun's answers cannot read as fire.
        `weap`: the write carried a `$WEAP` for the slot, so a reset echo above the count is coming (bug 3 r1 H1)."""
        a = self._shot_acct.get(slot)
        if a is None:
            a = self._shot_acct[slot] = {"mag": mag, "fired": 0, "at": 0.0, "res": None, "echo_until": 0.0, "echo_expect": None, "echo_pending": 0}
        now = self.now()
        a["mag"] = mag
        a["fired"] = 0
        a["at"] = 0.0
        a["heard"] = False          # ammo.js `heard`: a frame for this slot since this write
        a["prev_disarm"] = (self._disarm_note.pop(slot, None) is not None   # ammo.js `prevDisarm` (bench 2026-11-08, SR11)
                            or bool(a.get("prev_disarm") and a.get("echo_pending", 0) > 0 and now < a.get("echo_until", 0.0)))
        if res is not None:
            a["res"] = res          # the `$WEAP` resets the RESERVE too, so the screen needs the node's number for that as well
        # ⚠ Writes are COUNTED, not just timed (polish review 2026-09-18). The verify can retry while the
        # first write's frames are still in the air, and then two `$WEAP` resets are coming back for one
        # window. Closing on the first restore left the second reset to land as a magazine rise.
        if not now < a["echo_until"]:
            a["echo_pending"] = 0   # the last window lapsed unanswered: do not carry its count
            a["echo_weap"] = False
            a["echo_stale"] = None
        elif a.get("echo_pending", 0) > 0 and a.get("echo_expect") is not None:   # r2 H2: one entry per write, equal counts too
            # cross-lane #6 + r1 M1 (ammo.js `acctWrote`): an older write still unanswered, kept oldest first with whether
            # it carried a `$WEAP` (its reset echo, above its count, comes back before its own count)
            a["echo_stale"] = (a.get("echo_stale") or []) + [{"mag": a["echo_expect"], "weap": bool(a.get("echo_last_weap")),
                                                              "reset_at": a.get("echo_last_reset"), "reset": False}]
        a["echo_last_weap"] = bool(weap)
        a["echo_last_reset"] = reset if weap else None   # r2 H1: the magazine the `$WEAP` reset echoes (its clip), when known
        a["echo_pending"] = a.get("echo_pending", 0) + 1
        a["echo_gen"] = a.get("echo_gen", 0) + 1   # bug 3 r2 M2: the write that owns the window now
        if weap:
            a["echo_weap"] = True
        a["echo_until"] = now + self.ACC_ECHO_S
        a["echo_expect"] = mag

    def _acct_unwrite(self, slot: int, mag: int, res: int, to: int, gen: int | None, until0: float | None = None,
                      moved: bool = False) -> bool:
        """ammo.js `acctUnwrite` (Codex pass 2026-11-07): the `$AMMO` booked at `to` never left. Back to `mag`, keeping any
        press since, and that write's echo off the books. False when a newer write owns the slot."""
        a = self._shot_acct.get(slot)
        if a is None:
            return True
        if a.get("echo_gen") != gen:
            return False
        if not moved:
            a["mag"] = mag   # r3: `moved`, the gun's own rounds since set the account; keep them
        a["res"] = res
        if until0 is not None and a.get("echo_until", 0.0) > until0:
            a["echo_until"] = until0   # r3: the window as it stood before this write
        if a.get("echo_pending", 0) > 0 and a.get("echo_expect") == to:
            a["echo_pending"] -= 1
            stale = a.get("echo_stale") or []
            if stale:
                o = stale.pop(); a["echo_stale"] = stale
                a["echo_expect"] = o["mag"]; a["echo_last_weap"] = o["weap"]; a["echo_last_reset"] = o["reset_at"]
            else:
                a["echo_expect"] = None
        return True

    def _acct_wrote_rows(self, frames, skip=None, weap: bool = False):
        """ammo.js `acctWroteRows` (bug 3a, brx1's captures 2026-10-02: the gun echoes each `$AMMO` row with that row's
        slot token): `_acct_wrote` and the last counts for every `$AMMO` row of a write, and with `weap` every `$WEAP`
        row at its clip and reserve (tokens 17 and 18, the head only), so the echo of each row is bookkeeping."""
        weap_rows = [str(f).split(",") for f in frames or [] if str(f).startswith("$WEAP,")]
        weap_slots = {_tok_int(t, 1) for t in weap_rows}
        reset_of = {_tok_int(t, 1): _tok_int(t, 17) for t in weap_rows if len(t) > 17}   # r2 H1: each `$WEAP` reset's magazine
        for f in frames or []:
            t = str(f).split(",")
            if t[0] == "$AMMO" and len(t) > 3:
                row = (t[2], t[3])
            elif weap and t[0] == "$WEAP" and len(t) > 18:
                row = (t[17], t[18])
            else:
                continue
            slot = _tok_int(t, 1)
            if slot is None or (skip and skip(slot)):
                continue
            mag, res = _tok_int(list(row), 0) or 0, _tok_int(list(row), 1) or 0
            # r2 H1 (ammo.js): only an `$AMMO` row has a separate reset echo before it; a `$WEAP` row booked alone IS the reset
            self._acct_wrote(slot, mag, res, weap=slot in weap_slots, reset=reset_of.get(slot) if t[0] == "$AMMO" else None)
            self._prev_ammo[slot] = mag; self._prev_reserve[slot] = res   # should the echo never come back
        return frames

    def _restamp_echoes(self, frames, gens: dict | None = None) -> None:
        """ammo.js `restampEchoes` (bug 3 r1 M1): the write has LANDED, so each slot it named that still waits for its
        echo gets a fresh window from now. r2 M2: only while that write still owns the window (`gens`)."""
        now = self.now()
        for f in frames or []:
            t = str(f).split(",")
            if t[0] in ("$AMMO", "$WEAP"):
                slot = _tok_int(t, 1)
                if slot is None:
                    continue
                a = self._shot_acct.get(slot)
                if gens is not None and (a is None or gens.get(slot) != a.get("echo_gen")):
                    continue
                if a is not None and a.get("echo_pending"):
                    a["echo_until"] = now + self.ACC_ECHO_S

    ECHO_HOLD_MAX_S = 8.0   # ammo.js ECHO_HOLD_MAX_MS: a write that never settles holds its windows no longer than this

    def _hold_echoes(self, frames, gens: dict | None = None) -> None:
        """ammo.js `holdEchoes` (F570): a write still on the link keeps its rows' windows open until `_restamp_echoes`, at
        most ECHO_HOLD_MAX_S. Only a window still waiting for its echo, and still owned by this write."""
        now = self.now()
        for f in frames or []:
            if not isinstance(f, str) or not (f.startswith("$AMMO,") or f.startswith("$WEAP,")):
                continue
            try:
                slot = int(f.split(",")[1])
            except (IndexError, ValueError):
                continue
            a = self._shot_acct.get(slot)
            if gens is not None and (a is None or gens.get(slot) != a.get("echo_gen")):
                continue
            if a is not None and a.get("echo_pending", 0) > 0:
                a["echo_until"] = max(a["echo_until"], now + self.ECHO_HOLD_MAX_S)

    def _echo_gens(self, frames) -> dict:
        """ammo.js `echoGens` (bug 3 r2 M2): {slot: echo_gen} for each slot a write names, taken when it is called."""
        out = {}
        for f in frames or []:
            t = str(f).split(",")
            if t[0] in ("$AMMO", "$WEAP"):
                slot = _tok_int(t, 1)
                if slot is None:
                    continue
                a = self._shot_acct.get(slot)
                out[slot] = a.get("echo_gen") if a is not None else None
        return out

    async def _write_life(self, frames: list[str], why: str, flash: tuple | None = None, **kw) -> bool:
        """F493 (engine.js `_writeLife` / `_lifeBurstSent`): a spawn/revive burst. It can wait in the play queue behind a
        clip on the gun (F419), and the weapon delay and the protection release were stamped when it was queued, so
        `poll` holds both while it waits and they move on by the wait once its frames START to go out (`on_start`, as
        engine.js's play job `onSent`; the BLE write time after that is not a wait). False: a death while it waited
        cancelled it (`_death` marks it)."""
        # `sent`: the hold is over; `reached`: the frames really started (r1 L1: that can come after the cap let go).
        # r1 H1/H2 (engine.js): a life burst is never stale-dropped (`write`'s `life`), and one that never reached the gun
        # in a live life is a lost write for F416. The stage has no F416 check (KNOWN_UNMIRRORED in test_stage_mirror.py).
        b = self._life_burst = {"at": self.now(), "sent": False, "reached": False, "cancelled": False,
                                "flash": flash}   # F493 (engine.js `b.flash`): the respawn paint goes +1.0 s from the send
        await self._write_ammo(frames, why, on_start=lambda: self._life_burst_sent(b, "sent"), life=True, **kw)
        if b["cancelled"]:
            return False
        if not b["reached"]:
            self._life_burst_sent(b, "never sent")   # link down or a teardown: the timers are released, as engine.js on settle
        return True

    def _life_burst_sent(self, b: dict, how: str, capped: bool = False) -> None:
        """engine.js `_lifeBurstSent`: move each timer stamped by the burst's queue time on by the time it waited."""
        # F493 trace port (engine.js 0e28ddbd): the respawn paint a burst carries goes +1.0 s from its send, as on a normal
        # spawn; a burst that settles unsent lets it go from then. Only for the light generation it was queued in: a
        # teardown bumps `_light_gen` before a cancelled burst settles. The life is checked again when it paints.
        if b.get("flash") and (how == "sent" or not capped):
            seq, why_flash, life, lg = b["flash"]
            b["flash"] = None
            if lg == self._light_gen:
                self._headset_delayed(seq, why_flash, life=life)
        if how == "sent":
            if b["reached"]:
                return
            b["reached"] = True
            # engine.js `_burstReached` (F493 r2): the life this burst starts (`_after_spawn` bumps `_life` once it is out)
            self._burst_reached = {"life": self._life_queued, "at": self.now()}
            if self._life_burst is b:
                self._life_burst = None
            if b["sent"]:   # r1 L1: the cap let go first
                self._life_burst_late(b)
                return
        if b["sent"]:
            return
        b["sent"] = True
        if self._life_burst is b and not capped:   # r2: the cap keeps the record, so the spawn read-back still waits
            self._life_burst = None
        if not self.alive:
            return
        waited = self.now() - b["at"]
        if waited <= 0:
            return
        tp, ap = self._trigger_pending, self._arm_pending
        if how != "sent":   # r1 L1: what the timers were, so a burst that still goes out later can run them again
            b["trig_s"] = tp["due"] - tp["at"] if tp is not None and tp["at"] <= b["at"] else None
            b["arm"] = dict(ap) if ap is not None and ap["at"] <= b["at"] else None
        if tp is not None and tp["at"] <= b["at"]:
            tp["at"] += waited; tp["due"] += waited
        if ap is not None and ap["at"] <= b["at"]:
            ap["at"] += waited
        if tp is not None or ap is not None:
            self._log(f"F493: the life burst {how} after {round(waited * 1000)} ms in the play queue: weapon delay and protection run from now", "info")

    def _life_burst_late(self, b: dict) -> None:
        """engine.js `_lifeBurstLate` (F493 r1 L1): the burst started after the hold cap let go, so its `$BMAP,0,98` (or
        its protection) may follow the timers. Run them again from now."""
        if not self.alive:
            return
        now = self.now()
        if b.get("trig_s") is not None:
            self._trigger_pending = {"at": now, "due": now + b["trig_s"]}
        arm: ArmPending | None = b.get("arm")
        if arm is not None:
            self._arm_pending = {"at": now, "until": arm["until"], "shot_ends": arm["shot_ends"], "off": arm["off"],
                                 "shield": arm["shield"]}
        if b.get("trig_s") is not None or b.get("arm") is not None:
            self._log("F493: the life burst reached the gun after the hold cap: weapon delay and protection run again from now", "warn")

    def _life_burst_queued(self) -> bool:
        """engine.js `_lifeBurstQueued` (F493 r2): this life's spawn/revive burst has not gone out yet, so the gun still
        holds the last life. The stage's burst write is awaited, so the record itself is the bound."""
        b = self._life_burst
        return b is not None and not b["reached"]

    def _life_burst_send_in(self, now: float) -> float:
        """engine.js `_lifeBurstSendIn`: seconds until this life's queued burst is planned to go out, else 0. Planned
        again on every read (`_plan_send`), as the phone asks `sendAt` on every read (F498, F681 review)."""
        if not self._life_burst_waiting(now):
            return 0.0
        entry = next((e for e in self._play_entries if e.life and e.state in ("queued", "wait")
                      and e.generation == self._play_generation), None)   # play-queue.js `lifeJob`
        at = None if entry is None else self._plan_send(entry, now)
        return 0.0 if at is None else max(0.0, at - now)

    def _last_play(self) -> float | None:
        """play-queue.js `lastAt`: when the last `$PLAY` went (its send, else the time a write reserved its turn)."""
        return self._last_play_sent_at if self._last_play_sent_at is not None else self._last_play_at

    @staticmethod
    def _play_step(frames: list[str], t: float, last: float | None, model: GunAudio, hold: float,
                   rows: bool = False) -> float:
        """play-queue.js `_step`, THE pacing rule: when a `$PLAY` group planned from time `t` may go. The PLAY gap after
        the last `$PLAY` (whole ms, as engine.js compares them); F419: a queue-slot cue that carries no `$PLAYX` of its
        own waits until the gun audio model is silent (the gun's queue slot dropped and reordered cues 300 ms apart on
        the bench; the interrupt slot does not wait; F478: hit sounds and the scream count); and no `$PLAY` before
        `hold` (F678/F681). `rows`: the group is a `settle_rows` write about to send its rows, which carry no sound, so
        the hold does not stop them; nor does it stop a group with no `$PLAY` (its filler dropped, F689). The live wait (`_deliver_group`) and the planner (`_plan_send`) both call it. PURE."""
        at = t
        if last is not None and round((t - last) * 1000) < round(PLAY_GAP_S * 1000):
            at = last + PLAY_GAP_S
        if any(is_queue_slot_play(f) for f in frames) and PLAYX not in frames:
            t_ms = round(t * 1000)
            at = max(at, t + (model.free_at(t_ms) - t_ms) / 1000)   # whole ms, as the model keeps them
        if not rows and any(f.startswith("$PLAY,") for f in frames):
            at = max(at, hold)
        return at

    def _plan_send(self, target: "_PlayEntry", now: float) -> float | None:
        """play-queue.js `sendAt` (F498, F681 review): when `target`, a `$PLAY` group still on its way, is planned to go,
        or None. It plays the groups ahead of it forward in lock order, on a copy of the gun audio model, with the live
        wait's own rule (`_play_step`): the jump lock's holder, then the play lock's, then the waiters as they queued.
        Each group's stops and clips join the model as it is sent. A `settle_rows` group's rows hold the `$PLAY` behind
        them PLAY_SETTLE_S, from when they settle, which is not before now while they are on the link. A group of an
        older generation (a death cancelled it) sends no sound, but a hold it began still holds. A queued cue ahead that
        goes stale is dropped and adds nothing; the group that holds the lock and sleeps is played as sent, stale or
        not, as `sendAt` plays its `waiting` job (the case file's `plan_differs` case pins that gap). PURE."""
        if target.state == "wait":
            return target.send_at
        if target.state != "queued" or target not in self._play_entries:
            return None
        model = self._gun_audio.copy(round(now * 1000))
        last, hold, t = self._last_play(), self._play_hold_until, now

        def sent(e: "_PlayEntry", at: float) -> None:
            nonlocal last
            if not any(f.startswith("$PLAY,") for f in e.frames):
                return   # a group whose filler was dropped (F689) sends no sound and moves no gap
            last = at
            at_ms = round(at * 1000)
            model.stop(sum(1 for f in e.frames if f == PLAYX), at_ms)
            for f in e.frames:
                if f.startswith("$PLAY,"):
                    model.add_play(f, e.why, at_ms, self._audio_clip_ms)

        rank = {"air": 0, "rows": 0, "hold": 0, "wait": 1, "queued": 2}
        # on the link first, then every group of a write that jumped (it goes ahead of a waiting cue), then the rest in order
        for e in sorted(self._play_entries, key=lambda e: (0 if rank[e.state] == 0 else 2 - e.jumped, rank[e.state])):
            live = e.generation == self._play_generation
            if e.state == "air":
                if any(f.startswith("$PLAY,") for f in e.frames):
                    last = now
                continue
            if e.state == "rows":   # its rows settle no earlier than now
                hold = max(hold, now + PLAY_SETTLE_S)
            elif e.state in ("wait", "queued"):
                if not live:
                    continue   # it wakes, or takes the lock, into a generation that is over, and sends nothing
                if e.state == "wait":
                    t = e.send_at
                elif e.settle:
                    t = self._play_step(e.frames, t, last, model, hold, rows=True)
                if e.settle:   # its rows go at `t`; its `$PLAY` waits for the hold after them
                    hold = max(hold, t + PLAY_SETTLE_S)
            if e is target:
                return self._play_step(e.frames, t, last, model, hold)
            if not live:
                continue
            # a "wait" entry goes at its `send_at`, played as sent; a `settle_rows` one's `send_at` is its rows', not its `$PLAY`
            at = e.send_at if e.state == "wait" and not e.settle else self._play_step(e.frames, t, last, model, hold)
            t = at
            if (e.state == "queued" and any(is_queue_slot_play(f) for f in e.frames) and PLAYX not in e.frames
                    and not e.life and round((at - e.queued_at) * 1000) > PLAY_QUEUE_STALE_MS):
                continue   # dropped stale (play-queue.js `_stale`)
            sent(e, at)
        return None

    def _weapon_arming_ms(self, now: float) -> float | None:
        """engine.js `_weaponArmingMs` (in SECONDS here): the time until a timed life's trigger goes live, or None. While
        the burst waits in the play queue the whole delay is to come, and so is the rest of the planned wait (F497).
        Emulator 2026-11-09: never before the gun's own spawn wait ends (`_gun_ready_at`)."""
        if not self.alive:
            return None
        tp = self._trigger_pending
        waiting = self._life_burst_waiting(now)
        send_in = self._life_burst_send_in(now) if waiting else 0.0
        gun = self._gun_ready_at(now + send_in + GUN_SPAWN_AIR_S) - now if waiting else self._gun_spawn_wait(now)
        design = 0.0 if not tp else (tp["due"] - tp["at"] + send_in if waiting else max(0.0, tp["due"] - now))
        s = max(design, gun)
        return s if tp or s > 0 else None

    def _gun_ready_at(self, spawn_at: float) -> float:
        """engine.js `_gunReadyAt` (emulator 2026-11-09, bench SR23): the gun ignores the trigger and ALT for
        GUN_SPAWN_WAIT_S after `$SPAWN`, and a full-auto slot's first round comes one t14 later (gunmodel.js
        `spawnFireEdge`, `weapTiming`: t14 is split index 15, semi auto is index 21 non-zero). The one place the rule lives. PURE."""
        row = next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{self.active_slot},")), None)
        extra = 0.0
        if row is not None:
            k = row.rstrip("*").rstrip(",").split(",")
            num = lambda i: int(k[i]) if len(k) > i and re.fullmatch(r"-?\d+", k[i] or "") else None
            t14, semi = num(15), num(21)
            if not semi:
                extra = (t14 if t14 is not None else 100) / 1000
        return self._gun_wait_end(spawn_at) + extra

    def _gun_buttons_wait(self, now: float) -> float:
        """engine.js `_gunButtonsWaitMs` (in seconds): what is left of the gun's spawn wait for the lever and ALT."""
        t = self._gun_spawn_at
        return 0.0 if t is None else max(0.0, self._gun_wait_end(t) - now)

    def _gun_wait_end(self, spawn_at: float) -> float:
        """engine.js `_gunWaitEnd`: when the gun reads the trigger, ALT and the lever again after a `$SPAWN`. PURE."""
        return spawn_at + GUN_SPAWN_WAIT_S

    def _gun_spawn_wait(self, now: float) -> float:
        """engine.js `_gunSpawnWaitMs` (in seconds): what is left of the gun's spawn wait after the last `$SPAWN`."""
        t = self._gun_spawn_at
        return 0.0 if t is None else max(0.0, self._gun_ready_at(t) - now)

    def _life_burst_waiting(self, now: float) -> bool:
        """engine.js `_lifeBurstWaiting`: a queued burst holds both timers, up to LIFE_BURST_HOLD_MAX_S."""
        b = self._life_burst
        return b is not None and not b["sent"] and now - b["at"] < self.LIFE_BURST_HOLD_MAX_S

    async def _write_ammo(self, frames: list[str], why: str, **kw) -> None:
        """A write that carries `$AMMO` rows: its echo windows restart when it lands (bug 3 r1 M1), and only when
        `write` DELIVERED it (r2 M1: a write while the link is down returns False and lands nothing)."""
        await self.write(frames, why, **kw)   # F570: `write` holds the rows' windows and restarts them when it settles

    def _forget_counts(self) -> None:
        """ammo.js `forgetCounts`: a new life or head resets counts and the last loadout, but KEEPS an echo window
        still open (bug 3a): the gun is still reading back a write made before this point, and that echo landing
        after the spawn must be bookkeeping too."""
        now = self.now()
        keep = {sl: {"mag": a["mag"], "fired": 0, "at": 0.0, "res": a.get("res"), "echo_until": a["echo_until"],
                     "echo_expect": a.get("echo_expect"), "echo_pending": a["echo_pending"],
                     "echo_weap": bool(a.get("echo_weap")), "echo_gen": a.get("echo_gen", 0),
                     "echo_stale": [dict(e) for e in a.get("echo_stale") or []] or None, "echo_last_weap": bool(a.get("echo_last_weap")),
                     "echo_last_reset": a.get("echo_last_reset")}
                for sl, a in self._shot_acct.items() if a.get("echo_pending") and now < a["echo_until"]}
        self._prev_ammo = {}; self._prev_reserve = {}; self._shot_acct = keep
        self._last_loadout = 0; self._bind_due = None

    def _publish_ammo(self, slot: int, mag: int | None, reserve: int | None) -> None:
        """ammo.js `publish`: the magazine and reserve the HUD shows. Split out so the echo path can
        publish the ACCOUNT while the gun is briefly reporting the magazine its own `$WEAP` reset gave it --
        Tony, bench 2026-09-18: "it shoots up to 32 while shooting ... it syncs on trigger release"."""
        if mag is None:
            return
        self._mag_by_slot[slot] = max(self._mag_by_slot.get(slot) or 0, mag)   # ammo.js `magBySlot`: the HUD's denominator
        self.ammo = mag
        self.mag = self._mag_by_slot[slot]      # engine.js `mag` (ammo.js `setAmmo`), the reload cap of a slot with no spawn row
        if reserve is not None:
            self.reserve = reserve

    def _show_slot_ammo(self, slot: int) -> None:
        """ammo.js `showSlot` (F394): put `slot`'s own counts in the ammo block when the node moves the
        trigger with no $ALCD to say so (the assumed ALT swap). The counts are `_live_ammo`'s."""
        live = self._live_ammo().get(slot)
        if live:
            self._publish_ammo(slot, live[0], live[1])

    def _acct_spent(self, slot: int, before: int | None) -> None:
        """ammo.js `_acctSpent`: rounds that LEFT the gun -- the drop in the ACCOUNT's magazine across one
        `$ALCD`, never the raw frame delta -- and the only thing that drives the recoil burst counter
        (`_recoil_step`). `_last_spent` keeps the number for the tests.

        ⚠ The phone asks `slot == this._recoil.slot`, the slot the accuracy model is ARMED for, not the
        active slot (polish review 2026-09-18). `active_slot` is whatever spoke last, and melee is slot 4 and
        arrives on its own `$ALCD` without the model re-arming, so after a swing the next real round out of
        the primary was judged against the wrong slot and dropped. No model armed (a flat weapon, recoil off)
        means no round is counted, as on the phone. `spawned` is the stage's `phase === 'live'`."""
        a, r = self._shot_acct.get(slot), self._recoil
        if a is None or r is None or before is None or slot != r["slot"] or not self.spawned:
            return
        n = before - int(a["mag"])
        self._last_spent = max(0, n)
        if n > 0:
            self._recoil_step(n)

    def _acct_press(self) -> None:
        """ammo.js `acctPress`: a trigger press that must produce a round (`_await_shot` has cleared every
        reason it would not). Booked NOW, because the press is the earliest evidence a round is leaving.

        ⚠ Deliberately books the round for the RESTORE only. On the phone this does NOT step recoil: a write
        put on the wire before the gun had fired would take the round off a magazine the gun was about to
        decrement itself, and charge the player twice (bench 2026-09-18).

        ⚠ Polish review 2026-09-18, and the reason this is not just `fired += 1`. `fired` is given back by ONE
        thing -- a confirmed magazine drop in `_acct_ammo` -- and `_acct_live` merely IGNORED a press past
        TRIGGER_NO_FIRE_S rather than dropping it, so the next pull that got through added to a count that was
        still there. Five shipping weapons carry a 2-round magazine, so two unanswered pulls took the account
        to zero while the gun was loaded, and `_live_ammo` then handed the gun `$AMMO,<slot>,0` on the next
        stun. A pull the gun is still CYCLING through fires nothing at all, so it must not spend a round
        either: `$WEAP` token 14 is the only signal for whether this pull can be answered."""
        a = self._shot_acct.get(self.active_slot)
        if a is None:
            return
        now = self.now()
        if a["at"] and now - a["at"] >= self.TRIGGER_NO_FIRE_S:
            a["fired"] = 0
            a["at"] = 0.0
        iv = self._fire_interval_s(self.active_slot)
        if iv and a["at"] and now - a["at"] < iv:
            return
        a["fired"] = min(a["mag"], a["fired"] + 1)
        a["at"] = now

    def _acct_ammo(self, slot: int, mag: int, prev: int | None) -> int | None | _Ignore:
        """ammo.js `acctAmmo`: every `$ALCD` that reached `_on_ammo` feeds the account FIRST, before
        anything else books from the frame. Returns the magazine `_on_ammo` should measure this frame
        against, or IGNORE when the frame is the node's own write coming back and nothing may be booked.

        Inside the echo window there are two cases: above what we wrote is the `$WEAP` reset (not news), and
        at or below it is our `$AMMO` landing, which closes the window and measures from the number WE wrote.
        A round that leaves INSIDE the window is not booked; see the engine.js note."""
        a = self._shot_acct.get(slot)
        if a is None:
            self._shot_acct[slot] = {"mag": mag, "fired": 0, "at": 0.0, "res": None, "echo_until": 0.0, "echo_expect": None, "echo_pending": 0}
            return prev                             # the first frame of a life seeds it
        if self._acct_echoing(slot):
            # cross-lane #6 + r1 M1 (ammo.js `acctAmmo`): the oldest older write this frame matches (its reset, or its own
            # count) is that write landing: nothing is booked, and the writes before it lost their echoes
            st = a.get("echo_stale") or []

            def is_reset(e: dict) -> bool:   # r2 H1: with a known clip, only a frame AT that clip is the reset
                return bool(e["weap"] and not e["reset"] and (mag == e["reset_at"] if e.get("reset_at") is not None else mag > e["mag"]))
            j = next((i for i, e in enumerate(st) if is_reset(e) or mag == e["mag"]), -1)
            if j >= 0:
                e = st[j]
                if is_reset(e):
                    e["reset"] = True
                    del st[:j]
                    return IGNORE
                del st[:j + 1]
                if a["echo_pending"] > 1:
                    a["echo_pending"] -= 1
                return IGNORE
            if mag > a["echo_expect"]:
                # bug 3 r1 H1 (ammo.js `acctAmmo`): only a `$WEAP`-bearing window has a reset echo above the count; in an
                # `$AMMO`-only window that frame is the gun's own refill or regen tick, so it closes the window
                if a.get("echo_weap"):
                    return IGNORE
                a["echo_pending"] = 0
            else:
                prev = int(a["mag"])                # the restore has landed: measure from the number the node wrote
                a["echo_pending"] -= 1              # ...and it answered one write. Another may be in the air behind it.
                if mag == a["echo_expect"]:
                    a["echo_stale"] = None          # r1 M1: the newest echo landed, so an older count is now a real round
        if not a.get("echo_pending", 0) > 0 or not self._acct_echoing(slot):   # r2 M2: a report after expiry retires it
            a["echo_pending"] = 0
            a["echo_until"] = 0.0
            a["echo_expect"] = None
            a["echo_weap"] = False
            a["echo_stale"] = None
        before = int(a["mag"])
        d = prev - mag if prev is not None and mag < prev else 0
        if d:
            a["fired"] = max(0, a["fired"] - d)     # the gun has answered that many presses
            if not a["fired"]:
                a["at"] = 0.0
        a["mag"] = mag                              # the gun wins, always
        a["res"] = None                             # this frame IS the gun, so it owns the reserve again
        self._acct_spent(slot, before)
        return prev

    def _await_shot(self) -> None:
        """engine.js `_awaitShot`: a trigger press the gun should answer with a shot. A press while one is due keeps the first."""
        if self._stand_down(("spawned", "ble", "alive", "switching", "reloading", "stunned", "heat", "weaponHold")):
            return
        # F259: the ACCOUNT, not the last `$ALCD` -- a press whose round is still in flight has already
        # spent that round, and the gun's slower number would book a press an empty gun cannot answer.
        seen = self._acct_live(self.active_slot)
        mag = seen if seen is not None else self._ammo_by_slot().get(self.active_slot)
        if not (mag and mag > 0):
            self._dry_pull()
            return                               # an empty magazine dry-fires: no shot is owed
        self._dry_pulls = 0                      # the RELOAD nag: a loaded pull ends the dry spell even if the gun never answers it
        self._acct_press()   # F259: the earliest evidence a round is leaving -- the gun has not fired yet
        if self._shot_due_at is None:
            self._shot_due_at = self.now()

    def _fire_first_shown(self) -> bool:
        """ammo.js `fireFirstShown` (F542): PULL THE TRIGGER, THEN RELOAD while alive, in the life it was set, on another slot
        than the trigger's, with no takeover open, for FIRE_FIRST_SHOW_S. A round clears `_fire_first` (`_on_ammo`)."""
        o = self._fire_first
        return bool(o and self.alive and o["life"] == self._life_queued and o["slot"] != self.active_slot
                    and not self.reloading and self.now() - o["at"] < self.FIRE_FIRST_SHOW_S)

    def _dry_pull(self) -> None:
        """ammo.js `dryPull`: the RELOAD nag (Tony, bench 2026-09-18). Reached from `_await_shot` ONLY, below its stand-down
        table, so overheat / a swap / a reload / a stun / being down have all returned already and the empty
        magazine is the only thing left that can have stopped the round. Tony's cadence (bench 2026-09-18):
        the 5th pull of one dry spell, then every 3rd after it. A dry reserve stays SILENT -- "Reload" said to
        a player with nothing to reload to is a lie -- and a reserve the gun has never reported counts as
        none, the same rule `reload()` uses to refuse a reload it cannot prove is possible."""
        self._last_dry = {"slot": self.active_slot, "at": self.now(), "life": self._life_queued}   # ammo.js `dryPull`: the lever's slot now
        reserve = self._prev_reserve.get(self.active_slot)
        if not (reserve and reserve > 0):
            return
        if self._fire_first_shown():
            return   # F542 review (ammo.js `dryPull`): PULL THE TRIGGER, THEN RELOAD is the advice for these pulls
        self._dry_pulls += 1
        if self._dry_pulls < RELOAD_NAG_FIRST or (self._dry_pulls - RELOAD_NAG_FIRST) % RELOAD_NAG_EVERY != 0:
            return
        self._log(f"dry pull {self._dry_pulls} on an empty magazine with {reserve} in reserve: RELOAD", "info")
        self._event_now("reload_nag")

    def _no_fire_tick(self, now: float) -> None:
        """engine.js `_noFireTick`: a press with no pool report TRIGGER_NO_FIRE_S later counts as unanswered."""
        if self._shot_due_at is None or now - self._shot_due_at < self.TRIGGER_NO_FIRE_S:
            return
        self._shot_due_at = None
        if self._stand_down(("alive", "switching", "reloading", "stunned", "heat")):
            return   # the reason changed while it was due -- overheat is a real cause too
        self._no_fire_pulls += 1
        if self._no_fire_pulls == self.NO_FIRE_PULLS:
            self._log(f"gun not firing: {self.NO_FIRE_PULLS} trigger pulls with no shot -- the pool is stale (F208)", "warn")

    # ---- F264 v3 the cure (engine.js `_askGun`/`_askMagazine`/`_solicited`/`_cureAnswer`/`_cureTick`) ----
    # Deliberate partial parity, like `_arm_life` above: the stage carries only the stand-down names it
    # HAS (`spawned`, `ble`, `alive`, `switching`, `reloading`, `stunned`, `heat` -- see `_STAND_DOWN`).
    # engine.js's cure/poll also stand down on `phase`, `bundle`, `reconciling`, `resync` and `tutorial`,
    # none of which the stage has a concept of: no phase beyond `spawned`, no pushed bundle to go stale, no
    # rejoin reconcile, no reconnect resync state machine, no try-out lock.
    #
    # THE NODE NEVER ACTS ON NO EVIDENCE (Tony, 2026-09-18, after four course corrections on this feature).
    # If the dead-gun probe goes unanswered the cure does NOTHING, records `no_answer`, and logs the
    # values -- no blind revive. A free life for a gun that was merely empty is worse than a wait.
    #
    # v3 (bench 2026-09-19, two taggers v4.32): the cure is now a TWO-STEP machine, `step` 'life' then
    # 'mag'. `$QUERY` is written from EXACTLY ONE place -- the 'mag' step below -- because the bench
    # showed a DEAD gun holds its `$QUERY` status-array print loop for ~2 s (`QUERY_BODY_S`) before a
    # LATE, UNTERMINATED body finally arrives; asking a gun that might be dead with `$QUERY` risks
    # exactly the kind of stuck print loop `$DPLAY` already causes elsewhere. `$LIFE,0,0,0,*` is safe to
    # ask ANY gun: the bench measured it answered immediately, dead or alive, with `$HP`.

    async def _ask_gun(self, why: str, owner: str = "background") -> int:
        """engine.js `_askGun`: send the dead-gun probe alone -- `PROBE_LIFE`, `$LIFE,0,0,0,*`. Safe to
        send whether the gun is alive or dead: the bench (2026-09-19) measured BOTH answer immediately
        with `$HP` (dead: `$HP,0,0,0`; alive: its unchanged pools). Every routine probe site (the 20 s
        heartbeat, the spawn read-back, `_operator_resync`) uses this and only this -- `$QUERY` is never
        sent except from the cure's own 'mag' step, once `$LIFE` has already proven the gun alive.

        `async`, and awaited directly by `_operator_resync` (READ BEFORE WRITING: the probe must reach the
        wire before that method's own writes, not race them). The tick methods call from a SYNC context
        and cannot await, so they hand the coroutine to `_spawn_task` instead -- `self._spawn_task(self._ask_gun(...))`,
        never `self._ask_gun(...)` bare, or the probe is never actually awaited and nothing is scheduled."""
        # A tick may have queued this coroutine before an operator RESYNC claimed the probe window. Check
        # ownership when the coroutine actually runs, not only when it was scheduled (F287 polish pass 1).
        if owner != "operator" and self._operator_resync_pending is not None:
            return self._probe_seq
        self._expire_magazine_query(self.now())
        self._query_at = self.now()
        self._probe_seen = {}
        self._life_ask_at = self.now()   # F542 (engine.js `_askGun`): a `$QUERY` that starts after this leaves the `$HP` token open
        self._probe_seq += 1
        def started() -> None:
            pending = self._operator_resync_pending
            if owner == "operator" and pending is not None and pending["probe"] == self._probe_seq:
                pending["started_at"] = self.now()
                self._query_at = pending["started_at"]
                self._probe_seen = {}
        await self.write([PROBE_LIFE], why, gap_ms=0, on_start=started if owner == "operator" else None)
        return self._probe_seq

    async def _ask_magazine(self, why: str) -> bool:
        """engine.js `_askMagazine`: send `$QUERY` alone. The callers are the cure's 'mag' step, once `$LIFE` has
        answered `$HP` with health above 0, and `_ask_slot` (no caller since d7194e82), on a gun proved alive.
        Never at a gun that might be dead: see `_on_rx`'s `QUERY` frame handler for why. A dead gun's status-array
        body arrives ~2 s late and unterminated, the `$DPLAY`-shaped failure this avoids asking into.
        False when another `$QUERY` already owns the reply (`_mag_query`)."""
        q = self._open_mag_query(why)
        if q is None:
            return False
        await self._send_mag_query(q)
        return True

    def _open_mag_query(self, why: str) -> dict | None:
        """engine.js `_askMagazine`'s first half: take the one `$QUERY` slot, or None while another query holds it."""
        self._expire_magazine_query(self.now())
        if self._mag_query is not None:
            return None
        q = self._mag_query = {"at": None, "queued_at": self.now(), "why": why, "on_reply": None, "on_timeout": None}
        return q

    async def _send_mag_query(self, q: dict) -> None:
        """engine.js `_askMagazine`'s write. `started` opens the `$LCD` token when the write starts. A query whose write
        never started (the link refused it, or the player died first: engine.js `shouldSend`) is dropped, and its
        `on_timeout` runs."""
        def started() -> None:
            if self._mag_query is not q or q["at"] is not None:
                return
            # F542 review (engine.js): a `$LIFE` probe asked inside the reply window still waits for its own `$HP`
            life_open = (self._life_ask_at is not None and self.now() - self._life_ask_at < self.QUERY_REPLY_S
                         and not self._probe_seen.get("HP"))
            q["at"] = self._query_at = self.now()
            self._probe_seen = {} if life_open else {"HP": True}   # review 2026-10-04: `$QUERY` answers `$LCD`, never `$HP`
        try:
            await self.write([QUERY_FRAME], q["why"], gap_ms=0, on_start=started,
                             should_send=lambda: self._mag_query is q and self.alive and self.spawned and self.connected)
        finally:
            # engine.js 36f03987: a write that never started, refused or rejected, releases the owner now. On a real send
            # exception `_deliver_group`'s drop has already cleared the owner and the swap (engine.js `onBleDropped`), so only
            # a raise before the send reaches this branch.
            if self._mag_query is q and q["at"] is None:
                self._mag_query = None
                if q["on_timeout"]:
                    q["on_timeout"]()

    def _expire_magazine_query(self, now: float) -> None:
        """engine.js `_expireMagazineQuery`: a query unanswered QUERY_REPLY_S after its write started (or never started
        within HEAD_WRITE_CAP_S) is dropped, and its `on_timeout` runs."""
        q = self._mag_query
        if q is None:
            return
        if q["at"] is None:
            if now - q["queued_at"] <= self.HEAD_WRITE_CAP_S:
                return
        elif now - q["at"] <= self.QUERY_REPLY_S:
            return
        self._mag_query = None
        if q["on_timeout"]:
            q["on_timeout"]()

    def _ask_slot(self, why: str, on_reply: Callable[[int], None], on_timeout: Callable[[], None]) -> bool:
        """engine.js `_askSlot` (F542): read a live gun's slot through the solicited `$LCD`. Nothing calls it since d7194e82:
        that slot is the slot of the LAST SHOT, not the selected one (bench 2026-10-17). False, with nothing
        sent, while the game state forbids a `$QUERY`. The caller then keeps the last confirmed slot. The stage has
        no reconcile, reconnect resync, F416 spawn check, reboot check or gun lock, so those refusals are not here."""
        if (not self.connected or not self.spawned or not self.alive or self.hp <= 0
                or self._life_burst_queued() or self._trigger_pending is not None or self.stunned is not None
                or self._cure is not None or self._operator_resync_pending is not None or self._mag_query is not None):
            return False
        q = self._open_mag_query(why)
        if q is None:
            return False
        q["on_reply"], q["on_timeout"] = on_reply, on_timeout
        self._spawn_task(self._send_mag_query(q))
        return True

    def _probe_zero(self, solicited: bool) -> bool:
        """engine.js `_probeZero` (F264 x review 2026-10-04): a zero that took a probe's token is a desync death, unless
        a damaging word landed inside 1.0 s. `_solicited` pairs by time, so a live lethal hit inside a probe's reply
        window takes the token; its fresh `$HIR` says the zero came from a live hit sequence. PURE."""
        return bool(solicited) and not self._unpaired_word(self._hp_paired_seq)

    def _unpaired_word(self, paired: int | None) -> bool:
        """engine.js `_unpairedWord` (polish r1): a damaging word (`_dmg_hir`, never a grant or no-pool cell) inside 1.0 s
        that no `$HP` has paired yet. Identity (the `$HIR` seq), not time. PURE."""
        d = self._dmg_hir
        return d is not None and d[3] != paired and self.now() - d[1] <= 1.0

    def _solicited(self, kind: str) -> bool:
        """engine.js `_solicited`: is this pool frame the answer to a probe we sent? True at most ONCE per
        probe PER FRAME KIND, inside QUERY_REPLY_S, and then consumed -- `$LIFE` answers with one `$HP`,
        `$QUERY` answers with one `$LCD` (its status-array body is handled separately -- see `_on_rx`'s
        `QUERY` case). A second frame of the same kind in the same window is the gun talking on its own
        and resets the no-fire count as it always did.

        `$ALCD` is never solicited: no probe answers with one, and if it could, a shot landing inside the
        poll's window would read as OUR reply and its pull would never clear. NOT pure: it consumes the token."""
        if kind not in ("HP", "LCD"):
            return False
        if self._probe_seen.get(kind) or not self._query_at or self.now() - self._query_at > self.QUERY_REPLY_S:
            return False
        self._probe_seen[kind] = True
        return True

    def _probe_shape_ok(self, t: list[str]) -> bool:
        """engine.js `_probeShapeOk`: does a `$QUERY` reply's `$LCD` fit the token map we have? The map is
        confirmed by SHAPE only, on an unconfigured gun (transport-hardening.md §6, levers claim 19), so a
        reply that does not fit is treated as NO REPLY rather than trusted. Six tokens (cmd + 6), health
        and armour present and non-negative. Token 3 is the live shield (F518) and token 4 is unmeasured; neither
        is read. PURE."""
        if len(t) < 7:
            return False
        hp, armor = _tok_int(t, 1), _tok_int(t, 2)
        return hp is not None and hp >= 0 and armor is not None and armor >= 0

    def _cure_answer(self, kind: str, t: list[str]) -> None:
        """engine.js `_cureAnswer`: what a cure probe came back with. `_on_pools` (called before this, from
        `_on_rx`) has already landed the gun's real pools and booked the death -- marked desync -- when
        `$HP` said 0, so this writes no pool state of its own and books no death: there is ONE death path.

        v3, keyed on `kind`, not on `c["step"]`: an `$HP` reply resolves the 'life' step (dead, or step to
        'mag'); an `$LCD` reply resolves the 'mag' step (the magazine). A shape-bad `$LCD` leaves the
        ALIVE evidence `$LIFE` already produced standing -- it does not fall back to `no_answer`; only a
        `$LIFE` timeout can ever produce that verdict (see `_cure_tick`).

        The re-assert sends the GUN'S OWN just-reported counts, never the node's -- the node's belief is
        the thing under suspicion, and an `$AMMO` built from it would hand a free magazine to a player
        whose reload timed out. It is deliberately NOT `_operator_resync` (which re-sends the node's own
        counts and an 11-row `$SIR` take): at most two frames, both from the gun's own words, nothing
        that heals."""
        c = self._cure
        if c is None:
            return
        if kind == "LCD" and not self._probe_shape_ok(t):
            self._log(f"cure: a $QUERY reply the token map does not fit ({','.join(t)}) -- treating it as "
                      "no reply (levers claim 19)", "error")
            return                                            # 'mag' stays in flight: the ALIVE evidence stands
        # The question a probe asks IS the no-fire claim, so the claim is spent the moment ANY probe
        # answers -- even the 'life' step alone, before the magazine is known. Leave the count standing
        # and `pool_stale()` says `no_fire` for the rest of the life whatever the gun does next, and the
        # console holds GUN NOT FIRING up over a gun that has just told us where it stands. A new stall
        # builds from fresh pulls.
        self._shot_due_at = None
        self._no_fire_pulls = 0
        # engine.js `_cureAnswer` order (polish review 2026-09-18: this used to branch on `kind` FIRST, so
        # an `$HP` reply that lands while `c["step"]` is already 'mag' -- a hit between the two probes --
        # reset the step back to 'mag'/asks=1 and re-asked for the magazine, instead of concluding like the
        # gun that just answered ALIVE. Check hp==0 first, for EITHER kind, then only step to 'mag' from
        # 'life'; anything else concludes alive and re-asserts.
        mag, reserve = (_tok_int(t, 5), _tok_int(t, 6)) if kind == "LCD" else (None, None)
        if self.hp == 0:
            self._cure = None
            self.cure = {"verdict": "dead", "at": self.now()}
            reason = "$LIFE,0,0,0 answered $HP,0" if kind == "HP" else "$QUERY answered $LCD health 0"
            self._log(f"cure: the gun says it is DEAD ({reason}) and the node had missed it -- the death is "
                      "booked, the respawn revives it (F264)", "warn")
            return
        if kind == "HP" and c["step"] == "life":
            # ALIVE, via the dead-gun probe alone: the magazine is still unknown. Step to 'mag' and ask.
            c["step"] = "mag"; c["asks"] = 1; c["asked_at"] = self.now()
            believed = self._acct_live(self.active_slot)
            self._log(f"cure: the gun is ALIVE at hp {self.hp} (answered $LIFE with $HP) -- asking for the "
                      f"magazine (the node believed {believed}) (F264)", "warn")
            self._spawn_task(self._ask_magazine("cure: the gun is alive -- asking for the magazine"))
            return
        self._cure = None
        self.cure = {"verdict": "alive", "at": self.now()}
        # THE FALSE POSITIVE THIS EXISTS FOR (Tony, 2026-09-18). `_await_shot` only owes a shot when the
        # node's OWN account says the magazine has rounds, so an ordinary empty gun never reaches `no_fire`
        # at all. It gets here when that BELIEF is wrong: the account says loaded, the gun is empty and
        # perfectly healthy, and the player pulls three times. Reviving there would hand a live player a
        # free respawn and wipe a gun that was never broken. So: re-assert, never revive.
        believed = self._acct_live(self.active_slot)
        self._log(f"cure: the gun is ALIVE at hp {self.hp}, magazine {'not reported' if mag is None else mag}"
                  f"{'' if reserve is None else f'/{reserve}'} (the node believed {believed}) -- "
                  "re-asserting the gun's own counts, never a revive (F264)", "warn")
        self._cure_reassert(mag, reserve, (_tok_int(t, 4) if kind == "LCD" else None))

    def _cure_reassert(self, mag: int | None, reserve: int | None, slot: int | None = None) -> None:
        """engine.js `_cureReassert`: put the gun's own just-reported counts back on it, and the trigger
        mapping with them. At most two frames, and every number in them came off the gun in the frame
        being answered, so this can never be a refill. `mag`/`reserve` are `None` when the gun never
        answered `$QUERY` at all (the 'mag' step timed out) -- then only the `$BMAP` goes out. No
        `$SPAWN`, no `$PSET`, no `$SIR` take: F264 proved a `$SIR` resync does not restart a gun in this
        state, and nothing reads the table back anyway."""
        frames = []
        slot = self.active_slot if slot is None else slot   # bug 3a: the slot the `$LCD` named
        if mag is not None and reserve is not None:
            frames.append(f"$AMMO,{slot},{mag},{reserve},1,*")
            self._acct_wrote(slot, mag, reserve)
        bmap = next((f for f in self.bundle.get("revive") or [] if f.startswith("$BMAP,0,0")), "$BMAP,0,0,,,,,*")
        frames.append(bmap)
        self._spawn_task(self.write(frames, "cure: re-assert the arming from the gun's own reply", gap_ms=0))
        self._hold_accuracy_writes("cure re-assert")   # engine.js `_cureReassert`: the re-assert's `$AMMO` owns the counts

    def _cure_tick(self, now: float) -> None:
        """engine.js `_cureTick`: THE CURE. `pool_stale` has already concluded `no_fire`; ask the gun where
        it stands rather than guess -- 'life' first (safe on any gun), then 'mag' once `$LIFE` has
        answered ALIVE.

        THE NODE NEVER ACTS ON NO EVIDENCE. If the 'life' step never answers, the node does NOTHING,
        records `no_answer`, and logs the values -- no blind revive. If the 'mag' step never answers, the
        gun ALREADY proved it is alive (via `$LIFE`), so the verdict is `alive`, not `no_answer`, and the
        re-assert runs with `(None, None)` -- the `$BMAP` alone.

        Bounded: once per life (`_cure_life`) and a CURE_COOLDOWN_S floor between cures across lives.
        Write cost: 1 frame per probe, at most CURE_ASKS probes per step, then at most 2 more for the
        re-assert."""
        if self._operator_resync_pending is not None:
            return
        c = self._cure
        if c is not None:
            if now - c["asked_at"] < self.QUERY_REPLY_S:
                return                                      # the probe is still in its window
            if c["step"] == "life" and self._mag_query is not None:
                return                                      # F542 (engine.js): a `$QUERY` in flight owns the reply token
            blocked = self._stand_down(("spawned", "ble", "alive", "switching", "reloading", "stunned", "heat"))
            if blocked:
                self._cure = None
                self._log(f"cure abandoned -- {blocked}", "info")
                return
            # engine.js `_cureTick` checks the 'mag' step FIRST, before any retry (polish review 2026-09-18:
            # this used to retry the magazine ask up to CURE_ASKS times like the 'life' step, so an
            # unanswered $QUERY sat "asking" for longer than the engine ever does). The gun already PROVED
            # it is alive over $LIFE; only the magazine went unanswered. That is evidence, not silence, so
            # it never becomes `no_answer`: one ask only, then re-assert what we can.
            if c["step"] == "mag":
                self._cure = None
                self.cure = {"verdict": "alive", "at": now}
                self._log(f"cure: the gun answered $LIFE alive at hp {self.hp} but never answered $QUERY -- "
                          "re-asserting the trigger mapping alone; the magazine stays unknown (F264)", "warn")
                self._cure_reassert(None, None)
                return
            if c["asks"] < self.CURE_ASKS:
                if self._mag_query is not None:
                    return
                c["asks"] += 1
                c["asked_at"] = now
                self._spawn_task(self._ask_gun(f"cure: probe {c['asks']} of {self.CURE_ASKS}"))
                return
            self._cure = None
            self.cure = {"verdict": "no_answer", "at": now}
            self._log(f"*** cure: {self.CURE_ASKS} probes ($LIFE,0,0,0) went unanswered on a gun the "
                      f"node believes is alive at hp {self.hp} with {self._acct_live(self.active_slot)} "
                      "in the magazine. The node cannot tell a dead gun from a stuck one, so it is doing "
                      "NOTHING and asking for a human: FORCE RESPAWN, or RELINK (F264) ***", "error")
            return
        if self._mag_query is not None:
            return                                            # F542 (engine.js): an existing read owns the shared reply token
        stale = self.pool_stale(now)
        if not stale or stale["why"] != "no_fire":
            return
        if self._stand_down(("spawned", "ble", "alive", "switching", "reloading", "stunned", "heat")):
            return
        life = self._life
        if self._cure_life == life:
            return                                            # one cure per life
        if self._cure_at and now - self._cure_at < self.CURE_COOLDOWN_S:
            return                                             # ...and a floor between them, across lives
        self._cure_life = life
        self._cure_at = now
        self._cure = {"asked_at": now, "asks": 1, "step": "life"}
        self.cure = {"verdict": "asking", "at": now}
        self._spawn_task(self._ask_gun(f"cure: {self.NO_FIRE_PULLS} trigger pulls with no answer -- asking the gun where it stands"))

    def _poll_tick(self, now: float) -> None:
        """engine.js `_pollTick`: the divergence poll, so the node catches a diverged gun without a player
        pulling a dead trigger three times. Live gun only: spawned, link up, alive. A cure already in
        flight IS the poll for now. `$LIFE` alone (v3: never `$QUERY` -- see the section comment): 3
        frames a minute."""
        if self._cure is not None or self._operator_resync_pending is not None:
            return
        if self._stand_down(("spawned", "ble", "alive")):
            return
        if self._poll_at and now - self._poll_at < self.QUERY_POLL_S:
            return
        self._poll_at = now
        self._spawn_task(self._ask_gun("divergence poll"))

    def _hp_headset_reassert(self, hurt_now: bool, dot_echo: bool) -> None:
        """engine.js `_hpHeadsetReassert`: a registered hit wipes the headset (the native flash runs, then it goes dark),
        so put back what it should show. Skipped on a poison echo and on the hit that fired the low-health alert (that
        alert IS the headset for the next ~3 s). A pre-A11.6 bundle (no `headset`) re-sends the legacy `cues.team_led`.
        Else a held role's blink survives the hit (A16 §3.3), else the hit flash, else (F68) the team rest frame when the
        headset shows the team colour in play and no flash is configured."""
        if hurt_now or dot_echo:
            return
        hs = self.bundle.get("headset")
        if not hs:
            tl = self.bundle.get("cues", {}).get("team_led")
            if tl:
                self._spawn_task(self.write([tl], "team led", gap_ms=0))
            return
        name, tid = self._active_role or (None, None)
        role_seq = self._role_seq(name, tid) if name else None
        if role_seq:
            self._headset_flash(role_seq, f"role {name} after hit")
        elif hs.get("hit"):
            self._headset_flash(hs["hit"], "headset hit")
        elif hs.get("rest") and hs.get("in_play") == "team":
            self._spawn_task(self.write([hs["rest"]], "team led", gap_ms=0))

    def _team_repaint_tick(self, now: float) -> None:
        """engine.js `_teamRepaintTick` (F68): while live, spawned and alive, repaint whatever the headset SHOULD show,
        every TEAM_REPAINT_S: the held role's last colour, else the team rest colour. An accuracy-model miss sends no
        `$HIR` and no `$HP`, so the hit-driven repaint never runs. A plain static write, not rate-limited."""
        if not (self.spawned and self.alive):
            return
        if self._last_team_repaint_at is not None and now - self._last_team_repaint_at < TEAM_REPAINT_S:
            return
        self._last_team_repaint_at = now
        hs = self.bundle.get("headset")
        if not hs:
            return
        name, tid = self._active_role or (None, None)
        role_seq = self._role_seq(name, tid) if name else None
        if role_seq:
            self._spawn_task(self.write([role_seq[-1][0]], "F68 team repaint (role)", gap_ms=0))
        elif hs.get("rest") and hs.get("in_play") == "team":
            self._spawn_task(self.write([hs["rest"]], "F68 team repaint", gap_ms=0))

    def _spawn_probe_tick(self, now: float) -> None:
        """engine.js `_spawnProbeTick` (Tony, 2026-09-18): READ BACK THE BIGGEST WRITE OF A LIFE. The spawn
        burst is many frames, and the first proven F264 stall began seconds after one. A probe once the
        burst has had time to land and echo proves the gun actually took it, instead of the node assuming
        so for the rest of the life. Once per life, 1 frame (`$LIFE`, v3 -- never `$QUERY`) -- and it
        stamps `_poll_at` too, so the heartbeat does not also fire in the same breath."""
        if self._cure is not None or self._operator_resync_pending is not None or not self._spawn_at or self._probed_life == self._life:
            return
        # F493 r2 (engine.js `_spawnProbeTick`): while the life's burst still waits in the play queue the gun has not
        # spawned; a read-back would find the last life's 0 pool.
        if self._life_burst_queued():
            return
        # A burst that landed after the read-back was due gets the full SPAWN_PROBE_S from its send; one that landed
        # earlier keeps the queue-time clock (the gun takes frames in order, so the read-back still follows it).
        br = self._burst_reached
        held = br is not None and br["life"] == self._life_queued and br["at"] - self._spawn_at >= self.SPAWN_PROBE_S
        if now - (br["at"] if held and br is not None else self._spawn_at) < self.SPAWN_PROBE_S:
            return
        if self._stand_down(("spawned", "ble", "alive")):
            return
        self._probed_life = self._life
        self._poll_at = now
        self._pool_check = {"life": self._life}   # F341: the answer is COMPARED, not just awaited (`_pool_verify`)
        self._spawn_task(self._ask_gun("spawn read-back: did the gun take the burst?"))

    def _pool_ceilings(self) -> dict:
        """engine.js `_poolCeilings` (F341): the pools this life armed, read off the compiled `$PSET` (`max_hp`,
        `max_armor`, `max_shield`). The stage carries no overshield (A56), so there is no raised shield max. PURE."""
        return {"hp": self.max_hp, "armor": self.max_armor, "shield": self.max_shield}

    @staticmethod
    def _pools_over(hp: int, armor: int, shield: int, c: dict) -> bool:
        """engine.js `_poolsOver` (F341): above the armed ceilings; armour and shield count only in a game that arms
        some (X7). PURE."""
        return hp > c["hp"] or (c["armor"] > 0 and armor > c["armor"]) or (c["shield"] > 0 and shield > c["shield"])

    @staticmethod
    def _gain_over_ceiling(hp: int, armor: int, shield: int, c: dict) -> bool:
        """engine.js `_gainOverCeiling` (HUD QA R2-02): a RISE above the armed ceilings; armour and shield count only in
        a game that arms some (a shield grant in a no-shield game is shown, not a misread `$PSET`). PURE."""
        return hp > c["hp"] or (c["armor"] > 0 and armor > c["armor"]) or (c["shield"] > 0 and shield > c["shield"])

    def _pool_verify(self, hp: int, armor: int, shield: int, solicited: bool) -> None:
        """engine.js `_poolVerify` (F341): a pool ABOVE its ceiling starts a repair, and only that does. The spawn
        read-back's answer below the spawn pools with no `$HIR` since the spawn is logged, never written (grenade and
        station damage carry no `$HIR`). A repair's read-back confirms it or schedules the next attempt. Never writes."""
        if not self.spawned or not self.alive or not hp > 0:
            return
        life, now = self._life, self.now()
        c = self._pool_ceilings()
        over = self._pools_over(hp, armor, shield, c)
        # review M1 (engine.js `_poolVerify`): a report back in range clears the verdict; an over one keeps it
        if self.pool_wrong is not None and self.pool_wrong["life"] == life:
            if over:
                return
            self._log(f"gun pools back in range ({hp}/{armor}/{shield}): POOLS WRONG cleared (F341)", "info")
            self.pool_wrong = None
        if solicited and self._pool_check is not None and self._pool_check["life"] == life:
            self._pool_check = None
            hit = self._last_hir_at is not None and self._spawn_at is not None and self._last_hir_at >= self._spawn_at
            if not over and not hit and (hp != c["hp"] or armor != c["armor"]):
                self._log(f"spawn read-back: the gun reads {hp}/{armor}/{shield}, not the spawn pools {c['hp']}/{c['armor']}, "
                          "with no $HIR since the spawn (a grenade, a station or a lost $HIR can do that; nothing is written) (F341)", "warn")
        rp = self._pool_repair if self._pool_repair is not None and self._pool_repair["life"] == life else None
        if rp is not None and rp["read_at"] and solicited:
            rp["read_at"] = 0.0
            if not over:
                self._log(f"pool repair held: the gun reads {hp}/{armor}/{shield} (attempt {rp['attempts']} of "
                          f"{self.POOL_REPAIR_TRIES})", "info")
                self._pool_repair = None
                return
            rp["due_at"] = now
        if not over or rp is not None:
            return
        self._log(f"*** gun pools {hp}/{armor}/{shield} are above the armed ceiling {c['hp']}/{c['armor']}/{c['shield']} -- "
                  "repairing ($*, the life's $PSET, $LIFE set) (F341) ***", "error")
        self._pool_repair = {"life": life, "attempts": 0, "due_at": now, "read_at": 0.0, "wrote": False}

    def _pool_repair_tick(self, now: float) -> None:
        """engine.js `_poolRepairTick` (F341): one step per tick, never beside another probe (the cure, an operator
        resync). The write is `$*`, the life's `$PSET` verbatim (`write` puts the `$TID` behind it, F206), then
        `$LIFE,<hp>,<armor>,<shield>,1,*` at the gun's latest pools clamped to the ceilings. A mode-1 `$LIFE` revives a
        dead gun, so an unanswered read-back is the `pool_wrong` verdict, never another write."""
        rp = self._pool_repair
        if rp is None:
            return
        if rp["life"] != self._life or not self.alive:
            self._pool_repair = None
            return
        if (self._stand_down(("spawned", "ble", "alive")) or self._cure is not None
                or self._operator_resync_pending is not None):
            if rp["read_at"]:                  # engine.js: ask again afterwards, never a verdict
                rp["read_at"], rp["wrote"], rp["due_at"] = 0.0, True, now
            return
        if self._arm_pending is not None and not rp["wrote"] and not rp["read_at"]:
            return   # engine.js: spawn protection is still up

        def verdict(why: str) -> None:
            self._pool_repair = None
            self.pool_wrong = {"life": rp["life"], "at": now, "hp": self.hp, "armor": self.armor, "shield": self.shield}
            self._log(f"*** gun pools still wrong ({why}): the player may be unkillable. Operator: FORCE RESPAWN (F341) ***", "error")

        if rp["read_at"]:
            if now - rp["read_at"] < self.QUERY_REPLY_S:
                return
            verdict(f"the read-back after repair {rp['attempts']} went unanswered")
            return
        if now < rp["due_at"]:
            return
        if rp["wrote"]:
            if self._mag_query is not None:
                return                         # F542 (engine.js): wait for the `$QUERY` in flight
            rp["wrote"], rp["read_at"] = False, now
            self._spawn_task(self._ask_gun(f"pool repair read-back {rp['attempts']}/{self.POOL_REPAIR_TRIES}"))
            return
        c = self._pool_ceilings()
        if not self._pools_over(self.hp, self.armor, self.shield, c):
            self._log(f"pool repair not needed: the gun now reads {self.hp}/{self.armor}/{self.shield}", "info")
            self._pool_repair = None
            return
        if rp["attempts"] >= self.POOL_REPAIR_TRIES:
            verdict(f"{self.POOL_REPAIR_TRIES} repairs did not hold, it reads {self.hp}/{self.armor}/{self.shield}")
            return
        rp["attempts"] += 1
        # engine.js: X5, a no-armour game keeps the armour the gun reports; X6, a spawn fill still in flight counts as
        # a full shield, so a repair before its echo does not take the life's shield away
        shield_now = max(self.shield, self.max_shield) if self._shield_fill_pending(now) else self.shield
        t = {"hp": min(self.hp, c["hp"]), "armor": min(self.armor, c["armor"]) if c["armor"] > 0 else self.armor,
             "shield": min(shield_now, c["shield"])}
        pset = self._pset_now or next((f for f in (self.bundle.get("head") or [])
                                       if isinstance(f, str) and f.startswith("$PSET,")), None)
        self._spawn_task(self.write([PARSER_RESET, *([pset] if pset else []), f"$LIFE,{t['hp']},{t['armor']},{t['shield']},1,*"],
                                    f"pool repair {rp['attempts']}/{self.POOL_REPAIR_TRIES}: {self.hp}/{self.armor}/{self.shield} "
                                    f"above {c['hp']}/{c['armor']}/{c['shield']} -> {t['hp']}/{t['armor']}/{t['shield']}", gap_ms=0))
        self.hp, self.armor, self.shield = t["hp"], t["armor"], t["shield"]
        rp["wrote"], rp["due_at"] = True, now + self.POOL_REPAIR_READ_S

    def pool_stale(self, now: float | None = None) -> dict | None:
        """engine.js `poolStale`: None when fresh, else {why: 'silent'|'no_fire', s: seconds since the last pool report or None}."""
        if not (self.connected and self.spawned):
            return None
        now = self.now() if now is None else now
        age = None if self._last_pool_at is None else now - self._last_pool_at
        if self._last_gun_frame_at is not None and now - self._last_gun_frame_at >= self.GUN_QUIET_STALE_S:
            return {"why": "silent", "s": age}
        if self.alive and self._no_fire_pulls >= self.NO_FIRE_PULLS:
            return {"why": "no_fire", "s": age}
        if self.alive and self.pool_wrong is not None and self.pool_wrong["life"] == self._life:
            return {"why": "pool_wrong", "s": age}   # F341
        return None

    def _pick_table(self, kind: str) -> list[str]:
        """engine.js `_pickTable`: one whole take of `bundle[kind]`, never the take written last."""
        pool = self.bundle.get(kind)
        if not isinstance(pool, list) or not pool:
            return []
        i = self.rng.randrange(len(pool)) if len(pool) > 1 else 0
        if len(pool) > 1 and i == self._last_sir_take:
            i = (i + 1) % len(pool)
        self._last_sir_take = i
        return list(pool[i]) if isinstance(pool[i], list) else []

    def _protect_mode(self) -> str | None:
        """engine.js `_protectMode`: 'tmp' (the F121 rebuild), 'twin' (A44, an older MC) or None (pre-A44)."""
        if not self.bundle.get("sir_pool"):
            return None
        off = self.bundle.get("spawn_protect_off")
        if isinstance(off, str) and off.startswith("$TMP,"):
            return "tmp"
        rows = [f for f in self.bundle.get("revive") or [] if f.startswith("$SIR,")]
        return "twin" if rows and all(len(_toks(f)) > 4 and _toks(f)[4] == "28" for f in rows) else None

    def _protect_owed_ms(self) -> int:
        """engine.js `_protectOwedMs`: the ms of protection still owed (an overshield grant's, then a spawn's), or 0. The
        stage's `ArmPending` carries no infection `flip`, so only a living player is owed spawn protection here."""
        osp = self._os_protect_until
        os_ms = max(1, int((osp - self.now()) * 1000)) if osp and self.alive else 0
        p, mode = self._arm_pending, self._protect_mode()
        if not p or not self.alive or not (mode == "twin" or (mode == "tmp" and p.get("off") is not False)):
            return os_ms
        return max(os_ms, 1, int(p["until"] * 1000))

    def _protects_spawn(self) -> bool:
        return self._protect_mode() is not None

    def _arm_after_spawn(self, kind: str = "timed") -> None:
        """engine.js `_armAfterSpawn(flip, kind)`. `kind` is 'timed' (a revive in place) or 'station'. With a
        profile the T-0 spawn does not come here (`spawn` clears both pendings). This only stamps the
        pendings: `revive` arms an unprotected life (`until` 0) itself once its write is queued. The stage
        has no infection flip, so `flip` is not mirrored."""
        rp = self._respawn_profile()
        now = self.now()
        if rp is None:
            self._arm_pending = ({"at": now, "until": self.SPAWN_PROTECT_MAX_S, "shot_ends": True,
                                  "off": self._protect_mode() == "tmp", "shield": False}
                                 if self._protects_spawn() else None)
            return
        # The profile decides. Protection ends on the clock alone, never on a shot. With no protection the
        # pending entry still exists (until 0), so `_arm_life` writes the table take, if one is owed, at once.
        station = kind == "station"
        until = (rp["station_protect_ms"] if station else rp["protect_ms"]) / 1000
        self._arm_pending = ({"at": now, "until": until, "shot_ends": False, "off": until > 0,
                              "shield": station and until > 0 and bool(rp.get("shield_on"))}
                             if self._protects_spawn() or until > 0 else None)
        self._trigger_pending = None if station else {"at": now, "due": now + (rp.get("trigger_ms") or 0) / 1000}

    async def _pre_arm_table(self) -> None:
        """engine.js `_preArmTable`: on a profile bundle, write the live `$SIR` table PRE_ARM_TABLE_MS before
        go-live, once per match. The head left the silent fn-28 twin on the gun for the countdown and every
        trigger is still held, so arming the table now costs nothing and every player is hittable the moment
        the T-0 spawn maps the triggers. Skipped with the link down, as engine.js's tick gates it on `bleUp`."""
        if self._pre_armed or self._respawn_profile() is None or not self.connected:
            return
        self._pre_armed = True
        gset = self._head_gset()   # F645: re-send the head's friendly-fire setting (engine.js `_preArmTable`)
        self._gset_armed = True
        if gset:
            ok = await self.write([gset], "friendly-fire setting again (F645)")
            if ok is False:   # engine.js `_preArmTable` (review 2026-11-06): a failed T-3 write rides in front of the T-0 burst
                self._gset_armed = False
                self._log("T-3 $GSET write failed: the T-0 spawn carries it (F645)", "warn")
        if self._sir_live:
            return
        take = self._pick_table("sir_pool")
        if take:
            await self.write(take, f"pre-arm hit table (T-{self.PRE_ARM_TABLE_S:g})", gap_ms=60, take=True)

    def _head_gset(self) -> str | None:
        """engine.js `_headGset`: the head's `$GSET` frame, or None when the head has none (F645)."""
        return next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith("$GSET,")), None)

    def _respawn_profile(self) -> RespawnProfile | None:
        """engine.js `_respawnProfile`: the bundle's respawn profile, or None on an older bundle (the legacy path)."""
        rp = self.bundle.get("respawn_profile")
        if (isinstance(rp, dict) and isinstance(rp.get("spawn"), list) and isinstance(rp.get("revive"), list)
                and isinstance(rp.get("revive_station"), list) and isinstance(rp.get("trigger_live"), str)):
            return rp
        return None

    def _repair_arm(self) -> ArmPending:
        """engine.js `_repairArm`: the pending entry a repair path arms with. It arms at once and always writes
        `spawn_protect_off` on a 'tmp' bundle, so a repair always ends protection. A station shield still
        showing goes off with it. The stage's only repair path is the operator resync."""
        p = self._arm_pending
        return {"at": self.now(), "until": 0.0, "shot_ends": False, "off": self._protect_mode() == "tmp",
                "shield": bool(p and p["shield"])}

    def _trigger_live(self, why: str) -> None:
        """engine.js `_triggerLive`: a timed respawn's weapon delay has run out, so map the trigger
        (`respawn_profile.trigger_live`). Deliberate partial parity: engine.js writes it with `_writeMust` and
        retries a failed write once in the same life; the stage writes it once."""
        p, self._trigger_pending = self._trigger_pending, None
        rp = self._respawn_profile()
        if p is None or rp is None:
            return
        if not (self.spawned and self.alive):
            self._log(f"weapon systems live ({why}) cancelled: not live", "info")
            return
        self._spawn_task(self.write([rp["trigger_live"]], f"weapon systems live ({why})", gap_ms=0))

    def _shield_reassert(self) -> None:
        """engine.js `_shieldReassert`: a registered hit clears a painted headset colour, so the station shield
        is painted again after a hit that lands while it shows, at most once per SHIELD_REASSERT_S."""
        p, rp, now = self._arm_pending, self._respawn_profile(), self.now()
        if not p or not p["shield"] or not rp or not rp.get("shield_on") or now - self._shield_at < self.SHIELD_REASSERT_S:
            return
        self._shield_at = now
        self._spawn_task(self.write([rp["shield_on"]], "protection light after hit", gap_ms=0))

    def _arm_life(self, why: str) -> None:
        # Deliberate partial parity with engine.js: the stage has no reconcile-on-drop re-arm, no infection
        # "flip" exemption, and no retry when a write's own result reads as a failure. It exists to predict
        # the phone's SIR-table timing, not to reproduce every hardware-recovery path.
        pending, self._arm_pending = self._arm_pending, None
        if pending is None:
            return
        if not (self.spawned and self.alive):
            self._log(f"arm hit reception ({why}) cancelled: not live", "info")
            return
        off = self.bundle.get("spawn_protect_off")
        tmp = self._protect_mode() == "tmp" and off is not None
        pool = self.bundle.get("sir_pool") or []
        need_take = bool(pool) and (not tmp or not self._sir_live or len(pool) > 1)   # > 1 takes = A17 class sounds
        take = self._pick_table("sir_pool") if need_take else []
        # 2026-09-19: `off` says whether this life was protected (a timed life with protection 0 writes no `$TMP`
        # at all). A shielded station life ends with the headset back on its rest frame.
        rp = self._respawn_profile()
        offs = [off] if pending["off"] and tmp and off is not None else []
        # F348: `shield_off` is the station's protection LIGHT going dark (a headset frame), never the shield POOL.
        light_off = [rp["shield_off"]] if pending["shield"] and rp and rp.get("shield_off") else []
        frames = take + offs + light_off
        if not frames:
            return
        why = ((f"end spawn protection ({why})" + (f" + hit table {len(take)}r" if take else "")
                + (" + protection light off" if light_off else "")) if offs else f"arm hit reception ({why})")
        self._spawn_task(self.write(frames, why, gap_ms=60, take=bool(take)))

    # ---- game -------------------------------------------------------------------------------------
    async def arm(self) -> dict:
        self.recompile(roll=True)                                # A15: a fresh draw of the $PSET takes every arm
        if self.rolled:
            self._log("rolled: " + self.roll_text(), "info")
        # engine.js `_writeHead`: forget the counts, open the head rows' echo windows (bug 3a), THEN write
        self._forget_counts(); self.active_slot = 0; self.switching = None; self._bind_due = None; self.reloading = None
        self._acct_wrote_rows(self.bundle["head"], weap=True)
        self._recoil = None   # S42 (engine.js `_writeHead`): a fresh head is a fresh weapon table; the spawn/revive re-arms it
        await self.write(self.bundle["head"], "arm (head)")
        self._arm_pending = None; self._trigger_pending = None   # F209: a head is fn 28 throughout (and holds the trigger)
        self._down_warn = 1; self._timed_life_at = None          # 2026-09-19: the spawn-kill escalation starts again each match
        self._pre_armed = False                                  # 2026-09-19: engine.js `_preArmed`, once per match
        self.spawned = False; self.alive = False; self.scream_this_life = None   # a fresh head: no scream written yet
        self._ann.clear(); self._gun_audio.clear(); self._scream_until_ms = 0   # engine.js `newMatch`: the old audio model goes
        self._light_gen += 1
        self._reset_hill()                                       # engine.js `_resetHill` on a new match: game 2 must not inherit game 1's point or its once-per-game warnings
        self._cure = None; self._query_at = 0.0; self._mag_query = None; self._cure_life = None; self._cure_at = 0.0; self._poll_at = 0.0   # F264: a new match owes the last one's gun nothing
        self._probed_life = None; self.cure = None
        self._pool_check = None; self._pool_repair = None; self.pool_wrong = None; self._pset_now = None   # F341
        hs = self.bundle.get("headset") or {}
        if hs.get("pregame"):
            await self.write(hs["pregame"], "headset pregame")
        return self.state()

    def _scream_take(self) -> tuple[str | None, str]:
        """A15.3: the death scream stays the firmware's but is re-rolled per LIFE -- one of the bundle's
        pre-composed `$PSET` frames (one per scream take) goes out FIRST, in the same write as $SPAWN (bench
        2026-09-06: a `$PSET` re-sent in play keeps $SIR, does not heal, the gun fires). No `pset_pool`
        (pre-A15.3 compiler): nothing prepended, the head's `$PSET` stands. Returns (frame-or-None, write tag)."""
        ps, ps_tag, ps_id = self._pick_frame("pset_pool")
        if not ps:
            return None, ""
        self.scream_this_life = ps_id
        self._pset_now = ps   # F341 (engine.js `_psetNow`): the `$PSET` a pool repair re-writes
        if ps_id:
            self._log(f"scream this life: {ps_id} \"{_snd.describe(ps_id)}\"", "info")
        return ps, f" + scream {ps_id}{ps_tag}"

    # start-sequence.md §2: `cues.countdown` (VA81) runs 2.97 s and its built-in "GO" is timed to land ON
    # T-0, so a real node fires it at T-3 and writes `frames.spawn` three seconds later. The stage used to
    # write both back to back (0.1 s apart), so every bench spawn cut the countdown off mid-"2" -- the spawn
    # burst's own $PLAYX/$PLAY took the speaker (Tony, 2026-09-07: "the gun announced 3...2... and then was
    # cut off"). The bench must hear what a player hears, so wait the same T-3 -> T-0 the field does.
    COUNTDOWN_LEAD_S = 3.0

    async def spawn(self, pre_arm: bool = True) -> dict:
        """The T-0 spawn. `pre_arm` False is a LATE start (F479): go-live came before PRE_ARM_TABLE_S, so engine.js
        never ran `_preArmTable` and the live table rides in front of `$SPAWN` instead (a countdown of 0)."""
        cues = self.bundle.get("cues", {})
        countdown = cues.get("countdown", "")
        await self.write([countdown], "countdown cue")
        if pre_arm:
            await self._pre_arm_table()   # 2026-09-19: T-3, the same tick engine.js fires the countdown in (PRE_ARM_TABLE_MS)
        if countdown:
            await self.sleep(self.COUNTDOWN_LEAD_S)   # self.sleep, not asyncio.sleep -- tests inject a no-op here
        # A15.2 (Tony 2026-09-06, bench-verified on the bench gun): the $PSET cry field is EMPTY, so the firmware says nothing at
        # $SPAWN and WE play one take of the spawn pool in the SAME write ($SPAWN then $PLAY plays clean; a $PLAYX in
        # between clipped the firmware's line). A pre-A15.2 bundle has no cues["spawn"]: nothing is appended.
        fr, tag = self._pick_cue("spawn")
        ps, ps_why = self._scream_take()
        # F209 mirror (engine.js `_spawn`): stamp the pending-arm time BEFORE the awaited write, not after
        # it resolves. The phone queues the write and stamps immediately; stamping after `await self.write`
        # let the SPAWN_PROTECT_MAX_S cap start late by the write's own gap time, drifting the stage from the
        # phone it exists to predict.
        # Same mirror for the life state itself: engine.js sets `alive`/`spawned` right after QUEUEING the
        # write, not after it resolves, because JS never awaits the BLE call before moving on. A stage write
        # of 2.1 s or more (the fn-28 twin's own gap time, or a reconnect-and-retry inside `write`) used to
        # leave `alive` False for the whole await, so the poller's cap saw "not live" and cancelled the arm
        # with nothing left to re-arm it -- the gun stayed on fn 28 (no live $SIR table) for the rest of the
        # life. `_after_spawn` still runs its other resets once the write returns.
        self.spawned = True; self.alive = True
        self._spawn_at = self.now(); self._armed_this_life = False   # F480, B5 (engine.js `_spawn`): the settle window opens with the write
        self._life_queued += 1   # engine.js `_lifeSeq`: the life this burst starts, numbered when it is QUEUED
        self.hp = self.max_hp; self.armor = self.max_armor   # engine.js `_spawn`: the life's pools are set when the write is queued, so
        # B5's re-examine (`poll`) never reads the last life's zero while this write is still in flight
        self._last_team_repaint_at = self.now()   # F68 (engine.js `_spawn`): stamped when the write is QUEUED, so a slow write does not delay the backstop
        # 2026-09-19: with a respawn profile the T-0 spawn is neither profile: no t8, the trigger live, and the
        # live table already on the gun (`_pre_arm_table` at T-3). A late start that missed T-3 carries the
        # table IN FRONT of `$SPAWN`. Nothing is pending, so nothing ends at go-live.
        rp = self._respawn_profile()
        late = self._pick_table("sir_pool") if rp and not self._sir_live else []
        # F645 (engine.js `_spawn`): a start that missed T-3 never re-sent the head's `$GSET`, so it rides first here
        gset_late = self._head_gset() if not self._pre_armed or not self._gset_armed else None   # review 2026-11-06: or its T-3 write failed
        gset_pre = [gset_late] if gset_late else []
        if rp and not late and not self._sir_live:
            self._log("T-0 spawn: no live hit table to write (no sir_pool)", "error")
        if rp:
            self._arm_pending = None; self._trigger_pending = None
        else:
            self._arm_after_spawn()                              # F209 (an older bundle): hits stay silent until the gun fires or the cap
        fill = self._spawn_shield_fill()                          # F348: a shields life starts at full shield
        self._shield_fill_start(fill)
        # engine.js X3: the sounds go out BEFORE the fill. F437 + F416 (2026-10-02): the klaxon and the spawn line are ONE
        # two-slot frame (`two_slot_play`); a pair that does not fit one frame falls back to the klaxon, then the line.
        kx = cues.get("klaxon", "")
        both = two_slot_play(kx, fr) if kx and fr else None
        sounds = [both] if both else ([kx] if kx else []) + ([fr] if fr else [])
        # bug 3 r1 M2 (engine.js `_spawn`): forget the counts and open the rows' echo windows BEFORE the write, so the
        # echoes that land while it is awaited are bookkeeping (the head already does this)
        self._forget_counts(); self.active_slot = 0; self.switching = None; self._bind_due = None
        self.reloading = None; self.reload_outcome = None; self._gun_lever = None   # ammo.js `dropReload`, before the life write.
        self._mag_by_slot = {}   # engine.js `_spawn` `am.forgetShown()`: config echoes carry WEAP clip caps, not spawn mags
        self._last_swing = None  # ammo.js `forgetShown`: a new life has swung nothing
        self._melee_cue_pending = False   # review: a cue task cancelled before it ran must not mute every later cue
        self._acct_wrote_rows(rp["spawn"] if rp else self.bundle["spawn"])
        self._hold_accuracy_writes("spawn")   # engine.js `_spawn`: the spawn write owns `$AMMO` until the gun has answered it
        self._accuracy_offset = 0; self._native_acc_until = 0; self._native_acc_why = None   # `$SPAWN` clears every `$TMP`
        # S53 (engine.js `_spawn`): a smoke ends when the spawn is QUEUED, before the arm, with a reason that does not
        # re-dirty the writer; cleared only after the burst, the burst's own `$ALCD` at 100 ended it as "the gun reports"
        # and re-dirtied the new model (Opus r1 on the recoil port)
        self._smoke_clear("spawn"); self.gun_acc = None; self._acc_zero_at = None; self._smoke_hir_at = None
        self._recoil_arm("spawn")             # S42: a fresh life starts at the weapon's crisp value
        hs = self.bundle.get("headset") or {}
        if hs.get("start"):   # engine.js `_spawn`: scheduled +1.0 s from the call that QUEUES the burst (led-language.md §3.1/§5)
            self._headset_delayed(hs["start"], "headset start", life=self._life_queued)   # the life this spawn starts
        await self._write_life(gset_pre + late + ([ps] if ps else []) + list(rp["spawn"] if rp else self.bundle["spawn"]) + [SFLASH]
                          + sounds + fill,
                          "spawn" + (" + $GSET (missed T-3)" if gset_pre else "") + (f" + hit table {len(late)}r (late)" if late else "") + self._line_tag(fr, tag)
                          + ((" + klaxon (one two-slot frame)" if both else " + klaxon") if kx else "") + ps_why + (f" + shield pool {self.max_shield}" if fill else ""),
                          take=bool(late))
        self._after_spawn()
        return self.state()

    async def operator_respawn(self) -> dict | None:
        """F530 (engine.js `_operatorAct('respawn')`): MC's FORCE RESPAWN. F13: a `$SPAWN` within about 2 s of a death wedges
        the headset in the death flash, so a press that lands earlier than the bundle's down-rearm time
        (`headset.down.rearm_after_ms`, else 2500 ms) waits until then; a second press inside the hold is ignored. When it
        fires it checks the same life, still down, still in play and the same light generation, then revives as before.
        `revive()` itself (a station, timed or self-hit revive) has no hold."""
        down = (self.bundle.get("headset") or {}).get("down") or {}
        floor_ms = self._op_revive_floor_ms if self._op_revive_floor_ms is not None else (
            down["rearm_after_ms"] if down.get("rearm_after_ms") is not None else 2500)
        wait_s = floor_ms / 1000 - (self.now() - self._dead_at) if (not self.alive and self._dead_at) else 0.0
        if wait_s > 0:
            if self._op_revive_held:
                return None
            self._op_revive_held = True
            life, lg = self._life_queued, self._light_gen
            self._log(f"operator respawn held {round(wait_s * 1000)} ms: the F13 floor after a death", "info")

            async def later() -> None:
                await self.sleep(wait_s)
                self._op_revive_held = False
                if self._life_queued != life or self.alive or not self.spawned or self._light_gen != lg:
                    self._log("operator respawn hold ended: the game moved on, no revive", "info")
                    return
                if self.stunned:
                    self._stun_restore("operator respawn")
                await self.revive()
            self._spawn_task(later())
            return None
        if self.stunned:
            self._stun_restore("operator respawn")   # no write: the revive's own $AMMO re-arms
        return await self.revive()

    async def revive(self, station: int | None = None, self_hit: dict | None = None) -> dict:
        """engine.js `_revive`. `station`: the id of the respawn station this revive happened at, or None for a
        revive in place (timed, operator, resync). With a respawn profile a station revive protects, maps the
        trigger at once and shows the shield; every other revive is a timed life that holds the trigger.
        Deliberate partial parity: the stage has no infection flip, so a turned player's `team_flip` revive is
        not mirrored."""
        hs = self.bundle.get("headset") or {}
        down = hs.get("down")
        if down and down.get("stop"):
            # §3.2: belt-and-braces -- $SPAWN clears the $HLOOP on its own, this just gives the relay a
            # settled frame first (mirrors engine.js `_revive`, written BEFORE the revive frames below).
            await self.write([down["stop"]], "down stop", gap_ms=0)
        fr, tag = (None, "") if self_hit else self._pick_cue("respawned")   # A15.2: the spawn line rides in the revive write; F438: a self-hit revive says nothing
        ps, ps_why = self._scream_take()                       # A15.3: a fresh death scream for this life, written before $SPAWN
        rp = self._respawn_profile()
        kind = "station" if rp and station is not None else "timed"
        revive = (rp["revive_station"] if kind == "station" else rp["revive"]) if rp else self.bundle["revive"]
        # Polish 2026-10-03 (engine.js `_revive` `keepAmmo`): a self-kill gives nothing, so the burst's own `$AMMO` rows
        # carry the live counts, in the same write.
        keep = self._live_ammo() if self_hit else None
        if keep:
            def _keep(f: str) -> str:
                t = f.split(",") if f.startswith("$AMMO,") else None
                k = keep.get(int(t[1])) if t and t[1].isdigit() else None
                return f"$AMMO,{t[1]},{k[0]},{k[1]},{','.join(t[4:])}" if t and k else f
            revive = [_keep(f) for f in revive]
        # Cross-lane review 2026-10-04 #5 (engine.js `_revive` `stunHolds`): a lethal self-hit inside a stun never
        # happened, so the stun goes on and the burst's `$AMMO` rows go out at 0/0; the expiry restore re-arms.
        stun_holds = bool(self_hit and self.stunned)
        if stun_holds:
            revive = [re.sub(r"^(\$AMMO,\d+),[^,]*,[^,]*,", r"\1,0,0,", f) if f.startswith("$AMMO,") else f for f in revive]
        if not self_hit or PLAYX in revive:
            self._ann.respawn(self._now_ms())   # F478 (engine.js `_revive`): the dead queue ends; no status line survives it
        self.spawned = True; self.alive = True                   # mirrors engine.js: the life is live before the
        self._spawn_at = self.now(); self._armed_this_life = False   # F480, B5 (engine.js `_revive`): the settle window opens with the write
        self._life_queued += 1   # engine.js `_lifeSeq`: the life this burst starts, numbered when it is QUEUED
        self.hp = self_hit["health"] if self_hit else self.max_hp   # engine.js `_revive`: the pools are set when the write is queued,
        self.armor = self_hit["armor"] if self_hit else self.max_armor   # so B5's re-examine never reads the last life's zero mid-write
        self._last_team_repaint_at = self.now()                  # F68 (engine.js `_revive`): stamped at queue time, as in `spawn()`
        self._arm_after_spawn(kind)                              # await, same reasoning as `spawn()` above (F209)
        # engine.js `_revive`: a legacy bundle (no respawn_profile) always computes `kind == "timed"`, station
        # or not, so the window must also require `station is None` -- otherwise a legacy station revive would
        # wrongly start the spawn-kill escalation.
        if self_hit is None:   # F438: a self-hit revive is no respawn, so the spawn-kill window does not restart
            self._timed_life_at = self.now() if kind == "timed" and station is None else None   # 2026-09-19: the spawn-kill window runs from a timed respawn
        fill = self._spawn_shield_fill()                          # F348: a shields life starts at full shield
        # F438 (engine.js `_revive` `selfHit`): the drain back to the pre-hit pools rides last; never a heal
        sd = [min(0, self_hit["health"] - self.max_hp), min(0, self_hit["armor"] - self.max_armor),
              min(0, self_hit["shield"] - (self.max_shield if fill else 0))] if self_hit else None
        drain = [f"$LIFE,{sd[0]},{sd[1]},{sd[2]},*"] if sd and any(d < 0 for d in sd) else []
        self._shield_fill_start(fill)
        self._hold_accuracy_writes("revive")   # engine.js `_revive`: the revive write owns `$AMMO` until the gun has answered it
        self._forget_counts(); self.active_slot = 0; self.switching = None; self._bind_due = None   # bug 3 r1 M2: before the await, as the head
        self.reloading = None; self.reload_outcome = None; self._gun_lever = None   # ammo.js `dropReload`, before the life write.
        self._accuracy_offset = 0; self._native_acc_until = 0; self._native_acc_why = None   # the revive's `$SPAWN` clears every `$TMP`
        if stun_holds:   # r1 L2: always, as the engine's `am.restore(keepAmmo)`; an empty `keep` books nothing
            # #5 (engine.js `am.restore(keepAmmo)`): the account keeps the live counts with no echo window, as `_stun`'s
            # own disarm leaves it; the zeros' echo is dropped while stunned.
            for sl, (mag, res) in (keep or {}).items():
                if mag is not None:
                    self._shot_acct[sl] = {"mag": mag, "fired": 0, "at": 0.0, "res": None, "echo_until": 0.0,
                                           "echo_expect": None, "echo_pending": 0, "echo_weap": False}
                    self._prev_ammo[sl] = mag
                if res is not None:
                    self._prev_reserve[sl] = res
        else:
            self._acct_wrote_rows(revive)   # bug 3a: every row echoes (polish 2026-10-03: a self-hit's rows carry the live counts)
        if not self_hit:   # S53 (engine.js `_revive`): at the queue, as `spawn()`; a self-hit revive is the same life
            self._smoke_clear("respawn"); self.gun_acc = None; self._acc_zero_at = None; self._smoke_hir_at = None
        self._recoil_arm("revive")   # S42 (engine.js `_revive`): a respawn resets to the weapon's crisp value
        # F493 trace port (engine.js 0e28ddbd): the paint rides the burst and goes +1.0 s from its SEND (a death before it
        # is due cancels it; 2026-09-19: skipped while the shield shows, since the shield IS the light). Scheduled from
        # here, a burst held behind the death scream let it reach a still-dead gun before `$SPAWN`, which cleared it. A
        # burst that is not held starts at once, so the paint goes when it did before.
        # A.10 (bench 2026-10-16, engine.js `_revive`): the paint leads with the down loop's stop, so a native death loop
        # that starts after the pre-burst stop is stopped again ~1 s after `$SPAWN`. A shield life gets the stop alone.
        down = hs.get("down") or {}
        shield = bool(self._arm_pending and self._arm_pending["shield"])
        # no hold after the stop: a gap would move the +1.0 s respawn flash
        seq = ([[down["stop"], 0]] if down.get("stop") else []) + ([] if shield else list(hs.get("respawn") or []))
        flash = (seq, "headset down stop" if shield else "headset respawn", self._life_queued, self._light_gen) if seq else None
        burst = await self._write_life(([ps] if ps else []) + list(revive) + ([fr] if fr else []) + fill + drain,   # engine.js X3: the line before the fill
                          "revive" + ps_why + self._line_tag(fr, tag) + (f" + shield pool {self.max_shield}" if fill else "")
                          + (" + F438 self-hit drain" if drain else ""), flash=flash)
        if not burst:
            # F493: a death while the burst waited behind a clip cancelled it (engine.js `_death` cancels the queued
            # burst too). The death stands: nothing below may make this player live again. Deliberate partial parity:
            # engine.js ran these resets at QUEUE time, before the death; the stage awaits the write first.
            return self.state()
        self._after_spawn(keep_poison=bool(self_hit))
        if self_hit:   # F438: what the drain leaves
            self.hp, self.armor = self_hit["health"], self_hit["armor"]
            self.shield = min(self_hit["shield"], self.max_shield if fill else 0)
        # engine.js `_armAfterSpawn`: an unprotected life arms at once while the phase is live. Here that is
        # after the revive write returns, so the take still follows the revive frames, as on the phone.
        if self._arm_pending is not None and self._arm_pending["until"] <= 0 and self.connected:
            self._arm_life("no protection")
        if self_hit is None:   # F438: a self-hit revive shows no REDEPLOYED
            self._moment = ("redeploy", self.now())                   # engine.js `_revive`: the HUD's rarer moment (gates a pool rise for RARE_GUARD_S)
        self._event_now("respawned", sound=False)                     # the lights; the sound went out with the revive write
        self.carrying = None; self._active_role = None
        return self.state()

    async def resync(self) -> dict:
        """A47: the page's RESYNC GUN button."""
        await self._operator_resync()
        return self.state()

    async def _operator_resync(self) -> None:
        """A47 RESYNC GUN, mirroring engine.js `_operatorResync`: `$TID`, the CURRENT `$AMMO` per slot (never a
        refill), `$BMAP,0,0`, then one `sir_pool` take -- unless spawn protection still holds it (A44). Never
        `$SPAWN`, `$PSET` or a head, so pools and `spawned` stay as they are. A down or stunned gun gets nothing.
        FORCE RESPAWN is `revive()`: the stage books no facts, so it is the same write the phone makes."""
        # The real phone receives notifications immediately; the stage's fake/HTTP path may still have a
        # prior probe's `$HP` in its event buffer. Drain that truth before opening a new indistinguishable
        # `$LIFE` reply window, or the old answer can falsely release this RESYNC burst.
        self.poll()
        # pl3 (2026-09-17): the same refusals as engine.js `_operatorAct`/`_operatorResync`, in the same order, where
        # the stage has the concept. The stage's phase is `spawned` (arm and end clear it) and its link is
        # `connected`. It has no rejoin reconcile, no restart evidence protocol and no try-out lock, so those are absent.
        # Maint review 2026-09-17: the predicates now come from `_STAND_DOWN`, whose order IS this order; only the
        # messages are local, exactly as in engine.js.
        blocked = self._stand_down(("spawned", "ble", "alive", "stunned"))
        why = {"spawned": "the T-0 spawn has not run", "ble": "gun link down (RELINK first)",
               "alive": "the player is down", "stunned": "stunned"}.get(blocked or "")
        if why:
            self._log(f"operator resync ignored -- {why}", "warn")
            return
        if self._operator_resync_pending is not None:
            self._log("operator resync ignored -- already waiting for the gun", "info")
            return
        # F287: the operator is here because the gun is suspect. Probe it with `$LIFE` alone, then leave
        # the whole re-arm burst pending until this probe's `$HP` says the gun is alive. No answer and
        # `$HP,0` both mean no blind write.
        expected_probe = self._probe_seq + 1
        pending = self._operator_resync_pending = {"probe": expected_probe, "queued_at": self.now(),
                                                   "started_at": None, "asked_at": None, "answer": None,
                                                   "life": self._life_queued}
        self._cure = None; self.cure = None   # the operator's explicit read owns this probe/reply window
        self._poll_at = self.now()
        self._probed_life = self._life    # this is also this life's read-back; do not ask again on timeout
        await self._ask_gun("operator resync: read the gun first", owner="operator")
        if self._operator_resync_pending is not pending:
            return
        pending["asked_at"] = self.now()       # answer clock starts after the serialized write completes
        self._query_at = pending["asked_at"]
        self._probe_seen = {}
        if pending["answer"] is not None:
            self._operator_resync_answer("HP", pending["answer"], solicited=True)

    async def _operator_resync_write(self, pending: dict) -> None:
        if pending["life"] != self._life_queued or self._stand_down(("spawned", "ble", "alive", "stunned")):   # a queued new life too
            self._log("operator resync stopped -- the game moved on before the gun answer could be used", "info")
            return
        tid = self._live_tid()
        ammo = self._acct_wrote_rows([f"$AMMO,{slot},{mag},{res},1,*" for slot, (mag, res) in self._live_ammo().items()])   # bug 3a
        bmap = next((f for f in self.bundle.get("revive") or [] if f.startswith("$BMAP,0,0")), "$BMAP,0,0,,,,,*")
        # Mirror engine.js: a timed respawn's weapon delay owns the trigger until `_trigger_live` fires.
        # Re-sending the live map here would let the player shoot early.
        trigger = [] if self._trigger_pending is not None else [bmap]
        self._hold_accuracy_writes("operator resync")   # A47 (engine.js `_operatorResync`), stamped when the write is queued
        gset = self._head_gset()   # F645 (engine.js `_operatorResyncWrite`)
        await self._write_ammo(([gset] if gset else []) + ([f"$TID,{tid},*"] if tid is not None else []) + ammo + trigger,
                               "operator resync")
        if self._protects_spawn():
            if self._arm_pending is None:
                self._sir_live = False   # engine.js: the resync always re-sends the table (a reboot empties it, F11)
                self._arm_pending = self._repair_arm()
                self._arm_life("operator resync")
        else:
            await self.write(self._pick_table("sir_pool"), "operator resync: hit audio")

    def _operator_resync_answer(self, kind: str, tokens: list[str] | None = None, solicited: bool = False) -> None:
        pending = self._operator_resync_pending
        if pending is None or kind != "HP" or pending["probe"] != self._probe_seq:
            return
        if pending["asked_at"] is None:
            if pending["started_at"] is not None:
                pending["answer"] = tokens
            return
        if self.now() - pending["asked_at"] > self.QUERY_REPLY_S:
            self._operator_resync_tick(self.now())
            return
        self._operator_resync_pending = None
        answer_hp = (_tok_int(tokens, 1) if tokens is not None else self.hp) or 0
        if not self.alive or answer_hp <= 0:
            self._log("operator resync stopped -- the gun answered dead; no re-arm burst sent", "warn")
            return
        self._spawn_task(self._operator_resync_write(pending))

    def _operator_resync_tick(self, now: float) -> None:
        pending = self._operator_resync_pending
        if pending is None:
            return
        if pending["asked_at"] is None:
            if now - pending["queued_at"] <= self.OPERATOR_PROBE_WRITE_S:
                return
            self._operator_resync_pending = None
            self._log("operator resync stopped -- probe write did not finish; no re-arm burst sent", "warn")
            return
        if now - pending["asked_at"] <= self.QUERY_REPLY_S:
            return
        self._operator_resync_pending = None
        self._log("operator resync stopped -- no answer from the gun; no re-arm burst sent", "warn")

    def _after_spawn(self, keep_poison: bool = False) -> None:
        self.spawned = True; self.alive = True
        # F264 (engine.js `_lifeSeq`): "once per life" reads `self._life` below, which the gun-take
        # generation counter already bumps once per `_after_spawn()` call -- the same "which life is this"
        # concept that field already existed for. Do not ALSO bump it here: `_gun_take` bumps it again a
        # few lines down, and a second increment here would count two per life instead of one.
        self.hp = self.max_hp; self.armor = self.max_armor   # engine.js `_spawn`/`_revive`
        if not self._shield_fill_at:
            self.shield = 0   # no fill: `$SPAWN` leaves the pool at 0 (a filled life was zeroed before its write, F348)
        self._hurt_fired = False
        self._pending_hurt_write = False   # engine.js `_armLife`/`_writeLife`: a new life owes no alert from the last one
        self._shot_due_at = None; self._no_fire_pulls = 0; self._dry_pulls = 0   # F208: a fresh life owes no shots; the RELOAD nag: and it starts loaded, so no dry spell is running
        # F493 r2 (engine.js `_lifeBurstSent`): `_spawn_at` stays at the QUEUE time (`spawn`/`revive` stamp it), as the
        # engine's `_spawnAt` does, so the B5 settle window keeps its recorded behaviour; the read-back's own clock moves
        # to the send only for a burst held past SPAWN_PROBE_S (`_burst_reached`, `_spawn_probe_tick`).
        # S29 (engine.js): a fresh life starts at shield 0 without the shield having BROKEN, so no heartbeat
        # and no refill in flight; the delay runs from here, so a life's first fill lands SHIELD_REGEN_DELAY_S
        # in and never inside the spawn write.
        self._shield_regen = None; self._shield_down = False; self._shield_loop_at = 0.0
        self._shield_gave_up = False; self._shield_quiet_at = self.now()
        self.active_slot = 0    # engine.js: a spawn/revive puts the gun back on slot 0 (the recoil model was armed for it at the queue). Both ammo maps were reset (stun snapshot, polish 2026-09-11) by `_forget_counts` before the burst (bug 3 r1 M2)
        self.heat_by_slot = {}; self._heat_at = {}; self._vent_lock = None    # engine.js `_afterSpawn`/`_revive`: a fresh life starts cool
        # engine.js `_afterSpawn`/`_revive` clear all THREE: a takeover from the last life, the verdict it
        # left behind, and any button still down. Clearing only `reloading` left the previous life's
        # `reload_outcome` on the page to be read as this life's (polish review 2026-09-12).
        self.reloading = None; self.reload_outcome = None; self.held = {}; self._button_up = {}; self.switching = None; self._bind_due = None
        if not keep_poison:   # F438 polish r1 (engine.js `_revive` `selfHit`): a self-hit revive is the same life
            self._poison_clear("new life")          # S16: a stack never survives a life (engine.js `_spawn`/`_revive`)
            self._smoke_clear("new life"); self.gun_acc = None; self._acc_zero_at = None; self._smoke_hir_at = None   # S53
            self._dot_kill = None; self._dot_echo = None
        self._gun_band = None; self._gun_taken = False
        # A16 §3.1/§5: a fresh life starts with no readout -- any hold from the last life is dead the
        # moment `_gun_taken` drops False (mirrors engine.js `_gunTake`'s reset).
        self._readout_frame = None; self._readout_last_write_at = None; self._readout_last_pool = None
        self._readout_gen += 1
        # A16.3: seed every configured pool's level from where it ACTUALLY starts this life -- shield
        # starts at 0 (just above), not max, so defaulting it to "level 6" on its first paint would read
        # a shield pickup as a DROP from full instead of the GAIN it is. Bumping `_level_gen` here stops
        # any animation/blink still running from the life that just ended (Node rules: cancel on revive).
        self._level_current = None; self._level_partial = False
        self._level_gen += 1
        self._level_last_start = None                  # a fresh life starts its own rapid-retrigger clock
        readout = (self.bundle.get("gun") or {}).get("readout") or {}
        self._level_state = {}
        for p in readout.get("pools") or []:
            lv = p.get("levels")
            if isinstance(lv, list) and len(lv) == 7:
                self._level_state[p["pool"]] = self._level_for(p, p["pool"])
        self._life = self._life_queued   # the queued life is live now (a burst a death cancelled skips its number, as on the phone)
        g = self.bundle.get("gun")
        if g and g.get("take"):
            br = self._burst_reached
            sent_ago = max(0.0, self.now() - br["at"]) if br is not None and br["life"] == self._life else 0.0
            self._spawn_task(self._gun_take(self._life, g, sent_ago))

    def _gun_blank_on_death(self) -> None:
        """F113 (engine.js `_gunBlankOnDeath`) -- blank the gun strip at death, overturning A16 §5's "no gun
        write here". A fast kill lands death mid-animation, A16.3 cancels the animation, nothing is written
        after it, and the strip froze at a partial pool level for the WHOLE death ("it took down to 1 led of
        purple and then dead. while dead it stayed at 1 purple"). One frame, the same `gun.blank` every life
        already opens with. Nothing is written to the HEADSET, so the firmware's own out-flash still runs and
        the rule that `$HLED,,6` is never sent in play is untouched. A bundle with no `gun` table (in_play
        "native") never took the strip, so it does not turn it off either."""
        g = self.bundle.get("gun") or {}
        if not g.get("blank"):
            return
        self._gun_taken = False
        self._gun_band = None
        self._spawn_task(self.write([g["blank"]], "gun blank (down)", gap_ms=0))

    async def _gun_take(self, life: int, g: dict, sent_ago: float = 0.0) -> None:
        """A11.7: blank + paint `after_spawn_s` after $SPAWN -- inside the burst it does not take (ladder 2026-09-04).
        Scheduled by `_after_spawn`, which runs once the burst's write RETURNS; `sent_ago` moves the timer back to the send,
        as engine.js 0e28ddbd times `_gunTake` from a queued burst's send."""
        lg = self._light_gen
        # `sent_ago`: how long the burst has been on the wire when `_after_spawn` runs; the take is timed from its SEND,
        # as engine.js `_gunTake` is (0e28ddbd), not from the end of the write
        await self.sleep(max(0.0, float(g.get("after_spawn_s", 2.5)) - sent_ago))
        if life != getattr(self, "_life", 0) or not self.alive or self._light_gen != lg:
            return                                   # died, respawned again or torn down before the timer
        await self.write(list(g["take"]), f"gun take (+{g.get('after_spawn_s', 2.5)} s after spawn)", gap_ms=60)
        self._gun_taken = True
        self._gun_band = g["rest"]
        self._readout_frame = g.get("rest")           # A16 §5: the strip now shows `rest` -- dark until a pool change paints a band

    async def game_end(self, outcome: str = "game_over") -> dict:
        """What the phone does at the whistle: the game_over / victory cue (+ its burst), then the end frames.
        Walkthrough 2026-09-04: the END step wrote only the teardown and was failed for having no sound."""
        self._event_now(outcome if outcome in ("game_over", "victory", "survivors_win") else "game_over")
        await self.sleep(1.2)
        return await self.end()

    async def end(self) -> dict:
        self._cancel_pending_play_writes()
        # engine.js `_endLocal` is synchronous: the model, the life and any swap end in the same call that queues the
        # teardown, so no recoil write (nor a swap that would re-arm one) can land while the end frames go out
        self._recoil = None; self._smoke_clear("match end")
        self.spawned = False; self.alive = False; self.switching = None; self._bind_due = None
        await self.write(self.bundle["end"], "end")
        self._arm_pending = None; self._trigger_pending = None   # F209: never arm an ended gun
        self.spawned = False; self.alive = False; self.stunned = None; self.poison = None; self._mag_query = None   # F15/S16: the end frames own the gun now (F542: and no query callback outlives the match)
        self.reloading = None; self.reload_outcome = None; self.held = {}; self._button_up = {}; self.switching = None; self._bind_due = None   # engine.js `_endLocal`: the whole takeover goes with the match
        self._recoil = None                        # S42 (engine.js `_endLocal`): no more life to drive accuracy for
        self._moment = ("match_over", self.now())  # engine.js `_endLocal`
        self._ann.clear(); self._gun_audio.clear()   # engine.js `_endLocal`: no queued pool line, nor the old audio model
        self._light_gen += 1
        self._level_gen += 1                       # Node rules: cancel everything on end
        self._pending_hurt_write = False            # review 2026-09-19: a queued low-health alert must not survive match end
        return self.state()

    async def panic(self) -> dict:
        self._cancel_pending_play_writes()
        self._recoil = None; self._smoke_clear("panic")   # as `end`: no accuracy write behind the panic frames
        self.spawned = False; self.alive = False; self.switching = None; self._bind_due = None
        await self.write(self.bundle["panic"], "PANIC")
        self._arm_pending = None; self._trigger_pending = None   # F209
        self.spawned = False; self.alive = False; self.stunned = None; self.poison = None; self._mag_query = None   # S16: no life left to tick
        self.reloading = None; self.reload_outcome = None; self.held = {}; self._button_up = {}; self.switching = None; self._bind_due = None
        self._level_gen += 1                       # Node rules: cancel everything on panic
        self._ann.clear(); self._gun_audio.clear()   # engine.js `control` panic
        self._light_gen += 1
        self._pending_hurt_write = False            # review 2026-09-19: a queued low-health alert must not survive panic teardown
        self._log("⚠ the gun now has NO $SIR table: re-ARM before it can be hit (F11)", "warn")
        return self.state()

    # ---- events (A11) -------------------------------------------------------------------------------
    def event(self, kind: str, sound: bool = True) -> dict:
        """Play cues[kind] + leds[kind] like engine.js `_event`: the LED burst is gated to one per second,
        a static $HLED step is skipped while down and yields to a newer headset sequence. `sound=False` =
        the lights only (revive already wrote the spawn line, A15.2).

        ⚠ Returns `self.state()` because the HTTP layer wants it — and `state()` is EXPENSIVE (measured
        527-658 ms on hardware 2026-09-07: it rebuilds the bundle view, the walkthrough plan and the
        sound-catalog descriptions). `_on_pools` calls this synchronously on every hit, so that cost sat
        directly between the gun reporting a hit and us painting the pool readout — the whole ~600 ms
        "LED lag" Tony saw at the bench, with nothing to do with BLE, the emitter or the firmware (which
        reports a hit in ~150 ms). Internal callers must use `_event_now()`, which does the work and
        returns nothing; only the HTTP action pays for the state build.
        """
        self._event_now(kind, sound)
        return self.state()

    def _event_now(self, kind: str, sound: bool = True, pick: tuple | None = None) -> None:
        """`event()` without the state build: the path every in-game reaction uses (see the warning there). `pick`:
        the take an announcer item chose when it was queued (engine.js `_event(kind, pick)`)."""
        cues = self.bundle.get("cues", {})
        cue, tag = pick if pick is not None else (self._pick_cue(kind) if sound else (None, ""))
        self._last_event_cue = cue   # the take actually played, for a caller that times it (`_poison_cue`)
        if cue:
            self._spawn_task(self.write([cue], f"event cue {kind}{tag}", gap_ms=0))
        elif kind in cues and sound and pick is None:
            self._log(f"event {kind}: sound muted (\"\")", "info")
        seq = (self.bundle.get("leds") or {}).get(kind) or []
        if not seq:
            if not cue and kind not in cues:
                self._log(f"event {kind}: nothing configured in this profile", "warn")
            return
        t = self.now()
        if self._last_event_led is not None and t - self._last_event_led < EVENT_MIN_GAP_S:
            self._log(f"event {kind}: LED burst dropped (another inside 1 s)", "info")
            return
        self._last_event_led = t
        steps = [s for s in seq if not (str(s[0]).startswith("$HLED") and not self.alive)]
        self._spawn_task(self._event_leds(steps, kind))

    async def _event_leds(self, steps: list, kind: str) -> None:
        await self._seq(steps, f"event led {kind}")
        g = self.bundle.get("gun")
        if g and g.get("in_play") == "health" and self.alive and getattr(self, "_gun_taken", False):
            r = self._gun_rest()
            if r:
                self._gun_band = r
                await self.write([r], f"gun health after {kind}", gap_ms=0)

    def kill(self, medals: list[str] | None = None) -> dict:
        """What the shooter's phone plays on MC's kill feedback: $SFLASH, then the medal stack (or the kill line)."""
        cues = self.bundle.get("cues", {})
        medals = [m for m in (medals or []) if cues.get(m)]
        frames: list = [[SFLASH, 0.12]]
        tag = ""
        if medals:
            for i, m in enumerate(medals):
                frames.append([cues[m], MEDAL_GAP_S if i < len(medals) - 1 else 0])
        else:
            fr, tag = self._pick_cue("kill")                    # A15: one of the kill confirms + taunts, at random
            if fr:
                frames.append([fr, 0])
        self._spawn_task(self._seq(frames, "kill" + (" + " + "+".join(medals) if medals else tag)))
        self._moment = ("kill", self.now())        # engine.js: the kill moment owns the HUD slot (gates a pool rise for RARE_GUARD_S)
        top = medals[0] if medals else "kill"
        seq = (self.bundle.get("leds") or {}).get(top) or []
        if seq:
            self._spawn_task(self._seq(list(seq), f"lights {top}"))   # A11.8: the small-LED flash (+ burst) for the top medal
        return self.state()

    def _role_seq(self, name: str, tid: int | None) -> list | None:
        """A16 §3.3: the frames for one held role. `carrier`/`vip`/`beacon`/`extracted` are flat (a
        single sequence, no tid needed -- carrier is WHITE now, never the flag's team colour, finding
        #11); `infected` is keyed by tid, the one role whose colour is a team fact. Falls back to the
        pre-A16 `headset.carrier` table (`carrier` only) when this bundle predates `headset.role`."""
        hs = self.bundle.get("headset") or {}
        role = hs.get("role")
        if role:
            entry = role.get(name)
            return entry.get(str(tid)) if isinstance(entry, dict) else entry
        if name == "carrier":
            return (hs.get("carrier") or {}).get(str(tid)) if tid is not None else None
        return None

    def headset(self, name: str, tid: int | None = None) -> dict:
        hs = self.bundle.get("headset") or {}
        if not hs:
            self._log("headset: LEDs are off in this profile (blackout) -- nothing to paint", "warn")
            return self.state()
        if name in _pres.ROLE_STATES:
            t = int(tid) if tid is not None else (self.enemy_tid() if name in ("carrier", "infected") else None)
            seq = self._role_seq(name, t)
            if seq:
                self._active_role = (name, t)
                if name == "carrier":
                    self.carrying = t             # kept for state()'s "carrying" display + older callers
        elif name in ("carrier_off", "role_off"):
            self.carrying = None; self._active_role = None
            seq = [[hs["rest"], 0]]
        elif name == "rest":
            seq = [[hs["rest"], 0]]
        else:
            seq = hs.get(name)
        if not seq:
            self._log(f"headset {name}: not configured in this profile", "warn")
            return self.state()
        self._headset(seq, f"headset {name}")
        return self.state()

    def _headset_flash(self, seq: list, why: str) -> None:
        """engine.js `_headsetFlash`: a hit flash (or the role blink after a hit) inside EVENT_MIN_GAP_S of the last one is dropped."""
        now = self.now()
        if self._last_headset_flash_at is not None and now - self._last_headset_flash_at < EVENT_MIN_GAP_S:
            return
        self._last_headset_flash_at = now
        self._headset(seq, why)

    HEADSET_DELAY_S = 1.0   # engine.js `_headsetDelayed` default `delayMs = 1000`

    def _headset_delayed(self, seq: list, why: str, delay_s: float = HEADSET_DELAY_S, life: int | None = None) -> None:
        """engine.js `_headsetDelayed`: paint `seq` `delay_s` from now, unless a teardown (`_light_gen`) or a death came first.
        `life`: the life this paint is for (engine.js 0e28ddbd checks `_lifeSeq` when it writes): a second respawn inside
        the delay is a new life with its own paint. The stage's `_life` moves in `_after_spawn`, after the burst, so a
        caller passes the queue-time life (`_life_queued`, engine.js `_lifeSeq`), which the burst write does not wait for."""
        if not seq:
            return
        lg, due = self._light_gen, self.now() + delay_s

        async def later() -> None:
            await self.sleep(delay_s)
            # The phone queued its burst BEFORE this timer, so the burst is ahead on the link unless it is still held when
            # the timer is really due (behind the death scream). The stage awaits that burst instead of queueing it, so on
            # a clock the injected `sleep` has not moved (an instant test sleep) let the queued burst go first.
            for _ in range(200):
                if self._life_burst is None or self.now() >= due:
                    break
                await asyncio.sleep(0)
            if self._light_gen == lg and self.alive and (life is None or self._life_queued == life):
                self._headset(seq, why)
        self._spawn_task(later())

    def _headset(self, seq: list, why: str) -> None:
        if not seq:
            return
        if self.spawned:
            self._last_team_repaint_at = self.now()   # engine.js `_headset`: whoever painted last owns the strip, so the 5 s repaint is only a backstop
        self._hs_gen += 1
        self._spawn_task(self._seq(seq, why, headset=True))

    async def raw(self, frames: list[str], delay_s: float = 0.0, confirm: bool = False) -> dict:
        """Bench escape hatch: write known-safe frames (protocol.KNOWN_SAFE_COMMANDS) after an optional delay, so a
        timing / ordering hypothesis can be tried on the gun without recompiling. Unknown commands are refused
        unless `confirm` is true -- the same explicit-confirm rule as the MCP server (CLAUDE.md), and the write is
        logged as UNKNOWN so the experiment log can quote it."""
        from .. import protocol
        frames = [f.strip() for f in (frames or []) if f and f.strip()]
        bad = [f for f in frames if not protocol.is_known_safe(f)]
        if bad and not confirm:
            raise ValueError(f"not on the known-safe list: {bad} (pass confirm=true to send anyway)")
        for f in bad:
            self._log(f"UNKNOWN command sent on explicit confirm: {f}", "warn")
        if delay_s:
            await self.sleep(float(delay_s))
        await self.write(frames, f"raw{f' +{delay_s}s' if delay_s else ''}", gap_ms=60, exact=True)   # F206: no auto $TID here
        return self.state()

    # ---- IR ---------------------------------------------------------------------------------------
    def set_emitter(self, port: str | None) -> dict:
        """Attach (or swap) the ESP32 emitter at runtime; PINGs it so a wrong port is caught before a bench
        step reads 'no ack' as 'the gun ignored the shot' (2026-09-04: auto-detect picked COM3, the emitter
        was on COM8, and three walkthrough steps failed for nothing)."""
        if self.bridge is not None:
            try:
                self.bridge.close()
            except Exception:
                pass
            self.bridge = None
        if not port:
            self._log("emitter detached", "info")
            return self.state()
        from ..irbridge import IRBridge
        br = IRBridge(None if port == "auto" else port)
        ok = br.ping()
        if not ok:
            br.close()
            self._log(f"{br.port} did not answer PING -- not the emitter (or its firmware is not ir_emit). Ports: {self.serial_ports()}", "warn")
            raise ValueError(f"{br.port} did not answer PING; pick another port")
        self.bridge = br
        self._log(f"emitter on {br.port}: PONG", "ok")
        return self.state()

    @staticmethod
    def serial_ports() -> list[dict]:
        try:
            import serial.tools.list_ports as lp
            return [{"device": p.device, "desc": p.description} for p in lp.comports()]
        except Exception:
            return []

    async def ir(self, kind: str, team: int | None = None, damage: int | None = None, repeat: int = 1) -> dict:
        # a beacon/station/hill word carries the OWNER's team, not a shooter's, so it defaults to ours
        # ("we hold it" / "we just took it"); the operator passes `team` for a neutral or enemy-held point.
        t = int(team) if team is not None else (self.profile["tid"] if kind in OWNER_TEAM_IR_KINDS else self.enemy_tid())
        words = ir_words(kind, t, damage)
        for w in words:
            self._log(f"IR {kind} team {t}: {w}", "ir")
            if self.bridge is not None:
                ack = await asyncio.get_event_loop().run_in_executor(None, self.bridge.emit, w, int(repeat))
                self._log(f"emitter: {ack or 'no ack'}", "ir")
            elif hasattr(self.mgr, "inject_hit") and self.connected and kind in ("shot", "kill"):
                n = 1 if kind == "shot" else 30
                for _ in range(n):            # the fake tagger takes 25 per hit; a kill is "until dead"
                    self.mgr.inject_hit(self.alias, t)
            elif hasattr(self.mgr, "inject_hit") and self.connected and kind == "emp":
                # F15 on the fake: the EMP registers through the `<8,0>` row, which is fn 24 (a STATUS row) when
                # config.stun is on -- `$HIR` fires and NO `$HP` follows. The fake gun knows nothing of $SIR
                # functions, so the report is placed on its session as the gun would send it.
                self.mgr.sessions[self.alias].record("rx", f"$HIR,0,8,42,{t},15,0,0,*")
            else:
                self._log("no emitter attached (--ir PORT) -- word logged only", "warn")
            if len(words) > 1:
                await self.sleep(0.15)
        return self.state()

    # ---- what the gun says back ---------------------------------------------------------------------
    def _on_frame(self, ev) -> None:
        """The INSTANT path: `ble.ConnectionManager.connect(on_frame=...)` calls this the moment a BLE
        notification decodes a NEW rx frame -- like `app/src/engine.js` reacting to a notification, not
        on our next poll tick. `ev` duck-types `protocol.BufferedEvent` (`.direction`, `.seq`, `.raw`);
        the fake manager used by the tests has no notifications, so this is never called there and
        poll() alone drives it (see `_reacted_seq` below). Runs synchronously inside the BLE backend's
        notify callback, so it must never block -- `_on_rx` only ever spawns tasks (A11 events, pain,
        headset), it never awaits."""
        if getattr(ev, "direction", None) != "rx":
            return
        seq = int(getattr(ev, "seq", 0))
        if seq <= self._reacted_seq:
            return
        self._reacted_seq = seq
        raw = ev.raw
        self.tele["last_rx"] = raw
        self._log(raw, "rx")
        self._on_rx(raw)

    def poll(self) -> list[str]:
        """Drain new rx frames; with auto-react on, play the victim-side overlay the phone would.

        Reconciler/fallback for whatever the instant `_on_frame` callback did not see -- the fake gun
        (no notifications) is driven by this alone; on a real link it mainly just advances the fetch
        cursor, since `_reacted_seq` (bumped by `_on_frame` the moment a frame lands) makes every rx
        frame it already reacted to a no-op here, so nothing is ever handled twice."""
        if not self.connected:
            return []
        is_up = getattr(self.mgr, "is_connected", None)
        link_up = is_up is None or is_up(self.alias)   # F542 review: a dropped link books no late query timeout below
        if link_up:
            self._expire_magazine_query(self.now())     # F542 (engine.js tick()): an unanswered `$QUERY` books its timeout first
        self._recoil_poll_tick()                   # S42 (engine.js tick()): BEFORE the reload and swap ticks, as on the phone
        if not link_up:
            self.connected = False
            self._level_gen += 1                   # Node rules: cancel everything on a BLE drop
            self._pending_hurt_write = False       # ...the held low-health line too (engine.js `_lightGen` on a drop)
            self._ann.clear(); self._gun_audio.clear()   # engine.js `onBleDropped`: no announcer line, no audio model
            self._light_gen += 1
            self._gun_lever = None; self._bmap_sent = None
            self._end_reload("dropped")            # engine.js `onBleDropped`: no link, no ammo echo -- the takeover would be fiction
            self.switching = None; self._bind_due = None; self.held = {}; self._button_up = {}   # `_on_button` keeps the FIRST edge, so a press whose release never arrived would read as held forever
            self._hill_reset()                     # …and the hill with it: this path RETURNS, so no expiry would run
            self._cure = None; self._query_at = 0.0; self._mag_query = None; self._operator_resync_pending = None   # F264/F287: no link, no answer -- an ask in flight can never resolve
            self._log("the gun dropped the BLE link -- press CONNECT (or any write reconnects)", "warn")
            return []
        try:
            ev = self.mgr.get_events(self.alias, since_seq=self._last_seq)
        except Exception as e:
            self._log(f"link lost: {e}", "warn"); self.connected = False
            self._gun_lever = None; self._bmap_sent = None
            self._end_reload("dropped")            # same drop, discovered a different way: same takeover verdict
            self.switching = None; self._bind_due = None; self.held = {}; self._button_up = {}
            self._hill_reset()
            self._cure = None; self._query_at = 0.0; self._mag_query = None; self._operator_resync_pending = None   # F264/F287: same drop, discovered a different way
            return []
        events = ev.get("events", [])
        # advance past everything we were handed; the fake manager has no last_seq, so take it from the events
        self._last_seq = max([self._last_seq, ev.get("last_seq") or 0] + [int(e.get("seq", 0)) for e in events])
        seen: list[str] = []
        for e in events:
            if e.get("direction") != "rx":
                continue
            raw = e.get("raw", "")
            seen.append(raw)
            seq = int(e.get("seq", 0))
            if seq <= self._reacted_seq:
                continue                      # the instant callback already reacted to this one
            self._reacted_seq = seq
            self.tele["last_rx"] = raw
            self._log(raw, "rx")
            self._on_rx(raw)
        # ammo.js `reloadTick(now)` and `switchTick(now)` run from the tick. Codex pass 2026-11-07: AFTER the
        # drain, because the phone handles each frame as it lands, before its next tick (a round or a press in this drain
        # holds the soft reload's `$AMMO`), and never on a drop: `onBleDropped` ends the takeover and cancels the swap first.
        self._reload_tick()
        self._switch_tick()
        self._vent_flush()
        self._bind_tick(self.now())
        # ⚠ OUTSIDE the loop on purpose: this is the phone's `tick()` work and it must run on an EMPTY drain
        # too, or presence never expires (a player who walks off the hill sees no more frames at all, which is
        # exactly the case the expiry exists for).
        #
        # ⚠ GRANULARITY: `poll()` is NOT the phone's own ~250 ms `tick()`; whatever cadence its caller uses
        # becomes this tick's real resolution. The caller is `stage/server.py`'s `poller()` at
        # `create_app(poll_s=0.2)` -- 200 ms, comfortably under HILL_TICK_S, so the 3 s cadence the operator
        # hears is the engine's rule and not the harness's period. If that default ever rises above
        # HILL_TICK_S the cadence silently stretches and a bench cadence check would be measuring the poller;
        # `test_the_stages_poller_is_faster_than_the_hill_tick_it_has_to_carry` fails if it does. The hill
        # TESTS drive `self.now` explicitly instead of leaning on any interval at all.
        #
        # The two paths above it return EARLIER than this, and neither can leave a hill unexpired: with no
        # link no beacon can have arrived, and a drop clears the state outright (`_hill_reset`).
        now = self.now()
        # F493 (engine.js tick()): a burst still queued holds both; past the cap it lets go, and they run from then
        if self._life_burst is not None and not self._life_burst["sent"] and not self._life_burst_waiting(now):
            self._life_burst_sent(self._life_burst, f"not sent in {self.LIFE_BURST_HOLD_MAX_S:g} s", capped=True)
        burst_queued = self._life_burst_waiting(now)
        if self._arm_pending is not None and not burst_queued and now - self._arm_pending["at"] >= self._arm_pending["until"]:
            self._arm_life("cap" if self._arm_pending["shot_ends"] else "protection over")   # F209 (engine.js tick()): only reached with the link up
        if self._trigger_pending is not None and not burst_queued and now >= self._trigger_pending["due"]:
            self._trigger_live("weapon delay over")   # 2026-09-19 (engine.js tick())
        self._no_fire_tick(now)                  # F208 (engine.js tick())
        self._operator_resync_tick(now)          # F287: timeout means no blind burst
        self._cure_tick(now)                     # F264: and once no_fire is concluded, ASK the gun, then act on the answer
        self._poll_tick(now)                     # F264: ...and ask it every QUERY_POLL_S anyway, so nobody has to pull a dead trigger first
        self._spawn_probe_tick(now)              # F264: ...and once a life, read back the biggest write of that life
        self._pool_repair_tick(now)              # F341: ...and when the pools it read back are wrong, repair them and read again
        # F480, B5 re-examine (engine.js `tick()`): a zero the settle window held is still on the wire once the window is
        # over, so it is a death now. Without this a real lethal hit with no latch (a grenade, a lost `$HIR`) inside the
        # window would leave a player at 0 HP and alive for the rest of the life.
        if self.auto_react and self.spawned and self.hp == 0 and self.alive and not self._death_pending(reexamine=True):
            self._death(False)
        if self.stunned and now >= self.stunned["until"]:
            self._stun_restore("expired")        # F15: the stun timer -- restore the LIVE counts (engine.js tick())
        self._poison_tick(now)                   # S16: the poison tick clock (engine.js tick())
        if self.smoke and self._now_ms() >= self.smoke["until"]:
            self._smoke_clear("expired")         # S53: the gun's own ~6 s timer has given accuracy back
        self._team_repaint_tick(now)             # F68 (engine.js tick()): a periodic repaint that survives a miss the wire never reports
        self._shield_tick(now)                   # S29 (engine.js tick()): shield recharge
        self._audio_sync()
        self._ann.tick(self._now_ms())           # F478 (engine.js tick()): the next queued pool line, once the gun is free
        self._stations_tick(now)                 # K1: the scanner's callback (an advertising station is heard again)
        self._hill_tick(now)
        return seen

    @property
    def shield_regen_on(self) -> bool:
        """engine.js `shieldRegenOn` (S45): does THIS game recharge shields? The game's armour is 0, so the
        shield IS the buffer -- a mirror of `compile.is_shields_preset`, reading the GAME's `health.max_armor`
        and never a per-player override. It is the opt-in because every compiled head arms a `$PSET` t5 of 70
        whether the game wants shields or not, so keying on the ceiling alone would refill every match."""
        return int((self.config.get("health") or {}).get("max_armor") or 0) == 0 and self.max_shield > 0

    def _shield_tick(self, now: float) -> None:
        """engine.js `_shieldTick` (S29): the break cue, heartbeat and recharge timing. SHIELD_REGEN_DELAY_S of no damage starts a refill
        (`shield_charging`, once), `$LIFE` grants land every SHIELD_REGEN_STEP_S until the gun says the pool is
        full, and that frame says `shield_online`. Any damage restarts the clock (`_on_pools`)."""
        if not self.shield_regen_on:
            return
        if self._stand_down(("spawned", "ble", "alive", "stunned")):
            # ⚠ Restamping the quiet clock is what makes "abandoned, not paused" TRUE (polish review
            # 2026-09-18). Clearing `_shield_regen` alone put the next tick straight back at the top with
            # the delay long since served, so the refill resumed at once and said `shield_charging` a
            # SECOND time for one refill. Only an abandoned refill restamps: a stand-down that interrupts
            # the WAIT must not keep pushing the clock out.
            if self._shield_regen:
                self._shield_quiet_at = now
            self._shield_regen = None
            return
        if self.shield >= self.max_shield:
            self._shield_regen = None            # nothing to do; the charged edge is `_on_pools`'
            return
        # The heartbeat runs while the shield is gone and the refill is not due yet. Asked BEFORE the refill
        # starts and answered here rather than at the top, because a heartbeat written in the same tick as
        # `shield_charging` is exactly "it stops when the recharge starts", broken.
        if self._shield_gave_up or now - self._shield_quiet_at < SHIELD_REGEN_DELAY_S:
            # ⚠ `_shield_down` says the shield BROKE this life, which is the right latch for the break cue
            # and the wrong one for the heartbeat: a hit that abandons a refill half way up leaves 40 of 70
            # on the pool, and the gun went on saying the shield was gone. The heartbeat follows the POOL.
            # And a refill that GAVE UP is one nothing can fix, so replaying N74 for the rest of the life
            # is noise (polish review 2026-09-18).
            # F478 (engine.js `_shieldTick`, docs/announcer.md): a beat that would still be sounding when the refill
            # starts is not begun, so "Shields charging" finds the gun free.
            period = self._shield_loop_period()
            if (self._shield_down and self.shield == 0 and not self._shield_gave_up and not self._shield_regen
                    and not (period > 0 and now + period > self._shield_quiet_at + SHIELD_REGEN_DELAY_S)):
                self._shield_loop_tick(now)
            return
        if not self._shield_regen:
            step = self._shield_regen_step()
            self._shield_regen = {"started_at": now, "next_at": now, "grants": 0, "from": self.shield, "step": step}
            self._log(f"shield recharge: {self.shield}/{self.max_shield} after "
                      f"{now - self._shield_quiet_at:.1f}s without damage", "info")
            # C4 (engine.js `_shieldTick`): say it only when the refill takes longer than SHIELD_CHARGING_MIN_MS
            refill_ms = math.ceil(max(0, self.max_shield - self.shield) / step) * round(SHIELD_REGEN_STEP_S * 1000)
            if refill_ms > SHIELD_CHARGING_MIN_MS:
                self._announce_status("shield_charging")   # F478: through the announcer, as a pool line
            else:
                self._log(f"shield recharge: {refill_ms} ms to refill, too short to announce", "info")
        r = self._shield_regen
        if now < r["next_at"]:
            return
        if r["grants"] >= SHIELD_REGEN_GRANTS + SHIELD_REGEN_MAX_GRANTS_SLACK:
            # A full pool's worth of grants and the gun still does not report full: stop rather than write at
            # it forever. Either the echoes are lost, or the ceiling is not what the head said.
            # `_shield_gave_up` is what makes it STICK: clearing `_shield_regen` alone put the next tick
            # back at the top with the delay long since served and a fresh counter, so the cap counted to ten
            # and started again forever. A hit or a new life restamps the quiet clock and earns another go.
            self._shield_regen = None
            self._shield_gave_up = True
            self._log(f"shield recharge gave up after {r['grants']} grants -- the gun still reports "
                      f"{self.shield}/{self.max_shield}", "warn")
            return
        r["grants"] += 1
        r["next_at"] = now + SHIELD_REGEN_STEP_S
        self._spawn_task(self.write([f"$LIFE,0,0,{r['step']},*"], f"shield regen grant {r['grants']}", gap_ms=0))

    def _shield_regen_step(self) -> int:
        """engine.js `_shieldRegenStep` (F349): one grant, so a full pool takes SHIELD_REGEN_GRANTS writes."""
        return max(1, math.ceil((self.max_shield or 0) / SHIELD_REGEN_GRANTS))

    def _spawn_shield_fill(self) -> list[str]:
        """engine.js `_spawnShieldFill` (F348): the pool write that makes a shields life start at full shield, one
        additive `$LIFE,0,0,<max>,*` after the burst's `$SPAWN`, clamped by the gun at `$PSET` t5. Only a shields
        game (`shield_regen_on`). A spawn read-back that follows the burst should read shield = max_shield."""
        if not SPAWN_SHIELD_FULL or not self.shield_regen_on:
            return []
        return [f"$LIFE,0,0,{self.max_shield},*"]

    def _shield_fill_pending(self, now: float) -> bool:
        """engine.js `_shieldFillPending` (X3/X6): a spawn fill went out and no `$HP` has shown the shield since
        (`_hp_fill_check`). PURE. `now` is unused: the fill has no time limit (review 2026-10-04)."""
        return bool(self._shield_fill_at)

    def _hp_fill_check(self, hp: int, armor: int, shield: int, paired: int | None) -> bool:
        """engine.js `_hpFillCheck` (F348, review 2026-10-04): True when this `$HP` answers the spawn fill, and it ends
        the fill. The fill's own echo (the shield rose, nothing says a hit landed) is taken as reported. A hit off the
        filled shield, whose fill echo was lost, is measured from the full shield: the shield rose with a word inside
        1.0 s or health or armour fell, or no pool rose and the word's magnitude fits the full shield better than the
        held one. Polish r1: "a word" is a damaging word no `$HP` has paired yet (`_unpaired_word`). A frame that shows
        neither keeps the fill pending."""
        if not self._shield_fill_at:
            return False
        word = self._unpaired_word(paired)
        mag = self._dmg_hir_mag if word else None
        full = max(self.shield, self.max_shield)
        total = hp + armor + shield
        held = max(0, self.hp + self.armor + self.shield - total)
        off = max(0, self.hp + self.armor + full - total)
        rose = shield > self.shield
        if rose:
            filled = off > 0 and (word or hp < self.hp or armor < self.armor)
        else:
            filled = (off > 0 and hp <= self.hp and armor <= self.armor and word and mag is not None
                      and abs(off - mag) < abs(held - mag))
        if not filled and not rose:
            return False
        self._shield_fill_at = 0.0
        if filled:
            self._log(f"spawn shield fill: its `$HP` was lost, so this frame is measured from the full shield ({full}), not {self.shield}", "info")
            self.shield = full
        return True

    def _shield_fill_start(self, fill: list[str]) -> None:
        """F348: before the burst goes out (engine.js sets these synchronously after queueing it): the pool is 0
        until the gun answers the fill, and the answer is recognised by `_shield_fill_at`."""
        self._shield_fill_at = self.now() if fill else 0.0
        if fill:
            self.shield = 0

    def _shield_loop_tick(self, now: float) -> None:
        """Replay the shield-down voice cue at its measured length until recharge starts."""
        fr = (self.bundle.get("cues") or {}).get("shield_loop")
        if not fr:
            return
        period = self._shield_loop_period()
        if not period > 0:
            return
        if self._shield_loop_at and now - self._shield_loop_at < period:
            return
        # C3 (engine.js `_shieldLoopTick`, F478): the heartbeat shares the gun's one FIFO, so it never starts while the gun
        # model still holds a clip or while a pool line waits in the announcer queue.
        now_ms = self._now_ms()
        if self._gun_audio.outstanding(now_ms) > 0 or self._ann.queue:
            return
        # F439 (brx1 bench 2026-10-02, UNPROVEN): no beat while the low-health line waits in its hold, while a play write
        # waits or is in flight, while dead, or before the scream ends, so a beat never plays after the death scream.
        if not self.alive or now_ms < self._scream_until_ms or self._pending_hurt_write or self._play_lock.locked() or self._play_jump_lock.locked():
            return
        self._shield_loop_at = now
        self._spawn_task(self.write([fr], "shield down heartbeat", gap_ms=0))

    def _shield_charged(self) -> None:
        """engine.js `_shieldCharged`: the pool reached its ceiling, so the refill is over and the shield is no
        longer down. The CUE is `_on_pools`' (`shield_online`) -- only the gun's own frame proves it is full."""
        if self._shield_regen:
            self._log(f"shield recharged to {self.max_shield} in "
                      f"{self.now() - self._shield_regen['started_at']:.1f}s", "info")
        self._shield_regen = None
        self._shield_down = False
        self._shield_loop_at = 0.0
        self._shield_gave_up = False

    def _on_rx(self, raw: str) -> None:
        t = _toks(raw)
        if not t:
            return
        cmd = t[0]
        now = self.now()
        self._last_gun_frame_at = now                  # F208 (engine.js `feedFrame`): any frame proves the link
        # F264 v2: the gun answered -- answered WHAT, though. A pool frame the node ASKED FOR (a `PROBE_LIFE`
        # or a `QUERY`) proves the gun is reporting its pools, so `_last_pool_at` is honest -- and it proves
        # nothing about the trigger pull that is still unanswered, so the no-fire count must survive it.
        # `$LIFE` answers with `$HP`, `$QUERY` answers with `$LCD` -- never an `$ALCD`, on either. Widen
        # `_solicited` to `$ALCD` and a shot landing inside the poll's window would read as OUR reply, and
        # the pull behind it would never be cleared.
        solicited = self._solicited(cmd)
        # EFF-3 (engine.js cdd90010): an ANSWERED `$LIFE` read IS this cadence's divergence poll, whoever asked (the
        # cure, the spawn read-back, a pool repair, the poll). A solicited `$HP` only answers `_ask_gun`; an unanswered
        # probe stamps nothing, so the poll stays due.
        if solicited and cmd == "HP":
            self._poll_at = now
        if solicited:
            self._last_pool_at = now
        elif cmd in ("HP", "LCD", "ALCD"):
            self._last_pool_at = now; self._shot_due_at = None; self._no_fire_pulls = 0   # F208: the gun answered
            # F264 v2: an UNSOLICITED pool frame is the gun reporting on its own, so a stale `no_answer`
            # (or `dead`/`alive`) verdict is retired here -- otherwise `no_answer` sits on the operator's
            # board for the rest of the match over a gun that came back, and the next real one reads as
            # the same stale chip. ⚠ POOL FRAMES ONLY: `$VOLTS` kept arriving right through both proven
            # F264 stalls, so treating it as proof would make a dead-but-chatty gun look cured.
            if self.cure is not None:
                self._log(f"cure verdict '{self.cure['verdict']}' cleared -- the gun is reporting again", "info")
                self.cure = None
        try:
            if cmd == "QUERY":
                if not raw.rstrip().endswith("*"):
                    # F264 v3 (bench 2026-09-19, two taggers v4.32): the late, UNTERMINATED status-array
                    # body is the DEAD-GUN SIGNATURE -- a dead gun holds its print loop for QUERY_BODY_S
                    # while a live gun's own body lands ~30 ms behind its $LCD. It carries no health
                    # number, so it books NOTHING; only the log line is evidence of anything, and even
                    # that is descriptive, not acted on (the cure decides dead/alive from $LIFE's $HP,
                    # never from this). Gated on the probe clock alone, not on an active cure: the body
                    # arrives past QUERY_REPLY_S, so the cure's own window (or the cure itself) may
                    # already have closed by the time this lands.
                    if self._query_at and now - self._query_at <= self.QUERY_BODY_S:
                        self._log(f"$QUERY body arrived late and unterminated ({raw!r}) -- the dead-gun "
                                  "signature (bench 2026-09-19); nothing booked", "warn")
                # else: a normal, terminated $QUERY reply. Its fields are the pool MAXIMA and the team,
                # none of which this cure reads -- the $LCD (handled elsewhere) carries the live pools and
                # the magazine. A read-back of the team belongs to a separate piece of work (transport-
                # hardening.md §6) and is not this cure's job.
            elif cmd == "HIR":
                self.tele["last_hir"] = raw
                if len(t) > 2 and t[2] != "15":
                    self._audio_hit(t[2], t[7] if len(t) > 7 else "")   # F478 (engine.js `_audioHit`): the gun's own hit sound joins its FIFO
                if len(t) > 2 and t[2] == "15":
                    # A grenade/station/hill BEACON (F70/F72), not a shot:
                    # $HIR,<sensor>,15,<ownerId=0>,<ownerTeam>,<magnitude>,0,<sub>. It rides the same $HIR as a
                    # hit but registers through the silent $SIR fn-28 row (F73) so the player feels nothing --
                    # no latch, no fact, no pool change, and it does NOT set `_last_hir_proto` either (that
                    # field is A15.3's melee tracker, read by the next pain grunt: a beacon must not disturb it).
                    #
                    # F85: the gun has several IR sensors (0-3 headset, 4 body) and ONE transmission can land on
                    # more than one of them, each reported as its own $HIR ~14 ms apart. Dedupe on IDENTITY
                    # (protocol 15 is implicit here + owner team + magnitude), never on time alone: a real
                    # capture bench-measured two DIFFERENT beacon words arriving in the SAME MILLISECOND on
                    # different sensors, and a time-only window would drop one -- silently swallowing the
                    # capture. Sensor is deliberately NOT in the key: a differing sensor is exactly what a
                    # duplicate looks like. 150 ms sits well above the 14 ms spread and well under the ~5 s
                    # beacon period, so a normal repeat of the same word is never taken for a duplicate.
                    owner_team, magnitude = _tok_int(t, 4), _tok_int(t, 5)
                    if owner_team is not None:
                        now = self.now()
                        key = f"{owner_team}:{'null' if magnitude is None else magnitude}"
                        if not (key == self._last_beacon_key and (now - self._last_beacon_at) < BEACON_DEDUPE_S):
                            self.beacon = {"owner_team": owner_team, "magnitude": magnitude,
                                           "sensor": _tok_int(t, 1), "at": now}
                            self._last_beacon_key, self._last_beacon_at = key, now
                            # Hill state + its callouts run HERE, on the frame that proves the change and in
                            # the same handler -- never on a poll, and never waiting for a second word. Inside
                            # the dedupe so one transmission heard on two sensors cannot announce or tick twice.
                            self._on_hill_beacon(owner_team, magnitude, now)
                    return
                # $HIR,<sensor>,<irProto>,<shooterId>,<shooterTeam>,<magnitude>,<crit>,<subtype>,* -- proto 13 = melee
                proto = int(t[2]) if len(t) > 2 and t[2] != "" else None
                self._last_hir_proto = proto
                self._smoke_hir(proto)   # S53/S55 (engine.js `HIR`): the Haze's fn-23 refresh, and half of a smoke landing
                # F354 (engine.js `_dmgLatch`): a word whose `$SIR` cell moves no pool or grants one (the Haze, the stun
                # EMP, a med kit) is not the damage behind the next `$HP`; only a word that CAN do damage is kept here.
                if proto is not None and _tok_int(t, 4) is not None and not self._non_damaging(proto, _tok_int(t, 7)):
                    self._dmg_hir = (proto, now, _tok_int(t, 3) or 0, self._hir_seq + 1)
                    self._dmg_hir_mag = _tok_int(t, 5)
                    if not self._own_shot({"num": _tok_int(t, 3) or 0}):
                        self._foreign_dmg_at = now
                if _tok_int(t, 4) is not None:
                    self._hir_seq += 1
                    self._hir_word = {"num": _tok_int(t, 3) or 0, "team": _tok_int(t, 4), "at": now, "seq": self._hir_seq,
                                      "no_pool": self._non_damaging(proto, _tok_int(t, 7))}
                if _tok_int(t, 4) is not None:
                    self._shield_reassert()      # 2026-09-19 (engine.js: a registered hit, shooter team parsed)
                own = _tok_int(t, 4) is not None and self._own_shot(self._hir_word)   # F438: our own word never stuns or poisons
                if len(t) > 2 and t[2] == "8" and not own:
                    if self._emp_word(8, _tok_int(t, 7)):   # the EMP perk's <8,1> throw (engine.js `_empWord`)
                        if self._emp_friendly(_tok_int(t, 4)):
                            self._log("EMP word from a teammate: ignored", "info")
                        elif self._protect_owed_ms() > 0:
                            self._log("EMP word inside spawn protection: no jam", "info")
                        else:
                            self._stun(self._emp_stun_ms() / 1000)
                    else:
                        self._stun()             # F15: an EMP word (proto 8) -- a no-op unless config.stun is on; a status row, so no $HP follows
                # S16 (engine.js `feedFrame` HIR): a readable team is a real hit word -- stamp the clock the
                # poison echo/kill windows both read, and let `_dot_spec` decide whether this protocol poisons.
                team = _tok_int(t, 4)
                if team is not None:
                    self._last_hir_at = now
                    if not own:
                        self._poison_hit(proto, _tok_int(t, 3) or 0, team)   # the RAW protocol, as engine.js `_poisonHit(parseInt(t[2]))`
            elif cmd == "ALCD" and len(t) > 4:
                self.tele["mag"], self.tele["reserve"] = int(t[1] or 0), int(t[4] or 0)
                # engine.js `feedFrame` ALCD: `am.onAmmo(+t[1] || 0, t[4] !== undefined ? +t[4] : null, t[3] || 0, heat)`
                heat = int(t[5]) if len(t) > 5 and t[5] != "" else None
                # S42 (engine.js `feedFrame` ALCD): token 2 is the live accuracy, the only answer the t4 writer's verify gets
                acc_slot = (_js_plus(t[2]) if t[2] != "" else math.nan, _js_plus(t[3]) if len(t) > 3 and t[3] != "" else 0)
                self._smoke_observe(*acc_slot)    # S53: before the recoil reader, which ignores why accuracy moved
                self._recoil_observe(*acc_slot)
                a_slot = int(t[3]) if len(t) > 3 and t[3] != "" else 0
                prev_mag = self._prev_ammo.get(a_slot)
                a_mag, a_res = int(t[1] or 0), int(t[4]) if t[4] != "" else None
                self._on_ammo(a_mag, a_res, a_slot, heat)
                self._charge_lock(a_slot, prev_mag, a_mag, a_res, heat)   # F226: engine.js `_chargeLock`, after the account
                self._vent_flush()   # engine.js: a reading that shows the lock vented releases a held re-equip
            elif cmd == "BUT" and len(t) > 2:
                # engine.js `feedFrame` BUT -> `_onButton`: id 1 = ALT (a swap; a one-slot loadout falls back to
                # reload), id 2 = the reload handle. F123: BOTH edges are read now (state 1 press / 0 release), so a
                # HELD button -- the shotgun's per-shell reload chain -- is observable here exactly as on the phone.
                self._on_button(_tok_int(t, 1), _tok_int(t, 2))
            elif cmd in ("HP", "LCD") and len(t) > 2:
                hp, armor = int(t[1] or 0), int(t[2] or 0)
                # The node does not read the shield from an $LCD (engine.js `feedFrame`'s LCD case, same note). F518
                # (bench 2026-10-16) confirmed that a `$QUERY` reply's t3 is the live shield, but the `$HP` stream
                # already carries it, and reading t3 here would be an untested change to the shield model. `None`
                # here means "not reported", not "zero"; `_on_pools` then keeps whatever shield it already had.
                shield = int(t[3] or 0) if cmd == "HP" and len(t) > 3 and t[3] != "" else None
                self.tele.update(hp=hp, armor=armor, **({"shield": shield} if shield is not None else {}))
                q = self._mag_query
                if cmd == "LCD" and solicited and q is not None and self._probe_shape_ok(t) and len(t) > 4 and t[4].isdigit():
                    # engine.js LCD case: the reply to the one `$QUERY` in flight, before the magazine is booked. A death
                    # reply answers nobody.
                    self._mag_query = None
                    if q["on_reply"] and hp > 0 and self.alive and self.spawned:
                        q["on_reply"](int(t[4]))
                    elif hp > 0 and q["on_timeout"]:
                        q["on_timeout"]()
                if cmd == "LCD":
                    # engine.js LCD case: t5/t6 are the active slot's magazine and reserve, taken through `am.onAmmo`
                    # (golden traces #6 polish r1: the stage used to drop them, so a respawn kept the last life's count)
                    mag = int(t[5] or 0) if len(t) > 5 else None
                    self._on_lcd(hp, armor, desync=self._probe_zero(solicited), ammo=(mag, _tok_int(t, 6), _tok_int(t, 4) or 0) if mag is not None else None)
                    self._pool_verify(self.hp, self.armor, self.shield, False)   # F341: a `$SPAWN`'s own `$LCD`
                else:
                    self._on_pools(hp, armor, shield, desync=self._probe_zero(solicited))
                    self._pool_verify(self.hp, self.armor, self.shield, solicited)   # F341 (engine.js HP case)
                if solicited or self._operator_resync_pending is not None:
                    self._operator_resync_answer(cmd, t, solicited=solicited)
                if solicited:
                    self._cure_answer(cmd, t)
        except ValueError:
            pass

    # ---- King of the Hill audio (a faithful port of engine.js, commit 4348721) -----------------------
    # The architecture, and it is the whole point of this block: **beacons update STATE, a node timer sets the
    # CADENCE.** F74 measured a gun replaying a latched IR event every 5.07 s forever, so a multi-second
    # sequence launched per beacon stacks three deep and drifts; the possession tick is therefore a 0.114 s
    # clip fired by `_hill_tick` off our own 3 s clock while state says we hold a fresh point, and nothing
    # here plays audio straight off a beacon except a one-shot transition callout.

    def _hill_cue(self, kind: str) -> tuple[str | None, float]:
        """The bundle's cue for a hill sound, else the literal fallback above, plus its real length in SECONDS.

        The bundle WINS whenever it carries the key at all -- `""` is MC's deliberate mute (`cue_frames()`
        writes `""` for an objective cue when the profile's announcer is off), and a fallback that overrode
        that would turn the announcer switch into a lie. `(None, 0)` = play nothing.

        Deliberately NOT `_pick_cue`: that one honours `cue_pools` (A15's random takes) and returns None when
        the bundle has no key, so it can neither fall back to a literal nor keep a callout's length. engine.js
        `_hillCue` reads `frames.cues` only, so a hill callout never draws from a pool even if one exists --
        ported as-is; a stage that randomised here would announce a take the phone cannot."""
        d = HILL_CUES.get(kind)
        if not d:
            return None, 0.0
        cues = self.bundle.get("cues") or {}
        frame = cues[kind] if kind in cues else d["frame"]
        if not frame:
            return None, 0.0
        # `in`, not a truthiness test: a bundle deliberately setting `cue_ms[kind] = 0` means "this cue must
        # not suppress the tick", and `if ms else` silently restored the default length instead. Mirrors the
        # same fix in engine.js (`hasOwnProperty`), 2026-09-10.
        # A8: with no `cue_ms`, the length is the PLAYED frame's (engine.js `clipMs(frame)`), not the fallback's.
        cue_ms = self.bundle.get("cue_ms") or {}               # engine.js `frames.cue_ms`: a per-bundle override, in ms
        return frame, (float(cue_ms[kind]) / 1000.0 if kind in cue_ms else _clip_ms_s(frame))

    def _hill_audio_on(self, even_dead: bool = False) -> bool:
        """True while hill audio should be audible at all: in play, on our feet, and not a mode whose points we
        cannot tell apart. `even_dead` mirrors engine.js `_hillAudioOn(true)`: transition lines queue as game alerts
        while the death scream plays, but the possession tick stays off until the player revives."""
        excluded = self.config.get("mode") in HILL_AUDIO_EXCLUDED_MODES and self.config.get("station_source") != "phone"   # hill.js `audioOn`
        return bool(self.spawned) and (bool(self.alive) or even_dead) and not excluded

    def _hill_ownership_scored(self) -> bool:
        """hill.js `ownershipScored`: Domination scores an owned point contested or not; KOTH pauses (F382)."""
        return self.config.get("mode") in OWNERSHIP_SCORED_MODES

    def _hill_letter_of(self, sid) -> str | None:
        """hill.js `letterOf`: Domination's name for control point `sid` from `config.stations`, else None."""
        for x in self.config.get("stations") or []:
            letter = x.get("letter") if isinstance(x, dict) else None
            if isinstance(x, dict) and x.get("id") == sid and x.get("kind") == "control" and isinstance(letter, str):
                return letter
        return None

    def _hill_source_allowed(self, source: str) -> bool:
        """B/F70 (engine.js `_hillSourceAllowed`): MC names ONE objective source per game
        (`config.station_source`) and the phone accepts BOTH wires, so without this gate a grenade left live
        on the field during a phone-point game alternates ownership with the point every 5 s. `station`
        (the BLE control point) is allowed only when the source is `phone`, the IR beacon only when it is
        `grenade`; an ABSENT source allows either (a try-out, a config with no mode).
        F535 (engine.js hill.js `sourceAllowed`): first, a mode whose objective is not a point (not OBJECTIVE_MODES)
        hears neither wire: a hill left assigned from KOTH ran live in an FFA game on the bench."""
        mode = self.config.get("mode")
        if mode and mode not in OBJECTIVE_MODES:
            if self._hill_mode_warned != mode:
                self._hill_mode_warned = mode
                self._log(f"ignoring the {'phone control point' if source == 'station' else 'grenade hill beacon'}: {mode} has no hill", "info")
            return False
        src = self.config.get("station_source")
        if not src:
            return True
        ok = (src == "phone") if source == "station" else (src == "grenade")
        if not ok and self._hill_source_warned != source:
            self._hill_source_warned = source
            self._log(f"ignoring the {'phone control point' if source == 'station' else 'grenade hill beacon'}: "
                      f"this game's station_source is {src}", "info")
        return ok

    def _hill_mine(self) -> bool:
        """Do WE hold the point right now? None/neutral/an enemy all read false."""
        mine = self._hill_tid()
        return mine is not None and mine != HILL_REFUSED_TID and bool(self.hill) and self.hill["owner"] == mine

    def _hill_tid(self) -> int | None:
        """Our team id as the wire uses it (engine.js `teamTid`)."""
        try:
            return int(self.profile["tid"])
        except (KeyError, TypeError, ValueError):
            return None

    def _hill_callout(self, prev_owner: int | None, owner: int | None) -> str | None:
        """Which callout ONE wire event deserves for THIS listener: the same `mag=50` frame is "Hill Captured"
        to the incoming team and "Hill Lost" to the team that just lost it. A capture between two other teams
        (or from neutral to an enemy) is deliberately silent -- it is not this player's event.

        ⚠ "Hill Contested" (`VB0O`) is DELIBERATELY NOT WIRED. F75 checked four bench runs where a hill was
        shot and did NOT change hands: the only protocol-15 traffic is the ordinary `mag=8` beacon, so a
        non-capturing hit emits nothing we can decode. The only way to produce it is to INFER it from "I
        fired" + "an enemy hill is in range" + "no capture word followed" -- which cannot tell a hit from a
        miss, so firing PAST the grenade while standing in an enemy point would announce it falsely. At
        2.078 s that false positive would also suppress the possession tick for two seconds and tell the
        player something untrue about the objective. Silence is the honest answer until F75 settles it."""
        mine = self._hill_tid()
        if mine is None:
            return None
        if mine == HILL_REFUSED_TID:   # F82: a NEUTRAL point broadcasts team 2, so a tid-2 roster cannot tell "nobody holds it" from "we hold it"
            if not self._hill_team2_warned:
                self._hill_team2_warned = True
                self._log("F82: we are on tid 2, which is what a NEUTRAL hill broadcasts -- hill ownership is "
                          "undecidable, so no hill audio will play", "warn")
            return None
        if owner == mine:
            return "hill_captured"
        if prev_owner == mine:
            return "hill_lost"
        return None

    def _hill_item_ids(self) -> set:
        """The clip ids of the hill CALLOUTS (not the possession tick): the stage's announcer items (engine `item` clips)."""
        ids = set()
        for k in ("hill_captured", "hill_lost", "hill_contested", "hill_moved"):
            frame, _ = self._hill_cue(k)
            if frame:
                ids.add(_cue_id(frame))
        return ids

    def _hill_say(self, kind: str, why: str) -> None:
        """Play one callout NOW. Priority rule: **the later callout wins outright -- it preempts, it never
        queues.** These are 1.9-3.0 s announcements of a state that has just changed AGAIN, so a queued
        "Hill Captured" finishing three seconds after the point was already lost would state something false;
        the newest word is always the true one. A preempt sends `$PLAYX,0,*` in the SAME write, so the stale
        line is actually stopped on the gun rather than left to mix -- and only when we are cutting off our OWN
        in-flight hill callout, so nothing else's audio is ever clipped by this path."""
        frame, length_s = self._hill_cue(kind)
        if not frame:
            return
        now = self.now()
        if now < self._hill_scream_until:
            self._hill_scream_pending = {"kind": kind, "why": why}
            return
        preempt = now < self._hill_busy_until
        self._hill_busy_until = now + length_s
        self._spawn_task(self.write([PLAYX, frame] if preempt else [frame],
                                    f"hill {kind}{' (preempting the line still playing)' if preempt else ''} -- {why}",
                                    gap_ms=0))

    def _on_hill_beacon(self, owner_team: int, magnitude: int | None, now: float) -> None:
        """A deduped protocol-15 beacon: update hill state and, if this frame PROVES a change of hands, announce
        it in this same handler. Nothing here starts a sequence, and nothing here waits for a second word."""
        if magnitude not in (HILL_MAG, HILL_CAPTURE_MAG, HILL_WAS_NEUTRAL_MAG):
            return                       # magnitude 6 is a respawn station, not a point (F84)
        if not self._hill_source_allowed("beacon"):
            return                       # B: this game's objective is not a grenade
        # F82 is explained HERE, on the first beacon, not from `_hill_callout` -- that is only reached when a
        # transition would be announced, so a tid-2 roster that never witnessed a capture went silent with no
        # reason in the log. The behaviour was always right (the tick is gated by `_hill_mine`); the diagnostic
        # was missing. ⚠ And the stage's own default tdm roster is blue(1) + yellow(2), so at the bench this
        # trap is ONE selector click away.
        if self._hill_tid() == HILL_REFUSED_TID and not self._hill_team2_warned:
            self._hill_team2_warned = True
            self._log("F82: we are on tid 2, which is what a NEUTRAL hill broadcasts -- hill ownership is "
                      "undecidable, so no hill audio will play", "warn")
        prev = self.hill
        prev_owner = prev["owner"] if prev else None
        fresh = bool(prev) and (now - prev["at"]) < HILL_PRESENCE_S

        if magnitude == HILL_WAS_NEUTRAL_MAG:
            # `mag=53` is the state being LEFT, and bench 2026-09-10 measured it arriving ~5 s AFTER the
            # `mag=50` that already named the new owner (t=41820 vs t=46780). Its team field is therefore the
            # OLD owner: writing it into `owner` would hand the point back to nobody a full beacon cycle after
            # we took it, and stop the tick. It refreshes presence and records that the capture started from
            # neutral; it announces nothing, and nothing ever waits for it -- on an enemy-to-enemy capture it
            # never arrives at all (n=2).
            # ⚠ Only when we already knew the point. With no prior hill this used to write `{"owner": None}`,
            # holding a 12 s presence window open for a point whose owner was never known and then logging
            # "presence expired" for it -- and leaving `hill` non-None with a None owner, so every downstream
            # reader had to test `owner` too. We simply did not see this capture; the next `mag=8` names it.
            if not prev:
                return
            self.hill = {"owner": prev["owner"], "at": now, "from_neutral": True}
            return

        # `mag=50` is an explicit capture word: it proves a change of hands by itself, whether or not we were
        # watching the point beforehand. A plain `mag=8` whose owner differs from the one we knew is the SAME
        # event seen late (we missed the capture word), so it announces too -- but only while presence was
        # still fresh. Once presence has expired we were not watching, and adopting an owner on walking back
        # into range is not a capture: it is silent.
        announce = (prev_owner != owner_team) if magnitude == HILL_CAPTURE_MAG else (
            fresh and prev_owner is not None and prev_owner != owner_team)
        # `from_neutral` is DERIVED on an owner change, never inherited -- mirrors engine.js, which carried
        # `prev.from_neutral` through this path until 2026-09-10, so every later owner adopted via the
        # "we missed the capture word" route still claimed it took the point from nobody. `modes/hillbeacon.py`
        # splits its callouts on this field and derives it independently, so a leak makes MC disagree with
        # the phone about the same capture.
        same_owner = prev_owner == owner_team
        self.hill = {"owner": owner_team, "at": now,
                     "from_neutral": False if magnitude == HILL_CAPTURE_MAG
                     else (bool(prev["from_neutral"]) if prev else False) if same_owner
                     else prev_owner == HILL_REFUSED_TID}
        if announce:
            kind = self._hill_callout(prev_owner, owner_team)
            if kind and self._hill_audio_on():
                self._hill_say(kind, f"capture word (mag 50): team {'?' if prev_owner is None else prev_owner} -> {owner_team}"
                               if magnitude == HILL_CAPTURE_MAG else
                               f"owner changed on a plain beacon (the mag-50 word never reached us): team {prev_owner} -> {owner_team}")

    def _hill_tick(self, now: float) -> None:
        """Called from `poll()`: expire a stale point, then play the possession tick on OUR clock while we hold a
        fresh one. This is the only place the tick fires from -- a beacon arrives once per ~5 s and could never
        carry a 1 s cadence, and driving audio per beacon is exactly what F74 forbids."""
        scream_pending = self._hill_scream_pending
        if scream_pending and now >= self._hill_scream_until:
            self._hill_scream_pending = None
            self._hill_say(scream_pending["kind"], scream_pending["why"])
        h = self.hill
        if not h:
            return
        # A grenade point expires on two missed 5 s beacons; a phone control point expires on the §3 presence
        # rule, because its advert is continuous (§5d.5). Same code, the window is the SOURCE's (engine.js).
        window = CONTROL_STALE_S if h.get("source") == "station" else HILL_PRESENCE_S
        if now - h["at"] >= window:            # out of range or off the point. NOT a "lost" -- nobody took it from us
            self.hill = None
            self._hill_tick_at = 0.0
            if self._hill_pending_callout and self._hill_pending_callout["site"] == h.get("site"):
                self._hill_pending_callout = None
            self._control_sig = ""; self._hill_was_contested = False   # K1: walking back into range must be able to re-announce
            self._log(f"hill presence expired ({round(now - h['at'])}s since its last beacon)", "info")
            return
        pending = self._hill_pending_callout
        if pending:
            if h.get("source") != "station" or h.get("site") != pending["site"] or h["owner"] != pending["to"]:
                self._hill_pending_callout = None
            elif now - self._hill_said_at >= HILL_CALLOUT_MIN_S and self._hill_audio_on(even_dead=True):
                self._hill_pending_callout = None
                self._hill_said_at = now
                self._hill_say(pending["kind"], f"control point {pending['site']}: team {pending['from']} -> {pending['to']} (deferred by callout floor)")
                self._control_spoken_owner = {"site": pending["site"], "owner": pending["to"]}
        if h.get("contested") and not self._hill_ownership_scored():
            self._hill_tick_at = now
            return                         # contested ownership earns no score tick (KOTH); Domination still scores it (hill.js `tick`)
        if not self._hill_audio_on() or not self._hill_mine():
            return
        if now < self._hill_busy_until:
            return                             # a callout owns the announcer for its own real length: the tick waits rather than playing under it
        # D: OUR point draining doubles the cadence -- the only audible warning before "Hill Lost!", which
        # arrives when it is already too late. `falling` comes off a station advert; a grenade never sets it.
        period = HILL_TICK_LOSING_S if h.get("falling") else HILL_TICK_S
        if self._hill_tick_at and now - self._hill_tick_at < period:
            return
        frame, _s = self._hill_cue("hill_tick")
        if not frame:
            return
        self._hill_tick_at = now
        self._spawn_task(self.write([frame], "hill possession tick", gap_ms=0))

    def _hill_reset(self) -> None:
        """Forget the point. Called on a BLE drop, where `poll()` returns before the expiry could run and a
        stale `hill` would otherwise survive the reconnect and tick for a point we are no longer watching."""
        if self.hill:
            self._log("hill state cleared (the link went away, so nothing is watching the point)", "info")
        self.hill = None
        self._hill_tick_at = 0.0
        self._hill_busy_until = 0.0
        self._hill_scream_pending = None
        self._last_beacon_key = None
        self._control_sig = ""; self._hill_was_contested = False; self._hill_pending_callout = None

    def _reset_hill(self) -> None:
        """engine.js `_resetHill`: a new match (ARM here) must not inherit the last one's point or its
        once-per-game warnings (F82, the refused-source line). The injected station adverts stay -- they
        are the operator's field, not the game's state."""
        self.hill = None; self._hill_tick_at = 0.0; self._hill_busy_until = 0.0
        self._hill_scream_pending = None
        self._control_site = None; self._control_last_owner = None; self._control_spoken_owner = None; self._hill_pending_callout = None
        self._control_sig = ""; self._hill_said_at = 0.0
        self._hill_was_contested = False; self._hill_contested_at = -1e9; self._hill_contest_owed = False; self._hill_owner_when_silenced = _UNSET
        self._hill_team2_warned = False; self._hill_source_warned = ""; self._hill_mode_warned = ""
        self._hills_seen = {}

    def _note_stations(self, now: float) -> None:
        """hill.js `noteStations` (F666): remember each allowed control point's last heard state, decoded as
        `_on_control_advert` does, so a point out of earshot keeps its last owner. A mode with no hill, or a grenade
        objective, keeps nothing."""
        mode = self.config.get("mode")
        if mode and mode not in OBJECTIVE_MODES:
            return
        src = self.config.get("station_source")
        if src and src != "phone":
            return
        for e in self._control_stations():
            state = int(e["state"])
            held = bool(state & ADVERT_CONTROL_STATE["held"])
            both_ways = bool(state & ADVERT_CONTROL_STATE["rising"]) and bool(state & ADVERT_CONTROL_STATE["falling"])
            self._hills_seen[e["id"]] = {
                "owner": e["team"] if (held and claimable(e["team"])) else None,
                "contested": bool(state & ADVERT_CONTROL_STATE["contested"]),
                "progress": max(0, min(100, int(e["value"]))),
                "holding": e["team"] if e["team"] <= 3 else None,
                "rising": not both_ways and bool(state & ADVERT_CONTROL_STATE["rising"]),
                "falling": not both_ways and bool(state & ADVERT_CONTROL_STATE["falling"]),
                "on_point": bool(e.get("present")),
                "at": e["seen_at"],
            }

    def _hills_view(self, now: float) -> list[dict]:
        """hill.js `hillsView` (F666): one entry per control point, the bundle's and any other heard, sorted by id. `heard`
        is an advert inside CONTROL_STALE_S; an unheard point keeps its last state with a growing `age_ms`."""
        ids = {x.get("id") for x in (self.config.get("stations") or []) if isinstance(x, dict) and x.get("kind") == "control"}
        ids |= set(self._hills_seen)
        out = []
        for sid in sorted(i for i in ids if isinstance(i, int)):
            s = self._hills_seen.get(sid)
            age_ms = max(0, round((now - s["at"]) * 1000)) if s else None
            out.append({"site": sid, "letter": self._hill_letter_of(sid), "heard": age_ms is not None and age_ms <= CONTROL_STALE_S * 1000,
                        "age_ms": age_ms, "owner": s["owner"] if s else None, "contested": s["contested"] if s else False,
                        "progress": s["progress"] if s else 0, "holding": s["holding"] if s else None,
                        "rising": s["rising"] if s else False, "falling": s["falling"] if s else False,
                        "on_point": s["on_point"] if s else False})
        return out

    # ---- K1 / F102: the phone CONTROL POINT (kind 5), a faithful port of engine.js `_onControlAdvert` -----
    def _station_allowed(self, e: StationEntry) -> bool:
        """`config.stations`, when the game carries it, is the allow-list of station ids valid in this game."""
        allow = self.config.get("stations")
        if not isinstance(allow, list) or not allow:
            return True
        ids = {(x.get("id") if isinstance(x, dict) else x) for x in allow}
        return e["id"] in ids

    def _control_stations(self) -> list[StationEntry]:
        """engine.js `_controlStations` (F556): every control point heard right now, strongest first."""
        now = self.now()
        live = [e for e in self.stations.values() if e.get("kind") == "control" and self._station_allowed(e)
                and not (now - e["seen_at"] > CONTROL_STALE_S)]
        live.sort(key=lambda e: -e.get("rssi", -50))
        return live

    def _control_station(self) -> StationEntry | None:
        """The control point this player reads: one we are standing on first, else the strongest in range,
        LATCHED to the point already being read (engine.js `_controlStation`). Not team-filtered: an
        enemy-held point is exactly the one to hear about. An advert older than CONTROL_STALE_S is ignored.
        F525: a present latched point holds only while it is heard (an advert in the last CONTROL_LATCH_HEARD_S),
        or while no other present point is heard. Time only, never signal strength."""
        now = self.now()
        live = self._control_stations()
        latched = next((e for e in live if e["id"] == self._control_site), None) if self._control_site is not None else None

        def heard(e: StationEntry) -> bool:
            return not (now - e["seen_at"] > CONTROL_LATCH_HEARD_S)

        present = next((e for e in live if e.get("present")), None)
        fresh = next((e for e in live if e.get("present") and heard(e) and e is not latched), None)
        if latched and latched.get("present") and (heard(latched) or not fresh):
            return latched
        if latched and not latched.get("present") and not present:
            return latched
        return (fresh if latched and latched.get("present") else present) or (live[0] if live else None)

    def _on_control_advert(self, now: float) -> None:
        """The SAME hill state and the SAME cues, sourced from a control point's advert. A TRANSLATOR, not a
        second audio system: it writes `self.hill` in the shape `_hill_mine` / `_hill_tick` read and announces
        through `_hill_callout` / `_hill_say`. Two things differ from the IR path, both because the station
        MEASURES what a grenade cannot: ownership changes only through neutral (drain to 0, build to 100), and
        "Hill Contested" IS wired here -- the station counts living bodies of each team in its bubble."""
        self._note_stations(now)
        e = self._control_station()
        if not e:
            return
        if not self._hill_source_allowed("station"):
            return                       # B: this game's objective is a grenade, not a phone point
        if self._hill_tid() == HILL_REFUSED_TID and not self._hill_team2_warned:   # F82, the same warning as the IR path
            self._hill_team2_warned = True
            self._log("F82: we are on tid 2, which is what a NEUTRAL point broadcasts -- control-point ownership is "
                      "undecidable, so no hill audio will play", "warn")
        state = int(e["state"])
        held = bool(state & ADVERT_CONTROL_STATE["held"])
        # The station says 255 for "nobody"; the hill model says team 2 (what a NEUTRAL grenade broadcasts).
        # Map once, HERE. `claimable`, not `<= 3`: the station side decides who may hold a point (control.js).
        owner = e["team"] if (held and claimable(e["team"])) else HILL_REFUSED_TID
        contested = bool(state & ADVERT_CONTROL_STATE["contested"])
        # §5d.3: `rising && falling` is INVALID and direction falls back to UNKNOWN -- the bits are independent.
        both_ways = bool(state & ADVERT_CONTROL_STATE["rising"]) and bool(state & ADVERT_CONTROL_STATE["falling"])
        rising = not both_ways and bool(state & ADVERT_CONTROL_STATE["rising"])
        falling = not both_ways and bool(state & ADVERT_CONTROL_STATE["falling"])
        prev = self.hill
        # A: two points are two different objectives. A point we were not reading before tells us NOTHING
        # about a change of hands -- a different site (or the other source's state) is adopted SILENTLY.
        same_site = prev is not None and prev.get("source") == "station" and prev.get("site") == e["id"]
        remembered = self._control_last_owner
        remembered_owner: int | None = None
        # hill.js `rememberedFresh` (the uncertainty rule, 2026-11-02): only a point we never stopped hearing keeps its
        # remembered owner. One that went out of earshot is adopted silently when it comes back, whoever owns it now.
        if (remembered is not None and remembered["site"] == e["id"]
                and now - remembered["at"] <= CONTROL_STALE_S):
            remembered_owner = remembered["owner"]
        elif same_site:
            if self._control_spoken_owner and self._control_spoken_owner["site"] == e["id"]:
                self._control_spoken_owner = None
            if self._hill_pending_callout and self._hill_pending_callout["site"] == e["id"]:
                self._hill_pending_callout = None
            self._hill_owner_when_silenced = _UNSET
        prev_owner = remembered_owner
        if not same_site and prev and prev.get("site") != e["id"]:
            self._log(f"control point {e['id']} is a different point from "
                      f"{prev.get('site') if prev.get('source') == 'station' else 'the grenade hill'} -- adopting its owner silently", "info")
            self._hill_was_contested = False; self._hill_owner_when_silenced = _UNSET
        if self._hill_pending_callout and self._hill_pending_callout["site"] != e["id"]:
            self._hill_pending_callout = None
        self._control_site = e["id"]
        self.hill = {"owner": owner, "at": now,
                     "from_neutral": prev_owner == HILL_REFUSED_TID,   # a station capture ALWAYS passes through neutral
                     "source": "station", "site": e["id"],
                     "progress": max(0, min(100, int(e["value"]))),
                     "holding": e["team"] if e["team"] <= 3 else None,
                     "contested": contested, "rising": rising, "falling": falling,
                     "on_point": bool(e.get("present")),
                     "letter": self._hill_letter_of(e["id"])}   # hill.js `letterOf`
        # C: a transition that lands while we are DOWN is owed, not swallowed: remember the owner as we last
        # heard it WITH audio on, and on the first advert after revive say the one line for the NET change.
        audio = self._hill_audio_on(even_dead=True)
        said = False
        silenced = self._hill_owner_when_silenced
        announce_from = silenced if (audio and silenced is not _UNSET and silenced != prev_owner) else prev_owner
        spoken_owner = (self._control_spoken_owner["owner"] if self._control_spoken_owner and self._control_spoken_owner["site"] == e["id"] else prev_owner)
        callout_from = spoken_owner if spoken_owner is not None else announce_from
        owner_changed = prev_owner is not None and prev_owner != owner
        net_change = spoken_owner is not None and spoken_owner != owner
        owed_change = audio and silenced is not _UNSET and silenced is not None and silenced != owner
        if (owner_changed or owed_change) and net_change:
            kind = self._hill_callout(callout_from, owner) if audio else None
            if audio and kind:
                if now - self._hill_said_at >= HILL_CALLOUT_MIN_S:
                    self._hill_pending_callout = None
                    self._hill_said_at = now
                    self._hill_say(kind, f"control point {e['id']}: team {prev_owner} -> {owner}" if callout_from == prev_owner
                                   else f"control point {e['id']}: it changed hands while we were down (team {callout_from} -> {owner})")
                    self._control_spoken_owner = {"site": e["id"], "owner": owner}
                    said = True
                else:
                    self._hill_pending_callout = {"site": e["id"], "from": callout_from, "to": owner, "kind": kind}
            elif self._hill_pending_callout and self._hill_pending_callout["site"] == e["id"]:
                self._hill_pending_callout = None
        elif not net_change and self._hill_pending_callout and self._hill_pending_callout["site"] == e["id"]:
            self._hill_pending_callout = None
        self._control_last_owner = {"site": e["id"], "owner": owner, "at": e["seen_at"]}
        self._hill_owner_when_silenced = _UNSET if audio else (prev_owner if silenced is _UNSET else silenced)
        # Tony, 2026-10-02 (engine.js `_onControlAdvert`): "Hill contested should play whenever you stop scoring
        # points because of the other team's presence." Scoring pauses while the point is HELD and contested, so it is
        # the HOLDER's line, wherever they stand, once per stall episode: on the edge into "our point held and
        # contested", again only after scoring resumed and stopped again. A 3 s floor (engine.js, polish r1) besides the episode. A capture callout in the same
        # advert wins outright (the episode still counts as started).
        mine = self._hill_tid()
        stalled = bool(contested and held and mine is not None and mine != HILL_REFUSED_TID and owner == mine)
        # Polish r1: HILL_CALLOUT_MIN_S bounds a flapping bit (two stations on one id). H-L (review 2026-10-03): an edge the
        # floor blocks is OWED, and said once the floor passes if it is still a stall (engine.js `_hillContestOwed`).
        floor_ok = now - self._hill_contested_at >= HILL_CALLOUT_MIN_S
        if stalled and (not self._hill_was_contested or self._hill_contest_owed) and not said and audio and floor_ok:
            self._hill_contested_at = now
            self._hill_contest_owed = False
            self._hill_say("hill_contested", f"control point {e['id']}: our scoring stopped, the other team is in the circle ({e['value']}%)")
        elif not stalled or said or not audio:
            self._hill_contest_owed = False
        elif not self._hill_was_contested and not floor_ok:
            self._hill_contest_owed = True
        self._hill_was_contested = stalled
        sig = f"{e['id']}:{owner}:{held}:{contested}:{self.hill['progress']}:{self.hill['holding']}:{rising}:{falling}:{bool(e.get('present'))}"
        if sig != self._control_sig:
            self._control_sig = sig
            self._log(f"control point {e['id']}: {'team ' + str(owner) + ' holds it' if owner != HILL_REFUSED_TID else 'NEUTRAL'}"
                      f"{' · ' + str(self.hill['progress']) + '% for team ' + str(self.hill['holding']) if self.hill['holding'] is not None else ''}"
                      f"{' · CONTESTED' if contested else ''}{' · rising' if rising else ' · falling' if falling else ' · direction UNKNOWN (rising+falling)' if both_ways else ''}"
                      f"{' · on the point' if e.get('present') else ' · in range'}", "info")

    def station_advert(self, id: int = 1, team: int | None = None, held: bool = False, contested: bool = False,
                       rising: bool = False, falling: bool = False, value: int = 0, present: bool = True,
                       flags: int | None = None, uuid: str | None = None, rssi: int = -50, *, evaluate: bool = True) -> dict:
        """Put a phone CONTROL POINT's advert on the stage's air. The stage cannot hear BLE, so this is the
        scanner's callback: the fields are ENCODED into the 16-byte advert and DECODED back through the
        phone's own layout (`decode_advert_uuid`), then fed to `_on_control_advert` exactly as `setStations`
        would. The station keeps "advertising" (poll refreshes it, like a real one at ~4 Hz) until
        `station_stop` -- so capture / contested / lost are rehearsed by sending the NEXT state, not by
        keeping this one alive. `uuid` = a literal advert instead of the fields; `flags` = a literal byte 10
        (so `rising|falling` = 12, the direction-unknown case, can be sent). `evaluate=False` only puts the entry on
        the air: a caller that lays down a whole scan (the golden-trace runner, F522) then runs `_on_control_advert` once,
        as one `setStations(list)` does, so a part-built list never picks or latches a site."""
        if uuid:
            d = decode_advert_uuid(uuid)
            if not d:
                raise ValueError("uuid is not an Open BRX advert")
        else:
            sid = int(id)
            if not 1 <= sid <= STATION_ID_MAX:
                raise ValueError(f"station id must be 1..{STATION_ID_MAX}")
            t = STATION_TEAM_ANY if team is None or team == "" else int(team)
            if t not in (0, 1, 2, 3, STATION_TEAM_ANY):
                raise ValueError("team must be a tid 0-3 or null (neutral, 255)")
            v = int(value)
            if not 0 <= v <= 100:
                raise ValueError("value (progress) must be 0..100")
            st_byte = int(flags) if flags is not None else ((ADVERT_CONTROL_STATE["held"] if held else 0) | (ADVERT_CONTROL_STATE["contested"] if contested else 0)
                                                          | (ADVERT_CONTROL_STATE["rising"] if rising else 0) | (ADVERT_CONTROL_STATE["falling"] if falling else 0))
            if not 0 <= st_byte <= 255:
                raise ValueError("flags must be a byte")
            d = decode_advert_uuid(encode_advert_uuid("station", sid, "control", t, st_byte, v))
        if d is None:  # encode_advert_uuid above should always round-trip; keep the JSON boundary total.
            raise ValueError("could not decode the Open BRX advert")
        if d["role"] != "station" or d["kind"] != "control":
            raise ValueError(f"the stage models kind 5 (control) stations only, not {d['kind']!r}")
        now = self.now()
        key = f"station:{d['id']}"
        prev = self.stations.get(key)
        entry: StationEntry = {**d, "present": bool(present), "rssi": int(rssi), "seen_at": now,
                               "advertising": True, "seq": ((prev["seq"] + 1) & 0xFF) if prev else 0}
        self.stations[key] = entry
        self._log(f"advert station {d['id']} (control): team {d['team']} state {d['state']:#06b} value {d['value']}"
                  f"{' · ON THE POINT' if present else ''}", "ir")
        if evaluate:
            self._on_control_advert(now)
        return self.state()

    def station_stop(self, id: int | None = None) -> dict:
        """The station stops advertising (or we walk out of range): its entry ages as the phone's `Presence` ages it
        (present for PRESENCE_EXPIRY_S, listed as not present until twice that, then dropped), `_control_station` stops
        reading it after CONTROL_STALE_S, and the point expires SILENTLY from `_hill_tick` (nobody took it from us).
        `id` None = every station."""
        for k, e in self.stations.items():
            if id is None or e["id"] == int(id):
                e["advertising"] = False
        self._log(f"station {'all' if id is None else id}: stopped advertising -- the entry is read for {CONTROL_STALE_S:g} s more "
                  f"and dropped after {2 * PRESENCE_EXPIRY_S:g} s; the point expires {CONTROL_STALE_S:g} s after the last read "
                  f"(~{2 * CONTROL_STALE_S:g} s, as on the phone)", "info")
        return self.state()

    def _stations_tick(self, now: float) -> None:
        """The scanner's callback at the poller's cadence: an advertising station is heard again (its
        `seen_at` refreshes), a stopped one ages as beacon.js `Presence.tick` does (F522): not present after
        PRESENCE_EXPIRY_S, dropped after twice that. Then the
        control-point reader runs, as engine.js `setStations` does on every scan callback."""
        for k in list(self.stations):
            e = self.stations[k]
            if e.get("advertising"):
                e["seen_at"] = now
            elif now - e["seen_at"] > 2 * PRESENCE_EXPIRY_S:
                del self.stations[k]
            elif now - e["seen_at"] > PRESENCE_EXPIRY_S:
                e["present"] = False
        if self.stations:
            self._on_control_advert(now)

    def _on_lcd(self, hp: int, armor: int, desync: bool = False, ammo: tuple[int, int | None, int] | None = None) -> None:
        """engine.js `feedFrame`'s LCD case: an `$LCD` sets the pools and books a death on a zero, and it does
        nothing else. It never reaches `_onHp` there, so it books no hit, plays no pool-rise line and, S16, never
        takes the poison tick's echo: a non-lethal `$LCD` between a tick write and its `$HP` leaves `_dot_echo`
        for that `$HP` (review 2026-09-19). A zero goes through `_on_pools`, whose death branch is the one
        death path."""
        if self._self_hit_lcd(hp):   # F438 polish r2: the lethal self-hit's own `$LCD,0` twin
            return
        if ammo is not None:   # engine.js: `am.onAmmo(t5, t6, t4, null, true)`, after the twin check and before the zero
            # bug 3a: on the `$LCD`'s OWN slot token, never `active_slot`, and it never moves the trigger
            self._on_ammo(ammo[0], ammo[1], ammo[2] if len(ammo) > 2 else 0, None, lcd=True)
        if hp > 0:
            self._armed_this_life = True   # B5 (engine.js LCD case): the gun has confirmed a life on the wire
        if hp == 0 and self.alive and self.auto_react and self.spawned and not self._death_pending():   # F480: B5 holds a stale zero
            self._on_pools(hp, armor, None, desync=desync, lcd=True)
            return
        self.hp, self.armor = hp, armor

    def _own_shot(self, word: dict | None) -> bool:
        """F438 (engine.js `_ownShot`): the word's shooter id is our own `player_num`. Wire id 0 is never us."""
        me = (self.player or {}).get("player_num")
        return bool(word) and me is not None and int(me) > 0 and int(word.get("num") or 0) == int(me)

    def _self_hit_hp(self, hp: int, armor: int, shield: int) -> bool:
        """F438 (engine.js `_selfHitHp`, bench 2026-10-02): our own shot never hurts or kills us. True = this pool frame
        is handled here. The echo of a restore/revive we wrote updates the pools and nothing else; a self-hit is given
        back (`$LIFE`) or, when lethal, revived with the timed revive burst plus a drain back to the pre-hit pools.
        Pairs like engine.js (F354): the fresh DAMAGING word owns the drop, else the raw latch; never when another
        player's damaging word landed inside the same 1.0 s (polish r1); one word is given back once, and a give-back
        is measured from the pools the GUN last reported (polish r2).
        Deliberate partial parity (like the F264 cure, `_arm_life`): the stage has no `phase`, `tutorial`, `ended`,
        `resync` or `reconciling`, so it gates on `spawned`/`alive` only."""
        now, w, se = self.now(), self._hir_word, self._self_echo
        rep = {"health": hp, "armor": armor, "shield": shield}
        gun = self._self_gun_pools or {"health": self.hp, "armor": self.armor, "shield": self.shield}

        def fall() -> bool:   # engine.js `fall`: the normal path measures from the model, so give it the gun's pools
            if self._self_gun_pools:
                self.hp, self.armor, self.shield = gun["health"], gun["armor"], gun["shield"]
                self._self_gun_pools = None
            return False
        echo = self._dot_echo
        if echo is not None and now - echo["at"] <= DOT_ECHO_S and dot_echo_matches(echo, gun, rep):
            return fall()   # polish r2: our poison tick's answer is the tick, even inside a restore's echo window
        if se is not None:
            if now - se["at"] > SELF_HIT_ECHO_S or (w or {}).get("seq") != se["seq"]:   # polish r3: a new word, never a later clock
                self._self_echo = None
            elif hp == 0 and armor == 0 and shield == 0:
                if se.get("lethal") and not se.get("saw_life"):
                    self._log("self-hit: a stale zero from before the revive, ignored", "info")   # engine.js: the old zero
                    return True
                self._self_echo = None   # after a live pool (or a non-lethal restore) a zero is real: judge it below
            else:
                self.hp, self.armor, self.shield = hp, armor, shield
                self._self_gun_pools = None
                if hp > 0:
                    se["saw_life"] = True
                if (hp, armor, shield) == (se["health"], se["armor"], se["shield"]):
                    self._self_echo = None; self._shield_fill_at = 0.0
                    self._log(f"self-hit: the gun is back at {hp}/{armor}/{shield}", "info")
                return True
        if not (self.spawned and self.alive) or not w or now - w["at"] > 1.0:
            return fall()
        d = self._dmg_hir
        hl = {"num": d[2], "at": d[1], "seq": d[3]} if d is not None and now - d[1] <= DEATH_LATCH_MS / 1000 else w   # engine.js `hl` (F354)
        if not self._own_shot(hl) or hl["seq"] == self._self_hit_used:
            return fall()   # polish r2: one word, one give-back
        if self._foreign_dmg_at is not None and now - self._foreign_dmg_at <= 1.0:
            return fall()
        took = sum(gun.values()) - (hp + armor + shield)
        if took <= 0:
            return fall()
        target = {"health": self.hp, "armor": self.armor, "shield": self.shield}
        what = f"proto {self._last_hir_proto}"
        self._self_hit_used = hl["seq"]
        if hp > 0:
            give = [max(0, gun[k] - rep[k]) for k in ("health", "armor", "shield")]   # polish r2: never a restore paid twice
            self._spawn_task(self.write([f"$LIFE,{give[0]},{give[1]},{give[2]},*"], "F438 self-hit restore", gap_ms=0))
            self._self_gun_pools = rep
            self._self_echo = {"at": now, "seq": w["seq"], **target}
            self._log(f"self-hit: own shot ({what}) took {took}, restored", "info")
            return True
        rp = self._respawn_profile()
        burst = rp["revive"] if rp else self.bundle.get("revive")
        # Deliberate partial parity: engine.js also refuses on `ended`/`resync`/`reconciling`, which the stage does not have.
        why = "link down" if not self.connected else "no revive burst" if not burst else None
        if why:
            self._log(f"self-hit: own shot was lethal, no revive ({why}): booked as a down by nobody", "warn")
            return fall()
        self._self_gun_pools = None
        self._self_echo = {"at": now, "lethal": True, "seq": w["seq"], **target}
        self._spawn_task(self.revive(self_hit=target))
        self._log(f"self-hit: own shot was lethal, revived at {target['health']}/{target['armor']}/{target['shield']}", "warn")
        return True

    def _self_hit_lcd(self, hp: int) -> bool:
        """F438 polish r2 (engine.js `_selfHitLcd`): drop exactly ONE `$LCD,0` (the lethal self-hit's own twin) inside the
        lethal echo window, with no newer `$HIR` and no live pool since; a later zero (grenade, poison) still kills.
        Accepted gaps (engine.js comment): an `$LCD,0` before its `$HP,0` books an ordinary death; lost frames wait
        for the F264 poll."""
        se, w = self._self_echo, self._hir_word
        if se is None or not se.get("lethal") or self.now() - se["at"] > SELF_HIT_ECHO_S or (w or {}).get("seq") != se["seq"]:
            return False
        if hp > 0:
            se["saw_life"] = True
            return False
        if se.get("lcd_dropped") or se.get("saw_life"):
            return False
        se["lcd_dropped"] = True
        self._log("self-hit: the lethal shot's own `$LCD,0` twin, ignored", "info")
        return True

    def _death_pending(self, reexamine: bool = False) -> bool:
        """F480, B5 (engine.js `_deathPending`, phantom death on the spawn race): a zero-HP frame just after a spawn or
        revive write can be a STALE echo the gun queued before it took `$SPAWN`. Until the gun reports hp>0 on the wire
        (`_armed_this_life`), or a fresh latch makes the zero a real hit (a spawn-camp kill), a zero inside
        DEATH_LATCH_MS of the write is held. The stage has no reconcile, so engine.js's `rc.outOfBand` exit is not here."""
        now = self.now()
        latch = self._hir_word   # engine.js `latch`: the last `$HIR` with a readable team
        # A FRESH latch is a real hit: always a death. F493 r4: not a latch from before this life's spawn (the killing hit
        # of the last life is still inside DEATH_LATCH_MS after a quick operator respawn, and an unspawned gun cannot be hit).
        if (latch is not None and now - latch["at"] <= DEATH_LATCH_MS / 1000
                and not (self._spawn_at is not None and latch["at"] < self._spawn_at)):
            return False
        # F493 r3: this life's burst still waits in the play queue, so a 0 pool is the last life's: held, never booked.
        # The life this burst starts is the queue-time `_life_queued` (engine.js `_lifeSeq`), not `_life + 1`: a burst a
        # death cancelled skipped a number, and `_life` follows only once the write returns.
        if self._life_burst_queued():
            self._held_zero_life = self._life_queued
            return True
        # F493 r4: a zero held that way was the last life's pool, so the B5 re-examine never books it once the burst is
        # out. A pool frame from the gun after the burst is new evidence and is judged by the rules below.
        if self._held_zero_life == self._life_queued:
            if reexamine:
                return True
            self._held_zero_life = None
        if self._armed_this_life:
            return False
        if self._spawn_at is None:
            return False
        # engine.js `_settling` (F493): once the burst went out, the window runs from its send when that was later
        br = self._burst_reached
        start = max(self._spawn_at, br["at"]) if br is not None and br["life"] == self._life_queued else self._spawn_at
        return now - start < DEATH_LATCH_MS / 1000

    def _audio_death(self) -> None:
        """engine.js `_death`, its audio half (F439, F478): the gun screams on its own (`$PSET` t10), at once, cutting the
        clip playing; a body clip written within DEATH_LATE_WRITE_MS reached the gun after the scream began and waits
        behind it. The announcer's dead queue starts. The body stops for a body clip queued behind the scream are
        `_body_stops`. Not ported: F149's one stop when no scream is known."""
        now = self._now_ms()
        self._audio_sync(now)
        sid = (self._pset_sounds[10] if self._pset_sounds and len(self._pset_sounds) > 10 else "").strip()
        table = _clip_ms_table()
        scream_ms = (table.get(sid, 0) if table is not None else round(clip_s(sid) * 1000)) if sid else 0
        if scream_ms > 0:
            cues, pools = self.bundle.get("cues") or {}, self.bundle.get("cue_pools") or {}
            body = {_cue_id(f) for k in BODY_CUES for f in [cues.get(k), *(pools.get(k) or [])] if f} - {None, ""}
            self._gun_audio.interrupt(scream_ms, f"native death scream {sid}", now, sid,
                                      lambda c: c["id"] in body and now - c["at"] <= DEATH_LATE_WRITE_MS)
            self._scream_until_ms = now + scream_ms
            self._spawn_task(self._body_stops(self._life, self._light_gen, body))
        self._ann.death(now)

    async def _body_stops(self, life: int, light_gen: int, body: set) -> None:
        """engine.js `_death` `bodyStop` (F439, F478 r1): nothing plays after the scream but the lines meant to follow
        it. A BODY clip (a grunt, the low-health line, a heartbeat, a shield cue) queued behind the scream gets one
        `$PLAYX` each, from the scream's end plus DEATH_BODY_STOP_MARGIN_MS, PLAY_GAP_S apart, at most
        MUST_HEAR_MAX_STOPS. A clip that is not a body clip (a `$SIR` row sound) is waited out once, not stopped; a
        clip with under DEATH_BODY_STOP_MIN_LEFT_MS left gets no stop. A revive, a teardown or a new life ends it."""
        def gone() -> bool:
            return self._life != life or self._light_gen != light_gen or not self.spawned or self.alive
        await self.sleep(max(0, self._scream_until_ms + DEATH_BODY_STOP_MARGIN_MS - self._now_ms()) / 1000)
        waited = None
        i = 0
        while i < MUST_HEAR_MAX_STOPS and not gone():
            now = self._now_ms()
            self._audio_sync(now)
            front = self._gun_audio.clips[0] if self._gun_audio.clips else None
            if front is None or not front["start"] <= now:
                return                                    # a quiet gun
            # engine.js `bodyStop`: an announcer item (`front.item`, a `_hillSay`/`_sayMust` clip) ends the chain. The
            # stage's only announcer clips are the hill callouts, so their ids stand for `item` here.
            if front.get("id") in self._hill_item_ids():
                return
            if front["id"] not in body:
                if front is waited:
                    return                                # waited out once already: a clock that does not move cannot loop
                waited = front
                await self.sleep((front["end"] - now + DEATH_BODY_STOP_MARGIN_MS) / 1000)
                continue
            if front["end"] - now < DEATH_BODY_STOP_MIN_LEFT_MS:
                self._log(f"death: no stop for {front['why']}: {front['end'] - now} ms left, a stop could land on the clip behind it", "info")
                return
            await self.write([PLAYX], f"death: stop {i + 1} for a body cue queued behind the scream ({front['why']})",
                             gap_ms=0, model=False)
            g = self._gun_audio
            if g.clips and g.clips[0] is front:
                g.clips.pop(0)
            tail = now
            for c in g.clips:
                c["start"] = tail
                c["end"] = tail + c["ms"]
                tail = c["end"]
            i += 1
            await self.sleep(PLAY_GAP_S)

    def _death(self, desync: bool = False) -> None:
        """engine.js `_death`: book this life's one death (F209: every caller checks `alive`). `_on_pools` calls it on a
        zero outside the B5 settle window, and `poll()` on a held zero once the window is over (F480)."""
        if not self.alive:
            return
        hs = self.bundle.get("headset") or {}
        self.alive = False
        self._dead_at = self.now()   # F530: the F13 floor runs from here
        scream_ms = float((_snd._catalog().get(self.scream_this_life) or {}).get("duration_s") or 0.0)
        self._hill_scream_until = self.now() + max(0.0, scream_ms)
        self._cancel_pending_play_writes()
        self._audio_death()
        self._mag_query = None   # F542 (engine.js `_death`): no query callback outlives the life
        self._arm_pending = None; self._trigger_pending = None   # F209 (engine.js `_death`): never arm a dead gun
        if self._life_burst is not None:   # F493: an old burst holds nothing, and a queued one is cancelled (`_write_life`)
            self._life_burst["cancelled"] = True; self._life_burst = None
        self._pending_hurt_write = False   # HURT_DEBOUNCE_S (mirrors engine.js `_death`): a death inside the hold cancels the queued alert outright
        # 2026-09-19: killed this soon after a timed respawn = spawn-killed; the down-screen warning gets
        # louder, never quieter.
        if (self._timed_life_at is not None and self.now() - self._timed_life_at <= self.SPAWN_KILL_WINDOW_S
                and self._down_warn < self.DOWN_WARN_MAX):
            self._down_warn += 1
            self._log(f"killed {self.now() - self._timed_life_at:.1f}s after a timed respawn: down warning level {self._down_warn}", "info")
        self._timed_life_at = None
        self._shield_regen = None; self._shield_down = False; self._shield_loop_at = 0.0   # S29: the heartbeat stops with the life
        self._shield_fill_at = 0.0                                   # engine.js X3: a dead gun holds no shield, so no fill is in flight
        self._gun_lever = None   # ammo.js `dropReload` (review 2026-11-06 r2)
        self.reloading = None; self.reload_outcome = None; self.held = {}; self._button_up = {}; self.switching = None; self._bind_due = None   # engine.js `_death`: the gun stops the reload when you drop; so does the HUD
        self._stun_restore("died")             # F15: death cancels the stun -- no restore write; the revive's own $AMMO re-arms the next life
        # S16 (engine.js `_death`): a death straight after our own poison tick, with no newer DAMAGING hit behind
        # it, is the TICK's kill, credited to whoever last applied the poison. The stage keeps no MC facts
        # layer to book a `death` fact against (that credit line, and its `dot: true` flag, is MC's own
        # bookkeeping to make from the fact it receives) -- so this is a log line naming the applier, not a
        # fabricated facts mechanism.
        dk = self._dot_kill
        dk = dk if dk and self.now() - dk["at"] <= DOT_KILL_S and (self._last_dmg_hit_at is None or self._last_dmg_hit_at < dk["at"]) else None
        if dk:
            self._log(f"☠ poison kill credited to #{dk['num']} (team {dk['team']})", "info")
        self.team_credit_tid = None if dk else self._team_credit()
        if self.team_credit_tid is not None:
            self._log(f"☠ killed by team {self.team_credit_tid}, no player (A65: the damaging hit was lost, a no-pool word is fresh)", "info")
        killer = self._killer_num(dk)          # engine.js `_death` `killedBy` (the S57 callout below reads it)
        self._dot_kill = None; self._dot_echo = None
        self._poison_clear("died")             # S16: a stack never survives a life (Tony, 2026-09-18)
        self._smoke_clear("died")              # S53: nor a smoke
        self._moment = ("down", self.now())    # engine.js `_death`: the rarer moment (gates a pool rise for RARE_GUARD_S)
        self._level_gen += 1                   # Node rules: cancel everything on death
        self._gun_blank_on_death()             # F113: ...and the strip goes OFF, instead of freezing mid-animation
        self._ir_callout(killer)               # S57: tell every gun in range, once (engine.js `_death`, after the blank)
        # F264: `desync` means the node learned this out of band, from its OWN `$QUERY,*`, rather than
        # from a live hit sequence -- the cure/poll books it through this SAME path, never a second one.
        self._log("☠ down -- the firmware's own out-flash takes over; nothing extra written to the headset"
                  + (" (F264: desync -- learned from our own $QUERY, not a live hit)" if desync else ""), "info")
        self._event_now("died")
        if hs.get("death"):
            self._headset(hs["death"], "headset death")
        down = hs.get("down")
        if down and down.get("rearm"):
            self._spawn_task(self._down_rearm(getattr(self, "_life", 0), down))
        self.carrying = None; self._active_role = None

    def _killer_num(self, dk: DotKillState | None) -> int | None:
        """engine.js `_death`'s `killedBy`: the player a death names, or None when it is `unknown` (no fresh source, wire
        id 0, our own id) or a team-only credit (A65: the fresh source is a no-pool word, so `src` is null). `dk` is the
        poison tick's kill, credited to its applier."""
        if dk:
            num = dk["num"]
        else:
            now, latch = self.now(), DEATH_LATCH_MS / 1000
            hw, lw, dl = self._hit_word, self._hir_word, self._dmg_hir
            dl_fresh = dl is not None and now - dl[1] <= latch and (hw is None or dl[1] > hw["at"])
            lh_fresh = not dl_fresh and hw is not None and now - hw["at"] <= latch
            latch_fresh = lw is not None and now - lw["at"] <= latch
            blow = {"num": dl[2], "no_pool": False} if dl_fresh and dl is not None else hw if lh_fresh else None
            no_pool = (blow if blow.get("no_pool") else None) if blow else (lw if latch_fresh and lw and lw.get("no_pool") else None)
            if no_pool and no_pool.get("num"):
                return None                     # `teamOnly`: the kill credits a team or nobody, never a player
            src = blow or (lw if latch_fresh else None)
            num = (src or {}).get("num") or 0
        return None if not num or self._own_shot({"num": num}) else int(num)

    def _ir_callout(self, killer: int | None) -> None:
        """S57 (engine.js `_death`): one `$IRTX` word, never retried. DOWN_BY names the killer and a DOWN naming us follows
        CALLOUT_NAME_GAP_S after the first word is WRITTEN; with no killer a bare DOWN names us. The magnitude carries OUR
        team; the team field is `frames.callout_team` (else our tid). The stage has no infection flip or gun recovery,
        so the engine's `irFlip` and `gun_recovery` skips cannot arise here."""
        me, tid = (self.player or {}).get("player_num"), self.profile.get("tid")
        if not (self.spawned and self.connected) or me is None or tid is None:
            return
        tid = int(tid)
        ct = self.bundle.get("callout_team")
        team = ct if isinstance(ct, int) and not isinstance(ct, bool) else tid
        c = IR_CALLOUT
        word = lambda num, mag: f"$IRTX,{c['DIRECTION']},{c['PROTO']},{num},{team},{mag},0,{c['SUBTYPE']},100,1,,0,*"
        first = word(me if killer is None else killer, (c["DOWN"] if killer is None else c["DOWN_BY"]) + tid)
        down = None if killer is None else word(me, c["DOWN"] + tid)
        lg, life = self._light_gen, self._life_queued

        async def send() -> None:
            await self.write([first], "S57 IR callout")
            if down is None:
                return
            await self.sleep(CALLOUT_NAME_GAP_S)
            # F493 trace port (engine.js 0e28ddbd): a revive inside the gap ends this life, so the name word is dropped;
            # written after it, it told every gun in range that a living player was down.
            if self._life_queued != life or self.alive:
                self._log("S57: the victim's name word dropped: a revive came first", "info")
                return
            if self._light_gen == lg and self.spawned and self.connected:
                await self.write([down], "S57 IR callout: the victim's name")
        self._spawn_task(send())

    def _on_pools(self, hp: int, armor: int, shield: int | None = None, desync: bool = False, lcd: bool = False) -> None:
        if hp > 0:
            self._armed_this_life = True   # B5 (engine.js `_onHp`): the gun has confirmed a life on the wire, the settle window is over
        if shield is None:
            shield = self.shield          # not reported on this frame (an $LCD): keep the last known value
        if not (self.auto_react and self.spawned):
            self.hp, self.armor, self.shield = hp, armor, shield
            return
        paired = self._hp_paired_seq   # polish r1 (engine.js `_hpPaired`): the damaging word an earlier `$HP` paired
        fill_answer = not lcd and self._hp_fill_check(hp, armor, shield, paired)   # engine.js `_hpFillCheck`: before anything measures the pools
        if not lcd and self._self_hit_hp(hp, armor, shield):   # F438 (engine.js: an `$LCD` never reaches `_onHp`): our own shot, or the gun's echo of us giving it back
            return
        before = self.hp + self.armor + self.shield
        prev_hp, prev_armor, prev_shield = self.hp, self.armor, self.shield
        dmg = max(0, before - (hp + armor + shield))
        # A16 §3.1/§5: which pool actually moved -- health, then armour, then shield (mirrors engine.js
        # `_onHp` / `poolgauge.changed_pool`: BRX depletes shield -> armour -> health, so if a hit went
        # all the way through to HP, health -- the innermost pool -- is the one worth showing).
        moved = "health" if hp != prev_hp else "armor" if armor != prev_armor else "shield" if shield != prev_shield else None
        self.hp, self.armor, self.shield = hp, armor, shield
        if hp > 0 and not lcd:
            self._poison_cue()   # polish 2026-10-03 (engine.js `_onHp`): the hit that poisoned us did not kill
        # S16 (engine.js `_onHp` `dotEcho`): the $HP that answers our OWN poison tick's write is the tick, not a
        # hit -- no hit_taken event, no pain grunt, no headset re-flash, even though it is a real pool delta. It
        # reads as the tick's echo when it lands inside DOT_ECHO_S of the write AND the tick's pool is the only
        # pool that moved, by exactly the tick, so a real hit reads as a hit whichever order its frames take.
        # An $LCD never gets here (see `_on_lcd`), exactly as engine.js's LCD case never reaches `_onHp`.
        echo = self._dot_echo
        dot_echo = bool(dmg > 0 and echo is not None and self.now() - echo["at"] <= DOT_ECHO_S
                        and dot_echo_matches(echo, {"health": prev_hp, "armor": prev_armor, "shield": prev_shield},
                                             {"health": hp, "armor": armor, "shield": shield}))
        if dot_echo:
            self._dot_echo = None
        elif not lcd:   # polish r2 (engine.js): pair the damaging word only past the self-hit and poison-echo checks
            self._hp_paired_seq = self._dmg_hir[3] if self._dmg_hir is not None else None
        # engine.js `_hpHitTaken`: a drop books a hit (the `hit_taken` event and the pain grunt) only with a word of any
        # kind inside 1000 ms; a drop with no word is no hit
        hit_booked = dmg > 0 and not dot_echo and self._last_hir_at is not None and self.now() - self._last_hir_at <= 1.0
        if hit_booked:
            self._last_dmg_hit_at = self.now()   # engine.js: `_lastHitFact` is stamped only by a hit that moved a pool
            # A65 (engine.js `hl`): the hit is the damaging word's while it is fresh, else the raw latch's (which may be a
            # no-pool word: its damaging word was lost)
            fresh_dmg = self._dmg_hir is not None and self.now() - self._dmg_hir[1] <= DEATH_LATCH_MS / 1000
            self._hit_word = {"at": self.now(), "no_pool": not fresh_dmg and bool(self._hir_word and self._hir_word["no_pool"]),
                              "num": (self._hir_word or {}).get("num", 0), "team": (self._hir_word or {}).get("team")}
        cues = self.bundle.get("cues", {})
        hs = self.bundle.get("headset") or {}
        # S29 (engine.js `_onHp`): damage RESTARTS the recharge clock and abandons a refill already running --
        # the shield comes back only when you break contact. Stamped on the POOLS moving, not on the `$HIR`, so
        # a hit whose word was lost or merged still counts.
        if dmg > 0:
            self._shield_quiet_at = self.now()
            self._shield_regen = None
            self._shield_gave_up = False
        # S29 (Tony, by ear 2026-09-18): the shield BREAKING is its own cue. The edge is `>0 -> 0`, so a spawn
        # (which starts at 0 and never crosses) cannot fire it, nor can a second frame repeating the 0.
        # ⚠ `ble` is in the stand-down too (polish review 2026-09-18): the node infers nothing while it is
        # re-establishing the gun state, and the first word back after a relink is the gun catching us up
        # on a break that happened while we were away. Announcing it then names a hit taken minutes ago.
        if not self._stand_down(("spawned", "ble", "alive")) and self.max_shield > 0 and prev_shield > 0 and shield == 0:
            self._shield_down = True
            self._shield_loop_at = self.now()   # heartbeat starts one period after the break cue
            self._log(f"shield depleted ({self.max_shield} gone) -- health is all that is left", "info")
            self._event_now("shield_down")
        # F480, B5 and F493 r3 (engine.js `_hpDeathCheck` / `_deathPending`): a zero inside the settle window after a spawn
        # or revive write is held as a stale echo, and so is one while this life's burst still waits in the play queue (the
        # gun has not spawned and still holds the last life's 0 pool). `poll()` re-examines a B5 hold once the window is
        # over. The pools above still took the gun's zero.
        if hp == 0 and self.alive:
            if not self._death_pending():
                self._death(desync)
            elif self._life_burst_queued():
                self._log("F493: a 0 pool while the revive burst waits: the gun has not spawned yet, held", "info")
            return

        if dmg > 0 and self.alive:
            hurt_now = False
            # A17.2 (Tony, bench 2026-09-07): an ACTUAL health threshold, not "armour just ran out". The
            # old condition fired on the FIRST health hit of a life, so an alert named "low health" meant
            # "your armour failed" -- audible at 44/45 HP. Mirrors engine.js.
            if hp > 0 and hp < LOW_HEALTH_HP and not self._hurt_fired:
                self._hurt_fired = True; hurt_now = True
                fr = [f for f in (cues.get("hurt"), cues.get("hurt_led")) if f]
                # HURT_DEBOUNCE_S (review 2026-09-19, mirrors engine.js): hold the write instead of sending it
                # at once, so a killing hit (or a match end/panic/BLE drop) landing in the same window can
                # cancel it before it reaches the gun.
                if fr:
                    self._pending_hurt_write = True
                    self._hurt_quiet_at = self.now()
                    self._hurt_gen += 1
                    self._spawn_task(self._hurt_debounced(fr, self._hurt_gen, self._hurt_quiet_at))
            elif self._pending_hurt_write:
                self._hurt_quiet_at = self.now()   # F375 (engine.js): a hit while the line waits restarts the quiet time
            # S16: the tick's own echo books no hit at all -- no event, no pain, no headset re-flash (engine.js
            # `_onHp`'s `!dotEcho` gate). The low-health alert just above is NOT gated: a DoT tick crossing the
            # threshold is still news, exactly as engine.js's `hurtNow` block is unguarded by `dotEcho`.
            # no word inside 1000 ms: no event, no pain and no stamp of the pain gate (engine.js `_hpHitTaken` returns first)
            if hit_booked and hp > 0:   # engine.js `_hpHitTaken`: `alive && hp > 0` (a zero B5 holds books no hit and no grunt)
                self._event_now("hit_taken")
            if hit_booked and hp > 0 and hurt_now:
                # F57 (engine.js `_onHp`): the hit that ARMS low_health plays the alert ONLY -- no grunt under it --
                # and stamps the pain gate, so a hit inside PAIN_GAP_S of the warning is silent too.
                self._last_pain_at = self.now()
                self._log("pain: not played -- this hit armed the low-health alert (F57); the gap starts now", "info")
            elif hit_booked and hp > 0:
                self._pain(dmg, self._pain_proto(), moved)   # A15.3: pain by damage; A17: only when it reached HEALTH -- never on a death (that returned above)
            self._hp_headset_reassert(hurt_now, dot_echo)
        # F58(b): the pool-RISE events, exactly engine.js `_onHp`'s HUD-moments block. ONE moment slot: a
        # rarer moment (kill / redeploy / down / match_over) inside RARE_GUARD_S keeps it, and a frame that
        # both damages and grants is a HIT when the total went DOWN (`dmg > 0` wins) -- the gain is dropped,
        # never queued (F14). `before > 0` keeps the spawn/respawn refill out (that is its own moment). The
        # biggest rise names the event: healed (health) / armour_up / shield_up.
        if self.alive and self.spawned:
            now = self.now()
            # engine.js polish r2: `_hp_fill_check` ended the fill before any step ran, so a revive's redeploy moment
            # cannot keep it alive after the gun has answered
            moment = self._moment
            gains = sorted([(p, d) for p, d in (("health", hp - prev_hp), ("armor", armor - prev_armor),
                                                ("shield", shield - prev_shield)) if d > 0], key=lambda g: -g[1])
            if moment is not None and moment[0] in RARE_MOMENTS and now - moment[1] < RARE_GUARD_S:
                if gains:
                    self._log(f"pool rise ({', '.join(f'{p} +{d}' for p, d in gains)}): dropped -- inside {int(RARE_GUARD_S * 1000)} ms of the {moment[0]} moment (types.py RARE_GUARD_MS)", "info")
            elif dmg > 0 and hp > 0:
                if gains:
                    self._log(f"pool rise ({', '.join(f'{p} +{d}' for p, d in gains)}) in the same frame as {dmg} damage: the HIT wins, no gain event (F14)", "info")
            elif gains and gains[0][0] == "shield" and fill_answer:
                # F348 (engine.js `_onHp` `fillEcho`): the gun's answer to the spawn fill. The life started full.
                if shield >= self.max_shield:
                    self._shield_charged()
                self._log(f"spawn shield fill: {shield}/{self.max_shield}", "info")
            elif before > 0 and gains and self._gain_over_ceiling(hp, armor, shield, self._pool_ceilings()):
                # F341 x HUD QA R2-02 (engine.js `_onHp`): a rise ABOVE the armed ceiling is a misread `$PSET`, not a
                # pickup. No gain event and no voice line; `_pool_verify` repairs it.
                self._log(f"pool rise to {hp}/{armor}/{shield} is above the armed ceiling: no gain event (F341)", "info")
            elif before > 0 and gains:
                pool, amount = gains[0]
                # S45 (engine.js `_onHp`): the grant that FILLS the shield says SHIELDS ONLINE instead of
                # the per-grant `shield_up` line -- a refill is several `$LIFE` grants (F349: 4, a second apart) and the gun
                # plays one clip at a time, so the two would cut each other off on the frame the news lands
                # (F57's rule: two cues, one speaker, the rarer one wins). What makes it an EDGE is this branch,
                # not a comparison of its own: it runs only when a pool actually ROSE, so a frame reporting a
                # shield already at the ceiling is silent and a spawn (shield always 0) cannot fire it.
                # `max_shield > 0` is the load-bearing half: with no shield configured, 0 >= 0 would read every
                # grant as "full".
                full = self.max_shield > 0 and shield >= self.max_shield
                shield_filled = full and any(g[0] == "shield" for g in gains)   # F685 review: also when another pool rose more
                if shield_filled:
                    self._shield_charged()
                # S29: mid-recharge the grants are OURS and `shield_charging` already spoke for them, so they
                # are silent -- twelve `shield_up` lines over a 4 s refill would cut each other off. A grant
                # that is NOT our recharge (an IR pickup, a host grant) still says `shield_up`.
                # F685 review (engine.js `_hpGainMoment`): any health rise says `healed`, even when the armour rose more.
                kind = ("healed" if any(g[0] == "health" for g in gains) else "armour_up" if pool == "armor"
                        else "shield_online" if full else None if self._shield_regen else "shield_up")
                if kind == "shield_online" or shield_filled:
                    # Tony 2026-09-24 (engine.js `_hpGainMoment`): no voice line when the shield comes back online; its lights
                    # stay. F685 review: any frame that fills the shield keeps these lights; its own line follows below.
                    self._log(f"pool rise: shield_online ({pool} +{amount}) -- its lights only, no voice line", "info")
                    self._event_now("shield_online", sound=False)
                if kind and kind != "shield_online":
                    self._log(f"pool rise: {kind} ({pool} +{amount}) -- the phone queues this pool line here", "info")
                    self._announce_status(kind)   # F478 (engine.js `_announceStatus`): a pool voice line waits its turn
        # A16 §3.1/§5 (readout) / A11.7 legacy (health bands): a hit does not clear a held paint, only
        # a real pool change writes a new one -- mirrors engine.js `_onHp`'s `if (hp > 0) this._gunPoolPaint(...)`,
        # called on ANY pool change (gains included), not only damage.
        if hp > 0:
            self._gun_pool_paint(moved)

    def _gun_pool_paint(self, pool: str | None) -> None:
        """A16 §3.1/§5: repaint the gun-body pool readout for whichever pool actually moved (mirrors
        engine.js `_gunPoolPaint`). A bundle with `gun.readout` pools gets the new segmented per-pool
        band; an older bundle (or a profile with `readout.pools` emptied) falls back unchanged to the
        pre-A16 health-only whole-strip band."""
        g = self.bundle.get("gun")
        if not g or not self.alive or not self.spawned or not getattr(self, "_gun_taken", False):
            return
        readout = g.get("readout")
        if readout and readout.get("pools"):
            # F349 (engine.js `_gunReadoutPaint`): no readout animation while a recharge runs; the grant that fills
            # the pool ends the recharge first (`_shield_charged`), so full is painted.
            if pool and not (pool == "shield" and self._shield_regen):
                self._readout_paint(pool)
            return
        if g.get("in_play") == "health":
            r = self._gun_rest()
            if r and r != self._gun_band:
                self._gun_band = r
                self._spawn_task(self.write([r], "gun health band", gap_ms=0))

    def _readout_band(self, entry: dict) -> list | None:
        """A16 §5: the highest band whose fraction the pool's CURRENT level/max exceeds (bands ordered
        highest-first, the same `frac > threshold` rule as `_gun_rest`). Mirrors engine.js `_readoutBand`."""
        pool = entry.get("pool")
        level = self.hp if pool == "health" else self.armor if pool == "armor" else self.shield
        maximum = self._readout_max(entry)
        frac = (level / maximum) if maximum > 0 else 0
        bands = entry.get("bands") or []
        for thr, frame in bands:
            if frac > thr:
                return [thr, frame]
        return bands[-1] if bands else None

    def _readout_max(self, entry: dict) -> int:
        """A56 (Tony, 2026-09-24): the maximum a readout entry measures against. While an overshield is held,
        the shield entry's maximum is the preset's max plus the overshield: ONE teal pool. Mirrors engine.js
        `_readoutMax`."""
        maximum = entry.get("max") or 0
        maximum = maximum if maximum > 0 else 0
        o = self._overshield if entry.get("pool") == "shield" else None
        amount = (o or {}).get("amount") or 0
        return maximum + amount if amount > 0 else maximum

    def _pool_values(self) -> dict:
        """The node's own view of its pools, keyed the way `poolgauge.handover_pool` expects."""
        return {"shield": self.shield, "armor": self.armor, "health": self.hp}

    def _readout_configured(self) -> list:
        return [p.get("pool") for p in ((self.bundle.get("gun") or {}).get("readout") or {}).get("pools") or []]

    def _readout_entry(self, pool: str):
        entry = next((p for p in ((self.bundle.get("gun") or {}).get("readout") or {}).get("pools") or []
                      if p.get("pool") == pool), None)
        lv = (entry or {}).get("levels")
        return entry if isinstance(lv, list) and len(lv) == 7 else None

    def _readout_paint(self, pool: str) -> None:
        """A16 §3.1 (bands) / A16.3 (levels): write the moved pool's readout if it differs from what is
        currently on the strip. `levels` (bar-spec.md, 2026-09-07: a 7-level scale with a drop/rise
        animation between the last DISPLAYED level and the new one) takes over when the compiled bundle
        carries it; falls back to the older single-write per-band behaviour below for a profile/bundle
        that has not been migrated (defensive -- the MC lane lands `levels` separately, in parallel)."""
        g = self.bundle.get("gun") or {}
        readout = g.get("readout") or {}
        entry = next((p for p in (readout.get("pools") or []) if p.get("pool") == pool), None)
        if not entry:
            return
        levels = entry.get("levels")
        if isinstance(levels, list) and len(levels) == 7:
            self._level_paint(readout, entry, pool)
            return
        if not entry.get("bands"):
            return
        # A16 §3.1: write the moved pool's band if it differs from what is currently believed to be on
        # the strip, and (re)start its hold; a repaint inside READOUT_COALESCE_S of the last WRITE
        # restarts the hold but is not written again (mirrors engine.js `_gunReadoutPaint`; a generation
        # counter stands in for its tick-poll -- it cancels a pending revert instead of needing one).
        band = self._readout_band(entry)
        if not band:
            return
        self._readout_last_pool = pool          # which pool a reload would glance -- not built here (no reload path on the stage yet)
        frame = band[1]
        if frame == self._readout_frame:
            return
        now = self.now()
        hold_s = float(readout.get("hold_s", _pres.READOUT_HOLD_S))
        self._readout_gen += 1
        gen = self._readout_gen
        if self._readout_last_write_at is not None and now - self._readout_last_write_at < READOUT_COALESCE_S:
            self._spawn_task(self._readout_revert(gen, hold_s))     # coalesced: restart the hold, drop the write
            return
        self._readout_frame = frame
        self._readout_last_write_at = now
        self._spawn_task(self.write([frame], f"readout {pool}", gap_ms=0))
        self._spawn_task(self._readout_revert(gen, hold_s))

    async def _readout_revert(self, gen: int, hold_s: float) -> None:
        await self.sleep(hold_s)
        if gen != self._readout_gen or not self.alive:
            return                                  # a newer paint (or the life itself) superseded this hold
        g = self.bundle.get("gun") or {}
        rest = g.get("rest")
        if rest and self._readout_frame != rest:
            self._readout_frame = rest
            await self.write([rest], "readout rest", gap_ms=0)

    # ---- F54: the reload path and the A16 §3.1 reload glance (ammo.js `reloadPulled` / `_gunReadoutReloadGlance`) --
    def _ammo_by_slot(self) -> dict[int, int | None]:
        """True per-slot mags from the bundle's spawn `$AMMO,<slot>,<mag>,<reserve>,…` frames (ammo.js `ammoBySlot`)."""
        out: dict[int, int | None] = {}
        for f in self.bundle.get("spawn") or []:
            if str(f).startswith("$AMMO,"):
                t = str(f).split(",")
                out[_tok_int(t, 1) or 0] = _tok_int(t, 2) or None
        return out

    def _slot_count(self) -> int:
        """engine.js `_slotCount`: the weapons in the player's LOADOUT, not the bundle's `$AMMO` rows. A bundle can
        carry a row the kit does not (OP13: a one-weapon kit on a two-row bundle read as two slots, so ALT swapped)."""
        ws = ((self.player or {}).get("loadout") or {}).get("weapons")
        return len(ws) if ws else 0

    def _on_ammo(self, mag: int, reserve: int | None, slot: int = 0, heat: int | None = None, lcd: bool = False) -> None:
        """`$ALCD,<mag>,100,<slot>,<reserve>,<heat>` -- counts are per weapon SLOT (ammo.js `onAmmo`): the
        mag coming BACK UP on the reloading slot ends the reload; the phone owns the trigger slot.
        `lcd`: the magazine on an `$LCD`, a report that books on its own slot and moves nothing (bug 3a)."""
        if slot in self._shot_acct:
            self._shot_acct[slot]["heard"] = True   # ammo.js `onAmmo`: a frame for this slot since its last write
        # Review 2026-09-17: heat is recorded BEFORE the stunned return below, mirroring engine.js -- a stun
        # window can land mid-cooldown, and skipping the token here would only add to how long a stale-but-
        # locked reading can sit unrefreshed (see HEAT_STALE_S / `_heat_blocks_fire`).
        self._melee_swing(slot, lcd)   # F665 (ammo.js `onAmmo`): before the stun return, because a stunned player can still swing
        if heat is not None:
            self.heat_by_slot[slot] = heat
            self._heat_at[slot] = self.now()
            if heat >= self.VENT_LOCK_AT and self._heat_vents(slot):   # ammo.js `noteHeat` (polish r1, r4): the lock latches from 100
                self._vent_lock = slot
            elif heat <= 0:
                self._vent_lock = None
        # F15: a stunned gun cannot fire, so any $ALCD in the window is the gun echoing OUR `$AMMO,<slot>,0,0`
        # (hardware-UNVERIFIED either way). Recording it would make the restore re-send 0 -- disarmed for life.
        if self.stunned:
            self._log(f"$ALCD ignored while stunned (slot {slot} mag {mag})", "info")
            return
        prev_v = self._prev_ammo.get(slot)
        if self._vent_lock is not None and prev_v is not None and mag < prev_v and not self._acct_echoing(slot):
            self._vent_lock = None   # ammo.js `heatLockFrame` (polish r1): it fired; (r2) an echo of our own write is no round
        if not lcd and slot in self._disarm_note and not self._acct_echoing(slot):
            del self._disarm_note[slot]   # ammo.js `onAmmo`: the gun's own word after the disarm replaces its note
        # F259 (bench 2026-09-18): the same shape as the stun guard above, and for the same reason. Inside
        # the ECHO WINDOW this frame is the gun reading back the node's OWN `$WEAP` reset -- not a shot, not
        # a reload, not resync proof, and not a magazine worth showing. Book NOTHING, leave `_prev_ammo`
        # where it was so the next real frame measures from before the write, and put the ACCOUNT on screen.
        # Bug 3a (ammo.js `onAmmo`, brx1's captures 2026-10-02): a frame inside the slot's echo window AT the number
        # the node wrote is our own write read back. It never moves the trigger, and never
        # confirms an ALT swap (bug 3b).
        acct = self._shot_acct.get(slot)
        echoing = self._acct_echoing(slot) and acct is not None
        expect = acct["echo_expect"] if echoing and acct is not None else None
        own_echo = echoing and mag == expect
        # bug 3a: an `$LCD` inside the window is the gun answering before our row has echoed: not news, and it must
        # not use up the echo. The ACCOUNT goes on the screen.
        if lcd and echoing and acct is not None:
            if slot == self.active_slot:
                self._publish_ammo(slot, self._acct_live(slot), acct.get("res"))
            return
        # F394: the restore landing for a slot NOT on the trigger is the gun reading back our own write, even below
        # the number written -- except below it on the slot ALT is switching TO (the confirming round). AT the number
        # it is only the echo (bug 3b). An `$LCD` for another slot is a report, booked and nothing more (bug 3a).
        off_slot_echo = slot != self.active_slot and (lcd or own_echo or (
            echoing and expect is not None and mag < expect and not (self.switching and slot == self.switching.get("to"))))
        # ammo.js `onAmmo` (bench 2026-11-08, SR5b/SR5c): the gun answers our write to one loadout slot with the slot fired
        # last at its own unchanged count; that frame is the write's echo and moves nothing
        # ammo.js `onAmmo` (bench 2026-11-08, SR11): after a disarm, a 0 for the slot while its restore's window is open is
        # the disarm's (the other write's answer, or a late echo): stale, booked nothing, no echo spent
        if (not lcd and echoing and acct is not None and not acct.get("echo_weap") and acct.get("prev_disarm") and mag == 0
                and reserve == 0 and acct.get("res") not in (None, 0)):   # ammo.js: a real last round keeps its reserve
            self._log(f"slot {slot} reported its count from before our write ({mag}): stale, booked nothing", "info")
            return
        w = 1 if slot == 0 else 0 if slot == 1 else None
        wa = self._shot_acct.get(w) if w is not None else None
        if (w is not None and wa is not None and not lcd and not echoing and self._prev_ammo.get(slot) is not None
                and mag == self._prev_ammo.get(slot) and self._acct_echoing(w) and wa.get("echo_pending", 0) > 0
                and not (self.switching and slot == self.switching.get("to"))):
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            if wa.get("echo_expect") is not None and wa.get("heard") is False:   # ammo.js: a newer count on that slot stands
                self._prev_ammo[w] = wa["echo_expect"]
            wa["echo_pending"] -= 1
            if not wa["echo_pending"] > 0:
                wa["echo_pending"] = 0; wa["echo_until"] = 0.0; wa["echo_expect"] = None; wa["echo_weap"] = False; wa["echo_stale"] = None
            self._log(f"the gun answered the slot {w} write with slot {slot} at the same count; the trigger stays on slot {self.active_slot}", "info")
            return
        seen = self._acct_ammo(slot, mag, self._prev_ammo.get(slot))
        if isinstance(seen, _Ignore):
            a = self._shot_acct.get(slot)
            if slot == self.active_slot:   # F394: only the slot on the trigger owns the ammo block
                self._publish_ammo(slot, self._acct_live(slot), a["res"] if a else None)
            return
        if off_slot_echo:
            self._prev_ammo[slot] = mag
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            return
        # F665 (ammo.js `onAmmo`): melee is its own button, never the trigger. A swing's slot-4 `$ALCD` books its count and
        # moves nothing: not the trigger, not the ammo block, not a shot.
        if slot == 4:
            self._prev_ammo[4] = mag
            if reserve is not None:
                self._prev_reserve[4] = reserve
            return
        prev = seen
        # F209 (ammo.js `onAmmo`): a round leaving slot 0 or 1 proves the gun can fire, so hit reception arms now
        if prev is not None and mag < prev and self.spawned and slot in (0, 1):
            # ammo.js `lastShot.life`: a round is a pull too (a lost `$BUT`). `spawned` is the phone's `phase === 'live'`; the
            # phone also counts a held pickup's slot, which the stage never has (`pu.*` is KNOWN_UNMIRRORED).
            self._last_shot_life = self._life_queued
            self._last_shot_slot = slot
            self._last_shot_at = self.now()
            if slot == self._bmap_sent:
                self._weap_out = None   # engine.js `_roundsLeft`: the bound slot fired: the gun's weapon and selection are that slot
                self._gun_sel = slot
            self._end_lever("undo")   # ammo.js `onAmmo`: a round ends the pending lever undo
            self._fire_first = None   # engine.js `state().fireFirst`: a shot retires the hint
        # ammo.js `onAmmo` (bench 2026-11-29, step 25): the gun's own reload is over at its refill or at a round. A refill of the
        # slot in hand at the lever is that lever's own reload, so it gets no F542 hint below.
        g_r = self._lever_part("wait")
        own_lever_refill = bool(g_r and g_r["bound"] == slot and prev is not None and mag > prev and not own_echo and not lcd)
        if g_r and not own_echo and not lcd and prev is not None and mag != prev and slot in (0, 1):
            if mag < prev and slot == g_r["slot"] and g_r["owed"] > 0:   # ammo.js `onAmmo` (review r3): a pre-lever round's late report
                g_r["owed"] = max(0, g_r["owed"] - (prev - mag))
            elif g_r["chain"] and mag > prev and slot == g_r["slot"] and not (g_r["cap"] is not None and mag >= g_r["cap"]):
                g_r["until"] = min(g_r["cap_until"], self.now() + g_r["shell_s"])   # ammo.js `onAmmo`: a held chain loads on (SR16)
            else:
                self._gun_reload_ended(f"a round from slot {slot}" if mag < prev else f"slot {slot} refilled")
        if self._arm_pending is not None and self._arm_pending["shot_ends"] and slot in (0, 1) and prev is not None and mag < prev:
            self._arm_life("first shot")   # 2026-09-19: a profile life never ends on a shot
        # F123 (ammo.js `onAmmo`): the takeover is reconciled against the REAL magazine, one $ALCD at a time.
        # A rise feeds it and pushes the deadline out (which is what lets a shell-by-shell chain run to the end
        # instead of clearing on shell #1); reaching the spawn cap finishes it; a round LEAVING the mag ends it,
        # because the player has started shooting again.
        # ammo.js `onAmmo`: the old slot's reload landing after an ALT swap books on that slot and moves nothing
        g = self._lever_part("undo")
        if (g and slot < 2 and slot != g["bound"] and slot in g["snap"] and not own_echo and not lcd and prev is not None
                and mag > prev and self._lever_life() == self._life_queued and self.now() < g["until"]):
            self._prev_ammo[slot] = mag
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            self._lever_undo_gain(slot, mag)
            if slot == self.active_slot:
                self._publish_ammo(slot, self._prev_ammo.get(slot), self._prev_reserve.get(slot))
            return
        r0 = self.reloading
        old_slot_reload = (r0 is not None and r0.get("swap_to") is not None and slot == r0["slot"] and slot != r0["swap_to"]
                           and prev is not None and mag > prev and not own_echo and not lcd)
        # F542 (ammo.js `onAmmo` `lastFiredReload`, Tony on 0.4.32): until the new weapon fires once, the lever reloads the
        # slot that FIRED LAST, and the `$ALCD` names it. That rise books on its own slot and never moves the trigger.
        last_fired_reload = (not old_slot_reload and not own_echo and not lcd and prev is not None and mag > prev and slot < 2
                             and self.active_slot < 2 and slot != self.active_slot
                             and self._last_shot_life == self._life_queued and self._last_shot_slot == slot)
        if last_fired_reload and self.reloading and self.reloading["slot"] != slot and not self.reloading.get("soft"):
            r = self.reloading   # the takeover on the weapon in hand ends cleanly on the last-fired slot's reload
            r["slot"] = slot; r["from"] = prev; r["mag"] = mag; r["cap"] = (self._spawn_ammo().get(slot) or [None])[0]
            self._end_reload("last_fired")
        if (self.reloading and self.reloading.get("soft") and prev is not None and not own_echo and not lcd and mag > prev
                and slot != self.reloading["slot"] and slot < 2):
            # F650 (ammo.js `onAmmo`): the gun's own lever reloaded its latch slot; the phone's reload of the weapon in hand goes on
            self._prev_ammo[slot] = mag
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            self._lever_undo_gain(slot, mag)   # ammo.js `leverUndoGain` (Codex pass r3)
            self._log(f"the gun's lever reloaded slot {slot}; the phone reloads slot {self.reloading['slot']}", "info")
            return
        if self.reloading and prev is not None and not own_echo and not last_fired_reload:
            if mag > prev:
                if slot != self.reloading["slot"]:
                    # F542 (ammo.js `onAmmo`): the reload follows the slot whose magazine rises, as the gun reloads it
                    r = self.reloading
                    self._log(f"reload moved from slot {r['slot']} to gun slot {slot}", "info")
                    r["slot"] = slot; r["from"] = prev; r["cap"] = (self._spawn_ammo().get(slot) or [None])[0]; r["mag"] = prev
                    # The gun's reload of another slot never moves the trigger.
                self.reloading["mag"] = mag
                self.reloading["last_gain_at"] = self.now()
                if self.reloading["cap"] is not None and mag >= self.reloading["cap"]:
                    self._end_reload("filled")
            elif mag < prev:
                # Book the outcome from the PRE-SHOT magazine (ammo.js `onAmmo`): overwriting `mag` with
                # the post-shot count first made a chain that loaded two shells and then fired read as
                # `gained: 0, ok: false` -- the exact false verdict F123 exists to prevent. The shot is not
                # part of what the reload achieved.
                self._end_reload("fired")
        # the RELOAD nag (ammo.js `onAmmo`): the magazine came back, so the dry spell is over and the RELOAD nag counts
        # from one again. Keyed on the gun's own rising count rather than on `_end_reload`, because that is what
        # "the player reloaded" means on the wire -- a shell-by-shell chain and a swap onto a loaded slot too.
        if prev is not None and mag > prev and not last_fired_reload and not old_slot_reload:
            self._dry_pulls = 0   # F542 review (ammo.js `onAmmo`): another slot's reload leaves the weapon in hand dry
        if old_slot_reload and r0 is not None:
            self._prev_ammo[slot] = mag
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            self._log(f"reload landed on slot {slot} after the swap to slot {r0['swap_to']}; the trigger stays", "info")
            return
        if last_fired_reload:
            self._prev_ammo[slot] = mag
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            self._lever_undo_gain(slot, mag)
            soft = bool(self.reloading and self.reloading.get("soft"))   # F650: the phone reloads the weapon in hand; no hint
            if not soft and not own_lever_refill and self._lever_at is not None and self.now() - self._lever_at < self.GUN_WAS_LEVER_S:
                self._fire_first = {"slot": slot, "at": self.now(), "life": self._life_queued}
            self._log(f"the gun's lever also reloaded slot {slot}, the slot fired last; the phone reloads slot {self.active_slot}" if soft
                      else f"reload landed on slot {slot}, the slot fired last; the trigger stays on slot {self.active_slot} until it fires", "info")
            return
        # ammo.js `onAmmo` (bench 2026-11-08, SR5): another loadout slot's report at the same count is no news about the
        # trigger; it books that slot's reserve and never moves the trigger
        if (not own_echo and not lcd and prev is not None and mag == prev and slot < 2 and self.active_slot < 2
                and slot != self.active_slot and not (self.switching and slot == self.switching.get("to"))):
            if reserve is not None:
                self._prev_reserve[slot] = reserve
            self._log(f"slot {slot} reported at the same count; the trigger stays on slot {self.active_slot}", "info")
            return
        moves = not own_echo and not lcd
        bound, sw = self.active_slot, self.switching
        in_flight = bool(sw and not sw.get("pu") and slot == sw["from"] and self.now() - sw["at"] < self.ALT_LATE_ROUND_S)
        if moves and prev is not None and mag < prev and slot != bound and slot < 2 and not in_flight:
            self._log(f"gun fired slot {slot}, bound {bound}", "error")
            # ammo.js `onAmmo` (bench 2026-11-29, step 25): the same wrong slot after a plain re-bind escalates to the re-equip
            rb = self._rebound
            again = bool(rb and rb["life"] == self._life_queued and rb["bound"] == bound and rb["fired"] == slot)
            a_b = self._shot_acct.get(bound)   # this round answered the press booked on the bound slot
            if a_b and a_b["fired"] > 0:
                a_b["fired"] -= 1
                if not a_b["fired"]:
                    a_b["at"] = 0.0
            if self.now() - self._rebind_at >= self.REBIND_MIN_GAP_S:
                self._rebind_at = self.now()
                self._rebound = {"life": self._life_queued, "bound": bound, "fired": slot}
                self._rebind(f"gun fired slot {slot}, bound {bound}", slot if again else None)
        elif moves and prev is not None and mag < prev and slot == bound:
            self._rebound = None   # ammo.js `onAmmo`: the bound slot fired, so the gun is right
        self._prev_ammo[slot] = mag
        if reserve is not None:
            self._prev_reserve[slot] = reserve
        if slot != self.active_slot:
            return
        self._publish_ammo(slot, mag, reserve)

    def _on_button(self, bid: int | None, state: int | None) -> None:
        """Every `$BUT` edge, press AND release -- a faithful port of engine.js `_onButton` (F123).

        `held` is the map of buttons still down (id -> the now() of the press). A repeat press with no release
        between keeps the FIRST edge. A release is OBSERVATIONAL: it must never cancel a reload, because on a
        magazine weapon the handle is let go instantly and the reload still completes ~1.4 s later."""
        if bid is None:
            return
        now = self.now()
        up = self._button_up.get(bid)
        # engine.js `_onButton` (polish r1): a press inside the bounce window undoes its release (the button is held again from
        # its first press, a held lever keeps its chain), and a clock step back is no bounce
        if (state == 1 and bid in (1, 2) and bid not in self.held and up is not None and now >= up[0]
                and round((now - up[0]) * 1000) < round(BUTTON_BOUNCE_S * 1000)):
            del self._button_up[bid]
            if up[1] is not None:
                self.held[bid] = up[1]
            if bid == 2:
                self._reload_unreleased()
            self._log(f"{'ALT' if bid == 1 else 'lever'} bounce ignored: a press {round((now - up[0]) * 1000)} ms after its release", "info")
            return
        if state == 0:
            self._button_up[bid] = (now, self.held.get(bid))
        if state == 1:
            self.held.setdefault(bid, now)
            self.last_button = {"id": bid, "state": 1, "at": now, "held_s": None}
            if bid in self._melee_buttons():
                self._melee_press_at = now; self._melee_not_ready_cue()   # F665 (engine.js `_onButton`)
            if bid == 1:
                self._alt_pressed()
            elif bid == 2:
                self._reload_pulled(lever=True)
            elif bid == 0:
                r = self.reloading   # engine.js `_onButton` (Tony 2026-11-07): a pull ends the phone's chain; written shells stay
                if self.alive and r and r.get("soft") and r.get("chain"):
                    self._end_reload("fired")
                self._pull_at = now                # engine.js `_pull`
                # engine.js `_onButton` (F542 review): a pull while this life's burst is still queued is before its `$SPAWN`,
                # so the gun still wants a pull after it (F436): it does not arm ALT for the life. The engine asks the narrower
                # `_lifeBurst.life === _lifeSeq` here; the stage's record is always this life's, so the answers agree.
                if not self._life_burst_queued():
                    self._pulled_life = self._life_queued
                self._await_shot()                 # F208 (engine.js `_onButton`)
                self._recoil_pull()                # F662 R2 (engine.js `_onButton` -> `_recoilPull`)
            return
        if state != 0:
            return
        since = self.held.pop(bid, None)
        self.last_button = {"id": bid, "state": 0, "at": now,
                            "held_s": round(now - since, 2) if since is not None else None}
        if bid == 2:
            self._reload_released(now)   # engine.js `_onButton`: every lever release (the gun's own chain wait reads it too)
        if bid == 0:
            # engine.js `_onButton`: the release of a pull that fired; the gun's rebind delay counts from it (`_gun_swap_ready_at`)
            if (self._last_shot_life == self._life_queued and self._last_shot_at is not None and since is not None
                    and self._last_shot_at >= since):
                self._gun_live_end = {"at": now, "shot_at": self._last_shot_at, "life": self._life_queued}
            self._recoil_release()   # S54 + F663 (engine.js `_onButton` -> `_recoilRelease`)

    def _alt_reloads(self) -> bool:
        """engine.js `_altReloads`: Easy Reload on a one-weapon kit keeps ALT on fn 97 and the lever on 98 (bench 2026-11-14)."""
        return self._easy_reload() and self._slot_count() < 2

    def _easy_reload(self) -> bool:
        """engine.js `_easyReload()`: `loadout.overrides.easy_reload` is the live shape; the `alt_reload`
        perk effect is the pre-move shape, kept readable for a bundle compiled before S50."""
        lo = (self.player or {}).get("loadout") or {}
        if (lo.get("overrides") or {}).get("easy_reload"):
            return True
        pk = self._catalog_row("perk_catalog", "perk_id", lo.get("perk"))
        return bool((pk or {}).get("effects", {}).get("alt_reload"))

    def _alt_pressed(self) -> None:
        """ammo.js `altPressed`: move the slot now, then bind its trigger after its swap time."""
        if not (self.spawned and self.alive):
            return
        if self._slot_count() < 2:
            if self._easy_reload():
                self._reload_pulled()
            return
        if self.reloading:
            self._end_reload("swapped")
        now, source, target = self.now(), self.active_slot, self._next_alt_slot()
        seconds = self._alt_lock_s(target)
        held = self._bind_due is not None
        self.switching = {"at": now, "from": source, "to": target, "s": seconds}
        due = self._bind_due = {"slot": target, "at": now + seconds, "life": self._life_queued}
        self._spawn_task(self._bind_wake(due))
        self._last_loadout = target
        self.active_slot = target; self._pull_at = None
        self._recoil_arm("swap")
        self._show_slot_ammo(target)
        if not held:
            self._hold_trigger(f"ALT: swap to slot {target}")
        self._swap_sound(target)
        self._log(f"ALT: swap from slot {source} to slot {target}; the trigger binds in {seconds * 1000:g} ms", "info")

    def _alt_lock_s(self, to: int) -> float:
        """ammo.js `altLockMs`: hold for the target's tok15, else the swap window, in seconds."""
        row = next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{to},")), None)
        tok = row.split(",")[16] if row and len(row.split(",")) > 16 else ""
        return int(tok) / 1000 if tok.isdigit() and int(tok) > 0 else self._switch_window_s()

    def _note_disarm(self, slots) -> None:
        """ammo.js `noteDisarm`: a disarm left these slots at 0 on the gun, outside the account."""
        for sl in slots:
            self._disarm_note[int(sl)] = 0

    def _alt_cycle(self) -> list[int]:
        """ammo.js `altCycle`: pickup slots stay outside the loadout ALT cycle."""
        return [0, 1] if self._slot_count() >= 2 else [0]

    def _next_alt_slot(self) -> int:
        """ammo.js `nextAltSlot`: a heavy returns through the last loadout slot."""
        cycle = self._alt_cycle()
        current = self.active_slot if self.active_slot in cycle else self._last_loadout
        index = cycle.index(current) if current in cycle else -1
        return cycle[0] if index < 0 else cycle[(index + 1) % len(cycle)]

    def _switch_window_s(self) -> float:
        """engine.js `switchWindowMs()`, in SECONDS: the bundle's real `$WEAP` tok15 when it carries one,
        else the stock 850 ms scaled by the perk's `switch_mult`."""
        ms = self.bundle.get("swap_ms")
        if ms and float(ms) > 0:
            return float(ms) / 1000
        sm = self.perk_effects(((self.player or {}).get("loadout") or {}).get("perk")).get("switch_mult")
        return self.SWITCH_MAX_S * (float(sm) if sm and float(sm) > 0 else 1.0)

    def _swap_window_s(self) -> float:
        """ammo.js `swapWindowMs`: the current swap's own duration, else the host window; an ALT swap stays up until the gun can
        fire its target (Tony 2026-11-09, `_gun_swap_ready_at`). PURE."""
        sw = self.switching
        own = sw["s"] if sw and sw.get("s", 0) > 0 else self._switch_window_s()
        return max(own, self._gun_swap_ready_at(sw) - sw["at"]) if sw and not sw.get("pu") else own

    def _swap_held_capped(self, now: float) -> bool:
        """engine.js `_swapHeldCapped`: SWAP_HELD_MAX_S ended a live pull the stage still reads as held. PURE."""
        st, down = self._last_shot_at, self.held.get(0)
        return (st is not None and self._last_shot_life == self._life_queued and down is not None and down <= st
                and now >= st + SWAP_HELD_MAX_S)

    def _gun_swap_ready_at(self, sw: dict, now: float | None = None) -> float:
        """engine.js `_gunSwapReadyAt` (Tony 2026-11-09, option 1; gunmodel.js `readyAt`): the later of the gun reading the swap's
        bind (its send plus the air time; before the write, its due time plus the air time; while unsent, now plus the air time)
        and the rebind delay (the release of the last pull that fired plus the tok15 of the gun's selected slot), in seconds.
        No rebind delay to the slot the gun last fired while bound, or once the target has fired since the ALT. PURE."""
        now = self.now() if now is None else now
        to, due, b = sw.get("to"), self._bind_due, self._gun_bind_at
        if due and due["slot"] == to:
            at = due["at"] + GUN_SPAWN_AIR_S
        elif b and b["slot"] == to and b["at"] >= sw["at"]:
            at = max(b["at"], now + GUN_SPAWN_AIR_S) if b["pending"] else b["at"]
        else:
            at = sw["at"] + (sw.get("s") or 0) + GUN_SPAWN_AIR_S
        st, ss = self._last_shot_at, self._last_shot_slot
        if (to is not None and st is not None and ss is not None and self._last_shot_life == self._life_queued
                and self._gun_sel != to and not (ss == to and st >= sw["at"])):
            r, down = self._gun_live_end, self.held.get(0)
            if down is not None and down <= st:
                end = min(now, st + SWAP_HELD_MAX_S)   # a live pull still held: it has not ended (a lost release ends it)
            elif r and r["life"] == self._life_queued and r["shot_at"] >= st:
                end = r["at"]
            else:
                end = st    # a lost release: the round itself
            sel = to if self._reequip_row(to, self._bmap_sent) else self._weap_out if self._weap_out is not None else ss
            at = max(at, end + self._alt_lock_s(sel))
        return at

    def _bind_if_due(self, now: float) -> None:
        """ammo.js `bindIfDue`: bind the trigger to the swap's target once `_bind_due` is reached."""
        b = self._bind_due
        if not b or round(now * 1000) < round(b["at"] * 1000):
            return
        if b["life"] == self._life_queued and self._gun_reload_holds(now):
            self._wait_for_gun_reload(b)
            return
        self._bind_due = None
        if b["life"] == self._life_queued:
            self._bind_trigger(b["slot"], b.get("why") or f"ALT: swap to slot {b['slot']}")

    def _bind_when_gun_ready(self, slot: int, why: str) -> None:
        """ammo.js `bindWhenGunReady`: bind now, or hold the trigger until the gun's own reload of another slot ends."""
        if not self._gun_reload_holds():
            self._bind_trigger(slot, why)
            return
        due = self._bind_due = {"slot": slot, "at": self.now(), "life": self._life_queued, "why": why}
        self._wait_for_gun_reload(due)

    def _lever_wait_note(self, now: float) -> dict | None:
        """ammo.js `leverWaitNote` (bench 2026-11-29, step 25): at a lever the gun reloads the slot that fired last (slot 0
        after a spawn) when it has room and reserve. The note's `wait` half, or None. PURE."""
        a = self.active_slot
        if self._slot_count() < 2 or a not in (0, 1):
            return None
        # the slot fired last, or pulled dry last (the gun's latch moves on both), else slot 0
        ls, d = self._last_shot_slot, self._last_dry
        shot_at = self._last_shot_at if ls is not None and ls < 2 and self._last_shot_life == self._life_queued else None
        dry = d if d and d["life"] == self._life_queued and d["slot"] < 2 else None
        s = dry["slot"] if dry and (shot_at is None or dry["at"] > shot_at) else (ls if shot_at is not None and ls is not None else 0)
        acct = self._shot_acct.get(s)   # ammo.js `leverWaitNote` (review r3): a round asked for and not yet reported has left
        owed = int(acct["fired"]) if acct and self._acct_outstanding(s) else 0
        cap, seen, res = self._ammo_by_slot().get(s), self._prev_ammo.get(s), self._prev_reserve.get(s)
        mag = None if seen is None else seen - owed
        if cap is None or mag is None or res is None or mag >= cap or not res > 0:
            return None   # the gun reloads nothing, or the phone has not seen the counts (the stage has no heat lock, F226)
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[s] if s < len(ws) else None) or {}
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}
        energy = bool(w) and is_energy_class(row.get("weapon_class"), w.get("weapon_id"))
        shell_s = self._gun_hold_s(self._reload_s(s), energy)
        chain = row.get("reload_type") == "chain"   # a held chain holds the wait while the lever does, up to one hold a shell
        return {"slot": s, "bound": a, "until": now + shell_s,   # a bind that waits wakes at `until`
                "chain": chain, "cap": cap, "shell_s": shell_s, "lever_held": chain, "cap_until": now + shell_s * (cap - mag), "owed": owed}

    def _gun_reload_holds(self, now: float | None = None) -> bool:
        """ammo.js `gunReloadHolds`: the gun's own reload may still run, so every bind waits. PURE."""
        g, now = self._lever_part("wait"), self.now() if now is None else now
        return bool(g and self._lever_life() == self._life_queued and (now < g["until"] or (g["lever_held"] and now < g["cap_until"])) and self.alive)

    def _wait_for_gun_reload(self, due: dict) -> None:
        """ammo.js `waitForGunReload`: keep the trigger held for a due bind until the gun's reload ends."""
        g = self._lever_part("wait")
        if not g:   # ammo.js `waitForGunReload`: no wait, so bind on the due time
            self._spawn_task(self._bind_wake(due))
            return
        due["at"] = max(due["at"], g["cap_until"] if g["lever_held"] else g["until"])
        if not due.get("reload_wait"):
            due["reload_wait"] = True
            due["wait_from"] = self.now()
            self._log(f"the bind of slot {due['slot']} waits for the gun's own reload of slot {g['slot']} (bench 2026-11-29)", "info")
        self._spawn_task(self._bind_wake(due))

    def _gun_reload_ended(self, why: str) -> None:
        """ammo.js `gunReloadEnded`: the gun's reload is over; a bind that waited for it goes out now."""
        if not self._lever_part("wait"):
            return
        self._end_lever("wait")
        b = self._bind_due
        if b and b.get("reload_wait"):
            self._log(f"the gun's reload ended ({why}); bind slot {b['slot']}", "info")
            b["at"] = self.now()
            self._bind_if_due(b["at"])

    async def _bind_wake(self, due: dict, again: bool = True) -> None:
        """ammo.js `bindWake` (bench 2026-11-14): the bind goes out when it is due, not at the next poll. A retarget or a
        cancel retires this wake; the poll still binds as the fallback."""
        await self.sleep(max(0.0, due["at"] - self.now()))
        if self._bind_due is not due:
            return
        if round(self.now() * 1000) < round(due["at"] * 1000):
            if again:
                await self._bind_wake(due, False)
            return
        self._bind_if_due(self.now())

    def _switch_tick(self) -> None:
        """ammo.js `switchTick`: bind a due target and close the swap display after its window."""
        now = self.now()
        self._bind_if_due(now)
        sw = self.switching
        if not sw or round((now - sw["at"]) * 1000) <= round(self._swap_window_s() * 1000):
            return
        pu, to = bool(sw.get("pu")), sw["to"]
        self.switching = None
        if not pu:
            self.last_switch_s = round((now - sw["at"]) * 1000) / 1000
        if not pu and self._swap_held_capped(now):   # engine.js `_swapHeldCapped`: probably a lost trigger release
            self._log("swap timer: a held pull hit the 5 s cap (SWAP_HELD_MAX_MS): its trigger release was probably lost", "error")
        if not pu and to == self.active_slot:
            self._show_slot_ammo(to)
        self._log(f"pickup switch card to slot {to} closed after {self._swap_window_s() * 1000:g}ms" if pu
                  else f"swap to slot {to} done", "info")

    def _sir_fns(self) -> dict[str, int] | None:
        """F354 (engine.js `_sirFns`): `proto:subtype` -> the `$SIR` row function of this bundle's table (the head rows,
        then the first `sir_pool` take; the last row for a cell wins), or None when the bundle has no `$SIR` row."""
        b = getattr(self, "bundle", None)
        if self._sir_fns_for is b and b is not None:
            return self._sir_fns_map
        out: dict[str, int] | None = None
        pool = (b or {}).get("sir_pool") or []
        for rows in ((b or {}).get("head"), pool[0] if pool else None):
            for row in rows or []:
                if not isinstance(row, str) or not row.startswith("$SIR,"):
                    continue
                t = row.split(",")
                try:
                    fn, key = int(t[4]), f"{int(t[1])}:{int(t[2])}"
                except (ValueError, IndexError):
                    continue
                out = out or {}
                out[key] = fn
        self._sir_fns_for, self._sir_fns_map = b, out
        return out

    def _pain_proto(self) -> int | None:
        """F354 (engine.js `_onHp`'s `hl`): the damaging word's protocol while it is inside DEATH_LATCH_MS, else the raw
        last `$HIR`'s (a lost damaging word: the latch fallback)."""
        if self._dmg_hir is not None and self.now() - self._dmg_hir[1] <= DEATH_LATCH_MS / 1000:
            return self._dmg_hir[0]
        return self._last_hir_proto

    def _team_credit(self) -> int | None:
        """A65 (F354, engine.js `_death` `teamCredit`): the team a death credits with no player, or None. The damaging
        hit was lost: no damaging word is newer than the last hit and fresh, and the killing source (the last hit while
        fresh, else the raw latch) is a no-pool word. Our own team's word, or FFA, credits nobody."""
        now, latch = self.now(), DEATH_LATCH_MS / 1000
        hw, lw = self._hit_word, self._hir_word
        dl_fresh = self._dmg_hir is not None and now - self._dmg_hir[1] <= latch and (hw is None or self._dmg_hir[1] > hw["at"])
        if dl_fresh:
            return None
        src = hw if hw is not None and now - hw["at"] <= latch else (lw if lw is not None and now - lw["at"] <= latch else None)
        if src is None or not src.get("no_pool") or not src.get("num") or src.get("team") is None:
            return None
        if self.profile.get("mode") == "ffa" or src["team"] == int(self.profile.get("tid", -1)):
            return None
        teams = ((getattr(self, "config", None) or {}).get("teams")) or []
        if not any(int(t.get("tid", -1)) == int(src["team"]) for t in teams):
            return None                         # engine.js `rosterTeam`: only a team on this match's roster
        return int(src["team"])

    def _non_damaging(self, proto: int | None, subtype: int | None) -> bool:
        """F354 (engine.js `_nonDamaging`): this word's cell moves no pool or grants one (`_SIR_NO_POOL`, `_SIR_GRANT`).
        With no rows, only the EMP while stun is on."""
        if proto is None:
            return False
        fns = self._sir_fns()
        if fns is not None:
            fn = fns.get(f"{proto}:{subtype}")
            return fn is not None and (fn in _SIR_NO_POOL or fn in _SIR_GRANT)
        return proto == 8 and (self.stun_enabled or self._emp_word(proto, subtype))

    def _emp_spec(self) -> dict | None:
        """engine.js `_empSpec`: the bundle's `emp` block ({cooldown_s, duration_s}) when a player holds the EMP perk."""
        e = (getattr(self, "bundle", None) or {}).get("emp")
        return e if isinstance(e, dict) and (e.get("cooldown_s") or 0) > 0 and (e.get("duration_s") or 0) > 0 else None

    def _emp_stun_ms(self) -> int:
        """engine.js `_empStunMs`: `emp.duration_s`, never shorter than the gun's own fn-23 blind (SMOKE_MS)."""
        e = self._emp_spec()
        return max(int(e["duration_s"]) * 1000 if e else 0, SMOKE_MS)

    def _emp_friendly(self, team: int | None) -> bool:
        """engine.js `_empFriendly`: an EMP word from my own team in a team match. The stage has no roster, so it reads the
        word's team field; FFA (and one-team LMS or extraction) has no teammates."""
        c = getattr(self, "config", None) or {}
        mode = c.get("mode") or self.profile.get("mode")
        if mode == "ffa" or (mode in ("lms", "extraction") and len({int(t.get("tid", -1)) for t in c.get("teams") or []}) < 2):
            return False
        return team is not None and team == int(self.profile.get("tid", -1))

    def _emp_word(self, proto: int | None, subtype: int | None) -> bool:
        """engine.js `_empWord`: a `$HIR` on the EMP perk's <8,1> cell, in a match whose guns carry its row."""
        return proto == 8 and subtype == 1 and self._emp_spec() is not None

    # ---- F15 / A20: the host-driven STUN (EMP), a faithful port of engine.js `_stun` / `_stunRestore` ------------
    @property
    def stun_enabled(self) -> bool:
        """engine.js `stunEnabled`: `config.stun` present (an object; `{}` = the default) = the EMP cell is a stun."""
        return isinstance(self.config.get("stun"), dict)

    @property
    def stun_s(self) -> float:
        """engine.js `stunMs` in SECONDS: `config.stun.duration_s` when positive, else STUN_DEFAULT_S."""
        try:
            d = float((self.config.get("stun") or {}).get("duration_s") or 0)
        except (TypeError, ValueError):
            d = 0.0
        return d if d > 0 else STUN_DEFAULT_S

    def _ammo_short(self, item: dict) -> dict[int, list] | None:
        """powerup-player.js `_ammoShort` (AMMO pickup, 2026-10-18): {slot: [live mag, new reserve, added]} for each loadout slot
        (0 and 1, never melee or a pickup weapon) whose reserve is under its spawn reserve, else None. `refill` "reserve" or
        "spawn" (or anything that is not a positive integer) fills to the spawn reserve; an integer N adds N, capped there.
        Pinned with the phone by app/test/fixtures/ammo-grant-cases.json."""
        spawn, live = self._spawn_ammo(), self._live_ammo()
        r = item.get("refill")
        # JS `Number.isInteger`: 3.0 from JSON is an integer there, a boolean never is
        n = int(r) if isinstance(r, (int, float)) and not isinstance(r, bool) and float(r).is_integer() and r > 0 else None
        out: dict[int, list] | None = None
        for slot in (0, 1):
            if not spawn.get(slot) or not live.get(slot):
                continue
            cap, cur = spawn[slot][1], live[slot][1] or 0   # JS: a null reserve compares as 0
            if not (cap is not None and cap > cur):
                continue
            to = min(cap, cur + n) if n is not None else cap
            (out := out if out is not None else {})[slot] = [live[slot][0], to, to - cur]
        return out

    async def grant_ammo(self, item: dict, retry: bool = False) -> dict | None:
        """powerup-player.js `grantAmmo`, as a hand-driven stage action (the stage has no pickup claim or presence): one
        `$AMMO,<slot>,<live mag>,<new reserve>,1` per short slot, slot order, so the magazine is kept. The account and the
        previous counts take the new reserve first, so the gun's echo is bookkeeping (F259/F460). The phone writes once and
        settles a failure itself (F589 below). The phone also gives
        a held heavy's `back` reserve the refill; the stage has no held heavy, so that half waits for one.
        F589: a failed write on the same life takes the refill back where the reserve is still the booked one, then grants
        once more from the counts held then, never over a reload (powerup-player.js `grantAmmo`'s `settled`)."""
        name = str(item.get("name") or "AMMO")
        if not (self.spawned and self.alive):   # the phone grants only after an alive claim (Opus review)
            self._log(f"powerup: {name} grant refused: the player is not alive", "info")
            return None
        # milestone review (powerup-player.js `_claimTick`): the phone holds a claim while the gun is stunned (its $AMMO 0,0
        # would be undone), reloading (the write would undo the gun's refill) or mid ALT swap; so does the stage
        held = "stunned" if self.stunned else "reloading" if self.reloading else "swapping" if self.switching and not self.switching.get("pu") else None
        if held:
            self._log(f"powerup: {name} grant held: the gun is {held}", "info")
            return None
        short = self._ammo_short(item)
        if not short:
            self._log(f"powerup: {name} grant, but every slot is full", "info")
            return None
        frames: list[str] = []
        refilled: dict[int, int] = {}
        for slot in sorted(short):
            mag, res, add = short[slot]
            self._acct_wrote(slot, mag, res)
            self._prev_ammo[slot] = mag
            self._prev_reserve[slot] = res
            frames.append(f"$AMMO,{slot},{'null' if mag is None else mag},{res},1,*")
            refilled[slot] = add
        life = self._life_queued
        if await self.write(frames, f"powerup: {name} +{sum(refilled.values())} reserve{' (retry)' if retry else ''}") is False:
            if not (self.alive and self._life_queued == life):
                self._log(f"powerup: {name} grant write failed; a new life since, nothing to undo", "info")
            else:
                for slot, (_mag, to, add) in short.items():
                    if self._prev_reserve.get(slot) == to:
                        self._prev_reserve[slot] = to - add
                busy = self.stunned or self.reloading or (self.switching and not self.switching.get("pu"))   # the phone also stands down off LIVE, off the link, and for a reconcile or a resync
                if not retry and not busy:
                    self._log(f"powerup: {name} grant write failed; granting again from the counts now", "warn")
                    return await self.grant_ammo(item, retry=True)
                self._log(f"powerup: {name} grant write failed; the refill is off the books, not retried", "warn")
        if self.active_slot in short:
            self._show_slot_ammo(self.active_slot)
        return {"refilled": refilled}

    def _spawn_ammo(self) -> dict[int, list[int]]:
        """{slot: [mag, reserve]} straight from the bundle's spawn $AMMO frames -- what a slot that never fired holds."""
        out: dict[int, list[int]] = {}
        for f in self.bundle.get("spawn") or []:
            if str(f).startswith("$AMMO,"):
                t = str(f).split(",")
                out[_tok_int(t, 1) or 0] = [_tok_int(t, 2) or 0, _tok_int(t, 3) or 0]
        return out

    def _live_ammo(self) -> dict[int, list[int | None]]:
        """ammo.js `liveAmmo`: {slot: [mag, reserve]} the gun holds now -- the node's magazine account
        (F259), else the spawn frame's."""
        spawn = self._spawn_ammo()
        live: dict[int, list[int | None]] = {}
        for slot in spawn:
            # F259: the node's own account, never the last `$ALCD` -- a round fired between that frame and this
            # restore would otherwise be handed straight back when the stun lifts.
            mag, res = self._acct_live(slot), self._prev_reserve.get(slot)
            live[slot] = [mag if mag is not None else spawn[slot][0], res if res is not None else spawn[slot][1]]
        return live

    def _stun(self, emp_s: float | None = None) -> None:
        """A proto-8 `$HIR` under `config.stun`, on a live gun: write `$AMMO,<slot>,0,0,1,*` for every live slot,
        plus `STUN_PLAY` PLAY_SETTLE_S later (engine.js `_stun`, F681), and snapshot the
        LIVE mag/reserve per slot (the last `$ALCD`, else the spawn frame's) to restore. A second word EXTENDS
        `until` and writes nothing. Nothing else moves: fn 24 is a status row, no `$HP` follows."""
        if (emp_s is None and not self.stun_enabled) or not (self.spawned and self.alive):
            if emp_s is None and not self.stun_enabled:
                self._log("EMP word (proto 8): no stun -- this game has no config.stun (the $SIR row is the stock plain-damage cell)", "info")
            return
        now = self.now()
        s = self.stun_s if emp_s is None else emp_s   # an EMP perk word carries the perk's own length
        self._native_accuracy_hold("EMP fn-23", self._now_ms() + SMOKE_MS)   # S55 (engine.js `_stun`): the EMP's fn 23 owns t4
        if self.stunned:
            self.stunned["until"] = max(self.stunned["until"], now + s)
            self._log(f"⚡ stun extended: {math.ceil(self.stunned['until'] - now)} s left", "info")
            return
        live = self._live_ammo()
        self._end_lever("undo")   # engine.js `_stun` (review 2026-11-06 r2): the disarm cuts the gun's own reload
        if self.reloading:
            self.reloading["cut"] = True   # engine.js `_stun` (Codex 2026-11-08): the takeover of a cut reload holds no ALT
        self.stunned = {"at": now, "until": now + s, "ammo": live}
        self._note_disarm(list(live))   # engine.js `_stun`: the restore's answers can still carry these zeros
        # F681 (engine.js `_stun`): X17 follows the zeros PLAY_SETTLE_S later, never in the same burst (`settle_rows`)
        stun = self.stunned   # engine.js `_stun` review: a stun that ended inside the wait gets neither part
        self._spawn_task(self.write([f"$AMMO,{slot},0,0,1,*" for slot in live] + [STUN_PLAY], f"stun: disarm {s:g} s", gap_ms=60,
                                    settle_rows=True, should_send=lambda: self.stunned is stun))
        self._hold_accuracy_writes("stun disarm")   # engine.js `_stun`: a `$WEAP` + `$AMMO` restore would re-arm the gun mid-stun
        self._moment = ("stunned", now)
        self._event_now("stunned")     # A11 presentation hook: no-op until a profile carries a `stunned` cue/burst
        self._log(f"⚡ stunned {s:g} s -- live counts held for the restore: {live}", "warn")

    def _stun_restore(self, why: str) -> None:
        """End the stun. Only an EXPIRY on a live, linked gun writes the restore (once, from the snapshot); every
        other reason (death, end) leaves the re-arm to the path that owns it (the revive's own `$AMMO`)."""
        st = self.stunned
        if not st:
            return
        self.stunned = None
        if why == "expired":
            self._stop_stun_clip()
        if why == "expired" and self.alive and self.connected:
            rows = self._acct_wrote_rows([f"$AMMO,{slot},{mag},{res},1,*" for slot, (mag, res) in st["ammo"].items()])   # bug 3a
            self._spawn_task(self._write_ammo(rows, "stun over: restore live ammo", gap_ms=60))
            self._hold_accuracy_writes("stun restore")
            self._moment = ("stun_over", self.now())
            self._event_now("stun_over")
        self._log(f"stun over ({why})", "info")

    def _stop_stun_clip(self) -> None:
        """engine.js `_stopStunClip` (F678): an expiry stops the stun clip X17 with one `$PLAYX,0,*` while it still plays,
        so a "Shields charging" line queued behind it is said inside its status TTL. X17 rides the interrupt slot, so it
        plays from when it was sent: it still plays when less than its length has passed since then and no
        interrupt-slot clip came after it. A hit sound queues behind it and does not count. The stop carries no `$PLAY`,
        so the play lock never holds it. The test runs again at the send point, after any write ahead of it on the link,
        and the model drops X17 (`cut_at`) only when the stop goes. F678 (bench 2026-11-22): no `$PLAY` for PLAY_SETTLE_S
        after the stop (`_play_hold_until`), from the call and again from the send: the stop swallowed the next line."""
        if not self.connected or self._stun_clip_ix() < 0:
            return
        self._play_hold_until = max(self._play_hold_until, self.now() + PLAY_SETTLE_S)

        def sent(_frame: str) -> None:
            self._play_hold_until = max(self._play_hold_until, self.now() + PLAY_SETTLE_S)
            ix = self._stun_clip_ix()
            if ix >= 0:
                self._gun_audio.cut_at(ix, self._now_ms())

        self._spawn_task(self.write([PLAYX], "stun over: stop the stun clip X17", gap_ms=0, model=False,
                                    should_send=lambda: self._stun_clip_ix() >= 0, on_frame_sent=sent))

    def _stun_clip_ix(self) -> int:
        """engine.js `_stunClipIx`: the model index of X17 while it still plays on the gun, else -1."""
        now = self._now_ms()
        g = self._gun_audio
        g._prune(now)
        sid = _cue_id(STUN_PLAY)
        ix = max((i for i, c in enumerate(g.clips) if c["id"] == sid), default=-1)
        if ix < 0 or g.clips[ix]["at"] + g.clips[ix]["ms"] <= now or any(c.get("irq") for c in g.clips[ix + 1:]):
            return -1
        return ix

    # ---------- S42/F259: node-driven recoil, the `$TMP` t4 accuracy writer (engine.js `_recoil*`) ----------
    # A port, method for method, of engine.js's writer. Every weapon ships t21 == t22 == 100 (the native walk is
    # off, F230), so the node drives absolute `$TMP` t4 from the shot stream it already watches (`_acct_spent`).
    # Recoil is a SHORT LADDER OF STATES: crisp, degraded once the burst reaches `after_shots`, heavy once it
    # reaches `heavy_after`, and back to crisp in ONE write once the trigger has been quiet for `settle_ms`.
    #
    # ⚠ THE PROPERTY TO PROTECT (engine.js): the number of writes follows the number of STATE CHANGES, never the
    # number of rounds. A burst of any length costs at most three short t4 writes.
    #
    # Times here are WHOLE MILLISECONDS off `self._now_ms()` (see the ACC_* constants), so every comparison sits on
    # the same boundary as the phone's. The engine names map one to one (`_recoilArm` is `_recoil_arm`), and the
    # model's fields are the engine's in snake case (`lastShotAt` is `last_shot_at`).
    def _recoil_poll_tick(self) -> None:
        """Where `poll()` runs `_recoil_tick`, and the one place the stage's tick is not the phone's.

        engine.js `tick()` runs `_recoilTick` on its CLOCK, after the frames that arrived, and BEFORE
        `am.reloadTick` and `am.switchTick`, so a reload or a swap that ends in a tick still holds the writer
        in that tick, and the next tick writes. The stage's `_reload_tick`/`_switch_tick` run at the top of
        `poll()`, so this runs ahead of them. And `poll()` is also the fake link's frame handler: a poll
        that is about to drain a new frame is that frame's handler, not a tick (engine.js never ticks per
        `$ALCD`, so a guard a frame has just cleared, such as `shotInFlight`, waits for the next tick there).
        So this skips a poll with undrained frames waiting. On a real link `_on_frame` has already handled
        every frame, so each poll is a tick."""
        is_up = getattr(self.mgr, "is_connected", None)
        if is_up is not None and not is_up(self.alias):
            return   # the drop below handles this poll; engine.js's writer stands down on `ble`
        try:
            ev = self.mgr.get_events(self.alias, since_seq=self._last_seq)
        except Exception:
            return
        if any(e.get("direction") == "rx" and int(e.get("seq", 0)) > self._reacted_seq for e in ev.get("events", [])):
            return
        self._recoil_tick(self._now_ms())

    @property
    def recoil_enabled(self) -> bool:
        """engine.js `recoilEnabled`: default ON, and only an explicit `config.recoil: false` turns it off."""
        return not self.config or self.config.get("recoil") is not False

    def _active_weapon_id(self) -> str | None:
        """engine.js `_activeWeaponId`: the ACTIVE slot's weapon id off the loadout (`ws[activeSlot] || ws[0]`)."""
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[self.active_slot] if 0 <= self.active_slot < len(ws) else None) or (ws[0] if ws else None)
        return w.get("weapon_id") if w else None

    def _hold_accuracy_writes(self, why: str) -> None:
        """engine.js `_holdAccuracyWrites`: stand the writer down for ACC_HOLD_MS while another write owns the gun.
        A verify still open is DROPPED (an `$ALCD` answering that write proves nothing about ours), and only then is
        the model marked dirty, because dropping it is what leaves the last write unconfirmed."""
        self._acc_hold_until = self._now_ms() + ACC_HOLD_MS
        self._acc_hold_why = why
        r = self._recoil
        if not r:
            return
        dropped_verify = r["pending_write_at"] != 0
        r["pending_write_at"] = 0; r["retried"] = False
        if not r["disabled"] and dropped_verify:
            r["dirty"] = True
        self._log(f"accuracy writes held {ACC_HOLD_MS} ms -- {why}", "info")

    def _recoil_profile(self, row: dict | None) -> dict | None:
        """engine.js `_recoilProfile`: the three-state shape off the catalogue ROW (its `recoil` block plus `dmg`, under
        `stats` or flat). A row's `crisp`/`degraded`/`heavy`/`after_shots`/`after_heavy`/`settle_ms` win outright; a
        row that omits one derives it: crisp is the ceiling, heavy the floor, degraded halfway (rounded down), the
        rungs from RECOIL_CLEAN_ROUNDS and RECOIL_HEAVY_EXTRA_ROUNDS scaled by RECOIL_REF_DMG / dmg, and the settle
        from RECOIL_SETTLE_MIN_MS or `recover_ms`, whichever is longer. A weapon that cannot degrade returns None.
        The JS number rules are kept (`_js_plus`, `_js_round`), NaN included. PURE."""
        if not isinstance(row, dict):
            return None
        r = row.get("recoil")
        if not r:
            return None

        def pick(a: str, b: str):   # `r.a != null ? r.a : r.b`, with a missing `b` read as `undefined`
            return r[a] if r.get(a) is not None else r.get(b, _UNDEF)

        crisp = _js_plus(pick("crisp", "ceiling"))
        bottom = _js_plus(pick("heavy", "floor"))   # the ladder's floor: `heavy` once the catalogue declares it
        if not (crisp > 0) or not (bottom < crisp):
            return None
        stats = row.get("stats") or {}
        dmg = _js_plus(stats["dmg"] if stats.get("dmg") is not None else row.get("dmg", _UNDEF))
        dmg = 0 if math.isnan(dmg) else dmg   # `+(...) || 0`
        k = RECOIL_REF_DMG / dmg if dmg > 0 else 1
        clean = max(2, _js_round(RECOIL_CLEAN_ROUNDS * k))   # clean rounds before the burst earns a rung
        derived_after = clean + 1                             # the round that DOES earn one
        after = _js_round(_js_plus(r["after_shots"] if r.get("after_shots") is not None else derived_after))
        settle_raw = _js_plus(pick("settle_ms", "recover_ms"))
        settle = max(RECOIL_SETTLE_MIN_MS, 0 if math.isnan(settle_raw) else settle_raw)
        if not (after > 0):
            return None
        mid = _js_round(_js_plus(r["degraded"] if r.get("degraded") is not None else math.floor((crisp + bottom) / 2)))
        # The two rungs must be DISTINCT VALUES, or the second write wastes a frame on the value the gun already
        # holds. A ladder too short to split in two collapses back to one step.
        two = mid > bottom and mid < crisp
        extra = _js_round(RECOIL_HEAVY_EXTRA_ROUNDS * k)
        derived_heavy_after = max(after + 1, clean + extra + 1)
        return {"crisp": crisp, "degraded": mid if two else bottom, "after_shots": after, "settle_ms": settle,
                "reset_on_release": r.get("reset_on_release") is True,   # F663: only an explicit true turns it on
                "recovery": _recoil_recovery(r.get("recovery")),          # F662 R2 (engine.js `recoilRecovery`)
                "heavy": bottom if two else None,
                "heavy_after": _js_round(_js_plus(r["after_heavy"] if r.get("after_heavy") is not None else derived_heavy_after)) if two else 0}

    def _recoil_arm(self, why: str) -> None:
        """engine.js `_recoilArm`: (re)arm the model for the ACTIVE weapon at a spawn, a revive or a swap, each a point
        where the gun's own accuracy is known (or assumed) to be back at that weapon's crisp value. A weapon with no
        usable profile, or recoil off, arms nothing -- unless a modifier inherited from the last weapon must be
        cleared (t4 survives `$WEAP`). The compiled t21 is compared with the profile's crisp value, and a difference
        marks the model dirty so the first write asserts it."""
        if not self.spawned:   # an ended or panicked gun (the teardown clears `spawned` first) arms nothing
            self._recoil = None
            return
        prior_offset = self._accuracy_offset
        self._recoil = None
        wid = self._active_weapon_id()
        row = self._catalog_row("weapon_catalog", "weapon_id", wid) if wid else None
        p = self._recoil_profile(row) if self.recoil_enabled else None
        baked = self._head_accuracy(self.active_slot)
        base = baked if baked is not None else 100
        target = p["crisp"] if p else base
        offset = target - base
        force = why == "reconcile"   # an app restart cannot know the t4 already on the gun (the stage has no reconcile)
        if not p and not force and prior_offset == offset:
            return
        self._recoil = {
            "weapon_id": wid, "slot": self.active_slot, "crisp": target, "degraded": p["degraded"] if p else target,
            "after_shots": p["after_shots"] if p else 0, "settle_ms": p["settle_ms"] if p else RECOIL_SETTLE_MIN_MS,
            "reset_on_release": bool(p and p["reset_on_release"]),
            "recovery": p["recovery"] if p else None, "released_at": 0, "recover_ms": 0,
            "heavy": p["heavy"] if p else None, "heavy_after": p["heavy_after"] if p else 0, "model": bool(p), "base": base,
            "value": target, "state": "crisp", "burst": 0, "dirty": force or prior_offset != offset,
            "last_shot_at": 0, "last_write_at": 0, "last_write_value": None, "pending_write_at": 0,
            "last_seen_acc": None, "retried": False, "disabled": False, "give_up": False,
        }
        if p and baked is not None and baked != self._recoil["crisp"]:
            self._recoil["dirty"] = True
            self._log(f"recoil: the compiled $WEAP holds accuracy {baked}, the weapon's crisp value is "
                      f"{self._recoil['crisp']} -- asserting it ({why})", "info")

    def _head_accuracy(self, slot: int) -> float | int | None:
        """engine.js `_headAccuracy`: t21 off the head's compiled `$WEAP` for `slot` (the first match), or None when
        there is no frame or the token is not a number. JS `Number()`: a BLANK token reads as 0. PURE."""
        f = next((x for x in self.bundle.get("head") or [] if isinstance(x, str) and x.startswith(f"$WEAP,{slot},")), None)
        p = f.split(",") if f else None
        if not p or len(p) <= ACC_CEILING_IDX:
            return None
        n = _js_plus(p[ACC_CEILING_IDX])
        return n if math.isfinite(n) else None

    def _recoil_step(self, n: int) -> None:
        """engine.js `_recoilStep`: `n` rounds just left the armed slot (`_acct_spent`). The BURST decides the rung, so
        a frame reporting several rounds at once lands on the rung those rounds earned in ONE write. A round that
        changes no state costs nothing. A change flushes at once: the `$ALCD` that booked it is the freshest evidence."""
        r = self._recoil
        if not r or not r["model"] or r["disabled"] or n <= 0:
            return
        now = self._now_ms()
        r["last_shot_at"] = now
        r["burst"] += n
        want = ("heavy" if r["heavy"] is not None and r["burst"] >= r["heavy_after"]
                else "degraded" if r["burst"] >= r["after_shots"] else "crisp")
        if want == r["state"]:
            return
        r["state"] = want
        r["value"] = r["heavy"] if want == "heavy" else r["degraded"] if want == "degraded" else r["crisp"]
        r["dirty"] = True
        self._recoil_flush(now)

    def _recoil_tick(self, now: int) -> None:
        """engine.js `_recoilTick` (the tick): the settle clock, then the one writer/verify flush. A quiet trigger for
        `settle_ms` forgets the burst and, from any rung, goes back to crisp in ONE step. A dead gun is left alone."""
        r = self._recoil
        if not r or not self.alive:
            return
        if r["model"] and not r["disabled"] and self._recoil_quiet(r, now):
            r["burst"] = 0
            if r["state"] != "crisp":
                r["state"] = "crisp"; r["value"] = r["crisp"]; r["dirty"] = True
        self._recoil_flush(now)

    def _recoil_quiet_ms(self, r: dict) -> int | float:
        """engine.js `_recoilQuietMs`: `settle_ms`, and for an F663 `reset_on_release` weapon the shorter of that and
        the lost-release fallback, twice the slot's fire interval plus RECOIL_RELEASE_MARGIN_MS. PURE."""
        if not r["reset_on_release"] and not r["recovery"]:
            return r["settle_ms"]
        iv = self._fire_interval_s(r["slot"])
        return r["settle_ms"] if iv is None else min(r["settle_ms"], 2 * round(iv * 1000) + RECOIL_RELEASE_MARGIN_MS)

    def _recoil_recover_ms(self, r: dict) -> float:
        """engine.js `_recoilRecoverMs` (F662 R2): `per_round_ms` per round past `after_shots`, clamped to min..max. PURE."""
        c = r["recovery"]
        return min(c["max_ms"], max(c["min_ms"], c["per_round_ms"] * max(0, r["burst"] - r["after_shots"])))

    def _recoil_quiet(self, r: dict, now: int) -> bool:
        """engine.js `_recoilQuiet`: a `recovery` weapon off crisp waits its timer from a release seen after the last round,
        or, with the release lost, from the F663 fallback after the last round. Every other weapon: `_recoil_quiet_ms`."""
        if r["recovery"] and r["state"] != "crisp":
            if r["released_at"] and r["released_at"] >= r["last_shot_at"]:
                return now - r["released_at"] >= r["recover_ms"]
            return now - r["last_shot_at"] >= self._recoil_quiet_ms(r) + self._recoil_recover_ms(r)
        return now - r["last_shot_at"] >= self._recoil_quiet_ms(r)

    def _recoil_pull(self) -> None:
        """engine.js `_recoilPull` (F662 R2): a pull before the timer runs out cancels it; the rung and the count carry.
        A timer that ran out since the last tick restores crisp first, as the tick would have (Codex review 2026-11-07)."""
        r = self._recoil
        if not r or not r["recovery"]:
            return
        now = self._now_ms()
        if r["model"] and not r["disabled"] and r["state"] != "crisp" and self._recoil_quiet(r, now):
            r["burst"] = 0; r["state"] = "crisp"; r["value"] = r["crisp"]; r["dirty"] = True
            if self.alive:
                self._recoil_flush(now)
        r["released_at"] = 0

    def _recoil_release(self) -> None:
        """engine.js `_recoilRelease`, the trigger's `$BUT,0,0`. S54: a burst still crisp is forgotten, no write.
        F663: a `reset_on_release` weapon also goes back to crisp from degraded or heavy, flushed at once through
        the normal writer, so smoke, a stun, a reload, a swap or a spawn hold still delays the write."""
        r = self._recoil
        if not r or not r["model"] or r["disabled"]:
            return
        if r["recovery"]:
            # F662 R2: a crisp burst is forgotten; a degraded or heavy one starts the hold-length timer (`_recoil_quiet`)
            if r["state"] == "crisp":
                r["burst"] = 0
                return
            r["released_at"] = self._now_ms(); r["recover_ms"] = self._recoil_recover_ms(r)
            return
        if not r["reset_on_release"]:
            if r["state"] == "crisp":
                r["burst"] = 0
            return
        r["burst"] = 0
        if r["state"] == "crisp":
            return
        r["state"] = "crisp"; r["value"] = r["crisp"]; r["dirty"] = True
        if self.alive:
            self._recoil_flush(self._now_ms())

    def _recoil_flush(self, now: int) -> None:
        """engine.js `_recoilFlush`, the single writer: judge a write in flight once its grace has run, then write a
        dirty value unless a guard holds it. A native fn-23 window, the re-send gap, and the writer's stand-down set
        (`switching`, `reloading`, `stunned`, `heat`, `accHold`, `shotInFlight`, `ble`; the stage has no
        `reconciling` or `resync`). A second failed verify gives up for the rest of the life."""
        r = self._recoil
        if not r:
            return
        if now < self._native_acc_until:
            return   # S55: native fn-23 (EMP) owns t4; never cancel it early
        if r["pending_write_at"]:
            if now - r["pending_write_at"] < ACC_VERIFY_GRACE_MS:
                return
            self._recoil_verify(now)
        if r["disabled"] or not r["dirty"]:
            return
        if r["value"] == r["last_write_value"] and now - r["last_write_at"] < ACC_WRITE_MIN_GAP_MS:
            return
        if self._stand_down(("switching", "reloading", "stunned", "heat", "accHold", "shotInFlight", "ble")):
            return
        self._recoil_write(now)
        if r["give_up"]:
            r["disabled"] = True; r["give_up"] = False

    def _recoil_verify(self, now: int) -> None:
        """engine.js `_recoilVerify`: the gun's last reported accuracy against the value written. A first mismatch
        retries once; a second restores crisp, writes it, and stops driving accuracy for the rest of the life."""
        r = self._recoil
        if r is None:   # the model went (an end, a panic) between the tick and this verify
            return
        r["pending_write_at"] = 0
        if r["last_seen_acc"] == r["last_write_value"]:
            r["retried"] = False
            return
        if not r["retried"]:
            r["retried"] = True; r["dirty"] = True
            self._log(f"recoil write unverified (wrote {r['last_write_value']}, gun answered {r['last_seen_acc']}) -- retrying", "info")
        else:
            self._log(f"recoil write failed twice (wrote {r['last_write_value']}, gun answered {r['last_seen_acc']}) -- "
                      "restoring the crisp value and stopping for this life", "warn")
            r["value"] = r["crisp"]; r["state"] = "crisp"; r["burst"] = 0; r["dirty"] = True; r["give_up"] = True

    def _recoil_write(self, now: int) -> None:
        """engine.js `_recoilWrite`: the absolute `$TMP` t4 modifier against the weapon's compiled base accuracy, every
        other modifier token blank. Bench 2026-09-18: it changes real hit rate, leaves magazine and reserve alone,
        survives `$WEAP`, does not decay, and `$SPAWN` clears it."""
        r = self._recoil
        if not r:
            return
        r["dirty"] = False
        modifier = _js_round(r["value"] - r["base"])
        frame = f"$TMP,,,,{modifier},,,,,,,,*"   # t4 only; twelve commas keep every other modifier blank
        self._spawn_task(self.write([frame], f"accuracy {r['state']} {r['value']}/{r['base']}{' (retry)' if r['retried'] else ''}", gap_ms=0))
        self._accuracy_offset = modifier
        r["last_write_at"] = now; r["pending_write_at"] = now; r["last_write_value"] = r["value"]

    def _recoil_observe(self, acc: float, slot: float | int) -> None:
        """engine.js `_recoilObserve`: every `$ALCD` for the armed slot keeps `last_seen_acc` fresh. One that MATCHES a
        pending write confirms it at once; one that does not leaves it pending until the grace window closes."""
        r = self._recoil
        if not r or math.isnan(acc) or slot != self.active_slot:
            return
        r["last_seen_acc"] = acc
        if self._now_ms() < self._native_acc_until:
            return
        if r["pending_write_at"] and acc == r["last_write_value"]:
            r["pending_write_at"] = 0; r["retried"] = False

    # ---------- S53: the smoke tell (fn 23) ----------
    def _smoke_observe(self, acc: float, slot: float | int) -> None:
        """engine.js `_smokeObserve`: an `$ALCD` for the active slot. A DROP to 0 is half of a smoke landing (the recoil
        writer never writes 0); a report above 0 once a smoke is on, past the pairing window, ends the tell."""
        if math.isnan(acc) or slot != self.active_slot:
            return
        prev, self.gun_acc = self.gun_acc, acc
        now = self._now_ms()
        if acc == 0 and prev != 0:
            self._acc_zero_at = now
            self._native_accuracy_hold("possible fn-23", now + SMOKE_PAIR_MS)
            self._smoke_check()
        elif acc > 0 and self.smoke and now - self.smoke["at"] > SMOKE_PAIR_MS:
            self._smoke_clear(f"the gun reports accuracy {acc}")

    def _smoke_hir(self, proto: int | None) -> None:
        """engine.js `HIR` (S55/S53): the Haze's fn-23 cell (protocol 7) owns t4 for SMOKE_MS from every hit, and any hit
        is the `$HIR` half of a smoke landing."""
        now = self._now_ms()
        if proto == 7:
            until = now + SMOKE_MS
            self._native_accuracy_hold("smoke", until)
            if self.smoke:
                self.smoke["until"] = until
        self._smoke_hir_at = now
        self._smoke_check()

    def _smoke_check(self) -> None:
        """engine.js `_smokeCheck`: a `$HIR` and an accuracy drop to 0 within SMOKE_PAIR_MS, either order, are a smoke.
        An EMP (proto 8 under config.stun) is fn 23 too, but it has its own stun takeover."""
        a, h = self._acc_zero_at, self._smoke_hir_at
        if a is None or h is None or abs(a - h) > SMOKE_PAIR_MS:
            return
        self._acc_zero_at = None; self._smoke_hir_at = None   # one pair, one smoke
        if self._stand_down(("spawned", "alive", "stunned")):
            return
        if self._last_hir_proto == 8 and self.stun_enabled:
            return
        now = self._now_ms()
        self._native_accuracy_hold("smoke", now + SMOKE_MS)
        if self.smoke:
            self.smoke["until"] = now + SMOKE_MS
            return
        self.smoke = {"at": now, "until": now + SMOKE_MS}
        self._log(f"smoked: accuracy 0 for about {SMOKE_MS // 1000} s", "warn")

    def _smoke_clear(self, why: str) -> None:
        """engine.js `_smokeClear`: the tell ends. When the gun gave accuracy back, release only this smoke's own native
        deadline (a later EMP keeps t4 protected) and re-dirty the recoil target so it is asserted again."""
        if not self.smoke:
            return
        until, self.smoke = self.smoke["until"], None
        if why == "expired" or why.startswith("the gun reports"):
            if self._native_acc_until <= until:
                self._native_acc_until = 0; self._native_acc_why = None
            if self._recoil and not self._recoil["disabled"]:
                self._recoil["dirty"] = True
        self._log(f"smoke over ({why})", "info")

    def _native_accuracy_hold(self, why: str, until: int) -> None:
        """engine.js `_nativeAccuracyHold` (S55): native fn 23 (the EMP's) owns the same absolute modifier until
        `until` (ms). Cancel an open verify, keep the latest target dirty, and re-assert it after the window."""
        if until >= self._native_acc_until:
            self._native_acc_until = until; self._native_acc_why = why
        r = self._recoil
        if r:
            r["pending_write_at"] = 0; r["retried"] = False
            if not r["disabled"]:
                r["dirty"] = True

    # ---------- S16: damage over time, on the stage (spec/node.md §3.17) ----------
    def _dot_spec(self, proto: int | None) -> DotTickSpec | None:
        """engine.js `_dotSpec`: the tick numbers for an IR protocol, off the bundle's game-wide `dot` table
        (MC keys it by the protocol the SHOOTER's `$WEAP` t3 puts on the wire; JSON keys are strings). None
        for any other protocol, and for a bundle that predates S16. PURE."""
        tbl = self.bundle.get("dot")
        if not tbl or proto is None:
            return None
        d = tbl.get(str(proto))
        if not d:
            return None
        try:
            per = int(d.get("per_tick") or 0)
            tick_s = float(d.get("tick_ms") or 0) / 1000.0
            dur_s = float(d.get("duration_ms") or 0) / 1000.0
        except (TypeError, ValueError):
            return None
        if per > 0 and tick_s > 0 and dur_s >= tick_s:
            return {"per": per, "tick_s": tick_s, "dur_s": dur_s}
        return None

    def _poison_hit(self, proto: int | None, shooter_num: int = 0, shooter_team: int = 0) -> None:
        """engine.js `_poisonHit`: a `$HIR` on a poison protocol (Tony 2026-09-18/19: every hit poisons). The
        FIRST hit starts the stack and plays `poisoned`; any later hit, from the same shooter or another,
        REFRESHES it to full duration and names the new applier (kill credit goes to the most recent one).
        Stacks never add, and a refresh keeps the tick cadence: under sustained fire a reset cadence would
        push the next tick out on every round and the poison would never tick."""
        spec = self._dot_spec(proto)
        if not spec:
            return
        if self._stand_down(("spawned", "alive")):
            return
        now = self.now()
        by = {"num": shooter_num, "team": shooter_team}
        p = self.poison
        if p:
            p["until"] = now + spec["dur_s"]; p["by"] = by; p["proto"] = proto if proto is not None else p["proto"]
            p["per"] = spec["per"]; p["tick_s"] = spec["tick_s"]; p["dur_s"] = spec["dur_s"]
            self._log(f"☣ poison refreshed by #{by['num']}: {spec['dur_s']:g} s from now", "info")
            return
        self.poison = {"proto": proto if proto is not None else 0, "per": spec["per"], "tick_s": spec["tick_s"],
                        "dur_s": spec["dur_s"], "at": now, "until": now + spec["dur_s"],
                        "next_at": now + spec["tick_s"], "by": by, "ticks": 0, "cue_pending": True}
        # A11: the gun plays nothing for the $LIFE ticks, so the stage speaks for the poison. Polish 2026-10-03 (engine.js
        # `_poisonCue`): not yet. A lethal pool frame follows this `$HIR` with the gun already screaming, and H12 on the
        # interrupt slot would cut the scream, so `_poison_cue` sends it once a pool frame says we live, or at the first tick.
        self._log(f"☣ poisoned by #{by['num']}: {spec['per']} every {spec['tick_s']:g} s for {spec['dur_s']:g} s", "warn")

    def _poison_cue(self) -> None:
        """engine.js `_poisonCue`: the `poisoned` cue a new stack holds until we know we live (see `_poison_hit`)."""
        p = self.poison
        if not p or not p.get("cue_pending") or not self.alive:
            return
        p["cue_pending"] = False
        # engine.js `_poisonStrike` plays a tick only on a quiet gun, so no tick sounds over this onset clip (F446: the first
        # tick is silent under H12). F478: the clip is in the gun audio model, which `_poison_tick` reads, as on the phone.
        self._event_now("poisoned")

    # ---- F478: the gun audio model (engine.js `_audioWrite` / `_audioSync` / `_audioHit` / `_announceStatus`) ---------------
    def _now_ms(self) -> int:
        """The stage clock in whole milliseconds, the audio model's unit (engine.js `now()`)."""
        return round(self.now() * 1000)

    def _audio_sync(self, now_ms: int | None = None) -> None:
        """engine.js `_audioSync`: drop the clips that have ended."""
        self._gun_audio._prune(self._now_ms() if now_ms is None else now_ms)

    def _audio_clip_ms(self, frame: str) -> int:
        """engine.js `_clipLen`, in ms: the bundle's `cue_ms[kind]` for the kind whose cue is this exact frame, else the
        phone's `CLIP_MS` row, else its 2.5 s default (`clipMs`)."""
        cues, cue_ms = self.bundle.get("cues") or {}, self.bundle.get("cue_ms") or {}
        for k, ms in cue_ms.items():
            if cues.get(k) == frame:
                return int(ms)
        return round(_clip_ms_s(frame) * 1000)

    def _audio_write(self, frames: list[str], why: str) -> None:
        """engine.js `_audioWrite` with `notePlay`: record the sounds and stops this write puts on the gun, as it is
        sent. One `$PLAYX` stops the clip playing, two or more empty the FIFO; each `$PLAY` slot is one clip. It also
        keeps the `$SIR` row sounds (a hit plays its cell's sound) and the last `$PSET` (its t10 is the scream)."""
        now = self._now_ms()
        g = self._gun_audio
        self._audio_sync(now)
        stops = 0
        for f in frames:
            if f.startswith("$CLEAR"):
                self._sir_sound = {}
            elif f.startswith("$SIR,"):
                t = f.split(",")
                self._sir_sound[f"{t[1]}:{t[2] if len(t) > 2 else ''}"] = (t[3] if len(t) > 3 else "").strip()
            elif f.startswith("$PSET,"):
                self._pset_sounds = f.split(",")
            elif f == PLAYX:
                stops += 1
        g.stop(stops, now)
        for f in frames:
            if f.startswith("$PLAY,"):
                g.add_play(f, why, now, self._audio_clip_ms)

    def _audio_hit(self, proto: str, subtype: str) -> None:
        """engine.js `_audioHit`: a hit the gun registered plays its `$SIR` row's sound, into the same FIFO. A row with no
        sound, or a sound of unknown length, counts as 0 ms."""
        sid = self._sir_sound.get(f"{proto}:{subtype}")
        table = _clip_ms_table()
        ms = (table.get(sid) if table is not None else round(clip_s(sid) * 1000)) if sid else None
        if ms and ms > 0:
            self._gun_audio.add(ms, f"hit sound {sid}", self._now_ms(), sid)

    def _announce_status(self, kind: str) -> None:
        """engine.js `_announceStatus`: a pool voice line (healed, armour up, shield up, shields charging) waits its turn
        in the announcer queue (`StatusAnnouncer`) instead of going to the gun at once. The take is picked now, as on the
        phone; a line muted for being late (or for a busy gun) still fires its lights."""
        cue, tag = self._pick_cue(kind)
        if not cue:
            self._event_now(kind, pick=(None, ""))
            return
        cue_ms = self.bundle.get("cue_ms") or {}
        audio = int(cue_ms[kind]) if isinstance(cue_ms.get(kind), (int, float)) else round(_clip_ms_s(cue) * 1000)

        def play(muted: bool) -> None:
            if muted:
                self._log(f"pool line {kind}: the gun is busy or the line is late, shown without its line (announcer P1)", "info")
            self._event_now(kind, pick=(None, "") if muted else (cue, tag))
        if self._ann.push({"kind": "status", "key": "status", "audio_ms": audio, "play": play}, self._now_ms()) is None:
            self._log(f"pool line {kind}: another pool line is already queued, this one is dropped (announcer)", "info")

    def _shield_loop_period(self) -> float:
        """engine.js `_shieldLoopPeriod`, in seconds: the bundle's `cue_ms.shield_loop`, else SHIELD_LOOP_S."""
        cue_ms = self.bundle.get("cue_ms") or {}
        return float(cue_ms["shield_loop"]) / 1000.0 if "shield_loop" in cue_ms else SHIELD_LOOP_S

    def _clip_len(self, frame: str | None) -> float:
        """engine.js `_clipLen`, in seconds: the bundle's `cue_ms[kind]` for the kind whose `cues[kind]` is this exact
        frame, else the clip's catalogue length (`clipMs`); no frame is no sound."""
        if not frame:
            return 0.0
        cues, cue_ms = self.bundle.get("cues") or {}, self.bundle.get("cue_ms") or {}
        for k, ms in cue_ms.items():
            if cues.get(k) == frame:
                return float(ms) / 1000.0
        return clip_s(_cue_id(frame))

    def _poison_tick(self, now: float) -> None:
        """engine.js `_poisonTick`: the clock, from `poll()` while LIVE. One tick per call at most -- a poll
        that stalled drops the ticks it missed rather than firing them in a burst. The stack ends straight
        after its last tick."""
        p = self.poison
        if not p or now < p["next_at"]:
            return
        self._poison_cue()   # a hit that moved no pool: no pool frame came to confirm the life
        if p["next_at"] <= p["until"] and (now <= p["until"] or now - p["next_at"] < p["tick_s"]):   # as engine.js: a stall past `until` fires nothing, but the last tick (due AT `until`) fires on a late poll
            self._poison_strike(p, now)
        if self.poison is not p:
            return   # the strike ended it (nothing does today; a guard for the next change)
        p["next_at"] += p["tick_s"]
        if p["next_at"] <= now:
            p["next_at"] = now + p["tick_s"]
        if p["next_at"] > p["until"]:
            self._poison_clear("expired")

    def _poison_strike(self, p: PoisonState, now: float) -> None:
        """engine.js `_poisonStrike`: ONE tick -- a negative `$LIFE` on the OUTERMOST non-empty pool, shield,
        then armour, then health. A negative is per pool with no spill and floors at 0 (bench 2026-09-09), so
        the stage walks the pools itself, and a tick that empties a pool loses its remainder. The cue rides
        every tick except a lethal one, where the firmware's own death scream owns the speaker."""
        blocked = self._stand_down(("spawned", "ble", "alive"))
        if blocked:
            self._log(f"☣ poison tick skipped ({blocked})", "info")
            return
        n = p["per"]
        pool = "shield" if self.shield > 0 else "armor" if self.armor > 0 else "health"
        frame = (f"$LIFE,0,0,-{n},*" if pool == "shield" else
                 f"$LIFE,0,-{n},0,*" if pool == "armor" else f"$LIFE,-{n},0,0,*")
        lethal = pool == "health" and self.hp <= n
        # Matched on WHAT moved, not on timing alone (engine.js `_poisonStrike`, review 2026-09-19).
        self._dot_echo = {"at": now, "pool": pool, "n": n}
        if pool == "health":   # only a HEALTH tick can kill; an armour or shield tick never claims a death
            self._dot_kill = {"at": now, "num": p["by"]["num"], "team": p["by"]["team"]}
        p["ticks"] += 1
        self._spawn_task(self.write([frame], f"poison tick {p['ticks']}: -{n} {pool}" + (" (lethal)" if lethal else "")))
        # engine.js waits for a quiet gun and an idle announcer (F393). F478: the stage reads its own gun audio model and
        # pool-line queue for that (the `poisoned` onset is a clip in the model); its hill callouts keep their own window.
        now_ms = self._now_ms()
        if (not lethal and now >= self._hill_busy_until and self._gun_audio.outstanding(now_ms) <= 0 and not self._ann.queue
                and not self._ann.audio_busy(now_ms)):   # F478 (engine.js `_poisonTick`): a quiet gun and an idle announcer
            self._event_now("poison_tick")

    def _poison_clear(self, why: str) -> None:
        """engine.js `_poisonClear`: the stack ends -- expiry, death, respawn, match end. A stack never
        survives a life (Tony, 2026-09-18)."""
        if not self.poison:
            return
        self.poison = None
        self._log(f"☣ poison over ({why})", "info")

    def _reload_pulled(self, lever: bool = False) -> None:
        """The reload handle ($BUT,2,1): the gun refuses fire for the weapon's reload time, and A16 §3.1 gives
        the pull a GLANCE at the current pool readout. Ported gate for gate from ammo.js `reloadPulled`:
        nothing to reload when the mag is full and there is reserve; a DRY reserve reloads nothing; and a
        reserve the gun has never reported (`$ALCD` only arrives on a shot) reads as unknown = no reload --
        on the phone too, so the first pull before the first shot is silent there as well."""
        if not (self.spawned and self.alive):
            return
        # A20/F15 (ammo.js `reloadPulled`): a STUNNED gun is disarmed ($AMMO,<slot>,0,0) and `_on_ammo`
        # drops every $ALCD for the whole window, so a takeover started here could never be reconciled --
        # it would run to its deadline and book `ok:false` on a reload the player never asked the gun for.
        # ammo.js `reloadPulled` (emulator 2026-11-09, SR23): the gun reads no lever in its spawn wait and reloads nothing
        wait = self._gun_buttons_wait(self.now())
        if wait > 0:
            self._log(f"reload pull ignored: the gun's spawn wait ({math.ceil(wait * 1000)} ms left)", "info")
            return
        easy_alt = self._alt_reloads()   # ammo.js `reloadPulled` (polish r1): the button on fn 97 vents (ALT on Easy Reload)
        if (not easy_alt if lever else easy_alt) and self._lever_vents():   # (SR8): the Energy Rifle's reload vents the heat
            h = self._heat_now()
            self._log(f"{'lever' if lever else 'ALT'} vents the heat ({h[1] if h else '?'}); no reload", "info")
            return
        self._lever_at = self.now()   # ammo.js `reloadPulled`: a refused pull still makes the gun reload a slot
        if self.stunned:
            self._log("reload pull ignored -- the gun is stunned", "info")
            return
        self._note_gun_lever()   # ammo.js `reloadPulled`: the counts, so a refill of a slot not in hand is put back; and a bind waits
        cur = self.reloading   # ammo.js `reloadPulled` (polish r3): a press during the phone's own reload keeps its time
        if cur and cur.get("soft") and cur.get("slot") == self.active_slot and cur.get("life") == self._life_queued:
            if cur.get("chain") and lever:   # polish r4: only a lever press holds the chain again (ALT's release never reaches it)
                cur["released_at"] = None
            self._log(f"reload pull: the phone's reload of slot {cur['slot']} already runs; it keeps its time", "info")
            return
        cap = self._ammo_by_slot().get(self.active_slot)
        if cap is None:
            cap = self.mag                      # ammo.js `reloadPulled`: `ammoBySlot()[slot] ?? this.host.mag`
        if cap and self.ammo is not None and self.ammo >= cap and (self.reserve or 0) > 0:
            self._log(f"reload pull ignored: mag full ({self.ammo}/{cap}) with reserve -- the gun ignores it", "info")
            return
        if not (self.reserve is not None and self.reserve > 0):
            self._log("reload pull ignored: no reserve known (the gun reports ammo on a shot: fire once, or inject $ALCD)"
                      if self.reserve is None else "reload pull ignored: dry reserve -- nothing to reload", "info")
            return
        now = self.now()
        # ammo.js `reloadPulled`: the catalog reload_s, 1.5 s when unknown. `from`/`cap`/`mag` are what make
        # this a RECONCILIATION and not an animation -- `s` is only the nominal length (F123).
        swap_to = None   # The trigger already holds the swap target.
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[self.active_slot] if self.active_slot < len(ws) else None) or {}
        chain = (self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}).get("reload_type") == "chain"
        s_nominal = self._reload_s(floor=0.001 if chain else 0.3) + (self._switch_window_s() if swap_to is not None else 0.0)   # chain review
        self.reloading = {"at": now, "t0": now, "shells": 0, "s": s_nominal, "slot": self.active_slot, "from": self.ammo or 0,
                          "cap": cap or None, "mag": self.ammo or 0, "last_gain_at": now, "released_at": None,
                          "energy": self._active_weapon_is_energy(), "swap_to": swap_to,
                          # F650 (ammo.js `reloadPulled`): the phone reloads the weapon in hand itself
                          "soft": swap_to is None and (self._soft_reload_needed() or (lever and self._alt_reloads())), "life": self._life_queued,
                          "chain": chain}   # Tony 2026-11-07 (ammo.js `reloadPulled`): a phone reload of a chain goes shell by shell
        if self.reloading["energy"] and not self.reloading["soft"] and not chain:   # F669 (ammo.js `reloadPulled`)
            self.reloading["s"] += ENERGY_REFILL_LAG_S
        if self.reloading["soft"]:
            self._hold_trigger("the phone reloads the weapon in hand")
            self._soft_reload_start(self.reloading)
        self.reload_outcome = None
        self._log(f"reload: handle pulled on slot {self.active_slot}", "info")
        self._gun_readout_reload_glance()
        self._spawn_task(self._reload_watchdog(dict(self.reloading)))

    def _soft_reload_needed(self) -> bool:
        """ammo.js `softReloadNeeded` (F650): the gun's lever goes to the slot that fired last, so the phone reloads the
        weapon in hand itself when that slot is another one, or unknown off slot 0. Two loadout weapons only."""
        active = self.active_slot
        if active not in (0, 1) or self._slot_count() < 2:
            return False
        return self._lever_goes_elsewhere()   # Tony 2026-11-07: a chain in hand too (ammo.js `softReloadNeeded`)

    def _lever_goes_elsewhere(self) -> bool:
        """ammo.js `leverGoesElsewhere` (F542): the gun's lever goes to the slot fired last, or slot 0 when unknown."""
        active = self.active_slot
        if active not in (0, 1) or self._slot_count() < 2:
            return False
        ls = self._last_shot_slot
        known = ls is not None and ls < 2 and self._last_shot_life == self._life_queued
        return ls != active if known else active != 0

    def _note_gun_lever(self) -> None:
        """ammo.js `noteGunLever`: at a lever, note what the gun's own reload may do, one record with two halves. A lever
        while a half is pending keeps that half."""
        now, life, g = self.now(), self._life_queued, self._gun_lever
        g = g if g and g["life"] == life else None
        undo = g["undo"] if g and g["undo"] and now < g["undo"]["until"] else self._lever_undo_note(now)
        wait = g["wait"] if g and g["wait"] and now < g["wait"]["until"] else self._lever_wait_note(now)
        self._gun_lever = {"life": life, "undo": undo, "wait": wait} if undo or wait else None

    def _lever_part(self, part: str) -> dict | None:
        """ammo.js `leverPart`: one half of the lever note (`undo` or `wait`), or None. PURE."""
        g = self._gun_lever
        return (g and g[part]) or None

    def _lever_life(self) -> int | None:
        """ammo.js `gunLever.life`: the life the lever note belongs to, or None with no note. PURE."""
        return self._gun_lever["life"] if self._gun_lever else None

    def _end_lever(self, part: str) -> None:
        """ammo.js `endLever`: end one half of the lever note; the note goes once neither half is left."""
        g = self._gun_lever
        if not g:
            return
        g[part] = None
        if not g["undo"] and not g["wait"]:
            self._gun_lever = None

    def _lever_undo_note(self, now: float) -> dict | None:
        """ammo.js `leverUndoNote` (Tony 2026-11-08, brx1): both loadout slots' counts and the slot in hand at a lever, so a
        gun refill of ANOTHER slot is put back. PURE."""
        a = self.active_slot
        if a not in (0, 1) or self._slot_count() < 2:
            return None
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        snap: dict[int, dict] = {}
        s, energy = 0.0, False
        for k in (0, 1):
            mag, res = self._prev_ammo.get(k), self._prev_reserve.get(k)
            if k == a or mag is None or res is None:
                continue
            snap[k] = {"mag": mag, "res": res}
            s = max(s, self._reload_s(k))
            w = (ws[k] if k < len(ws) else None) or {}
            energy = energy or (bool(w) and is_energy_class((self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}).get("weapon_class"), w.get("weapon_id")))
        return {"bound": a, "snap": snap, "until": now + self._gun_hold_s(s, energy), "energy": energy} if snap else None

    def _gun_hold_s(self, s: float, energy: bool) -> float:
        """ammo.js `gunHoldMs`: the maximum wait for the gun's refill (F27, pl4)."""
        return max(s * self.GUN_RELOAD_MAX_X, self.ENERGY_REFILL_MAX_S + self.RELOAD_GRACE_S if energy else 0.0)

    def _lever_undo_gain(self, slot: int, mag: int) -> None:
        """ammo.js `leverUndoGain`: a refill of a slot other than the one in hand at the lever gets its noted counts back, once
        for a magazine, each shell for a chain."""
        g = self._lever_part("undo")
        if not g or self._lever_life() != self._life_queued or slot == g["bound"] or slot not in g["snap"]:
            return
        n = g["snap"][slot]
        if not mag > n["mag"]:
            return
        self._undo_gun_reload(slot, n["mag"], n["res"])
        self._log(f"lever on slot {g['bound']}: the gun refilled slot {slot} ({n['mag']} -> {mag}); "
                  f"put back to {n['mag']}", "info")   # ammo.js `leverUndoGain` (bench 2026-11-14): logged when it happens
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[slot] if slot < len(ws) else None) or {}
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id"))
        if not row or row.get("reload_type") != "chain":
            del g["snap"][slot]
            if not g["snap"]:
                self._end_lever("undo")

    def _gun_reloads_other(self, r: dict | None = None) -> bool:
        """ammo.js `gunReloadsOther` (F650 review M1): during the phone's reload, is the gun reloading the slot that fired
        last (room and reserve)? Only then does the gun ignore ALT."""
        r = r if r is not None else self.reloading
        if not r or not r.get("soft"):
            return False
        ls = self._last_shot_slot
        if ls is None or ls >= 2 or self._last_shot_life != self._life_queued or ls == r["slot"]:
            return False
        cap = self._ammo_by_slot().get(ls); mag = self._prev_ammo.get(ls); res = self._prev_reserve.get(ls)
        return not (cap and mag is not None and mag >= cap) and res != 0

    async def _soft_reload_send(self, slot: int, mag: int, res: int, to: int, left: int, own: tuple, r: dict | None = None) -> None:
        """engine.js `_softReloadWrite`'s send (Codex pass 2026-11-07): a write that never left gave the gun nothing. A chain's
        shell still queued when the chain stopped is not sent, and is rolled back (chain review)."""
        life, gen, until0 = own
        refused = [False]

        def should_send() -> bool:
            if r is not None and r.get("stopped"):
                refused[0] = True
                return False
            return True
        try:
            ok = await self.write([f"$AMMO,{slot},{to},{left},1,*"], "F650: the phone reloads the weapon in hand", gap_ms=0,
                                  should_send=should_send)
        except Exception:   # Codex pass r2: a raised write failed too (engine.js: a rejected write runs `failed`)
            ok = False
        finally:
            if r is not None:
                r["in_flight"] = False
        if ok is False or refused[0]:
            self._soft_reload_unwrite(slot, mag, res, to, left, life, gen, until0)
        if r is not None and r.get("chain") and r.get("released_at") is not None and self.reloading is r:
            self._reload_tick()   # engine.js `_softReloadWrite` (polish r1): a release while it flew ends the chain now

    def _soft_reload_unwrite(self, slot: int, mag: int, res: int, to: int, left: int, life: int, gen: int | None,
                             until0: float | None = None) -> None:
        """engine.js `_softReloadUnwrite` (Codex pass 2026-11-07): the books go back to the counts before the write, unless
        a newer fact has moved them."""
        if life != self._life_queued or self._prev_reserve.get(slot) not in (left, res):   # r3: a report may show the old reserve
            return
        cur = self._prev_ammo.get(slot); moved = cur != to   # r3: only the gun's own rounds since (engine.js)
        if moved and not (cur is not None and cur <= mag):
            return
        if not self._acct_unwrite(slot, mag, res, to, gen, until0, moved):
            return   # r2: a newer write owns the slot, even at the same counts
        back = cur if moved and cur is not None else mag   # `moved` implies a count (checked above)
        self._prev_ammo[slot] = back; self._prev_reserve[slot] = res
        if self.active_slot == slot:
            self._publish_ammo(slot, back, res)
        self._log(f"F650: the reload write for slot {slot} failed before it left: back to {back}, reserve {res}", "error")

    def _reload_sounds(self, slot: int) -> list[str]:
        """engine.js `_reloadSounds` (F650): the head's `$WEAP` reload parts for a slot (t31-t33), empty ids dropped."""
        f = next((x for x in self.bundle.get("head") or [] if isinstance(x, str) and x.startswith(f"$WEAP,{slot},")), None)
        if not f:
            return []
        t = f.split(",")
        return [x.strip() for x in t[32:35] if re.fullmatch(r"[A-Z][A-Z0-9]*", x.strip() or "")]

    def _soft_reload_start(self, r: dict) -> None:
        """engine.js `_softReloadStart` (F650): the first reload part plays at the lever."""
        self._log(f"lever: the phone reloads slot {r['slot']} itself in {int(r['s'] * 1000)} ms (the gun's lever goes to the "
                  f"slot that fired last) (F650)", "info")
        snd = self._reload_sounds(r["slot"])
        if snd:
            self._spawn_task(self.write([f"$PLAY,,4,6,{snd[0]},,,,*"], "F650: reload sound (start)", gap_ms=0))

    def _soft_reload_write(self, r: dict) -> int | str | None:
        """engine.js `_softReloadWrite` (F650): `$AMMO` for the weapon in hand from its own counts and reserve. Returns the
        new magazine, or None when the write must not go out."""
        slot = r["slot"]
        if not (self.spawned and self.alive) or self.stunned or not self.connected:
            self._log(f"F650: reload of slot {slot} dropped: the gun is not in play", "info")
            return None
        if self.active_slot != slot or (r.get("life") is not None and r["life"] != self._life_queued):
            self._log(f"F650: reload of slot {slot} dropped: the weapon is no longer in hand", "info")
            return None
        if r.get("chain") and r.get("in_flight"):
            return "wait"   # engine.js `_softReloadWrite` (chain review): one shell on the link at a time
        cap = self._ammo_by_slot().get(slot)
        mag = self._acct_live(slot)
        if mag is None:
            mag = self._prev_ammo.get(slot, r.get("mag"))
        # engine.js `_softReloadWrite` (review 2026-11-06 M1): wait while a pull may still bring a round, at most ACC_ECHO_S.
        # The engine reads `acctLive ?? prevAmmo` here, with no fallback to the reload's own count.
        now = self.now()
        m = self._acct_live(slot)
        if m is None:
            m = self._prev_ammo.get(slot)
        if (m is not None and m > 0 and now - (r["at"] + r["s"]) < self.ACC_ECHO_S
                and (0 in self.held or (self._pull_at is not None and now - self._pull_at < self.ACC_ECHO_S))):
            return "wait"
        res = self._prev_reserve.get(slot)
        if not cap or mag is None or not (res is not None and res > 0):
            self._log(f"F650: reload of slot {slot} dropped: counts unknown (mag {mag}, reserve {res})", "info")
            return None
        give = max(0, min(cap - mag, res, 1 if r.get("chain") else res)); to = mag + give; left = res - give   # a chain: one shell
        if not give:
            return mag
        a0 = self._shot_acct.get(slot); until0 = a0["echo_until"] if a0 else 0.0   # Codex pass r3: before this write
        self._acct_wrote(slot, to, left)
        own = (self._life_queued, (self._shot_acct.get(slot) or {}).get("echo_gen"), until0)   # r3: owned at booking, as engine.js
        end = self._reload_sounds(slot)[1:]
        # review H1 (engine.js `_softReloadWrite`): the `$AMMO` is its own write, never behind the play queue
        if r.get("chain"):
            r["in_flight"] = True   # engine.js `_softReloadWrite` (chain review): one shell on the link at a time
        self._spawn_task(self._soft_reload_send(slot, mag, res, to, left, own, r))
        if end:
            self._spawn_task(self.write([f"$PLAY,,4,6,{end[-1]},,,,*"], "F650: reload sound (end)", gap_ms=0))
        self._hold_accuracy_writes("F650 reload")
        self._prev_ammo[slot] = to; self._prev_reserve[slot] = left
        self._publish_ammo(slot, to, left)
        self._dry_pulls = 0
        self._log(f"F650: slot {slot} reloaded by the phone {mag} -> {to}, reserve {res} -> {left}", "info")
        return to

    def _active_weapon_is_energy(self) -> bool:
        """ammo.js on the active slot's weapon: the catalogue row's `weapon_class` decides, the id regex is only the
        fallback (`is_energy_class`, app/src/weaponclass.js; DRY-1)."""
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[self.active_slot] if self.active_slot < len(ws) else None) or (ws[0] if ws else None) or {}   # ammo.js `ws[activeSlot] || ws[0]`
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id"))
        return is_energy_class((row or {}).get("weapon_class"), w.get("weapon_id"))

    def _reload_s(self, slot: int | None = None, floor: float = 0.3) -> float:
        """How long this weapon's reload is NOMINALLY, in seconds (ammo.js `reloadPulled`).

        The stage exists to PREDICT the phone, so this is the phone's chain, not a literal: the ACTIVE
        SLOT's weapon row out of the catalog (`reload_s` there is `reload_ms / 1000` rounded to 1 dp by
        `views.weapon_view`, which is the number the phone is handed), 1.5 s when the row or the catalog
        is unknown, then the perk's `reload_mult` on slot 0 only -- `compile.apply_perks` writes the
        multiplier into slot 0's `$WEAP` reload token and nothing else, so the takeover must shrink with
        exactly that slot. Floored at 0.3 s, as the phone floors its `ms` at 300.

        A hardcoded 1.5 s here (every weapon, every perk) was the divergence: the phone's shotgun
        takeover runs 2.4 s and its fast_hands AR runs 0.7 s, so the bench predicted a timeout the field
        would never see, and missed the one it would (polish review 2026-09-12).
        """
        secs = 1.5
        lo = (self.player or {}).get("loadout") or {}
        ws = lo.get("weapons") or []
        sl = self.active_slot if slot is None else slot   # ammo.js `reloadMsOf(slot)` names another slot
        w = (ws[sl] if sl < len(ws) else None) or ((ws[0] if ws else None) if slot is None else None) or {}   # ammo.js `ws[activeSlot] || ws[0]`
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id"))
        ms = ((row or {}).get("stats") or {}).get("reload_ms")
        if ms:
            secs = round(ms / 1000, 1)
        rm = self.perk_effects(lo.get("perk")).get("reload_mult")
        # compile applies reload_mult to slot 0 only, and never to a bolt (ammo.js `_reloadPulled`, F573 review; F587)
        if rm and float(rm) > 0 and float(rm) != 1 and sl == 0 and (row or {}).get("reload_type") != "bolt":
            secs *= float(rm)
        return max(floor, round(secs * 1000) / 1000)   # a chain's shell has no floor (ammo.js `reloadPulled`, chain review)

    def perk_effects(self, perk_id: str | None) -> dict:
        """engine.js `perkEffects(id)`: a perk's effects as THIS game resolves them. The Shields variant (Extended Mags
        x1.5) replaces the plain row when the game's health numbers ARE the Shields preset, the rule the console and the
        server use too (`compile.derived_health_preset`). {} when the row is unknown."""
        pk = self._catalog_row("perk_catalog", "perk_id", perk_id)
        if pk and derived_health_preset(self.config.get("health")) == "shields":
            pk = {**pk, **((pk.get("variants") or {}).get("shields") or {})}
        return dict((pk or {}).get("effects") or {})

    def _catalog_row(self, fn: str, key: str, rid: str | None) -> dict | None:
        """One row out of the compiler's catalog (engine.js `weaponRow`/`perkRow`). A compiler that does
        not publish the catalog at all -- a test double -- simply has no row, and the caller's default stands."""
        if not rid:
            return None
        get = getattr(self.compiler, fn, None)
        if get is None:
            return None
        try:
            return next((r for r in get() if isinstance(r, dict) and r.get(key) == rid), None)
        except Exception:
            return None

    # F27 (HANDOFF): handle-pull -> mag-refill on HARDWARE runs ~1.22-1.29x the catalog reload_ms (AR 1701 vs
    # 1400, burst 2160 vs 1700, charge 3220 vs 2500), so the ceiling is flat-OR-proportional, whichever is larger.
    BIND_RETRY_S = 0.5       # engine.js BIND_RETRY_MS: minimum time between trigger binding repairs
    REBIND_MIN_GAP_S = 0.5   # ammo.js REBIND_MIN_GAP_MS: rate-limit repairs after an unbound slot fires
    SWITCH_MAX_S = 0.85     # engine.js SWITCH_MAX_MS: the stock $WEAP tok15 (bench 2026-09-04), a fallback
    FIRE_FIRST_SHOW_S = 3.0  # ammo.js FIRE_FIRST_SHOW_MS: how long the ammo block says PULL THE TRIGGER, THEN RELOAD
    GUN_WAS_LEVER_S = 6.0  # ammo.js GUN_WAS_LEVER_MS: a rise this soon after a lever is that lever's reload
    ALT_LATE_ROUND_S = 0.25  # ammo.js ALT_LATE_ROUND_MS (F542 cause 2): an old-slot round this long after ALT was not in flight
    RELOAD_GRACE_S = 0.6
    RELOAD_OVERRUN = 0.5
    GUN_RELOAD_MAX_X = 1.3   # ammo.js GUN_RELOAD_MAX_X (review 2026-11-06): F27 measured the gun's refill at 1.22-1.29x reload_s
    ENERGY_REFILL_MAX_S = 3.9   # engine.js ENERGY_REFILL_MAX_MS (pl4: a held recharge landed 3.5-3.9 s after the pull)

    def _reload_deadline(self) -> float:
        """When a running takeover gives up waiting for the gun (ammo.js `reloadDeadline`). Measured from the
        last time the MAGAZINE MOVED, not from the pull, so a per-shell chain runs for as long as it is feeding."""
        r = self.reloading
        if not r:
            return 0.0
        d = max(r["at"], r.get("last_gain_at") or 0.0) + r["s"] + max(self.RELOAD_GRACE_S, r["s"] * self.RELOAD_OVERRUN)
        return max(d, r["at"] + self.ENERGY_REFILL_MAX_S + self.RELOAD_GRACE_S) if r.get("energy") else d

    def _reloading_view(self) -> dict | None:
        """The takeover as `state()` publishes it, or None -- engine.js gates every reload field on one
        `reloadingMs()`, which is null once the deadline has passed even though `this.reloading` is still
        set until the tick books the timeout. A reader must never see `reloading` with a stale elapsed."""
        r = self.reloading
        if not r or self.now() > self._reload_deadline():
            return None
        return {**r, "elapsed_s": round(self.now() - r["at"], 2),
                "overrun": (self.now() - r["at"]) > r["s"]}

    def _reload_hold_at(self) -> float | None:
        """ammo.js `reloadHoldAt` (follow-up 3): the RELOADING card's identity while the bind that ends a phone reload waits
        for the gun's own reload, else None (None while a reload is open). PURE."""
        b = self._bind_due
        if self.reloading or not b or b.get("reload_card") is None or b["life"] != self._life_queued:
            return None   # a reload still open shows its own card, never an older hold
        return b["reload_card"]

    def _end_reload(self, why: str) -> None:
        """Book the end of a takeover and record WHAT THE GUN DID (ammo.js `endReload`), so a reload the gun
        never performed can never read on the page as a success -- the F123 field symptom."""
        r = self.reloading
        if not r:
            return
        self.reloading = None
        if r.get("soft") and why not in ("swapped", "dropped"):
            self._bind_when_gun_ready(self.active_slot, "the phone reload ended")
            b = self._bind_due   # ammo.js `endReload` (follow-up 3): the RELOADING card stays while that bind waits for the gun
            if b and b.get("reload_wait"):
                b["reload_card"] = r.get("t0", r["at"])
        if r.get("chain") and why not in ("filled", "released"):
            r["stopped"] = True   # ammo.js `endReload` (chain review): a shell still queued is not sent; a release keeps its last
        gained = max(0, (r.get("mag") if r.get("mag") is not None else r["from"]) - r["from"])
        self.reload_outcome = {"ok": gained > 0, "filled": (r["mag"] >= r["cap"]) if r["cap"] is not None else gained > 0,
                               "from": r["from"], "to": r["mag"], "cap": r["cap"], "gained": gained,
                               "slot": r["slot"], "s": self.now() - r["at"], "why": why, "at": self.now()}
        if not gained:
            self._log(f"reload did NOT take ({why}) -- mag still {r['mag']}", "warn")
        elif not self.reload_outcome["filled"] and r.get("chain"):   # ammo.js `endReload` (SR16): a shell a lever time is no fault
            self._log(f"reload: {gained} shell(s) loaded, {r['from']} -> {r['mag']} of {r['cap']} "
                      f"({'the gun stopped feeding' if why == 'timeout' else why})", "info")
        elif not self.reload_outcome["filled"]:
            self._log(f"reload partial: {r['from']} -> {r['mag']} of {r['cap']} ({why})", "info")
        else:
            self._log(f"reload done: slot {r['slot']} mag {r['from']} -> {r['mag']}", "info")
        # F542 (ammo.js `endReload`): a lever the gun spent on the full LAST-FIRED slot is silent, so the takeover on the weapon
        # in hand times out. That is no failed reload: the outcome names the last-fired slot and the hint says why.
        if (why == "timeout" and not gained and r["slot"] == self.active_slot and r["slot"] < 2
                and self._last_shot_life == self._life_queued and self._last_shot_slot is not None
                and self._last_shot_slot < 2 and self._last_shot_slot != r["slot"]):
            self.reload_outcome["last_fired"] = self._last_shot_slot
            self._fire_first = {"slot": self._last_shot_slot, "at": self.now(), "life": self._life_queued}

    def _charge_lock(self, slot: int, prev_mag: int | None, mag: int, res: int | None, heat: int | None) -> None:
        """engine.js `_chargeLock` (F226, bench 2026-11-01): a charge from a cell below one full charge fires nothing and
        the gun answers at the same magazine with heat at or past the lockout. The phone writes the reload itself, once per
        lock, never more than the reserve holds, booked as its own write."""
        lk = self._charge_lock_fix
        hot = heat is not None and heat >= self.HEAT_LOCKOUT
        if lk and lk["slot"] == slot and (not hot or (prev_mag is not None and mag != prev_mag)):
            self._charge_lock_fix = lk = None   # the lock is over
        if not hot or prev_mag is None or mag != prev_mag:
            return
        if not (self.spawned and self.alive) or self.stunned:
            return
        if slot != self.active_slot or slot > 1:
            return
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[slot] if slot < len(ws) else None) or {}
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}
        cost = int(row.get("rounds_per_charge") or 1)
        if not (cost > 1) or not (mag < cost):
            return
        if lk and lk["slot"] == slot and lk["life"] == self._life_queued:
            return   # once per lock
        if self._vent_locked():   # engine.js `_chargeLock` (polish r2): the shared heat is the Energy Rifle's lock, not a starved charge
            self._log(f"charge lock on slot {slot}: the gun reads the Energy Rifle's lock, not a starved charge: no reload (F226)", "info")
            return
        self._charge_lock_fix = {"slot": slot, "life": self._life_queued, "at": self.now()}
        cap = self._ammo_by_slot().get(slot)
        if not (res is not None and res > 0) or not (cap and cap > mag):
            self._log(f"charge lock on slot {slot}: cell {mag}, reserve {res}: nothing to reload (F226)", "info")
            return
        give = min(cap - mag, res); to = mag + give; left = res - give
        self._log(f"charge lock on slot {slot}: cell {mag} below a {cost}-round charge, heat {heat}: reloading for the player {mag} -> {to}, reserve {res} -> {left} (F226)", "info")
        a0 = self._shot_acct.get(slot); until0 = a0["echo_until"] if a0 else 0.0
        # engine.js `_chargeLock` (polish r1): the `$WEAP`'s reset echo (its clip, t17) comes back first, so book it
        weap = next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{slot},")), None)
        reset_t = weap.split(",")[17] if weap and len(weap.split(",")) > 17 else ""
        self._acct_wrote(slot, to, left, weap is not None, int(reset_t) if reset_t.lstrip("-").isdigit() else None)
        own = (self._life_queued, (self._shot_acct.get(slot) or {}).get("echo_gen"), until0)
        self._spawn_task(self._charge_lock_send(slot, mag, res, to, left, own))
        self._hold_accuracy_writes("F226 reload")
        self._auto_reload(slot, mag, to, cap)

    async def _charge_lock_send(self, slot: int, mag: int, res: int, to: int, left: int, own: tuple) -> None:
        """engine.js `_chargeLock`'s send (Codex pass 2026-11-07 r3): a write that never left gave the gun nothing."""
        life, gen, until0 = own
        left_rows: dict[str, bool] = {"weap": False, "ammo": False}

        def sent_row(frame: str) -> None:   # engine.js `_chargeLock`: which rows left
            if frame.startswith("$AMMO,"):
                left_rows["ammo"] = True
            elif frame.startswith("$WEAP,"):
                left_rows["weap"] = True
        try:
            # engine.js `_chargeLock` (bench 2026-11-14, SR7): the slot's own `$WEAP` first clears the heat and the lock
            weap = next((f for f in self.bundle.get("head") or [] if isinstance(f, str) and f.startswith(f"$WEAP,{slot},")), None)
            rows = ([weap] if weap else []) + [f"$AMMO,{slot},{to},{left},1,*"]
            ok = await self.write(rows, "F226: charge lock, reload for the player", gap_ms=0, on_frame_sent=sent_row)
        except Exception:
            ok = False
        if ok is False:
            # engine.js `_chargeLock` (polish r2, r4): once the `$WEAP` left, the books keep the refill and nothing is re-sent;
            # the gun's next report sets the counts
            if not left_rows["weap"]:
                if not left_rows["ammo"]:
                    self._charge_lock_unwrite(slot, mag, res, to, life, gen, until0)
                return
            self._log(f"*** charge lock on slot {slot}: the $WEAP went but the $AMMO may not have landed: no re-send; "
                      "the gun's next report sets the counts (F226) ***", "error")

    def _charge_lock_unwrite(self, slot: int, mag: int, res: int, to: int, life: int, gen: int | None,
                             until0: float | None = None) -> None:
        """engine.js `_chargeLockUnwrite`: the account back, the reload ended as not taken, the once-per-lock latch freed."""
        if life != self._life_queued or not self._acct_unwrite(slot, mag, res, to, gen, until0):
            return
        r = self.reloading
        if r and r.get("auto") and r["slot"] == slot and r["mag"] == to:
            r["mag"] = mag; self._end_reload("dropped")
        if self._charge_lock_fix and self._charge_lock_fix["slot"] == slot:
            self._charge_lock_fix = None
        self._log(f"charge lock on slot {slot}: the reload write failed before it left: the cell is still {mag} (F226)", "error")

    def _auto_reload(self, slot: int, frm: int, to: int, cap: int | None) -> None:
        """ammo.js `autoReload` (F226): the phone's own reload shows as a reload for the weapon's reload time, then
        books as filled; the gun's echo of the phone's `$AMMO` is bookkeeping, so no gun evidence is needed."""
        now = self.now()
        ws = ((self.player or {}).get("loadout") or {}).get("weapons") or []
        w = (ws[slot] if slot < len(ws) else None) or {}
        row = self._catalog_row("weapon_catalog", "weapon_id", w.get("weapon_id")) or {}
        secs = float(row["reload_s"]) if row.get("reload_s") is not None else 1.5   # ammo.js `autoReload`: the row's reload_s, no perk
        self.reloading = {"at": now, "s": max(0.3, secs), "slot": slot, "from": frm, "cap": cap or None, "mag": to,
                          "last_gain_at": now, "released_at": None, "energy": True, "swap_to": None, "auto": True}
        self.reload_outcome = None
        self._gun_readout_reload_glance()

    def _reload_released(self, now: float) -> None:
        """ammo.js `reloadReleased` (bench 2026-11-14, SR16): the lever let go. A phone chain is hold-to-chain, as the gun's own:
        a release after its first shell ends it here; one before it lets that shell land first (`_reload_tick`)."""
        g = self._lever_part("wait")   # ammo.js `reloadReleased` (review r2): the gun's held chain wait ends one shell hold after the release
        if g and g["chain"] and g["lever_held"]:
            g["lever_held"] = False
            g["until"] = min(g["cap_until"], max(g["until"], now + g["shell_s"]))
            b = self._bind_due
            if b and b.get("reload_wait"):
                b["at"] = g["until"]
                self._spawn_task(self._bind_wake(b))
        r = self.reloading
        if not r:
            return
        r["released_at"] = now
        # ammo.js `reloadReleased` (polish r1): a press inside the bounce window undoes the release, so the chain ends in
        # `_reload_tick` once the window has passed and no shell is on the link
        if r.get("soft") and r.get("chain"):
            self._spawn_task(self._reload_release_wake(r))

    def _reload_unreleased(self) -> None:
        """ammo.js `reloadUnreleased` (polish r1): the lever's last release was contact bounce, so it is still held."""
        g = self._lever_part("wait")
        if g and g["chain"]:
            g["lever_held"] = True   # ammo.js `reloadUnreleased` (review r3): the gun's chain still loads
        if self.reloading:
            self.reloading["released_at"] = None

    def _vent_locked(self) -> bool:
        """ammo.js `ventLocked` (polish r1): the Energy Rifle's lock holds until a reading of 0 or a round fired."""
        return self._vent_lock is not None

    async def _reload_release_wake(self, r: dict) -> None:
        """ammo.js `reloadReleased`'s wake: run the tick once the bounce window has passed."""
        await self.sleep(BUTTON_BOUNCE_S)
        if self.reloading is r:
            self._reload_tick()

    def _reload_tick(self) -> None:
        """ammo.js `reloadTick`: a takeover the gun stopped feeding ends on its deadline. Called from
        `poll()` (the stage's tick) so a hand-driven clock reaches the timeout without the watchdog task."""
        if self.reloading and self.reloading.get("auto") and self.now() >= self.reloading["at"] + self.reloading["s"]:
            self._end_reload("filled")   # F226: the phone's own reload (ammo.js `reloadTick`)
            return
        r = self.reloading   # ammo.js `reloadTick` (polish r1): a released chain ends before its next shell is written
        if (r and r.get("soft") and r.get("chain") and r.get("shells", 0) > 0 and r.get("released_at") is not None
                and not r.get("in_flight") and (self.now() < r["released_at"]   # polish r4: a clock step back is past the window
                                                or round((self.now() - r["released_at"]) * 1000) >= round(BUTTON_BOUNCE_S * 1000))):
            self._end_reload("filled" if r["cap"] is not None and r["mag"] >= r["cap"] else "released")
            return
        if self.reloading and self.reloading.get("soft") and self.now() >= self.reloading["at"] + self.reloading["s"]:
            r = self.reloading; to = self._soft_reload_write(r)   # F650 (ammo.js `reloadTick`)
            if to == "wait":
                return
            if to is None:
                self._end_reload("dropped")
                return
            r["mag"] = to; r["shells"] = r.get("shells", 0) + 1
            # ammo.js `reloadTick` (Tony 2026-11-07; SR16 2026-11-14): a chain loads one shell a reload time while the lever is
            # held, until full or out of reserve
            more = r.get("chain") and (r.get("cap") is None or to < r["cap"]) and (self._prev_reserve.get(r["slot"]) or 0) > 0
            # ammo.js `reloadTick` (polish r2): a release inside the bounce window may be bounce, so the chain goes on
            held = r.get("released_at") is None or (self.now() >= r["released_at"]
                                                    and round((self.now() - r["released_at"]) * 1000) < round(BUTTON_BOUNCE_S * 1000))
            if more and held:
                r["at"] = max(r["at"] + r["s"], self.now() - r["s"] / 2); r["last_gain_at"] = self.now()   # chain review: the reload's pace
                self._spawn_task(self._reload_watchdog(dict(r)))
                return
            self._end_reload("released" if more else "filled")
            return
        if self.reloading and self.now() > self._reload_deadline():
            self._end_reload("timeout")

    async def _reload_watchdog(self, started: dict) -> None:
        """The stage has no tick loop, so the deadline is a task. It re-checks rather than firing blind: each
        shell pushes `last_gain_at` out, so a chain is re-armed until the gun stops feeding it."""
        while True:
            r = self.reloading
            if not r or r["at"] != started["at"]:
                return                              # already ended, or a newer pull owns the takeover
            if r.get("soft") and self.now() >= r["at"] + r["s"]:
                self._reload_tick()                 # F650: the phone's own reload lands at its time
                return
            left = (r["at"] + r["s"] - self.now()) if r.get("soft") else (self._reload_deadline() - self.now())
            if left <= 0:
                self._end_reload("timeout")
                return
            before = self.now()
            await self.sleep(left)
            if self.now() < before + left:
                # The sleep did not carry us to the deadline, so time is not passing on its own here and
                # looping again would only re-measure the same gap: a no-op `sleep` beside the REAL
                # `time.monotonic` (`test_stage.py` `mk()`) spun this `while True` at 100% CPU all the way
                # to the wall-clock deadline, and a chain pushing `last_gain_at` moved that deadline as it
                # went. The one-sided `<= before` guard only caught a clock that had not moved AT ALL, which
                # is the HAND-DRIVEN stage; this catches both. It once ran the mirror suite past 20 GB
                # (2026-09-12, the WSL crash). `poll()` re-checks the deadline instead, the way engine.js
                # ammo.js `reloadTick` does from the tick, so a caller advances the clock and polls.
                return

    def _gun_readout_reload_glance(self) -> None:
        """A16 §3.1 reload: paint the CURRENT readout for `reload_glance_s` (2 s day / 1 s night, compiled)
        -- recomputed fresh for whichever pool most recently actually MOVED this life, not the last-shown
        frame, so a reload glances the real state even after the ordinary hold reverted to rest. A no-op
        when nothing has moved this life or the bundle has no readout. A `levels` pool glances its level
        SOLID: a plain peek, not an animation, so it cancels any drop/gain/blink in flight (engine.js bumps
        `_roGen`; here `_level_gen`) and its own hold then reverts to rest."""
        g = self.bundle.get("gun") or {}
        readout = g.get("readout")
        if not readout or not getattr(self, "_gun_taken", False):
            return
        if not (self.alive and self.spawned):
            return
        pool = self._readout_last_pool
        if not pool:
            self._log("reload glance: nothing has moved this life -- nothing to glance", "info")
            return
        entry = next((p for p in (readout.get("pools") or []) if p.get("pool") == pool), None)
        if not entry:
            return
        levels = entry.get("levels")
        if isinstance(levels, list) and len(levels) == 7:
            level = self._level_for(entry, pool)
            frame = levels[level][0] if levels[level] else None
            if not frame:
                return
            self._level_gen += 1                     # cancel the animation in flight: the glance is what is on the strip now
            self._level_current = level; self._level_partial = False
            self._level_state[pool] = level          # the glance is what this pool now DISPLAYS (engine.js `_roLevels[pool] = level`)
            why = f"readout reload glance ({pool} level {level}/6)"
        else:
            band = self._readout_band(entry)
            if not band:
                return
            frame = band[1]
            why = f"readout reload glance ({pool})"
        now = self.now()
        glance_s = float(readout["reload_glance_s"]) if readout.get("reload_glance_s") is not None else 2.0
        self._readout_gen += 1
        gen = self._readout_gen
        self._readout_frame = frame
        self._readout_last_write_at = now
        self._spawn_task(self.write([frame], why, gap_ms=0))
        self._spawn_task(self._readout_revert(gen, glance_s))

    def reload(self) -> dict:
        """Page button: the gun's own reload report, INJECTED as the rx frame `$BUT,2,1,*` through the same
        `_on_rx` a real pull arrives on -- so the glance is driven by the trigger the phone reacts to, not by
        a side door. With a real gun linked, pulling the handle does the same thing for free."""
        self._inject_rx("$BUT,2,1,*")
        return self.state()

    def alcd(self, mag: int = 0, reserve: int = 0, slot: int = 0) -> dict:
        """Page button: an injected `$ALCD,<mag>,100,<slot>,<reserve>,0,*`, the frame the gun sends on a shot.
        The reload gate needs a KNOWN reserve (engine.js: `reserve` is null until the first `$ALCD`), and the
        fake gun never sends one; on a real gun one shot does this for you."""
        self._inject_rx(f"$ALCD,{int(mag)},100,{int(slot)},{int(reserve)},0,*")
        return self.state()

    def _inject_rx(self, raw: str) -> None:
        self.tele["last_rx"] = raw
        self._log(raw, "rx", "injected by the page")
        self._on_rx(raw)

    # ---- A16.3: the 7-level pool bar with a drop animation (bar-spec.md, 2026-09-07) ------------------
    def _level_for(self, entry: dict, pool: str) -> int:
        """`poolgauge.level_for` IS the formula (`clamp(round(fraction * 6), 0, 6)`, floored to 1 while
        the pool holds anything) -- delegate to it rather than re-deriving it, so the node's rounding
        can never quietly drift from what MC's own `levels` frame table assumes."""
        amount = self.hp if pool == "health" else self.armor if pool == "armor" else self.shield
        return _pg.level_for(amount, self._readout_max(entry))

    def _level_paint(self, readout: dict, entry: dict, pool: str) -> None:
        """A16.3: (re)target the drop/rise animation at this pool's new level.

        "Animate from the last DISPLAYED level" (bar-spec.md Node rules) means: if the strip is
        currently showing THIS pool (mid-animation or settled), start from `_level_current` -- wherever
        it actually is; otherwise start from this pool's OWN last known level (`_level_state`, seeded at
        spawn from where it actually starts -- shield at 0, not 6, see `_after_spawn`). A change mid-
        animation therefore retargets the one running task rather than queuing a second (never queue,
        per spec) -- bumping `_level_gen` is enough since `_level_animate` checks it at every step.

        RAPID-RETRIGGER GUARD (review 2026-09-07, safety): a change landing within `min_gap_ms` (default
        400) of the last one is `rapid` -- `_level_animate` skips the lead freeze AND the all-off blink
        for it and steps straight from wherever the strip already is. Automatic fire is a burst of drops
        inside one second; without this, EVERY one of them replays its own dark all-off blink, which is a
        dark->lit transition each time -- `poolgauge.py`'s own docstring already flags that band as a
        photosensitivity risk ("looks like it's having a seizure"). The steps still carry the damage; the
        blink was never information, only ceremony."""
        levels = entry["levels"]
        target = self._level_for(entry, pool)
        if pool == self._readout_last_pool and self._level_current is not None:
            prev = self._level_current
        else:
            prev = self._level_state.get(pool, target)
        # ⚠ `_level_state[pool]` is written by `paint()` ONLY, i.e. only for a level a step actually put on
        # the strip. It used to be set to `target` here, before the animation ran, so an animation cut short
        # by ANOTHER pool's change (one shared `_level_gen` cancels across pools) left this pool remembering
        # a level it never reached -- and its next drop then animated from there while the phone animated
        # from where it actually got to. `engine.js` records inside its own paint (`_roLevels[pool] = lvl`),
        # so this is the phone's rule, not a new one. Found at session close, 2026-09-07.
        if pool == self._readout_last_pool and prev == target:
            return                                   # already showing this pool at this exact level
        self._readout_last_pool = pool
        lead_s = float(readout.get("lead_ms", _pg.READOUT_LEAD_MS)) / 1000
        gap_s = float(readout.get("blink_gap_ms", _pg.READOUT_BLINK_GAP_MS)) / 1000
        step_s = float(readout.get("step_ms", _pg.READOUT_STEP_MS)) / 1000
        blink_s = float(readout.get("blink_ms", _pg.READOUT_BLINK_MS)) / 1000
        hold_s = float(readout.get("hold_s", _pres.READOUT_HOLD_S))
        min_gap_s = float(readout.get("min_gap_ms", _pg.READOUT_MIN_GAP_MS)) / 1000
        now = self.now()
        rapid = self._level_last_start is not None and (now - self._level_last_start) < min_gap_s
        self._level_last_start = now
        self._level_gen += 1
        self._readout_gen += 1      # F54: a reload glance's pending revert (a `_readout_revert` task) must not land under this animation -- engine.js `_readoutAnimStart` sets `_roAnimating`, which its hold poll defers to
        gen = self._level_gen
        self._spawn_task(self._level_animate(gen, levels, prev, target, pool, rapid, lead_s, gap_s, step_s, blink_s, hold_s))

    async def _level_animate(self, gen: int, levels: list, prev: int, target: int, pool: str, rapid: bool,
                              lead_s: float, gap_s: float, step_s: float, blink_s: float, hold_s: float) -> None:
        """The whole life of one change, ONE task start to finish (never split across concurrent tasks --
        the settle-blink and the hold-then-revert used to race in an earlier draft of this, see git
        history): show the level you were at (`lead_s`) and, for a drop, one all-off blink (`gap_s`) --
        both skipped when `rapid` (see `_level_paint`) -- step one level per `step_s` until the target (no
        re-lighting -- a gain has no lead and no blink either way, review 2026-09-07: it steps up
        immediately, matching engine.js), settle, blink the target if it is a partial level for `hold_s`
        worth of `blink_s` cycles (a plain countdown, not a wall-clock deadline, so it terminates the
        same way under a test's instant `sleep` stub as it does on real hardware), then revert to the
        gun's rest frame. `gen` is checked before every write; a newer paint (`_level_paint`) or the life
        ending bumps `_level_gen` and every checkpoint below sees it and returns -- nothing here is ever
        cancelled from outside."""
        def live() -> bool:
            return gen == self._level_gen and self.alive

        async def paint(l: int) -> None:
            frame = levels[l][0]
            self._readout_frame = frame
            self._level_current = l
            self._level_state[pool] = l          # what this pool has actually SHOWN (see _level_paint)
            await self.write([frame], f"readout {pool} level {l}/6", gap_ms=0)

        if not live():
            return
        if target == prev:
            await paint(prev)                        # a pool switch with no level change: still show it
        elif target < prev:
            if not rapid:
                await paint(prev)
                await self.sleep(lead_s)
                if not live():
                    return
                off = levels[0][0]                   # "all segments off" IS level 0's solid frame (dark)
                self._readout_frame = off
                # ⚠ deliberately NOT `_level_current = 0`. The all-off blink is ceremony, not a level, and
                # `engine.js` leaves its own level bookkeeping untouched here. Recording it meant a same-pool
                # retrigger landing inside the 80 ms gap read prev=0, saw target > prev, and ran the GAIN
                # branch -- stepping UP, with no lead and no blink, for what was actually a continuing drop.
                await self.write([off], f"readout {pool} blink", gap_ms=0)
                await self.sleep(gap_s)
                if not live():
                    return
            for l in range(prev - 1, target - 1, -1):
                await paint(l)
                if l != target:
                    await self.sleep(step_s)
                    if not live():
                        return
        else:                                         # a gain: no lead, no blink, ever -- step up immediately
            await paint(prev)                        # engine.js: `step(from)` unconditionally, rapid or not
            for l in range(prev + 1, target + 1):
                await paint(l)
                if l != target:
                    await self.sleep(step_s)
                    if not live():
                        return
        # A16.5 (2026-09-09, found on the gun): the drain has finished. If THIS pool is now empty and
        # something inward still has value, hand over and show that instead of holding an all-dark
        # strip for `hold_s`. Dark is the reading a player takes as "nothing left", and the shot that
        # exposed this took armour 35 -> 0 while health was untouched at 45/45 -- the body went dark
        # while the player was at full health. The drain still played in full, so nothing is hidden;
        # the handover only replaces the dead hold that followed it. Mirrors `engine.js`.
        if target == 0:
            nxt = _pg.handover_pool(pool, self._pool_values(), self._readout_configured())
            if nxt != pool:
                inner = self._readout_entry(nxt)
                if inner:
                    await self.sleep(step_s)                 # a beat, so "it is gone" registers first
                    if not live():
                        return
                    pool, levels = nxt, inner["levels"]
                    target = self._level_for(inner, nxt)
                    # The handed-over pool is now what a RELOAD would glance. The stage has no reload
                    # path yet (F54), so this line changes nothing here today -- it is written to match
                    # `engine.js`, which does have one and where omitting it makes a glance straight
                    # after a handover re-derive the EMPTIED pool and repaint the very dark frame this
                    # feature exists to remove. Mirroring it now costs a line; discovering the
                    # divergence the day F54 is built costs a bench evening, which is this week's
                    # recurring bill.
                    self._readout_last_pool = pool
                    await paint(target)
        partial = levels[target][1] is not None
        self._level_partial = partial
        if partial:
            reps = max(1, round(hold_s / blink_s)) if blink_s > 0 else 1
            on = True
            for _ in range(reps):
                await self.sleep(blink_s)
                if not live():
                    return
                on = not on
                frame = levels[target][0] if on else levels[target][1]
                self._readout_frame = frame
                await self.write([frame], f"readout {pool} blink", gap_ms=0)
        else:
            await self.sleep(hold_s)
        if not live():
            return
        g = self.bundle.get("gun") or {}
        rest = g.get("rest")
        # ⚠ `_readout_last_pool` deliberately SURVIVES the revert (F54, 2026-09-11): engine.js keeps
        # `_readoutLastPool` / `_roPool` / `_roLevel` across its hold expiry and clears them only at death
        # and at the next `_gunTake`. That is what lets a reload glance "the real state even after the
        # ordinary hold already reverted to rest", and what makes a same-pool, same-level change after the
        # revert a NO-OP there (`_roPool === pool && _roLevel === level`). This used to null it here, so
        # the bench repainted a level the phone leaves alone and could never glance after a revert.
        self._level_current = None
        self._level_partial = False
        if rest and self._readout_frame != rest:
            self._readout_frame = rest
            await self.write([rest], "readout rest", gap_ms=0)

    async def _hurt_debounced(self, frames: list[str], hurt_gen: int, since: float) -> None:
        """HURT_DEBOUNCE_S (review 2026-09-19, mirrors engine.js's HURT_DEBOUNCE_MS): the write sits here
        for the hold, not on the wire. A death, a match end, a panic, a BLE drop or a new life clears
        `_pending_hurt_write` first, and this is a no-op (office test 2026-09-19). `_level_gen` is NOT the
        check here: this file bumps it on every readout animation, so a second hit in the hold used to
        drop the line, which engine.js (`_lightGen`, teardown only) never did.
        F375 (engine.js): the hold ends only after HURT_DEBOUNCE_S with no damaging `$HP` (each hit restarts
        it), and a heal back to LOW_HEALTH_HP drops the line. F478: it also waits for the gun audio model to go
        quiet, as engine.js does."""
        # F478: whole milliseconds, as the gun audio model keeps them (a float clock against a rounded clip end would
        # read a quiet gun as busy by a fraction of a millisecond and wait again).
        debounce_ms, since_ms = round(HURT_DEBOUNCE_S * 1000), round(since * 1000)
        due = since_ms + debounce_ms          # from the crossing itself, not from when this task first runs
        await self.sleep(HURT_DEBOUNCE_S)
        while self._pending_hurt_write and self._hurt_gen == hurt_gen:
            # F478 (engine.js `_hurtLineTry`): the line never queues behind a clip the gun model still holds, where a
            # scream can overtake it, so the hold also runs until the gun is quiet.
            now = self._now_ms()
            self._audio_sync(now)
            busy = self._gun_audio.playing_until(now)
            want = max(round(self._hurt_quiet_at * 1000) + debounce_ms, busy if busy > now else 0)
            if not (want > due and want > now):   # `want > now`: a late wake-up does not wait again
                break
            if want - since_ms > round(HURT_MAX_WAIT_S * 1000):   # types.py HURT_MAX_WAIT_MS: said this late, it is noise
                self._pending_hurt_write = False
                self._log(f"low-health line dropped: no quiet gun within {round(HURT_MAX_WAIT_S * 1000)} ms (F375)", "info")
                return
            wait, due = want - max(due, now), want   # engine.js: from the later of the last due time and now; a clock that does not move cannot loop
            await self.sleep(wait / 1000)
        if not self._pending_hurt_write or self._hurt_gen != hurt_gen:
            return                                    # cancelled by a death that landed first
        self._pending_hurt_write = False
        if not self.alive or not 0 < self.hp < LOW_HEALTH_HP:
            return
        self._hs_gen += 1
        await self.write(frames, "low health", gap_ms=0)

    async def _down_rearm(self, life: int, down: dict) -> None:
        """§3.2 (2026-09-07 bench, led-language.md): the firmware runs its OWN bright out-flash on the
        headset's small LED for the whole life, for free -- we write NOTHING to the headset at death any
        more (the old node-driven pulse this replaced was >=2x dimmer and cost ~80 writes/min). This is
        belt-and-braces ONLY: one `down['rearm']` write ($HLOOP) after the hands-off window, restoring the
        flash at native drive or better for any life where a blank slipped through (an older node, a
        teardown race, a mode that still paints effect 6). Gated on the life counter, like `_gun_take`, so
        a revive before the window elapses cancels it -- `revive()` also writes `down['stop']` directly."""
        await self.sleep(float(down.get("rearm_after_ms", 2500)) / 1000)
        if self.alive or life != getattr(self, "_life", 0):
            return                                                    # revived (or died again) before the window
        if self._op_revive_held:
            return                                                    # F530: an operator revive lands now; a rearm first is noise
        await self.write([down["rearm"]], "down rearm (belt-and-braces -- the native flash is already running)", gap_ms=0)

    def _gun_rest(self) -> str | None:
        g = self.bundle.get("gun")
        if not g or not g.get("rest"):
            return None
        if g.get("in_play") != "health" or not g.get("bands"):
            return g["rest"]
        frac = self.hp / self.max_hp if self.max_hp > 0 else 1
        for thr, frame in g["bands"]:
            if frac > thr:
                return frame
        return g["bands"][-1][1]

    # ---- the guided walkthrough ---------------------------------------------------------------------------
    def walk_plan(self) -> list[WalkStep]:
        """Every state this CONFIG can put the headset, gun body and sounds in, as ordered steps. Built from
        the compiled bundle, so a profile with the announcer off has no sound steps, night has no LED steps,
        and an event with nothing configured is not a step. Each step names what to look and listen for."""
        # `can_ir` depends on `set_emitter()` (attach/detach), which does NOT go through `recompile()` --
        # baked into the cache KEY (not just cleared by recompile) so plugging in the emitter mid-bench
        # immediately flips every step's `available`, never serving a stale plan from before it was attached.
        can_ir = self.bridge is not None or hasattr(self.mgr, "inject_hit")
        return self._memo(("walk_plan", can_ir), lambda: self._build_walk_plan(can_ir))

    def _build_walk_plan(self, can_ir: bool) -> list[WalkStep]:
        b = self.bundle; hs = b.get("headset") or {}; cues = b.get("cues", {}); leds = b.get("leds") or {}
        prof = _pres.resolve(self.config); g = b.get("gun")
        gun_txt = {"native": "firmware breathing in the team colour", "team": "held SOLID team colour (no breathing)",
                   "dark": "DARK body", "health": "full-health GREEN body"}[self.profile["gun"]]
        steps: list[WalkStep] = []
        def add(sid: str, title: str, look: str, action: str,
                args: dict[str, object] | None = None, needs_ir: bool = False) -> None:
            steps.append({"id": sid, "title": title, "look": look, "action": action, "args": args or {}, "needs_ir": needs_ir,
                          "available": (not needs_ir) or can_ir})
        add("arm", "PRE-GAME (armed, unspawned)",
            ("headset: TEAM COLOUR held" if hs.get("pregame") else "headset: dark") + (" · gun body: TEAM COLOUR held" if _pres.gun_pregame(prof, self.profile["tid"], self.profile["night"], bool(hs) or bool(g)) else " · gun body: dark") + " · no sound", "arm")
        takes = self.spawn_takes()                               # A15.2: the spawn line is ours; the first take is the family's boast
        cry = (takes[0]["id"] if takes else _voices.role_id(
            self.profile["voice"], "boast", self.profile["voice_slots"]
        )) or ""
        add("voice", f"VOICE: {self.speaker().upper()}",
            f"sound: {self.speaker()} '{_snd.describe(cry)}' -- the voice the gun will use for its death scream / pains / heal",
            "voice_line", {"id": cry})
        add("spawn", "GAME START",
            (("headset: WHITE double flash, then " + ("TEAM colour" if hs.get("in_play") == "team" else "DARK")) if hs else "headset: nothing (LEDs off)")
            + f" · gun body: {gun_txt} · sounds: countdown{', klaxon' if cues.get('klaxon') else ''}", "spawn")
        if can_ir:
            add("hit", "TAKING A HIT (emitter shoots you)",
                "gun: native hit flash, then " + ("the pool readout's band for whatever moved (shield/armour/health)" if g and g.get("readout") else "our hit_taken burst" if g else "no gun feedback") +
                (" · headset: " + ("flash then rest" if hs.get("hit") else "nothing") if hs else "") + (" · sound: hit_taken" if cues.get("hit_taken") else " · no hit sound"),
                "ir", {"kind": "shot"}, needs_ir=True)
            add("low_health", "LOW HEALTH (HP below 15, armour irrelevant)",
                "sound: the hurt line · headset: Callsign's fast blink · " + ("gun body: pool readout shows the health band" if g and g.get("readout") else "gun body: YELLOW then RED bands" if g and g.get("in_play") == "health" else "gun: hit flash only"),
                "ir", {"kind": "shot", "repeat": 1}, needs_ir=True)
            if self.profile["shields"]:
                # S29, and this is the step the next hardware pass is for: until the node drove `$LIFE`
                # grants nothing ever refilled a shield, so none of these four cues could be heard at all.
                # Shoot the shield off, then STOP SHOOTING and listen -- the wait is the mechanic.
                add("shield_cycle", "SHIELD BREAK AND RECHARGE (shoot it off, then wait)",
                    f"sound: the break cue, then the heartbeat every {SHIELD_LOOP_S:g}s while the shield is gone · "
                    f"after {SHIELD_REGEN_DELAY_S:g}s with NO further hits the heartbeat stops and the charge cue plays, "
                    f"then {self._shield_regen_step()}-point `$LIFE` grants every {SHIELD_REGEN_STEP_S:g}s refill the pool "
                    f"({self.max_shield} in about {(SHIELD_REGEN_GRANTS - 1) * SHIELD_REGEN_STEP_S:.1f}s) and "
                    "the ONLINE line plays at full. Any hit in the wait restarts the whole delay",
                    "ir", {"kind": "shot", "repeat": max(1, math.ceil(self.max_shield / 20))}, needs_ir=True)
            add("death", "DEATH (emitter kills you)",
                # §3.2 (2026-09-07 bench): the FIRMWARE flashes the headset's small LED brightly on its own
                # while you're down -- we write nothing extra there beyond a belt-and-braces $HLOOP rearm.
                ("headset: FIRMWARE flash (native, ~0.75s cycle) -- our $HLOOP rearm is insurance only"
                 + (", plus our slow big-LED blink in the opt-in colour" if hs.get("death") else "") + " · ") if hs else ""
                + "gun: died burst · sound: died line" if cues.get("died") else "no died sound", "ir", {"kind": "kill"}, needs_ir=True)
        else:
            add("death_overlay", "DEATH OVERLAY (no emitter: the frames only)",
                "headset out-blink + died burst + died line, without a real death", "event", {"kind": "died"})
        add("revive", "RESPAWN", (("headset: WHITE double flash then rest · " if hs.get("respawn") else "") + f"gun body: re-blanked, {gun_txt} · respawned burst/sound"), "revive")
        # A16 §3.3: held roles. `carrier`/`vip`/`beacon`/`extracted` are ONE flat state each (carrier is
        # WHITE now, never the flag's team colour, finding #11); `infected` alone stays per-team (the
        # one role whose colour is a team fact). A bundle that predates `headset.role` offers none of
        # these -- the stage never builds walkthrough steps off the pre-A16 `headset.carrier` shim, but
        # that shim itself stays in `presentation.headset_frames()` on purpose: every phone still in the
        # field runs an APK that predates `role` and falls back to reading it (FOLLOWUPS S10) -- this
        # slice ending at the BLE boundary is not the same as nothing on the other side reading it.
        role = hs.get("role") or {}
        if role.get("carrier"):
            add("carrier", "CARRYING A FLAG / OBJECTIVE", "headset: WHITE blink held; a hit keeps it blinking", "headset", {"name": "carrier"})
        if role.get("vip"):
            add("role_vip", "VIP", "headset: WHITE held; a hit keeps it lit", "headset", {"name": "vip"})
        if role.get("beacon"):
            add("role_beacon", "CARRYING THE RESPAWN BEACON", "headset: ORANGE blink held; a hit keeps it blinking", "headset", {"name": "beacon"})
        if role.get("extracted"):
            add("role_extracted", "EXTRACTED", "headset: WHITE held; a hit keeps it lit", "headset", {"name": "extracted"})
        for t in self.config["teams"]:
            if (role.get("infected") or {}).get(str(t["tid"])):
                add(f"infected_{t['tid']}", f"INFECTED (survivors see {t['name'].upper()})", "headset: that team's colour held; a hit keeps it lit", "headset", {"name": "infected", "tid": int(t["tid"])})
        if role:
            add("carrier_off", "ROLE ENDED (flag scored/lost, cured, extraction closed…)", "headset: back to the in-play rest (dark or team)", "headset", {"name": "carrier_off"})
        if g and g.get("readout"):
            add("reload_glance", "RELOAD GLANCE (A16 §3.1: the handle repaints the last-moved pool for reload_glance_s)",
                "gun body: the pool that last moved, SOLID at its current level, for 2 s (1 s at night), then rest -- "
                "needs a pool to have moved this life and a KNOWN reserve (fire one shot on a real gun, or the AMMO button on the fake)",
                "reload")
        # K1 / F102: the phone control point, rehearsed as a SEQUENCE of adverts (the model only announces a
        # change of hands, so a first advert is adopted silently) -- offered only when this game's objective
        # source is a phone: any other source makes `_hill_source_allowed` ignore every one of these.
        if self.config.get("station_source") == "phone":
            mine = int(self.profile["tid"])
            add("cp_neutral", "CONTROL POINT IN RANGE (neutral, nobody on it)",
                "no sound: a point we were not reading is adopted silently · log: control point 1 NEUTRAL", "station_advert",
                {"id": 1, "team": None, "value": 0, "present": True})
            add("cp_captured", "CONTROL POINT CAPTURED (built to 100 for us)",
                "sound: Hill Captured (VB0N), then the possession tick (U100) every 3 s, or 1.5 s while losing", "station_advert",
                {"id": 1, "team": mine, "held": True, "value": 100, "present": True})
            add("cp_contested", "CONTROL POINT CONTESTED (an enemy on our point, draining it)",
                "sound: Hill Contested (VB0O) once (10 s floor) · the score tick stops while contested", "station_advert",
                {"id": 1, "team": mine, "held": True, "contested": True, "falling": True, "value": 60, "present": True})
            add("cp_lost", "CONTROL POINT LOST (drained to 0: neutral again)",
                "sound: Hill Lost! (VB0P) · the tick stops", "station_advert",
                {"id": 1, "team": None, "value": 0, "present": True})
            add("cp_away", "WALK AWAY FROM THE POINT (the advert stops)",
                f"silence: 'hill presence expired' in the log after ~{2 * CONTROL_STALE_S:g} s ({CONTROL_STALE_S:g} s of the entry being read, then {CONTROL_STALE_S:g} s of freshness, as on the phone), and NO Lost line (nobody took it)", "station_stop")
        for sid, medals in MEDAL_STACKS:
            have = [m for m in medals if cues.get(m)] if medals else (["kill"] if cues.get("kill") else [])
            if have:
                add(f"medal_{sid}", "KILL FEEDBACK: " + " + ".join(have).upper(), "sight: green $SFLASH · sound: " + " then ".join(have) + " (2 s apart)", "kill", {"medals": medals})
        covered = {"hit_taken", "died", "respawned", "low_health", "kill", "first_blood", "double_kill", "triple_kill", "killing_spree", "killtacular", "unstoppable"}
        for ev, spec in prof["events"].items():
            if ev in covered:
                continue
            has = bool(cues.get(ev)) or bool(leds.get(ev))
            if not has:
                continue
            look = ("sound: " + ev if cues.get(ev) else "no sound") + (" · gun: 3-flash burst" if leds.get(ev) else "") + (" + headset colour" if any(str(s[0]).startswith("$HLED") for s in leds.get(ev, [])) else "")
            add(f"event_{ev}", f"EVENT {ev.upper()} ({spec.get('source', 'mc').upper()}-driven)", look + " · " + (spec.get("desc") or ""), "event", {"kind": ev})
        add("end", "GAME END (everyone)", ("sound: game over line" if cues.get("game_over") else "no game_over sound") + (" · gun: burst" if leds.get("game_over") else "") + " · then the teardown: LEDs off, headset dark", "game_end", {"outcome": "game_over"})
        if cues.get("victory"):
            add("end_victory", "GAME END (winners)", "sound: Victory! + sting, then the teardown", "game_end", {"outcome": "victory"})
        return steps

    def walk_start(self) -> dict:
        walk: WalkState = {"steps": self.walk_plan(), "i": 0, "verdicts": {}, "started": self.now(),
                           "done": False, "profile": self.profile.copy(),
                           "summary": self.bundle.get("presentation")}
        self.walk = walk
        self._log(f"walkthrough: {len(walk['steps'])} steps for {self.profile['mode']} / {self.bundle.get('presentation', {}).get('preset')}", "ok")
        return self.state()

    def walk_current(self) -> WalkStep | None:
        w = self.walk
        if not w or w["done"]:
            return None
        return w["steps"][w["i"]]

    async def walk_play(self) -> dict:
        """(Re)play the current step's action."""
        step = self.walk_current()
        if not step:
            return self.state()
        if not step["available"]:
            self._log(f"walkthrough {step['id']}: needs the emitter -- skip it", "warn")
            return self.state()
        fn = getattr(self, step["action"])
        out = fn(**step["args"])
        if asyncio.iscoroutine(out):
            await out
        walk = self.walk
        if walk is not None:
            self._log(f"walkthrough {walk['i'] + 1}/{len(walk['steps'])}: {step['title']}", "info")
        return self.state()

    def walk_verdict(self, ok: bool | None, note: str = "") -> dict:
        """Record PASS (True) / FAIL (False) / SKIP (None) for the current step and advance."""
        w = self.walk; step = self.walk_current()
        if not w or not step:
            return self.state()
        rec = {"t": time.time(), "step": step["id"], "title": step["title"], "ok": ok, "note": note,
               "mode": self.profile["mode"], "preset": (self.bundle.get("presentation") or {}).get("preset"),
               "gun": self.profile["gun"], "headset": self.profile["headset"], "night": self.profile["night"], "config_id": self.config.get("config_id")}
        w["verdicts"][step["id"]] = {"ok": ok, "note": note}
        try:
            self.verdict_sink(rec)
        except Exception as e:                       # a full disk must not stop the walk
            self._log(f"verdict not saved: {e}", "warn")
        self._log(f"verdict {step['id']}: {'PASS' if ok else 'SKIP' if ok is None else 'FAIL'}{' -- ' + note if note else ''}", "ok" if ok else "warn" if ok is False else "info")
        w["i"] += 1
        if w["i"] >= len(w["steps"]):
            w["done"] = True
            fails = [k for k, v in w["verdicts"].items() if v["ok"] is False]
            self._log(f"walkthrough done: {len(w['steps']) - len(fails)} pass, {len(fails)} fail" + (" -- " + ", ".join(fails) if fails else ""), "ok" if not fails else "warn")
        return self.state()

    def walk_stop(self) -> dict:
        self.walk = None
        self._log("walkthrough stopped", "info")
        return self.state()

    # ---- state / log --------------------------------------------------------------------------------
    def _log(self, text: str, kind: str = "info", why: str = "") -> None:
        self.log.append({"t": round(self.now(), 2), "kind": kind, "text": text, "why": why})

    def _voices_options(self) -> list[_voices.VoiceCatalogOption]:
        """`voices.options()` -- the full voice picker -- depends on nothing but `VOICE_PACKS` and the
        catalog file, never on this instance's profile/bundle, so it is cached ONCE and never
        invalidated (unlike `_memo`, which is cleared on every `recompile()`). Measured the single
        biggest cost in `state()`: it calls `voices.lines()` once per family in `VOICE_PACKS`, and each
        of those walks the ~2477-id catalog rebuilding `sounds.on_gun_ids()` from scratch."""
        if self._voices_options_cache is None:
            self._voices_options_cache = _voices.options()
        return self._voices_options_cache

    def _memo(self, key, builder: Callable[[], Any]):
        """One entry of the `state()` cache (see `__init__`): built once per `recompile()`, kept until
        the next one. Never for a field that can change WITHOUT a recompile -- those get merged back in
        fresh by the caller, on top of whatever this returns."""
        if key not in self._cache:
            self._cache[key] = builder()
        return self._cache[key]

    def event_catalog(self) -> list[dict]:
        return self._memo("event_catalog", self._build_event_catalog)

    def _build_event_catalog(self) -> list[dict]:
        prof = _pres.resolve(self.config)
        voice, slots = self.profile["voice"], self.profile["voice_slots"]
        pset = _voices.pset_ids(voice, slots)
        out = []
        for ev, spec in prof["events"].items():
            snd = spec.get("sound")
            row = {"event": ev, "group": spec.get("group"), "source": spec.get("source"),
                   "desc": spec.get("desc"), "has_sound": bool(snd), "sound": snd,
                   "gun_led": spec.get("gun_led"), "headset": spec.get("headset")}
            if isinstance(snd, str) and snd.startswith("voice:"):
                vid = _voices.role_id(voice, snd[6:], slots)
                row["voice_id"] = vid
                row["voice_words"] = _snd.describe(vid) if vid else ""
            fw = [{"role": r, "field": _voices.PSET_FIELD[r], "id": pset[r], "words": _snd.describe(pset[r])}
                  for r in _voices.PSET_ROLES if _voices.PSET_PLAYS_ON.get(r) == ev and pset.get(r)]   # an EMPTY field (A15.2 cry) plays nothing
            if fw:
                row["firmware"] = fw
            out.append(row)
        return out

    def board_view(self) -> dict:
        v = self.board_voice
        out = dict(self._memo(("board_view", v), lambda: self._build_board_view(v)))
        # LIVE: changes without a recompile (soundboard playback, a verdict click) -- never cached.
        out["playing"] = self.board_playing
        out["verdicts"] = self.voice_verdicts.get(v, {})
        return out

    def _build_board_view(self, v: str) -> dict:
        fam = _voices.family(v)
        return {"voice": v, "family": fam, "speaker": _voices.family_name(fam), "lines": self.board_lines(),
                "candidates": _voices.candidates(v), "is_game_voice": v == self.profile["voice"]}

    def _role_takes(self, role: str) -> list[dict]:
        """`[{id, words}]` for a role the node plays from a pool, read off the compiled bundle's `cue_pools`
        (2+ takes) or `cues` (one take) -- what will ACTUALLY play. `[]` for a bundle that carries neither
        (a pre-A15.3 compiler has no `pain_*` cue)."""
        pool = (self.bundle.get("cue_pools") or {}).get(role)
        cue = self.bundle.get("cues", {}).get(role)
        frames = pool if isinstance(pool, list) and pool else ([cue] if cue else [])
        ids = [i for i in (_cue_id(f) for f in frames if f) if i]
        return [{"id": i, "words": _snd.describe(i)} for i in ids]

    def voice_view(self) -> dict:
        out = dict(self._memo("voice_view", self._build_voice_view))
        # LIVE: change per ARM/REROLL or per life, without necessarily going through a recompile
        # (`scream_this_life` is set by `_scream_take()` on every spawn/revive) -- never cached.
        out["rolled"] = dict(self.rolled)
        out["scream_this_life"] = self.scream_this_life
        return out

    def _build_voice_view(self) -> dict:
        voice, slots = self.profile["voice"], self.profile["voice_slots"]
        fam = _voices.family(voice)
        bv = self.bundle.get("voice") or {}
        return {"id": voice, "family": fam, "speaker": _voices.family_name(fam),
                "pset": _voices.pset_ids(voice, slots), "kill": _voices.role_id(voice, "kill", slots),
                "slots": dict(slots), "roles": list(_voices.VOICE_ROLES), "sound_roles": list(_voices.SOUND_ROLES),
                "fields": dict(_voices.PSET_FIELD), "plays_on": dict(_voices.PSET_PLAYS_ON),
                "lines": _voices.lines(voice, slots), "candidates": _voices.candidates(voice),
                "pools": dict(bv.get("pools") or {}),
                "spawn": self.spawn_takes(),                     # A15.2: the takes one of which plays on every spawn / revive
                "cue_pools": {ev: [{"id": _cue_id(f), "words": _snd.describe(_cue_id(f) or "")} for f in pool]
                              for ev, pool in (self.bundle.get("cue_pools") or {}).items() if isinstance(pool, list)},
                # A15.3: the death-scream takes (one $PSET write per life) and the pain pools (one per SURVIVED hit,
                # chosen by damage) -- both [] for a pre-A15.3 bundle, so the page falls back to the old pickers.
                "pset_pool": [{"id": i, "words": _snd.describe(i)} for i in (bv.get("pset_pool") or [])],
                "pain": {"short": self._role_takes("pain_short"), "long": self._role_takes("pain_long"),
                         "melee": self._role_takes("pain_melee"), "long_min": bv.get("pain_long_min", _voices.PAIN_LONG_MIN_DAMAGE)},
                # F685: the $PSET t15 painRelief field ships empty and the node plays the `healed` line on a health
                # rise. `heal` is what the bundle will play (`cues.healed`, [] when the profile has no heal line);
                # `heal_line` is what `voice:healed` resolves to for this voice (a `pain_relief` pick included).
                "heal": self._role_takes("healed"),
                "heal_line": [{"id": i, "words": _snd.describe(i)} for i in _voices.role_ids(voice, "healed", slots)],
                # the node-state lines (reload nag, the shield cues), read off the bundle like `heal`: a muted event
                # lists nothing. `shield_online` plays no sound in a game (F349), only in a try-out; the page says so.
                "node_lines": {r: self._role_takes(ev) for r, ev in (("reload_nag", "reload_nag"), ("shield_down", "shield_down"),
                               ("shield_charging", "shield_charging"), ("shield_full", "shield_online"), ("shield_loop", "shield_loop"))}}

    def ir_registers(self) -> dict:
        """Which IR buttons this game's gun will even REGISTER: a word registers only if the head carries a `$SIR`
        row for its protocol (F11: no row = silently ignored). Walkthrough 2026-09-04: medic and the station words
        'did not work' -- the table has no proto 1 / 15 rows (F15 / B23). EMP has `$SIR,8,0,,1` = PLAIN damage today
        (fn 1, not fn 38 -- F225, 2026-09-17: fn 38 halves every hit)."""
        protos = set()
        for f in self.bundle.get("head", []):
            if f.startswith("$SIR,"):
                t = f.split(",")
                if len(t) > 1 and t[1].isdigit():
                    protos.add(int(t[1]))
        need = {"shot": 0, "kill": 0, "emp": 8, "medic": 1, "beacon": 15, "button": 15,
                "hill": 15, "hill_capture": 15, "hill_was_neutral": 15}
        return {k: {"proto": p, "registers": p in protos} for k, p in need.items()}

    def state(self) -> dict:
        hs = self.bundle.get("headset") or {}
        return {
            # A8: poolgauge's palette, the shield/armour hues and the dark rule -- the page keeps no copy of any.
            "palette": {"colours": [dict(e) for e in _pg.LED_PALETTE], "dark": list(_pg.DARK_INDICES),
                        "shield": _pg.SHIELD_COLOUR, "armour": _pg.ARMOUR_COLOUR},
            "link": {"connected": self.connected, "address": self.address, "alias": self.alias,
                     "emitter": getattr(self.bridge, "port", None) if self.bridge is not None else None,
                     "fake": hasattr(self.mgr, "inject_hit")},
            "profile": dict(self.profile),
            "presets": sorted(_pres.PRESETS), "modes": MODES, "gun_modes": GUN_IN_PLAY, "headset_modes": HEADSET_IN_PLAY,
            "teams": [{"tid": int(t["tid"]), "team_id": t["team_id"], "name": t["name"]} for t in self.config["teams"]],
            "summary": self.bundle.get("presentation"),
            "config_source": "mc" if self._external else "selectors",
            "config_id": self.config.get("config_id"),
            "presentation": self.config.get("presentation"),
            "model": {"spawned": self.spawned, "alive": self.alive, "hp": self.hp, "armor": self.armor,
                      "shield": self.shield, "max_hp": self.max_hp, "max_armor": self.max_armor,
                      "carrying": self.carrying, "auto_react": self.auto_react,
                      # engine.js `state()` publishes both: `beacon` is the last proto-15 word heard (F72),
                      # `hill` is the control point as the hill logic reads it ({owner (2 = neutral), at,
                      # from_neutral}, null once presence has expired). Derived from `beacon`, not a second source.
                      "beacon": dict(self.beacon) if self.beacon else None,
                      "pool_stale": self.pool_stale(),   # F208 (engine.js `state().poolStale`)
                      # F542 (engine.js `state().fireFirst`): the last lever reloaded the slot fired last; null after a shot
                      "fire_first": self._fire_first_shown(),
                      "cure": dict(self.cure) if self.cure else None,   # F264 (engine.js `state().cure`): null, or {verdict, at}
                      "hill": dict(self.hill) if self.hill else None,
                      "hills": self._hills_view(self.now()),   # F666: hill.js `hillsView`
                      # F54: the reload in flight ({at, s, slot}, null when none) and what the gun last REPORTED.
                      # Read ONCE through `_reloading_view()`, which is null past the deadline exactly like
                      # engine.js `reloadingMs()` -- so `elapsed_s` and `overrun` can never be published beside
                      # a takeover the next tick is about to book as a timeout (engine.js `state()`).
                      "reloading": self._reloading_view(),
                      "switching": ({**self.switching, "elapsed_s": round(self.now() - self.switching["at"], 2),
                                     "window_s": round(self._swap_window_s(), 2)} if self.switching else None),
                      "last_switch_s": self.last_switch_s,
                      # F123: the last takeover's verdict, and every button still physically down
                      "reload_outcome": dict(self.reload_outcome) if self.reload_outcome else None,
                      "held": {str(k): round(self.now() - v, 2) for k, v in self.held.items()},
                      "last_button": dict(self.last_button) if self.last_button else None,
                      "ammo": self.ammo, "reserve": self.reserve, "active_slot": self.active_slot,
                      # F15: the stun in flight (what the HUD's STUNNED takeover reads) and whether this game can stun at all
                      "stunned": ({"until": self.stunned["until"], "left_s": round(max(0.0, self.stunned["until"] - self.now()), 2),
                                   "ammo": {str(k): v for k, v in self.stunned["ammo"].items()}} if self.stunned else None),
                      "stun_enabled": self.stun_enabled, "stun_s": self.stun_s if self.stun_enabled else None,
                      # 2026-09-19 respawn profiles (engine.js `state()` weaponArming/shielded/downWarn, in seconds
                      # here): the time until a timed life's trigger goes live (None once it has), whether a
                      # station life's shield shows, and the down-screen warning level 1..3.
                      # F493/F497 (engine.js `_weaponArmingMs`): a queued burst counts the whole delay and the planned wait
                      "weapon_arming_s": (None if (wa := self._weapon_arming_ms(self.now())) is None else round(wa, 2)),
                      "shielded": bool(self._arm_pending and self._arm_pending["shield"] and self.alive),
                      "down_warn": self._down_warn,
                      # S16: the poison stack in flight (what the HUD's poison pill reads), null once it has
                      # expired, died with the player, or the match has ended.
                      "poison": ({"proto": self.poison["proto"], "per_tick": self.poison["per"],
                                  "left_s": round(max(0.0, self.poison["until"] - self.now()), 2),
                                  "by": dict(self.poison["by"]), "ticks": self.poison["ticks"]}
                                 if self.poison else None)},
            # F102: the objective source in force (the F70 gate) and the injected station adverts on the air
            "station_source": self.config.get("station_source"),
            "station_sources": sorted(STATION_SOURCES),
            "control_site": self._control_site,
            "stations": [{"id": e["id"], "kind": e["kind"], "team": e["team"], "state": e["state"], "value": e["value"],
                          "present": bool(e.get("present")), "advertising": bool(e.get("advertising")),
                          "age_s": round(self.now() - e["seen_at"], 2),
                          "flags": {k: bool(e["state"] & bit) for k, bit in ADVERT_CONTROL_STATE.items()}}
                         for e in self.stations.values()],
            "tele": dict(self.tele),
            # the flat sequences (start/hit/death/respawn/rest…) plus the A16 §3.3 held roles -- carrier
            # is ONE flat state now (WHITE, never the flag's team colour), not a per-team table, so it is
            # its own "roles" shape rather than living in this list any more (the deleted `carrier` shim
            # used to ride here).
            "headset_seqs": sorted(k for k, v in hs.items() if isinstance(v, list) and v and k != "pregame"),
            "roles": {n: (sorted((hs.get("role") or {}).get(n, {}).keys())
                          if isinstance((hs.get("role") or {}).get(n), dict) else bool((hs.get("role") or {}).get(n)))
                      for n in _pres.ROLE_STATES},
            "active_role": {"name": self._active_role[0], "tid": self._active_role[1]} if self._active_role else None,
            # A16 §3.1/§5: the transient gun-body pool readout, for the bench to watch shield/armour/health
            # move live -- `configured` is empty for a profile/older bundle with no readout at all.
            # A16.3: `level` (0-6) + `partial` (odd level -- currently blinking) are populated only while
            # a `levels`-bundle pool is actually shown; a `bands`-only bundle (or nothing painted yet)
            # leaves them null and the page falls back to decoding `frame` as a 3-segment strip.
            "readout": {"pool": self._readout_last_pool, "frame": self._readout_frame,
                        "level": self._level_current, "level_max": 6, "partial": self._level_partial,
                        "configured": [p.get("pool") for p in ((self.bundle.get("gun") or {}).get("readout") or {}).get("pools", [])],
                        # A16.3: the COMPILED level table and timings, so the page's LED simulator replays the
                        # frames MC actually ships rather than a hand-typed copy of them. A simulator fed its own
                        # literals proves nothing about the bundle -- that is the F52 "fallback literal" shape
                        # applied to a display, and it would happily show a beautiful animation of frames the gun
                        # never receives. 3 pools x 7 levels x 2 frames is ~42 short strings; measured negligible.
                        "levels": {p["pool"]: p.get("levels") for p in _ro_pools(self.bundle) if p.get("levels")},
                        # A8: poolgauge's own table for a stage with no bundle, so the page has no fallback of its own.
                        "fallback_levels": {p: _pg.readout_levels(p) for p in ("health", "armor", "shield")},
                        "rest": (self.bundle.get("gun") or {}).get("rest"),
                        "timings": {k: v for k, v in ((self.bundle.get("gun") or {}).get("readout") or {}).items()
                                    if k in ("lead_ms", "blink_gap_ms", "step_ms", "blink_ms", "min_gap_ms",
                                             "hold_s", "reload_glance_s")}},
            "events": self.event_catalog(),
            "voice": self.voice_view(),
            "voices": self._voices_options(),
            "board": self.board_view(),
            "voice_verdicts": self.voice_verdicts,
            "ir_kinds": list(IR_KINDS),
            "ir_registers": self.ir_registers(),
            "serial_ports": self.serial_ports(),
            "log": list(self.log)[-250:],
            "walk": self._walk_view(),
        }

    def _walk_view(self) -> dict | None:
        w = self.walk
        if not w:
            return None
        return {"i": w["i"], "n": len(w["steps"]), "done": w["done"], "current": self.walk_current(),
                "steps": [{"id": s["id"], "title": s["title"], "available": s["available"],
                           "verdict": (w["verdicts"].get(s["id"]) or {}).get("ok", "pending") if s["id"] in w["verdicts"] else "pending"} for s in w["steps"]]}
