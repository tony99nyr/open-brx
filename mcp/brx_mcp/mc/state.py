"""M-MC Session — the match state machine (docs/spec/contracts.md §5/§6, mc/API.md).

Owns: phase, roster (player_num), teams, GameConfig draft, node registry, readiness rollup,
kit-out/tutorial pushes, lobby push + acks, start/reschedule/abort, controls, hydrate answer,
and the Scorer for the current match. Everything the UI sees is `snapshot()` (API.md State).
"""
from __future__ import annotations

import copy
import json
import logging
import random
import re
import secrets
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, NotRequired, TypedDict, cast, get_args
from urllib.parse import quote

from . import presentation as _pres
from .. import voices as _voices
from .. import hitaudio as _ha
from . import compile as _compile      # A31: `mc_verify` / `full_coverage` — one coverage model
from . import config_merge as _config_merge
from . import configcheck as _check
from .snapshot_codec import SnapshotCodec, is_aborted_row
from .perks import canonical_perk_id
from . import frames as _frames      # A36: reading a pushed head / a gun's echo back
from . import gamepick as _gamepick    # F411: GamePick defaults/derive/compose — no import back to state.py
from . import pieces as _pieces
from . import policy as _policy
from .interfaces import Compiler as CompilerPort
from .clockwatch import ClockWatch
from .scoring import STATION_HISTORY_MAX, Scorer
from .match import Match, parse_snapshot, snapshot_departed_station
from .stations import StationRegistry, BATTERY_LOW_PCT
# STATION_* re-exports remain for tests that import them from state.py.
from ..modes.registry import default_params as _default_params, params_schema_json as _params_schema_json, \
    validate_mode_params as _validate_mode_params, \
    requires_coverage as _requires_coverage                        # A18: the mode's own rules, engine-declared
from .tunnel import TunnelError
from .types import ROSTER_PHASES, OBJECTIVE_MODES, OWNERSHIP_SCORED_MODES
from .types import (StationUpdate, CLOCK_STEP_MS, CLOCK_TIE_MS, ECHO_FAULT, GUN_CONFIG_FAULT, GUN_DID_NOT_TAKE_CONFIG, GUN_FLAPPING_LINE, GUN_LINK_LOST, POOL_FAULT,
    STALE_ACK_FAULT, STATION_ARMED_OLDER, STATION_BATTERY_LOW, STATION_BRING_BACK, STATION_NOT_ARMED, DEFAULT_RUNWAY_S, HEADSET_LINK_PROOF_MS, MAX_PLAYERS, MAX_TAG_LEN,
                    OFFLINE_AFTER_MS, POOL_CHECK_SETTLE_MS, RESPAWN_PROFILE_MIN_APP,
                    STALE_AFTER_MS, STALE_LIVE_RETELL_MS, STATION_TEAM_ANY, SYNC_STUCK_S, ReleaseReason, Event, FeedEntry,
                    ConfigView, Coverage, EndDeliveryRow, EndDeliveryView, FrameBundle, GameAnnouncementView, GameConfig,
                    GamePick, LastMatch, MatchItemKey, PieceKind,
                    KitView, LanPublic, LanView, TunnelAuto, LobbyAck, LobbyView, Loadout, LoadoutOverrides, LoadoutPolicy,
                    LoadoutPool, McConfidence, NoticesView, OperatorActionResult, OperatorCmd, PerkView, ModeInfo, Phase, PhaseRefusalBody, Player,
                    LiveRow, ReadinessRow, ReadinessSnapshot, RecapStationRow, RecapSyncRow, RecapSyncView, RecapView, Respawn, ScanRow, SessionOptions,
                    SnapshotFeedRow, SlotRule, State, FailureView, NotSavingView, StationAssignment, StationDeparture, StationRestore, StationItem, PowerupSlot, PowerupsView, StationRef, StationControl, StationRange, StationReport, RangeEdit,
                    StationView, SyncAckState, SyncRow, SyncTotals, SyncView, VersionsView, RestoredFromView, RestoreFailedView,
                    StartNodeView, StartView, Stun, OrphanMatchView, Team, Weapon, WeaponSel, WinnerView, LiveView, NodeView,
                    app_tier, compatible, is_arm_state, is_station_kind, parse_app_ver, parse_win_by)

from . import powerups as _pu
from .powerup_ledger import PowerupLedger, PowerupRow
from .failures import FailureTrack

if TYPE_CHECKING:                      # `pieces.PieceStore`/`favourites.FavouriteStore` are attached by `__main__`/`create_app`
    from .favourites import FavouriteStore
    from .pieces import PieceStore

PHASES = get_args(Phase)      # the vocabulary itself lives on `types.Phase`, so the console's is generated from it

# A25: the session option table. `log_sync` gates the AUTOMATIC `pull_log` asks (recap / offer /
# reconnect); the operator's LOGS button (`reason: "manual"`) is never gated -- the whole point of
# "manual" is that the operator still gets a log when they ask for one.
OPTION_DEFAULTS: dict[str, Any] = {"log_sync": "auto"}
OPTION_VALUES: dict[str, tuple[str, ...]] = {"log_sync": ("auto", "manual")}
LOG_STATES = ("none", "offered", "pulling", "held", "complete")
PULL_REASONS = ("recap", "offer", "manual", "reconnect")
# 2026-09-16: how long the PRE-ARM CHECK shows a pushed gun as WAITING before it calls the silence a
# failure. A gun echoes a head inside ~1.5 s and the phone heartbeats every ~2 s, so 10 s is generous.
SYNC_ACK_TIMEOUT_MS = 10_000

# A42: the END re-delivery ladder — the gap before the 1st, 2nd, … re-push to a HUD that has not confirmed
# the end. Short at first (the ordinary cause is one lost frame to a phone that is standing right there),
# backing off to a minute, and then STOPPING: past ~137 s a phone is not slow to answer, it is gone, and
# A34's reconcile answers it from its own first heartbeat for as long as MC remembers the match (`_ended`).
END_RETRY_MS = (2_000, 5_000, 10_000, 20_000, 40_000, 60_000)
# A42: the phone phases that are a RECEIPT for the end of a NAMED match. `engine.js _endLocal` writes
# `frames.end` and moves the HUD to `kitted` while deliberately KEEPING `match_id` -- that pairing is the
# whole ack, and nothing else on the wire says "I took your end". Every other phase the engine can report
# (`idle`, `connected`, `lobby`, `armed`, `live` -- PHASES in engine.js) is NO CLAIM: see `_note_end_confirm`
# for why the absence of a denial must never be read as one.
END_CONFIRM_PHASES = ("kitted",)
VICTORY_STING_MAX_S = 30
_RELEASE_REASONS = get_args(ReleaseReason)


def release_app_version() -> str | None:
    """The app version on the GitHub Release, read from `webapp/download/build.json` (the sidecar
    `npm run android:apk` writes). Absent on a checkout that has never cut an APK, and absent in an
    installed/packaged MC -- both are fine: no sidecar simply means no RELEASE amber."""
    try:
        path = Path(__file__).resolve().parents[3] / "webapp" / "download" / "build.json"
        data = json.loads(path.read_text())
    except Exception:
        return None
    v = data.get("version") if isinstance(data, dict) else None
    return v if isinstance(v, str) and v else None


# A28.1: `lan.public` before anything has been started. `available` is overwritten the moment a Tunnel
# is attached; until then MC honestly says it has not looked.
# F401: a station's name as the console's recap shows it (`Recap.tsx` STATION_KIND_LABEL), so LOAD's sync warning
# and the recap row above it name the same station the same way.
_STATION_KIND_LABEL = {"respawn": "RESPAWN", "powerup": "POWERUP", "extraction": "EXTRACTION",
                       "bomb": "BOMB SITE", "control": "CONTROL POINT"}

PUBLIC_OFF: LanPublic = {"ws_url": None, "status": "off", "provider": None, "available": False, "was_up": False}


class CoverageRequired(ValueError):
    """A28.4: this mode declares `requires_coverage` and coverage is not full. The API answers 409
    `{error, coverage}` — a ValueError so every existing `except ValueError` path still catches it."""

    def __init__(self, msg: str, coverage: Coverage):
        super().__init__(msg)
        self.coverage = coverage
        self.status = 409

TEAM_DEFS: dict[str, Team] = {  # $TID: 1=blue, 2=yellow, 0=red (protocol §7i); tid 3 painted purple
    "blue": {"team_id": "blue", "name": "BLUE TEAM", "color": "#3a86ff", "tid": 1},
    "yellow": {"team_id": "yellow", "name": "YELLOW TEAM", "color": "#ffd23f", "tid": 2},
    "red": {"team_id": "red", "name": "RED TEAM", "color": "#ff5252", "tid": 0},
    # F423 (bench part 1, 2026-09-26): tid 3 stays GREEN on the wire (its combat identity, F35 -- green
    # is reserved for the headset's own death out-blink, so the wire cannot use it as a paint colour),
    # but the gun and headset PAINT it purple (`poolgauge.TEAM_DISPLAY_COLOURS`, `protocol/brx-protocol.md`
    # `$GLED`/`$HLED` rows). MC and the HUD used to call it GREEN TEAM too, which read wrong against the
    # gun in hand -- renamed to match what the gun actually shows. The wire tid (3) is unchanged.
    # F427 (2026-09-26): #7b2cbf read ~2.4-2.8:1 against MC's dark panels, under the 4.5:1 floor the
    # other three teams clear. Moved to #bf4ce6 (4.9-5.0:1 against panel and team-ink) -- a same-hue
    # lighten cleared contrast but landed too close, in RGB space, to CLASS_TAG's muted sniper/assault
    # tones (webapp/mc/test/tokens.test.ts), so the hue shifted a little too (272 -> 285 degrees).
    "purple": {"team_id": "purple", "name": "PURPLE TEAM", "color": "#bf4ce6", "tid": 3},
    "ffa": {"team_id": "ffa", "name": "FREE-FOR-ALL", "color": "#e8eef5", "tid": 1},
}


def _migrate_green_team_rows(teams: Any) -> list[Team]:
    """F423 (2026-09-26) renamed tid 3's team_id/name/colour from GREEN to PURPLE. A preset, saved game
    or session snapshot written before that migration still carries the old identity in its own frozen
    `teams` list (a config copy, not a live lookup into `TEAM_DEFS`) -- this rewrites any such row on
    load, so `team_id: "green"` never reaches a player phone, the console or a fresh recap again.
    `sanitize_config` calls this for every preset/saved-game load; `restore_snapshot` calls it directly
    for `self.teams`/`self.config["teams"]`, which are restored outside `sanitize_config` entirely.

    `teams` is untrusted (raw JSON off disk, or a client PUT), same as every other caller of this data
    before it reaches `sanitize_config`'s own shape checks -- this only ever rewrites a `team_id` it
    recognises as the old name and passes every row through untouched otherwise, so a malformed row is
    still refused downstream exactly as it was before this migration existed."""
    if not isinstance(teams, list):
        return cast(list[Team], teams)
    out: list[Team] = []
    for t in teams:
        if isinstance(t, dict) and str(t.get("team_id", "")).lower() == "green":
            t = {**t, "team_id": "purple", "name": "PURPLE TEAM", "color": TEAM_DEFS["purple"]["color"]}
        elif isinstance(t, dict) and t.get("team_id") == "purple" and str(t.get("color", "")).lower() == "#7b2cbf":
            t = {**t, "color": TEAM_DEFS["purple"]["color"]}   # saved between F423 and the contrast fix
        out.append(cast(Team, t))
    return out


def _migrate_green_player_row(p: Any) -> Any:
    """F423 (polish round 3): a player or standby row restored from a snapshot saved before the rename still
    points at `team_id: "green"`. Its team row is migrated above, so the player must follow it, or
    `compile._tid` finds no team and arms the player on tid 0 (RED)."""
    if isinstance(p, dict) and str(p.get("team_id", "")).lower() == "green":
        return {**p, "team_id": "purple"}
    return p

# Briefing copy verbatim from the Mission Control design export (A2 mode briefing panel).
# `preset` (led-language.md §4, mode-extensibility G3, 2026-09-07): the presentation preset each
# catalogued mode resolves to, so `default_config()` reads it straight off the mode row instead of
# `presentation.MODE_PRESET`'s own internal (and separately-keyed, "cs" not "counter_strike") table --
# a new mode added HERE picks up a preset the moment it names one, with no second table to update.
# `proven`: the mode has run a whole match on real taggers (TDM 2026-08-25 and 2026-09-01, FFA 2026-08-30,
# KotH through the gun 2026-09-10). The public site badges the others "in development" off this flag;
# flip it here, never on the site, when a mode has its first real match.
class EndDeliveryRecord(TypedDict):
    match_id: str
    player_id: str
    since: int
    tries: int
    next_t: int
    confirmed: bool
    confirmed_t: int | None
    exhausted: bool
    last_ok: bool


class ModeRow(TypedDict):
    """One row of `MODES` below. The catalogue is data, not wire shape, so it lives here rather than in
    `types.py`; the keys are exactly what `default_config()`, `modes()` and `game_brief()` read."""
    mode: str
    name: str
    abbr: str
    desc: str
    brief: str
    teams_text: str
    win_text: str
    respawn_text: str
    teams: list[str]                    # keys into TEAM_DEFS
    win_by: str
    frag_limit: int | None
    respawn: Respawn
    preset: str                         # led-language.md §4 / G3: the presentation preset the mode resolves to
    proven: bool
    mvp: bool                           # F405-adjacent scope cut (2026-09-25): MVP is TDM/FFA/KotH only; a
                                         # False row keeps its engine, config and tests -- `modes()` just
                                         # tells the console to hide it from the STOCK MODES picker
    station_source: NotRequired[str]    # F70: only the modes with an objective emitter carry one
    # F415: the MATCH SETTINGS items this mode offers, in order (games-presets.md §7) -- `modes()` copies
    # it straight onto `ModeInfo.match_items`. Absent on the post-MVP rows (never offered on PLAY, so no
    # schema has been decided for them yet); the console falls back to its own list for an absent row.
    match_items: NotRequired[list[MatchItemKey]]
    hold_target_s: NotRequired[int]     # Domination: the default score target (`scoring.hold_target_s`) a fresh config carries


MODES: list[ModeRow] = [
    {"mode": "tdm", "name": "TEAM DEATHMATCH", "abbr": "TDM", "desc": "Teams score per elimination",
     "brief": "Squads score a point per elimination. Downed players respawn after the delay and rejoin. The highest score at the time limit takes the match; the operator can also set an optional score cap.",
     "teams_text": "2–4 TEAMS", "win_text": "TIME · OPTIONAL SCORE CAP", "respawn_text": "ON · TIMED",
     # F413 (Tony, 2026-09-26: "lets default teams in all modes to red and blue like halo"): every team
     # mode now defaults to red (tid 0) + blue (tid 1); the operator picks the count (2-4) and the
     # colours on the MATCH SETTINGS strip (`match.teams`, games-presets.md §7).
     "teams": ["red", "blue"], "win_by": "kills", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 15},
     "preset": "standard", "proven": True, "mvp": True,
     "match_items": ["time", "kills", "countdown", "daynight", "silenced", "teams"]},
    {"mode": "ffa", "name": "FREE-FOR-ALL", "abbr": "FFA", "desc": "Every operator for themselves",
     "brief": "No teams — everyone is a target. Each elimination scores a point. The top score when time expires wins; the operator can also set an optional frag limit.",
     "teams_text": "NONE · ALL VS ALL", "win_text": "TIME · OPTIONAL FRAG LIMIT", "respawn_text": "ON · TIMED",
     "teams": ["ffa"], "win_by": "kills", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 15},
     "preset": "standard", "proven": True, "mvp": True,
     "match_items": ["time", "kills", "countdown", "daynight", "silenced"]},
    # F-scope A (2026-09-25): Tony -- "infection can be post mvp". Engine, config and tests stay; the row
    # just drops off the console's STOCK MODES picker (`mvp: False`, `state.modes()`).
    {"mode": "infection", "name": "INFECTION", "abbr": "INF", "desc": "One infected; survive the spread",
     "brief": "One operator starts infected. Survivors who go down switch sides and hunt their old squad. Survivors win by outlasting the clock; the infected win by converting everyone.",
     "teams_text": "SURVIVORS VS INFECTED", "win_text": "SURVIVE THE CLOCK", "respawn_text": "INFECTED ONLY",
     "teams": ["red", "blue"], "win_by": "survival", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 10},
     "preset": "infection", "proven": False, "mvp": False},
    # F-scope A (2026-09-25): Tony -- Last Man Standing is post-MVP too (F377 solo-winner gap moved to
    # post-mvp.md with it). Same treatment: `mvp: False`, everything else unchanged.
    {"mode": "lms", "name": "LAST MAN STANDING", "abbr": "LMS", "desc": "Limited lives, last alive wins",
     "brief": "Every operator carries a fixed pool of lives. Once they are spent there is no respawn. The last operator — or last squad — still standing takes the match.",
     "teams_text": "SOLO OR SQUADS", "win_text": "LAST ALIVE", "respawn_text": "OFF · LIVES",
     "teams": ["ffa"], "win_by": "survival", "frag_limit": None, "respawn": {"type": "none", "delay_s": 0},
     "preset": "last_stand", "proven": False, "mvp": False},
    # F-scope A (2026-09-25): Tony -- "i think extraction is probably post mvp". Same treatment.
    {"mode": "extraction", "name": "EXTRACTION", "abbr": "EXT", "desc": "Loot, reach the extract, survive the channel",
     "brief": "Gather loot, then reach an extraction point and channel the extract. It is loud: everyone hears the chopper coming and converges on you. Survive the timer and your loot is banked. Die and you drop it all for someone else to take.",
     "teams_text": "SOLO OR SQUADS", "win_text": "BANKED LOOT", "respawn_text": "ON · TIMED",
     "teams": ["red", "blue"], "win_by": "objective", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 15},
     "preset": "extraction", "proven": False, "mvp": False},
    # F70 (bench-proven end to end 2026-09-10): the hill is a BRX Smart Grenade in hill mode. It
    # broadcasts protocol-15 beacons carrying its OWNER's team, `hillbeacon.py` reads them and
    # `DominationEngine` scores possession, so the mode needs no station hardware at all -- hence
    # `station_source: "phone"` on the row (Tony 2026-09-24: the MVP hill is a Bluetooth control point, a phone
    # station today and a StickS3 once its presence capture is bench-proven; the grenade hill is POST-MVP but
    # stays selectable, `_CONFIG_KEYS`).
    # 🔴 `teams` is RED + BLUE by default (F413), tids 0 and 1, and staying off tid 2 is the load-bearing
    # part, not which two tids are used: YELLOW is tid 2, the team a NEUTRAL hill broadcasts, so a yellow
    # roster would read every uncaptured point as its own and take no hill damage (F82). KOTH is exactly
    # 2 teams and never offers yellow (`_merge_config`'s "teams" handling refuses both). `modes/driver.py`'s
    # `assign_teams` (the CLI/simulator's own, unrelated engine -- MC never calls it) still defaults
    # domination/koth to its own 1/3 pair; both `DominationEngine.add_player` and `Compiler.validate`
    # refuse a tid-2 hill roster outright regardless of which OTHER two tids are chosen -- tid 0 (RED)
    # is exactly as valid a hill team as 1 or 3 (`DominationEngine.add_player`'s own docstring: "Teams
    # 0, 1 and 3 are all free").
    # `win_by` is "objective" (possession time), the same value extraction already uses: `scoring.py`
    # names the winner from possession (`Scorer.winner()`) once any is reported, and a hold target
    # (F415, `scoring.hold_target_s`) ends the match the instant a team reaches it, the same as a kill
    # cap. With NO possession reported at all, the winner stays `undecided` rather than inventing one
    # from kills, and the UI renders that as "UNDECIDED — OBJECTIVE · HOST DECIDES" (Recap.tsx).
    {"mode": "koth", "name": "KING OF THE HILL", "abbr": "KOTH", "desc": "Hold the hill; possession scores",
     "brief": "One hill: a Bluetooth control point on the field, a spare phone in the utility role. Stand on the point to take it. An enemy point drains to neutral before it builds up for you, and the side with more living players on it moves it. Every second your side holds it with a living player on it banks possession. Most possession time when the clock runs out takes the match.",
     # F415 (2026-09-27): `app/src/engine.js` now sends a `possession` fact, and `scoring.py` names the
     # winner from it (`Scorer.winner()`) -- the "· HOST CALL" clause this used to carry was honest only
     # until that shipped (operator review 2026-09-10's own finding); dropped now that it has.
     "teams_text": "2 TEAMS", "win_text": "POSSESSION TIME", "respawn_text": "ON · TIMED",
     "teams": ["red", "blue"], "win_by": "objective", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 15},
     "preset": "standard", "station_source": "phone", "proven": True, "mvp": True,
     "match_items": ["time", "hold", "hill", "countdown", "daynight", "silenced", "teams"]},
    # Domination (Tony 2026-11-02, docs/domination-design.md §5): three Bluetooth control points, A, B and C. The one rule
    # that differs from KOTH: OWNERSHIP scores, not presence. A point a team owns scores 1 point a second for it, contested
    # or empty, until another team drains it to neutral (option B: first to 1000, `hold_target_s`, summed across hills,
    # F572). The station banks that clock as `own_ms` (utility.md §5d.6) and the phone accrues it while it hears the
    # point, contested or not (hill.js). A grenade carries no point id (F88), so the row is station-only: `validate`
    # refuses `station_source: "grenade"` for it. Red and blue, never yellow, for the same F82 reason as KOTH.
    {"mode": "domination", "name": "DOMINATION", "abbr": "DOM", "desc": "Own the hills; every owned hill scores",
     "brief": "Three hills, A, B and C: Bluetooth control points on the field. Stand on a hill to take it. An enemy hill drains to neutral before it builds up for you, and the side with more living players on it moves it. A hill your team owns scores a point a second for your team, whether or not anyone stands on it, until the other team drains it to neutral. The first team to the score target wins; if nobody reaches it, the side with more points at the whistle takes the match.",
     "teams_text": "2 TEAMS", "win_text": "HILL POINTS", "respawn_text": "ON · TIMED",
     "teams": ["red", "blue"], "win_by": "objective", "frag_limit": None, "respawn": {"type": "auto", "delay_s": 15},
     "preset": "standard", "station_source": "phone", "proven": False, "mvp": True, "hold_target_s": 1000,
     "match_items": ["time", "hold", "hill", "countdown", "daynight", "silenced", "teams"]},
]


# End of a private try-out: the gun goes idle and stays UNHITTABLE until the game is pushed. That is
# intended (it is a teardown), and it is a named constant so `test_clear_safety` can track the REAL
# list rather than a hand-copied duplicate that would drift silently.
TRYOUT_TEARDOWN = ("$SPAWN,,*", "$PLAYX,0,*", "$STOP,*", "$CLEAR,*", "$HLOOP,0,0,*",
                   "$HLED,0,0,0,0,0,0,*")

# The OPERATOR's line for an event whose subject MC could not name (`_alert_feed_text`). Every entry
# here is a `presentation.MC_TEXT` template that needs a `{who}`: with no subject, `feed_text` falls back
# to the HUD's own second-person copy, which is F118 all over again on the host console. These say the
# same thing about nobody in particular; the unresolved id is appended after them.
_MC_TEXT_NO_SUBJECT = {"lead_taken": "THE LEAD CHANGED", "lead_lost": "THE LEAD CHANGED",
                       "last_survivor": "ONE PLAYER IS LEFT STANDING", "infected": "A PLAYER WAS INFECTED"}

# THE KIT LOCKS AT START (2026-09-12). Everything a player carries is compiled into `frames`, and the only
# way to change a gun's frames is a `config` envelope -- which rewrites `frames.head`. Since A23/F121 that
# head is the DISARMED fn-28 `$SIR` table (the real one rides `frames.spawn`/`frames.revive`), and
# `engine.js _applyConfig` sets `spawned = false` while KEEPING an armed/live phase, with `resumeSchedule()`
# returning early in `live` -- so nothing re-spawns that gun. The player is then hit by everything, moves no
# pool and cannot fire, for the rest of the match. So no kit change is accepted once a match is running: the
# phone is told in its own words, the host in the operator's.
KIT_LOCKED = "THE MATCH HAS STARTED — YOUR KIT IS LOCKED UNTIL THE NEXT ONE"

# A36/F271's four push-curable proof prefixes, written once and matched once.
#
# They share a frame of reference: each answers "is this gun running the config we pushed?".
#
# They are also the exact set of blockers whose CURE IS THE PUSH ITSELF: a re-push replaces the head,
# clears the ack, the echo derived from it and the pool judgement made against it. `push_config`
# therefore does not count them as reds standing in its own way (A37) -- a blocker that says RE-PUSH
# while refusing the push is only clearable with `force`, which is the opposite of what it is for.
#
# START treats them differently: stale ack and query read-back are force-proof, echo is forceable,
# and the pool fault is earned only after the whistle.
# `_refuse_stale_ack` is force-PROOF -- the gun is on record naming another game's head, which is a
# fact, not a judgement -- while `_refuse_echo_mismatch` is FORCEABLE, because it rests on an
# inference nobody has benched (what a v4.32 gun emits in the 1.5 s after a `$WEAP` write; see that
# method). R2-5, polish loop iteration 2: this comment used to claim "START still refuses on every
# one of them" and START refused on exactly one -- an echo mismatch leaves the ack CURRENT, so
# `all_acked()` was true and the whistle blew on a gun that had just said it is carrying something
# else. The pool fault is deliberately not a START gate: it can only be earned
# in LIVE, by which time this game's whistle has already gone.
# Bench 2026-11-01 (brx1): GUN_DID_NOT_TAKE_CONFIG too. On 0.4.31 a `no_config` ack is a gun that answered with slot 0
# not loaded (F636), so a re-push is its first action; counting it as uncurable made the console offer "OVER N BLOCKED".
PUSH_CURES = (STALE_ACK_FAULT, ECHO_FAULT, POOL_FAULT, GUN_CONFIG_FAULT, GUN_DID_NOT_TAKE_CONFIG)

# R2-4/R2-6: the same question asked where the pool can only SUGGEST an answer. Both are AMBER --
# they ride in `ReadinessRow.ambers`, they gate nothing, and their instruction is the same one the
# red carries because a push is the only thing that settles any of it.
_POOL_BELOW_ADVISORY = "GUN POOL BELOW CONFIG"
_POOL_ARMOR_ADVISORY = "GUN ARMOR ABOVE CONFIG"


def cured_by_push(blocker: str) -> bool:
    """Is this readiness blocker one a re-push replaces (the four proofs, and a `no_config` ack)?"""
    return blocker.startswith(PUSH_CURES)


# F221 (Tony, 2026-09-25): every readiness line reads `WHAT IS WRONG: WHAT TO DO`, upper case, one colon.
# The list a line goes into (`blockers` or `ambers`) is the gate; the console picks the colour from the
# line's head (`webapp/mc/src/alerts/server.ts` SERVER_LINES). So a line never says "BLOCKS START" or
# "DOES NOT BLOCK": the list and the colour already say it. `test_mc_alert_wording.py` pins the rule.
WAITING_FOR_PHONE = "WAITING FOR THE PHONE: OPEN THE APP AND SET THE GUN"
CLOCK_NOT_SYNCED = "CLOCK NOT SYNCED: WAIT FOR THE PHONE TO SYNC"
WRONG_WIFI = "WRONG WI-FI OR MC UNREACHABLE: JOIN THE PHONE TO THE FIELD WI-FI"


def _ssid_base(name: str) -> str:
    """A dual-band router names its bands apart (`Field` and `Field-5G`): one network for this check."""
    base = re.sub(r"[ _-]?(5|2\.4|2)\s?G(HZ)?$", "", name.strip(), flags=re.I).lower()
    return base or name.strip().lower()     # a name that is only a band stays itself


def _net24(ip: object) -> str | None:
    parts = ip.split(".") if isinstance(ip, str) else []
    return ".".join(parts[:3]) if len(parts) == 4 and all(p.isdigit() for p in parts) and parts[0] not in ("0", "127") else None


def off_field_wifi_line(phone_ssid: object, mc_ssid: object, phone_ip: object = None, mc_ip: object = None) -> str | None:
    """F698 (A92, field 2026-12-06): the phone holds a Wi-Fi that is not MC's. A phone that joined a hotspot reached MC
    over backhaul and looked fine, but it would never sync on the field Wi-Fi. By name when both are known (Android 12
    and later give the phone's name only with a location permission the app does not hold), else by the /24 of the
    phone's Wi-Fi address against MC's. None when neither pair can say."""
    named = lambda s: isinstance(s, str) and bool(s.strip())
    if named(phone_ssid):   # a phone writes this: an SSID is at most 32 bytes, and no control character reaches the board
        phone_ssid = "".join(c for c in str(phone_ssid) if c.isprintable() and c != '"')[:32]
    to = f'"{mc_ssid}"' if named(mc_ssid) else "THE FIELD WI-FI"
    if named(phone_ssid) and named(mc_ssid):
        if _ssid_base(str(phone_ssid)) == _ssid_base(str(mc_ssid)):
            return None
        return f'OFF THE FIELD WI-FI (ON "{phone_ssid}", MC ON "{mc_ssid}"): JOIN THE PHONE TO {to}'
    pn, mn = _net24(phone_ip), _net24(mc_ip)
    if not pn or not mn or pn == mn:
        return None
    return f"OFF THE FIELD WI-FI (ON {pn}.X, MC ON {mn}.X): JOIN THE PHONE TO {to}"


TUNNEL_DOWN_ACT = "TUNNEL DOWN: TURN THE TUNNEL ON IN REACH"
IDENTITY_REVERTED = "IDENTITY REVERTED: RE-STAMP $NAME"
GUN_DID_NOT_ANSWER = "GUN DID NOT ANSWER CONFIG: CHECK THE HEADSET IS ON, THEN RE-PUSH"
BATTERY_UNREAD = "BATTERY UNREAD"
PHONE_BATTERY_LOW = "PHONE BATTERY LOW: CHARGE THE PHONE"
SCREEN_OFF = "SCREEN OFF OR APP IN THE BACKGROUND: BRING THE APP TO THE FRONT"
def outbox_lost_line(n: int) -> str:
    """O6: facts the phone's outbox dropped THIS match; the console's words for it are the same (`armory-nodecard-outbox-lost`)."""
    return f"{n} {'FACT' if n == 1 else 'FACTS'} LOST FROM THE PHONE OUTBOX: CHECK THIS PLAYER'S RECAP BY HAND"


def _is_count(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def not_reached_line(age: str, tunnel_down: bool) -> str:
    """F155: a node whose last path to MC was the internet tunnel. ONE sentence shape, which the console's
    `staleReachReason` (webapp/mc/src/api/derive.ts) writes the same way."""
    return f"NOT REACHED FOR {age}" + (f", {TUNNEL_DOWN_ACT}" if tunnel_down else "")


class ConflictError(ValueError):
    """A refusal about the STATE OF PLAY rather than the request: correct, just not now (A30 → HTTP 409).

    Still a ValueError, so every existing caller and route keeps working unchanged; `api.py` reads
    `.status` where it matters. `pieces.PieceError` carries the same field, for BUILD's own refusals."""
    status = 409

class NotReadyError(ConflictError):
    """A27/F127: CONTINUE from KIT while somebody has not pressed READY. Not a bad request -- a state of
    play -- so it is a 409, and it CARRIES who is missing so the UI's second tap can name them rather
    than making the operator hunt the board."""

    def __init__(self, message: str, not_ready: list[str], greens: int, roster_size: int):
        super().__init__(message)
        self.not_ready = not_ready
        self.greens = greens
        self.roster_size = roster_size

    def body(self) -> PhaseRefusalBody:
        return {"error": str(self), "not_ready": self.not_ready,
                "greens": self.greens, "roster_size": self.roster_size}


_KIT_LOCKED_HOST = ("the match is {phase}: a player's kit is locked until it ends — changing {what} now would "
                    "re-arm that gun with the disarmed head and it could not fire or take damage again this "
                    "match. RECALL or END first")
_KIT_FIELDS = ("loadout", "voice", "voice_slots", "player_num", "gun_id")


def default_config(mode: str = "tdm") -> GameConfig:
    m = next(x for x in MODES if x["mode"] == mode)
    cfg: GameConfig = {"config_id": uuid.uuid4().hex[:8], "mode": mode, "environment": "outdoor", "night": False,
                       "time_limit_s": 600, "respawn": m["respawn"].copy(),
                       "scoring": {"frag_limit": m["frag_limit"], "win_by": parse_win_by(m["win_by"], "kills")},
                       "health": _compile.default_health(),      # S45: the Standard preset (45/70/0)
                       "teams": [TEAM_DEFS[t].copy() for t in m["teams"]],
                       "loadout_policy": _policy.default_policy(mode),      # A10: ffa → no_heavies, else open
                       "presentation": _pres.profile_from_preset(m.get("preset", "standard"))}   # A11 / G3: the mode row's own preset
    # Only the modes that HAVE an objective emitter carry the key at all, so every other mode's config
    # is byte-identical to what it was before the field existed (a saved game's identity is the whole
    # config -- and a null nobody set would have re-keyed all of them).
    #
    # S42's `recoil` follows the SAME rule, learned the hard way (2026-09-17): a first pass stored
    # "recoil": True here unconditionally, which re-keyed the signature of EVERY config that predates
    # the field (an old session.json restore, most concretely) against the fresh defaults — the STOCK
    # MODE rail read every restored game as "TUNED — NOT SAVED" forever, because its config could never
    # byte-match a fresh `default_config()` again. Absence already means ON (`recoilEnabled` in
    # engine.js: `!config || config.recoil !== false`), so nothing needs storing here at all; a host
    # sets `recoil: false` explicitly through `PUT /api/config` when they want it off.
    if src := m.get("station_source"):
        cfg["station_source"] = src
    if target := m.get("hold_target_s"):
        cfg["scoring"]["hold_target_s"] = target   # Domination: first to 1000 (KOTH has no default target)
    # A18: the same rule for the mode's own parameters -- present and COMPLETE (every default) only when the
    # engine declares some (koth, lms, extraction); tdm / ffa / infection declare none and stay byte-identical.
    mp = _default_params(mode)
    if mp:
        cfg["mode_params"] = mp
    return cfg


def _check_tag(raw: str) -> str:
    """F366: the stored gamertag (trimmed, upper-cased). Longer than MAX_TAG_LEN is refused, never cut."""
    d = raw.strip().upper()
    if len(d) > MAX_TAG_LEN:
        raise ValueError(f"the gamertag is {len(d)} characters: {MAX_TAG_LEN} is the most")
    return d




NEW_PHONE_NOTICE_MS = 10 * 60 * 1000   # F659: how long the host's NEW PHONE JOINED line stays up


# Tony 2026-11-07: a Domination whistle with a phone silent this long (five missed 2 s beats) holds the result for the phones
SCORE_SILENT_MS = 10_000


class Session:
    def _m(self) -> Match:
        """Read current match fields; an absent match has fresh empty fields."""
        return self.match if self.match is not None else Match(frozen=True)

    def _note_departed_station(self, nid: str, row: RecapStationRow) -> None:
        """The registry's F184 departure row for the match in play. Its caller runs only in play, so no match is a bug."""
        if self.match is None:
            raise RuntimeError("a departed station row with no match")
        self.match.departed_stations[nid] = row

    def _make_station_registry(self) -> StationRegistry:
        return StationRegistry(
            compiler=self.compiler, net=self.net, match=self, roster=self, feed=self, changes=self,
            now_ms=lambda: self.now_ms(), powerups_enabled=lambda: self.powerups_enabled,
            pu_state=lambda nid: self.powerup_ledger.station_state(nid),
            note_departed_station=self._note_departed_station,
            station_sync_state=lambda: (self._match_end_t, self._sync_pending),
            game_no_started=lambda: self._game_no_started,
            push_pu_update=lambda nid: self.powerup_ledger.push_station_update(nid),
        )

    @property
    def stations(self) -> dict[str, dict]:
        return self.station_registry.stations

    @stations.setter
    def stations(self, value: dict[str, dict]) -> None:
        self.station_registry.stations = value

    @property
    def _station_departures(self) -> dict[str, dict]:
        return self.station_registry._station_departures

    @_station_departures.setter
    def _station_departures(self, value: dict[str, dict]) -> None:
        self.station_registry._station_departures = value

    # Keep the restore_failed, _snapshot_failures and _keep_bad_snapshot host detours for mock.patch.object tests.
    @property
    def _snapshot_failures(self) -> FailureTrack:
        return self.snapshot_codec.snapshot_failures

    @property
    def restore_failed(self) -> RestoreFailedView | None:
        return self.snapshot_codec.restore_failed

    @restore_failed.setter
    def restore_failed(self, value: RestoreFailedView | None) -> None:
        self.snapshot_codec.restore_failed = value

    def __init__(self, compiler: CompilerPort, net, armory, store=None, now_ms: Callable[[], int] | None = None,
                 lan: dict | None = None, voice_rng: random.Random | None = None,
                 mono_ms: Callable[[], int] | None = None):
        self.compiler, self.net, self.armory, self.store = compiler, net, armory, store
        # A15.1: every push rolls the un-picked $PSET voice fields (death scream, short pain, respawn cry) so two
        # players with the same character do not die with the same scream; inject a seeded Random in tests.
        self._voice_rng = voice_rng or random.Random()
        self._preview_rng = random.Random()   # the KIT voice-pick preview's draw, apart from the seeded roll above
        self._preview_turn: dict[str, int] = {}   # F711: player_id -> presses so far, so each press plays another kind of line
        self.now_ms = now_ms or (lambda: int(time.time() * 1000))
        self.session_id = uuid.uuid4().hex[:8]
        self.phase: Phase = "muster"
        self.match: Match | None = None
        # 2026-09-16 (auto next match): the match the operator ROLLED past, frozen (`Match.retire`). A phone that
        # flushes late still owes that match its facts, and they must reach its recap and archive row, never the new
        # match. It keeps its muted scorer, the station rows frozen at `_finish` (F206: `_recap_stations()` reads the
        # NEXT match's stations by then), a copy of its evicted set (F482: the next start clears the match's own
        # record) and its whistle bindings. Replaced by the next roll, dropped by a FRESH SESSION.
        self.retired: Match | None = None
        # No match yet (before the first START, after a fresh session): the compatibility reads return a new
        # empty container each time. No path writes a match field with no Match (each writer runs after a
        # schedule or under an in-play, RECAP or scorer guard; `_bind`'s unbound discard is a no-op there).
        self.players: dict[str, Player] = {}
        # STANDBY (2026-09-12): players pulled out of the roster but not forgotten -- the record (callsign, team,
        # gun, loadout, voice) parks here so PLAY puts them straight back. Outside `players` on purpose: every
        # roster loop (readiness, kit counts, compile, push, scoring) then ignores them without a filter each.
        self.standby: dict[str, Player] = {}
        self.teams: list[Team] = []
        self.config: GameConfig = default_config("tdm")
        self.teams = list(self.config["teams"])
        self.config_errors: list[str] = []
        self.config_warnings: list[str] = []
        self.nodes: dict[str, dict] = {}          # node_id -> NodeView
        self.node_player: dict[str, str] = {}     # node_id -> player_id
        # A13.5 / F104 (2026-09-11): the utility phones (stations). node_id -> {assigned, report, armed, ...};
        # `stations_view()` is the ITEMS panel's data. A utility node is never bound to a player and is
        # never pruned while it holds an assignment (the operator set it up; a 10-minute silence is a phone
        # propped on a hill, not a phantom).
        self.station_registry = self._make_station_registry()
        # A56 (S58, F372): on by default. With `--no-powerups`, MC refuses an item preset, compiles no spare
        # slot, sends no `item` and runs no spawn schedule; a stored item (a restored snapshot) is inert.
        # `__main__` sets it from the CLI; a bare `Session()` (tests, callers with no CLI) still starts on.
        self.powerups_enabled = True
        # A56: one typed spawn ledger per match. A restored schedule waits for the same match's first tick.
        # Late-bound on purpose: tests and callers replace `now_ms`, `net.push` and `players` on a live Session, and
        # the ledger must follow them as the old forwarders did.
        self.powerup_ledger = PowerupLedger(
            self.station_registry, lambda nid, kind, body: self.net.push(nid, kind, body), lambda: self.players,
            lambda: self.now_ms(), self, self, lambda: self._changed())
        # The per-match `game` byte a station is armed with (utility.md §5b.3 / roadmap C1). It changes on
        # the first config push AFTER a match has started, so a station in range at the next muster learns
        # that a new match exists -- `applyStationConfig` resets the point when the number changes, and
        # that reset is the ONLY between-match reset a station gets (F104 consequence c).
        self.game_no = 1
        self._game_no_started = False

        self.synced_at_lobby: dict[str, bool] = {}
        # F474: MC reads wall minus monotonic to see its OWN clock step. With an injected wall clock and no monotonic
        # one, the two are the same callable, so a test that jumps `now_ms` sees no false step.
        self.mono_ms: Callable[[], int] = mono_ms or (self.now_ms if now_ms is not None
                                                      else (lambda: int(time.monotonic() * 1000)))
        self.clock_watch = ClockWatch(self.now_ms)    # F474: phones whose wall clock stepped after their sync
        self.scan_rows: list[ScanRow] = []
        self.field_wifi_path: Path | None = None   # A93: None = the real home's field_wifi.json; demo/ephemeral builds set a scratch path
        self.lan: LanView = cast(LanView, lan or {"mode": "unknown", "ip": "0.0.0.0", "port": 0, "ws_url": "", "qr": ""})
        # A28.2: 8 url-safe chars, random per session, PERSISTED with the snapshot so an MC restart does
        # not invalidate every QR already printed and taped to a wall. It is readable by anyone on the
        # LAN via GET /api/state, deliberately (§5b: the LAN is already the trust boundary) — its one
        # job is keeping internet strangers off the node socket once the tunnel is up.
        self.join_secret = secrets.token_urlsafe(6)
        self.lan.setdefault("public", PUBLIC_OFF.copy())
        # T3-A: the boot-time address warning, kept so `_refresh_lan_warning` can put it back if the public
        # path it is suppressed by goes away again.
        self._lan_warning: str | None = self.lan.get("warning")
        # O7/O8: failures that repeat and used to be log-only. Each is counted, logged once per minute, and
        # shown on the console (`snapshot()`: `not_saving`, `ticker_failing`) until the next success.
        self._store_failures = FailureTrack("store.log", self.now_ms)       # a fact or log row that did not reach the store
        self._archive_failures: dict[str, FailureTrack] = {}       # per match_id: `match_started` / `match_ended` rows (the game result)
        self._tick_failures = FailureTrack("match tick", self.now_ms)       # armed->live and the timed end stop while this fails
        self._join_error: str | None = None                                 # O8: join_info() raised; the QR has no URL
        self.tunnel = None                        # A28.1: attached by __main__ (`attach_tunnel`)
        # F595: MC may start the backhaul itself (kit push, a phone on cellular). OFF unless `__main__`
        # says this is a real run that allows it, so no test or demo can reach a real cloudflared.
        self.tunnel_auto = False
        self._tunnel_operator_off = False         # F595: the operator switched it off; no trigger restarts it
        self._tunnel_auto_fired: set[str] = set() # F595: each trigger gets one try per match (new_session clears it)
        self._tunnel_auto: TunnelAuto | None = None
        self._tunnel_seq = 0                      # F595: bumps on every switch press, so a later ON wins an OFF in flight
        self._tunnel_stopping = 0                 # F595: OFFs still awaiting the child's exit
        # F142 (field 2026-09-12): is THIS process a demo? Set by `__main__` when `--demo` seeds the
        # roster, persisted with the snapshot, and compared on restore — a demo roster must never wake
        # up inside a real match day, and a real roster must never be handed to a demo run.
        self.demo_session = False
        # F142: what the operator was never shown. Two demo players (ALPHA on GUN-A, BRAVO on GUN-B)
        # were restored into a real session; the only hint was ONE banner line in a terminal nobody was
        # looking at, and the Lobby then listed four players with two ghosts. `{at, players}` rides on
        # the state so the board can say "restored from <date>" beside a FRESH SESSION control.
        self.restored_from: RestoredFromView | None = None
        self.snapshot_codec = SnapshotCodec(self, default_config,
                                            frozenset(m["mode"] for m in MODES if m["mvp"]),
                                            _migrate_green_team_rows, _migrate_green_player_row)
        self.trying: dict[str, str] = {}          # player_id -> weapon_id
        self.browsing: dict[str, int] = {}        # A10: player_id -> t_ms the HUD opened its loadout browser
        self._new_phone: tuple[int, str] | None = None   # F659: (wall ms, the host's line) of the latest first-LAN-hello phone
        self._policy_notice: str | None = None    # A10: "N LOADOUTS RESET BY …" — shown in config_warnings until the next config PUT
        # F411 (GAMES = PLAY picks, BUILD creates): `game_pick` always exists once `__init__` has run —
        # `pieces` is None until `__main__`/`api.py` attaches a real store, so the fresh pick uses the
        # bare `BUILTIN_IDS` (`gamepick.default_pick`), never a store read.
        self.game_pick: GamePick = _gamepick.default_pick(default_config)
        self.last_match: LastMatch | None = None   # absent until a match has been STARTed (persists across a restart)
        self.pieces: PieceStore | None = None       # attached by __main__/create_app (memory store when absent)
        self.favourites: FavouriteStore | None = None   # F411 §6: same attach pattern as `pieces`
        self.scratch_dir: str | None = None   # OP10: a --demo/--ephemeral MC's throwaway folder (__main__._scratch)
        # A17: `lobby_pushed` is ALSO the real guard on `_pinned_hit_plan` below. It is set True in exactly
        # one place (`push_config`, which clears the pin as its first statement), and every path that can
        # compile (`_resend`, `_bind`, hydrate) is gated on it (or, in a match resumed after a restart, on
        # `Match.resumed_push`, whose pin `resume_match` restores from the same match: F703) -- so a pin can never survive into a new
        # match even though `new_session`/`_finish`/`control` reset this flag without touching it. That
        # invariant is load-bearing and invisible from `_hit_plan` alone; do not gate a compile path on
        # anything else without re-checking it.
        self.lobby_pushed = False
        # LOAD (2026-09-13). The GAME has been announced to the phones -- mode, teams, health, night,
        # respawn, venue, the rules -- with NO frames, NO head and NO gun write. Deliberately a
        # SEPARATE fact from `lobby_pushed`: Tony, "weapons have to go with the arm". The first cut of
        # LOAD called the real config push, which compiles a weapon head per player -- and before
        # anyone has kitted that head carries policy DEFAULTS, so it wrote default loadouts to every
        # gun and re-pushed on every kit pick. `lobby_pushed` must stay FALSE through a LOAD, because
        # every guarantee hanging off it (the one-team refusal, config proofs, the stale-ack
        # gate, `kit_open`) belongs to the push that actually writes guns.
        self.game_loaded = False
        self.game_cfg: str | None = None          # the config_id the last announcement carried
        # player_id -> the ANNOUNCED `config_id` (`game_cfg`) a SOCKET accepted. Delivery, not receipt,
        # and written in ONE place (`_send_assign`) so every route that ships the same body counts.
        self.game_sent: dict[str, str] = {}
        # A LOAD can race the phone's websocket becoming writable.  Keep the retry cadence bounded;
        # a live heartbeat is the proof that the socket is available, so one later assign can cure
        # that transient without making the operator press LOAD again.
        self._game_retry_t: dict[str, int] = {}
        self._pinned_hit_plan = None      # A17: one hit-audio plan per MATCH -- see `_hit_plan`
        # Raised while a `set_config` edit is on its way to `_repush_lobby_config()`, so `_resend`'s
        # config leg stands down and ONE edit costs exactly ONE compile + push per gun.
        self._repush_pending = False
        self.acks: dict[str, dict] = {}
        self.bundles: dict[str, FrameBundle] = {}
        # 2026-09-16: player_id -> when MC last sent this player's head (a push or a hello hydrate). The
        # PRE-ARM CHECK uses it to tell a gun that is still answering from one that never will.
        self._head_sent_t: dict[str, int] = {}
        # A36: player_id -> the worded board line for a gun whose REPORTED pool disagreed with the
        # `$PSET` MC pushed it. Judged once per life in `_check_pool` (a settled frame, no hits yet)
        # and held until the next push re-arms that gun, so the operator still sees it after the
        # player has since been shot.
        self._pool_faults: dict[str, str] = {}
        # R2-4/R2-6 (polish loop iteration 2): the same judgement when the pool only SUGGESTS a stale
        # head rather than proving one -- a pool BELOW the compiled one on a clean first life (the
        # smaller stale head EXCEEDS-only is blind to), and armour ABOVE it (which `_SIR_GRANT` fn
        # 9-22 and the baked body_armor perk can both produce legitimately). Rendered as an AMBER on
        # the readiness row: it never gates a push, a CONTINUE or a whistle.
        self._pool_ambers: dict[str, str] = {}
        # A19: held-role pushes waiting for the node's own start / respawn flash to settle (`_queue_role`).
        self._role_due: list[tuple[int, str, str, bool, int | None]] = []
        self.start_seq = 0
        # F124: a frag cap reached while a BATCH is being scored waits for the batch (`ingest_batch`), so
        # the recap is snapshotted from every fact in it and not from the half the cap interrupted.
        self._batch_depth = 0
        self._pending_limit_t: int | None = None
        self._score_pushed: dict[str, dict] = {}   # A7: last ScoreRow pushed per player
        self._result_pushed: dict[tuple[str, str], dict] = {}  # A24: last `result` body per player and node (minus `t`)
        self._resuming_recap = False
        # A34 (field 2026-09-12): the matches this MC has RETIRED, newest last -- match_id -> {recap, players,
        # ended_ms}. A phone that was off the network at the whistle comes back still LIVE in one of these
        # (its status says so), and MC, already on the next KIT, used to have nothing left to tell it with:
        # the match head, the scorer and `last_recap` were all gone. This ledger is what `_reconcile_stale_live`
        # answers from. `recap` is None for a match that was recalled / panicked / aborted (nothing to show).
        self._ended: dict[str, dict] = {}
        self._stale_told: dict[tuple[str, str | None], int] = {}   # (node_id, match_id) -> last time MC told it to end
        # Bench 2026-09-17 (MC restarted mid-match): the running match this process read back from
        # `session.json`, waiting for the store to attach (`resume_match`). None once handled.
        self._resume_pending: dict | None = None
        # Every match_id THIS process scheduled, resumed or adopted. A heartbeat naming one of these is never
        # "a match this MC did not start", even in the second between a reschedule and the new `start`.
        self._scheduled_ids: set[str] = set()
        # node_id -> {match_id, arm_state, t_minus_ms, t}: a BOUND phone reporting armed/live in a match
        # this MC did not start and never retired. Shown to the operator (`orphan_match`); nothing acts on
        # it until the operator presses RESUME MATCH or END THEIR MATCH.
        self._orphans: dict[str, dict] = {}
        # A47 operator outcome: player_id -> {match_id, cmd, state, why, sent_t, result_t}, the LAST operator
        # action sent to that player and the phone's answer (`operator_result`). Read by the LIVE row only.
        self._operator: dict[str, dict] = {}
        # (player_id, cmd) -> ms of the last accepted send: the double-tap guard (`OPERATOR_REPEAT_MS`).
        self._operator_sent_t: dict[tuple[str, str], int] = {}
        # (node_id, seq) of every `operator_result` already written to the feed: a replayed outbox is not news.
        self._operator_seen: set[tuple[str, object]] = set()
        # node_id -> (arm_state, match_id): the last claim each phone's heartbeat made (`phones_ended`).
        self._hb_claim: dict[str, tuple[object, object, int]] = {}
        # A42 (field 2026-09-12, twice): who has CONFIRMED the end of the match just ended.
        # node_id -> {match_id, player_id, since, tries, next_t, confirmed, confirmed_t, exhausted, last_ok}
        self._end_delivery: dict[str, EndDeliveryRecord] = {}
        self._end_delivery_told: str | None = None   # the match_id we have already said went unconfirmed
        # A24/M2: WHAT ended the last match -- "frag_limit" | "host" | "time" | None. Only a frag cap has
        # an end time that a LATER fact can move (an earlier cap kill flushed minutes late); a whistle and
        # a clock are moments the field already lived through and are never re-derived.
        self.end_reason: str | None = None
        self._log_bytes: dict[str, int] = {}       # per-node pulled-log byte budget (per MATCH; reset in `_schedule`)
        # A25: node_ids with an AUTOMATIC `pull_log` ask still outstanding. A node that reconnects and
        # then offers its log fires `reconnect` and `offer` in the same breath, and asking twice makes
        # the phone upload the same log twice. Cleared by a fresh `hello` (the socket we asked is gone)
        # and by the first `log_data` chunk (the node is answering). The manual button is never deduped:
        # "manual" means the button is the only asker, not that the button stops working.
        self._log_asked: set[str] = set()
        # B7: node_ids with a log STREAM actually in flight (any `log_data` chunk received, not yet the
        # `last` one). Distinct from `_log_asked` above (which a manual ask deliberately never joins, and
        # which itself clears on the FIRST chunk so a `reconnect`+`offer` double-fire on the same hello
        # cannot re-ask a node that has already started answering). Without this, a `log_offer` the node
        # re-sends midway through an upload -- manual or automatic -- reads as a NEW offer: MC's `offer`
        # ask goes out again, the node queues it, the current upload finishes, the queued pull sends one
        # fresh line then offers again, and the pair free-runs until the per-node byte budget cuts it
        # (observed 44x, field session 2026-09-12). This set gates ONLY the log_offer handler's own
        # re-ask, never `pull_log` itself, so a manual re-press still always goes out.
        self._log_inflight: set[str] = set()
        # F121 polish review #2: node_id -> the `app_ver` string last told to the operator feed by
        # `_alert_app_withheld`. A single hello reaches `_bind` TWICE (net.py answers `_hydrate` first,
        # then fires the same hello through `_on_node`), so without this the operator would see the
        # WITHHELD line twice per hello, and again on every later heartbeat-driven `_bind` while the
        # phone stays on the same build. Cleared on `evict_node` so a genuine re-bind can say it again.
        self._app_blocked_alerted: dict[str, tuple[str, ...]] = {}
        self._identity_told = False                 # F552: `note_new_identity` already told this process's operator
        self._identity_notice = False               # F697: the console's standing NEW IDENTITY notice, until a match arms
        # S16 review 2026-09-19: node_id -> the weapon ids last told to the feed by `_alert_plan_withheld`,
        # deduped for the same reason as the line above. Cleared beside it.
        self._plan_blocked_alerted: dict[str, tuple[str, ...]] = {}
        # A24/M2: the roster AS PLAYED. `_replay` must not build its Scorer from the LIVE roster --
        # the operator can re-team a player during recap, and a late flush would then replay the
        # finished match on the new teams. Frozen at `_schedule` and again at the whistle.
        # node_id -> player_id for EVERY node that spoke for a player in the match in play, connected or not.
        # `node_player` holds only the nodes bound to THIS process, so a snapshot built from it alone lost the
        # binding of a phone that had not said hello since the last restart (or that was hot-swapped out), and
        # the next resume replayed that phone's stored facts for nobody (chaos testing 2026-09-24).
        # nodes the operator evicted this match and that have not rebound by their gun: never rebound by the map, and a
        # fact one sends while evicted is logged marked (`_log`), so it scores for nobody live or replayed (0.4.19 review)
        # nodes this match deliberately unbound (an evict, in play or in RECAP; a utility hello): the node-map fallback in
        # `_hydrate` never rebinds one; only a bind by its gun does (F487 review)
        # F206: the station rows frozen at `_finish` for the match that just ended (see `_scorer_recap`).
        # F401: that match's end time, kept alongside the frozen rows so LOAD can still say whether a
        # station has synced long after the operator has rolled forward (`StationRegistry.station_sync_warnings`).
        self._match_end_t: int | None = None
        # F401: the station nodes of that match not heard since its whistle; a heartbeat removes its node and
        # re-validates ONCE, so LOAD's warning clears without re-running `_validate` on every heartbeat.
        # Persisted (`_persist`), so an MC restart between matches, the usual routine, keeps the warning.
        self._sync_pending: dict[str, str] = {}      # node_id -> the station's label, e.g. "STICK 1"
        # F184: a station may become a HUD before the whistle. It leaves ITEMS/allow-lists immediately,
        # but its last self-authoritative report still belongs on this match's recap.
        # A58: the operator's UNLOCK STATIONS, or an END-shaped stop (abort-start). Every `station_config`
        # carries `lock_s: 0` while it is set; the next LOAD push or START clears it.
        self.station_registry.reset_for_load()
        # A25 background log sync. `options` is the session option table (`PUT /api/options`);
        # `_log_match` is the match_id of the LAST match that ended, and `_log_done` the match whose log
        # each node has finished delivering -- the pair is the whole "did this node's log ever arrive?"
        # test that the `reconnect` ask is built on. Neither is cleared by NEW MATCH: a phone that was
        # out of coverage at the whistle still owes us that match's log ten minutes later.
        self.options: SessionOptions = cast(SessionOptions, dict(OPTION_DEFAULTS))
        self._log_match: str | None = None
        self._log_done: dict[str, str | None] = {}
        # A29: the app version on the GitHub Release, read ONCE at startup (a sidecar that changes
        # mid-session means someone cut an APK while a game was running; re-reading it per snapshot
        # would put a file read on the 4 Hz broadcast path).
        self.release_version: str | None = release_app_version()
        self.last_recap: RecapView | None = None
        self.feed: list[dict] = []
        self._listeners: list[Callable[[], None]] = []
        self._feed_listeners: list[Callable[[dict], None]] = []
        self._feed_edit_listeners: list[Callable[[dict], None]] = []
        self._feed_seq = 0     # F454: the last feed row id; restored from the max id of a restored feed
        self._attach_net()
        self._render_join()
        self._gun_index()

    # ---------- the match in play ----------
    # ARMED and LIVE are the two phases with a match ON THE FIELD: a gun holds this match's head, a
    # phone counts to T-0 or scores, and MC may rewrite neither. Every guard that refuses a kit edit,
    # a head push, a station change or a phase move asks that one question, so it asks it here.
    # RECAP is deliberately NOT in play: the whistle has gone and the head is spent, so the recap
    # routes (`_live_view`, `recap()`, `snapshot()`) keep their own wider tests.

    def in_play(self) -> bool:
        """Is a match ARMED or LIVE right now?"""
        return self.phase in ("armed", "live")

    def current_match_id(self) -> str | None:
        """The match_id of the match in play, else None. None outside ARMED/LIVE even while the head
        still names a match: a caller asking "is this the current match?" asks about the field, not
        about the last match MC scheduled."""
        return (self._m().head or {}).get("match_id") if self.in_play() else None

    def is_adopted(self) -> bool:
        """Is the match in play one MC ADOPTED (`adopt_orphan`, or a resume of one) rather than started?

        MC holds no config for an adopted match, so its `frag_limit`, its `time_limit_s` and its `seq`
        are the operator's CURRENT DRAFT, not the numbers the phones play to. What each caller does
        about that differs and stays at the caller; only the question is shared."""
        return bool((self._m().head or {}).get("adopted"))

    def _set_phase(self, new: Phase) -> Phase:
        """The one place Session moves its phase. It sets the field and nothing else (no persist, no notify, no
        log): each caller keeps its own side effects in order, and the console mock's phase copies stay exact (L10)."""
        self.phase = new
        if new in ("armed", "live"):
            self._identity_notice = False   # F697: the phones joined a match, so the NEW IDENTITY notice has done its job
        return self.phase

    def _promote_phase(self, go: int, now: int) -> Phase:
        """Set the phase from the countdown -- ARMED before `go`, LIVE at or after it -- and return it.

        One rule for the three places that cross T-0: `tick()` at the countdown's end, and both
        pick-up paths (`resume_match`, `adopt_orphan`), which land either side of it depending on
        when MC came back."""
        return self._set_phase("armed" if now < go else "live")

    # ---------- plumbing ----------
    def on_change(self, cb): self._listeners.append(cb)
    def on_feed(self, cb): self._feed_listeners.append(cb)
    def on_feed_edit(self, cb): self._feed_edit_listeners.append(cb)
    def _notify_listeners(self) -> None:
        """Tell the console a snapshot field changed, WITHOUT going through `_persist` (it may be the failing part)."""
        for cb in self._listeners:
            cb()

    def tick_failed(self, exc: BaseException) -> None:
        """O8: `tick()` raised. The first failure logs its traceback; a repeat is counted and logged once a minute."""
        if self._tick_failures.fail(exc, "armed->live and the timed end are not running"):
            self._notify_listeners()

    def tick_ok(self) -> None:
        if self._tick_failures.ok():
            self._notify_listeners()

    def _changed(self):
        self._sync_kit_open()          # A10: phase/push flips re-assign the phones (setting-up ⇄ kit editor)
        if self.phase == "recap" and self.match is not None and self.match.scorer is not None:
            self._recap_sync(self.match.scorer.winner(), self.match.frozen_stations or [])
        self._flush_result_release()
        for cb in self._listeners:
            cb()
        self._persist()

    # An MC restart must not dump the roster: 3x on 2026-08-26 a restart mid-setup left connected
    # phones on "WAITING FOR KIT-OUT" with every gun ghosted NOT SEEN. Snapshot the human work
    # (players/teams/config) — never live link state (node_id, phase, acks).
    _persist_path: Path | None = None   # set by __main__; None = persistence off (tests)
    _persist_last = 0.0
    _persist_dirty = False

    def persist_now(self):
        """Throttle-bypassing flush — atexit and phase transitions call this so the FINAL
        write of a burst is never lost to the 2s debounce (polish-loop 2026-08-26)."""
        if self._persist_path and self._persist_dirty:
            self._persist_last = 0.0
            self._persist()

    _RESTORE_ATTRS = SnapshotCodec._RESTORE_ATTRS

    def _persist(self):
        self.snapshot_codec._persist()

    def _keep_bad_snapshot(self) -> Path | None:
        return self.snapshot_codec._keep_bad_snapshot()

    def restore_snapshot(self) -> int:
        restored = self.snapshot_codec.restore_snapshot()
        # T2 (found by the chaos restart guard, 2026-10-10): `config_errors`/`config_warnings` are worked out by
        # `_validate()` and never saved, so a restarted MC showed none until the next config edit. A snapshot this
        # check cannot read must not stop MC starting: the next config edit validates again.
        try:
            self._validate()
        except Exception:
            import logging
            logging.getLogger("brx.mc").exception("could not validate the restored config")
        return restored

    def _log(self, node_id, kind, body, t_recv, seq=None, parked=False, batch=False):
        if not self.store:
            return
        try:
            mid = body.get("match_id") if isinstance(body, dict) else None
            if isinstance(body, dict) and kind != "status":
                # MC's own keys on the STORED body (the live body is the caller's); a phone cannot set either
                # (0.4.19 review). `_mc_holder`: the player the node was bound to when the fact arrived, the binding the
                # live scorer checked it against, so a replay binds it the same way (a handover, a utility hello).
                body = {k: v for k, v in body.items() if not k.startswith("_mc_")}
                body[self._HOLDER_MARK] = self._holder_at_arrival(node_id, body)
                if batch:
                    body[self._BATCH_MARK] = True
                if node_id in self._m().evicted:
                    body[self._EVICTED_MARK] = True
            if kind in self._FACT_KINDS and isinstance(body, dict) and isinstance(body.get("t"), int):
                # F474: the clock verdict is stored WITH the fact, so a replay reads what the live scorer decided.
                # Re-deriving it later from windows that have since moved (an MC clock step) can disagree.
                self._note_mc_clock()
                verdict = self.clock_watch.verdict(node_id, body["t"], t_recv, seq)
                if verdict == "ambiguous":
                    logging.getLogger("brx.mc").info(
                        "node %s: a %s made across its clock step is ambiguous (queued before or after it); scored at arrival",
                        node_id, kind)
                body = {**body, "_stepped": verdict is not None}
            self.store.log(node_id, kind, seq, body.get("t") if isinstance(body, dict) else None, t_recv, mid, parked, body)
            if self._store_failures.ok():
                self._notify_listeners()
        except Exception as e:   # a store error must never lose a fact the node has already pruned
            # O7: counted, logged once per minute, and shown as NOT SAVING (red: a result can be lost).
            if self._store_failures.fail(e, "the fact is still scored in memory"):
                self._notify_listeners()

    def _loss_match_id(self) -> str | None:
        """The match a loss count may belong to: the one in play (started, resumed or adopted), or the one in RECAP."""
        if (mid := self.current_match_id()) is not None:
            return mid
        sc = self._m().scorer
        return sc.match_id if self.phase == "recap" and sc else None

    def _node_loss(self, nv: dict, which: str) -> int:
        """`which` is "outbox" (the phone's facts) or "claims" (a Stick's CLAIM reports): what the node reports lost for the
        match / game in play now, else 0. A report for another match or game is history, never this match's loss."""
        if which == "outbox":
            r = nv.get("outbox_report")
            return r["n"] if r and r["match_id"] == self._loss_match_id() else 0
        r = nv.get("claims_report")
        return r["n"] if r and r["game"] == self._game_byte() else 0

    def _clear_claims(self) -> None:
        """O10: drop every stored Stick dropped-claim count. A report counts only if it arrives after the match start / arm
        for the CURRENT game byte; a stale one from before (the byte wraps 255 -> 1) never shows."""
        for nv in self.nodes.values():
            nv.pop("claims_report", None)

    def _archive_view(self) -> dict | None:
        """One FailureView over every match whose archive row is missing (earliest since, summed count, latest error)."""
        views = [v for t in self._archive_failures.values() if (v := t.view())]
        if not views:
            return None
        return {"since": min(v["since"] for v in views), "count": sum(v["count"] for v in views), "error": views[-1]["error"]}

    def _archive(self, method: str, *args: Any) -> None:
        """O7: the archive rows (`Store.match_started`, `Store.match_ended`) have their OWN failure kind (`not_saving.archive`,
        red), tracked PER match_id (`args[0]`): a whistle write that fails, or an END that updates 0 rows (the match has no row),
        loses that game's result. The chip stands while ANY match's row is missing and clears only when THAT match's row is
        written, never by another match's write or a `store.log` success. Never raises (play continues)."""
        if not self.store:
            return
        mid = str(args[0])
        before = self._archive_view()
        try:
            rows = getattr(self.store, method)(*args)
            if rows == 0 and method == "match_ended":
                # The row is missing (its `match_started` failed and is never retried): END is an UPDATE, so it would return 0
                # for ever. Re-create the row, then write the result again; if THAT fails, the failure stands.
                # F471: a retired match recreates from its OWN config (kept in `_ended`), never the game rolled in after it
                ended = self._ended.get(mid) or {}
                if isinstance(ended.get("config"), dict):
                    cfg_src, go = ended["config"], int(ended.get("go_live_t") or 0)
                else:
                    cfg_src = self.config
                    go = (self._m().head or {}).get("go_live_t", 0) if (self._m().head or {}).get("match_id") == mid else 0
                self.store.match_started(mid, {**cfg_src, "_recreated": True}, go)
                rows = self.store.match_ended(*args)
            if rows == 0:                      # still no row: nothing was stored
                raise LookupError(f"store.{method}: no row for match {mid!r}, so the result was not kept")
        except Exception as e:
            track = self._archive_failures.setdefault(mid, FailureTrack(f"match archive {mid}", self.now_ms))
            track.fail(e, f"store.{method}: the match archive row")
        else:
            self._archive_failures.pop(mid, None)
        if self._archive_view() != before:
            self._notify_listeners()

    def _read_guns(self) -> dict[str, dict] | None:
        """The gun index from the armory, or None when the read failed or hit a corrupt file: the caller
        keeps the index it has (a failed read is not an empty armory)."""
        try:
            rows = self.armory.list()
        except Exception:
            return None
        if not self.armory.last_read_ok:
            return None
        return {r["gun_id"]: r for r in rows}

    def _gun_index(self):
        got = self._read_guns()
        if got is not None or not hasattr(self, "guns"):
            self.guns: dict[str, dict] = got or {}

    def _attach_net(self):
        n = self.net
        n.hydrate(self._hydrate)
        n.retain(lambda nid: bool(self.stations.get(nid, {}).get("assigned")))   # F492: an assigned station keeps its record offline
        n.resolve_gun(lambda name, tail: (self._find_player_for_gun(name or None, tail or None) or {}).get("player_id"))
        n.on_node(self._on_node)
        n.on_status(self._on_status)
        n.on_clock(self._on_clock_sample)
        n.on_event(self._on_event)
        n.on_batch(self.ingest_batch)      # real NetServer routes batches here (A5.7)
        n.on_node_message(self._on_node_message)
        n.on_stale(lambda nid, age: self._touch(nid, stale=True))
        n.on_return(lambda nid: self._touch(nid, stale=False))
        n.on_disconnect(self._on_disconnect)
        self.refresh_join_info(n)

    def set_lan_ssid(self, ssid: str | None, *, moved: bool = False) -> None:
        """F698: the network MC is on, for the phones' OFF THE FIELD WI-FI line. An empty reading keeps the last name (a
        reader that failed once), unless MC's address just moved: then the old name is wrong, and the line falls back
        to comparing addresses. Tells the console only on a change."""
        new = ssid or (None if moved else self.lan.get("ssid"))
        if new != self.lan.get("ssid"):
            self.lan["ssid"] = new
            self._notify_listeners()

    def refresh_join_info(self, net=None, fallback_url: str = "") -> bool:
        """O8: the ONE place `join_info()` is read (start-up attach, and `__main__` after the bind). A failure is logged with
        the node URL the QR keeps, and exposed as `join_error` on the snapshot; a later success clears it."""
        n = net or self.net
        try:
            ji = n.join_info()
            self.set_ws_url(ji.get("url") or fallback_url)
        except Exception as e:
            import logging
            self._join_error = f"{type(e).__name__}: {e}"[:200]
            logging.getLogger("brx.mc").error("join_info failed (%s); the join QR keeps node URL %r",
                                              self._join_error, self.lan.get("ws_url", ""), exc_info=True)
            self._notify_listeners()
            return False
        if self._join_error is not None:
            self._join_error = None
            self._notify_listeners()
        return True

    # ---------- A28 backhaul: the join QR, the tunnel, derived coverage ----------
    def set_ws_url(self, url: str) -> None:
        """The bare LAN node URL (`lan.ws_url`). `lan.qr` is DERIVED from it and never set directly —
        the two used to be the same string, and A28.2 made the QR carry a query the URL must not."""
        if url:
            self.lan["ws_url"] = url
        self._render_join()

    def _public(self) -> LanPublic:
        return self.lan.get("public") or PUBLIC_OFF.copy()

    def _pub_url(self) -> str | None:
        """The public ws URL when it is usable — i.e. only while `status == "up"` (A28.2)."""
        pub = self._public()
        return pub.get("ws_url") if pub.get("status") == "up" else None

    def join_body(self) -> dict:
        """`welcome.join` / the MC→node `join` push (A28.2)."""
        return {"pub": self._pub_url(), "secret": self.join_secret}

    def _render_join(self) -> str:
        """`lan.qr` = `ws://<lan-ip>:<ws-port>/ws?s=<secret>[&pub=<url-encoded public ws_url>]`.

        Re-rendered whenever the ws URL, the secret or the public status changes, and the net is handed
        the same three values so `welcome.join` and the secret gate cannot drift from the printed QR."""
        base = self.lan.get("ws_url") or ""
        pub = self._pub_url()
        qr = base
        if base:
            qr = f"{base}{'&' if '?' in base else '?'}s={quote(self.join_secret, safe='')}"
            if pub:
                qr += f"&pub={quote(pub, safe='')}"
        self.lan["qr"] = qr
        self.lan["join_secret"] = self.join_secret
        try:
            # `armed` is a CALLABLE, not `bool(pub)`: the QR only advertises a URL we can currently
            # use, but the secret gate must stay up for as long as the child process is routing --
            # including after its stdout dies and `status` has gone to `error`.
            self.net.set_join(secret=self.join_secret, pub=pub, armed=self._gate_armed)
        except Exception:
            import logging; logging.getLogger("brx.mc").exception("net.set_join failed")
        return qr

    def _gate_armed(self) -> bool:
        """A28.2: is there a public path into the node socket right now? Read live off the Tunnel."""
        t = self.tunnel
        return bool(t is not None and t.armed)

    def _refresh_lan_warning(self) -> None:
        """T3-A's "PHONES CANNOT REACH THIS ADDRESS" is a statement about the LAN address in the QR — and a
        phone that joins over the backhaul never dials it.

        MC on WSL with a tunnel up (A28) is a WORKING setup: the QR carries the public `wss://` URL
        (`_render_join`'s `&pub=`), phones connect over it, and the console was nonetheless showing a red
        alert on every screen telling the operator to go and find a Windows LAN address they do not need —
        beside a backhaul panel saying the field was reachable. A warning that fires on a working setup is
        how an operator learns to ignore the one that fires on a broken one.

        It comes BACK if the public path does (a tunnel that errors, a stop): at that moment the LAN
        address is the only way in again, and on WSL it is the wrong one. Suppressed, never deleted."""
        self.lan["warning"] = None if self._pub_url() else self._lan_warning

    def attach_tunnel(self, tunnel) -> None:
        """A28.1: MC owns at most one tunnel; its status changes drive `lan.public`, the QR and the
        `join` broadcast."""
        self.tunnel = tunnel
        tunnel.on_change(self._tunnel_changed)
        self._tunnel_changed(tunnel.public())

    def _tunnel_changed(self, pub: LanPublic) -> None:
        was = self._pub_url()
        self.lan["public"] = pub.copy()
        self._render_join()
        self._refresh_lan_warning()      # a public path makes the LAN-address warning moot (and back again)
        now = self._pub_url()
        if now != was:
            # A28.2: every connected node adopts the new `pub` and re-dials per A28.3. Best-effort, like
            # every other MC→node push: a node that misses it gets the same body in its next welcome.
            try:
                self.net.broadcast("join", self.join_body())
            except Exception:
                import logging; logging.getLogger("brx.mc").exception("join broadcast failed")
            # F595: coverage can move here, so the frag warning (A6.1) is re-derived; never at the tunnel's expense.
            try:
                self._validate()
            except Exception:
                import logging; logging.getLogger("brx.mc").exception("revalidation after a tunnel change failed")
        self._changed()

    def _ws_port(self) -> int:
        p = self.net.port or 0
        if p:
            return int(p)
        m = re.search(r":(\d+)", (self.lan.get("ws_url") or "").split("//")[-1])
        return int(m.group(1)) if m else 0

    async def set_tunnel(self, on: bool) -> LanPublic:
        """`POST /api/tunnel` (A28.1). Returns `lan.public`; raises `TunnelError` (409) when there is
        nothing MC may start or stop. F595: the operator wins, so an OFF here holds for the session."""
        t = self.tunnel
        if t is None:
            raise TunnelError("this Mission Control was built without tunnel support")
        # The choice is recorded BEFORE any await, so an ON that lands while an OFF is still stopping
        # the child is not lost: the OFF sees the newer press and starts it again once the stop is done.
        self._tunnel_seq += 1
        seq = self._tunnel_seq
        self._tunnel_operator_off = not on
        if on:
            if t.status not in ("starting", "up"):
                self._tunnel_auto = None          # the operator started this one, not a trigger
            if not self._tunnel_stopping:
                t.start(self._ws_port())
        else:
            self._tunnel_auto = None
            self._tunnel_stopping += 1
            try:
                await t.stop()
            finally:
                self._tunnel_stopping -= 1
            if self._tunnel_seq != seq and not self._tunnel_operator_off and not self._tunnel_stopping:
                t.start(self._ws_port())          # a later ON landed during the stop: it wins
        self._changed()
        return self._tunnel_public()

    def _tunnel_public(self) -> LanPublic:
        """`lan.public` exactly as GET /api/state shows it (`public.auto` included)."""
        return cast(LanPublic, dict(self._lan_view().get("public") or PUBLIC_OFF))

    def _auto_tunnel(self, reason: Literal["kit", "cellular"]) -> None:
        """F595: start the backhaul because of `reason`, the way the console switch does. Never awaits and
        never raises: ARM and the kit flow do not wait on it, and a failure is one log line plus
        `lan.public.auto.error` (a child that dies later is `lan.public.status == "error"`, as ever)."""
        t = self.tunnel
        if (not self.tunnel_auto or t is None or self._tunnel_operator_off or not t.stoppable
                or reason in self._tunnel_auto_fired or t.status in ("starting", "up")):
            return
        self._tunnel_auto_fired.add(reason)
        auto: TunnelAuto = {"reason": reason}
        try:
            t.start(self._ws_port())
            logging.getLogger("brx.mc").info("backhaul: auto-start (%s)", reason)
        except Exception as e:
            auto["error"] = str(e)
            logging.getLogger("brx.mc").warning("backhaul: auto-start (%s) failed: %s", reason, e)
        self._tunnel_auto = auto
        self._changed()

    def _auto_tunnel_kit(self) -> None:
        """F595: any push, first or re-push, with a phone bound: every connected phone holds `join.pub` before ARM."""
        if any(pid in self.players for pid in self.node_player.values()):
            self._auto_tunnel("kit")

    def _cellular_phones(self) -> int:
        """F595: bound, fresh phones whose own status says cellular (the console's "N PHONE ON CELLULAR")."""
        n = 0
        for nid, pid in self.node_player.items():
            nv = self.nodes.get(nid) or {}
            if pid in self.players and not nv.get("stale") and nv.get("transport") == "cellular":
                n += 1
        return n

    def _lan_view(self) -> LanView:
        """`lan` for the snapshot: `public.auto` (F595) is derived here, so its count is never stale."""
        if self._tunnel_auto is None:
            return self.lan
        lan = cast(LanView, dict(self.lan))
        pub = cast(LanPublic, dict(self._public()))
        pub["auto"] = {**self._tunnel_auto, "cellular": self._cellular_phones()}
        err = self._tunnel_auto.get("error")
        if err and not pub.get("error") and pub.get("status") not in ("starting", "up"):
            pub["error"] = err                    # the backhaul row already renders `error`
        lan["public"] = pub
        return lan

    @staticmethod
    def _independent_path(nv: dict) -> bool:
        """F309: can this phone reach MC WITHOUT the field Wi-Fi? Connected (not stale) and riding cellular by
        its own report (`transport`, the one fact only the phone has), with the tunnel as its path: it came
        through it (`reach`, MC's own stamp from the socket), or (A28.3 LAN-first, F595) it is on a live LAN
        socket and its last status said it holds `pub` (`has_pub`), so a phone that missed the join push says
        so and an older app makes no claim. F256: `reach` alone named only the URL, so two phones on one Wi-Fi
        behind one tunnel read as covered and were one point of failure."""
        return (not nv.get("stale") and nv.get("transport") == "cellular"
                and (nv.get("reach") == "backhaul" or (nv.get("reach") == "lan" and nv.get("has_pub") is True)))

    def coverage(self) -> Coverage:
        """A28.4: coverage is DERIVED, not asserted. `on_backhaul` counts the bound player nodes that are
        connected (not stale) with `reach == "backhaul"`; `on_cellular` counts those with an
        independent path (`_independent_path`). `level` is `"full"` iff every bound node has one.

        A node that drops off the tunnel, goes stale, or reports Wi-Fi falls out of `on_cellular` at
        once, so coverage falls back to `"zones"` within `STALE_AFTER_MS` or one heartbeat."""
        bound = on = cell = 0
        for nid, pid in self.node_player.items():
            if pid not in self.players:
                continue
            bound += 1
            nv = self.nodes.get(nid) or {}
            if nv.get("reach") == "backhaul" and not nv.get("stale"):
                on += 1
            if self._independent_path(nv):
                cell += 1
        return {"level": "full" if bound and cell == bound else "zones",
                "on_backhaul": on, "on_cellular": cell, "bound": bound}

    # ---------- A10 loadout policy / catalog ----------
    def _catalog_rows(self) -> tuple[list[Weapon], list[PerkView]]:
        """(visible weapons, visible perks) — the rows the policy engine filters by tag."""
        return self.compiler.weapon_catalog(), self.compiler.perk_catalog()

    def policy(self) -> LoadoutPolicy:
        """The loadout ruleset in force. **PURE** — it returns a view and never writes.

        It used to store what it derived, which meant a plain `GET /api/state` mutated the session's
        config (with no `config_id` bump, so nothing downstream could tell it had moved). Every route
        that WRITES a policy already normalises — `_merge_config` runs `_policy.merge`, `set_config`
        heals whatever it ends up holding, `restore_snapshot` calls `normalize`, `default_config` uses
        `default_policy` — so the repair belongs there and this is only the fallback view for a config
        that reached `self.config` past all of them (a fixture, a direct write). Round-2 review
        2026-09-12."""
        # F653: a weapon hidden since this policy was saved drops out (or remaps by type) in the view only.
        return _pieces.drop_retired_policy(_policy.effective(self.config.get("loadout_policy"), self.config["mode"]))

    def _health_preset(self, health: object = None) -> str:
        """The health preset these numbers ARE (`compile.resolve_health_preset`), never the stored `preset` string:
        a config with 45/0/105 and no preset key is Shields, and edited numbers are custom. The console's
        `healthPresetOf` derives it the same way (brx3 review). `health` defaults to the game's own."""
        return _compile.derived_health_preset(health if isinstance(health, dict) else self.config.get("health"))

    def loadout_pool(self) -> LoadoutPool:
        weapons, perks = self._catalog_rows()
        return _policy.pool(self.policy(), weapons, perks, self._health_preset())

    def _primary_pool_refusal(self) -> str | None:
        """F146: why is there no legal primary weapon? `None` when there is one. See `_pool_refusal`."""
        return self._pool_refusal("primary")

    def _pool_refusal(self, slot: str) -> str | None:
        """F146 / F594: why is there no legal weapon in `slot` ("primary" or "secondary")? `None` when there is one,
        or when the slot is empty by choice (`off`) or by our build's limit (`unplayable`).

        An empty pool blocks the push either way, but the operator has to be sent to the control that is actually
        wrong. A single "clear a class or id exclusion" line sent them to the class chips no matter what emptied the
        pool, including a `fixed_id` naming a weapon this game's catalog does not contain, where there are no
        exclusions to clear at all (round-2 review 2026-09-12). The primary's `kinds` case never reaches here: `policy()`
        heals it. F594 (brx1 2026-10-24): the secondary is refused the same way. The console already greys CONTINUE for it
        (`gameSummary.ts emptyRequiredSlots`); any other push path went through and `policy.apply` dropped the
        secondary silently.
        """
        lp = self.loadout_pool()
        key = "primary" if slot == "primary" else "secondary_weapons"
        if lp[key]:
            return None
        rule = self.policy()[slot]
        name = slot.upper()
        # One classifier, two vocabularies: `policy.pool()` hands out a CODE (its own copy is the HUD's,
        # shown verbatim to a player) and the console writes the operator's line for it.
        code = (lp.get("reasons") or {}).get(key, "filtered")
        # Round-3 MERGE-4 (2026-09-13): `unplayable` is NOT a refusal. Every other code here is a rule
        # the operator wrote and can rewrite; this one says the weapon they asked for cannot be shipped
        # by THIS build (`policy.UNPLAYABLE_IDS`). `policy.apply()` has already re-fitted every loadout
        # to a legal primary, so the push is safe -- blocking it would strand the operator behind a
        # limitation of ours with nothing on screen to change. `_unplayable_primary_notice()` is what
        # they see instead. `off` is the operator's own choice of no secondary.
        # The only unplayable id, energy_launcher, is hidden in the live catalogue, so a fixed secondary gets fixed_missing.
        if code in ("unplayable", "off"):
            return None
        if code == "fixed_missing":
            return (f"{name} FIXED TO {rule.get('fixed_id')!r}, WHICH IS NOT A WEAPON IN THIS GAME: "
                    f"PICK THE FIXED {name} AGAIN IN THE {name} SLOT, OR SET THE SLOT BACK TO A PLAYER PICK")
        if code == "only_ids_missing":
            return (f"{name} LIMITED TO WEAPONS THIS GAME DOES NOT HAVE "
                    f"({', '.join(sorted(rule.get('only_ids') or []))}): CLEAR THE {name} SLOT'S "
                    "ALLOW LIST, OR NAME WEAPONS THAT ARE IN THE CATALOGUE")
        weapons, perks = self._catalog_rows()
        def wname(wid: object) -> str:
            return str(next((w.get("name") for w in weapons if w.get("weapon_id") == wid), wid)).upper()
        if code == "perk_blocked":
            # F585: the fixed perk cannot ride with any weapon the slot allows (the F551 prune); no exclusion exists
            perk_id = self.policy()["perk"].get("fixed_id")
            perk = next((p.get("name") for p in perks if p.get("perk_id") == perk_id), perk_id)
            allowed = _policy.pool({**self.policy(), "perk": {**self.policy()["perk"], "choice": "player", "fixed_id": None}},
                                   weapons, perks)[key]
            return (f"THE FIXED PERK {str(perk).upper()} CANNOT RIDE WITH ANY {name} THIS GAME ALLOWS "
                    f"({', '.join(wname(w) for w in allowed)}): "
                    f"PICK ANOTHER FIXED PERK, LET PLAYERS PICK THE PERK, OR ALLOW ANOTHER {name}")
        if rule.get("choice") == "fixed":
            # F594: a fixed id that IS in the game but cannot go in this slot (a support weapon as primary, a
            # pickup-only weapon) reads `filtered`; the slot has no class or id exclusion to clear
            return (f"{name} FIXED TO {wname(rule.get('fixed_id'))}, WHICH CANNOT GO IN THE {name} SLOT: "
                    f"PICK ANOTHER FIXED {name}, OR SET THE SLOT BACK TO A PLAYER PICK")
        return (f"{name} FILTER EXCLUDES EVERY WEAPON (NO LEGAL {name} IS LEFT): CLEAR A CLASS OR ID "
                f"EXCLUSION IN THE {name} SLOT, OR PICK A PRESET")

    def _unplayable_primary_notice(self) -> str | None:
        """MERGE-4's other half: the WARNING that replaces the refusal above, naming the weapon.

        Silent self-correction is the failure this whole pass is about — every loadout quietly became
        an assault rifle and the operator's fixed pick was nowhere on screen."""
        rule = self.policy()["primary"]
        wid = _policy.unplayable_pick(rule)
        if not wid or self.loadout_pool()["primary"]:
            return None
        return (f"{wid.upper().replace('_', ' ')} CANNOT BE PLAYED (ITS HIT ROW DEALS NO DAMAGE IN THIS BUILD, "
                "SO THE PRIMARY SLOT FELL BACK TO A WEAPON THAT CAN): PICK A DIFFERENT PRIMARY IN THE GAME'S RULES")

    def health_pool(self, p: Player | None = None) -> int:
        """hp + armour a full-health player carries — what hits-to-kill is quoted against.

        Per-player `loadout.overrides` win over the game's `health`, exactly as `_gset` and
        `Compiler.validate()` read them, so the phone's stat block is the truth for THAT player.
        Field 2026-08-30 shipped a hardcoded 115 in `views.py`, so KIT and ARSENAL both claimed the
        AR takes 13 hits however the host had set health (docs/weapon-design.md §2.5).

        ⚠ This must mirror `Compiler._to_gc()`'s armour arithmetic EXACTLY — including the
        `body_armor` perk's pool-percentage grant (S50) and the 255 policy ceiling — because that is
        what actually goes out on `$PSET`. Review 2026-09-01 caught it missing the perk: a player
        holding `body_armor` is armed at a bigger pool than KIT quoted. A stat block that is wrong
        for the one perk that moves the pool is worse than one that never claimed to be per-player.
        The arithmetic itself lives in `compile.armed_pool()` (shared with `_to_gc()` and
        `Compiler.validate()`); this method's own job is just resolving which hp/armor/perk win for
        THIS player. Deliberately excludes shield (S50, `compile.armed_pool()`'s own docstring): a
        base-armour-0 game routes the grant into shield instead, and this number does not move for
        it, same as `Compiler.validate()`'s pool check."""
        h = self.config.get("health") or {}
        ov = ((p or {}).get("loadout") or {}).get("overrides") or {}

        def n(key: str, default: int) -> int:
            v = ov.get(key, h.get(key, default))
            try:
                return int(v)
            except (TypeError, ValueError):
                return default

        from .compile import armed_pool, is_shields_preset   # the one shared arithmetic (see docstring)
        pid = ((p or {}).get("loadout") or {}).get("perk")
        return max(1, armed_pool(n("max_hp", 45), n("max_armor", 70), pid, is_shields_preset(self.config)))

    def _catalog_views(self, p: Player | None = None) -> dict:
        """`assign.catalog` — what the phone browses (visible weapons as WeaponView + visible perks)."""
        from .views import weapon_views                  # one view builder for HTTP and the wire
        weapons, perks = self._catalog_rows()
        # `bars` need the whole arsenal; htk/ttk need this game's health pool
        # Tony 2026-11-22: the KIT screen's VOICE picker reads the same personas the console offers (`GET /api/voices`).
        voices = [{"id": o["id"], "name": o["name"]} for o in self.compiler.voice_options() if o.get("id")]
        return {"weapons": weapon_views(weapons, self.health_pool(p)), "perks": perks, "voices": voices}

    def kit_open(self) -> bool:
        """A10 §4.1: phones may browse/pick/try only while the host is on KIT and the lobby is not pushed. Before
        that the HUD shows "Mission Control is setting up the game" (Tony, 2026-08-27)."""
        return self.phase == "kit" and not self.lobby_pushed

    def _assign_body(self, p: Player, *, welcome: bool = False) -> dict:
        pol = _policy.node_view(self.policy(), self.loadout_pool())
        pol["kit_open"] = self.kit_open()
        return {"player": p, "team": self.team(p["team_id"]), "roster": self.roster(),
                "catalog": self._catalog_views(p), "policy": pol, "game": self.game_brief(),
                # A40: the bench fact is STATED on every assign AND every welcome, never left to be
                # inferred from an absent key. `standby` is PERSISTED on the phone (engine.js `_save`),
                # so "no key" cannot mean "you are playing" -- it means "keep believing whatever you last
                # believed". That is exactly how a benched player whose phone locked or walked out of
                # range before the operator tapped PLAY came back still SITTING OUT, with no frames, no
                # READY UP and no control on screen, while the console showed them rostered (T2 review S1).
                "standby": p["player_id"] in self.standby,
                # F634: every assign names the match MC holds (armed, live or RECAP). A phone that has ended THAT match
                # keeps its results on it: a debrief edit (F631), or an operator edit in the window between a phone's
                # own whistle and MC's RECAP. Any other assign after an end (NEW SESSION's re-assign above all) names no
                # match, or another one, and the phone leaves its results, as before. `recap: true` is F632's key, kept
                # in RECAP for a phone built between F632 and F634 that reads only it.
                # Not in a welcome: there `node.match_id` names the start it carries (`_hydrate`), and every phone build reads
                # it that way. `_loss_match_id` is the match MC holds: in play, or in RECAP.
                **({"match_id": mid} if not welcome and (mid := self._loss_match_id()) is not None else {}),
                **({"recap": True} if self.phase == "recap" else {})}

    def _send_assign(self, p: Player, extra: dict | None = None) -> bool:
        """Push `assign` to `p`'s node and record that this phone has been told the ANNOUNCED game.

        `game_sent` used to be written in exactly one place -- `load_game`'s own loop -- so it
        described the phones that happened to be bound AT THE MOMENT OF THE LOAD and nothing else.
        Every other route that delivers the same body leaves the phone genuinely holding the current
        game: `_resend` on a pick or a re-team, `_sync_kit_open`, and above all the welcome in
        `_hydrate` (`engine.js` stores `node.game` from the welcome and from `assign` alike). In the
        ordinary order of a night -- LOAD at build, players walking up afterwards -- almost every
        phone's first sight of the game arrives on one of those, so the column was permanently short.
        A check that always reads failure about phones that are fine is a check the operator learns to
        ignore, which is worse than not having it.

        Stamped with `game_cfg`, the ANNOUNCED game, and not with `self.config["config_id"]`: a head
        re-push mints a fresh config id without changing what the phones were told (the brief is the
        mode and the rules, never the head), so keying the tick to the head would blank the phone
        column on every re-team. Nothing is stamped before a LOAD -- with no announcement there is
        nothing a delivery could be evidence of.
        """
        nid = p.get("node_id")
        if not nid:
            return False
        body = self._assign_body(p)
        if extra:
            body = {**body, **extra}
        ok = bool(self.net.push(nid, "assign", body))
        if ok and self.game_loaded and self.game_cfg and p["player_id"] in self.players:
            self.game_sent[p["player_id"]] = self.game_cfg
        return ok

    def _off_grid(self) -> list[str]:
        """A28/A31: the rostered players whose phone cannot be reached after the whistle, by display name.

        A phone is off-grid when it has no backhaul — no route to MC from wherever the match is being
        played — so an MC-decided end (a frag cap, an objective, a survival win) never reaches it and the
        player has to come back to find out how it ended.

        F309: "has backhaul" is `_independent_path`, the same test `coverage()` uses: a phone on the
        tunnel that is riding the field Wi-Fi loses MC exactly when the field Wi-Fi does. This used to
        read a `backhaul` key nothing ever set, so every phone was off-grid (the safe direction). A
        player with no bound node at all is off-grid for the stronger reason: there is no phone to push
        anything to.
        """
        out: list[str] = []
        for p in self.players.values():
            nv = self.nodes.get(p.get("node_id") or "", {})
            if not p.get("node_id") or not self._independent_path(nv):
                out.append(str(p.get("display") or p["player_id"]))
        return out

    def _mc_verify_player_line(self) -> str | None:
        """A31: the line every PLAYER sees on ARMED, or None. Compiled once in `compile.mc_verify`."""
        return _compile.mc_verify(self.config, None, bool(self._off_grid()))

    def _notices(self) -> NoticesView:
        """A31: the HOST's standing lines (API.md `State.notices`). Same decision as the player's line —
        the compiler makes it once — but the host's copy NAMES the phones (unless every phone is listed, when the
        names are wallpaper), because the host is the one who can walk over and tell those players to come back."""
        out: NoticesView = {}
        off = self._off_grid()
        if self._mc_verify_player_line():
            if len(off) >= len(self.players):
                # Wi-Fi-only match: EVERY phone is off-grid, so naming them would be wallpaper.
                out["mc_verify"] = ("WIN IS CONFIRMED AT MC: NO PHONE CAN REACH MC AWAY FROM THE WI-FI, "
                                    "TELL PLAYERS TO RETURN AFTER THE WHISTLE")
            else:
                shown = ", ".join(off[:6]) + (f" +{len(off) - 6} MORE" if len(off) > 6 else "")
                out["mc_verify"] = (f"WIN IS CONFIRMED AT MC, {len(off)} PHONE{'S' if len(off) != 1 else ''} "
                                    f"WITH NO ROUTE BACK ({shown}): TELL THOSE PLAYERS TO RETURN AFTER THE WHISTLE")
        # F659: a player phone this MC home has never heard from joined over the LAN. Trust stays as it was (the LAN
        # hello is never refused for lacking the join secret), so the host gets to SEE a stranger.
        if self._new_phone is not None:
            at, line = self._new_phone
            if 0 <= self.now_ms() - at < NEW_PHONE_NOTICE_MS:
                out["new_phone"] = line
        # F697 (field 2026-12-06): the feed line scrolled away and every phone needed the QR. It stands until a match arms.
        if self._identity_notice:
            out["new_identity"] = self.NEW_IDENTITY_NOTICE
        return out

    def game_brief(self) -> dict:
        """A10 §4.6: what the phone's BRIEFING screen shows — the chosen game in human terms. The mode's name
        and brief (F411 removed saved games); rules as short lines; the loadout rules as one line."""
        cfg = self.config
        mode = next((m for m in MODES if m["mode"] == cfg.get("mode")), None) or {}
        pol = self.policy()
        lp = self.loadout_pool()
        weapons, perks = self._catalog_rows()
        wname = lambda wid: next((w["name"] for w in weapons if w["weapon_id"] == wid), None) or next((k["name"] for k in perks if k.get("perk_id") == wid), wid)
        prim, sec = pol["primary"], pol["secondary"]
        parts = []
        if prim["choice"] == "fixed":
            parts.append(f"Everyone carries the {wname(prim.get('fixed_id'))}")
        else:
            n = len(lp["primary"])
            parts.append(("You pick your primary" if prim["choice"] == "player" and pol.get("hud_select") else "The host picks your primary") + (f" ({n} to choose from)" if prim["choice"] == "player" and pol.get("hud_select") else ""))
        if sec["choice"] == "off":
            parts.append("no secondary")
        elif sec["choice"] == "fixed":
            parts.append(f"everyone gets {wname(sec.get('fixed_id'))} in slot 2")
        else:
            kinds = [k for k in ("weapon", "sidearm") if k in sec.get("kinds", [])]
            if "weapon" in kinds:
                kinds = [k for k in kinds if k != "sidearm"]        # A12: "weapon" already includes the pistols
            what = " or ".join({"weapon": "a second weapon", "sidearm": "a sidearm"}[k] for k in kinds) or "nothing"
            parts.append(("slot 2: " + what) if pol.get("hud_select") and sec["choice"] == "player" else f"the host sets slot 2 ({what})")
        kr = pol.get("perk") or {"choice": "off"}                  # A14: the perk is its own slot
        if kr["choice"] == "off":
            parts.append("no perks")
        elif kr["choice"] == "fixed":
            parts.append(f"everyone gets {wname(kr.get('fixed_id'))}")
        else:
            n = len(lp["perks"])
            parts.append((f"a perk of your choice ({n})" if pol.get("hud_select") and kr["choice"] == "player" else "the host sets your perk"))
        preset_lbl = _policy.PRESET_LABELS.get(pol.get("preset") or "", "")
        scoring = cfg.get("scoring") or {}
        if scoring.get("win_by") in (None, "", "kills"):
            cap = scoring.get("frag_limit")
            win_text = (f"{'FRAG LIMIT' if cfg.get('mode') == 'ffa' else 'SCORE CAP'} {cap} / TIME"
                        if cap is not None else "TIME ONLY")
        elif scoring.get("win_by") == "objective" and (hold := scoring.get("hold_target_s")):
            # F415: the KOTH hold target, the same text shape as the kills-mode cap above -- the phone's
            # existing BRIEFING WIN row (`app/src/hud/hud.js`) renders `win_text` verbatim, no app change.
            # F572 (Tony 2026-10-18): with two or more hills assigned, the target counts the time summed across them
            hills = sum(1 for _nid, a in self.station_registry.assignments() if a.get("kind") == "control")
            win_text = f"FIRST TO HOLD {hold // 60}:{hold % 60:02d}{' SUMMED ACROSS HILLS' if hills > 1 else ''} WINS"
            if cfg.get("mode") in OWNERSHIP_SCORED_MODES:
                # Domination: one point is one owned-hill second (domination-design.md §2.5), so the target reads as points
                win_text = f"FIRST TO {hold} HILL POINTS WINS"
        else:
            win_text = mode.get("win_text")
        return {
            "name": mode.get("name") or str(cfg.get("mode", "")).upper(),
            "desc": mode.get("brief") or mode.get("desc") or "",
            "mode": cfg.get("mode"), "mode_name": mode.get("name"), "abbr": mode.get("abbr"),
            "teams_text": mode.get("teams_text"), "win_text": win_text, "respawn_text": mode.get("respawn_text"),
            "time_limit_s": cfg.get("time_limit_s"), "respawn": cfg.get("respawn"), "health": cfg.get("health"),
            "environment": cfg.get("environment"), "night": bool(cfg.get("night")),
            "loadout_line": ", ".join(parts) + ".", "ruleset": preset_lbl, "hud_select": bool(pol.get("hud_select")),
            # Q13: present ONLY where compile keeps team damage off (`compile.team_damage_on`); a solo game
            # (FFA, solo LMS) has no teammates, so the briefing shows no row.
            **({"team_damage": "off"} if not _compile.team_damage_on(cfg) else {}),
            # A31: present ONLY when this match needs it, so a node can treat presence as the rule.
            **({"mc_verify": mcv} if (mcv := self._mc_verify_player_line()) else {}),
            # F403: the game's pickups, each item once in station order; present ONLY when an item is active.
            **({"pickups": pk} if (pk := self._brief_pickups()) else {}),
        }

    def _brief_pickups(self) -> list[dict]:
        """F403: `[{name, color}]` for the BRIEFING's PICKUPS line, from the registry's item stations."""
        seen: set[str] = set()
        out: list[dict] = []
        for _nid, _a, item in self.station_registry.item_stations():
            name = str(item.get("name") or item.get("weapon_id") or item.get("kind") or "")
            if name and name not in seen:
                seen.add(name)
                out.append({"name": name, "color": item.get("color") or ""})
        return out

    def load_game(self) -> dict:
        """LOAD: tell every bound phone WHICH GAME is loaded. No frames, no head, no gun write.

        Tony, 2026-09-13: "weapons have to go with the arm." The first cut of LOAD called
        `push_config`, which compiles a per-player weapon head -- and nobody has kitted at that point,
        so it wrote POLICY-DEFAULT loadouts to every gun and then re-pushed on every kit pick.

        This sends `assign`, the body a phone already gets on a hello or a roster change. It carries
        `game_brief()` (mode, teams, win condition, respawn, health, venue, night, the loadout rules)
        and the kit-open policy, and `engine.js _assign` stores them without touching the gun. It is
        `assign` and not `config` because `envelope.REQUIRED["config"]` makes `frames` MANDATORY: a
        frameless `config` is dropped by the node's own validator before the engine ever sees it, so
        "a config with no frames" is not a thing this wire can express. No contract change needed.

        `lobby_pushed` is NOT set. The LOBBY push remains the first and only write to a gun and keeps
        every gate that hangs off it; `start()` still refuses with "push config first".
        """
        if self.in_play():
            raise ValueError("cannot load a game once the match has started - ABORT or RECALL first")
        self._refuse_pending_roll()
        self._refuse_koth_hill()               # F402: before any side effect, an API LOAD cannot bypass it
        self._roll_forward_from_recap()        # a LOAD after the whistle loads the NEXT match
        cfg_id = self.config["config_id"]
        self.game_loaded = True
        self.game_cfg = cfg_id
        # DELIVERY, not receipt: `net.push` answers whether a socket took the frame. The phone cannot
        # tell us which game it holds -- its heartbeat reports `config_id` from `this.config`
        # (engine.js), which only a FRAMES push sets -- so this is the honest fact available, and the
        # console words it as "sent", never as "have".
        # A fresh announcement retires every earlier delivery, so the record is cleared here and
        # re-stamped by `_send_assign` -- the one place a delivery is written (see its docstring).
        self.game_sent = {}
        self._game_retry_t = {}
        for p in self.players.values():
            self._send_assign(p)
        if self.phase == "muster":
            self._set_phase("build")
        self._changed()
        self.persist_now()     # the LOAD survives a restart (session.json `load`): do not leave it to the 2 s debounce
        return {"ok": True, "config_id": cfg_id, "sent": len(self.game_sent), "total": len(self.players)}

    def game_sent_n(self) -> int:
        """How many rostered players a socket accepted the ANNOUNCED game's `assign` for.

        Counted against `game_cfg` and not against the live `config_id`: the two diverge whenever a
        head is re-pushed without a re-announcement (a re-team after the lobby push mints a fresh id
        so the new head can be proven -- `_fresh_head_repush` -- and tells the phones nothing new,
        because the GAME did not change). Counting against the head would read that as every phone
        having been un-told."""
        cur = self.game_cfg
        if not cur:
            return 0                 # nothing announced: no delivery is evidence of anything yet
        return sum(1 for p in self.players.values() if self.game_sent.get(p["player_id"]) == cur)

    def sync_summary(self) -> SyncView:
        """The pre-arm answer to "is the field in sync?" -- per player, and as an HONEST total.

        LOAD split one event into two. Before it, "the game is loaded" and "the guns are configured"
        happened together at the push; now a phone can hold the current game while its gun has never
        been given weapons at all, and the second half only happens at the LOBBY push. So arming has
        to verify BOTH halves and say which one is missing, for which player.

        Four independent facts per player, never collapsed into one tick:
          `phone_game`  a socket took the ANNOUNCED game's `assign` (delivery -- see `_send_assign`)
          `gun_sent`    MC compiled and SENT this config's frames for this player (`bundles`)
          `gun_acked`   the gun answered for THIS `config_id` (A36 `_ack_is_current`)
          `gun_echo`    "proven" | "mismatch" | "not_echoed" (`_echo_state`; `not_echoed` is the
                        ordinary v4.32 answer and is neutral, never a fault)

        NO COUNT MAY READ AS SATISFIED BECAUSE NOTHING WAS CHECKED. Every total is reported against
        the ROSTERED count, and `in_sync` is False for an empty roster -- the "ALL GUNS ON THIS CONFIG
        (0/8)" defect of 2026-09-13 was exactly a vacuously-true predicate (`all_acked()` skips every
        player with no node bound) rendered as a claim about everybody.
        """
        cur = self.config.get("config_id")
        now = self.now_ms()
        rows: list[SyncRow] = []
        for p in self.players.values():
            pid = p["player_id"]
            bundle = self.bundles.get(pid) or {}
            # 2026-09-16: the gun columns describe THIS lobby's push and nothing older. `bundles` outlives
            # `_finish()` (the victory cue reads it) and the config_id survives a finished match, so a
            # debrief used to show PUSHED for a head from the match before. No push, no gun facts.
            sent = self.lobby_pushed and bool(bundle) and bundle.get("config_id") == cur
            acked = self.lobby_pushed and self._ack_is_current(pid)
            rows.append({
                "player_id": pid, "display": p.get("display") or pid,
                "gun_id": p.get("gun_id") or "", "player_num": p.get("player_num") or 0,
                "bound": bool(p.get("node_id")),
                # the ANNOUNCED game (`game_cfg`), not the head: see `game_sent_n`. Guarded against
                # `game_cfg` being None, or "told nobody" would compare equal to "told everybody".
                # Bench 2026-11-01 (0.4.32): OR an ack for THIS config. The session file does not keep the LOAD, so
                # after a restart nothing was "told" and the console said MISSED LOAD beside ACKED 2/2. A phone
                # whose gun acked this config holds it, so told is never less than acked.
                "phone_game": acked or (bool(self.game_cfg) and self.game_sent.get(pid) == self.game_cfg),
                "gun_sent": sent,
                "gun_acked": acked,
                "gun_echo": self._echo_state(pid),
                "ack_state": self._sync_ack_state(p, sent, acked, now),
            })
        rows.sort(key=lambda r: r["player_num"])
        n = len(rows)
        tot: SyncTotals = {
            "rostered": n,
            "phone_game": sum(1 for r in rows if r["phone_game"]),
            "gun_sent": sum(1 for r in rows if r["gun_sent"]),
            "gun_acked": sum(1 for r in rows if r["gun_acked"]),
            "gun_echo_proven": sum(1 for r in rows if r["gun_echo"] == "proven"),
            "in_sync": False,
        }
        # The ARM question, stated once: every rostered gun has taken THIS config and answered for it.
        # `gun_echo` is deliberately NOT part of it -- `not_echoed` is what our v4.32 units normally
        # answer (A37), so requiring it would refuse every whistle in the field.
        tot["in_sync"] = n > 0 and tot["gun_sent"] == n and tot["gun_acked"] == n
        return {"rows": rows, "totals": tot,
                "unconfigured": [r["display"] for r in rows if not r["gun_acked"]]}

    def _sync_ack_state(self, p: Player, sent: bool, acked: bool, now: int) -> SyncAckState:
        """The PRE-ARM CHECK's ACKED cell as one word (2026-09-16). Presentation only: no gate reads it.

        `waiting` is the ordinary seconds after a push and must never look like a fault. `failed` is kept
        for the three things that will not cure themselves: the gun answered THIS head and refused it (or
        sent no echo), the phone is not bound or has gone quiet, or nothing came back inside
        `SYNC_ACK_TIMEOUT_MS`."""
        if acked:
            return "acked"
        if not sent:
            return "none"
        pid = p["player_id"]
        ack = self.acks.get(pid)
        if ack is not None and ack.get("config_id") == self.config.get("config_id"):
            return "failed"
        nid = p.get("node_id")
        if not nid or now - (self.nodes.get(nid) or {}).get("last_seen_ms", 0) > STALE_AFTER_MS:
            return "failed"
        t = self._head_sent_t.get(pid)
        if t is None or now - t > SYNC_ACK_TIMEOUT_MS:
            return "failed"
        return "waiting"

    def _refuse_unconfigured_gun(self, force: bool = False) -> None:
        """No whistle while a rostered player's gun has never taken THIS config AT ALL.

        `all_acked()` asks its question only of players WITH A NODE BOUND -- so a rostered player
        whose phone never arrived, or whose node was unbound after the push, was skipped entirely and
        the start went through with nothing said about them. ABSENCE and STALENESS are different
        failures and only staleness was caught: `_refuse_stale_ack` catches a gun naming an OLDER
        head, this catches a gun that has named NONE. LOAD is what makes the gap reachable in a new
        way -- a phone can now hold the game while its gun has no head at all.

        FORCEABLE, and deliberately so: a phone that has not arrived yet HOT JOINS on its bind
        (`_bind` pushes the bundle and the running `start`), which is a real and supported way to
        field a late player. What must not happen is starting without being TOLD -- so the refusal
        names every player it is about, and `force` is the operator saying they know.
        """
        if force:
            return
        # TWO failures, named separately, because they have different causes and different fixes.
        # A player whose phone IS bound but whose gun has not answered for this head is the case
        # `all_acked()` already asked about -- and the word it is asked by, "acked", is load-bearing
        # (`test_mc_state`'s MERGE-2 guard reads the refusal for it). A player with NO phone bound was
        # skipped by `all_acked()` ENTIRELY: that is the absence this gate exists for, and the one
        # LOAD makes newly reachable, because a phone can now hold the game while its gun has no head.
        unacked = [p.get("display") or pid for pid, p in self.players.items()
                   if p.get("node_id") and not self._ack_is_current(pid)]
        never = [p.get("display") or pid for pid, p in self.players.items()
                 if not p.get("node_id") and not self._ack_is_current(pid)]
        parts = []
        if unacked:
            parts.append(f"{len(unacked)} gun(s) have not acked this config: {', '.join(unacked)}")
        if never:
            parts.append(f"{len(never)} player(s) have no phone bound, so their gun has never been "
                         f"sent this config at all: {', '.join(never)}")
        if parts:
            raise ValueError(" · ".join(parts) + ". A gun with no head cannot play — PUSH CONFIG on "
                             "LOBBY (or move them to STANDBY) before the whistle")

    def _sync_kit_open(self) -> None:
        """Re-send `assign` to every bound node when kit_open flips (phase/push transitions) so the HUD switches
        between "setting up" and the kit editor without waiting for an unrelated change."""
        cur = self.kit_open()
        if cur == getattr(self, "_kit_open_sent", None):
            return
        self._kit_open_sent = cur
        for pl in self.players.values():
            if pl.get("node_id"):
                self._send_assign(pl)

    def apply_policy(self) -> list[str]:
        """§3.3: force every loadout to obey the policy (fixed → set, off → cleared, out-of-pool → replaced).
        Returns the ids of the players whose loadout changed; each gets a fresh `assign` (and a re-push
        if the lobby was already pushed) exactly like a PATCH."""
        weapons, perks = self._catalog_rows()
        lp = self.loadout_pool()
        changed: list[str] = []
        noticed = 0       # honest pickers (Tony 2026-10-25, no warnings): a perk-only clear is silent, not "RESET"
        for pl in self.players.values():
            old = pl.get("loadout") or {"weapons": []}
            new = _policy.apply(self.policy(), lp, old, weapons, perks)
            if new != pl.get("loadout"):
                pl["loadout"] = new
                changed.append(pl["player_id"])
                if {k: v for k, v in new.items() if k != "perk"} != {k: v for k, v in old.items() if k != "perk"}:
                    noticed += 1
        for pid in changed:
            pl = self.players[pid]
            if pid in self.trying:                       # an in-flight try-out of a weapon the ruleset just took away
                self.tryout(pid, None)                   # → tutorial {end} teardown on the node
            self._resend(pl)
        if noticed:
            # F411: the whole-game "saved game" this used to override with is gone (the old branch
            # read `self.presets.get(self.active_preset_id)["name"]`) — a named loadout_policy preset
            # (no_heavies/snipers/open/custom) always has its own label, so the mode's own name is
            # only ever the defensive fallback below, same as before.
            mode_row = next((m for m in MODES if m["mode"] == self.config.get("mode")), None)
            label = _policy.PRESET_LABELS.get(self.policy().get("preset") or "", (mode_row or {}).get("name") or "THE LOADOUT RULES")
            self._policy_notice = f"{noticed} LOADOUT{'S' if noticed != 1 else ''} RESET BY {label}"
        return changed

    def _prune_browsing(self) -> None:
        now = self.now_ms()
        for pid, t in list(self.browsing.items()):
            if now - t > 60_000 or pid not in self.players:
                self.browsing.pop(pid, None)

    def _all_ready(self) -> bool:
        return bool(self.players) and all(p.get("ready") for p in self.players.values())

    def _on_ready(self, pid: str, ready: bool) -> None:
        """Shared ready semantics (§4.4): ready ENDS that player's try-out (the gun must not stay armed with
        identity 0) and kit → lobby advances only when EVERY rostered player is ready."""
        p = self.players[pid]
        p["ready"] = ready
        if ready:
            self.browsing.pop(pid, None)
            if pid in self.trying:
                self.tryout(pid, None)
        if self.phase == "kit" and ready and self._all_ready():
            self._set_phase("lobby")
            if self.lobby_pushed:
                self.station_registry.arm_stations(relock=True)     # A58: back in a pushed LOBBY, the LOAD lock again (as set_phase)

    # ---------- roster ----------
    def _next_num(self) -> int:
        used = {p["player_num"] for p in self.players.values()}
        base = int(self.config.get("player_num_base") or 1)     # A6.5: disjoint ranges for concurrent games
        for n in range(max(1, min(base, MAX_PLAYERS)), MAX_PLAYERS + 1):
            if n not in used:
                return n
        raise ValueError("roster full")

    def _check_team(self, team_id):
        """A team_id must name one of config.teams (or be None); never park a player in an unknown team."""
        if team_id is None:
            return None
        if not any(t["team_id"] == team_id for t in self.teams):
            raise ValueError(f"unknown team_id {team_id!r}")
        return team_id

    def _check_gun_free(self, gun_id: str, except_pid: str | None = None) -> None:
        """A gun belongs to one player: rostered OR parked on STANDBY (2026-09-12). The parked case names the
        way back -- an API caller or the ARMORY claim form used to be able to hand a benched player's gun to a
        new callsign, and PLAY then refused with the collision it had just been allowed to create."""
        g = gun_id.lower()
        for q in self.players.values():
            if q["player_id"] != except_pid and (q.get("gun_id") or "").lower() == g:
                raise ValueError(f"gun {gun_id} is already assigned to {q['display']}")
        for q in self.standby.values():
            if q["player_id"] != except_pid and (q.get("gun_id") or "").lower() == g:
                raise ValueError(f"gun {gun_id} is on standby with {q['display']} - PLAY puts them back")

    def add_player(self, display: str, team_id: str | None = None, gun_id: str | None = None,
                   voice: str = "male", loadout: dict | None = None, voice_slots: dict | None = None) -> Player:
        if len(self.players) >= MAX_PLAYERS:
            raise ValueError("roster full")
        voice_slots = _voices.check_slots(voice_slots)      # A15: {role: id} $PSET picks; bad role / off-gun id -> ValueError
        if gun_id:
            self._check_gun_free(gun_id)
        pid = uuid.uuid4().hex[:8]
        team_id = self._check_team(team_id)
        if team_id is None and self.teams:
            counts = {t["team_id"]: 0 for t in self.teams}
            for p in self.players.values():
                if p["team_id"] in counts:
                    counts[p["team_id"]] += 1
            team_id = min(counts, key=lambda k: (counts[k], list(counts).index(k)))
        lo: Loadout = self._check_loadout(loadout) if loadout else {"weapons": [{"weapon_id": "assault_rifle"}]}
        lo = _policy.apply(self.policy(), self.loadout_pool(), lo, *self._catalog_rows())   # §3.3: a new player obeys the ruleset
        p: Player = {"player_id": pid, "player_num": self._next_num(), "display": _check_tag(display) or f"OPERATOR {pid[:4]}",
                     "team_id": team_id, "node_id": None, "gun_id": gun_id,
                     "loadout": lo, "voice": voice, "ready": False}
        if voice_slots:
            p["voice_slots"] = voice_slots
        self.players[pid] = p
        sc = self._m().scorer
        if sc and self.phase != "recap":
            # A5.6 late joiner: scorable in the RUNNING match. Never in a finished one -- registering
            # into the recap scorer put a 0/0 row for somebody who was not there into the archived
            # recap and the result every node is holding (round-2 review 2026-09-12).
            sc.register_player(pid, p)
            # ...and in the match roster the snapshot carries. `_match_snapshot` keeps a node's binding
            # only for a player in `match.played`, so an MC restart dropped the hot joiner's binding and
            # the resumed scorer ignored every fact they had sent (chaos testing 2026-09-24).
            if self.match is not None and self.match.played is not None:
                self.match.played[pid] = p.copy()
        if gun_id:
            self._adopt_node_for_gun(p)
        self._after_player_change(p)
        if self.in_play():               # F329: a hot joiner is in the snapshot before any crash can drop them
            self._persist_dirty = True
            self.persist_now()
        return p

    def patch_player(self, pid: str, **fields) -> Player:
        p = self.players[pid]
        if self.in_play():
            # Only the fields that would be COMPILED to the gun are refused. A ready flag and a gamertag
            # ride in `assign` (roster/display) and never touch the head, so they stay.
            locked = [k for k in _KIT_FIELDS if k in fields and fields[k] is not None]
            if locked:
                raise ConflictError(_KIT_LOCKED_HOST.format(phase=self.phase.upper(), what="/".join(locked)))
            # B1 (2026-09-12): a TEAM change is NOT a display-only `assign`. The gun's $TID lives in the
            # config head (compile.py), and A30 locks the head once the match starts -- so a mid-match
            # re-team used to move only the beacon/LED/scorer while combat kept resolving on the OLD team
            # (a same-team shot does no damage). MC must never let the roster's team and the gun's $TID
            # silently disagree, so this is refused LOUDLY. Before the start the head is free to be rewritten; in
            # RECAP the edit is for the next match and never reaches this match's scorer (F631).
            # F-5 (2026-09-13): an explicit `team_id: null` used to hit this same check -- `_check_team(None)`
            # is `None`, which reads as a "change" against any rostered player's real team and 409'd on
            # what a caller meant as NO instruction (some client always carries the field). `None` here
            # is "no change": drop it before the equality check (and out of `fields` entirely, so the
            # general write loop below cannot re-apply it as a clear) rather than refuse it as one. An
            # actual named team that differs from the player's own is still refused exactly as before --
            # pre-match `team_id: null` still clears the team (test_mc_polish.py), only armed/live reads
            # `None` as "nothing asked".
            if "team_id" in fields and fields["team_id"] is None:
                fields = {k: v for k, v in fields.items() if k != "team_id"}
            elif "team_id" in fields and self._check_team(fields["team_id"]) != p.get("team_id"):
                raise ConflictError(
                    f"the match is {self.phase.upper()}: changing a player's TEAM now moves the beacon, "
                    "LEDs and scoring but NOT the gun's $TID -- combat would still resolve on the old "
                    "team and same-team shots would do no damage. RECALL to return the field to KIT, "
                    "change teams there, and re-push")
        old_voice, old_display, old_slots = p.get("voice"), p.get("display"), dict(p.get("voice_slots") or {})
        if "player_num" in fields and fields["player_num"] is not None:
            if self.lobby_pushed:
                raise ValueError("player_num is fixed once config has been pushed")
            try:
                if isinstance(fields["player_num"], bool):
                    raise ValueError
                n = int(fields["player_num"])
                if isinstance(fields["player_num"], float) and fields["player_num"] != n:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                raise ValueError("player_num must be an integer")
            fields["player_num"] = n
            if not 1 <= n <= MAX_PLAYERS:
                raise ValueError(f"player_num must be 1..{MAX_PLAYERS} (0 is reserved)")
            if any(q["player_num"] == n and q["player_id"] != pid for q in self.players.values()):
                raise ValueError("player_num already taken")
        if "team_id" in fields:
            fields["team_id"] = self._check_team(fields["team_id"])
        if "loadout" in fields and fields["loadout"] is not None:
            fields["loadout"] = self._check_loadout(fields["loadout"])
            weapons, perks = self._catalog_rows()
            ok, reason = _policy.validate_loadout(self.policy(), self.loadout_pool(), fields["loadout"], weapons, perks)
            if not ok:
                raise ValueError(reason)               # human copy — the UI shows it as-is (loadout.md §3.3)
        if "voice" in fields and fields["voice"] is not None:
            v = fields["voice"]
            if not isinstance(v, str) or v not in self._voice_ids():
                raise ValueError("unknown voice")
        if "voice_slots" in fields:
            fields["voice_slots"] = _voices.check_slots(fields["voice_slots"])   # A15; {} / null clears the picks
        if "ready" in fields and fields["ready"] is not None and not isinstance(fields["ready"], bool):
            raise ValueError("ready must be a boolean")
        if "display" in fields and fields["display"] is not None:
            d = _check_tag(str(fields["display"]))
            if not d:
                raise ValueError("display must not be empty")
            fields["display"] = d
        if fields.get("gun_id"):
            self._check_gun_free(str(fields["gun_id"]), except_pid=pid)
        for k in ("display", "team_id", "voice", "loadout", "player_num", "gun_id", "ready"):
            if k in fields and fields[k] is not None or (k in fields and k in ("team_id", "gun_id")):
                p[k] = fields[k]
        if "voice_slots" in fields:
            if fields["voice_slots"]:
                p["voice_slots"] = fields["voice_slots"]
            else:
                p.pop("voice_slots", None)
        elif p.get("voice") != old_voice:
            # A91 follow-up: line picks name the OLD voice's lines, so a voice change with no picks of its own drops them
            # (the phone's pick does the same in `_on_voice_request`).
            p.pop("voice_slots", None)
        # F631: the scorer is never re-teamed here. A35 refuses a real team change while a match is armed or live, and a
        # team edit in RECAP is for the next match: this match's result stays the roster as played. A display-name edit
        # is cosmetic, so it reaches the roster as played too (honours, the replay and the result all name the player
        # the same way).
        played = self.match.played if self.match is not None else None
        if "display" in fields and fields["display"] is not None and played and pid in played:
            played[pid]["display"] = p["display"]
            if self.phase == "recap":
                self._restore_recap()   # every phone holding the result gets the new name now, not on the next fact
        if "gun_id" in fields:
            self._adopt_node_for_gun(p)
        self._after_player_change(p)
        # A9.1 bench voice preview: if VOICE or the gamertag changed and the player has a bound node in a
        # pre-lobby phase, play a one-frame sample of the voice so the pick is audible on the tagger.
        if (p.get("voice") != old_voice or p.get("display") != old_display or dict(p.get("voice_slots") or {}) != old_slots) \
                and p.get("node_id") and self.phase in ("muster", "build", "kit"):
            self._push_voice_preview(p)
        return p

    def _push_voice_preview(self, p: Player) -> None:
        """A9.1: best-effort `apply{preview}` of the voice family's INTRO line so a VOICE/gamertag change
        is audible on the bound tagger. One $PLAY frame — the node's preview gate drops anything that
        isn't $PLAY/$SFLASH and ignores a preview once past LOBBY, so this is safe to fire optimistically.

        S39 (field 2026-09-12, Tony): the preview used to play the KILL line, which tells the operator
        nothing about the character they just picked. The intro is that character introducing
        themselves. A family with no intro take falls back to the kill line rather than going silent."""
        nid = p.get("node_id")
        if not nid:
            return
        voice, slots = p.get("voice") or "male", p.get("voice_slots")
        try:
            cue = self.compiler.voice_preview(voice, slots)
        except Exception:
            cue = None
        if cue:
            self.net.push(nid, "apply", {"preview": True, "frames": [cue]})

    def _voice_ids(self) -> set[str]:
        ids = {"male", "female"}
        for o in self.compiler.voice_options():
            if o["id"]:
                ids.add(o["id"])
        return ids

    def _check_loadout(self, lo) -> Loadout:
        """Loadout must be {weapons: [{weapon_id}] | [{primary}, {secondary}], perk?: perk_id,
        overrides?: {max_hp?, max_armor?, easy_reload?}}; ids from the catalog when known. A14: `perk`
        is its own slot beside the weapons (loadout.md §2). S50 (2026-09-17): Easy Reload moved OUT of
        the perk slot to `overrides.easy_reload` (accessibility, not balance) — the one pairing the
        hardware forbids (the ALT button + a second weapon, or a chain-reload primary) is still a
        POLICY reject, not a shape error: `policy.conflict`/`chain_conflict` read it from here."""
        if not isinstance(lo, dict) or not isinstance(lo.get("weapons"), list) or not lo["weapons"]:
            raise ValueError("loadout must be {weapons: [{weapon_id}, ...]}")
        if len(lo["weapons"]) > 2:
            raise ValueError("loadout.weapons holds at most a primary and a secondary")
        known = {w["weapon_id"] for w in self.compiler.weapon_catalog()}
        weapons: list[WeaponSel] = []
        for i, w in enumerate(lo["weapons"]):
            if not isinstance(w, dict) or not isinstance(w.get("weapon_id"), str) or not w["weapon_id"]:
                raise ValueError("each loadout weapon needs a weapon_id")
            if known and w["weapon_id"] not in known:
                if self.compiler.catalog.row(w["weapon_id"]) is None:
                    raise ValueError(f"unknown weapon_id {w['weapon_id']!r}")
                # Issue 12 (game 2026-11-01): a weapon hidden since this kit was saved (the SMG) never blocks
                # it. A secondary drops; a primary becomes the ruleset's first primary. No warning (2026-09-28).
                if i:
                    continue
                others = {str(x.get("weapon_id")) for x in lo["weapons"][1:] if isinstance(x, dict)}
                pool = [wid for wid in self.loadout_pool()["primary"] if wid not in others]
                weapons.append({"weapon_id": pool[0] if pool else "assault_rifle"})
                continue
            weapons.append({"weapon_id": w["weapon_id"]})
        out: Loadout = {"weapons": weapons}
        perk = lo.get("perk")
        if perk is not None and perk != "":
            if not isinstance(perk, str):
                raise ValueError("loadout.perk must be a perk_id string or null")
            _, perks = self._catalog_rows()
            perk = canonical_perk_id(perk)                # a live client may still send quick_hands / quick_switch
            if perks and perk not in {r.get("perk_id") for r in perks}:
                raise ValueError(f"unknown perk_id {perk!r}")
            w0 = weapons[0]["weapon_id"]
            w1 = weapons[1]["weapon_id"] if len(weapons) > 1 else None
            # F551 (field 2026-10-17): a perk the compiler would refuse with these weapons blocked the whole push. Drop
            # it here instead (Tony's rule: fix the pick, no warning); the kit pickers hide it from `PerkView.blocked_*`.
            if self.compiler.perk_block_reason(perk, w0, w1, self._health_preset()) is None:
                out["perk"] = perk                    # A14: a perk is its own slot — it rides beside a secondary weapon
        ov = lo.get("overrides")
        if ov is not None:
            if not isinstance(ov, dict):
                raise ValueError("loadout.overrides must be an object")
            clean: LoadoutOverrides = {}
            # armour may be 0 (the game config allows it: "0 means one-shot with a sniper"), so a
            # per-player override must be able to say 0 too, or the handicap can raise a pool but
            # never strip one. HP 0 is not a pool, it is a corpse.
            for k, lo_ in (("max_hp", 1), ("max_armor", 0)):
                if k in ov and ov[k] is not None:
                    v = ov[k]
                    if isinstance(v, bool) or not isinstance(v, int) or not lo_ <= v <= 999:
                        raise ValueError(f"overrides.{k} must be an integer {lo_}..999")
                    if k == "max_hp":            # written key by key: `clean` is a TypedDict, not a bag
                        clean["max_hp"] = v
                    else:
                        clean["max_armor"] = v
            # S50: Easy Reload's ALT-button remap, now a per-player accessibility flag instead of a
            # perk pick (docs/spec/loadout.md §2) — "the host sets once" (FOLLOWUPS S50), independent
            # of `max_hp`/`max_armor` (a left-handed player takes it with no extra health; a younger
            # player takes it WITH one). Shape only here; the hardware pairing it can't ride with (a
            # second weapon, or a chain-reload primary) is `policy.conflict`/`chain_conflict`'s job,
            # read off `loadout.overrides.easy_reload` — same POLICY-reject split as before S50.
            if "easy_reload" in ov and ov["easy_reload"] is not None:
                v = ov["easy_reload"]
                if not isinstance(v, bool):
                    raise ValueError("overrides.easy_reload must be a boolean")
                if v:
                    clean["easy_reload"] = v
            if clean:
                out["overrides"] = clean
        return out

    def remove_player(self, pid: str) -> None:
        if pid in self.standby and pid not in self.players:
            self.standby.pop(pid)            # a parked player is not on any wire: dropping it needs no phase gate
            self._changed()
            return
        if self.phase not in ROSTER_PHASES:
            raise ValueError("cannot remove a player after the match has started")
        self._unroster(pid)
        self._changed()

    def _unroster(self, pid: str) -> Player:
        """Take `pid` off the roster: unbind its node, forget its acks/bundle/try-out/browse. The shared
        body of REMOVE and STAND DOWN; the caller decides whether the record is kept."""
        p = self.players.pop(pid)
        nid = p.get("node_id")
        if nid:
            self.node_player.pop(nid, None)
            nv = self.nodes.get(nid)
            if nv is not None:
                nv.pop("player_id", None)
        self.acks.pop(pid, None); self.bundles.pop(pid, None); self.trying.pop(pid, None); self.browsing.pop(pid, None)
        self._head_sent_t.pop(pid, None)
        # ...and what their phone was TOLD. The last thing it heard from us is `stand_down`'s benched
        # `assign`, which is the opposite of holding the game -- so a STAND DOWN + PLAY that left the
        # tick standing handed the player back a green phone column for a phone last told to sit out.
        self.game_sent.pop(pid, None)
        # A37: and the A36 pool judgement, which is a fact about the head that just went with the
        # bundle. It was outliving both, so a STAND DOWN + PLAY handed the player back their old red.
        # R2-4/R2-6: the amber grade of the same judgement goes with it, for the same reason.
        self._pool_faults.pop(pid, None); self._pool_ambers.pop(pid, None)
        return p

    def stand_down(self, pid: str) -> Player:
        """STANDBY: pull a player out of the roster without forgetting them (Tony 2026-09-12: "pull them out
        into standby" -- a player who walked away mid-lobby). The record parks in `self.standby`; the node is
        unbound and drops back to a plain connected phone, so the next push, the readiness board and the kit
        counts no longer wait on it. `reinstate` is the way back. Roster phases only, like REMOVE.

        T2-B item 2 (2026-09-13, closes the v1 gap documented until now): if the player's phone is still
        connected, it gets ONE extra `assign` -- the same shape `_assign_body` always builds, plus
        `standby: true` (contracts A38) -- so `engine.js` can drop it to a SITTING OUT screen instead of
        leaving its last `assign` to go stale. Still no `config`/frames: an unbound node is never in
        `self.players`, so `push_config`/`_repush_lobby_config` (which loop the roster, not the sockets)
        cannot reach it, re-push or no."""
        if pid not in self.players:
            raise KeyError(pid)
        if self.phase not in ROSTER_PHASES:
            raise ValueError("cannot stand a player down after the match has started")
        p = self._unroster(pid)
        nid = p.get("node_id")
        parked: Player = {**p, "node_id": None, "ready": False}
        self.standby[pid] = parked
        if nid:
            self.net.push(nid, "assign", {**self._assign_body(parked), "standby": True})
        self._changed()
        return parked

    def reinstate(self, pid: str) -> Player:
        """PLAY: put a parked player back on the roster. Mirrors `add_player` for everything that can have
        changed while they sat out -- the gun may have been handed to someone else (refused, naming them), the
        team may be gone (auto-balanced), the policy may have tightened (the loadout is re-fitted) -- and keeps
        their `player_num` when it is still free so the wire id they were briefed with survives."""
        if pid not in self.standby:
            raise KeyError(pid)
        if self.phase not in ROSTER_PHASES:
            raise ValueError("cannot reinstate a player after the match has started")
        if len(self.players) >= MAX_PLAYERS:
            raise ValueError("roster full")
        parked = self.standby[pid]
        gun_id = parked.get("gun_id")
        if gun_id:
            for q in self.players.values():
                if (q.get("gun_id") or "").lower() == gun_id.lower():
                    raise ValueError(f"gun {gun_id} is now assigned to {q['display']}")
        team_id = parked.get("team_id")
        if team_id is not None and not any(t["team_id"] == team_id for t in self.teams):
            team_id = None
        if team_id is None and self.teams:
            counts = {t["team_id"]: 0 for t in self.teams}
            for q in self.players.values():
                if q["team_id"] in counts:
                    counts[q["team_id"]] += 1
            team_id = min(counts, key=lambda k: (counts[k], list(counts).index(k)))
        lo = _policy.apply(self.policy(), self.loadout_pool(), parked.get("loadout") or {"weapons": [{"weapon_id": "assault_rifle"}]}, *self._catalog_rows())
        used = {q["player_num"] for q in self.players.values()}
        num = parked.get("player_num")
        if not isinstance(num, int) or num in used or not (1 <= num <= MAX_PLAYERS):
            num = self._next_num()
        self.standby.pop(pid)
        p: Player = {**parked, "player_num": num, "team_id": team_id, "node_id": None, "loadout": lo, "ready": False}
        self.players[pid] = p
        # (no scorer registration here, unlike add_player: reinstate is ROSTER_PHASES-only and the scorer
        # exists only from START, so that branch could never run -- review 2026-09-12)
        if gun_id:
            self._adopt_node_for_gun(p)
        self._after_player_change(p)
        return p

    def _resend(self, p: Player, with_start: bool = False) -> None:
        """Re-send `assign` to `p`'s node, plus a fresh `config` compile if the lobby is already
        pushed -- so a pick/policy change made after `push_config()` reaches the gun, not just the
        phone's browse screen. `with_start=True` also re-sends `start` when a match is running.

        Only `_after_player_change` passes `with_start=True`, and that asymmetry is CORRECT --
        investigated 2026-09-07 after a review suspected a post-`start()` loadout pick left the node
        "with a cleared ack and no schedule". Neither half holds, for reasons that live on the node:
        `engine.js` `_applyConfig()` keeps an armed/live phase and never touches `this.start`, so the
        schedule survives a config push; and the ack is cleared here on purpose (the node holds a new
        head it has not echoed -- calling it acked would be a lie) then restored by the node's own
        `ack_config` ~1.5 s later. Re-sending `start` would be a no-op anyway: `startAt()` returns
        `reason: 'noop'` for a repeat with the same seq and match_id.

        The config leg is a WHOLE-ROSTER re-push under a fresh `config_id` (`_fresh_head_repush`), not
        a lone `_push_config_to(p)`. One player's pick changes one player's head, but the id that
        PROVES a head is MC-wide, so it cannot move for one gun alone -- see that method for why
        moving it is not optional.

        ⚠ ARMED/LIVE: the config leg is skipped for a node that has already TAKEN this match's config,
        because the kit is locked once a match starts (`KIT_LOCKED`, A30). `assign` still goes -- it is
        roster and display, it never reaches the gun -- and every caller that could change what is
        COMPILED refuses before it gets here, so that skip is a backstop, not a silent drop. A node that
        has NOT taken the config still gets it, plus the same `start`: that is the hot join (E5, see
        `_took_this_config`). Pinned by `tests/test_mc_loadout_after_start.py`."""
        nid = p.get("node_id")
        if nid:
            self._send_assign(p)
        # `_repush_pending`: a `set_config` edit is about to re-push the WHOLE roster from
        # `_repush_lobby_config()`, so taking the config leg here too pushes every re-kitted gun twice.
        if self.lobby_pushed and not self._repush_pending:
            if not self.in_play():
                # Round-2 fix pass H (2026-09-12) is covered by this too, and for free: an UNBOUND
                # player has no socket to push to, but `self.bundles[pid]` is what a RECONNECTING phone
                # is handed (`_hydrate` ships the stored frames beside the current `config_id`), so
                # leaving it on the pre-edit compile is the stale-head defect in its other clothes.
                # `_repush_lobby_config` compiles for EVERY player and sends only to those with a
                # socket, which is exactly the invariant that pass wanted; Round-3 MERGE-2's ack drop
                # rides along, because `_push_config_to` retires the ack beside every recompile.
                self._fresh_head_repush()
            elif nid and not self._took_this_config(p):
                # THE HOT JOIN, and the one recompile that must KEEP the id: `start` has already gone
                # out naming this match's config and `engine.js startAt()` refuses a start for a config
                # it does not hold, so a fresh id here would lock the late phone out of the match it is
                # joining. Nor could it re-push the roster -- those guns are in play and would take the
                # F121 disarmed head (`_refuse_push_in_play`). The in-flight-ack window stays open on
                # this path alone, and narrowly: `_took_this_config` has just established that this node
                # has neither acked this head nor reported itself armed.
                #
                # Polish review #2 (2026-09-18): this hot join is exactly the mid-match moment F121
                # named -- an add/patch on a gun whose own hello carries an app `compatible()` cannot
                # vouch for. Withhold the config (and, below, the start) rather than arm a gun that
                # never turns spawn protection off.
                if not self._hot_join_withheld(p, nid):
                    self._push_config_to(p)
        if nid and with_start and self._m().head and not self._hot_join_withheld(p, nid):
            self.net.push(nid, "start", self._start_body())

    def _after_player_change(self, p: Player):
        """Never moves the phase (bench 2026-09-17): a claim on ARMORY used to jump the whole console
        to KIT, so a first gamertag moved the screen out from under the operator while a second claim
        (already on KIT) looked, by contrast, "stuck". Adding or editing a player is a roster edit, not
        a navigation event: the operator's own way to KIT is `POST /api/phase` (CONTINUE TO KIT)."""
        self._resend(p, with_start=True)
        self._validate()
        self._changed()

    def team(self, team_id: str | None) -> Team | None:
        return next((t for t in self.teams if t["team_id"] == team_id), None)

    def roster(self) -> list[dict]:
        return [{"player_id": p["player_id"], "player_num": p["player_num"], "display": p["display"],
                  "team_id": p["team_id"], "weapons": self._roster_weapons(p)}
                for p in self.players.values()]

    def _roster_weapons(self, p: Player) -> list[dict]:
        """S56 ("what hit me"): `p`'s `weapons[]` for the wire roster (`RosterWeapon`), slot order
        (list index == gun slot, same as `loadout.weapons`).

        `hir` comes from `self.bundles[pid]`'s own compiled `$WEAP` frame for that slot when MC holds
        one -- a perk such as Armour Piercing changes the magnitudes at compile time, so the
        catalogue's base numbers would be WRONG for that player -- and falls back to the catalogue's
        own `weap_frame` (`self.compiler.weapon_catalog()`, the same lookup `patch_player` already
        uses) otherwise: no bundle yet (before the first compile), or a fake compiler in a test whose
        template frame carries no real numbers. A player with no loadout at all gets `weapons: []`."""
        weapons = (p.get("loadout") or {}).get("weapons") or []
        if not weapons:
            return []
        head = (self.bundles.get(p["player_id"]) or {}).get("head") or []
        weap_by_slot: dict[int, str] = {}
        for frame in head:
            if isinstance(frame, str) and frame.startswith("$WEAP,"):
                parts = frame.split(",")
                try:
                    slot = int(parts[1])
                except (IndexError, ValueError):
                    continue
                weap_by_slot[slot] = frame
        catalog_by_id = {w["weapon_id"]: w for w in self.compiler.weapon_catalog()}
        out: list[dict] = []
        for slot, sel in enumerate(weapons):
            weapon_id = sel.get("weapon_id")
            if not weapon_id:
                continue
            frame = weap_by_slot.get(slot)
            if frame is None:
                row = catalog_by_id.get(weapon_id)
                frame = row.get("weap_frame") if row else None
                # F315: with no bundle yet, a weapon the match's PINNED plan moved (`--distinct-weapon-cells`)
                # still reports the cell its frame will carry. Read the pin, never derive one: `_hit_plan()`
                # pins only once the lobby is pushed, and a roster read must not pin it early.
                cell = self._pinned_hit_plan.cell_for(weapon_id) if self._pinned_hit_plan is not None else None
                if isinstance(frame, str) and cell is not None:
                    frame = _compile.Compiler._rekey(frame, cell)
            hir = _compile.hir_from_weap(frame) if isinstance(frame, str) else []
            # F315: the cell each magnitude rides, from the same frame as `hir` (so the two never disagree).
            cells = _compile.cells_from_weap(frame) if isinstance(frame, str) else []
            out.append({"weapon_id": weapon_id, "hir": hir, "cells": cells})
        return out

    def set_ready(self, pid: str, ready: bool, host_override: bool = False) -> Player:
        p = self.players[pid]
        nid = p.get("node_id")
        if ready and not host_override:
            nv = self.nodes.get(nid or "", {})
            if not nv.get("synced"):
                raise ValueError("node clock not synced — cannot ready")
        self._on_ready(pid, ready)                     # A10 §4.4: ends the try-out; all-ready advances
        self._changed()
        return p

    def ready_all(self) -> dict:
        """Bench 2026-09-17: the operator's roster-wide READY control.

        `push_config` and `_repush_lobby_config` retire acks while preserving READY. A roster that
        has not readied up can use this control instead of tapping each `HOST OVERRIDE`
        (`set_ready(..., host_override=True)`) one player at a time. It does what HOST OVERRIDE does, for every
        rostered, non-standby player at once (`self.players` never holds a benched record -- those
        live in `self.standby`).

        LOBBY only: readying up before a config exists, or after the match has gone live, is not
        this control's job. It never re-compiles, never touches `self.acks` and never opens the gun
        config proofs -- `set_ready` only ever flips `p["ready"]`, so arming still refuses on a stale
        ack, an echo mismatch or a missing config exactly as it does today.

        Each newly-readied player gets a fresh `assign` (`_send_assign`, no config leg) -- the same
        wire field `PATCH .../ready` already documents (API.md) and the phone already receives on
        every ordinary roster edit -- so the HUD picks up the green READY state MC just gave it, not
        only the console's own count."""
        if self.phase != "lobby":
            # Integration pass 2026-09-23: the operator is standing on the LOBBY tab when this fires, so naming the tab
            # says nothing. Name the phase MC is really in and the button that moves it on.
            step = "press NEXT MATCH first" if self.phase == "recap" else "load a game and send it to the phones first"
            raise ValueError(f"mark all ready needs the lobby, and MC is at {self.phase.upper()}: {step}")
        readied: list[str] = []
        for pid, p in self.players.items():
            if not p.get("ready"):
                self._on_ready(pid, True)
                readied.append(pid)
                self._send_assign(p)
        self._changed()
        return {"ok": True, "readied": readied}

    # ---------- config ----------
    def modes(self) -> list[ModeInfo]:
        # A18: `params` = the engine's own schema rows, so the Designer can render a mode's controls without a
        # second list of knobs living in the UI (the same rule `station_source` follows).
        rows: list[ModeInfo] = []
        for m in MODES:
            row: ModeInfo = {"mode": m["mode"], "name": m["name"], "abbr": m["abbr"],
                             "desc": m["desc"], "brief": m["brief"], "teams_text": m["teams_text"],
                             "win_text": m["win_text"], "respawn_text": m["respawn_text"],
                             "mvp": m["mvp"],
                             "defaults": default_config(m["mode"]),
                             "params": _params_schema_json(m["mode"])}
            if mi := m.get("match_items"):
                row["match_items"] = mi
            rows.append(row)
        return rows

    _CONFIG_KEYS = _config_merge.CONFIG_KEYS

    def attach_pieces(self, store: "PieceStore") -> None:
        """F411 M1 (polish round 1): `__main__`/`api.py` call this instead of writing `self.pieces`
        directly, because attaching the real store is also the first chance to check the RESTORED (or
        bare-default) `game_pick` against it -- `pieces.json` is a separate file from `session.json`,
        so a snapshot's pick can name a piece the shelf no longer has, or one that turned `post_mvp`
        since. Replace any such id with that kind's own first builtin, the SAME grace `resolve_pieces_
        with_fallback`/`resolve_pieces_mixed` give a stale id elsewhere -- a session must never sit on
        a pick `POST /api/play/pick` itself would refuse to resolve.

        Low (round 2): finishes with `_sync_game_pick_from_config()` -- the reconciliation above only
        catches an id that no longer RESOLVES; a restored `game_pick` whose (valid) mode piece simply
        disagrees with the restored `self.config["mode"]` needs the SAME truthful-to-the-config sync
        `set_config` runs on every edit, or PLAY shows a mode/match the config does not."""
        self.pieces = store
        from .pieces import BUILTIN_IDS
        for kind in self.game_pick["pieces"]:
            pid = self.game_pick["pieces"].get(kind)
            ok = False
            if pid:
                try:
                    piece = store.get(pid)
                    # MEDIUM (brx1 review of 83510f43): `_usable` also refuses `invalid` (HIGH 1) -- a
                    # bare kind/post_mvp check here left a RESTORED pick free to sit on a piece a fresh
                    # `POST /api/play/pick` would itself refuse to resolve, the exact thing this
                    # method's own docstring says never happens.
                    ok = _gamepick._usable(cast(PieceKind, kind), piece)
                except Exception:
                    ok = False
            if not ok and kind in BUILTIN_IDS:
                self.game_pick["pieces"][kind] = BUILTIN_IDS[kind]
        self._sync_game_pick_from_config()

    def _compose_precheck(self, patch: dict) -> dict:
        """F411: does this GAMES pick compose a config `_validate()` accepts, WITHOUT leaving any
        session state changed? `POST /api/play/pick`'s own contract ("a pick with ok: false changes
        nothing") needs the answer before `set_config` commits it. Judges `_candidate_config()`, the very
        config `set_config` commits (mc.md #1: it used to be a second copy of the base selection, carry-over
        and merge), then runs the SAME `_validate()` `set_config` would.

        M2 (polish round 1): "the same `_validate()`" means matching set_config's WHOLE pipeline, not
        just its final call -- a mode change reteams the roster first (F82/F97's checks read
        `player.team_id`) and a `loadout_policy` change re-fits every player's loadout before
        `compile.validate()` ever sees it (`_validate`'s own `compile.validate()` sees COMPILED
        loadouts, not the rules that produced them). Both run for real against the CANDIDATE
        config/teams, which `set_config` commits and this restores straight after:
          * `_reteam_for_config` has no network side effect -- safe to run for real, then undo.
          * `apply_policy()` does (`_resend`, `tryout` teardown) -- so its PURE half (`_policy.apply`)
            runs into a throwaway roster instead, never touching a real player or a real gun.
        `_validate` also refreshes `config_errors`/`config_warnings` as a side effect -- M-a (polish
        round 2): those are session state too, and a REFUSED pick or piece edit must leave no
        candidate's errors sitting on the live session (a `GET /api/state` right after would otherwise
        show the rejected candidate's complaints, not the real config's, until something else happened
        to `_validate()` again). Saved and restored here alongside the config/teams/team_ids."""
        mode = patch.get("mode", self.config["mode"])
        try:
            cfg = self._candidate_config(patch, mode)   # mc.md #1: the very config `set_config` would commit
        except ValueError as e:
            return {"ok": False, "errors": [str(e)]}
        saved_config = self.config
        saved_teams = list(self.teams)
        prev_teams = list(self.teams)                              # captured BEFORE the swap, as set_config does
        saved_team_ids = {pid: p.get("team_id") for pid, p in self.players.items()}
        saved_config_errors = list(self.config_errors)
        saved_config_warnings = list(self.config_warnings)
        self.config = cfg
        self.teams = list(cfg["teams"])
        try:
            self._reteam_for_config(prev_teams)
            weapons, perks = self._catalog_rows()
            lp = self.loadout_pool()
            pol = self.policy()
            roster = [cast(Player, {**p, "loadout": _policy.apply(pol, lp, p.get("loadout") or {"weapons": []}, weapons, perks)})
                     for p in self.players.values()]
            return self._validate(roster)
        finally:
            self.config = saved_config
            self.teams = saved_teams
            self.config_errors = saved_config_errors
            self.config_warnings = saved_config_warnings
            for pid, tid in saved_team_ids.items():
                if pid in self.players:
                    self.players[pid]["team_id"] = tid

    def _reteam_for_config(self, prev_teams: list[Team]) -> None:
        """FIELD-1 (round-3 fix pass, 2026-09-13). Carry the operator's SPLIT across a mode pick.

        The old rule was one line — anyone whose team the new config does not declare landed on
        `teams[0]` — which is how a TDM(blue/yellow) roster switched to KOTH(blue/green) or
        INFECTION(blue/red) arrived entirely on BLUE. With `one_team_fault()` refusing that push
        unforceably (and `force` deliberately not opening it), every cross-family mode pick became
        "re-drag half the field"; `webapp/mc/test/e2e/koth.mjs` grew a `rebalance()` helper to get
        past it, which is the symptom, not the fix.

        Three deterministic steps, in order:
          1. **By INDEX.** A player on the old `teams[i]` lands on the new `teams[i]` when it exists,
             so yellow -> green and the two sides the operator built stay two sides.
          2. **Least-count fill** for anyone whose old index the new config does not have (and for any
             otherwise-invalid `team_id`), stable by `player_num` — the same alternating fill
             `add_player` uses, so one rule decides where an unplaced player goes.
          0. **A same-count colour change recolours by index and moves nobody** (Tony, 2026-09-27):
             every player on the old `teams[i]` takes the new `teams[i]`, so a deliberate 1-v-3 stays 1-v-3.
          3. **Rebalance to a spread <= 1 whenever the team COUNT changed** (Tony, 2026-09-27; it first
             fired on any change of the declared set, count or colours: an explicit `{"teams": [...]}` PUT or
             a mode switch to a set of a different size) --
             Tony's decision (brx1 review of acfe6c69): the OLD rule only rebalanced on
             `one_team_fault()` (everyone crammed onto ONE team), so a 2-team 4/4 roster growing a
             third team gave 4/4/0 -- every existing player's team was ALREADY legal in the bigger
             set, so step 1 left them exactly where they were, and nobody was on only one side for
             `one_team_fault()` to catch. An edit that leaves the team set ALONE never rebalances --
             an operator's own uneven split (1-v-3) is deliberate and must still be allowed to play
             (`test_round2_b_a_one_team_roster_is_refused_...`); `one_team_fault()` stays as a second,
             narrower trigger for the (rarer) case where an unrelated edit's own index remap happens
             to strand everyone on one side of an UNCHANGED team set.

        Nobody is ever reordered inside a team, and a switch that changes nothing changes nothing."""
        new_ids = [t["team_id"] for t in self.teams]
        legal = set(new_ids)
        by_old_index = {t["team_id"]: i for i, t in enumerate(prev_teams)}
        set_changed = {t["team_id"] for t in prev_teams} != legal
        count_changed = len(prev_teams) != len(new_ids)
        # Tony 2026-09-27: a same-count colour change RECOLOURS by index and moves nobody, so a deliberate
        # 1-v-3 on red/blue stays 1-v-3 on red/purple (or blue/purple). Every player on the old teams[i] takes
        # the new teams[i], even one whose old colour is still legal: leaving that player put would merge two
        # sides into one colour.
        recolour = set_changed and not count_changed
        unplaced: list[Player] = []
        for p in sorted(self.players.values(), key=lambda q: q["player_num"]):
            tid = p.get("team_id")
            i = by_old_index.get(tid or "")
            if recolour and i is not None:
                p["team_id"] = new_ids[i]
                continue
            if tid in legal:
                continue
            if i is not None and i < len(new_ids):
                p["team_id"] = new_ids[i]
            else:
                unplaced.append(p)
        for p in unplaced:
            p["team_id"] = self._least_count_team()
        if count_changed or self.one_team_fault():
            self._rebalance_sides()

    def _least_count_team(self) -> str | None:
        """The emptiest declared team, ties broken by config order — `add_player`'s alternating fill."""
        if not self.teams:
            return None
        counts = {t["team_id"]: 0 for t in self.teams}
        for q in self.players.values():
            if (t := q.get("team_id")) in counts and t is not None:
                counts[t] += 1
        return min(counts, key=lambda k: (counts[k], list(counts).index(k)))

    def _rebalance_sides(self) -> None:
        """Even the roster out across the declared teams — FIELD-1 step 3. Reached from a true
        `one_team_fault()`, and (F413, 2026-09-27) whenever the team COUNT changed. A colour-only change
        recolours by index instead and moves nobody (Tony, 2026-09-27). Moves the HIGHEST `player_num` off the fullest team onto the emptiest,
        which is deterministic and leaves the low numbers (the operator's first picks) where they are.
        Stops at a spread of 1, so four players on one side come out 2/2 rather than the 3/1 that
        merely clears the gate. A config whose teams all share one `$TID` cannot be fixed by moving
        anyone, so the loop simply runs out and the gate refuses — correctly."""
        order = [t["team_id"] for t in self.teams]
        if len(order) < 2:
            return
        for _ in range(len(self.players) * len(order) + 1):
            counts = {tid: 0 for tid in order}
            for p in self.players.values():
                if (t := p.get("team_id")) in counts and t is not None:
                    counts[t] += 1
            fullest = max(order, key=lambda k: (counts[k], -order.index(k)))
            emptiest = min(order, key=lambda k: (counts[k], order.index(k)))
            if counts[fullest] - counts[emptiest] <= 1:
                return
            movers = [p for p in self.players.values() if p.get("team_id") == fullest]
            if not movers:
                return
            max(movers, key=lambda q: q["player_num"])["team_id"] = emptiest

    def _refuse_config_locked(self) -> None:
        """The exact phase gate `set_config` itself enforces (muster/build/kit/lobby only), pulled out
        so a route that runs a `_compose_precheck` before touching anything (PICK, FAVOURITES LOAD, a
        picked piece's PUT) can refuse an armed/live request BEFORE that precheck work, not only before
        the real `set_config` call at the end (polish round 1, a Low: the precheck is otherwise wasted
        work on a request that was always going to be refused). Idempotent with `set_config`'s own call:
        `_roll_forward_from_recap` is a no-op once `self.phase` has left `recap`."""
        # The match is OVER: any config edit is the operator starting the next one. Tony, 2026-08-26:
        # "i get an error bc match in progress, but MC knows its over". Tony, 2026-09-16, on the
        # mode-only rule that followed: "why? just make a new one". Every edit rolls forward now.
        self._roll_forward_from_recap()
        if self.phase not in ROSTER_PHASES:
            raise ValueError("cannot change config after the match has started")

    def _candidate_config(self, patch: dict, mode: str) -> GameConfig:
        """mc.md #1 (review 2026-10-10): the config an edit leads to, before it is committed: the base (the mode's
        defaults on a mode change, else a copy of the live config), the venue carried across a mode change, the patch
        merged, and a broken policy repaired. `set_config` commits it; `_compose_precheck` judges exactly this config.
        Pure: it reads `self.config` and writes nothing. May raise `ValueError` (a bad patch, from `_merge_config`).
        The console mock mirrors the venue carry-over (`webapp/mc/src/mock/backend.ts` `putConfig`)."""
        cfg = default_config(mode) if mode != self.config["mode"] else copy.deepcopy(self.config)
        if mode != self.config["mode"]:
            # A31/A4.8: the VENUE is a fact about the site, not about the game. `default_config()` knows
            # the mode's defaults and nothing about where you are standing, so picking a new mode used to
            # reset the venue keys to `outdoor`/day/partial. The UI re-sent `environment` and `night` in
            # the same patch and hid two thirds of it; `coverage` it did not, so a full-coverage site
            # silently became partial and the A31 verify-at-MC warning appeared out of nowhere. Anything
            # the patch itself names still wins -- this only fills what the swap would have dropped.
            # Written key by key rather than through a loop variable: `cfg` is a `GameConfig` and the
            # three carried keys do not share a value type. The `in self.config` guards are kept: a
            # RESTORED snapshot's config is taken verbatim (`restore_snapshot`), so it is the one config
            # in MC that can be missing a key the type says is required.
            if "environment" not in patch and "environment" in self.config:
                cfg["environment"] = self.config["environment"]
            if "night" not in patch and "night" in self.config:
                cfg["night"] = self.config["night"]
            # K8 (polish round 2): the host sets the volume for the site, like the venue, so a mode switch
            # keeps it; the game editor already carried it, and the two now agree.
            if "volume" not in patch and (vol := self.config.get("volume")) is not None:
                cfg["volume"] = vol
            if "coverage" not in patch and (cov := self.config.get("coverage")) is not None:
                cfg["coverage"] = cov
            # F559: the hill tuning belongs to the field's hill phones, so a switch into KOTH keeps it.
            if "hill" not in patch and (hill := self.config.get("hill")) is not None:
                cfg["hill"] = hill
        cfg = self._merge_config(cfg, patch, mode)
        # F146 round 2: `_merge_config` normalises a policy the PATCH names, and nothing else. A config
        # already holding a broken rule (a fixture, a restored file from another build) survived a PUT
        # of an unrelated key untouched. This is a write (`set_config` gives it a fresh `config_id`), so it is the
        # right place to repair it — `policy()` is a read and must not.
        _pol = cfg.get("loadout_policy") or _policy.default_policy(mode)
        if not _policy.admits_weapons(_pol.get("primary") or _policy.default_policy(mode)["primary"]):
            cfg["loadout_policy"] = _policy.normalize(cfg.get("loadout_policy"), mode)
        return cfg

    def set_config(self, patch: dict) -> dict:
        if not isinstance(patch, dict):
            raise ValueError("config must be an object")
        self._refuse_config_locked()
        mode = patch.get("mode", self.config["mode"])
        if not isinstance(mode, str) or mode not in {m["mode"] for m in MODES}:
            raise ValueError(f"unknown mode {mode!r}")
        if set(patch) - {"environment", "night", "config_id"}:     # a VENUE-only PUT must not eat the reset notice
            self._policy_notice = None

        cfg = self._candidate_config(patch, mode)
        cfg["config_id"] = uuid.uuid4().hex[:8]
        prev_teams = list(self.teams)
        self.config = cfg
        self.teams = list(cfg["teams"])
        self._reteam_for_config(prev_teams)
        if self.phase == "muster":
            self._set_phase("build")
        repush = self.lobby_pushed
        if repush:
            # ONE edit is ONE push. `apply_policy()` below re-kits every player the new ruleset moved and
            # `_resend`s them; with `lobby_pushed` still True that took the config leg -- a full compile
            # and push per re-kitted gun, immediately followed by `_repush_lobby_config()` doing the whole
            # roster AGAIN (measured: 2 `config` frames to one node for one preset edit, round-1 polish
            # review 2026-09-12). Worse, that first push compiled against the PREVIOUS `_pinned_hit_plan`,
            # so the two pushes could disagree about the shared hit-audio plan and a gun re-armed from the
            # earlier one has no row for a rekeyed cell (A17). The plan is cleared here, BEFORE anything
            # recompiles, and the flag stands `_resend` down until the single re-push below.
            self._pinned_hit_plan = None
            self._repush_pending = True
        try:
            self.apply_policy()                              # §3.3: every loadout obeys the (new) ruleset
            res = self._validate()
        finally:
            self._repush_pending = False
        # SAVE AND LOAD: a game that has been ANNOUNCED is re-announced on every edit, so the phones'
        # briefing never describes a game nobody is playing. Independent of the frames re-push below:
        # after a real LOBBY push both happen; before one, only this does.
        # F402: an edit that leaves a LOADED koth game without its hill (the mode switched to koth, the source
        # moved off phone) must not raise half-way through this edit; the game simply stops being loaded, and
        # LOAD shows the red block until the host assigns a hill.
        hill_fault = self.station_registry.koth_hill_fault() if self.game_loaded else None
        if hill_fault:
            self.game_loaded = False
        if self.game_loaded and res["ok"]:
            self.load_game()
        if repush and hill_fault:
            self.lobby_pushed = False
            self.acks = {}
            self.station_registry.arm_stations(relock=True)
        elif repush:
            # B1/B3 (2026-09-12): editing a LOADED game in KIT/LOBBY used to silently drop the push here
            # (`lobby_pushed=False`, acks cleared) and NEVER re-compile -- every gun kept the STALE head
            # (old $TID/mode/health/weapons) with nothing on screen saying so. A TDM whose teams, mode or
            # health the operator tweaked then played on the PREVIOUS frames: the guns' effective $TID
            # never moved, so combat resolved them as one team -- "they can't shoot each other" (the
            # field P0 this traces). Re-push instead, as long as the new config is VALID (an invalid one
            # cannot arm a gun -- fall back to the old drop and let the errors show). Never armed/live
            # here: `set_config` refuses a config change once the match has started (above).
            if res["ok"]:
                self._repush_lobby_config()
            else:
                self.lobby_pushed = False
                self.acks = {}
                self.station_registry.arm_stations(relock=True)   # F337 (d): no pushed game any more, so the LOAD lock goes too
        self._sync_game_pick_from_config()   # H2 (polish round 1): PLAY never shows a config KIT/LOBBY already moved past
        self._changed()
        return {"ok": res["ok"], "errors": res["errors"], "config": self.config}

    def _sync_game_pick_from_config(self) -> None:
        """H2 (polish round 1): every successful `set_config` -- including `PUT /api/config`'s inline
        KIT/LOBBY edits, not just `POST /api/play/pick` -- keeps `game_pick`'s MATCH fields and the
        picked MODE truthful to the config that is now live, so an operator edit on KIT is reflected
        back on PLAY instead of drifting silently out of sync. The other seven kinds' piece ids are
        LEFT ALONE: a KIT edit of health or a loadout rule is allowed to diverge from what PLAY shows
        picked (games-presets.md §3) -- only the mode and the four MATCH SETTINGS fields are config
        FACTS with exactly one truthful value, the others are still "whichever piece" until the
        operator picks a different one.

        No `PieceStore` lookup needed for the mode: `mode` is a kind BUILD can never create a piece
        for (`pieces.check_value` 403s it), so the picked mode piece is always one of the builtins
        named `builtin:mode:<mode>` -- recomputing that id from the config's own mode string is exact,
        with or without a store attached."""
        self.game_pick["match"] = _gamepick.match_from_config(self.config)
        if mode := self.config.get("mode"):
            self.game_pick["pieces"]["mode"] = f"builtin:mode:{mode}"

    def _repush_lobby_config(self) -> None:
        """B1/B3 (2026-09-12): a config / team / loadout edit made while the lobby is ALREADY pushed, in
        KIT or LOBBY, re-compiles and re-pushes every bound node's frames so no gun is left holding a
        STALE head. `lobby_pushed` stays TRUE -- the lobby is still the source of truth -- and `acks`
        reset to {} then re-collect as each node echoes the new head, so the operator's "pushed X/Y"
        counter drops to 0 and climbs back rather than the push vanishing silently.

        `_pinned_hit_plan` is cleared first so the shared hit-audio plan re-derives ONCE across the whole
        roster (exactly as a full `push_config` does): every gun must be recompiled against the same
        plan, or a rekeyed cell on one gun has no row on another and those hits drop in silence (A17).

        NOT reachable in armed/live: `set_config` refuses a config change there and `patch_player`
        refuses a team change there (both name RECALL), so a gun in play is never re-armed with the
        disarmed head behind the operator's back (`_refuse_push_in_play` / `_push_config_to`)."""
        self._pinned_hit_plan = None
        self.acks = {}
        if self.station_registry.hill_may_advertise_on(self._game_byte()):
            self._bump_game_no()   # F535: a re-push keeps its game number, except past a stood-down hill's byte
        # Round-2 fix pass H (2026-09-12): EVERY player, not just the bound ones. `_push_config_to`
        # writes `self.bundles[pid]` before it looks for a socket, which is exactly why `push_config`
        # loops over the whole roster -- an unbound player (phone not up yet, or cleared by
        # `evict_node`, which drops `node_id` and the ack but KEEPS the bundle) used to be skipped here
        # and kept the PRE-EDIT frames. Their next hello then found the id already in `bundles`
        # (`_hydrate`), so the welcome shipped the NEW `config_id` beside the OLD frames: `engine.js`
        # `startAt` passes on the id it holds and the gun arms on the stale $TID/$GSET, while the board
        # reads pushed. Compiling for all and SENDING only to those with a socket is the invariant.
        #
        # S56: compile EVERY player first, THEN send. `roster()` (embedded in each `config` push)
        # reads OTHER players' `self.bundles` for their `hir` magnitudes, so one loop that compiled
        # and sent together could push an early player a roster naming a LATER player's new weapon_id
        # beside that player's OLD, not-yet-recompiled hir numbers.
        for p in self.players.values():
            self._compile_and_store(p)
        for p in self.players.values():
            self._send_config_to(p)
        # Round-2 fix pass J: the same A13.5 re-arm `push_config` does. Without it a team or
        # `station_source` edit left every assigned station on the PRE-EDIT allow-list.
        self.lobby_pushed = True
        self.station_registry.reset_for_load()  # A58: a LOAD push locks the stations again
        self.station_registry.arm_stations()

    def _fresh_head_repush(self) -> None:
        """A NEW HEAD FOR THE WHOLE ROSTER, under a fresh `config_id`. One operation, never two.

        The `config_id` is what a gun's ack NAMES, and MC has exactly one of them. So a head that
        changes must change the id or the change cannot be PROVEN -- and an id that changes must reach
        every gun, or the rest of the roster is instantly holding a head MC calls stale and
        `_refuse_stale_ack` blocks the whistle with no cure the operator was ever offered. Those two
        facts are why the mint and the roster-wide re-push cannot be separated.

        `push_config`'s re-push branch has minted and re-pushed together since F6. `_push_config_to` on
        its own did NEITHER: a per-player recompile after the lobby push -- a loadout pick, a re-team --
        popped that player's ack and wrote a fresh head to their gun under the OLD id. The ack already
        in flight for the head it had just replaced then landed carrying that same id, satisfied
        `_ack_is_current`, and the board certified the gun as holding the new team and weapons while it
        was in fact still running the pre-edit ones. That is precisely the failure A36 exists to catch,
        reached through the per-player door instead of the operator's.
        """
        self.config["config_id"] = uuid.uuid4().hex[:8]
        self._repush_lobby_config()

    def sanitize_config(self, raw: dict) -> GameConfig:
        """A10 §8: the PUT /api/config validator as a pure function — a stored preset config is rebuilt from the
        mode's defaults + every known key of `raw` (unknown keys dropped, bad values raise ValueError). No session
        state is touched. `config_id` is stripped (assigned fresh on apply)."""
        if not isinstance(raw, dict):
            raise ValueError("config must be an object")
        mode = raw.get("mode", "tdm")
        if not isinstance(mode, str) or mode not in {m["mode"] for m in MODES}:
            raise ValueError(f"unknown mode {mode!r}")
        if "teams" in raw:
            raw = {**raw, "teams": _migrate_green_team_rows(raw["teams"])}   # F423/F432: a pre-migration preset/saved game
        cfg = self._merge_config(default_config(mode), raw, mode)
        cfg.pop("config_id", None)
        cfg.pop("vip_player_id", None)       # A19: a saved game names no person; the VIP is picked per session
        return cfg

    def _merge_config(self, cfg: GameConfig, patch: dict, mode: str) -> GameConfig:
        return _config_merge.merge_config(cfg, patch, mode, default_config)

    def _validate(self, roster: list[Player] | None = None) -> dict:
        """`roster` defaults to the REAL live roster; `_compose_precheck` (M2, polish round 1) passes a
        throwaway one whose loadouts have already been re-fit to a CANDIDATE policy, so a precheck sees
        the same compiled loadouts `set_config`'s own `apply_policy()` -> `_validate()` pipeline would,
        without touching a real player or sending a single frame."""
        if roster is None:
            roster = list(self.players.values())
        try:
            # A28.4: the DERIVED coverage rides on every validation (and so on the lobby push, which
            # calls this). `venue_coverage` — the assertion that would lift `time_limit_s` — is
            # deliberately NOT passed: nothing sets it today (compile.validate's docstring).
            res = self.compiler.validate(self.config, roster, {"coverage": self.coverage()["level"]})
        except Exception as e:  # a broken compiler must not take MC down
            res = {"ok": False, "errors": [f"validate failed: {e}"]}
        self.config_errors = list(res.get("errors", []))
        # F146 (field 2026-09-12): a loadout policy whose filters leave NO legal primary is refused
        # HERE, where the pool is known — `compile.validate()` sees compiled loadouts, never the rules
        # that produced them. Until now the emptiness was resolved silently by `_policy.apply()`, which
        # falls through to whatever the player already held, and the operator's only clue was
        # "2 LOADOUTS RESET BY PISTOLS ONLY" (a warning) followed by a hard weapon error they could not
        # act on. A ruleset that excludes every weapon is the operator's mistake to fix, and this is the
        # sentence that tells them which control to touch.
        try:
            bad = [r for r in (self._pool_refusal("primary"), self._pool_refusal("secondary")) if r]   # F594: both slots
            if bad:
                self.config_errors.extend(bad)
                # Mutated in place, never rebound: `res` carries the compiler's shape and a fresh
                # `dict(res, ...)` widened it enough to break the `warnings` read two lines down.
                res["ok"] = False
                res["errors"] = list(self.config_errors)
        except Exception:          # a broken pool must not take the validation down
            import logging; logging.getLogger("brx.mc").exception("loadout pool check failed")
        self.config_warnings = list(res.get("warnings", []))
        self.config_warnings.extend(self.station_registry.station_warnings())
        self.config_warnings.extend(self.station_registry.station_sync_warnings())   # F401
        if notice := self._unplayable_primary_notice():
            self.config_warnings.append(notice)          # round-3 MERGE-4: never a silent re-fit
        if self._policy_notice:
            self.config_warnings.append(self._policy_notice)     # A10: the host sees the overwrite
        # Low (brx1 review of acfe6c69, F415): a hold target at or past the time limit can never fire --
        # the clock always ends the match first, and `game_brief()`'s own "FIRST TO HOLD ... WINS" copy
        # would be a promise the config cannot keep. A config error would refuse the pick outright; this
        # is playable (the clock still ends it, exactly as a mode with no target does), so it is a
        # warning, not a 400.
        # F572 (Tony 2026-10-18, "It should add both hills"): the target counts the time summed across hills, so n
        # assigned hills can bank n times the time limit, and only a target at or past that can never fire.
        scoring = self.config.get("scoring") or {}
        hts, tl = scoring.get("hold_target_s"), self.config.get("time_limit_s")
        hills = max(1, sum(1 for _nid, a in self.station_registry.assignments() if a.get("kind") == "control"))
        if isinstance(hts, int) and not isinstance(hts, bool) and isinstance(tl, int) and not isinstance(tl, bool) and hts >= tl * hills:
            def _mmss(s: int) -> str:
                return f"{s // 60}:{s % 60:02d}"
            limit = f"THE TIME LIMIT ({_mmss(tl)})" if hills == 1 else f"THE TIME LIMIT ({_mmss(tl)}) TIMES {hills} HILLS"
            # Domination counts the target in hill points (one owned-hill second each), so it says points, not a time
            target = f"SCORE TARGET ({hts} POINTS)" if self.config.get("mode") in OWNERSHIP_SCORED_MODES else f"HOLD TARGET ({_mmss(hts)})"
            self.config_warnings.append(
                f"SETUP: THE {target} IS AT OR PAST {limit}: THE MATCH WILL "
                "ALWAYS END ON THE CLOCK, NEVER THE TARGET. LOWER THE TARGET OR RAISE THE TIME LIMIT")
        return res

    # ---------- utility stations (A13.5 / F104) ----------
    def _game_byte(self) -> int:
        """The advert `game` byte: 1..255, never 0 (0 = "any game", the v1 no-scoping value)."""
        return ((self.game_no - 1) % 255) + 1

    def _next_game_no(self) -> None:
        """Called by `push_config`: if a match has STARTED on the current number, this push is a new match.
        Bumping here rather than at start means a station armed at muster carries the right number before
        the whistle, and a station that missed the muster (out of Wi-Fi) gets it on its next hello."""
        if self._game_no_started or self.station_registry.hill_may_advertise_on(self._game_byte()):
            self._bump_game_no()

    def _bump_game_no(self) -> None:
        """A new game byte. F535: also when no match ran, if a hill MC armed earlier may still advertise on the current byte:
        every phone filters station adverts by byte, so a new one is what makes them drop it."""
        self.game_no += 1
        # Codex review: the byte wraps at 255, so one step can land on another byte a hill was armed on. Step past
        # every such byte in a mode with no hill; bounded, because only 255 bytes exist.
        for _ in range(254):
            if not self.station_registry.hill_may_advertise_on(self._game_byte()):
                break
            self.game_no += 1
        self._game_no_started = False
        # F401: this new game byte is what resets an unsynced station's tally, so its result is gone and
        # "BRING IT INTO WI-FI BEFORE YOU LOAD" is no longer true. Stop asking.
        self._sync_pending = {}

    def _station_ids(self) -> list[StationRef]:
        return self.station_registry.station_ids()

    # ---------- powerups (A56 / S58, docs/spec/powerups.md) ----------
    def powerups_view(self) -> PowerupsView:
        """`GET /api/powerups`: the flag and the item presets, expanded from `powerups.py`'s defaults."""
        return _pu.presets_view(self.powerups_enabled, self.compiler.catalog)

    def _powerup_slots(self) -> list[PowerupSlot]:
        return self.station_registry.powerup_slots()

    def _compile_config(self) -> GameConfig:
        """The config `compile()` reads: the operator's, plus the pickup weapons MC armed (A56)."""
        slots = self.station_registry.powerup_slots()
        return cast(GameConfig, {**self.config, "powerups": slots}) if slots else self.config

    # The ledger reads match and clock state here until candidate 1 moves those services to the match object.
    def powerup_enabled(self) -> bool:
        return self.powerups_enabled

    def powerup_context(self) -> tuple[str, int] | None:
        if not self.powerups_enabled:
            return None
        head = self._m().head
        if not head or not self.in_play():
            return None
        return head["match_id"], int(head["go_live_t"])

    def powerup_active_match(self) -> str | None:
        return self.current_match_id() if self.in_play() else None

    def powerup_pickup_time(self, src: str, raw: int, t_recv: int, seq: int | None, live: bool) -> tuple[str | None, bool]:
        self._note_mc_clock()     # F485: sample MC's clock before a phone fact's verdict
        verdict = self.clock_watch.verdict(src, raw, t_recv, seq) if src else None
        if not src or verdict is not None:
            return verdict, False
        return None, self.clock_watch.pending(src) or (live and self.clock_watch.behind(src, raw, t_recv))

    def powerup_t_match(self, now: int) -> int:
        return self._operator_t_match(now)

    def powerup_game_byte(self) -> int:
        return self._game_byte()

    def powerup_feed(self, entry: dict) -> None:
        self._on_feed(cast(FeedEntry, entry))

    def powerup_edit_feed(self, rec: PowerupRow | dict, old: str | None, fid: int | None,
                          new: str, station_id: object) -> None:
        edited = None
        for e in self.feed:     # the row of THIS spawn, by id; text (newest first) only for a row from an old snapshot
            if e.get("tag") != "POWERUP":
                continue
            if fid is not None and e.get("id") == fid or fid is None and (
                    e.get("text") == old if old else " TOOK " in e.get("text", "") and e["text"].endswith(f" · STATION #{station_id}")):
                e["text"], edited = new, e
                break
        if edited is not None and isinstance(edited.get("id"), int):
            for cb in self._feed_edit_listeners:
                cb(edited)     # the console replaces its row by id (a row from an old snapshot has no id: no push)
        self._persist_dirty = True

    def reset_station(self, nid: str) -> dict:
        """`POST /api/stations/{node_id}/reset`: the console's operator reset, the same as the station's own."""
        if not self.station_registry.has(nid):
            raise KeyError(nid)
        if not self.powerups_enabled:
            raise ValueError(_pu.REFUSED_FLAG_OFF)
        if not self.in_play():
            raise ValueError(f"the match is {self.phase.upper()}: an item can be reset only while a match is armed or live")
        self.powerup_ledger.tick(self.now_ms())          # make sure this match's schedule exists
        if not self.powerup_ledger.has_station(nid):
            raise ValueError(f"{nid!r} is not a powerup station with an item in this match")
        self.powerup_ledger.reset_item(nid)
        return {"ok": True}

    def _wire_config(self) -> GameConfig:
        """The config a NODE receives: the operator's config plus `stations`, the allow-list of station ids MC
        armed for this game (contracts A13.1), and `game_byte`, the advert byte its stations carry this match.
        Never written into `self.config` -- it is derived, and the operator does not edit it."""
        ids = self.station_registry.station_ids()
        cfg = self._compile_config()
        if (cfg.get("respawn") or {}).get("type") == "scanner":
            assigned = [a for _nid, a in self.station_registry.assignments() if a.get("kind") == "respawn"]
            # F658 review: a player uses only a respawn station config.stations lists, so with none assigned every team
            # falls back to the timer (the setup warning still says so); a neutral station covers every team
            if not any(a.get("team") == STATION_TEAM_ANY for a in assigned):
                covered = {a.get("team") for a in assigned}
                auto = [int(t["tid"]) for t in (cfg.get("teams") or []) if isinstance(t.get("tid"), int) and t["tid"] not in covered]
                if auto:
                    cfg = {**cfg, "respawn_auto_teams": auto}
        # One game byte per match: the SAME number `_arm_station` sends as `station_config.game`, read at
        # send time on both paths, so a phone and a station can never scope one match by different bytes.
        # Tony 2026-11-07 (brx2's gate); A88: the phones relay each hill's own tally too
        own = {"own_change": True, "hill_tally": True} if cfg.get("mode") in OWNERSHIP_SCORED_MODES else {}
        return cast(GameConfig, {**cfg, **({"stations": ids} if ids else {}), "game_byte": self._game_byte(), **own})

    def _station_warnings(self) -> list[str]:
        return self.station_registry.station_warnings()

    # F402 wording, shared by the hard refusal and the console (mcp/tests/test_mc_alert_wording.py /
    # webapp/mc/src/alerts/server.ts SERVER_LINES both key on these exact heads).
    _KOTH_HILL_FAULT_NONE = StationRegistry._KOTH_HILL_FAULT_NONE
    _KOTH_HILL_FAULT_SOURCE = StationRegistry._KOTH_HILL_FAULT_SOURCE

    def _koth_hill_fault(self) -> str | None:
        return self.station_registry.koth_hill_fault()

    def _refuse_koth_hill(self) -> None:
        """Deliberately NOT bypassable by `force`, the same reason as `_refuse_push_in_play` /
        `_refuse_one_team`: this is a statement about what the field can physically do (nothing on it
        is the hill), not a readiness judgement the operator can see and accept instead."""
        if fault := self.station_registry.koth_hill_fault():
            raise ValueError(fault)

    def set_station(self, nid: str, a: dict) -> StationView:
        return self.station_registry.set_station(nid, a)

    def _station_departures_view(self) -> list[StationDeparture]:
        return self.station_registry.departures_view()

    def dismiss_departure(self, nid: str) -> bool:
        return self.station_registry.dismiss_departure(nid)

    def dismiss_armory_corrupt(self) -> bool:
        """O2: the operator's DISMISS on the corrupt-armory banner. False when there was nothing to dismiss
        (or the armory has no such flag: fakes). For a corrupt file this moves it aside (the only place that
        happens) and re-reads the now-fresh armory; a failed move raises and the warning stays."""
        if not self.dismiss_armory_corrupt_io():
            return False
        self.finish_armory_dismiss()
        return True

    def dismiss_armory_corrupt_io(self) -> bool:
        """The file half of DISMISS (it may wait on the inventory lock): safe to run in a worker thread. It touches
        only the armory, never Session state."""
        return self.armory.dismiss_corrupt()

    def finish_armory_dismiss(self, guns: dict[str, dict] | None = None) -> None:
        """The state half of DISMISS: run on the event loop, after `dismiss_armory_corrupt_io` returned True.
        `guns` is the fresh armory read in the worker thread (so the loop never waits on the inventory lock);
        without it (the sync path) this reads it here."""
        if guns is None:
            self._gun_index()
        else:
            self.guns = guns
        self._changed()

    def clear_station(self, nid: str) -> bool:
        return self.station_registry.clear_station(nid)

    def release_station(self, nid: str) -> bool:
        return self.station_registry.release_station(nid)

    def _brief_key(self) -> object:
        """The parts of the BRIEFING a station change can move: the PICKUPS line (F403) and, since F572, the WIN row,
        which says SUMMED ACROSS HILLS once two hills are assigned. `_after_station_change` re-sends on a change."""
        return (self._brief_pickups(), self.game_brief().get("win_text"))

    def _after_station_change(self, slots_before: list[PowerupSlot], brief_before: object = None) -> None:
        """Re-arm every station and re-push the players' allow-list -- or, when the pickup weapons moved (A56),
        a fresh head for the whole roster, because the spare slots are in the FRAMES, not only the config.
        Never in play: `_repush_stations_to_players` is lobby-only. `set_station`/`clear_station` refuse in
        play, but `release_station` does not: in play it drops the item's slot from `_powerup_slots()` at once,
        and the guns already armed keep the slot in their frames because nothing re-pushes a live gun here."""
        if brief_before is None or self._brief_key() != brief_before:   # F403 r2: only when the brief changed
            self._resend_brief_pickups()
        if self.station_registry.powerup_slots() != slots_before and self.lobby_pushed and not self.in_play():
            self._fresh_head_repush()              # re-arms the stations too
            return
        self.station_registry.arm_stations()
        self._repush_stations_to_players()

    def _resend_brief_pickups(self) -> None:
        """F403: a bound phone's BRIEFING carries `game_brief()["pickups"]`, delivered by `assign`. An item added,
        changed or cleared before the match re-sends `assign`, so the PICKUPS line never goes stale. Never in play."""
        if self.in_play():
            return
        for p in self.players.values():
            if p.get("node_id"):
                self._send_assign(p)

    def _refuse_station_change_in_play(self) -> None:
        """An assignment or clear is a `config` re-push to every player (below), and the phone's
        `_applyConfig` rewrites the gun head and sets `spawned = false` whatever the phase -- on a LIVE gun
        that silences every hit and death handler for the rest of the match (polish review 2026-09-11).
        So the ITEMS panel is a muster/lobby control: once a start is scheduled it is refused in the
        operator's voice rather than quietly re-arming the field."""
        if self.in_play():
            raise ValueError(f"the match is {self.phase.upper()}: a station cannot be assigned or cleared now "
                             "(every player would be re-armed mid-game). RECALL or END first, or wait for the recap")

    def _repush_stations_to_players(self) -> None:
        """After a lobby push the players already HOLD a `config.stations`; an assignment made after that
        (a re-id, a late station, a cleared one) must reach them or `engine.js _stationAllowed` keeps
        filtering on the old list and nobody can respawn or capture at the new id (review 2026-09-11).
        The bundle is NOT recompiled and the acks are NOT cleared -- the frames are unchanged, only the
        config's allow-list moved. LOBBY only: `lobby_pushed` stays True through armed and live, and a
        `config` to a live gun re-arms it (see `_refuse_station_change_in_play`)."""
        if not self.lobby_pushed or self.phase != "lobby":
            return
        cfg = self._wire_config()
        roster = self.roster()
        for p in self.players.values():
            nid, pid = p.get("node_id"), p["player_id"]
            if nid and pid in self.bundles:
                self.net.push(nid, "config", {"config": cfg, "frames": self.bundles[pid], "roster": roster})

    def _arm_station(self, nid: str, relock: bool = False) -> bool:
        return self.station_registry.arm_station(nid, relock)

    def unlock_stations(self) -> dict:
        return self.station_registry.unlock_stations()

    def arm_stations(self, relock: bool = False) -> dict:
        return self.station_registry.arm_stations(relock)

    def _station_view(self, nid: str) -> StationView:
        return self.station_registry.station_view(nid)

    def stations_view(self) -> list[StationView]:
        return self.station_registry.stations_view()

    def _scorer_recap(self, sc: Scorer, stations: list[RecapStationRow] | None = None) -> RecapView:
        """THE recap: the scorer's sheet plus the stations rows (A6). Every call site goes through here -- the
        late-fact re-store (`_restore_recap`) used to call `scorer.recap()` bare, so the first fact after END
        (the outbox flush, i.e. the normal case) silently dropped `stations` from `last_recap` and the DB row
        (polish review 2026-09-11).

        The scorer is PASSED, not read off `self`: all three callers already hold a non-None one, and
        naming it here is what makes that visible (there is no recap without a scorer).

        `stations` lets a caller pass FROZEN rows for a match that is no longer current (F206) --
        `self._recap_stations()` always reads the CURRENT stations, which is wrong once a later
        match has started."""
        recap = sc.recap(stations=stations if stations is not None else self._recap_stations())
        for row in recap.get("stations") or []:   # milestone round 3: heard only after the whistle, so its tally did not score
            if row.get("kind") == "control" and str(row.get("id")) in sc.station_unverified:
                row["unverified"] = True
        # F319: the match length, only once the whistle has a time; without one the console falls back
        # to its own clock arithmetic rather than show a length that keeps growing.
        if sc.end_t is not None and sc.go_live_t is not None and (self.phase == "recap" or sc.end_t <= self.now_ms()):
            recap["played_s"] = max(0, round((sc.end_t - sc.go_live_t) / 1000))   # rounded, as the console always did
        # F401: once the match has ended, say whether MC has heard each station's node SINCE the whistle
        # -- a HELD station can end a timed match on its own clock while out of Wi-Fi range, and MC only
        # gets its result once it is heard again (`settling()` is the same idea for players). Computed
        # LIVE off `self.nodes`, never frozen onto the row: the node may come back into range long after
        # `_finish` ran, even carrying a NEW assignment for the next match, and that reconnection is what
        # `synced` reports -- independent of whose count `heard`/`revives` still belong to.
        if sc.end_t is not None and self.now_ms() >= sc.end_t:   # `end_t` is a DEADLINE until it has passed
            end_t = sc.end_t
            for row in recap.get("stations") or []:
                row["synced"] = self.nodes.get(row["node_id"], {}).get("last_seen_ms", 0) >= end_t
        return recap

    # F596: the post-whistle receive ledger belongs to the match, never to a node's old status.
    def _sync_entry(self, nid: str) -> dict | None:
        match = self.match
        if self.phase != "recap" or match is None or match.scorer is None:
            return None
        if nid not in (match.whistle_base or {}):
            return None
        end = match.scorer.end_t or self.now_ms()
        return match.sync_nodes.setdefault(nid, {"changed_t": end,
                                                 "changed_mono": self.mono_ms() - max(0, self.now_ms() - end)})

    def _sync_idle_s(self, entry: dict, now: int) -> int:
        # Keep the age on MC's monotonic clock after the first view. Wall time can step backwards in WSL.
        mono = self.mono_ms()
        if "changed_mono" not in entry:
            entry["changed_mono"] = mono - max(0, now - entry["changed_t"])
        return max(0, (mono - entry["changed_mono"]) // 1000)

    def _sync_linked(self, nid: str) -> bool:
        rec = self.net.nodes.get(nid)
        return bool(rec is not None and getattr(rec, "ws", None) is not None
                    and not getattr(rec, "stale", False)
                    and not self.nodes.get(nid, {}).get("stale"))

    def _sync_stage(self, nid: str, entry: dict) -> str:
        if entry.get("received"):
            return "received"
        if not self._sync_linked(nid):
            return "unlinked"
        pending = entry.get("pending")
        if (pending == 0 and entry.get("status_t") is not None
                and entry.get("status_rev") == entry.get("event_rev", 0)):
            entry["received"] = True
            return "received"
        if isinstance(pending, int) and pending > 0:
            return "sending"
        # A late batch needs a fresh zero-pending status before its row is received again.
        # Until then the phone is sending, even if its last count was zero.
        event_rev = entry.get("event_rev", 0)
        if event_rev > 0 and entry.get("status_rev", -1) < event_rev:
            return "sending"
        return "linked"

    def _sync_update(self, nid: str, at: int) -> None:
        entry = self._sync_entry(nid)
        if entry is None:
            return
        stage = self._sync_stage(nid, entry)
        if stage != entry.get("stage"):
            if "stage" in entry:
                entry["changed_t"] = at
                entry["changed_mono"] = self.mono_ms()
            entry["stage"] = stage

    def _sync_owes(self, nid: str) -> bool:
        """A83 (brx4's end-to-end check): this node still owes facts for the match in hand, by its own count or a late
        batch with no fresh zero after it. MC withholds its `result` until they are in, so a late phone's first result is
        the one its own facts made: it shows RESULT PENDING, never a stale result and then RESULT UPDATED. A node that
        rejoins with an empty queue owes nothing and gets the result in its welcome as before."""
        entry = self._sync_entry(nid)
        if entry is None or entry.get("received"):
            return False
        # A phone that has not ended this match (its last beat still armed or live: it missed the END) has its end facts
        # to book, whatever its queue says now.
        if self.nodes.get(nid, {}).get("arm_state") in ("armed", "live"):
            return True
        pending = entry.get("pending")
        if isinstance(pending, int) and not isinstance(pending, bool) and pending > 0:
            return True
        # Any empty-queue claim (a hello or a status) after the last late batch clears what that batch owed.
        event_rev = entry.get("event_rev", 0)
        return event_rev > 0 and entry.get("zero_rev", -1) < event_rev

    def _sync_hello(self, nid: str, pending: object) -> None:
        entry = self._sync_entry(nid)
        if entry is None:
            return
        # A new socket starts with a fresh claim. A previous receipt survives a plain reconnect.
        old = entry.get("pending")
        entry.pop("status_t", None)
        entry.pop("status_rev", None)
        if _is_count(pending):
            entry["pending"] = pending
            if isinstance(pending, int) and pending > 0:
                entry["received"] = False
            elif pending == 0:
                entry["zero_rev"] = entry.get("event_rev", 0)
        else:
            entry.pop("pending", None)
        if entry.get("pending") != old:
            entry["changed_t"] = self.now_ms()
            entry["changed_mono"] = self.mono_ms()
        self._sync_update(nid, self.now_ms())

    def _sync_status(self, nid: str, pending: object, at: int, *, match_id: object = None,
                     arm_state: object = None, owed: bool | None = None) -> None:
        entry = self._sync_entry(nid)
        sc = self._m().scorer
        if entry is None or sc is None:
            return
        # A beat the phone sent before its own end (still "armed"/"live", or naming no match or another one) read its
        # outbox before the end facts were booked. Its count stands, but it is not a drained claim for this match.
        ended_here = match_id == sc.match_id and arm_state not in ("armed", "live")
        if owed is None:
            owed = self._sync_owes(nid)
        if _is_count(pending):
            if isinstance(pending, int) and pending > 0:
                entry["received"] = False
            if entry.get("pending") != pending:
                entry["changed_t"] = at
                entry["changed_mono"] = self.mono_ms()
            entry["pending"] = pending
            if pending == 0 and ended_here:
                entry["zero_rev"] = entry.get("event_rev", 0)
        if _is_count(pending) and ended_here:
            entry["status_t"] = at
            entry["status_rev"] = entry.get("event_rev", 0)
        else:
            entry.pop("status_t", None)
            entry.pop("status_rev", None)
        self._sync_update(nid, at)
        # The beat that drains a withheld node sends its result now: nothing else would (no late fact may follow).
        if (owed and self.match is not None and self.match.released and not self.match.release_pending
                and not self._sync_owes(nid)):
            self._restore_recap()   # F630: the recap as it stands now (it pushes, being released), not the stored copy

    def _sync_events(self, nid: str, events: list[Event], at: int) -> None:
        entry = self._sync_entry(nid)
        sc = self._m().scorer
        if entry is None or sc is None:
            return
        if any(ev.get("match_id") == sc.match_id for ev in events):
            entry["received"] = False
            entry["event_t"] = at
            entry["event_rev"] = entry.get("event_rev", 0) + 1
            self._sync_update(nid, at)

    def _recap_sync(self, winner: WinnerView | None, stations: list[RecapStationRow]) -> RecapSyncView:
        match = self.match
        if match is None or match.scorer is None:
            return {"rows": [], "pending": False, "finalised": False, "result_changed": False, "released_by": None}
        now = self.now_ms()
        unconfirmed = {r["player_id"] for r in (self._end_delivery_view() or {}).get("unconfirmed", [])}
        rows: list[RecapSyncRow] = []
        for nid, pid in (match.whistle_base or {}).items():
            p = (match.played or {}).get(pid)
            if p is None:
                continue
            entry = self._sync_entry(nid)
            if entry is None:
                continue
            self._sync_update(nid, now)
            stage = entry["stage"]
            idle = 0 if stage == "received" else self._sync_idle_s(entry, now)
            nv = self.nodes.get(nid, {})
            linked = self._sync_linked(nid)
            transport = None
            if linked:
                transport = ("backhaul" if nv.get("reach") == "backhaul" else
                             "cellular" if nv.get("transport") == "cellular" else
                             "wifi" if nv.get("transport") == "wifi" or nv.get("reach") == "lan" else None)
            row: RecapSyncRow = {"kind": "phone", "id": pid, "name": p["display"], "team_id": p.get("team_id"),
                   "stage": stage, "linked": linked, "transport": transport, "end_unconfirmed": pid in unconfirmed,
                   "idle_s": idle, "stuck": idle >= SYNC_STUCK_S and stage != "received"}
            if isinstance(entry.get("pending"), int) and entry["pending"] > 0:
                row["pending"] = entry["pending"]
            if (lost := self._node_loss(nv, "outbox")) > 0:
                row["lost"] = lost
            rows.append(row)
        for station in stations:
            if station["kind"] != "control":
                continue
            nid = station["node_id"]
            key = "station:" + nid
            end = match.scorer.end_t or now
            entry = match.sync_nodes.setdefault(key, {"changed_t": end,
                                                     "changed_mono": self.mono_ms() - max(0, now - end)})
            # A88: in Domination a hill is in once a phone relayed its final tally, whether or not the hill reached MC
            tallied = match.scorer._final_tally(str(station["id"])) is not None
            stage = ("received" if entry.get("status_received") or tallied else
                     "linked" if self._sync_linked(nid) else "unlinked")
            if entry.get("stage") != stage:
                if "stage" in entry:
                    entry["changed_t"] = now
                    entry["changed_mono"] = self.mono_ms()
                entry["stage"] = stage
            idle = 0 if stage == "received" else self._sync_idle_s(entry, now)
            label = f"{_STATION_KIND_LABEL.get(station['kind'], station['kind'].upper())} {station['id']}"
            row: RecapSyncRow = {"kind": "station", "id": str(station["id"]), "name": label, "team_id": None,
                                 "stage": stage, "transport": None, "end_unconfirmed": False,
                                 "idle_s": idle, "stuck": idle >= SYNC_STUCK_S and stage != "received"}
            rows.append(row)
        # Tony 2026-11-07: a held Domination result waits for the phones only (hills are not its score)
        pending = not match.released and any(
            row["stage"] != "received" for row in rows if not match.score_pending or row["kind"] == "phone")
        changed = False
        if not pending and match.final_winner is None and winner is not None:
            match.final_winner = copy.deepcopy(dict(winner))
            changed = True
        elif match.final_winner is not None and winner is not None and winner != match.final_winner:
            if not match.result_changed:
                match.result_changed = True
                changed = True
        if not pending:
            if not match.released:
                match.release_pending = True
                match.release_reason = "sync"
                changed = True
            match.released = True
            if match.scorer.match_id in self._ended:
                self._ended[match.scorer.match_id]["released"] = True
        if changed:
            self._persist_dirty = True
            self.persist_now()
        view: RecapSyncView = {"rows": rows, "pending": pending, "finalised": match.finalised,
                               "result_changed": match.result_changed,
                               "released_by": match.release_reason if match.released else None}
        if pending and match.release_due_mono is not None:
            view["release_in_s"] = max(0, -(-(match.release_due_mono - self.mono_ms()) // 1000))
        if match.score_pending:
            view["score_pending"] = True
        return view

    def _station_hold(self, nid: str) -> tuple[str, dict, int | None] | None:
        """F555: (site, hold_ms) of a control station's tally for THIS match, else None. Only the tally `_keep_tally` keyed
        to the station's current arming counts: its game must be this match's game byte and its id the assigned id, and
        the station must report that id. The raw report can still carry a previous game's beat (inside one heartbeat of
        an arming, or from a station silent since the last match), and a merge that keeps the maximum could never take
        it out again. A stood-down hill scores nothing (F535)."""
        reg = self.station_registry
        st = reg.stations.get(nid) or {}
        a = st.get("assigned")
        if not a or a.get("kind") != "control" or reg.stood_down(a):
            return None
        # The tally's key is the arming it was seeded under, and it survives a restart (`armed` does not). A newer arming
        # that has not reseeded the tally yet is a different game.
        armed, tally = st.get("armed"), st.get("tally") or {}
        if tally.get("key") != [self._game_byte(), "control", a["id"]]:
            return None
        if armed and (armed.get("game") != self._game_byte() or armed.get("id") != a["id"]):
            return None
        if (st.get("report") or {}).get("station_id") not in (None, a["id"]):
            return None
        hold = tally.get("hold_ms")
        seen = tally.get("at")   # milestone round 3: when MC last received this tally (a bare hello refreshes last_seen_ms)
        # Review 2026-11-06: an EMPTY hold heard in play (a hill nobody has captured yet) still goes to the scorer, as the
        # zero a report after the whistle is bounded against (`Scorer.station_possession`); `at` says a report wrote it
        if isinstance(hold, dict) and (hold or isinstance(seen, int)):
            return str(a["id"]), hold, seen if isinstance(seen, int) else None
        return None

    def _station_possession(self, nid: str, t_recv: int | None) -> None:
        """F555: hand a control station's own tally for this match to the scorer, the authority for its point. A LIVE beat
        passes its receipt time and may cross the hold target; the whistle and a late RECAP report pass None."""
        sc = self._m().scorer
        if sc is None or (t_recv is not None and self.phase != "live"):
            return
        if (got := self._station_hold(nid)) is not None:
            sc.station_possession(got[0], got[1], t_recv, seen_ms=got[2])

    def _recap_stations(self) -> list[RecapStationRow]:
        """Roadmap A6: a stations row for the recap sheet, one per ASSIGNED station, from its own
        self-authoritative heartbeat (utility.md §5c/§5d.6 -- a station answers to nobody mid-match, so
        this is the only place its count is ever seen). `heard` (True once at least one heartbeat has
        landed in `report`) is set on EVERY row regardless of kind -- a station of a kind with no count
        of its own (extraction/powerup/bomb) still needs to say "reported" vs "never heard from"
        (review 2026-09-11, Finding 1: the UI had nothing to render for those kinds and a silent station
        looked identical to a reporting one). `revives` for a respawn point, `hold_ms`/`owner` from
        `report.control` for a control point; a station never heard from reports what it can -- `None`,
        not a fabricated zero, so the recap can tell "zero revives" from "never heard"."""
        reg = self.station_registry
        # F535: a hill stood down in this mode played no part in the match, and its count is the KOTH game's
        out = [rec for row in reg.stations_view()
               if not reg.stood_down((reg.stations.get(row["node_id"]) or {}).get("assigned"))
               and (rec := self._station_recap_row(row)) is not None]
        live_ids = {row["node_id"] for row in out}
        out.extend(row.copy() for nid, row in self._m().departed_stations.items() if nid not in live_ids)
        return out

    @staticmethod
    def _station_recap_row(row: StationView) -> RecapStationRow | None:
        return StationRegistry._station_recap_row(row)

    @staticmethod
    def _merge_station_recap_report(row: RecapStationRow, report: StationReport) -> None:
        return StationRegistry._merge_station_recap_report(row, report)

    def _late_station_report(self, nid: str, body: dict, t_recv: int) -> None:
        """utility.md §5c/§5d.6: a station is self-authoritative and "reports ... to MC when it is next
        in Wi-Fi range" -- so a station out of coverage at the whistle must still be able to land its
        tally once it re-joins, while still in RECAP and before any roll (F206 addendum, 2026-09-17).

        `_finish` freezes the Match's stations at the whistle so a NEXT match's stations cannot leak
        into THIS match's debrief (F206). That freeze must not also block a report from the SAME
        station the row was frozen for -- only an ASSIGNMENT that moved on (node_id + kind + id) is the
        next match's setup, not a late report for this one. A changed assignment is refused; a match
        heartbeat updates the frozen row in place and re-derives the recap through the existing
        late-fact path (`_restore_recap`), same as a late scoring fact would."""
        match = self.match
        if self.phase != "recap" or match is None or match.frozen_stations is None:
            return
        frozen = next((r for r in match.frozen_stations if r["node_id"] == nid), None)
        if frozen is None:
            return
        live = self.station_registry.record(nid)
        a = live.get("assigned")
        departed = match.departed_stations.get(nid)
        same_live = bool(a and a.get("kind") == frozen["kind"] and a.get("id") == frozen["id"])
        same_departed = bool(departed and departed["kind"] == frozen["kind"] and departed["id"] == frozen["id"])
        if not (same_live or same_departed):
            return   # the assignment moved on -- this heartbeat belongs to the NEXT match's setup
        rep = self.station_registry.station_view(nid)["report"]
        control = body.get("control")
        game_claim = control.get("game") if isinstance(control, dict) else None
        tally = live.get("tally") or {}
        ring_game = None
        if (frozen["kind"] == "control" and type(game_claim) is int and game_claim != self._game_byte()):
            # Codex review 2026-11-07: a hill now following another game; only its ring entry for MC's game is this
            # match's. Read from the decoded report, where Domination's own_ms already stands in hold_ms, and merged by
            # max with MC's tally for this point, rostered teams only, as the same-game path is (Codex review r2).
            rc = rep.get("control")
            games = rc.get("games") if rc is not None else None
            ring_game = games.get(str(self._game_byte())) if games is not None else None
            rep = rep.copy()
            if rc is not None and ring_game is not None:
                rostered = {str(t["tid"]) for t in self.teams}
                hold = {tid: ms for tid, ms in ring_game["hold_ms"].items() if tid in rostered}
                if tally.get("key") == [self._game_byte(), "control", frozen["id"]]:
                    for tid, ms in (tally.get("hold_ms") or {}).items():
                        if tid in rostered and ms > hold.get(tid, -1):
                            hold[tid] = ms
                ctl = rc.copy()
                ctl["hold_ms"], ctl["owner"] = hold, ring_game["owner"]
                rep["control"] = ctl
            else:
                rep.pop("control", None)
        self._merge_station_recap_report(frozen, rep)
        self._station_possession(nid, None)   # F555: the station's late final tally is the authority for its point
        if (frozen["kind"] == "control" and body.get("station_id") == frozen["id"]
                and isinstance(control, dict) and isinstance(control.get("hold_ms"), dict)
                # a beat of MC's game, an older station's (no game), or another game's carrying MC's ring entry (Codex r2)
                and (game_claim is None or type(game_claim) is int and game_claim == self._game_byte() or ring_game is not None)
                and tally.get("key") == [self._game_byte(), "control", frozen["id"]]
                and tally.get("at") == t_recv):
            match.sync_nodes.setdefault("station:" + nid, {"changed_t": self.now_ms()})["status_received"] = True
        self._restore_recap()

    # ---------- nodes ----------
    def _on_disconnect(self, nid: str):
        """A28.3: the socket is gone, so its PATH is gone with it -- `coverage()` must not keep counting
        a phone as on backhaul until it goes stale STALE_AFTER_MS later. `NodeRecord.view()` already
        nulls `reach` on a dead socket, but the snapshot is built from THESE dicts and never consults
        that view, so nulling it there alone would have been dead code (the F33/F40 shape)."""
        if self._orphans.pop(nid, None) is not None:
            self._changed()                  # a phone MC cannot hear makes no claim about a match
        nv = self.nodes.get(nid)
        if nv is not None:
            # `NetServer.push` queues an async send and can return before the socket disappears.  If
            # that queued send loses the race, the LOAD ledger must not keep claiming delivery; the
            # next heartbeat/reconnect will send the announcement again.
            pid = self.node_player.get(nid)
            if pid:
                self.game_sent.pop(pid, None)
                self._game_retry_t.pop(pid, None)
            gone = nv.pop("reach", None)
            if gone is not None:
                nv["last_reach"] = gone      # F155: the PATH it was last heard over outlives the socket
                self._changed()
        self._sync_update(nid, self.now_ms())

    def _touch(self, nid: str, stale: bool | None = None):
        nv = self._node_view(nid)
        if stale is not None:
            nv["stale"] = stale
        self._sync_update(nid, self.now_ms())
        self._changed()

    def _find_player_for_gun(self, gun_name: str | None, gun_tail: str | None,
                              roster: dict[str, Player] | None = None, *,
                              tail_claim: bool = True) -> Player | None:
        """`roster` defaults to the active roster (`self.players`); F-3 (2026-09-13) passes `self.standby`
        too, so a gun still worn by a PARKED player resolves the same way for whoever asks — the ARMORY
        claim card's own "ON STANDBY" check and the KIT/LOBBY unrostered-phone count now share one
        matcher instead of the count re-deriving it without the registry the card has.

        TWO PASSES, and a caller may ask for only the first. The REGISTRY pass compares the node's gun
        against the armory row (sticker base, BLE tail) or against the whole `gun_id` string. The second,
        `tail_claim`, is the device-first fallback for a `gun_id` that IS a bare tail with no registry row
        behind it — a TRAILING FRAGMENT of the name the node reported, which is a far looser thing to match
        on: any short id can be the tail of somebody else's gun name. It is right for a claim form, where a
        false match is visible and reversible; it is wrong wherever a match silently EXCLUDES a node from
        something (`_standby_node_ids`), so those callers pass `tail_claim=False`."""
        if not gun_name and not gun_tail:
            return None
        roster = self.players if roster is None else roster
        base = (gun_name or "").rsplit("-", 1)[0].lower()
        tail = (gun_tail or (gun_name or "").rsplit("-", 1)[-1]).lower()
        full = (gun_name or "").lower()
        for p in roster.values():
            gid = (p.get("gun_id") or "").lower()
            if not gid:
                continue                      # a gun-less roster entry never matches (an empty name would equal "")
            g = self.guns.get(p.get("gun_id") or "")
            _sticker = g["sticker"].lower() if g else ""
            if g and (((base and _sticker == base) and not _sticker.startswith("tactix")) or (tail and g["ble"].get("tail", "").lower() == tail)):
                return p
            if gid in {x for x in (base, full) if x}:
                return p
        if tail_claim:
            for p in roster.values():
                gid = (p.get("gun_id") or "").lower()
                if gid and tail and gid == tail:  # device-first claim: gun_id may be just the tail —
                    return p                      # SECOND pass: an exact registry match always wins first
        return None

    def unrostered_phone_count(self) -> int:
        """F-3 (2026-09-13, field 2026-09-12: "4 guns connected, only 2 in lobby"). A connected companion
        phone that has a gun set, is not claimed by anyone on the active roster, and is not the gun of a
        player currently on STANDBY (a deliberate stand-down, not a stray) — exactly what ARMORY's own
        NodeCard renders a claim form for. Feeds the KIT/LOBBY 'N CONNECTED PHONES NOT IN THE ROSTER'
        banner so that confusion is visible on the screens an operator is actually looking at, not only
        on ARMORY. A phone with no gun set yet ("WAITING FOR ITS GUN") is a different situation and does
        not count here."""
        n = 0
        for nv in self.nodes.values():
            if nv.get("node_type") == "utility":
                continue
            # T2 review S5: a phone that said hello with a gun and then LEFT kept this banner up with
            # nothing claimable on ARMORY behind it. `stale` is the flag the net layer already raises
            # (`_attach_net`'s `on_stale`, STALE_AFTER_MS = 8 s) and `_on_status` clears on the next
            # heartbeat, so it is the established freshness rule in this file and it reads within
            # seconds. NOT a `last_seen_ms` vs `OFFLINE_AFTER_MS` comparison: that constant is 600_000,
            # exactly the window `_prune_unbound_nodes` already drops these records at, so gating on it
            # would have changed nothing an operator could see.
            if nv.get("stale"):
                continue
            name, tail = nv.get("gun_name") or "", nv.get("gun_tail") or ""
            if not (name or tail):
                continue
            if self._find_player_for_gun(name or None, tail or None) is not None:
                continue
            if self._find_player_for_gun(name or None, tail or None, roster=self.standby) is not None:
                continue
            n += 1
        return n

    def _standby_node_ids(self) -> set[str]:
        """A40: the node ids whose reported gun belongs to a player parked on STANDBY.

        A parked player has no `node_id` -- that is precisely what `_unroster` takes away -- so the only
        route back to their phone is the gun it reports, through the same matcher the unrostered count
        and the ARMORY claim card use. Callers use this to leave a benched phone out of a fan-out that
        would otherwise reach every socket.

        THE REGISTRY PASS ONLY (`tail_claim=False`). Every use of this set EXCLUDES a node from something
        -- today, from the addressed `start` -- and an exclusion made on a TRAILING FRAGMENT of a gun name
        is an exclusion nobody can see. A benched player whose `gun_id` is a short device id equal to the
        tail of an ACTIVE player's gun name shadowed that player's node, and their phone then silently
        never received the start: no error, no red row, one player standing on the field with a gun that
        never spawned. `_check_gun_free` -- the rule that decides whether two players may hold one gun at
        all -- compares whole `gun_id` strings, so a fragment match here was also claiming a collision the
        roster does not consider a collision."""
        out: set[str] = set()
        if not self.standby:
            return out
        for nid, nv in self.nodes.items():
            name, tail = nv.get("gun_name") or "", nv.get("gun_tail") or ""
            if not (name or tail):
                continue
            if self._find_player_for_gun(name or None, tail or None, roster=self.standby,
                                         tail_claim=False) is not None:
                out.add(nid)
        return out

    def _adopt_node_for_gun(self, p: Player):
        """Roster changed after nodes said hello: bind any connected node whose reported gun resolves to THIS
        player — same matcher as the hello path (sticker base, armory tail, or full gun id). Bench 2026-08-25: a
        phone holding `Tactix-XXXX` was left unbound when a gun (matched by its armory tail) was added afterwards."""
        for nid, nv in list(self.nodes.items()):
            name, tail = nv.get("gun_name") or "", nv.get("gun_tail") or ""
            if not (name or tail):
                continue
            q = self._find_player_for_gun(name or None, tail or None)
            if q is not None and q["player_id"] == p["player_id"]:
                self._bind(nid, p)

    def _app_incompatible(self, nid: str) -> bool:
        """F121 compat, the hot-join/welcome twin of `_refuse_incompatible_app`: true when the node's
        own hello carries an app `compatible()` cannot vouch for -- refused outright, or unparsable.

        `start()`'s gate only runs at the whistle; a node can connect or reconnect at any OTHER moment
        the lobby is already pushed (`_bind`'s hot join, `_hydrate`'s welcome), and each of those is a
        chance to hand a phone `frames` it will run without ever sending F121's `$TMP` off frame."""
        return compatible((self.nodes.get(nid) or {}).get("app_ver")) is not True

    def _alert_app_withheld(self, p: Player, nid: str, reasons: list[str]) -> None:
        """The operator feed line for `_app_incompatible`: names the node and its reported version, so
        an invulnerable player mid-match is a fact the operator can see, not a silent gap.

        Deduped by `_app_blocked_alerted` (nid -> last version told): the same hello reaches this via
        BOTH `_bind` call sites in one breath (`_hydrate`'s own `_bind`, then `_on_node`'s), and every
        later heartbeat-driven `_bind` on an unchanged build would otherwise say it again."""
        key = tuple(reasons)
        if self._app_blocked_alerted.get(nid) == key:
            return
        self._app_blocked_alerted[nid] = key
        who = p.get("display") or p["player_id"]
        self._on_feed(self._feed_alert("WITHHELD", f"{str(who).upper()}'S GAME WAS WITHHELD: "
                                       + " · ".join(reasons), at_ms=self.now_ms()))

    def _plan_gaps(self, p: Player) -> list[str]:
        """S16 review 2026-09-19: the weapons in `p`'s loadout that the match's PINNED hit plan cannot carry
        (`Compiler.plan_gaps`). Only a hot join into an ARMED or LIVE match compiles against a pin that
        predates the player: before the whistle, an add or a loadout change re-pushes the whole roster.

        Such a weapon keys a conditional `$SIR` row (a catalogue `sir_fn`: the Toxin Rifle, the Breacher, the
        Haze) that no gun in the match holds, and a `dot` weapon is missing from every gun's `dot` table. Every
        hit it lands would vanish with both ends reporting healthy, and the guns in play cannot take a new
        table (F121). So the hot join is withheld, and the operator is told why."""
        if not self.in_play() or self._pinned_hit_plan is None:
            return []
        return self.compiler.plan_gaps(self._pinned_hit_plan, p)

    def _resumed_push(self) -> bool:
        """F703: the match in play was resumed after an MC restart, and its config had been pushed before it."""
        return self.in_play() and self.match is not None and self.match.resumed_push

    def _hot_join_open(self, pid: str, nid: str) -> bool:
        """May this node get this match's config and frames for this player now? After the lobby push, yes. In a match
        resumed after an MC restart (`lobby_pushed` stays false there), every node but one that played this player before
        the restart AND acked this head: a phone in play keeps the head it has, while a late joiner, a swapped-in phone,
        a player whose phone was off at START and a joiner whose welcome was lost get frames (F703)."""
        if self.lobby_pushed:
            return True
        return self._resumed_push() and not (self._m().resumed_nodes.get(nid) == pid and self._ack_is_current(pid))

    def _hot_join_withheld(self, p: Player, nid: str) -> bool:
        """The one gate a hot join passes before it gets frames: True (and one WITHHELD feed line) when the
        node's app cannot run F121, or when the player's weapons are not in the match's hit plan."""
        if not self._hot_join_open(p["player_id"], nid):
            return False
        reasons = []
        if self._app_incompatible(nid):
            av = (self.nodes.get(nid) or {}).get("app_ver")
            shown = av if isinstance(av, str) and av else "unknown"
            reasons.append(f"APP {shown} CANNOT RUN F121 SPAWN PROTECTION (NEEDS {app_tier()})")
        reasons.extend(self._weapon_app_blockers(self.nodes.get(nid) or {}))
        if reasons:
            self._alert_app_withheld(p, nid, reasons)
            return True
        gaps = self._plan_gaps(p)
        if gaps:
            self._alert_plan_withheld(p, nid, gaps)
            return True
        return False

    def _alert_plan_withheld(self, p: Player, nid: str, gaps: list[str]) -> None:
        """The operator feed line for `_plan_gaps`, deduped per node like `_alert_app_withheld`."""
        key = tuple(gaps)
        if self._plan_blocked_alerted.get(nid) == key:
            return
        self._plan_blocked_alerted[nid] = key
        names = ", ".join(str((self.compiler.catalog.row(w) or {}).get("name") or w).upper() for w in gaps)
        who = p.get("display") or p["player_id"]
        self._on_feed(self._feed_alert("WITHHELD", f"{str(who).upper()}'S GAME WAS WITHHELD: {names} WAS NOT IN THIS MATCH AT THE "
                                       f"START, SO NO GUN WOULD REGISTER ITS HITS. THEY JOIN THE NEXT MATCH",
                                       at_ms=self.now_ms()))

    def _bind(self, nid: str, p: Player) -> bool:
        """Bind node `nid` to player `p`. True when the bind hot-joined the node: it pushed the head (and the running
        `start`), so a welcome built for the same hello must not carry them again (F704)."""
        joined = False
        # Whoever loses this socket loses the record of what it was told along with it: the phone
        # speaks for somebody else now, so "their phone has the game" is no longer a fact about them.
        old = self.node_player.get(nid)
        if old and old != p["player_id"] and old in self.players:
            self.players[old]["node_id"] = None
            self.game_sent.pop(old, None)
        for q in self.players.values():
            if q.get("node_id") == nid and q["player_id"] != p["player_id"]:
                q["node_id"] = None
                self.game_sent.pop(q["player_id"], None)
        prev = p.get("node_id")
        if prev and prev != nid:
            sc = self._m().scorer
            if sc:
                sc.rebind_node(p["player_id"])      # A6.2 hot-swap shots baseline
            if self.node_player.get(prev) == p["player_id"]:
                self.node_player.pop(prev, None)             # the old node no longer speaks for this player
            if prev in self.nodes:
                self.nodes[prev].pop("player_id", None)
        self.node_player[nid] = p["player_id"]
        if self.match is not None and self.match.resumed_nodes.get(nid) not in (None, p["player_id"]):
            # F703: this phone now holds another player's head, so the restart's proof that it held its old one is gone
            self.match.resumed_nodes.pop(nid)
        in_play = self.in_play()
        new_match_binding = in_play and self._m().nodes.get(nid) != p["player_id"]
        was_evicted = (self.match.rebind(nid, clear_eviction=in_play or self.phase == "recap")
                       if self.match is not None else False)
        if in_play:
            if self.match is not None:
                self.match.nodes[nid] = p["player_id"]
                self.match.current[p["player_id"]] = nid   # after a resume, the phone the fallback may give them back
            if was_evicted:
                new_match_binding = True                         # saved at once, as a new binding is (F329)
        elif self.phase == "recap":
            if self.match is not None:
                self.match.current[p["player_id"]] = nid   # F487: a phone this one superseded never comes back by the map
        for match in (self.match if self.phase == "recap" else None, self.retired):
            if match is not None and match.scorer is not None:
                self._whistle_add_back(match, nid, p["player_id"])
        p["node_id"] = nid
        self._node_view(nid)["player_id"] = p["player_id"]
        if self.phase in ("kit", "lobby", "armed") and self.nodes.get(nid, {}).get("synced"):
            self.synced_at_lobby[nid] = True   # same pre-live gate as _on_status (A5.7)
        # A5.6 late joiner: a node binding a player after the lobby push gets its bundle (+ the running start) now.
        # Mid-match too: a node that never took this match's config HOT JOINS on it (contracts §5 `start`,
        # node.md M-START E5). A30's lock is about a gun already in play, and this path DECIDES it rather
        # than letting `_push_config_to` raise: a node that acked this config or reports itself armed/live
        # is bound and left alone, no config and no start. Round-2 review 2026-09-12 -- everything above
        # has already run by the time we get here (the node rebound, the previous holder cleared, the
        # scorer rebased), so an exception escaping from HERE leaves a half-bound node, and the route is
        # real: a bundle-less player added mid-match adopting a phone that is already playing.
        if self._hot_join_open(p["player_id"], nid) and p["player_id"] not in self.bundles and not self._took_this_config(p):
            # Polish review #2 (2026-09-18): this hot join is exactly the moment F121 named -- a node
            # that connects mid-lobby-push or mid-match on an app `compatible()` cannot vouch for. Send
            # it nothing playable and say so on the feed, rather than arm a gun that never turns spawn
            # protection off.
            if not self._hot_join_withheld(p, nid):
                self._push_config_to(p)
                joined = True
                if self._m().head:
                    self.net.push(nid, "start", self._start_body())
        if new_match_binding:
            # F329: a node that joins the match in play is written to the snapshot NOW, not after the 2 s
            # debounce. A crash inside that window resumed without the binding, and the node's stored
            # facts then scored for nobody.
            self._persist_dirty = True
            self.persist_now()
        return joined

    def evict_node(self, nid: str) -> bool:
        """Operator recovery: kick a node (e.g. a stranger that hello'd with a live gun name before its owner's phone).
        Closes its socket, unbinds its player and forgets everything it claimed (ready/ack) so the next legit hello
        re-hydrates by gun (A5.5). Returns False for an id nobody has heard of."""
        known = nid in self.nodes or nid in self.node_player or nid in self.net.nodes
        # F671/F677: while its socket is still open. In play the clear waits for the match to leave play: a kicked hill
        # keeps scoring, as a DELETE is refused then.
        self.station_registry.release_if_assigned(nid)
        self.net.evict(nid)
        pid = self.node_player.pop(nid, None)
        if self.in_play() or self.phase == "recap":
            if self.match is not None:
                self.match.unbind(nid)
        if self.in_play():
            # cross-lane #1: an evicted node is never rebound from the match's node map. It stays IN the map: the
            # snapshot and the replay give its stored facts their player through it (0.4.19 review H1).
            if self.match is not None:
                self.match.evict(nid)
        for p in self.players.values():
            if p.get("node_id") == nid or p["player_id"] == pid:
                p["node_id"] = None
                p["ready"] = False
                self.acks.pop(p["player_id"], None)
                self.game_sent.pop(p["player_id"], None)   # the phone is gone: what it was told is not a fact about them
        self.nodes.pop(nid, None)
        if not (self.in_play() or self.phase == "recap"):
            # A match keeps its record of which phones synced before go-live: the node's own `t` stays trusted for its
            # late facts, and after a rebind by gun (0.4.19 review (d); F483 keeps an evict in RECAP voiding nothing).
            self.synced_at_lobby.pop(nid, None)
        self._app_blocked_alerted.pop(nid, None)   # F121: a re-bind after this can say WITHHELD again
        self._plan_blocked_alerted.pop(nid, None)
        # A42: and the end-delivery watch over it. This was the one watch-ending path that did not clear
        # the ledger (`_schedule`, `new_session` and `_arm_end_delivery`'s own match filter are the
        # others), so evicting a node during RECAP left an entry re-pushing `control{end}` at a socket MC
        # has just closed and naming that player as a straggler on LIVE and RECAP for the rest of the
        # session. Bounded by the ladder, but a delivery fact about a node that no longer exists is not a
        # fact at all.
        self._end_delivery.pop(nid, None)
        if (self.station_registry.forget(nid) or {}).get("assigned"):
            # An assigned station left with its id still in every other station's `valid_ids` and every
            # HUD's `config.stations` (polish review 2026-09-11): shrink both, as `clear_station` does.
            self.station_registry.arm_stations()
            self._repush_stations_to_players()
            self._validate()
        self._changed()
        return known

    def _prune_unbound_nodes(self):
        """Drop hello-only node records that never bound a player (net.md §8 memory). Any unbound record
        silent for >10 min goes — the old count-gated rule let phantom phones pile up on the Armory board
        for hours (15 of them on the bench, 2026-08-26)."""
        now = self.now_ms()
        for nid in [n for n, _ in self.nodes.items() if n not in self.node_player]:
            if self.station_registry.assignment(nid):
                continue                       # A13.5: an assigned station is placed, not phantom
            if now - self.nodes[nid].get("last_seen_ms", 0) > 600_000:
                self.nodes.pop(nid, None)
                self.station_registry.forget(nid)
                self._app_blocked_alerted.pop(nid, None)   # F121: a re-hello after this can say WITHHELD again
                self._plan_blocked_alerted.pop(nid, None)

    def _node_view(self, nid: str) -> dict:
        """The ONE place a player `NodeView` is created, so it always has its defaults.

        It used to be created by whichever handler ran first, each with its own dict literal, and the
        order is not the one it looks like: `_hydrate` fires BEFORE `_on_node` (net.py answers the
        hello first), so `_note_version`'s `setdefault` pre-created the node and `_on_node`'s
        `{"arm_state": "idle", "synced": False}` silently never applied. A node that said hello and
        then went quiet had NO `arm_state` and NO `synced` at all, and the board read them as absent
        rather than as the idle, unsynced phone it is (`API.md` NodeView says both are always there).
        """
        nv = self.nodes.setdefault(nid, {"node_id": nid})
        nv.setdefault("node_type", "phone")
        nv.setdefault("arm_state", "idle")
        nv.setdefault("synced", False)
        nv.setdefault("last_seen_ms", 0)
        return nv

    def _release_stale_gun_claim(self, nid: str, gun_name: str | None, gun_tail: str | None) -> None:
        """2026-09-19 (field): a phone whose storage was cleared, or that swapped role, rejoins under a
        NEW node_id -- and the OLD node_id's record is left holding `gun_name`/`gun_tail` that are no
        longer true of anything (`_bind` already moves the PLAYER off it; nothing moved the gun fields).
        Left alone, ARMORY shows the same gun on two cards: the live node, and a stale ghost still
        reading LINKED/KITTED off last session's `preflight`.

        Only a STALE other record's claim is cleared -- a FRESH one is net.py's `_claim_gun`/A8 gun
        rule to arbitrate (it may legitimately refuse this very hello), and this must never race ahead
        of that refusal by unclaiming a gun a live, contested holder still has every right to."""
        if not (gun_name or gun_tail):
            return
        for other_nid, other in self.nodes.items():
            if other_nid == nid or not other.get("stale"):
                continue
            if (gun_name and other.get("gun_name") == gun_name) or (gun_tail and other.get("gun_tail") == gun_tail):
                other.pop("gun_name", None)
                other.pop("gun_tail", None)

    def _on_node(self, n: dict):
        nid = n["node_id"]
        # A25: a hello is a NEW socket. Any `pull_log` we sent the old one never landed, so the ask
        # stops being outstanding here -- before the `reconnect` trigger below decides to make a new one.
        self._log_asked.discard(nid)
        self._log_inflight.discard(nid)   # B7: the old socket's stream is dead too; no more chunks are coming on it
        if n.get("seq_reset") or (n.get("seq_hi") == 0 and not n.get("bind")):
            # The phone reset its seq counter, or this process has never heard a fact from it (an MC restart): the seq
            # anchor of a restored window proves nothing now.
            self.clock_watch.drop_seq(nid)
        if not n.get("bind"):
            self.clock_watch.connect(nid, self.now_ms())     # F474: no drift is a baseline until the phone's connect burst is over
        nv = self._node_view(nid)
        nv.update({k: v for k, v in n.items() if k in ("node_type", "gun_name", "gun_tail", "fw", "reach", "reach_claimed")})
        # F155 (field 2026-09-12): `reach` is nulled the moment the socket dies, and the readiness reason
        # for a node MC can no longer hear DEPENDS on which path it was last heard over. Keeping the last
        # known path is what lets a tunnel outage say "NOT REACHED FOR 40 s" instead of accusing a phone
        # on the right Wi-Fi of being on the wrong one.
        if nv.get("reach"):
            nv["last_reach"] = nv["reach"]
        self._note_version(nid, n.get("app_ver"), n.get("platform"), n.get("device"))   # A29, F564
        nv["last_seen_ms"] = self.now_ms()
        nv["stale"] = False
        self._sync_update(nid, self.now_ms())
        self._release_stale_gun_claim(nid, nv.get("gun_name"), nv.get("gun_tail"))
        if n.get("node_type") == "utility":
            # F106(c): the SAME node_id said hello as a player once (a phone switched OUT of the HUD role
            # on the field) -- `node_player`/the player's `node_id` must not keep pointing at a socket that
            # is now a station, or a later push (`config`, `start`, `control`) is sent to a utility phone
            # that silently drops it, and the player looks bound but hears nothing.
            pid = self.node_player.pop(nid, None)
            if (pid or nid in self._m().nodes) and (self.in_play() or self.phase == "recap"):
                if self.match is not None:
                    self.match.unbind(nid)   # a station now, even one that had not re-helloed since an MC restart
            self._node_view(nid).pop("player_id", None)   # F490: the station's own view names no player either
            if pid and (pl := self.players.get(pid)) and pl.get("node_id") == nid:
                pl["node_id"] = None
                pl["ready"] = False                # as `evict_node`: kit->lobby must not advance on a phone that is now a station
                self.acks.pop(pid, None)
                self.game_sent.pop(pid, None)      # a station is not a phone holding this player's game
            # A13.5: a station phone. No gun, never bound; if the operator already assigned it, this hello
            # (first contact, or a reconnect after a reboot) is what arms it -- with the CURRENT game number,
            # which is how a station that missed the muster push still resets for the new match.
            if self.station_registry.on_hello(nid, nv["last_seen_ms"], n.get("app_ver"), nv.get("platform")):
                self.station_registry.arm_station(nid)   # A56: arm_station follows a powerup's config with its update
            self._changed()
            return None
        # F184 (field 2026-09-22): RELEASE can only ask a utility phone to reload as a HUD; until this
        # plain hello arrives MC deliberately keeps the station row because the push alone cannot prove
        # the role changed. The hello is that proof. Remove the station now so ITEMS does not leave the
        # same physical phone behind as OUT OF WI-FI until CLEAR. Also handle a phone that used its own
        # BACK TO HUD control while still assigned: its id must leave every station/HUD allow-list.
        prior_nid = str(n.get("prior_utility_node_id") or nid)
        prior_station = self.stations.get(prior_nid)
        if prior_station and self._m().scorer and self.in_play():
            rec = self._station_recap_row(self.station_registry.station_view(prior_nid))
            if rec is not None:
                if self.match is not None:
                    self.match.departed_stations[prior_nid] = rec
        if prior_station:
            self.station_registry.back_to_hud(prior_nid, successor=nid if nid != prior_nid else None)
            if prior_nid != nid:
                # NetServer consumed the old authenticated identity too. Do not leave its utility node
                # ghost on ARMORY or in per-node bookkeeping after ITEMS has accepted the role handoff.
                self.nodes.pop(prior_nid, None)
                self.synced_at_lobby.pop(prior_nid, None)
                self._app_blocked_alerted.pop(prior_nid, None)
                self._plan_blocked_alerted.pop(prior_nid, None)
                self._end_delivery.pop(prior_nid, None)
        station_allowlist_changed = bool(prior_station and (prior_station.get("assigned") or prior_station.get("armed")))
        if station_allowlist_changed:
            self.station_registry.arm_stations()
        # The gun the node reports NOW wins over a hydrate-era player_id (a re-bind to another gun moves the node).
        p = self._find_player_for_gun(n.get("gun_name"), n.get("gun_tail")) if (n.get("gun_name") or n.get("gun_tail")) else None
        if p is None and n.get("player_id") in self.players:
            p = self.players[n["player_id"]]
        if p:
            self._bind(nid, p)
        if station_allowlist_changed:
            # Bind first: the welcome was hydrated before this callback and still held the old allow-list.
            # In lobby this corrected config must reach the returning HUD identity too, not only its old holder.
            self._repush_stations_to_players()
            self._validate()
        # A25 `reconnect`: this node's log for the LAST match never arrived. A phone that was out of
        # coverage at the whistle (or whose upload was cut off mid-stream) comes back minutes later and
        # this hello is the only moment we know it is reachable again -- so ask once, here.
        if self._log_match and self._log_done.get(nid) != self._log_match:
            self.pull_log(nid, "reconnect")
        self._prune_unbound_nodes()
        self._changed()
        if p and self.phase == "recap" and self.match is not None and self.match.released:
            # A restarted MC has no prior delivery record for this returning socket. Re-take the recap first (after the
            # bind, so a node that rejoined with nothing pending now counts as flushed) and tell only this node, unless
            # the re-take itself moved the recap: then that is news for every phone (F633).
            moved = self._restore_recap(push=False)
            self._push_result(only=None if moved else nid)
            self._push_scores()   # welcome carries the score; this also retries a failed release push
        return self.node_player.get(nid)

    def _hydrate(self, hello: dict) -> dict | None:
        # A29: `net.py _fire_node` forwards `app_ver` but not `platform`, and this callback is the one
        # place the WHOLE hello body reaches the session -- capture both here, before any early return,
        # so a utility phone and an unbound player node are covered too.
        if hello.get("new_phone") is True and hello.get("node_id") and hello.get("node_type") != "utility":
            dev = hello.get("device")
            name = dev.strip()[:64] if isinstance(dev, str) and dev.strip() else str(hello["node_id"])
            self._new_phone = (self.now_ms(), f"NEW PHONE JOINED: {name}")
            logging.getLogger("brx.mc").info("%s (%s)", self._new_phone[1], hello["node_id"])
            self._changed()
        if hello.get("node_id"):
            self._note_version(str(hello["node_id"]), hello.get("app_ver"), hello.get("platform"), hello.get("device"))
            self._sync_hello(str(hello["node_id"]), hello.get("pending"))
        if hello.get("node_type") == "utility":
            return None                        # A13.5: a station is never a player, whatever it remembers
        gun = hello.get("gun") or {}
        p = self._find_player_for_gun(gun.get("name"), gun.get("tail"))
        if not p:
            pid = self.node_player.get(hello.get("node_id", ""))
            p = self.players.get(pid) if pid else None
        if not p:
            # A40: the returning holder of a PARKED gun. `stand_down` pops them out of `self.players` AND
            # clears `node_player`, so neither lookup above can see them and this used to answer a
            # reconnecting benched phone with no `node` at all -- the one case where saying nothing is
            # indistinguishable from "nobody here claims you". Same matcher F-3 already asks of
            # `self.standby` for the unrostered count. They are deliberately NOT bound (a parked player
            # has no `node_id`; that is what being parked IS) and get no config, no frames and no start:
            # the body is their own context plus the bench fact, and nothing that could arm a gun.
            parked = self._find_player_for_gun(gun.get("name"), gun.get("tail"), roster=self.standby)
            if parked is not None:
                return self._assign_body(parked, welcome=True)
        if not p and (self.in_play() or self.phase == "recap"):   # F487: a phone first back after the whistle too
            # Cross-lane review #1 (2026-10-04): a resumed match knows which player each node ran (`match.nodes`, from
            # the snapshot). A new process with a corrupt or dismissed armory (O2), or any re-hello both lookups above
            # miss, would otherwise leave the field unbound and every later kill uncredited. Only a player who is not on
            # another phone right now (an in-process hot-swap leaves the old node in the map) and, after a restart,
            # only that player's CURRENT node (`match.current`), so a stale phone never takes a live player.
            nid = hello.get("node_id", "")
            m = self._m()
            pid = m.nodes.get(nid)
            cand = self.players.get(pid) if pid else None
            if (cand is not None and nid not in m.evicted and nid not in m.unbound
                    and cand.get("node_id") in (None, nid)
                    and m.current.get(cand["player_id"], nid) == nid):
                p = cand
        if not p:
            return None
        # F704: a bind that hot-joins pushes the head and the start itself, queued behind this welcome. The welcome then
        # carries neither (nor the match): a second copy could land either side of the push, and `engine.js` applies a
        # welcome's head only from KITTED or for a new game, so the push is the one path that works in every phase. The
        # order rests on `net.py` writing the welcome inside `send` before its first await, ahead of the queued pushes.
        joined = self._bind(hello["node_id"], p)
        node = self._assign_body(p, welcome=True)            # A10: welcome carries catalog + policy too
        # ...and it carries `game_brief()` exactly as an `assign` does (`engine.js _welcome` stores
        # `node.game` from both), so this IS a delivery of the announced game and is recorded as one.
        # It is the commonest delivery there is: a night LOADs at build and the players walk up
        # afterwards, so for most phones the game arrives HERE and on no other route.
        if self.game_loaded and self.game_cfg:
            self.game_sent[p["player_id"]] = self.game_cfg
        # Polish review #2 (2026-09-18): the welcome twin of `_bind`'s hot join. A phone that hellos mid-
        # lobby-push or mid-match on an app `compatible()` cannot vouch for gets no frames and no start --
        # both are what F121 needs the node to run, and an old build never sends the `$TMP` off frame
        # that ends spawn protection.
        blocked = self._hot_join_withheld(p, hello["node_id"])
        if not blocked:
            self._app_blocked_alerted.pop(hello["node_id"], None)   # F121: an upgraded app can say WITHHELD again if it ever regresses
        if self._hot_join_open(p["player_id"], hello["node_id"]) and not blocked and not joined:
            if p["player_id"] not in self.bundles:          # A5.6 late joiner hydrated on first hello
                self.bundles[p["player_id"]] = self._compile_rolled(p)
                self._head_sent_t[p["player_id"]] = self.now_ms()
                self.acks.pop(p["player_id"], None)
            node["config"] = self._wire_config()
            node["frames"] = self.bundles[p["player_id"]]
        head = self._m().head
        if head and not self.is_adopted() and not blocked and not joined:
            # A RESUMED match re-sends the same match and seq, which a phone in play takes as a no-op. An
            # ADOPTED one has a seq and config this MC made up, and must never reach a phone as a start.
            node["start"] = self._start_body()
            node["match_id"] = head["match_id"]
        sc = self._m().scorer
        if sc and not (self.phase == "recap" and self.match is not None
                       and (not self.match.released or self.match.release_pending)):
            rows = sc.rows()
            row = next((r for r in rows if r["player_id"] == p["player_id"]), None)
            if row:
                node["score"] = dict(row, board=self._score_board(sc), rows=rows)   # same shape as the live push: the swapped phone's DOWN recap has the race
                if joined:
                    # F704: the pushed `start` resets the phone's score (`engine.js startAt`, a new match), so the board
                    # goes after it on the same ordered path, as `_push_scores` would send it
                    body = dict(node.pop("score"), shots_total=sc.shots_total(p["player_id"]))
                    if self.net.push(hello["node_id"], "score", body) is not False:
                        self._score_pushed[p["player_id"]] = body
        if (self.phase == "recap" and self.match is not None and self.match.released
                and self.last_recap and self._played_this_match(p["player_id"])
                and not self._sync_owes(str(hello.get("node_id", "")))):
            # A24/A81: a returning phone gets the released result even if it missed the push.
            # A player added DURING the debrief was not in it, so there is no result to carry. The recap is re-taken
            # first, so a welcome never carries a stored copy older than the facts (F633). The bind callback re-takes
            # it again once this node counts as bound.
            if self._restore_recap(push=False):
                self._push_result()   # the re-take settled something: news for every phone holding the result
            if self.last_recap:
                node["result"] = self._result_body(self.last_recap, p)
        return node

    def _node_seq_hi(self, nid: str) -> int | None:
        rec = self.net.nodes.get(nid)
        v = getattr(rec, "seq_hi", None)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    def _note_mc_clock(self) -> None:
        """Read MC's own clock step before a fact's verdict (F485: the future-dated rule needs fresh baselines)."""
        if self.clock_watch.note_clock(self.now_ms(), self.mono_ms()):
            logging.getLogger("brx.mc").warning(
                "MC's own wall clock stepped (wall minus monotonic moved by more than %d ms); "
                "every node's clock baseline is taken again and nobody is suspected", CLOCK_STEP_MS)

    def _on_clock_sample(self, nid: str, t: int, t_recv: int, kind: str = "status") -> None:
        """F474: one LIVE status or time_req from a node: `t - t_recv` is its clock drift. A phone whose wall clock
        stepped after its sync is marked suspect (its facts score at `t_recv`) and asked to re-sync."""
        if self.nodes.get(nid, {}).get("node_type") == "utility":
            return
        log = logging.getLogger("brx.mc")
        self._note_mc_clock()
        edges = self.clock_watch.sample(nid, t - t_recv, t_recv, kind, self._node_seq_hi(nid))
        if "suspect" in edges:
            w = self.clock_watch.windows[nid][-1]
            log.warning("node %s: wall clock stepped by about %d ms after its sync; its fact times are scored at "
                        "arrival until it re-syncs", nid, w["shift"])
            self._log(nid, "clock_step", {"suspect": True, "shift_ms": w["shift"], "since": w["since"]}, t_recv)
            self._rescore_clock_gap(nid, w["since"])
            self._persist_dirty = True
            self.persist_now()          # the window and the re-stamped verdicts land together
        if "gate" in edges:
            w = self.clock_watch.windows[nid][-1]
            log.warning("node %s: its offset moved by about %d ms during its connect gate; the live facts it made "
                        "meanwhile are scored at arrival", nid, w["shift"])
            self._log(nid, "clock_step", {"suspect": True, "gate": True, "shift_ms": w["shift"], "since": w["since"],
                                          "until": w["until"]}, t_recv)
            self._rescore_clock_gap(nid, w["since"])
            self._persist_dirty = True
            self.persist_now()
        if "cleared" in edges:
            log.info("node %s: clock back in line; its fact times are trusted again", nid)
            self._log(nid, "clock_step", {"suspect": False, "until": self.clock_watch.windows[nid][-1]["until"]}, t_recv)
        if self.clock_watch.suspect(nid) and self.clock_watch.should_push(nid, t_recv):
            self.net.push(nid, "control", {"cmd": "clock_resync"})

    def _rescore_clock_gap(self, nid: str, since: int) -> None:
        """F474: the facts a node sent between its last sample on the level (F705: not its first shifted one) and MC's
        confirmation were scored at their own (stepped) time. Re-derive the board from the stored facts, which now read
        the window, exactly as a restart would, so the live board and a replay agree. Nothing to re-date, nothing
        rebuilt: a rebuild is a `t`-order replay, which can reorder medals (A63), so it runs only when the gap holds a
        fact whose time moves."""
        sc = self._m().scorer
        if sc is None or self.store is None or not self.in_play():
            return
        facts = self._match_facts(sc.match_id)
        moved = [r for r in facts if r.get("node_id") == nid and (r.get("t_recv") or 0) >= since
                 and r.get("t") is not None and r["t"] != r["t_recv"] and r["body"].get("_stepped") is not True
                 and r["body"].get(self._BATCH_MARK) is not True     # F476: an offline flush keeps its own time
                 and self.clock_watch.stepped(nid, r["t"], r.get("t_recv") or 0, r.get("seq"))]
        if not moved:
            return
        try:
            self.store.restamp_many(sc.match_id, nid, [(r.get("seq"), r["t"], r["t_recv"]) for r in moved], "_stepped", True)
        except Exception as e:     # a store error must not escape the status handler; the board keeps its live scores
            if self._store_failures.fail(e, "the clock step's gap facts keep the live scores"):
                self._notify_listeners()
            return
        facts = self._match_facts(sc.match_id)      # read again: the stamps decide the order
        new = self._replay(sc, facts)
        first_t = new.limit_reached_t
        reached = sc.limit_reached_t is not None
        self._settle_replayed(new, alerts=sc.match_state_alerts(), forget_transient_cap=not reached)
        self._adopt_scorer(sc, new)
        self._redate_feed_rows(new)
        if first_t is not None and not reached:
            # The `t`-order replay passed the cap and the FINAL board is still on it (the checks below return at once
            # when it is not): the match ends the way it would have live. The whistle is the crossing that still
            # stands. A board that dipped (a team kill) and crossed again must not end at the first, transient one.
            new.recheck_limits(first_t)
        self._push_scores()

    def _redate_feed_rows(self, new: Scorer) -> None:
        """F475: a scorer row names its fact (`fact`). The replay made the same rows at the corrected times, so every
        console row whose time moved is edited in place (`feed_edit`, by its id). Only a changed row is touched."""
        times = {e["fact"]: e["t_match_s"] for e in new.feed if isinstance(e.get("fact"), str)}
        for row in self.feed:
            f = row.get("fact")
            if f not in times or row.get("t_match_s") == times[f]:
                continue
            row["t_match_s"] = times[f]
            self._persist_dirty = True
            if isinstance(row.get("id"), int):
                for cb in self._feed_edit_listeners:
                    cb(row)

    def _on_status(self, nid: str, body: dict, t_recv: int):
        nv = self._node_view(nid)
        was_alive = nv.get("alive")          # A36: read BEFORE the update -- a life starts on the edge
        owed = self._sync_owes(nid)          # A83: read before the beat's own arm_state lands in the node view
        nv.update({k: body.get(k) for k in ("arm_state", "synced", "preflight", "battery", "fw", "hp", "armor", "ammo", "alive", "t_minus_ms", "shots", "dropped", "pending", "config_id") if k in body})
        self._sync_status(nid, body.get("pending"), t_recv, match_id=body.get("match_id"), arm_state=body.get("arm_state"),
                          owed=owed)
        # O6/O10: the loss counts are scoped AT THE SOURCE: the phone names the match its count belongs to
        # (`outbox_lost {match_id, n}`), the Stick the game byte it was armed with (`actions_dropped_game`).
        # MC stores the latest report as sent; the snapshot shows it only against the current match / game.
        ol = body.get("outbox_lost")
        # The MAXIMUM per (node, match) / (node, game, arm) is kept: a phone whose storage was reset, or a Stick that
        # rebooted in the same game, restarts its own count at 0 and must not erase what it already lost.
        if isinstance(ol, dict) and isinstance(ol.get("match_id"), str) and _is_count(ol.get("n")):
            prev = nv.get("outbox_report")
            n_out = max(ol["n"], prev["n"]) if prev is not None and prev["match_id"] == ol["match_id"] else ol["n"]
            nv["outbox_report"] = {"match_id": ol["match_id"], "n": n_out}
        if _is_count(body.get("actions_dropped")) and _is_count(body.get("actions_dropped_game")):
            prev = nv.get("claims_report")
            n_claims = max(body["actions_dropped"], prev["n"]) if prev is not None and prev["game"] == body["actions_dropped_game"] else body["actions_dropped"]
            nv["claims_report"] = {"game": body["actions_dropped_game"], "n": n_claims}
        # F208: the pool-staleness claim is re-stated on EVERY heartbeat, so absent means "not stale" and
        # must clear the last one. Only a known reason is kept, and only a whole non-negative age.
        reason, stale_ms = body.get("pool_stale"), body.get("pool_stale_ms")
        nv.pop("pool_stale", None)
        nv.pop("pool_stale_ms", None)
        if reason in ("silent", "no_fire", "write_lost", "pool_wrong"):
            nv["pool_stale"] = reason
            if isinstance(stale_ms, int) and not isinstance(stale_ms, bool) and stale_ms >= 0:
                nv["pool_stale_ms"] = stale_ms
        # F264: the node's own outcome after probing a `pool_stale` gun, re-stated on EVERY heartbeat
        # the same way `pool_stale` is. Absent means "not acted" and must clear the last claim. Only a
        # known value is kept, so an older app (or junk) leaves the field cleared, not stale.
        cure = body.get("cure")
        nv.pop("cure", None)
        if cure in ("asking", "dead", "alive", "no_answer"):
            nv["cure"] = cure
        # F272: this is a positive verdict, never a truthy flag. Every heartbeat restates it, so
        # false, absence, junk and an older app all clear the previous claim.
        nv.pop("gun_locked", None)
        if body.get("gun_locked") is True:
            nv["gun_locked"] = True
        # F289: the phone still owes the write that ends spawn protection. True-only and restated on
        # every heartbeat like `gun_locked`, so a status without it is the newest evidence that it ended.
        nv.pop("protect_owed", None)
        if body.get("protected") is True:
            nv["protect_owed"] = True
        # F309: the phone's own connection, restated on every heartbeat; absence or junk clears it.
        nv.pop("transport", None)
        if body.get("transport") in ("wifi", "cellular", "none", "unknown"):
            nv["transport"] = body["transport"]
        # F595: the phone holds `pub` as a fallback, restated on every beat like `transport`; a bool or nothing.
        nv.pop("has_pub", None)
        if isinstance(body.get("has_pub"), bool):
            nv["has_pub"] = body["has_pub"]
        # F595: the backstop. Android moves the default route to cellular when the field Wi-Fi has no
        # internet, and a phone that has lost the LAN can only learn `join.pub` while it still has a socket.
        # It trusts the phone's own `transport` claim; only a bound phone counts, and kit-start runs anyway.
        if (nv.get("transport") == "cellular" and self.phase in ("kit", "lobby", "armed", "live")
                and self.node_player.get(nid) in self.players):
            self._auto_tunnel("cellular")
        # A28.3: `reach` is NOT taken from the status body. It feeds `coverage()` (which can gate a whole
        # mode) and the readiness amber (which un-blocks a start), so a client-asserted value would let a
        # phone claim its way past both. MC stamps it from the socket in `net._hello_gate`; the node's
        # own claim is kept beside it, unused, so a disagreement is visible instead of silent.
        if "reach" in body:
            nv["reach_claimed"] = body.get("reach")
        nv["last_seen_ms"] = t_recv
        nv["stale"] = False
        # LOAD is an announcement, and its delivery can race a phone that has just opened its socket.
        # The heartbeat arrives only after that socket is live; retry once per cadence until the
        # delivery ledger is stamped, so a transient miss does not leave a false red PHONE cell.
        pid = self.node_player.get(nid)
        if self.game_loaded and self.game_cfg and pid and self.game_sent.get(pid) != self.game_cfg:
            last = self._game_retry_t.get(pid, 0)
            if t_recv - last >= 5_000:
                self._game_retry_t[pid] = t_recv
                if (p := self.players.get(pid)) is not None:
                    self._send_assign(p)
        # A32: when this node's BLE link to the gun was last (re)established, as the heartbeats tell it.
        # A gun with no headset holds a link for only ~6 s, so the DURATION of the link is the proof --
        # `readiness()` reads this, not the instantaneous flag. A false or missing `gun_linked` resets it,
        # so a drop un-proves the headset and a re-link has to earn it again.
        if ((nv.get("preflight") or {}).get("gun_linked")) is True:
            # A fresh gun link: set the game volume before any kit sound. Retried on each beat of the link
            # until sent, so a beat that lands before the node is bound still gets it once the bind lands.
            if not nv.get("kit_vol_sent") and self._kit_volume(nid):
                nv["kit_vol_sent"] = True
            nv.setdefault("gun_linked_since", t_recv)
        else:
            nv.pop("gun_linked_since", None)
            nv.pop("kit_vol_sent", None)   # the next link sets the volume again (a power cycle forgets it)
            # …and the ECHO proof goes with it. `headset = "proven"` set by an `ack_config` gun echo was
            # never cleared, so A32's "falls back to unknown when the link drops" did not apply to a gun
            # that had answered once: the operator could switch the headset off, watch GUN LINK LOST go
            # red, and still read HEADSET · CONNECTED beside it. The echo proves the head answered THEN;
            # the link is the only thing that proves it is still on (round-2 review 2026-09-12).
            nv.pop("headset", None)
        self._note_version(nid, body.get("app_ver"), body.get("platform"), body.get("device"))   # A29: the heartbeat carries it too
        if (parsed := self._parse_log_status(body.get("log"))) is not None:  # A25: the node's own log state
            self._set_log(nid, parsed[0], reason=parsed[1])
        # A8 + polish review 2026-09-11: a STATUS body never changes what a BOUND node IS. A player HUD that
        # (however it happened) sends `role: utility` used to be re-typed here without being unbound, so END /
        # PANIC skipped it (`_control` skips utility nodes) and `_finish` pulled no log from it -- a HUD silenced
        # by one status field. Only the utility HELLO (`_on_node`) may turn a node into a station; a bound
        # node's station-shaped heartbeat is ignored as a station report.
        if body.get("role") == "utility" and nid in self.node_player and nv.get("node_type") != "utility":
            self._log(nid, "status", {"ignored": "role: utility from a BOUND player node -- a hello, not a status, changes a node's type"}, t_recv)
        elif body.get("role") == "utility" or nv.get("node_type") == "utility":
            # A13.5: the station heartbeat is the ITEMS panel's whole data source and, for a control point,
            # the self-authoritative recap (owner / progress / hold_ms / capture log, utility.md §5c). The
            # player whitelist above dropped every one of these fields, so nothing MC showed came from a station.
            self.station_registry.on_heartbeat(nid, body, t_recv)
            nv["node_type"] = "utility"
            was_live = self.phase == "live"
            self._station_possession(nid, t_recv)   # F555: a live hill's own tally is the authority for its point
            ended_here = was_live and self.phase != "live"   # this beat crossed the hold target: `_finish` already ran
            # RELEASE freezes a fallback row before asking the phone to reload, but the old utility
            # socket may have one final, newer self-authoritative tally already in flight. Preserve the
            # released assignment metadata and advance only counters that this heartbeat actually names.
            if self.in_play() and (departed := self._m().departed_stations.get(nid)):
                report = self.station_registry.station_view(nid)["report"]
                self._merge_station_recap_report(departed, report)
            if not ended_here:
                self._late_station_report(nid, body, t_recv)   # F206 addendum: a station back in range during RECAP
            # F401: this heartbeat is what proves the node itself is back in Wi-Fi range, whichever match
            # it is now assigned to -- `_late_station_report`'s own guard (RECAP only, same assignment)
            # must not also gate LOAD's sync warning, which has to clear after a roll forward too.
            if nid in self._sync_pending and self._match_end_t is not None \
                    and self.nodes.get(nid, {}).get("last_seen_ms", 0) >= self._match_end_t:
                self._sync_pending.pop(nid, None)
                self._validate()
        # A8: the server's binding is authoritative — a status body's player_id never rebinds a node.
        if self.phase in ("kit", "lobby", "armed") and body.get("synced"):
            self.synced_at_lobby[nid] = True   # any node synced before it goes live keeps its own t (A5.7)
        self._log(nid, "status", body, t_recv)
        sc = self._m().scorer
        if sc and sc.node_player.get(nid) == self.node_player.get(nid):
            # after the whistle the scorer's map is frozen; a status names no player, so a phone handed over in the debrief
            # only speaks for the row it still holds (0.4.19 polish r3)
            old_rows = sc.rows() if self.phase == "recap" else None
            sc.ingest_status(nid, body, t_recv)
            if old_rows is not None and sc.rows() != old_rows:
                self._restore_recap()  # the final shot count belongs in result.rows before release
            self._push_scores()       # F265: misses change shots/accuracy only through this heartbeat
        if nv.get("node_type") != "utility" and body.get("arm_state") in ("armed", "live"):
            self._check_stale_live(nid, body.get("match_id"), t_recv)   # A34
        if nv.get("node_type") != "utility":
            self._note_orphan(nid, body, t_recv)       # bench 2026-09-17: a match this MC did not start
            self._hb_claim[nid] = (body.get("arm_state"), body.get("match_id"), t_recv)   # A47: `phones_ended`
        if nv.get("node_type") != "utility":
            self._note_end_confirm(nid, body)          # A42: this heartbeat IS the ack for the last end
        if nv.get("node_type") != "utility":
            self._check_pool(nid, body, t_recv, was_alive)              # A36
        self._changed()

    def _note_pool_life(self, nid: str, events: list[Event]) -> None:
        """A36/A37: a node's facts, read ONLY for what they say about its pool this life.

        A `respawn` starts a fresh life, so the settle window opens again. It comes from the node's
        OWN engine, the same authority as the heartbeat it qualifies. Deliberately runs BEFORE the
        parked/scorer gates that follow it: a fact parked because it names another match still tells
        us this node's gun re-spawned.

        A37 (polish-loop 2026-09-13) removed the other half of this. `hit_taken` used to retire the
        RED for the life it landed in, and that was a rule about a fact the engine only emits when
        it can ATTRIBUTE a hit (a `$HIR` latch < 1000 ms old, `spawned`, `dmg > 0`) while the POOL
        moves unconditionally on `$LCD`/`$HP` -- see `_check_pool`.

        R2-4 brings the flag back for the AMBER only, where its weakness does not matter: a missed
        `hit_taken` there costs an advisory that says "re-push before the next game", not a red that
        strands a gun running the right head. The red never reads it.

        F4 (iteration 3): the flag is CLEARED HERE, on the `respawn` that starts the life, and
        nowhere else. It used to be cleared by `_check_pool`'s life-start branch instead -- but this
        stream and the `status` stream are not ordered against each other, so a `hit_taken` that
        beat the first heartbeat of its life was written and then immediately erased, and a player
        who had been shot was judged as if they had not. One writer, on the fact that actually
        starts a life."""
        nv = self._node_view(nid)
        for ev in events:
            if ev.get("type") == "respawn":
                nv.pop("pool_life_t", None)
                nv["pool_life_hit"] = False
                nv.pop("pool_amber_pending", None)
            elif ev.get("type") == "hit_taken":
                nv["pool_life_hit"] = True

    # ---------- A36/A37: is the gun holding MORE pool than the head we pushed grants? ----------
    def _check_pool(self, nid: str, body: dict, t_recv: int, was_alive) -> None:
        """The check that caught the 2026-09-12 staleness retroactively, re-stated so that it can
        only ever make a claim the pool actually supports (A37, polish-loop 2026-09-13).

        A gun still holding a PREVIOUS head spawns into that head's pool and then says so on every
        ~2 s heartbeat for the whole match. Nothing read it. This does, once per life, against the
        `$PSET` in the bundle MC actually pushed (`frames.head_pool`) -- so per-player overrides and
        the `body_armor` perk are already baked in and there is no second arithmetic to drift.

        THE RULE, in three grades (R2-3/R2-4/R2-6, polish loop iteration 2):

          * RED, `_pool_faults`: reported hp ABOVE the compiled hp. Nothing can put more HEALTH on a
            gun than the head it is running wrote, so this is the one claim the pool can prove.
          * AMBER, `_pool_ambers`: reported armor above the compiled armor. A37 called this red too,
            and it is not proof: `compile._SIR_GRANT` (fn 9-22) and `engine.js armour_up` add armour
            mid-life, and the replayed field store (session-25eebce5) shows a body-armor node's first
            life going 70 -> 120 at +2.0 s as the baked perk arrives on `$LCD`. Whether the gun
            CLAMPS such a grant at the `$PSET` ceiling is unbenched -- see TODO-FOLLOWUP below.
          * AMBER: reported pool BELOW the compiled one, on the FIRST gun-sourced settled frame of
            the FIRST life of a match, with no `hit_taken` that life. EXCEEDS-only is blind in this
            direction, and it is a real field shape: match 1 grants 45/0, match 2 grants 100/70, and
            a gun still holding match 1's head reports 45 <= 100 in silence for the whole match. A
            later life, or any hit, has an ordinary explanation and makes NO claim.

        Both AMBERS need TWO CONSECUTIVE AGREEING frames past the settle window, the RED needs one
        (F5, iteration 3): the settle window is 2000 ms and the replayed store has a body-armor pool
        landing at +2.0 s, so a correct gun can be sampled mid-application exactly once. Nothing can
        ADD health, so a single frame of excess health is already the whole claim.

        And every grade is judged ONLY on a pool the GUN reported (`pool_src == "gun"`, R2-3).
        `engine.js` sets hp/armor from `config.health` at spawn and the gun's own pool arrives after,
        on `$LCD`/`$HP`; `$PSET` bakes the per-player `overrides.max_hp/max_armor` and the body_armor
        perk. A player overridden DOWN to 30 hp under a 45 hp config therefore reported 45 -- the
        MODEL's number -- until that first gun frame landed, and 45 > 30 is a false red every life. A
        model-sourced settled frame is NO CLAIM: the life stays unjudged and the check keeps waiting
        for a frame the gun actually authored. An app that says nothing about where its pool came
        from makes no claim either (the A36 rule for every optional field: silence is not evidence).

        TODO-FOLLOWUP: bench "does the gun clamp an fn 9-22 grant at the `$PSET` ceiling?" If it
        does, armour above the ceiling becomes provable again and can go back to red.

        The rule it replaces asked for EQUALITY and excused itself with the node's own `hit_taken`
        fact, and that pair could not be made honest:
          * the engine emits `hit_taken` only for a hit it could ATTRIBUTE (a `$HIR` latch < 1000 ms
            old, with `spawned`, `dmg > 0` -- engine.js), while the pool moves unconditionally on
            `$LCD`/`$HP`. A hit whose `$HIR` was lost or merged (protocol §2) dropped the pool with
            no fact behind it, and MC latched "THE GUN IS ON ANOTHER HEAD" onto a gun running the
            right head -- with `push_config` refused in armed/live, unclearable for the whole match;
          * and the flag was cleared by the life-start branch below, so a respawn followed by a hit
            that beat the next ~2 s heartbeat erased the excuse as well (C-1).
        An excess pool has no such second explanation: no perk, no damage and no missed fact can put
        MORE hp or armor on a gun than the head it is running wrote.

        Two deliberate silences remain, each a way this check could otherwise LIE:
          * inside `POOL_CHECK_SETTLE_MS` of the life starting -- `$SPAWN` and the head's `$PSET` are
            two BLE writes and a relay apart, and the heartbeat can be sampled between them;
          * when the head carries no readable `$PSET` (a stub compiler) or the body no integer pool.
        """
        nv = self._node_view(nid)
        if body.get("arm_state") != "live" or not body.get("alive"):
            if body.get("alive") is False:
                nv.pop("pool_life_t", None)          # dead: the next alive frame is a NEW life
            return
        if not was_alive or nv.get("pool_life_t") is None:
            nv["pool_life_t"] = t_recv
            nv["pool_life_judged"] = False
            # F4: `setdefault`, never `= False`. `_note_pool_life` writes this flag from the EVENT
            # stream, which is not ordered against `status` -- a `hit_taken` that arrived before the
            # first heartbeat of this life was erased right here, and a damaged player was then judged
            # as never shot. The `respawn` fact clears it; this branch only fills in a life that has
            # no flag at all (the first one of the match).
            nv.setdefault("pool_life_hit", False)
            nv.pop("pool_amber_pending", None)       # F5: a new life re-opens the two-frame agreement
            nv["pool_life_n"] = int(nv.get("pool_life_n") or 0) + 1
            return
        if nv.get("pool_life_judged"):
            return
        if t_recv - int(nv["pool_life_t"]) < POOL_CHECK_SETTLE_MS:
            return
        pid = self.node_player.get(nid)
        if not pid or pid not in self.players:
            return
        want = _frames.head_pool((self.bundles.get(pid) or {}).get("head"))
        hp, armor = body.get("hp"), body.get("armor")
        # Spelled out rather than looped: the comparison below is arithmetic, and a checker that
        # cannot see the narrowing is telling the truth about a body field that may be anything.
        if (want is None or not isinstance(hp, int) or isinstance(hp, bool)
                or not isinstance(armor, int) or isinstance(armor, bool)):
            return
        # R2-3: and ONLY a pool the gun itself authored. Not marking the life judged is the point --
        # the check has not run, so it stays open for the first gun-sourced frame of this same life.
        if body.get("pool_src") != "gun":
            return
        got = (hp, armor)
        tail = "RE-PUSH BEFORE THE NEXT GAME"    # R2-7: this can only be READ in play, where push is refused
        if hp > want[0]:
            nv["pool_life_judged"] = True
            # Worded as a SUSPICION, not a verdict: one ~2 s sample against one compiled frame. It is
            # red on the board because a gun on an older head is the field failure this whole
            # amendment is about, and the cure -- a re-push, which A37 also stopped this row from
            # blocking -- replaces the head and clears it.
            self._pool_ambers.pop(pid, None)
            self._pool_faults[pid] = (f"{POOL_FAULT} (REPORTS {got[0]}/{got[1]}, THIS CONFIG GRANTS "
                                      f"{want[0]}/{want[1]}, HP/ARMOR, LIKELY AN OLDER HEAD): {tail}")
            who = (self.players[pid].get("display") or pid).upper()
            sc = self._m().scorer
            self._on_feed(self._feed_alert("CONFIG", f"{who}'S GUN POOL ≠ CONFIG (REPORTS {got[0]}/{got[1]}, THIS CONFIG "
                                           f"GRANTS {want[0]}/{want[1]}, HP/ARMOR, LIKELY AN OLDER HEAD): {tail}",
                                           t_match_s=max(0, (t_recv - sc.go_live_t) // 1000) if sc else 0))
            return
        # The health is within what this head grants, so nothing here supports the red any more.
        self._pool_faults.pop(pid, None)
        # F5 (iteration 3): BOTH ambers need TWO CONSECUTIVE AGREEING gun-sourced frames past the
        # settle window, with no hit recorded either time. `POOL_CHECK_SETTLE_MS` is 2000 ms and the
        # replayed field store (session-25eebce5) has a body-armor pool landing at +2.0 s exactly --
        # so the very first frame a correct gun is judged on can be sampled mid-application (70 of
        # 120 armour, or 45/0 of a 45/70 head) and an advisory fired on a gun that is about to be
        # right. A gun that says the same smaller pool twice in a row is not mid-application. The
        # hp-above RED keeps its single-frame rule above: nothing can ADD health, so one frame of
        # excess health is already the whole claim.
        amber: str | None = None
        if armor > want[1] and not nv.get("pool_life_hit"):
            amber = (f"{_POOL_ARMOR_ADVISORY} (REPORTS {got[0]}/{got[1]}, THIS CONFIG "
                     f"GRANTS {want[0]}/{want[1]}, HP/ARMOR): {tail}")
        elif (nv.get("pool_life_n") == 1 and not nv.get("pool_life_hit")
                and (hp < want[0] or armor < want[1])):
            amber = (f"{_POOL_BELOW_ADVISORY} (REPORTS {got[0]}/{got[1]}, THIS CONFIG "
                     f"GRANTS {want[0]}/{want[1]}, HP/ARMOR): {tail}")
        if amber is not None:
            if nv.get("pool_amber_pending") == list(got):
                nv["pool_life_judged"] = True
                nv.pop("pool_amber_pending", None)
                self._pool_ambers[pid] = amber
            else:
                # The first of the pair. The life stays UNJUDGED on purpose: the check has not made a
                # claim yet, and the frame that settles it is the next one of this same life.
                nv["pool_amber_pending"] = list(got)
            return
        nv.pop("pool_amber_pending", None)
        nv["pool_life_judged"] = True
        if got == want:
            # The only POSITIVE evidence this check ever gets: the gun reported exactly the pool the
            # head grants. A damaged later life proves nothing either way, so it clears nothing.
            self._pool_ambers.pop(pid, None)

    # ---------- A34: a phone that comes back still LIVE in a match MC has already retired ----------
    _ENDED_KEEP = 16

    def _record_ended(self, match_id: str | None, recap: RecapView | None, players: dict[str, Player] | None,
                      *, aborted_seq: int | None = None) -> None:
        """Remember a retired match so a late phone can still be told how (and that) it ended. `aborted_seq` marks a
        start that was aborted before go-live (F529): a late phone is told to abort that seq, never to end."""
        if not match_id:
            return
        self._ended.pop(match_id, None)
        si = self._m().head or {}
        # F471: the match's own config and go-live time, so a late recreate of its archive row never takes the next game's
        self._ended[match_id] = {"recap": recap, "players": dict(players) if players else None,
                                 "released": bool(self.match and self.match.scorer
                                                  and self.match.scorer.match_id == match_id and self.match.released),
                                 "ended_ms": self.now_ms(),
                                 "config": copy.deepcopy(self.config),
                                 "go_live_t": si.get("go_live_t", 0) if si.get("match_id") == match_id else 0,
                                 "aborted_seq": aborted_seq}
        # F531: aborted and superseded starts are capped apart from real ends, so a run of RESCHEDULEs can never evict
        # the finished match a late phone still needs to be told about
        for aborted in (True, False):
            rows = [m for m, e in self._ended.items() if is_aborted_row(e) == aborted]
            for old in rows[:-self._ENDED_KEEP]:
                self._ended.pop(old, None)

    def _check_stale_live(self, nid: str, mid: str | None, t_recv: int) -> None:
        """Field 2026-09-12: a phone dropped off the Wi-Fi at the whistle, came back a minute later still
        LIVE in the match everyone else had finished, and MC -- already on the next KIT -- had nothing that
        told it. The status heartbeat is the moment we KNOW it is reachable and wrong, so the answer goes
        out from here: `control{end, match_id}` (+ that match's `result` if we hold one, + the current
        `start` if a new match is already scheduled, so it hot-joins per E5). Never for a node reporting
        the CURRENT match while MC is armed/live -- that is a phone doing its job."""
        current = self.current_match_id()
        if mid:
            if mid == current:
                return
            if mid not in self._ended:
                # Round-1 polish review 2026-09-12: this used to be skipped whenever `current is None`,
                # which is exactly the state a RESTARTED MC is in -- `_ended` empty, phase `muster`, so
                # `current` is None and the first heartbeat off a phone playing a REAL match was answered
                # with `control{end}`: MC ended a live game because it had forgotten it. Only a match MC
                # KNOWS it retired may be reconciled; one it cannot account for (another session's, or
                # its own from before a restart) is left strictly alone.
                return
        elif current is not None:
            return              # no match_id and MC is running one: an old app, not a stale phone
        elif not self._ended:
            # Round-3 T1-A, the same hole the round-1 review closed for a NAMED match: with no
            # `match_id` on the heartbeat AND nothing running, `current` is None and this fell
            # through to `control{end}` -- so a RESTARTED MC (empty `_ended`, phase `muster`) would
            # end a real, running game reported by an older app, for exactly the reason it must not
            # end a named one: it cannot account for the match. MC may only reconcile a match it
            # KNOWS it retired, and with the ledger empty it has retired none.
            #
            # Unreachable from today's app -- `transport.js` always stamps `match_id` -- which is
            # precisely why both shapes are pinned in `test_mc_stale_live`: the only thing that can
            # reach this branch is an older build, on the field, mid-match.
            return
        last = self._stale_told.get((nid, mid))
        if last is not None and t_recv - last < STALE_LIVE_RETELL_MS:
            return
        self._stale_told[(nid, mid)] = t_recv
        self._reconcile_stale_live(nid, mid)

    def _reconcile_stale_live(self, nid: str, mid: str | None) -> None:
        ended = self._ended.get(mid) if mid else None
        aborted_seq = ended.get("aborted_seq") if ended else None
        if isinstance(aborted_seq, int):
            # F529 (bench 2026-10-16): this match never went live. An `end` for it put the phone in RESULTS PENDING
            # with no recap ever to come, so a phone that missed the ABORT is told the abort again: ARMED goes back
            # to LOBBY, and a phone already LIVE for that seq takes it as a recall (A2). It is not an end delivery.
            # `match_id` lets a phone ignore it when it already holds another match under the same seq.
            self.net.push(nid, "control", {"cmd": "abort_start", "seq": aborted_seq, "match_id": mid})
        else:
            body: dict = {"cmd": "end"}
            if mid:
                body["match_id"] = mid
            ok = self.net.push(nid, "control", body)
            if mid:
                # A42: A34's push and A42's retry are the SAME delivery. Recording it here is what stops the
                # two pushing in the same breath (this fires from the heartbeat, `_retry_end_delivery` from
                # the tick 2 Hz later) and what makes the operator's try counter the truth.
                self._end_delivery_tried(nid, mid, ok is not False)
        pid = self.node_player.get(nid)
        p = self.players.get(pid) if pid else None
        current_match = (self.match if self.phase == "recap" and self.match is not None
                         and self.match.scorer is not None and self.match.scorer.match_id == mid else None)
        if current_match is not None and current_match.released and self._restore_recap(push=False):
            # F633: the recap as it stands, never the stored copy. A node outside the whistle roster is the one that is
            # told here (a whistle phone still reporting live owes its end facts); a move is news for every phone.
            self._push_result()
        recap = ((self.last_recap if current_match.released else None) if current_match else
                 (ended.get("recap") if ended and ended.get("released") else None))
        told_result = False
        current_pending = current_match is not None and not current_match.released
        roster = (current_match.played if current_match else ended.get("players") if ended else None) or self.players
        if (p and recap and not current_pending and (current_match or ended) and p["player_id"] in roster
                and not (current_match and self._sync_owes(nid))):   # A83: it ends first, and drains before its result
            self.net.push(nid, "result", self._result_body(recap, p, match_id=mid, roster=roster))
            told_result = True
        # The `start` is the E5 hot join, and it is NOT sent in the same breath as a `result`: `startAt`
        # CLEARS `this.result` on a new match (`app/src/engine.js`), so the phone would end M1 and hot-join
        # M2 without ever showing M1's outcome -- which is the whole thing A34 exists to deliver. A node
        # told how its match ended hot-joins on the normal hello/welcome path instead, which carries
        # `start` anyway. Gated on `p` for a second reason: an UNBOUND node has no roster row and no
        # scorer entry, so handing it a start would spawn it into the match under a stale `player_num`
        # that `_next_num` may since have given to somebody else (round-1 polish review 2026-09-12).
        if (p and not told_result and self._m().head and not self.is_adopted() and self.in_play()
                and not self._hot_join_withheld(p, nid)):
            self.net.push(nid, "start", self._start_body())
        who = (p or {}).get("display") or nid
        text = (f"{who}'S PHONE CAME BACK ON A START THAT NEVER WENT LIVE: TOLD TO ABORT" if isinstance(aborted_seq, int)
                else f"{who}'S PHONE CAME BACK STILL LIVE IN AN ENDED MATCH: TOLD TO END")
        self._on_feed(self._feed_alert("RECONCILED", text, t_match_s=0))

    # ---------- Bench 2026-09-17: a restarted MC resumes the match in play ----------
    # MC was restarted during a LIVE match. The new process came up in MUSTER, both phones stayed LIVE in
    # the old match, and MC could neither recognise nor end it (A34's rule: never end a match MC cannot
    # account for). A crash, a laptop lid or a restart can all do this on the field, so the snapshot now
    # carries the running match and the new process picks it up (`resume_match`). With no snapshot the
    # phones' heartbeats are the only record, and the operator decides (`orphan_match_view`).
    def _settle_replayed(self, sc: Scorer, *, alerts: dict | None, forget_transient_cap: bool) -> None:
        """What a freshly REPLAYED scorer needs before it goes live, shared by `_build_scorer` (a resume) and
        `_rescore_clock_gap` (F474) so the two cannot drift apart: forget a cap only the `t`-order replay passed,
        take what the field was already told, and wire the live callbacks."""
        if forget_transient_cap and sc.limit_reached_t is not None:
            # F363: the live scorer takes facts in ARRIVAL order, and it never reached the cap (no
            # `cap_recv` in the snapshot, none from `_arrival_cap_recv`). The `t`-order replay above can pass
            # the cap for a moment (a clock jump, then a team kill takes it back). That is not a whistle the
            # field heard, so forget it: the resume must not end the match on it, and a real cap reached
            # later must still end the match.
            sc.forget_limit()   # #3 slice 2: the scorer owns its announced set (F363, and the hold-target mirror)
        # F362 (k): the replay skips the match-state alerts of every stale fact, so take what the field was
        # already told from the snapshot. An older snapshot without it: take it from the board.
        if isinstance(alerts, dict):
            sc.restore_match_state_alerts(alerts)
        else:
            sc.prime_match_state_alerts()
        sc.node_player = self.node_player
        self._wire_live(sc)

    @staticmethod
    def _scores_possession(nid: str, ev: Mapping[str, Any], evicted: set[str]) -> bool:
        """F482, written once (#3 slice 2): a possession tally skips the scorer's player gate, so an EVICTED phone's
        would score live while every replay drops it (marked at arrival). It is stored only, never scored: live, in a
        batch, or into the retired match. Every other fact scores as before."""
        return not (ev.get("type") in ("possession", "own_change", "hill_tally") and nid in evicted)

    def _wire_live(self, sc: Scorer) -> None:
        """#3 slice (2026-10-10): the LIVE callbacks (a resume, a clock-gap rescore, a reconcile's adopted scorer and a
        fresh start all wire the same set). The cap callback names the scorer that fired it: a Scorer outlives the
        Session's pointer to it (a recap's frozen scorer, a scorer replaced by a re-start), and a late fact ingested into
        one of those would otherwise end the match that is running NOW."""
        self._wire(sc, live=True)

    def _wire(self, sc: Scorer, *, live: bool) -> None:
        """The ONE place a Scorer's callback set is written, live or muted (Opus r1): a new callback added here reaches
        both, so a retired scorer can never leak one into the next match."""
        if live:
            sc.on_feed = self._on_feed
            sc.on_alert = self._alert
            sc.on_feedback = lambda pid, body: self._feedback(pid, body)
            sc.on_limit = lambda t, _sc=sc: self._on_scorer_limit(t, _sc)
        else:
            sc.on_feed = lambda e: None
            sc.on_alert = lambda kind, scope, extra: None
            sc.on_feedback = lambda pid, body: None
            sc.on_limit = lambda t: None

    def _scorer_from_config(self, match_id: str, go_live_t: int, node_player: dict[str, str]) -> Scorer:
        """A Scorer for the current config and roster, with no callbacks yet (`_wire_live` adds them)."""
        scoring = self.config.get("scoring") or {}
        sc = Scorer(match_id, go_live_t, self.config.get("time_limit_s"), self.config["mode"], self.players,
                    self.teams, node_player, self.synced_at_lobby, now_ms=self.now_ms,
                    frag_limit=scoring.get("frag_limit"), win_by=scoring.get("win_by"),
                    hold_target_s=scoring.get("hold_target_s"), clock_watch=self.clock_watch)
        sc.game_byte = self._game_byte()   # A88: the byte this match's hills tally under (a resume passes the saved one)
        return sc

    def _scorer_like(self, old: Scorer, *, players: dict | None = None, node_player: dict[str, str] | None = None,
                     win_by=None, frag_limit=None, hold_target_s=None, same_limits: bool = True) -> Scorer:
        """A Scorer for `old`'s match (its id, start, length, mode, teams, lobby sync and clock watch), with no
        callbacks. `same_limits` copies old's win rule and limits; a probe passes its own instead."""
        if same_limits:
            if (win_by, frag_limit, hold_target_s) != (None, None, None):
                raise ValueError("_scorer_like: pass same_limits=False to set limits")   # never dropped silently
            win_by, frag_limit, hold_target_s = old.win_by, old.frag_limit, old.hold_target_s
        new = Scorer(old.match_id, old.go_live_t, old.time_limit_s, old.mode,
                     players if players is not None else old.players, list(old.teams.values()),
                     node_player if node_player is not None else dict(old.node_player), old.synced_at_lobby,
                     now_ms=self.now_ms, win_by=win_by, frag_limit=frag_limit, hold_target_s=hold_target_s,
                     clock_watch=old.clock_watch)
        new.clock_trusted = old.clock_trusted   # milestone review: an adopted match stays untrusted through a rescore
        new.game_byte = old.game_byte           # A88: the match's own byte, never the next match's (a replay after a push)
        if same_limits:   # F555: a station's hill tally is not a stored fact, so a replay cannot rebuild it: it carries over
            new.station_possession_ms = {site: dict(per) for site, per in old.station_possession_ms.items()}
            new.station_seen_ms = dict(old.station_seen_ms)
            new.station_pre_end = {site: dict(per) for site, per in old.station_pre_end.items()}
            new.station_history = {site: [(at, dict(per)) for at, per in rows] for site, rows in old.station_history.items()}
            new.station_unverified = set(old.station_unverified)
        return new

    def _build_scorer(self, match_id: str, go_live_t: int, node_player: dict[str, str],
                      joined_t: dict[str, int] | None = None, *, cap_recv: int | None = None,
                      derive_cap: bool = False, alerts: dict | None = None,
                      station_ms: dict[str, dict] | None = None, clock_trusted: bool = True,
                      station_seen: dict | None = None, station_pre_end: dict | None = None,
                      station_history: dict | None = None, saved_ms: int | None = None,
                      station_unverified: list | None = None, game_byte: int | None = None) -> Scorer:
        """A scorer for a match this process did not schedule, replayed from the stored facts.

        The replay runs with no callbacks (no cue re-fires at a player), and with the ARMED node map merged
        in, because the facts are keyed by node and no phone has said hello to this process yet. The
        live scorer then reads the Session's own map, as `_schedule`'s does."""
        sc = self._scorer_from_config(match_id, go_live_t, {**node_player, **self.node_player})
        if game_byte is not None:
            sc.game_byte = game_byte   # A88: before the replay, so the stored hill tallies match the match's own byte
        sc.clock_trusted = clock_trusted   # milestone review: before the replay, so no reading is capped by a guessed clock
        sc.joined_t = dict(joined_t or {})       # A63: the snapshot's hot joiners (not in any stored fact)
        facts = self._match_facts(match_id)
        # F356: the replay runs in `t` order, but "did this team kill arrive after the whistle" is an ARRIVAL
        # fact. The snapshot's `cap_recv` wins (keep the first); else, when the snapshot predates the whistle
        # (its post-whistle write was lost), find it the way the live scorer did, in arrival order.
        sc.cap_recv = cap_recv
        if sc.cap_recv is None and derive_cap:
            sc.cap_recv = self._arrival_cap_recv(sc, self._match_facts(match_id, arrival=True))
        base = dict(sc.node_player)
        for r in facts:
            self._replay_ingest(sc, r, base)
        # F555: the hills' readings are not facts. The snapshot's validated readings (a hill RELEASED in play included),
        # then each assigned hill's persisted tally (`_keep_tally`), which may have grown after the snapshot.
        # milestone round 3: the snapshot's readings, their receipt times and the pre-END readings go back as they were (a
        # replay through station_possession would re-open the late window), before the persisted tallies are fed
        for site, per in (station_ms or {}).items():
            sc.station_possession_ms[str(site)] = {tid: ms for tid, ms in sc._hold_readings(per)}
        sc.station_seen_ms = {str(k): int(v) for k, v in (station_seen or {}).items() if isinstance(v, int) and not isinstance(v, bool)}
        sc.station_pre_end = {str(k): {tid: ms for tid, ms in sc._hold_readings(v)} for k, v in (station_pre_end or {}).items()
                              if isinstance(v, dict)}
        sc.station_history = {}
        for k, rows in (station_history or {}).items():   # Codex r4: valid rows in receipt order, capped; an empty row is a base
            got_rows = sorted([(row[0], per) for row in (rows if isinstance(rows, list) else ())
                              if isinstance(row, list) and len(row) == 2 and isinstance(row[0], int)
                              and not isinstance(row[0], bool) and isinstance(row[1], dict)
                              and (per := {tid: ms for tid, ms in sc._hold_readings(row[1])}) is not None], key=lambda r: r[0])
            # Codex pass 2026-11-07: an empty row is the in-play base of a hill heard with nothing banked, so it counts
            # only before the first row with a reading (`station_possession` writes it nowhere else)
            first = next((i for i, (_at, per) in enumerate(got_rows) if per), len(got_rows))
            got_rows = got_rows[:first][-1:] + [r for r in got_rows[first:] if r[1]]
            if len(got_rows) > STATION_HISTORY_MAX:
                got_rows = got_rows[:1] + got_rows[-(STATION_HISTORY_MAX - 1):]
            if got_rows:
                sc.station_history[str(k)] = got_rows
        for k, at in sc.station_seen_ms.items():
            # Codex pass round 2: a snapshot from before that fix holds the empty base as a receipt time and an empty
            # pre-END reading, with no history row; rebuild the row, or a whistle moved earlier drops the hill. An empty
            # pre-END reading means no in-play reading ever had points, so the row goes first.
            rows = sc.station_history.get(k, [])
            if sc.station_pre_end.get(k) == {} and not any(r_at <= at for r_at, _per in rows):
                sc.station_history[k] = [(at, {})] + rows
        sc.station_unverified |= {str(s) for s in (station_unverified or ()) if isinstance(s, (str, int)) and not isinstance(s, bool)}   # F586
        for nid in list(self.station_registry.stations):
            if (got := self._station_hold(nid)) is not None:
                site, hold, seen = got
                if seen is None and site in sc.station_seen_ms:
                    continue   # Codex r4 round 2: the snapshot already holds this hill's timed reading; an undated tally adds nothing
                if seen is None:
                    # milestone round 4: a tally saved before round 3 has no receipt time. MC received it at or before the
                    # snapshot was written, so it counts as heard then. Saved after the whistle, it may hold post-END time
                    # and nothing shows MC heard it in play (Codex r4): unverified, the phones decide the site. No history
                    # row is kept for a guessed time, so a whistle moved earlier falls back to the time-played clamp.
                    seen = saved_ms if saved_ms is not None else self.now_ms()
                    if sc.end_t is not None and seen > sc.end_t:
                        for table in (sc.station_possession_ms, sc.station_seen_ms, sc.station_pre_end, sc.station_history):
                            table.pop(site, None)
                        sc.station_unverified.add(site)
                        continue
                    had_history = site in sc.station_history
                    sc.station_possession(site, hold, seen_ms=seen)
                    if not had_history:
                        sc.station_history.pop(site, None)
                else:
                    sc.station_possession(site, hold, seen_ms=seen)
        self._settle_replayed(sc, alerts=alerts, forget_transient_cap=derive_cap and sc.cap_recv is None)
        return sc

    def _import_facts(self, match_id: str, store_path: object) -> None:
        """Copy one match's envelopes from the OLD process's store file into this one.

        Each process writes its own `session-<id>.sqlite`, so the facts the phones sent before the restart
        are in another file. After the copy, every later replay (`_reconcile_end`, the archive row) reads
        one store, as it does for a match that never saw a restart."""
        if not self.store or not isinstance(store_path, str) or not store_path:
            return
        old_path = Path(store_path)
        if old_path == Path(getattr(self.store, "path", "")) or not old_path.exists():
            return
        try:
            from .store import Store
            old = Store("resume", old_path, read_only=True)   # F-2026-09-17e: never write to it
            try:
                rows = old.events(match_id=match_id)
            finally:
                old.close()
            for r in rows:
                self.store.log(r["node_id"], r["kind"], r["seq"], r["t"], r["t_recv"], r["match_id"],
                               r["parked"], r["body"])
        except Exception:
            import logging
            logging.getLogger("brx.mc").exception("could not read the facts from %s (resume scores from here)",
                                                  store_path)
            # Polish review: the log line above is easy to miss. `resume_match` still says "RESUMED THE
            # MATCH IN PLAY" right after this, which reads as an ordinary resume -- the operator needs a
            # LOUD, separate line saying the old facts are gone and scores are starting from zero.
            self._on_feed(self._feed_alert("NOTE", "MC RESTARTED. COULD NOT READ THE OLD SESSION'S FACTS: SCORES START FROM ZERO",
                                           t_match_s=0))

    def resume_match(self) -> str | None:
        """Pick up the match the snapshot says was in play. Call once the store is attached.

        Returns the phase it resumed into, or None when there was nothing to resume. Rules:
          * the clock is still before the end: restore ARMED or LIVE, the scorer rebuilt from the stored
            facts, so heartbeats for this match are the current match and the whistle and recap work;
          * the end has passed (the time limit, or a frag cap the stored facts reach): finish it, so the
            recap is built, the archive row written, and A34/A42 end any phone still live in it.
        Nothing is pushed here. A re-hello carries the SAME `start` (same match and seq, a no-op on a phone
        in play) and never a config or frames (`lobby_pushed` stays false). F703: a node that did not play its player
        before the restart (a late joiner, a swapped-in phone) still hot-joins: `Match.resumed_push` and the pinned hit
        plan come back from the snapshot, and `_hot_join_open` gives that node frames compiled on the match's own config
        and plan."""
        m, self._resume_pending = self._resume_pending, None
        if not isinstance(m, dict):
            return None
        parsed = parse_snapshot(m, self.players)
        head = parsed.head
        cfg = parsed.config
        if head is None or cfg is None:
            import logging
            logging.getLogger("brx.mc").warning("session snapshot names a match MC cannot read -- not resumed")
            return None
        if self.phase not in ROSTER_PHASES or self._m().head:
            return None
        mid, go, seq = head["match_id"], head["go_live_t"], head["seq"]
        self.config = cast(GameConfig, cfg)
        self.config["health"] = _compile.normalize_health(self.config.get("health"))   # S45: same legacy fill as restore_snapshot()
        if self.config.get("environment") not in ("indoor", "outdoor"):
            self.config["environment"] = "outdoor"         # F546: the same venue repair as restore_snapshot()
        # F469 round 3: the saved match's own config gets the same KOTH hold-target check as the restore, so a malformed
        # one never reaches the scorer
        sc = self.config.get("scoring")
        if isinstance(sc, dict) and "hold_target_s" in sc and not (
                self.config.get("mode") in OBJECTIVE_MODES and _check.hold_target_ok(sc["hold_target_s"])):
            sc.pop("hold_target_s", None)
        raw_players = m.get("players")
        players: dict = raw_players if isinstance(raw_players, dict) else {}
        node_player = parsed.node_player
        match_nodes = dict(node_player)     # carried into this process's own snapshots
        raw_sal = m.get("synced_at_lobby")
        for nid, synced in (raw_sal.items() if isinstance(raw_sal, dict) else ()):
            if isinstance(nid, str) and synced is True:
                self.synced_at_lobby[nid] = True
        self.clock_watch.restore(m.get("clock_suspect"))       # F474
        if isinstance(m.get("bundles"), dict):
            self.bundles = m["bundles"]
        if isinstance(m.get("acks"), dict):
            self.acks = m["acks"]
        if parsed.invalid_departed:
            import logging
            logging.getLogger("brx.mc").warning(
                "session snapshot has %d invalid or duplicate departed station row(s) -- ignored",
                parsed.invalid_departed)
        self._import_facts(mid, m.get("store_path"))
        self.start_seq = max(self.start_seq, seq)
        self._scheduled_ids.add(mid)
        self._game_no_started = True
        played = {pid: cast(Player, dict(p)) for pid, p in players.items() if isinstance(p, dict)} or \
            {pid: p.copy() for pid, p in self.players.items()}
        self._end_delivery, self._end_delivery_told = {}, None
        raw_joined = m.get("joined_t")
        joined = {p: t for p, t in (raw_joined.items() if isinstance(raw_joined, dict) else ())
                  if isinstance(p, str) and isinstance(t, int) and not isinstance(t, bool)}
        cap_recv = m.get("cap_recv")
        cap_recv = cap_recv if isinstance(cap_recv, int) and not isinstance(cap_recv, bool) else None
        raw_sp = m.get("station_possession")
        station_ms = {str(site): per for site, per in (raw_sp.items() if isinstance(raw_sp, dict) else ())
                      if isinstance(per, dict)}
        scorer = self._build_scorer(mid, go, node_player, joined, cap_recv=cap_recv,
                                    derive_cap=not m.get("adopted"),
                                    alerts=m.get("alerts") if isinstance(m.get("alerts"), dict) else None,
                                    station_ms=station_ms, clock_trusted=not m.get("adopted"),
                                    station_seen=m.get("station_seen") if isinstance(m.get("station_seen"), dict) else None,
                                    station_pre_end=m.get("station_pre_end") if isinstance(m.get("station_pre_end"), dict) else None,
                                    station_history=m.get("station_history") if isinstance(m.get("station_history"), dict) else None,
                                    station_unverified=m.get("station_unverified") if isinstance(m.get("station_unverified"), list) else None,
                                    game_byte=m.get("game_byte") if type(m.get("game_byte")) is int else None,
                                    saved_ms=m.get("_saved_ms") if isinstance(m.get("_saved_ms"), int) else None)
        match = Match.begin(head, scorer, played, match_nodes, current=parsed.current_nodes,
                            evicted=parsed.evicted_nodes, unbound=parsed.unbound_nodes,
                            departed_stations=parsed.departed_stations)
        self.match = match
        if m.get("finished") is True:
            raw_sync = m.get("sync_nodes")
            saved_ms = m.get("_saved_ms")
            for nid, row in (raw_sync.items() if isinstance(raw_sync, dict) else ()):
                if not isinstance(nid, str) or not isinstance(row, dict):
                    continue
                changed = row.get("changed_t")
                if not isinstance(changed, int) or isinstance(changed, bool):
                    continue
                age_ms = row.get("idle_ms")
                if not isinstance(age_ms, int) or isinstance(age_ms, bool) or age_ms < 0:
                    age_ms = max(0, (saved_ms if isinstance(saved_ms, int) else self.now_ms()) - changed)
                match.sync_nodes[nid] = {"received": row.get("received") is True,
                                         "status_received": row.get("status_received") is True, "changed_t": changed,
                                         "changed_mono": self.mono_ms() - age_ms}
            match.finalised = m.get("finalised") is True
            winner = m.get("final_winner")
            match.final_winner = copy.deepcopy(winner) if isinstance(winner, dict) else None
            match.released = (m.get("released") is True or match.finalised or match.final_winner is not None)
            # A persisted release awaits reconnects. The socket server starts after resume_match.
            # Never replay the in-process victory cue after a restart.
            match.release_pending = False
            match.result_changed = m.get("result_changed") is True
            match.end_reason = m.get("end_reason") if isinstance(m.get("end_reason"), str) else None
            self.end_reason = match.end_reason
            end_t = m.get("end_t")
            scorer.set_end(end_t if isinstance(end_t, int) and not isinstance(end_t, bool) else self.now_ms())
            reason = m.get("release_reason")
            match.release_reason = (cast(ReleaseReason, reason) if reason in _RELEASE_REASONS else
                                    "finalise" if match.finalised else "sync" if match.released else None)
            match.score_pending = m.get("score_pending") is True
            if not match.released and not match.score_pending:
                # The bounded wait resumes with the time it had left at the write, less the time MC was down, by the wall
                # clock: a step back counts as none, a step forward as time down (it can release early, the safe way, as
                # the sync rows' idle age does). A snapshot from before the bound is timed from end_t.
                due_in = m.get("release_due_in_ms")
                if not isinstance(due_in, int) or isinstance(due_in, bool) or due_in < 0:
                    due_in = max(0, SYNC_STUCK_S * 1000 - max(0, self.now_ms() - (scorer.end_t or self.now_ms())))
                elif isinstance(saved_ms, int) and not isinstance(saved_ms, bool):
                    due_in = max(0, due_in - max(0, self.now_ms() - saved_ms))
                match.release_due_mono = self.mono_ms() + due_in
            frozen = m.get("frozen_stations")
            if isinstance(frozen, list):
                match.frozen_stations = [row for raw in frozen
                                         if (row := snapshot_departed_station(raw)) is not None]
            raw_whistle = m.get("whistle_base")
            whistle = ({nid: pid for nid, pid in raw_whistle.items()
                        if isinstance(nid, str) and isinstance(pid, str) and pid in played}
                       if isinstance(raw_whistle, dict) else dict(node_player))
            scorer.node_player = dict(whistle)
            match.whistle(whistle)
            self._finish(resuming=True)
            match.played = played
            if mid not in self._ended:
                self._record_ended(mid, self.last_recap, played)
            else:
                self._ended[mid]["recap"] = self.last_recap
                self._ended[mid]["released"] = match.released
            self._resume_end_delivery(mid, whistle, m.get("_end_delivery_saved", m.get("end_delivery")),
                                      m.get("_end_delivery_told"))
            if mid in self._ended:
                self._ended[mid]["players"] = dict(played)
            self._changed()
            self.persist_now()
            return "recap"
        # F703: the match in play keeps its push for a node that did not play before the restart. Without it a player
        # added after the restart got the `start` in the welcome and no frames, so the phone went live with no head on its
        # gun. The pin is this match's own (A17). A saved pin MC cannot read keeps the resume closed, as before F703: a
        # joiner compiled on a re-derived plan could hold a table the armed guns do not. A null pin is the compiler's own
        # answer (the real one always returns a plan; `FakeCompiler` returns None), so it stays None.
        raw_plan = m.get("hit_plan")
        pin = _ha.Plan.from_json(raw_plan) if raw_plan is not None else None
        match.resumed_push = (m.get("lobby_pushed") is True and not m.get("adopted")
                              and (raw_plan is None or pin is not None))
        match.resumed_nodes = dict(match_nodes)
        self._pinned_hit_plan = pin if match.resumed_push else None
        # A snapshot can land between the END push and the whistle's RECAP write.
        self._resume_end_delivery(mid, match_nodes, m.get("_end_delivery_saved", m.get("end_delivery")),
                                  m.get("_end_delivery_told"))
        self._clear_claims()      # O10: a Stick's count is only valid for the arm since this start (the game byte wraps)
        if self.store:
            try:
                snap = dict(self.config)
                snap["_heads"] = {pid: (b or {}).get("head", []) for pid, b in self.bundles.items()}
                self._archive("match_started", mid, snap, go)
            except Exception:
                pass
        now = self.now_ms()
        tl = self.config.get("time_limit_s")
        # F451 (chaos 2026-10-03): a match the snapshot saw LIVE stays LIVE. A wall clock that stepped back since
        # (WSL2 TimeSync, an NTP step) put `now` before go-live, and the resume re-armed a match the phones were playing.
        # `tick()` writes the snapshot at the LIVE flip, so a crash just after it carries the flag too.
        went_live = m.get("live") is True
        if self._promote_phase(go, max(now, go) if went_live else now) == "armed":
            # F-2026-09-17e: `_schedule()` queues the VIP role announcement for go-live; a resume that
            # lands back in ARMED (the restart beat the countdown) skipped this, so a resumed match's
            # VIP never heard it.
            self._queue_roles_for_live()
        # A47 review: a phone that still heartbeats this match is proof it is in play (read before the
        # orphan list forgets it). `tick()` can run this after phones have said hello.
        still_played = bool(self._fresh_orphans(mid))
        adopted = bool(m.get("adopted"))
        self._orphans = {n: o for n, o in self._orphans.items() if o["match_id"] != mid}
        # F-2026-09-17d: no age cap used to mean a snapshot from hours or days ago (a crash, a laptop
        # lid) resumed straight into ARMED/LIVE -- an UNTIMED config has no clock of its own to catch
        # this. Bound: twice the time limit, or one hour for an untimed match.
        saved_ms = m.get("_saved_ms")
        bound_ms = (2 * tl * 1000) if tl else 3_600_000
        too_old = isinstance(saved_ms, int) and (now - saved_ms) > bound_ms
        past_clock = bool(tl and now >= go + tl * 1000 + 5000)
        if adopted and (scorer.limit_reached_t is not None or too_old or past_clock):
            # A47 review: an ADOPTED match was never scored on a config MC holds (`adopt_orphan`), so its
            # limits and its age are the operator's draft, not the phones' rules. Finishing it here armed
            # the end delivery at phones still playing it. The phones end themselves, or the operator does.
            self._on_feed(self._feed_alert("NOTE", "MC RESTARTED. RESUMED A MATCH THIS MC DID NOT START. MC DOES NOT END IT "
                                           "ON A LIMIT IT CANNOT CONFIRM: PRESS END IF THE PHONES HAVE STOPPED",
                                           t_match_s=max(0, (now - go) // 1000)))
        elif too_old and not tl and not past_clock and still_played and scorer.limit_reached_t is None:
            # A47 review: the one-hour bound for an UNTIMED match is a guess about a crash long ago. A phone
            # that heartbeats this match right now says the guess is wrong, so do not end it under them.
            self._on_feed(self._feed_alert("NOTE", "MC RESTARTED. THE SAVED MATCH IS OVER AN HOUR OLD BUT A PHONE STILL PLAYS IT: "
                                           "RESUMED. PRESS END WHEN IT IS OVER",
                                           t_match_s=max(0, (now - go) // 1000)))
        elif scorer.limit_reached_t is not None:
            scorer.set_end(scorer.limit_reached_t)
            # Low (brx1 review of acfe6c69): this used to say frag_limit and FRAG LIMIT unconditionally,
            # so a koth match whose HOLD TARGET was reached while MC was down resumed mislabelled.
            hold_ended = scorer.win_by == "objective"
            self.end_reason = "hold_target" if hold_ended else "frag_limit"
            self._finish()
            label = ("SCORE TARGET" if self.config.get("mode") in OWNERSHIP_SCORED_MODES else "HOLD TARGET") if hold_ended else "FRAG LIMIT"
            self._on_feed(self._feed_alert("RESUMED", f"MC RESTARTED. THE MATCH REACHED ITS {label} WHILE MC WAS DOWN: RECAP BUILT",
                                           t_match_s=0))
        elif too_old or past_clock:
            self.end_reason = "time"
            self._finish()
            self._on_feed(self._feed_alert("RESUMED", "MC RESTARTED. THE MATCH ENDED WHILE MC WAS DOWN: RECAP BUILT",
                                           t_match_s=0))
        else:
            self._on_feed(self._feed_alert("RESUMED", "MC RESTARTED. RESUMED THE MATCH IN PLAY",
                                           t_match_s=max(0, (now - go) // 1000)))
        if self.in_play():
            # The restored powerup schedule is adopted NOW, not on the first tick, in EVERY branch that leaves the match
            # in play (an adopted match and an old untimed one too, Opus review): between the two the console showed a
            # powerup station with no item state (CI red at f17115f9, the T2 restart guard), and the snapshot written
            # just below carried no schedule, so a second crash before the first tick lost a taken item for good. The
            # station pushes it makes go nowhere until the stations say hello again, which is when they are re-told.
            self.powerup_ledger.tick(now)
        self._changed()
        self.persist_now()
        return self.phase

    def _note_orphan(self, nid: str, body: dict, t_recv: int) -> None:
        """Track a phone that reports ARMED/LIVE in a match this MC did not start and never retired.

        F261, bench 2026-09-18: a FRESH MC (restarted with no roster, the field case of MC coming up on a
        different laptop) has no `node_player` binding for anyone, so requiring one here dropped the orphan
        on every heartbeat -- exactly the scenario the feature exists for. The node need not be bound;
        `adopt_orphan` creates the binding when the operator resumes. Every heartbeat restates the claim,
        so anything else clears it."""
        arm, mid = body.get("arm_state"), body.get("match_id")
        if (arm in ("armed", "live") and isinstance(mid, str) and mid
                and mid not in self._scheduled_ids and mid not in self._ended
                and mid != (self._m().head or {}).get("match_id")):
            t_minus = body.get("t_minus_ms")
            gb = body.get("game_byte")
            # X2: the advert byte the phone plays this match under. An older phone omits it (None).
            self._orphans[nid] = {"match_id": mid, "arm_state": arm, "t": t_recv,
                                  "t_minus_ms": t_minus if isinstance(t_minus, int) and t_minus >= 0 else None,
                                  "game_byte": gb if isinstance(gb, int) and not isinstance(gb, bool)
                                  and 1 <= gb <= 255 else None}
        else:
            self._orphans.pop(nid, None)

    def _fresh_orphans(self, match_id: str | None = None) -> dict[str, dict]:
        # F261: no `nid in self.node_player` gate here either -- an unbound node's orphan claim is the one
        # a fresh MC most needs to see. `orphan_match_view` already falls back to the node id when it has
        # no player display name.
        now = self.now_ms()
        return {nid: o for nid, o in self._orphans.items()
                if now - o["t"] <= STALE_AFTER_MS
                and not (self.nodes.get(nid) or {}).get("stale")
                and (match_id is None or o["match_id"] == match_id)}

    def orphan_match_view(self) -> OrphanMatchView | None:
        """`State.orphan_match`: the unknown match most bound phones report. Absent when there is none."""
        fresh = self._fresh_orphans()
        if not fresh:
            return None
        by_match: dict[str, list[str]] = {}
        for nid, o in fresh.items():
            by_match.setdefault(o["match_id"], []).append(nid)
        mid = max(by_match, key=lambda k: (len(by_match[k]), max(fresh[n]["t"] for n in by_match[k])))
        nids = by_match[mid]
        names = sorted((self.players.get(self.node_player.get(n, "")) or {}).get("display") or n for n in nids)
        return {"match_id": mid, "phones": len(nids), "players": names,
                "arm_state": "live" if any(fresh[n]["arm_state"] == "live" for n in nids) else "armed",
                "can_resume": self.phase in ROSTER_PHASES and not self._m().head}

    def adopt_orphan(self, match_id: str) -> dict:
        """RESUME MATCH (operator only): run the match the phones report as this MC's match, scoring from here.

        MC holds no config for it, so the current draft config scores it; the go-live time is the phones'
        countdown when they are ARMED, else the earliest stored fact for it, else now. MC therefore never
        ends it EARLIER than the phones do. Nothing reaches a player phone: no config, no frames and no `start`. A
        control station is told the start and no deadline (F568), so a Stick hill does not wait all match."""
        nids = self._fresh_orphans(match_id)
        if not nids:
            raise ConflictError("no phone reports that match any more")
        if self.phase not in ROSTER_PHASES or self._m().head:
            raise ConflictError(f"MC is in {self.phase.upper()}: end or leave that first, then resume their match")
        now = self.now_ms()
        armed = [o["t"] + o["t_minus_ms"] for o in nids.values() if o["arm_state"] == "armed" and o["t_minus_ms"] is not None]
        facts = self._match_facts(match_id)
        if armed and not any(o["arm_state"] == "live" for o in nids.values()):
            go = min(armed)
        elif facts:
            go = min(now, min((r.get("t_recv") or now) for r in facts))
        else:
            go = now
        self.lobby_pushed = False
        self.acks = {}
        self.bundles = {}
        self._pool_faults, self._pool_ambers = {}, {}
        self.start_seq += 1
        # Adoption kept departed station rows before this refactor; preserve that lifetime.
        departed_stations = dict(self._m().departed_stations)
        head = {"match_id": match_id, "go_live_t": go, "seq": self.start_seq, "countdown_s": 0,
                "adopted": True}
        self._scheduled_ids.add(match_id)
        # X2: take the game byte the phones play under, so a station re-arm during this match keeps it.
        # A fresh MC has game_no 1, and a re-arm on byte 1 cleared every station's tally and schedule. The
        # step keeps game_no monotonic. No phone reports a byte (older phones): keep today's number.
        bytes_seen = [o["game_byte"] for o in nids.values() if o.get("game_byte")]
        if bytes_seen:
            gb = max(set(bytes_seen), key=lambda b: (bytes_seen.count(b), b))
            self.game_no += (gb - self._game_byte()) % 255
        self._game_no_started = True
        self.station_registry.begin_match()     # A67: an adopted match is a START too
        played = {pid: p.copy() for pid, p in self.players.items()}
        match_nodes = dict(self.node_player)      # F327: never the previous match's bindings
        self._end_delivery, self._end_delivery_told = {}, None
        self.end_reason = None
        self.last_recap = None
        self._result_pushed = {}
        self.feed = []
        scorer = self._build_scorer(match_id, go, {}, clock_trusted=False)   # milestone review: its time limit and go-live are guesses
        self.match = Match.begin(head, scorer, played, match_nodes,
                                 departed_stations=departed_stations)
        self._clear_claims()      # O10: a Stick's count is only valid for the arm since this start (the game byte wraps)
        if self.store:
            try:
                self._archive("match_started", match_id, {**self.config, "_adopted": True}, go)
            except Exception:
                pass
        self._promote_phase(go, now)
        self._orphans = {n: o for n, o in self._orphans.items() if o["match_id"] != match_id}
        self._on_feed(self._feed_alert("RESUMED", f"RESUMED A MATCH THIS MC DID NOT START ({len(nids)} PHONE"
                                       f"{'S' if len(nids) != 1 else ''}). SCORING FROM HERE",
                                       t_match_s=max(0, (now - go) // 1000)))
        # F-2026-09-17c: mirrors `resume_match`'s check for a cap the REPLAYED facts already reach — but
        # MC holds no config for an orphan, so `frag_limit`/`time_limit_s` here are the operator's CURRENT
        # DRAFT, not the number the phones are actually playing to. Record it for the board only; an
        # adopted match is never ended by MC on it (see `tick()` and `_on_frag_limit`) — the phones end
        # themselves, or the operator presses END.
        if scorer.limit_reached_t is not None:
            # Low (brx1 review of acfe6c69): named FRAG LIMIT unconditionally, even for an adopted
            # koth draft whose own hold target was what the replay actually reached.
            if scorer.win_by == "objective":
                label = "SCORE TARGET" if self.config.get("mode") in OWNERSHIP_SCORED_MODES else "HOLD TARGET"
                cap = scorer.hold_target_s
            else:
                label, cap = "FRAG LIMIT", scorer.frag_limit
            self._on_feed(self._feed_alert("NOTE", f"THE REPLAYED FACTS ALREADY REACH THE DRAFT'S {label} "
                                           f"({cap}). MC DOES NOT END AN ADOPTED MATCH ON A "
                                           f"CAP IT CANNOT CONFIRM IS THEIRS. PRESS END IF THE PHONES HAVE STOPPED",
                                           t_match_s=max(0, (scorer.limit_reached_t - go) // 1000)))
        # F568: a control station is told the match is live now (`starts_in_ms: 0`, no end): a Stick hill holding the lobby's
        # same-game config with no start waits, and scored nothing all match. Same game byte, so no tally reset; player
        # phones still get nothing.
        reg = self.station_registry
        for nid, st in list(reg.stations.items()):
            a = st.get("assigned")
            if a and a.get("kind") == "control" and not reg.stood_down(a):
                reg.arm_station(nid, relock=True)
        self._changed()
        self.persist_now()
        return {"ok": True, "match_id": match_id, "phase": self.phase, "phones": len(nids)}

    OPERATOR_CMDS = ("resync", "respawn", "relink")
    OPERATOR_WORD = {"resync": "RESYNC", "respawn": "RESPAWN", "relink": "RELINK"}
    # The phone refuses `resync`/`respawn` unless LIVE (`engine.js _operator`); `relink` also runs in ARMED.
    OPERATOR_LIVE_ONLY = ("resync", "respawn")
    OPERATOR_REPEAT_MS = 2000   # the same action for the same player inside this window is a double tap
    # pl4: a "sent" with no `operator_result` this long after the send reads "no_answer" (an older app that
    # ignores the command, a dropped socket). A late answer still replaces it.
    OPERATOR_NO_ANSWER_MS = 15_000

    def operator_action(self, player_id: str, cmd: str, match_id: str) -> OperatorActionResult:
        """A47 (bench 2026-09-17): the LIVE board's operator menu for ONE player in a bad state.

        `control{cmd, player_id, match_id}` to that player's bound phone, and nowhere else:
        - `resync`: the phone re-sends the live `$SIR` take, `$TID`, `$BMAP,0,0` and its current `$AMMO`.
        - `respawn`: the phone runs a normal revive (full pools, A44 spawn protection), no death, no kill.
        - `relink`: the phone drops and reconnects its gun, as the HUD's RELINK GUN.

        Refused (409) outside ARMED/LIVE (and outside LIVE for resync/respawn, which the phone refuses
        until T-0), for a match that is not the current one (a stale board), for a phone that is not
        bound or has not heartbeated within STALE_AFTER_MS, for FORCE RESPAWN of a down player in a mode
        with no respawn (it would change who survives), and for the same action on the same player
        inside OPERATOR_REPEAT_MS (a double tap). None of these is a config or head push, so none can
        clear `spawned` on a gun in play. `pushed` means a socket took it; the phone's `operator_result`
        fact is the receipt (`_on_operator_result`)."""
        if cmd not in self.OPERATOR_CMDS:
            raise ValueError(f"unknown operator action {cmd!r}")
        current = self.current_match_id()
        if not current:
            raise ConflictError(f"no match is ARMED or LIVE (phase {self.phase.upper()})")
        if not match_id or match_id != current:
            raise ConflictError("that match is over: the board was stale. Look at the player again")
        word = self.OPERATOR_WORD[cmd]
        if cmd in self.OPERATOR_LIVE_ONLY and self.phase != "live":
            raise ConflictError(f"{word} NEEDS A LIVE MATCH: the phone refuses it before T-0")
        p = self.players.get(player_id)
        if p is None:
            raise ValueError("unknown player")
        who = (p.get("display") or player_id).upper()
        if cmd == "respawn" and (self.config.get("respawn") or {}).get("type") == "none":
            sc = self._m().scorer
            st = sc.stats.get(player_id) if sc else None
            if st is not None and not st.alive:
                raise ConflictError(f"{who} IS OUT: THIS MODE HAS NO RESPAWN, SO FORCE RESPAWN WOULD CHANGE WHO SURVIVES")
        nid = p.get("node_id")
        seen = (self.nodes.get(nid) or {}).get("last_seen_ms") if nid else None
        now = self.now_ms()
        if not nid or seen is None or now - seen > STALE_AFTER_MS:
            raise ConflictError(f"{who}'S PHONE IS OUT OF REACH: nothing was sent")
        last = self._operator_sent_t.get((player_id, cmd))
        if last is not None and now - last < self.OPERATOR_REPEAT_MS:
            raise ConflictError(f"{word} WAS JUST SENT TO {who}: wait for the phone")
        pushed = self.net.push(nid, "control", {"cmd": cmd, "player_id": player_id,
                                                "match_id": match_id}) is not False
        if not pushed:
            raise ConflictError(f"{who}'S PHONE HAS NO CONNECTION: nothing was sent")
        self._operator_sent_t[(player_id, cmd)] = now
        self._operator[player_id] = {"match_id": match_id, "cmd": cmd, "state": "sent", "why": None,
                                     "sent_t": now, "result_t": None}
        self._on_feed(self._feed_alert("OPERATOR", f"SENT {word} TO {who}", at_ms=now))
        self._changed()
        return {"ok": True, "cmd": cast(OperatorCmd, cmd), "player_id": player_id, "match_id": match_id, "pushed": pushed}

    def _operator_t_match(self, now: int) -> int:
        sc = self._m().scorer
        go = sc.go_live_t if sc else None
        return max(0, (now - go) // 1000) if go and self.phase == "live" else 0

    def _on_operator_result(self, nid: str, ev: Event, t_recv: int) -> None:
        """A47: the phone's `operator_result{cmd, ok, why?}` fact. It writes the feed line from the RESULT
        (the send only says SENT) and updates the player's LIVE row. It never reaches the scorer.

        Ignored for another match, for a node bound to nobody, and for a replay of a fact already told."""
        current = (self._m().head or {}).get("match_id")
        cmd = ev.get("cmd")
        if cmd not in self.OPERATOR_CMDS or not current or ev.get("match_id") != current:
            return
        pid = self.node_player.get(nid) or ev.get("player_id")
        if not pid or (ev.get("player_id") and ev.get("player_id") != pid):
            return
        p = self.players.get(pid)
        if p is None:
            return
        seq = ev.get("seq")
        key = (nid, seq if seq is not None else (cmd, ev.get("t")))
        if key in self._operator_seen:
            return
        self._operator_seen.add(key)
        ok = ev.get("ok") is True
        raw_why = ev.get("why")
        why = str(raw_why).strip().upper()[:80] if raw_why else None
        who = (p.get("display") or pid).upper()
        word = self.OPERATOR_WORD[cmd]
        if ok:
            # pl4: a relink's `ok` means the phone STARTED it; whether the gun came back is its own heartbeat
            text = (f"RESPAWNED {who} (OPERATOR)" if cmd == "respawn"
                    else f"RELINK STARTED: {who}" if cmd == "relink" else f"{word} DONE: {who}")
        else:
            text = f"{word} REFUSED BY {who}: {why or 'NO REASON GIVEN'}"
        prev = self._operator.get(pid) or {}
        # pl4: the row is the LAST action sent. A result for an earlier, different action (RESYNC answered after
        # FORCE RESPAWN was sent) is only a feed line: it must not turn the newer "sent" into a stale "done".
        if prev.get("cmd") == cmd and prev.get("match_id") == current:
            self._operator[pid] = {"match_id": current, "cmd": cmd, "state": "done" if ok else "refused",
                                   "why": None if ok else (why or "NO REASON GIVEN"),
                                   "sent_t": prev.get("sent_t") or t_recv, "result_t": t_recv}
        self._on_feed(self._feed_alert("OPERATOR", text, at_ms=t_recv))
        self._changed()

    def _operator_no_answer(self, now: int) -> None:
        """pl4: a "sent" the phone never answered reads "no_answer" after OPERATOR_NO_ANSWER_MS. Called from `tick`."""
        changed = False
        for o in self._operator.values():
            if o["state"] == "sent" and o.get("sent_t") is not None and now - o["sent_t"] >= self.OPERATOR_NO_ANSWER_MS:
                o["state"] = "no_answer"
                changed = True
        if changed:
            self._changed()

    def _with_operator(self, rows: list[LiveRow], match_id: str) -> list[LiveRow]:
        """A47: stamp each LIVE row with the last operator action for that player in THIS match."""
        for row in rows:
            o = self._operator.get(row["player_id"])
            if o and o["match_id"] == match_id:
                row["operator"] = {"cmd": o["cmd"], "state": o["state"], "why": o["why"],
                                   "sent_t": o["sent_t"] or 0, "result_t": o["result_t"]}
        return rows

    def _phones_ended(self, match_id: str) -> bool:
        """A47 review: every bound player phone that has made a claim says `match_id` is over for it
        (`kitted` for this match, or another match), and at least one does. `idle`/`connected` and a
        missing `arm_state` are NO claim (A42's rule), so they neither count nor block.

        pl4: nothing is claimed until EVERY bound player phone has heartbeated since this MC started (a
        phone not heard yet may still be playing), and a heartbeat older than STALE_AFTER_MS neither counts
        nor blocks: an old "another match" from before a restart is not news about this one."""
        ended = 0
        now = self.now_ms()
        for p in self.players.values():
            nid = p.get("node_id")
            if not nid or (self.nodes.get(nid) or {}).get("node_type") == "utility":
                continue
            if nid not in self._hb_claim:
                return False
            arm, mid, t = self._hb_claim[nid]
            if now - t > STALE_AFTER_MS:
                continue
            if isinstance(mid, str) and mid and mid != match_id:
                ended += 1
            elif mid == match_id and arm in END_CONFIRM_PHASES:
                ended += 1
            elif arm in ("armed", "live"):
                return False
        return ended > 0

    def end_orphan(self, match_id: str) -> dict:
        """END THEIR MATCH (operator only): `control{end, match_id}` to the phones reporting that match.

        The match joins the A34 ledger, so a phone that misses this push is told again on its next
        heartbeat (rate-limited), exactly like a match MC retired itself."""
        nids = self._fresh_orphans(match_id)
        if not nids:
            raise ConflictError("no phone reports that match any more")
        now = self.now_ms()
        pushed = 0
        for nid in nids:
            if self.net.push(nid, "control", {"cmd": "end", "match_id": match_id}) is not False:
                pushed += 1
            self._stale_told[(nid, match_id)] = now
        self._record_ended(match_id, None, None)
        self._orphans = {n: o for n, o in self._orphans.items() if o["match_id"] != match_id}
        self._on_feed(self._feed_alert("RECONCILED", f"TOLD {len(nids)} PHONE{'S' if len(nids) != 1 else ''} "
                                       "TO END A MATCH THIS MC DID NOT START", t_match_s=0))
        self._changed()
        return {"ok": True, "match_id": match_id, "phones": len(nids), "pushed": pushed}

    # ---------- A42: the END is a DELIVERY, and the heartbeat is the receipt ----------
    # Field 2026-09-12, TWICE: the operator ended the match and a player's tagger played on. `reached` was
    # never the statement it reads as — `net.push` answers False only when a node has NO SOCKET, and the
    # send that follows is a fire-and-forget task whose exception is swallowed (`net.py _send`) — so "END
    # REACHED 2 OF 2" has always been a fact about sockets, never about any HUD. There is no `ack` kind for
    # `control` (`types.py MC_KINDS`), and inventing one would be confirmed only by phones carrying a NEW
    # build: useless on the night it is needed.
    #
    # The receipt already exists, twice a second, from the build in players' hands TODAY. A bound phone
    # heartbeats `arm_state` and `match_id` (`engine.js statusBody`), and `_endLocal` moves it to `kitted`
    # while deliberately KEEPING `match_id`. A phone that took the end says `kitted` for that match; one
    # that missed it says `live`. MC watches for that, re-delivers to the ones still saying `live` on a
    # backoff, and — the point of the whole thing — SHOWS the operator who has not confirmed.
    #
    # ⚠ IT NEVER GATES. `_finish()` has written the recap and moved MC to recap before the first retry is
    # even due. A player who walks out of range at the whistle is normal and expected: there is no `await`
    # on a phone anywhere in the end path, and there must never be one.
    def _arm_end_delivery(self, match_id: str | None, bindings: dict[str, str] | None = None) -> None:
        """Watch every bound player HUD for its confirmation that `match_id` ended.

        The population is the BOUND PLAYER nodes — the same one the operator reads as `nodes`, and the only
        one with a name to put on a board. A benched player has no node and is never expected to confirm; a
        station is not in the match (`node_type: utility`); an UNBOUND node is still pushed the end by
        `_broadcast_control` (a HUD whose binding was lost is still running the match on its gun) but has no
        roster row, so there is nobody to name and it is not counted against the operator."""
        if not match_id:
            return
        now = self.now_ms()
        if any(e["match_id"] != match_id for e in self._end_delivery.values()):
            self._end_delivery = {n: e for n, e in self._end_delivery.items() if e["match_id"] == match_id}
            self._end_delivery_told = None
        bound = (bindings.items() if bindings is not None else
                 ((p.get("node_id"), p["player_id"]) for p in self.players.values()))
        for nid, pid in bound:
            if not nid or (self.nodes.get(nid) or {}).get("node_type") == "utility" or nid in self._end_delivery:
                continue
            self._end_delivery[nid] = {"match_id": match_id, "player_id": pid, "since": now,
                                       "tries": 0, "next_t": now + END_RETRY_MS[0], "confirmed": False,
                                       "confirmed_t": None, "exhausted": False, "last_ok": False}
            self._persist_dirty = True

    def _resume_end_delivery(self, match_id: str, bindings: dict[str, str], saved: object,
                             told: object = None) -> None:
        # An old snapshot cannot say which phones confirmed. Restore saved rows only.
        if not isinstance(saved, dict):
            return
        saved_bindings = {nid: pid for nid, pid in bindings.items()
                          if isinstance(saved.get(nid), dict)
                          and saved[nid].get("match_id") == match_id
                          and saved[nid].get("player_id") == pid}
        self._arm_end_delivery(match_id, saved_bindings)
        for nid, row in saved.items():
            watch = self._end_delivery.get(nid)
            if watch is None or not isinstance(row, dict) or row.get("match_id") != match_id:
                continue
            for key in ("since", "tries", "next_t", "confirmed_t"):
                value = row.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    watch[key] = value
            for key in ("confirmed", "exhausted", "last_ok"):
                watch[key] = row.get(key) is True
        self._end_delivery_told = told if isinstance(told, str) and told == match_id else None

    def _end_delivery_tried(self, nid: str, match_id: str, ok: bool) -> None:
        """Record ONE attempt at `nid` — the whistle's own push, A34's reconcile or A42's retry, which are
        all the same delivery — and set when the next one is due."""
        e = self._end_delivery.get(nid)
        if not e or e["match_id"] != match_id or e["confirmed"]:
            return
        e["tries"] += 1
        e["last_ok"] = ok
        e["next_t"] = self.now_ms() + END_RETRY_MS[min(e["tries"] - 1, len(END_RETRY_MS) - 1)]
        e["exhausted"] = e["tries"] >= 1 + len(END_RETRY_MS)
        self._persist_dirty = True

    def _note_end_confirm(self, nid: str, body: dict) -> None:
        """The ack, read off the heartbeat the phone was already sending — no new wire kind.

        A CONFIRMATION IS SOMETHING THE PHONE SAYS, NEVER THE ABSENCE OF A DENIAL. This was written the
        other way round: it returned early only for `armed`/`live` and confirmed on EVERY other value. That
        is the exact false assurance A42 exists to remove, re-introduced inside the fix for it — a phone
        that force-closes and relaunches mid-match comes back as `idle` until its gun relinks (`engine.js
        _load`: *"Phase is re-derived when the gun reconnects; until then we are idle"*), ships that `idle`
        on its next ~2 s heartbeat, and MC marked it confirmed PERMANENTLY: it stopped re-delivering, took
        the name off the board, and told the operator every HUD had confirmed the end while that tagger may
        still have been in the match. A restarted phone is not a rare shape — it is what a player does when
        the app misbehaves, mid-match, which is exactly when this matters.

        So only two shapes confirm, and both are positive claims:
          * `END_CONFIRM_PHASES` (`kitted`) FOR THIS `match_id` — the receipt A42 names: `_endLocal` moves
            the HUD there and deliberately keeps the match id, so the pair means "I ran your end";
          * a DIFFERENT `match_id` — whatever phase it reports, it is in another match, and an end for this
            one is no longer anything it could act on (A34's node-side rule, from the other side).

        Everything else is NO CLAIM and the watch stays open: `idle`/`connected` (restarting, or a lost
        context), `lobby`/`armed`/`live`, and a body with no `arm_state` at all. The cost of that is a
        straggler line for a phone that is merely quiet; the cost of the other direction was a match.

        The TAGGER was never the exposure: A34's reconcile still ends the gun on its next `armed`/`live`
        heartbeat for a retired match (`_check_stale_live`). What lied was the OPERATOR's green line, and
        that is what this restores.
        """
        e = self._end_delivery.get(nid)
        if not e or e["confirmed"]:
            return
        arm, mid = body.get("arm_state"), body.get("match_id")
        moved_on = mid is not None and mid != e["match_id"]          # it is playing something else
        took_ours = arm in END_CONFIRM_PHASES and mid == e["match_id"]
        if not (moved_on or took_ours):
            return
        confirmed_t = self.now_ms()
        e["confirmed"], e["confirmed_t"] = True, confirmed_t
        if e["tries"] > 1:
            # A line only when the FIRST push did NOT do it — that is the phone the operator was watching.
            # Every other confirmation is the system working, and belongs in no feed.
            p = self.players.get(e["player_id"]) or {}
            secs = max(0, confirmed_t - e["since"]) // 1000
            self._on_feed(self._feed_alert("END", f"{(p.get('display') or e['player_id']).upper()}'S HUD CONFIRMED THE END, "
                                           f"{secs}S AFTER THE WHISTLE, ON DELIVERY {e['tries']}", t_match_s=0))
        self._changed()

    def _retry_end_delivery(self, now: int) -> None:
        """Re-push `control{end, match_id}` to the HUDs that have not confirmed. Called from `tick()` (2 Hz).

        ⚠ `tick()` calls this ABOVE its head gate: `_finish()` clears the head,
        and RECAP is the only phase this ever runs in. Below that gate it would be dead code."""
        for nid, e in list(self._end_delivery.items()):
            if e["confirmed"] or e["exhausted"] or e["next_t"] > now:
                continue
            ok = self.net.push(nid, "control", {"cmd": "end", "match_id": e["match_id"]}) is not False
            self._end_delivery_tried(nid, e["match_id"], ok)
        self._say_end_unconfirmed()

    def _say_end_unconfirmed(self) -> None:
        """Once, when the ladder is spent: NAME the phones that never confirmed, and say what to do about
        it. A fact about DELIVERY — it says nothing about how anyone played, and must never read as if it
        does."""
        if not self._end_delivery:
            return
        mid = next(iter(self._end_delivery.values()))["match_id"]
        if self._end_delivery_told == mid:
            return
        left = [e for e in self._end_delivery.values() if not e["confirmed"]]
        if not left or any(not e["exhausted"] for e in left):
            return
        self._end_delivery_told = mid
        who = ", ".join(sorted((self.players.get(e["player_id"]) or {}).get("display") or e["player_id"]
                               for e in left))
        one = len(left) == 1
        self._on_feed(self._feed_alert("WITHHELD", f"{len(left)} HUD{'' if one else 'S'} NEVER CONFIRMED THE END ({who}). "
                                       f"MC TOLD {'IT' if one else 'THEM'} {1 + len(END_RETRY_MS)} TIMES. "
                                       f"{'THAT TAGGER' if one else 'THOSE TAGGERS'} MAY STILL BE IN THE MATCH: "
                                       f"END IT ON {'THE GUN' if one else 'THOSE GUNS'}", t_match_s=0))
        self._changed()

    def _end_delivery_view(self) -> EndDeliveryView | None:
        """`API.md State.end_delivery` — what the operator reads while the match is ending and on RECAP.

        Both halves matter: the operator asked to know that every HUD acked, so a clean `4 of 4` is as much
        the answer as a straggler is. A DELIVERY fact about a phone, never a judgement about a player."""
        if not self._end_delivery:
            return None
        now = self.now_ms()
        rows: list[EndDeliveryRow] = []
        for nid, e in self._end_delivery.items():
            if e["confirmed"]:
                continue
            p = self.players.get(e["player_id"]) or {}
            rows.append({"player_id": e["player_id"], "display": p.get("display") or e["player_id"],
                         "node_id": nid, "tries": e["tries"], "since_ms": now - e["since"],
                         "reached": bool(e["last_ok"]), "retrying": not e["exhausted"]})
        rows.sort(key=lambda r: r["display"])
        total = len(self._end_delivery)
        return {"match_id": next(iter(self._end_delivery.values()))["match_id"], "total": total,
                "confirmed": total - len(rows), "unconfirmed": rows,
                "retrying": any(r["retrying"] for r in rows)}

    def _on_event(self, nid: str, ev: Event, t_recv: int):
        """One live fact: stored by the shared prologue, then scored on its own (#3 slice 3)."""
        events = self._store_facts(nid, [ev], t_recv, batch=False)
        match = self.match
        if not events or match is None or not match.scorer:
            return
        ev = events[0]
        if not self._scores_possession(nid, ev, match.evicted):
            return
        before = len(match.scorer.hits_log)
        match.scorer.ingest(nid, ev, t_recv, seq=ev.get("seq"))
        # S56 ("what hit me"): `hits_log` only grows for a hit_taken fact that was genuinely
        # scored just now -- never a duplicate seq, never parked onto another match, never past
        # the A6.1 end freeze (see `_relay_hit_feedback`) -- so its length is the exact "is this
        # new" signal, with no need to touch `scoring.py`'s own dedup.
        if ev.get("type") == "hit_taken" and len(match.scorer.hits_log) > before:
            t, shooter, victim, dmg = match.scorer.hits_log[-1]
            self._relay_hit_feedback(shooter, victim, dmg, t, ev.get("weapon_id"), ev.get("shot_group"))
        self._flush_pending_limit()   # a cap deferred by a batch never waits on the NEXT batch
        self._after_scoring(nid, events, t_recv)

    def ingest_batch(self, nid: str, events: list[Event], t_recv: int):
        """A flushed batch: stored by the shared prologue, then scored together (#3 slice 3)."""
        kept = self._store_facts(nid, events, t_recv, batch=True)
        match = self.match
        if not kept or match is None or not match.scorer:
            return
        events = kept
        # F124 (polish review 2026-09-12): the cap callback fires from INSIDE this loop, so ending the
        # match there snapshotted the recap (`store.match_ended`) and pushed the victory cue while the
        # rest of the batch was still being scored — two deaths on the same millisecond, one batch, and
        # the stored recap (and the winner it names) was taken from a half-ingested batch. The end
        # FREEZE is still taken at the winning kill, inside the loop (so the A6.1 rule is unchanged and
        # a later fact in the batch still parks as post_end); only the finish waits for the batch.
        self._batch_depth += 1
        try:
            before = len(match.scorer.hits_log)
            # F482: a batch filters evicted possession but still completes its flush.
            events = [ev for ev in events if self._scores_possession(nid, ev, match.evicted)]
            match.scorer.ingest_batch(nid, events, t_recv)   # sorts and re-bases, unlike a single `ingest`
            self._relay_batch_hits(match.scorer.hits_log[before:])   # S56: in scorer order (the batch may sort)
            if any(ev.get("match_id") == match.scorer.match_id for ev in events):   # no SYNC POINT for an all-parked batch
                match.scorer.sync_point(t_recv, sum(1 for s in match.scorer.stats.values() if s.flushed), len(self.players))
        finally:
            # Round-2 review 2026-09-12: the flush belongs INSIDE the `finally`. The freeze is taken
            # at the winning kill; if a later event in the batch raised, the deferred finish was
            # simply dropped and nothing else ever flushed it — a scorer frozen by A6.1 (no fact can
            # score again) under a phase stuck on `live`. `tick()` and the single-event path flush it
            # too, so a cap left pending by any route is finished by the next thing that happens.
            self._batch_depth -= 1
            self._flush_pending_limit()
        self._after_scoring(nid, events, t_recv)

    def _store_facts(self, nid: str, events: list[Event], t_recv: int, *, batch: bool) -> list[Event] | None:
        """The shared prologue of a node's facts, written once (#3 slice 3): the node is seen; an `operator_result` or a
        `pickup` is stored and handled, never scored; the pool, protection and retired-match effects run; every other
        fact is stored (parked when it is not for the live match). Returns the facts left to score, or None when
        nothing is (a single result or pickup ends here; a batch goes on with its other facts)."""
        self._node_view(nid)["last_seen_ms"] = t_recv
        self._sync_events(nid, events, t_recv)
        # `seq` is stamped onto each fact by `net.py` (`ev["seq"] = seq`) before it reaches here.

        def parked(ev: Event) -> bool:
            sc = self._m().scorer
            return bool(sc and ev.get("match_id") != sc.match_id) or not sc

        # A47: an `operator_result` is stored like every fact, told to the operator, and kept away from every scorer --
        # the retired match's scorer too (pl4: it used to reach `_ingest_retired` first) -- and out of a batch's
        # re-base and SYNC POINT.
        results = [ev for ev in events if ev.get("type") == "operator_result"]
        for ev in results:
            self._log(nid, "operator_result", ev, t_recv, seq=ev.get("seq"), parked=parked(ev))
            self._on_operator_result(nid, ev, t_recv)
        if results:
            if not batch:
                return None
            events = [ev for ev in events if ev.get("type") != "operator_result"]
            if not events:
                return None
        # A56: a `pickup` is stored, never scored, kept out of the batch's re-base and SYNC POINT, and moves only the
        # station's item state.
        pickups = [ev for ev in events if ev.get("type") == "pickup"]
        for ev in pickups:
            is_parked = parked(ev)
            self._log(nid, "pickup", ev, t_recv, seq=ev.get("seq"), parked=is_parked)
            if nid not in self._m().evicted:     # an evicted phone never takes an item (0.4.19 polish r3)
                self.powerup_ledger.pickup(ev, t_recv, is_parked, nid, live=not batch)
        if pickups:
            if not batch:
                return None
            events = [ev for ev in events if ev.get("type") != "pickup"]
            if not events:
                return None
        self._note_pool_life(nid, events)          # A36
        self._note_protect(nid, events)            # F289
        self._ingest_retired(nid, events, t_recv)  # a late fact for the match the operator rolled past
        for ev in events:
            is_parked = parked(ev)
            # F476: a batch marks stored facts so a clock-gap rescore keeps their offline times.
            self._log(nid, ev.get("type", "event"), ev, t_recv, seq=ev.get("seq"), parked=is_parked, batch=batch)
            if not batch and not is_parked and ev.get("type") == "respawn":
                # A19: a respawn clears every held role on the node (engine.js) -- the VIP is still the VIP. (A flushed
                # respawn has never re-queued it.)
                pid = self.node_player.get(nid)
                if pid and pid == self.config.get("vip_player_id"):
                    self._queue_role(pid, "vip", True)
        return events

    def _after_scoring(self, nid: str, events: list[Event], t_recv: int) -> None:
        """A24/M2: a late fact (a single one, or a store-and-forward flush) can move the END itself; then the recap, the
        score push and the change notice."""
        self._reconcile_end(nid, events, t_recv)
        self._restore_recap()
        self._push_scores()
        self._changed()

    def _restore_recap(self, *, push: bool = True) -> bool:
        """Re-write the stored recap when a fact lands AFTER the match ended.

        `_finish()` wrote it once. Facts held in a node's store-and-forward outbox arrive later — that
        is the whole point of the outbox — and they updated the live scorer but never the stored row,
        so the archive drifted from reality. Measured on real sessions: one match stored 4 kills / 38
        hits against 126 `hit_taken` and 12 deaths on the wire; another matched exactly, because
        nothing arrived late. The RECAP history picker serves these rows, so an archived match was
        showing understated scores (review 2026-09-01).
        """
        if self.phase != "recap":
            return False
        sc = self._m().scorer
        if not sc:
            return False
        before = self.last_recap
        self._mark_flushed_live()   # F630: `provisional` as the console reads it, whichever path re-stores
        try:
            self.last_recap = self._scorer_recap(sc, self._m().frozen_stations)
            if sc.match_id in self._ended:
                self._ended[sc.match_id]["recap"] = self.last_recap
            if self.store:               # the ARCHIVE row; the live recap above is re-taken either way
                self._archive("match_ended", sc.match_id, self.last_recap, sc.end_t)   # F560: the match's own end
            m = self._m()
            if push and m.released and not m.release_pending:
                self._push_result()      # A81: late facts cannot reveal a pending result; the release flush sends its own
        except Exception:
            import logging
            logging.getLogger("brx.mc").exception("late-fact recap re-store failed (play continues)")
        return self.last_recap != before   # F633: did the re-take move the result?

    def _push_scores(self, *, release_flush: bool = False):
        """A7: push each player's ScoreRow to its node when it changed (best-effort; only reaches nodes in coverage)."""
        sc = self._m().scorer
        if not sc or (self.phase == "recap" and self.match is not None
                      and (not self.match.released or self.match.release_pending) and not release_flush):
            return
        plist = self.players.values() if isinstance(self.players, dict) else self.players
        by_pid = {p["player_id"]: p for p in plist}
        rows = sc.rows()
        board = self._score_board(sc)   # one board per push, not per player (Codex review 2026-11-07: Domination's timelines)
        for row in rows:
            pid = row["player_id"]; p = by_pid.get(pid)
            if not p or not p.get("node_id"):
                continue
            body = dict(row); body["shots_total"] = sc.shots_total(pid)
            body["board"] = board  # the race to the cap, for the HUD's DOWN-screen recap (review 2026-09-03 #25/#26)
            body["rows"] = rows                     # A24: EVERY player's row, all modes — the phone's mid-match leaderboard
            if self._score_pushed.get(pid) == body:
                continue
            if self.net.push(p["node_id"], "score", body) is not False:
                self._score_pushed[pid] = body

    # ---------- A24: the match result reaches EVERY node, losers included ----------
    def _as_played(self, p: Player, roster: dict[str, Player] | None = None) -> Player:
        """The recipient AS THE FIELD WORE THEM (A24/M2 round-2 review).

        `_replay` was already fixed to score `match.played`, the roster frozen at the whistle — but
        the RESULT still read the live one, so the same late flush could hand yellow the win and tell
        the player who won it `outcome: "lose"`, because the operator had moved them to blue for the
        next match. Which side a recipient wore is a fact about the match that was played.
        """
        roster = self._m().played if roster is None else roster
        if roster is None:
            return p
        return roster.get(p["player_id"], p)

    def _played_this_match(self, pid: str) -> bool:
        """Was this player on the roster at the whistle? A player ADDED during the debrief was being
        pushed a win or a loss for a match they were standing in the car park for (and `add_player`
        registered them into the finished scorer, growing the archived recap a 0/0 row). They get no
        `result` at all -- the HUD's neutral "no result for you" state, contracts §5 `result`."""
        played = self._m().played
        return played is None or pid in played

    def _outcome_for(self, winner: WinnerView, p: Player, roster: dict[str, Player] | None = None) -> str:
        """"win" | "lose" | "draw" | "undecided", FOR THIS RECIPIENT (A24).

        The node never infers this: silence means "you lost" and "your phone dropped off the LAN"
        identically (game test 2026-09-11 D3), so MC is the only thing that may say the word.
        The recipient's team is read AS PLAYED (`_as_played`), never as the debrief has it.
        """
        p = self._as_played(p, roster)
        if not winner or winner.get("undecided"):
            return "undecided"
        tie = winner.get("tie")
        if tie:
            mine = p["player_id"] if self.config.get("mode") == "ffa" else p.get("team_id")
            return "draw" if mine in tie else "lose"
        team_id = winner.get("team_id")
        if team_id is not None:
            return "win" if p.get("team_id") == team_id else "lose"
        player_id = winner.get("player_id")
        if player_id is not None:
            return "win" if p["player_id"] == player_id else "lose"
        return "undecided"

    def _result_team_scores(self, recap: RecapView) -> list[dict]:
        """`[{team_id, name, score}]` for the results screen. TEAM modes only — in FFA there are no teams
        and `rows` is already the leaderboard, so this is `[]` rather than three players wearing a team
        shape (which is what `score.board` does, for a different job: the DOWN screen's race to the cap)."""
        if self.config.get("mode") == "ffa":
            return []
        totals = recap.get("score") or {}
        names = {t["team_id"]: str(t.get("name") or t["team_id"]) for t in self.teams}
        # F657 (field 2026-11-01): `score` is kills in every mode, but an objective match is won on held time. Each team
        # then also carries the number that decided it, `held_s`, so the result screen and the phone's history headline
        # it: a 14-3 kill line beside a winner on 424 s of hill read as the wrong mode.
        poss = recap.get("possession")
        held = poss["by_team"] if poss is not None and self._recap_win_by(recap) == "objective" else None
        return [{"team_id": tid, "name": names.get(tid, tid), "score": sc,
                 **({"held_s": held.get(tid, 0)} if held is not None else {})} for tid, sc in totals.items()]

    def _recap_win_by(self, recap: RecapView) -> str | None:
        """The rule the scorer ran (`recap.win_by`); the draft config only for a recap that predates that field. An adopted
        match has no config of its own, so the draft can name another rule (bench 2026-11-01)."""
        return recap.get("win_by") or (self.config.get("scoring") or {}).get("win_by")

    def _result_body(self, recap: RecapView, p: Player, *, match_id: str | None = None,
                     roster: dict[str, Player] | None = None) -> dict:
        """The `result` envelope for ONE player (contracts §5 `result`).

        A34: `match_id` and `roster` name a PAST match (from the `_ended` ledger) when a phone comes back
        still live in one; left None they read the current scorer and the roster frozen at the whistle,
        exactly as before."""
        if roster is None:
            played = self._m().played
            roster = played if played is not None else self.players
        p = self._as_played(p, roster)           # the side, the name and the row AS PLAYED, not as edited
        winner = recap.get("winner") or {}
        rows = recap.get("rows") or []
        display = {pl["player_id"]: pl.get("display") for pl in roster.values()}
        sc = self._m().scorer
        body = {
            "match_id": match_id if match_id is not None else (sc.match_id if sc else None),
            "outcome": self._outcome_for(winner, p, roster),
            "winner": winner,
            "mode": self.config.get("mode"),
            "win_by": self._recap_win_by(recap),
            "team_scores": self._result_team_scores(recap),
            "rows": rows,
            "my": next((r for r in rows if r["player_id"] == p["player_id"]), None),
            # `display` is the PLAYER's name, so a phone can render the honours roll without the roster.
            # integration review (Low): a pre-A63 recap has no `key`; `Honor.key` is NotRequired, so it is left out
            "honors": [{"medal": h.get("award"), **({"key": k} if (k := h.get("key")) else {}), "player_id": h.get("player_id"),
                        "display": display.get(h.get("player_id")) or h.get("player_id"), "stat": h.get("stat")}
                       for h in (recap.get("honors") or [])],
            "provisional": bool(recap.get("provisional")),
            "t": self.now_ms(),
        }
        for k in ("possession", "after_end"):
            value = recap.get(k)
            if value is not None:
                body[k] = value
        return body

    def _push_result(self, *, only: str | None = None) -> int:
        """A24: push `result` to every BOUND player node, best-effort, and again whenever it changes.

        Sent when the result releases and re-sent on every late fact that moves the recap — including the A24/M2
        reconciliation, where the winner itself can change minutes after the whistle. De-duplicated on
        the body MINUS `t` (the timestamp moves on every call and would defeat the compare), so a node
        that is already holding the current result is not re-told; a node out of coverage simply misses
        the push and picks the result up from `welcome.node.result` when it comes back.
        """
        if not self._m().scorer or not self.last_recap:
            return 0
        sent = 0
        # The FROZEN roster decides who is told; the LIVE one says where to send it (a phone that
        # rebound to a different socket in the debrief is still that player's node).
        played = self._m().played
        roster = played if played is not None else self.players
        for pid in roster:
            p = self.players.get(pid)
            node_id = p.get("node_id") if p else None
            if p is None or not node_id or (only is not None and node_id != only) or self._sync_owes(node_id):
                continue   # A83: a node still sending gets the result its facts make, once they are in
            body = self._result_body(self.last_recap, p)
            key = {k: v for k, v in body.items() if k != "t"}
            delivery = (pid, node_id)
            if self._result_pushed.get(delivery) == key:
                continue
            if self.net.push(node_id, "result", body) is False:   # no socket or would not encode: stay unrecorded, so the next call retries
                continue
            self._result_pushed[delivery] = key
            sent += 1
        return sent

    def _release_on_timeout(self) -> None:
        """Tony 2026-10-26: the A81 wait is bounded. SYNC_STUCK_S after the whistle, on MC's monotonic clock, the result
        releases without the phones and hills still missing. Their rows stay on the sync track; a late sync merges in,
        re-sends `result`, and RESULT CHANGED says so on the console if it moves the winner."""
        match = self.match
        if (self.phase != "recap" or match is None or match.scorer is None or match.released
                or match.release_due_mono is None):
            return
        left_ms = match.release_due_mono - self.mono_ms()
        if left_ms > 0:
            # A silent field changes nothing else, so each second left is a change of its own: the console's FINAL IN
            # counts down, and the snapshot keeps the time left within the persist debounce for a crash. The session.json
            # write every 2 s while pending is deliberate.
            left_s = -(-left_ms // 1000)
            if left_s != match.release_in_told:
                match.release_in_told = left_s
                self._changed()
            return
        match.release_pending = True
        match.release_reason = "timeout"
        match.released = True
        if match.scorer.match_id in self._ended:
            self._ended[match.scorer.match_id]["released"] = True
        self.recap()  # capture the winner shown when the wait ends, as FINALISE does
        self._changed()
        self.persist_now()

    def _flush_result_release(self) -> None:
        """Send an A81 release marked by recap sync, after the caller leaves its getter."""
        match = self.match
        if match is None or not match.release_pending or self._resuming_recap:
            return
        # F630: release the recap as it stands now. The stored one can predate the phones' last beats (the bound
        # releases minutes after the whistle), and a stale copy made a later, unchanged report push a second result.
        self._restore_recap()
        self._push_result()   # deduplicated: a no-op when the re-store already sent it
        self._score_pushed.clear()
        self._push_scores(release_flush=True)
        if (match.whistle_mono_ms is not None and match.whistle_wall_ms is not None
                and 0 <= self.mono_ms() - match.whistle_mono_ms <= VICTORY_STING_MAX_S * 1000
                and 0 <= self.now_ms() - match.whistle_wall_ms <= VICTORY_STING_MAX_S * 1000):
            self._push_victory(self.last_recap)
        match.release_pending = False
        self._persist_dirty = True
        self.persist_now()

    # ---------- A24/M2: the recap as a REPLAY of the stored facts ----------
    _FACT_KINDS = ("hit_taken", "death", "respawn", "team_change", "possession", "own_change", "hill_tally")

    def _match_facts(self, match_id: str, *, arrival: bool = False) -> list[dict]:
        """Every persisted fact for this match, in EFFECTIVE-t order (the order it should have been
        scored in, not the order it arrived in). `store.events` returns insertion order, and the sort
        is stable, so two facts on the same millisecond keep their arrival order. `arrival=True` skips
        the sort and returns insertion order (the order MC received them), for `_arrival_cap_recv`.

        ⚠ Known gap: an `event_batch` from a NEVER-SYNCED node is re-based once per flush (A5.7,
        `offset = t_recv - t_newest`) and the store keeps no batch grouping, so on replay those facts
        fall back to `t_recv` — the same approximation the live path makes for a single event from such
        a node. Their window awards are suppressed either way.

        Integration review 2026-09-25 (A63): the live path judges streak medals and KILLJOY in ARRIVAL order,
        this replay in `t` order (the cap move needs it), so a re-scored recap can differ from the medals
        heard live, the multi-kill chain included (in `t` order no kill is late). A63's text says so; replaying in arrival order would move the frag-cap end.
        """
        if not self.store:
            return []
        try:

            # The `kind` filter is SQL: a 10-minute match's envelope table is mostly `status`
            # heartbeats, and reading them back meant a `json.loads` per heartbeat, twice per late
            # death, only to discard them here.
            rows = self.store.events(match_id=match_id, kinds=self._FACT_KINDS)
        except Exception:
            import logging
            logging.getLogger("brx.mc").exception("store read failed (recap left as scored live)")
            return []
        facts = [r for r in rows if r.get("kind") in self._FACT_KINDS and isinstance(r.get("body"), dict)
                 and not self._after_evict(r)]
        if arrival:
            return facts      # polish r1: store insertion order, which is the order MC received them
        def eff(r):
            t, tr = r.get("t"), r.get("t_recv") or 0
            nid = r.get("node_id")
            v = r["body"].get("_stepped")       # the verdict stored with the fact; a row from before F474 has none
            if v is None and t is not None:
                v = self.clock_watch.stepped(nid, t, tr, r.get("seq"))
            if t is None or not self.synced_at_lobby.get(nid, False) or v:
                return tr      # F474: a node whose clock stepped is replayed at t_recv, as it was scored live
            return t
        return sorted(facts, key=eff)

    _EVICTED_MARK = "_mc_evicted"
    _HOLDER_MARK = "_mc_holder"
    _BATCH_MARK = "_mc_batch"          # F476: the fact arrived in an event_batch (the offline outbox), not live

    def _holder_at_arrival(self, nid: str, body: dict) -> str | None:
        """The player the scorer that judges this fact binds its node to: the live map in play, the whistle's frozen map
        for a late fact in RECAP or after the roll (`_whistle_map`)."""
        mid = body.get("match_id")
        for sc in (self._m().scorer, self.retired.scorer if self.retired is not None else None):
            if sc is not None and mid == sc.match_id:
                return sc.node_player.get(nid)
        return self.node_player.get(nid)

    def _whistle_map(self) -> dict[str, str]:
        """Who each node played for when the match ended. A late fact (RECAP, or after the roll) is that match's, so it is
        judged against these bindings, not against a debrief handover, a RECAP evict (F483) or the next match's. A node
        unbound before the whistle (a utility hello, an evict, a superseded phone) is not in it, as it was not live; a
        player's own phone that rebinds by its gun after the whistle is added back (`_bind`)."""
        match = self.match
        saved = ({nid: pid for nid, pid in match.nodes.items()
                  if nid not in match.evicted and nid not in match.unbound
                  and match.current.get(pid, nid) == nid} if match is not None else {})
        return {**saved, **self.node_player}

    def _whistle_add_back(self, match: Match, nid: str, pid: str) -> None:
        """A finished match's map after its whistle: the bindings the whistle saw never move, and a player who had no phone
        then takes the LATEST phone bound to them since (their own phone back by its gun, after an evict, an MC restart or
        the roll), replacing an earlier add-back such as a spare's or a stranger's (0.4.19 polish r3)."""
        sc = match.scorer
        if sc is None:
            return
        base = match.whistle_base
        if base is None or sc.node_player is self.node_player or pid in base.values() or nid in base:
            return
        for n in [n for n, q in sc.node_player.items() if q == pid and n not in base]:
            del sc.node_player[n]
        sc.node_player[nid] = pid

    def _replay_ingest(self, sc: Scorer, r: dict, base: dict[str, str]) -> None:
        """One stored fact into a replaying scorer, bound to the player its node held when it ARRIVED (`_HOLDER_MARK`,
        stamped by `_log`), which is the binding the live scorer checked it against: a phone handed over mid-match keeps
        its earlier facts on the first holder, and a stale claim flushed after the handover, or a fact from a node a
        utility hello unbound, scores for nobody, as it did live (0.4.19 review (a), F481). A row stored before the
        stamp existed uses the replay's own map (`base`): only an MC upgraded mid-match has such rows, which is not a
        supported path."""
        nid, body = r["node_id"], r["body"]
        holder = body[self._HOLDER_MARK] if self._HOLDER_MARK in body else base.get(nid)
        if isinstance(holder, str):
            sc.node_player[nid] = holder
        else:
            sc.node_player.pop(nid, None)
        sc.ingest(nid, cast(Event, {k: v for k, v in body.items() if not k.startswith("_mc_")}), r.get("t_recv") or 0,
                  seq=r.get("seq"))

    def _after_evict(self, r: dict) -> bool:
        """A fact an evicted node sent while evicted (marked at arrival by `_log`). Live it scored for nobody (the node was
        unbound), so no replay credits it either. The mark is set by arrival, not by a time cut, so a second evict, a
        rebind by gun and an MC clock step all leave the node's other facts their player (0.4.19 review)."""
        return r["body"].get(self._EVICTED_MARK) is True

    def _arrival_cap_recv(self, like: Scorer, facts: list[dict]) -> int | None:
        """F356: the `t_recv` at which these facts, taken in the order MC RECEIVED them, first reach the
        frag cap -- the moment the live scorer's whistle blew. None when they never do (or no cap is set).
        A scratch scorer with no callbacks, so nothing is cued, fed or ended.

        F415 (Low, brx1 review of acfe6c69): this used to be `kills`/`frag_limit` only, so a koth match's
        own `hold_target_s` could never be CONFIRMED here -- `_build_scorer`'s `derive_cap` check reads
        "no `cap_recv`" as "the t-order replay passed the cap only in passing" (F356/F363's own kills
        edge case) and wipes a REACHED limit rather than risk announcing one the live board never truly
        crossed. With no way to confirm an objective win, that wipe fired on every single resume, so a
        hold target that really was reached while MC was down never survived one. Handles either shape
        `like.win_by` names, whichever this match actually scores by."""
        if like.win_by == "kills":
            if not like.frag_limit:
                return None
            probe = self._scorer_like(like, same_limits=False, win_by=like.win_by, frag_limit=like.frag_limit)
        elif like.win_by == "objective":
            if not like.hold_target_s:
                return None
            probe = self._scorer_like(like, same_limits=False, win_by=like.win_by, hold_target_s=like.hold_target_s)
        else:
            return None
        probe.joined_t = dict(like.joined_t)
        # `facts` come in store insertion order (`_match_facts(arrival=True)`), which IS the order MC received
        # them, across a restart too (`_import_facts` copies the old rows first). No sort on `t_recv`: two facts
        # on one millisecond keep their order, and a new process's clock cannot reorder the old one's facts.
        base = dict(probe.node_player)
        for r in facts:
            self._replay_ingest(probe, r, base)
            if probe.limit_reached_t is not None:
                return r.get("t_recv") or 0
        return None

    def _replay(self, old: Scorer, facts: list[dict], freeze_at: int | None = None) -> Scorer:
        """Re-derive a Scorer for THIS match from stored facts. Pure: no feedback, no alerts, no feed,
        no cap callback — a replay must never re-fire a cue at a player standing in the debrief.

        Every constructor argument comes from the scorer being replaced, not from `self.config`: the
        operator can edit the draft config during recap, and the match that was played does not change
        when they do. The ROSTER is the frozen copy taken at the whistle for the same reason —
        `old.players` IS `self.players`, so a re-team made in the debrief would otherwise replay the
        finished match on the new teams and hand the win to a side that never held it.
        """
        # The stored facts are keyed by node, so the replay binds them through EVERY node that spoke for a
        # player in this match (`match.nodes`), not only the nodes connected now: a phone offline since an
        # MC restart, or hot-swapped out, still played this match (chaos testing 2026-09-24). The match's
        # own map WINS over the live one: a phone handed to someone else in the debrief played the match as
        # its first holder. The scorer then reads the live map again, as `_build_scorer`'s does.
        sc = self._scorer_like(old, players=self._m().played, node_player={**old.node_player, **self._m().nodes})
        if freeze_at is not None:
            sc.set_end(freeze_at)
        sc.joined_t = dict(old.joined_t)         # A63: a hot join is not a fact the replay can re-derive
        sc.cap_recv = old.cap_recv               # F356: when the field heard the whistle is an arrival fact
        base = dict(sc.node_player)
        for r in facts:
            self._replay_ingest(sc, r, base)
        sc.node_player = old.node_player
        return sc

    def _adopt_scorer(self, old: Scorer, sc: Scorer) -> None:
        """Swap a replayed Scorer in for the live one, carrying the state facts cannot re-derive.

        `shots` arrives on the ~2 s status heartbeat and is a LATEST-WINS sample, not an event log, so
        the old scorer's copy is the only one there is — replaying it would mean re-ingesting every
        status envelope to land on the same number. `flushed` is sticky for the same reason: a node
        marked flushed by `_mark_flushed_live` (connected, fresh, nothing pending) never sent a fact to
        prove it, and losing that mark would make a settled recap provisional again.
        """
        for pid, st in sc.stats.items():
            o = old.stats.get(pid)
            if o is None:
                continue
            for f in ("shots", "shots_baseline", "shots_t", "last_status_t", "alive", "hp", "armor", "deadline_s"):
                setattr(st, f, getattr(o, f))
            st.flushed = st.flushed or o.flushed
        sc.mismatched = old.mismatched
        # Facts for ANOTHER match (a phone still flushing the previous one) never reach the replay --
        # `_match_facts` reads this match_id only -- so the count the recap reports would reset to 0.
        sc.parked = list(old.parked)
        # The replay ran with no callbacks (it must never re-fire a cue at a player in the debrief).
        # The scorer that comes OUT of it is the LIVE one again: everything that lands from here on is
        # a fact arriving now, and it has to reach the operator's feed and the match-state alerts the
        # same way it would have before the reconcile. `on_feedback` stays age-gated inside the Scorer
        # (`FEEDBACK_MAX_AGE_MS`), so a fact flushed minutes late still cues nobody's gun.
        self._wire_live(sc)
        match = self.match
        if match is None:
            raise RuntimeError("no match for scorer")
        match.scorer = sc

    def _reconcile_end(self, nid: str, events: list[Event], t_recv: int) -> bool:
        """A24/M2: a fact landed after the whistle that can move the END ITSELF. Re-derive everything.

        The match ends at the TIMESTAMP of the kill that reached the cap — not when MC learned of it.
        A phone that was out of coverage can flush minutes late and reveal that somebody ELSE reached
        the cap EARLIER, which moves the end backwards and means every kill MC scored after that moment
        must be un-scored. That cannot be patched onto a running tally, so the recap is a pure function
        of (the stored facts, the end rule) and this re-runs it: find the cap in a clean pass, freeze a
        second pass at it, check for a dead heat, adopt the result.

        Only a frag cap has a movable end. A host END and a time limit are moments the whole field
        lived through, and A6.1 keeps their whistle exactly where it was.
        """
        if self.phase != "recap":
            return False
        live = self._m().scorer
        if not live or not self.store or self.end_reason != "frag_limit":
            return False
        # A local also keeps the scorer that the replay below replaces.
        end_t = live.end_t
        if end_t is None:
            return False
        # A death inside the scored window can move the cap EARLIER; one inside the clock band just
        # after the end can reveal a DEAD HEAT (`check_cap_tie`). Anything later than that changes
        # neither, and is already reported as an after-the-whistle fact.
        if not any(ev.get("type") == "death" and live.eff_t(nid, ev, t_recv) <= end_t + CLOCK_TIE_MS
                   for ev in events if isinstance(ev, dict)):
            return False
        facts = self._match_facts(live.match_id)
        if not facts:
            return False
        probe = self._replay(live, facts)        # no freeze: where does the cap fall on ALL the facts?
        cap_t = probe.limit_reached_t
        if cap_t is None:                        # the cap no longer stands (it cannot un-happen; be safe)
            return False
        if cap_t > end_t:
            # Contracts §4: the end may move EARLIER only. A late friendly-fire death inside the tie
            # band SUBTRACTS a kill, so the re-derived cap can fall LATER than the whistle the field
            # already heard -- and adopting it would promote facts the live scorer parked as post-end
            # into the official tally, minutes after everyone was told `control{end}`. Leave the end
            # where it was; the late fact stays an after-the-whistle fact (round-2 review 2026-09-12).
            return False
        sc = self._replay(live, facts, freeze_at=cap_t)
        sc.cap_tie = sc.check_cap_tie(CLOCK_TIE_MS)
        before = (live.winner(), end_t)
        self._adopt_scorer(live, sc)
        if cap_t < end_t:
            # F357: a kill the moved end un-scores is now an after-the-whistle kill, and the feed line MC wrote
            # when it counted cannot say so. Mark each one again, AFTER WHISTLE, as the live path marks a late one.
            # keyed on the fact's content: a stored body and a live batch body do not both carry `seq`
            def key(n: str, ev: Event) -> tuple:
                return (n, ev.get("t"), ev.get("player_id"), ev.get("shooter_num"))
            was = {key(n, ev) for n, ev, _t in live.post_end}
            for n, ev, t_recv in sc.post_end:
                if ev.get("type") == "death" and key(n, ev) not in was:
                    sc.mark_after_whistle(n, ev, sc.eff_t(n, ev, t_recv))
            moved = (end_t - cap_t) / 1000.0
            self._on_feed(self._feed_alert("RESCORED", f"END MOVED BACK {moved:.1f}s: a late flush shows the cap was reached earlier. "
                                           f"Everything after that moment is un-scored and reported as after the whistle",
                                           t_match_s=max(0, (cap_t - sc.go_live_t) // 1000)))
        if before[0] != sc.winner():
            self._on_feed(self._feed_alert("RESCORED", "THE WINNER CHANGED on re-scored facts: the field has been re-told the result",
                                           t_match_s=max(0, (cap_t - sc.go_live_t) // 1000)))
        return True

    def _score_board(self, scorer: Scorer) -> dict:
        """Team totals + the frag cap; in FFA the top three players stand in for teams.

        The scorer is PASSED for the same reason `_scorer_recap` takes one: both callers are already
        inside a scorer guard and there is no board without one. Spelled `scorer`, not `sc`: the
        team comprehension below already binds `sc` to a SCORE."""
        scoring = self.config.get("scoring") or {}
        cap = scoring.get("frag_limit") if scoring.get("win_by") in (None, "", "kills") else None
        if self.config.get("mode") == "ffa":
            top = scorer.rows()[:3]
            return {"teams": [{"team_id": "ffa", "name": r["display"], "score": r["kills"]} for r in top], "cap": cap}
        totals = scorer.team_scores()
        names = {t["team_id"]: str(t.get("name") or t["team_id"]).replace(" TEAM", "") for t in self.teams}
        teams = [{"team_id": tid, "name": names.get(tid, tid), "score": sc} for tid, sc in totals.items()]
        if self.config.get("mode") in OWNERSHIP_SCORED_MODES:
            # Tony 2026-11-07 (brx2): each team's hill POINTS so far, from the phones' owner timeline (whole seconds owned,
            # summed over the hills; the result's `held_s`). The phone shows max(this, its own tally).
            by = (scorer.possession() or {}).get("by_team") or {}
            for row in teams:
                row["points"] = int(by.get(row["team_id"], 0))
        return {"teams": teams, "cap": cap}

    def _on_node_message(self, nid: str, kind: str, body: dict, t_recv: int):
        self._node_view(nid)["last_seen_ms"] = t_recv
        pid = self.node_player.get(nid)   # authoritative binding, not a client-supplied player_id
        if kind == "ready" and pid in self.players:
            self._on_ready(pid, bool(body.get("ready")))     # A10 §4.4
        elif kind == "loadout_request" and pid in self.players:
            self._on_loadout_request(nid, pid, body)
        elif kind == "loadout_browse" and pid in self.players:
            if body.get("open"):
                self.browsing[pid] = t_recv
            else:
                self.browsing.pop(pid, None)
        elif kind == "ack_config" and pid in self.players:
            # A36: `config_id` is KEPT. It has always been on the wire (`envelope.REQUIRED`) and was
            # dropped here, so an ack for a PREVIOUS head satisfied `all_acked()` on truthiness alone
            # and the whistle blew on a roster still running last game's frames (field 2026-09-12).
            ack = {"ok": bool(body.get("ok")), "gun_echo": body.get("gun_echo"),
                   "err": body.get("err"), "config_id": body.get("config_id")}
            readback = body.get("gun_config")
            fields = ("player_id", "team", "hp", "armor", "shield")
            if (isinstance(readback, dict)
                    and all(isinstance(readback.get(k), int) and not isinstance(readback.get(k), bool)
                            and readback[k] >= 0 for k in fields)):
                ack["gun_config"] = {k: readback[k] for k in fields}
            self.acks[pid] = ack
            if body.get("ok") and body.get("gun_echo"):
                self.nodes[nid]["headset"] = "proven"
        elif kind == "event_batch":
            self.ingest_batch(nid, body.get("events", []), t_recv)
            return
        elif kind == "fact_unreadable":
            # F513: net.py acked past a fact it could never read (refused twice, or not resent in time). Lost, but said.
            who = self._display_for(pid) or nid if pid else nid
            n = body.get("count") if isinstance(body.get("count"), int) and body["count"] > 1 else 1
            lost = "1 FACT" if n == 1 else f"{n} FACTS"
            verb = "IS" if n == 1 else "ARE"
            self._on_feed({"t_match_s": self._operator_t_match(t_recv), "tag": "ALERT", "kind": "alert",
                           "text": f"{lost} FROM {str(who).upper()} COULD NOT BE READ AND {verb} LOST: UPDATE THE APP"})
        elif kind == "station_action":
            self.powerup_ledger.station_report(nid, body, t_recv)    # A56 (S58)
        elif kind == "log_offer":
            # A25: the node is telling us what it holds. Record it, then ask (gated by `log_sync` and
            # by the ~1 MB per-node budget, both inside `pull_log`).
            self._set_log(nid, "offered",
                          reason=body.get("reason") if isinstance(body.get("reason"), str) else None,
                          lines=body.get("lines") if isinstance(body.get("lines"), int) else None,
                          nbytes=body.get("bytes") if isinstance(body.get("bytes"), int) else None)
            # B7: a stream from this node is already in flight (manual or automatic) -- a `log_offer`
            # arriving mid-upload is the node re-announcing what it holds, not a fresh request. Answering
            # it with another `pull_log` queues a second ask the node runs the moment the first finishes,
            # which re-offers, which asks again... free-running until the byte budget cuts it (B7, field
            # session 2026-09-12). The already-running stream is the single legitimate ask; do not stack
            # a second one on top of it.
            if nid not in self._log_inflight:
                self.pull_log(nid, "offer")
        elif kind == "log_data":
            self._log_asked.discard(nid)          # A25: the node is answering; the ask is no longer outstanding
            self._log_inflight.add(nid)           # B7: ...and the stream itself is running until its `last` chunk
            n = len(str(body.get("chunk", "")))
            self._log_bytes[nid] = self._log_bytes.get(nid, 0) + n
            # A25: only a COMPLETE `last`-terminated stream counts as delivered -- a half-uploaded log
            # that the node abandoned mid-match must still read as owed, or the `reconnect` ask never
            # fires for exactly the node that needs it.
            if body.get("last"):
                self._set_log(nid, "complete", nbytes=self._log_bytes.get(nid, 0))
                self._log_done[nid] = self._log_match
                self._log_inflight.discard(nid)   # B7: stream over -- the NEXT log_offer is a new ask, not a loop
            else:
                self._set_log(nid, "pulling", nbytes=self._log_bytes.get(nid, 0))
        self._log(nid, kind, body, t_recv)
        self._changed()

    def set_phase(self, phase: str, force: bool = False) -> str:
        """`POST /api/phase`. Two guards: the SOURCE phase, and A27's KIT → LOBBY.

        The destination check was never enough. `armed` and `live` are not phases a route may leave
        either: `{phase: "kit"}` from LIVE used to succeed, and `tick()` returns early unless the phase
        is `armed`/`live`, so the match could never reach its timed end — it just sat there while the
        field played on with no whistle coming. Ending a running match is `control{end}` (A30 is the
        same rule for the kit), so this is a 409: correct request, not now.

        Everything a player carries is compiled at the lobby push, so advancing past KIT while somebody
        is still choosing takes their half-made kit into the match (loadout.md §4.4 -- the node says so
        in its own words). The host may still do it deliberately; `force` is that deliberate second tap.

        F411 (VQA round 1, 2026-09-26): PLAY's own CONTINUE TO KIT ▸ still moves `build` -> `kit` first,
        same as before -- but nothing stops an operator reaching LOBBY straight from PLAY by the nav bar
        alone (the tabs are a client-side view switch, not a phase move), which used to skip this guard
        entirely (`self.phase` stayed `build`, never `kit`). Guarded from BUILD too now, not only KIT.
        MUSTER stays unguarded on purpose: a session that has not even reached PLAY yet has no game to be
        half-kitted out of."""
        if phase not in PHASES or phase in ("armed", "live", "recap"):
            raise ValueError("phase must be one of muster|build|kit|lobby (armed/live/recap are driven by start/end)")
        if self.in_play():
            raise ConflictError(
                f"the match is {self.phase.upper()} — end it (control END) before moving the session back to "
                f"{str(phase).upper()}; `force` does not apply")
        if phase == "lobby" and self.phase in ("build", "kit") and not force:
            not_ready = [p.get("display") or p["player_id"] for p in self.players.values() if not p.get("ready")]
            if not_ready:
                greens = len(self.players) - len(not_ready)
                raise NotReadyError(
                    f"{len(not_ready)} of {len(self.players)} are not READY: {', '.join(not_ready)}",
                    not_ready, greens, len(self.players))
        self._roll_forward_from_recap()        # leaving RECAP by the nav is starting the next match too
        was = self.phase
        self._set_phase(cast(Phase, phase))  # validated against PHASES above
        # F337 (d): no station re-send here. A pushed game keeps the LOAD lock in every pre-match phase
        # (`_station_lock_s`), so moving between them changes nothing a station was told.
        self._changed()
        return self.phase

    # ---------- A25 background log sync / A29 versions ----------
    def set_option(self, key: str, value: Any) -> dict:
        """`PUT /api/options`. Unknown keys and out-of-table values are a 400, not a silent no-op --
        an option the operator set and MC quietly ignored is the F40 shape."""
        if key not in OPTION_DEFAULTS:
            raise ValueError(f"unknown option {key!r}")
        allowed = OPTION_VALUES.get(key)
        if allowed and value not in allowed:
            raise ValueError(f"{key} must be one of {'|'.join(allowed)}")
        self.options[key] = value
        self._changed()
        return dict(self.options)

    def _log_sync_auto(self) -> bool:
        return self.options.get("log_sync", "auto") == "auto"

    def pull_log_refusal(self, nid: str, reason: str = "manual") -> str | None:
        """Ask ONE node for its log (contracts A25 `pull_log {reason}`). Returns None when the ask went out,
        else a refusal code (O11): `no_node`, `utility_node`, `auto_sync_off`, `already_asked`,
        `budget_spent` (the ~1 MB per-MATCH cap) or `push_failed` (the node is off the net).

        Refused for a utility phone (F106(d): a station never binds a match, so its log holds nothing
        about one), for a node past the ~1 MB budget, and -- for every reason but `manual` -- when
        `log_sync` is `"manual"`. The NODE decides when to answer; MC never waits on it."""
        if reason not in PULL_REASONS:
            raise ValueError(f"pull_log reason must be one of {'|'.join(PULL_REASONS)}")
        nv = self.nodes.get(nid)
        if nv is None:
            return "no_node"
        if nv.get("node_type") == "utility":
            return "utility_node"
        if reason != "manual" and not self._log_sync_auto():
            return "auto_sync_off"
        if reason != "manual" and nid in self._log_asked:
            return "already_asked"                        # one outstanding automatic ask per node
        if self._log_bytes.get(nid, 0) >= 1_000_000:      # the existing per-MATCH cap
            return "budget_spent"
        try:
            sent = self.net.push(nid, "pull_log", {"reason": reason})
        except Exception:
            import logging
            logging.getLogger("brx.mc").warning("pull_log to %s failed", nid, exc_info=True)
            return "push_failed"
        if sent is False:                                 # NetServer: no live socket, or the frame would not encode; a fake returns None
            return "push_failed"
        if reason != "manual":
            self._log_asked.add(nid)
        return None

    def pull_log(self, nid: str, reason: str = "manual") -> bool:
        """`pull_log_refusal` as a bool: whether the ask went out."""
        return self.pull_log_refusal(nid, reason) is None

    def _set_log(self, nid: str, state: str, *, reason: str | None = None,
                 lines: int | None = None, nbytes: int | None = None) -> None:
        """`NodeView.log` -- the operator's per-node view of the log sync, fed ONLY by what the node
        reports (`status.log`, `log_offer`, the `log_data` stream). MC asking does not make it
        `offered`: the phone answers when it is safe, and the board must show the phone's truth."""
        nv = self._node_view(nid)
        cur = dict(nv.get("log") or {})
        # A completed stream stays COMPLETE until something new happens. The phone idles back to
        # `none` the moment it finishes, and taking that literally would erase the one state the
        # operator is looking for two seconds after it appeared.
        if cur.get("state") == "complete" and state == "none":
            return
        cur["state"] = state
        cur["last_t"] = self.now_ms()
        if reason is not None:
            cur["reason"] = reason
        else:
            cur.pop("reason", None)      # never carry a stale reason ("2 facts pending") into a new state
        if lines is not None:
            cur["lines"] = lines
        if nbytes is not None:
            cur["bytes"] = nbytes
        nv["log"] = cur

    @staticmethod
    def _parse_log_status(raw: Any) -> tuple[str, str | None] | None:
        """`"held(2 facts pending)"` → `("held", "2 facts pending")`; `"none"`/`"offered"`/`"pulling"`
        pass through. Anything else is ignored rather than shown -- the node is the only writer of
        this string and a shape we do not know is a bug to fix on the node, not a state to render."""
        if not isinstance(raw, str) or not raw:
            return None
        s = raw.strip()
        if s.startswith("held(") and s.endswith(")"):
            return ("held", s[5:-1] or None)
        if s in ("none", "offered", "pulling", "held", "complete"):
            return (s, None)
        return None

    def _note_version(self, nid: str, app_ver: Any, platform: Any, device: Any = None) -> None:
        """A29: keep the node's REAL build. Never blank a known value with an absent one -- a status
        body that omits the field is a heartbeat, not a downgrade. F564: the same for the phone's make and model."""
        nv = self._node_view(nid)
        if isinstance(app_ver, str) and app_ver:
            nv["app_ver"] = app_ver
        if isinstance(platform, str) and platform:
            nv["platform"] = platform
        if isinstance(device, str) and device.strip():
            nv["device"] = device.strip()[:64]

    def _in_the_field(self, nv: dict, now: int) -> bool:
        """Is this node part of THE FIELD for A29's version comparisons?

        `self.nodes` is every node that ever said hello this session, and a bound one is never pruned,
        so a phone swapped out an hour ago still sat in the muster header and -- worse -- could still be
        `newest`, ambering every phone actually on the pitch with OLDER THAN THE FIELD for a build
        nobody is carrying. The line is the one the readiness board already draws (`OFFLINE_AFTER_MS`):
        past it a node is not quiet, it is gone. A station is excluded outright -- a utility phone is
        not in the match."""
        if nv.get("node_type") == "utility":
            return False
        seen = nv.get("last_seen_ms") or 0
        return not (seen and (now - seen) > OFFLINE_AFTER_MS)

    def _newest_field_version(self) -> tuple[int, int, int] | None:
        """The highest PARSABLE app version among the PLAYER nodes still in the field -- what "older
        than the field" measures against."""
        best = None
        now = self.now_ms()
        for nv in self.nodes.values():
            if not self._in_the_field(nv, now):
                continue
            # An INCOMPATIBLE build is not "the field" -- it is a phone that cannot play. Counting it
            # would let one rogue 0.2.0 amber every correct phone on the board with OLDER THAN THE FIELD.
            if not compatible(nv.get("app_ver")):
                continue
            v = parse_app_ver(nv.get("app_ver"))
            if v and (best is None or v > best):
                best = v
        return best

    def versions(self) -> VersionsView:
        """A29 muster header: `PHONES · 3 × 0.1.9 · 1 × 0.1.8`. `field` counts the PLAYER nodes by the
        version string each reported (an unparsable one included, verbatim -- the operator needs to see
        `hud-0.2` said out loud); `newest`/`release` are the two things a phone can be behind. A node MC
        has not heard from in `OFFLINE_AFTER_MS` has left the field and is counted in neither."""
        field: dict[str, int] = {}
        now = self.now_ms()
        for nv in self.nodes.values():
            if not self._in_the_field(nv, now):
                continue
            av = nv.get("app_ver")
            if isinstance(av, str) and av:
                field[av] = field.get(av, 0) + 1
        newest = self._newest_field_version()
        return {"field": field,
                "newest": ".".join(str(x) for x in newest) if newest else None,
                "release": self.release_version,
                "mc_major": app_tier()}

    def _version_flags(self, nv: dict) -> tuple[list[str], list[str]]:
        """The A29 readiness lines for one node: (blockers, ambers).

        RED only for a build MC knows it cannot play with. An UNPARSABLE version is amber by design
        (A1: amber never blocks) -- the old hard-coded `hud-0.2` would otherwise have red-flagged every
        phone in the field the day this landed."""
        blockers, ambers = [], []
        av = nv.get("app_ver")
        ok = compatible(av)
        if ok is None:
            ambers.append(f"APP VERSION UNKNOWN ({av}): UPDATE THE APP" if isinstance(av, str) and av else "APP VERSION UNKNOWN: UPDATE THE APP")
            return blockers, ambers
        if not ok:
            # `compatible()` answered a bool, so `parse_app_ver` parsed `av`: it is a version STRING.
            shown = av.split("+", 1)[0] if isinstance(av, str) else av
            blockers.append(f"APP {shown} INCOMPATIBLE WITH MC (NEEDS {app_tier()}): UPDATE THE APP")
            return blockers, ambers
        mine = parse_app_ver(av)
        newest = self._newest_field_version()
        if newest and mine and mine < newest:
            ambers.append(f"APP OLDER THAN THE FIELD ({'.'.join(str(x) for x in mine)} < {'.'.join(str(x) for x in newest)}): UPDATE THE APP")
        rel = parse_app_ver(self.release_version)
        if rel and mine and mine < rel:
            ambers.append(f"APP OLDER THAN THE RELEASE ({'.'.join(str(x) for x in mine)} < {self.release_version}): UPDATE THE APP")
        return blockers, ambers

    def _respawn_rules_warning(self) -> str | None:
        """Review finding, 2026-09-19: a mixed fleet is ALLOWED — the 0.4 compatibility gate
        (`_refuse_incompatible_app`) is unrelated and untouched — but an app below `RESPAWN_PROFILE_MIN_APP`
        has no `respawn_profile` at all and keeps the OLD spawn-protection rules (protected at go-live,
        the trigger live at respawn), not today's (protected only when the game sets it, the trigger held
        until the weapon delay). Names every bound player still on one, in a friendly, never-blocking line
        for the readiness board. `None` when nobody is behind, or their version cannot be read at all."""
        behind = [self.players[pid].get("display") or pid
                  for pid, p in self.players.items()
                  if (nid := p.get("node_id")) and (nv := self.nodes.get(nid))
                  and compatible(av := nv.get("app_ver")) and (v := parse_app_ver(av)) and v < RESPAWN_PROFILE_MIN_APP]
        if not behind:
            return None
        return (f"APP TOO OLD FOR TODAY'S RESPAWN RULES ({', '.join(behind)}): UPDATE THE APP TO "
                + ".".join(str(x) for x in RESPAWN_PROFILE_MIN_APP))

    def _weapon_app_blockers(self, nv: dict) -> list[str]:
        """Required victim-side engines for weapons anywhere on this roster.

        The victim cannot infer the shooter's catalog row. Node-driven effects therefore arrive in the
        game-wide bundle and every phone must know how to execute them. Keep this generic so the next
        weapon feature gets an explicit release boundary instead of another partial field deployment.
        """
        present = {w.get("weapon_id")
                   for p in self.players.values()
                   for w in ((p.get("loadout") or {}).get("weapons") or [])}
        raw_requirements = self.compiler.catalog.app_requirements()
        requirements = {w["weapon_id"]: (parse_app_ver(w.get("min_app")), w.get("name") or w["weapon_id"])
                        for w in raw_requirements if w.get("min_app")}
        have = parse_app_ver(nv.get("app_ver"))
        if have is None:
            return []  # the existing version-unknown path is amber here and a hard refusal at START
        out = []
        for wid in sorted(present):
            requirement = requirements.get(wid or "")
            if requirement and (minimum := requirement[0]) is not None and have < minimum:
                _, label = requirement
                out.append(f"APP CANNOT RUN {str(label).upper()} (NEEDS {'.'.join(str(x) for x in minimum)}): UPDATE THE APP")
        return out

    # ---------- readiness ----------
    def _readiness_node(self, p: Player, g: dict, nid: str | None, nv: dict, pf: dict,
                        now: int, blockers: list[str], ambers: list[str]
                        ) -> Literal["ok", "unconfirmed", "reverted", "unknown"]:
        """Decide the scan identity and the node's link, battery, and app alerts."""
        scan = next((s for s in self.scan_rows if s.get("gun_id") == p.get("gun_id")), None)
        identity = scan["identity"] if scan else ("ok" if g else "unknown")
        if not nid:
            # NOT a fault: before a phone has ever connected this is the expected state.
            # It still blocks the start (a player with no phone cannot play), but it must not
            # read as a broken gun — Tony, 2026-09-01: "it makes it look like the guns are
            # broken. They are simply disconnected."
            blockers.append(WAITING_FOR_PHONE)
        elif nv.get("last_seen_ms") and (now - nv["last_seen_ms"]) > OFFLINE_AFTER_MS:
            # Gone, not faulty. Say it once instead of listing the four symptoms of it.
            # Guarded on the key EXISTING: a node that has never reported has no last_seen at all,
            # and treating the epoch as its timestamp read "OFFLINE (LAST SEEN 20698D16H)".
            blockers.append(f"OFFLINE (LAST SEEN {self._human_age(now - nv['last_seen_ms']).upper()}): RECONNECT THE PHONE")
        else:
            age = now - nv.get("last_seen_ms", 0)
            if age > STALE_AFTER_MS:
                ambers.append(f"STALE LINK ({self._human_age(age).upper()})")
            if not nv.get("synced"):
                blockers.append(CLOCK_NOT_SYNCED)
            if pf.get("ssid_ok") is False or pf.get("mc_reachable") is False:
                # A28.3: for a node that is actually TALKING to us over backhaul, the field Wi-Fi is
                # not the path that matters — §5c gates (d)/(f) become warnings, not reds. Blocking
                # the start on "wrong Wi-Fi" for a phone whose status arrived over its data plan
                # would make backhaul unusable on exactly the fields it exists for.
                if nv.get("reach") == "backhaul":
                    # F144 (field 2026-09-12): not even amber. A phone MC IS TALKING TO is ready, and
                    # an amber CHECK on every backhaul player made the first real tunnel match read as
                    # a board full of faults. The path is a TAG on the row (`reach`), not a complaint.
                    pass
                elif nv.get("last_reach") == "backhaul":
                    # F155: this phone's last known path to MC was the internet, so "WRONG WI-FI" is
                    # a lie — it is on the network it has always been on and the TUNNEL is what went
                    # away. Say the thing the operator can act on: how long since we heard from it.
                    pub = (self.lan.get("public") or {}).get("status")
                    blockers.append(not_reached_line(self._human_age(max(0, age)).upper(), pub == "error"))
                else:
                    blockers.append(WRONG_WIFI)
            mc_host = (self.lan.get("ws_url") or "").split("//")[-1].split(":")[0]
            if off := off_field_wifi_line(pf.get("ssid"), self.lan.get("ssid"), pf.get("wifi_ip"), mc_host):
                ambers.append(off)   # F698: amber, never a gate: the phone may well reach MC, as a backhaul phone does
            # Bench 2026-09-17: the config-push ack, read early so the flapping amber below can tell
            # an UNPROVEN headset from one that already answered THIS push. `self.acks` survives a
            # link drop (only `_on_status`'s `nv["headset"]` gets popped), so it is the one fact this
            # check can trust once the gun has gone dark.
            push_ack = self.acks.get(p["player_id"])
            echoed_this_push = bool(self.lobby_pushed and push_ack and push_ack.get("ok") and push_ack.get("gun_echo"))
            if pf.get("gun_flapping") is True and not (echoed_this_push and pf.get("gun_linked") is False):
                # Bench 2026-09-17: a gun whose headset is off takes the link and drops it within
                # seconds, again and again. The row used to swap GUN LINK LOST (red) for HEADSET
                # CONFIRMING (amber) with every cycle. The phone counts the quick drops and says so;
                # the board shows one steady amber line instead — but only while the headset/echo is
                # still UNPROVEN. A gun that already answered this push and then goes dark is a real
                # fault, not a flapping headless gun, so the red returns (F-2026-09-17b).
                ambers.append(GUN_FLAPPING_LINE)
            elif pf.get("gun_linked") is False:
                blockers.append(GUN_LINK_LOST)
            if nv.get("battery") is None:
                ambers.append(BATTERY_UNREAD)
            if pf.get("phone_batt") is not None and pf["phone_batt"] < BATTERY_LOW_PCT:
                ambers.append(PHONE_BATTERY_LOW)
            if pf.get("screen_on") is False or pf.get("foreground") is False:
                ambers.append(SCREEN_OFF)
            if (lost := self._node_loss(nv, "outbox")) > 0:
                ambers.append(outbox_lost_line(lost))     # O6: the card reads CHECK and counts in the AMBER tile
            # Bench 2026-09-17 (Tony): firmware is often unreadable over BLE and says nothing about health, so an
            # unread version is not an amber. The card still shows the version when the phone reports one.
            vb, va = self._version_flags(nv)          # A29: the app build this phone is actually running
            blockers.extend(vb)
            ambers.extend(va)
            blockers.extend(self._weapon_app_blockers(nv))
        if identity in ("reverted", "unknown") and g:
            blockers.append(IDENTITY_REVERTED)
        return identity

    def _readiness_headset(self, p: Player, nv: dict, pf: dict, now: int,
                           blockers: list[str], ambers: list[str]
                           ) -> tuple[Literal["proven", "unknown", "absent"], Literal["echo", "link"] | None]:
        """Decide whether an echo or a held link proves the headset."""
        ack = self.acks.get(p["player_id"])
        no_config = self.lobby_pushed and ack is not None and ack.get("err") == "no_config"
        if no_config:
            # F549: the gun DID answer (a zeroed `$LCD`), so the headset keeps what the link proved; the kit blocks
            blockers.append(GUN_DID_NOT_TAKE_CONFIG)
        if not no_config and self.lobby_pushed and ack is not None and (not ack.get("ok") or not ack.get("gun_echo")):
            blockers.append(GUN_DID_NOT_ANSWER)
            headset, headset_proof = "absent", None
        elif nv.get("headset") == "proven":
            headset, headset_proof = "proven", "echo"     # the gun answered the push: settled
        else:
            # A32: no echo yet, so the LINK is the evidence. A headless gun drops inside ~6 s, so a link
            # this node has held for HEADSET_LINK_PROOF_MS is a headset. Until then the board says so out
            # loud and counts up, instead of the old "HEADSET UNPROVEN UNTIL CONFIG PUSH" that sat amber
            # for the whole muster and told the operator to do something they were going to do anyway.
            # Not for a node that has gone OFFLINE: its `gun_linked_since` is a fact about a phone that
            # is no longer here, and ageing it into a proof would print PROVEN over a dead row.
            since = nv.get("gun_linked_since")
            if since is not None and (now - nv.get("last_seen_ms", 0)) > OFFLINE_AFTER_MS:
                since = None
            if since is not None and (now - since) >= HEADSET_LINK_PROOF_MS:
                headset, headset_proof = "proven", "link"
            else:
                headset, headset_proof = "unknown", None
                if since is not None and pf.get("gun_flapping") is not True:
                    ambers.append(f"HEADSET CONFIRMING (LINK {(now - since) // 1000} S)")
        return headset, headset_proof

    def _readiness_config_proof(self, p: Player, nv: dict,
                                blockers: list[str], ambers: list[str]) -> None:
        """Decide pushed-config, weapon-echo, and pool alerts."""
        # A36 — THE THREE PROOFS THAT THE GUN IS RUNNING THE CONFIG WE PUSHED. Kept apart from
        # the headset chain above: that chain answers "did the gun answer AT ALL", these answer
        # "did it answer for THIS game, with THIS weapon, and is it still holding THAT pool".
        # Every one of them compares against the head MC ACTUALLY PUSHED
        # (`self.bundles[pid]["head"]`), never a fresh re-derivation of it.
        if self.lobby_pushed and (older := self._stale_ack_id(p["player_id"])):
            blockers.append(f"{STALE_ACK_FAULT} ({older}): RE-PUSH")
        if self.lobby_pushed and (echo := self._echo_fault(p["player_id"])):
            blockers.append(echo)
        if self.lobby_pushed and (readback := self._gun_config_fault(p["player_id"])):
            blockers.append(readback)
        if (pool := self._pool_faults.get(p["player_id"])) is not None:
            blockers.append(pool)
        # R2-4/R2-6: the same check where it can only suggest. Amber, so it never gates.
        if (pool_a := self._pool_ambers.get(p["player_id"])) is not None:
            ambers.append(pool_a)
        # The heartbeat's own answer to "which head am I on". Amber, not red: the ack is the
        # authority (it is the gun's word at the moment of the write) and this is a ~2 s sample
        # that can legitimately be one beat behind a fresh push -- so it stands only until the
        # node re-acks.
        if (self.lobby_pushed and nv.get("config_id")
                and nv["config_id"] != self.config.get("config_id")
                and not self._ack_is_current(p["player_id"])):
            ambers.append(f"HOLDING OLDER CONFIG ({nv['config_id']})")

    def _readiness_row(self, p: Player, g: dict, nid: str | None, nv: dict, pf: dict, now: int,
                       identity: Literal["ok", "unconfirmed", "reverted", "unknown"],
                       headset: Literal["proven", "unknown", "absent"],
                       headset_proof: Literal["echo", "link"] | None,
                       blockers: list[str], ambers: list[str]) -> ReadinessRow:
        """Assemble the complete row and decide its final status."""
        # ONE literal, at the end: `ReadinessRow` is total and its docstring is the promise that
        # every path fills every key. Built incrementally that promise was unenforceable; built here
        # the checker holds it.
        row: ReadinessRow = {
            "gun_id": p.get("gun_id") or "", "sticker": g.get("sticker", p.get("gun_id") or "—"),
            "tail": g.get("ble", {}).get("tail", ""), "player_id": p["player_id"], "player_num": p["player_num"],
            "present": bool(nid), "node": "linked" if nid else "none", "identity": identity,
            "headset": headset, "headset_proof": headset_proof,
            # A37: the WEAPON check's own three-state answer, beside the blocker it may also have
            # produced. `not_echoed` is the field's NORMAL answer and is neutral, never green.
            "echo": self._echo_state(p["player_id"]),
            "battery_pct": nv.get("battery"), "battery_age_ms": (now - nv.get("last_seen_ms", now)) if nid else None,
            "last_seen_age_ms": (now - nv.get("last_seen_ms", now)) if nid else None,   # the UI showed "0s AGO" reading a field that didn't exist (2026-08-26)
            "gun_linked": pf.get("gun_linked"),
            "gun_flapping": pf.get("gun_flapping") is True,   # the Armory card shows one steady HEADSET OFF
            # F208: passed through, never judged here. Stale-link cards hide it (the link age says more).
            "pool_stale": nv.get("pool_stale") if nid else None,
            "pool_stale_ms": nv.get("pool_stale_ms") if nid else None,
            # F264: the node's own outcome after a `pool_stale` probe, passed through verbatim.
            "cure": nv.get("cure") if nid else None,
            # A28.3/F144: the path MC is reaching this phone over right now, and the last one it was
            # heard on. The Armory card renders the first as a tag and the second is what makes an
            # unreachable row's reason honest (F155). `ReadinessRow` requires both.
            "reach": nv.get("reach"), "last_reach": nv.get("last_reach"),
            "fw": nv.get("fw"), "phone_batt": pf.get("phone_batt"), "ssid_ok": pf.get("ssid_ok"),
            "mc_reachable": pf.get("mc_reachable"), "synced": nv.get("synced"), "screen_on": pf.get("screen_on"),
            "foreground": pf.get("foreground"),
            "app_ver": nv.get("app_ver"), "platform": nv.get("platform"),   # A29
            "log": nv.get("log"),                                           # A25
            # kept APART. Merging them meant the lobby printed every blocker and every advisory
            # as one run-on blocker string, so a real fault read the same as a shrug.
            "blockers": blockers, "ambers": ambers,
            # `waiting` blocks exactly like `red` but is not a fault: nothing has gone
            # wrong, the phone simply has not arrived yet. Only when the MISSING NODE is
            # the sole complaint — a real problem alongside it still reads red.
            # `waiting` covers BOTH "no phone yet" and "the phone went away": each blocks
            # the start, neither is a fault, and both must read as inactive rather than red.
            "status": ("waiting" if len(blockers) == 1 and (not nid or blockers[0].startswith(("OFFLINE", WAITING_FOR_PHONE)))
                       else "red") if blockers else ("amber" if ambers else "green")}
        # F272 is additive and positive-only: omit it rather than serializing false/null, so an
        # older console and an older persisted snapshot both keep their existing meaning.
        if nid and nv.get("gun_locked") is True:
            row["gun_locked"] = True
        return row

    def readiness(self) -> ReadinessSnapshot:
        now = self.now_ms()
        board: list[ReadinessRow] = []
        claimed = set()
        for p in self.players.values():
            g = self.guns.get(p.get("gun_id") or "", {})
            nid = p.get("node_id")
            nv = self.nodes.get(nid, {}) if nid else {}
            pf = nv.get("preflight") or {}
            blockers, ambers = [], []
            if g:
                claimed.add(g.get("sticker", "").lower())
            identity = self._readiness_node(p, g, nid, nv, pf, now, blockers, ambers)
            headset, headset_proof = self._readiness_headset(p, nv, pf, now, blockers, ambers)
            self._readiness_config_proof(p, nv, blockers, ambers)
            row = self._readiness_row(p, g, nid, nv, pf, now, identity, headset, headset_proof,
                                      blockers, ambers)
            board.append(row)
        unclaimed = [s for s in self.scan_rows if s.get("basename", "").lower() not in claimed]
        greens = sum(1 for r in board if r["status"] == "green")
        # Round-2 B: a fault about the ROSTER AS A WHOLE, not about any one gun, so it cannot live in a
        # board row. Top-level and rendered red by the console, which must not have to recompute the
        # rule client-side to know the push is going to be refused.
        roster_faults = [f] if (f := self._one_team_fault()) else []
        return {"t": now, "roster_size": len(board), "greens": greens, "board": board, "unclaimed": unclaimed,
                "roster_faults": roster_faults, "unrostered_phones": self.unrostered_phone_count(),
                "respawn_rules_warning": self._respawn_rules_warning(),   # review finding: never in `go`
                "go": all(r["status"] not in ("red", "waiting") for r in board) and bool(board) and not roster_faults}

    async def scan(self, duration_s: int = 6) -> list[ScanRow]:
        import asyncio
        self.scan_rows = await self.armory.scan(duration_s)
        got = await asyncio.to_thread(self._read_guns)     # the inventory read takes a file lock: never on the loop
        if got is not None:                                # a failed or corrupt read never replaces the index
            self.guns = got
        self._changed()
        return self.scan_rows

    # ---------- kit-out ----------
    def _on_loadout_request(self, nid: str, pid: str, body: dict) -> None:
        """A10 §4.2: validate against the policy → apply → re-assign → optional try-out → ALWAYS `loadout_ack`.
        A14: `slot` may be "perk"; a pick that knocks the other thing out (ALT-button perk vs second weapon)
        still applies, and the ack carries `dropped {slot, id, name}` + the reason line."""
        p = self.players[pid]
        slot, kind = str(body.get("slot") or ""), str(body.get("kind") or "")
        rid = body.get("id") if isinstance(body.get("id"), str) else None
        if slot == "voice":
            self._on_voice_request(nid, p, rid, body.get("req"))
            return
        if rid and slot == "perk" and kind == "perk":
            rid = canonical_perk_id(rid)                # a live client may still say quick_hands / quick_switch
        weapons, perks = self._catalog_rows()
        # F123: the last argument is the player's CURRENT kit. Only one rule needs it -- `easy_reload` on a
        # chain-reload weapon -- and without it the phone's pick came back ok:true and then silently did not
        # apply (`set_slot` refuses to store the pairing), so the player got no reason at all. The host path
        # (PATCH /api/players) already refused it; this is the phone path catching up.
        ok, reason = _policy.check_request(self.policy(), self.loadout_pool(), slot, kind, rid, weapons, perks,
                                           p.get("loadout"))
        if ok and self.in_play():
            ok, reason = False, KIT_LOCKED          # the kit locks at START: nothing is stored, nothing is pushed
        if ok and not self.lobby_pushed and self.phase != "kit":
            # before KIT the phones are on "setting up" (§4.6); after the push the existing path below still applies
            # the pick (re-push) and only reports the try-out as closed
            ok, reason = False, "Mission Control is still setting up the game"
        dropped = None
        # `new` is only READ under the same `ok` that assigns it below, but nothing said so; bound here
        # to the untouched kit, which is also what a refused pick leaves in place.
        before: Loadout = p.get("loadout") or {"weapons": []}
        new = before
        if ok:
            new = _policy.set_slot(before, slot, kind, rid, perks, weapons)
            asked_perk = new.get("perk")
            try:
                new = self._check_loadout(new)
            except ValueError as e:
                ok, reason = False, str(e)
            else:
                dropped, why = _policy.dropped_by(before, new, weapons, perks)   # A14: Easy Reload vs a second weapon
                if dropped:
                    reason = why
                elif slot == "perk" and asked_perk and not new.get("perk"):
                    # F551 (Codex review): `_check_loadout` dropped the perk the player just asked for; say so, or the
                    # phone shows a perk the player no longer has. A WEAPON pick that drops the held perk says nothing
                    # (Tony 2026-10-25, the no-warnings rule): the assign carries the cleared perk.
                    ws = [w["weapon_id"] for w in new.get("weapons") or []]
                    # the weapon that clashes: the primary unless only the secondary does (Codex review)
                    w0 = ws[0] if ws and self.compiler.perk_block_reason(asked_perk, ws[0]) is not None \
                        else (ws[1] if len(ws) > 1 else (ws[0] if ws else None))
                    pname = next((k.get("name") for k in perks if k.get("perk_id") == asked_perk), asked_perk)
                    wname = next((w.get("name") for w in weapons if w.get("weapon_id") == w0), w0)
                    dropped = {"slot": "perk", "id": asked_perk, "name": pname}
                    reason = f"{pname} does not work with the {wname}"
        if ok:
            p["loadout"] = new
            self.browsing.pop(pid, None)
            self._resend(p)
            self._validate()
            if body.get("try") and kind == "weapon" and rid:
                try:
                    self.tryout(pid, rid)
                except (ValueError, KeyError) as e:
                    self.net.push(nid, "loadout_ack", {"slot": slot, "ok": True, "reason": str(e), "loadout": p["loadout"]})
                    self._changed()
                    return
        self.net.push(nid, "loadout_ack", {"slot": slot, "ok": bool(ok), **({"reason": reason} if reason else {}),
                                           **({"dropped": dropped} if dropped else {}), "loadout": p["loadout"]})
        self._changed()

    def _on_voice_request(self, nid: str, p: Player, voice: str | None, req: object = None) -> None:
        """Tony 2026-11-22: the player picks their voice on the phone's KIT screen. The pick is the same `Player.voice`
        the console sets, so a later console edit wins, and it is refused on the same terms as a loadout pick: the kit
        locks at START (A30) and it opens only on KIT (loadout.md §4.1). The voice is not a loadout rule: a game that fixes
        the weapons (`hud_select` off) still lets the player pick a voice. Always acked."""
        ok, reason = True, None
        if voice is None or voice not in self._voice_ids():
            ok, reason = False, "Unknown voice"
        elif self.in_play():
            ok, reason = False, KIT_LOCKED
        elif not self.lobby_pushed and self.phase != "kit":
            ok, reason = False, "Mission Control is still setting up the game"
        if ok and voice is not None and voice != p.get("voice"):
            p["voice"] = voice
            # A15 `voice_slots` name lines of the OLD family (a spawn pick would keep the old voice's spawn line): a
            # player's own voice change starts the new family on its defaults. The console can pick lines again.
            p.pop("voice_slots", None)
            self._after_player_change(p)
        # The gun plays one line of the voice, another kind on each press (F711), at the game's head volume so it is as loud as in the
        # match. The same voice again plays a line too: the player asked to hear it. Never after the push (the node's
        # gate drops a preview once ARMED anyway).
        if ok and self.phase == "kit" and not self.lobby_pushed:
            try:   # a bad config must never cost the player the ack (as `_kit_volume`)
                # its own RNG: a preview must not shift the seeded A15.1 $PSET roll that `_voice_rng` drives
                turn = self._preview_turn.get(p["player_id"], 0)
                self._preview_turn[p["player_id"]] = turn + 1
                cue = self.compiler.voice_pick_preview(p.get("voice") or "male", p.get("voice_slots"), self._preview_rng, turn)
                frames = [f"$VOL,{self.compiler.head_volume(self.config)},0,*", cue] if cue else []
            except Exception:
                frames = []
            if frames:
                self.net.push(nid, "apply", {"preview": True, "frames": frames})
        # `id` (and the phone's `req` counter, when it sent one) name the pick this ack answers, so the phone keeps a newer
        # pick on screen while an older ack lands, also a second "hear it again" of the same voice.
        self.net.push(nid, "loadout_ack", {"slot": "voice", "ok": ok, **({"reason": reason} if reason else {}),
                                           **({"id": voice} if voice is not None else {}),
                                           **({"req": req} if isinstance(req, int) and not isinstance(req, bool) else {}),
                                           "loadout": p.get("loadout") or {"weapons": []}})
        self._changed()

    def _kit_volume(self, nid: str) -> bool:
        """Tony 2026-11-01: "when players are kitting ... the volume is game volume". The phone writes no `$VOL`
        when it links the gun in KIT, so the gun kept its last level (a preview or a try-out could play quiet).
        On each fresh gun link, MC sends one `$VOL` at the game's head volume. It rides the `tutorial` end
        message, which a KITTED phone already writes verbatim (0.4.30 included), so no phone change is needed.
        A phone in any other phase drops it. Skipped once the game is pushed (the head carries the volume) and
        during a try-out (the try-out frames carry it, and an end message would close that try-out).
        Returns whether it was sent; the caller retries on the next beat of the same link when it was not."""
        pid = self.node_player.get(nid)
        if pid is None or pid in self.trying or self.lobby_pushed or self.in_play():
            return False
        try:
            vol = self.compiler.head_volume(self.config)
        except ValueError as e:   # never let a bad config abort heartbeat handling
            logging.getLogger("brx.mc").warning("kit volume not sent to %s: %s", nid, e)
            return True
        self.net.push(nid, "tutorial", {"end": True, "frames": [f"$VOL,{vol},0,*"]})
        return True

    def tryout(self, pid: str, weapon_id: str | None) -> None:
        p = self.players[pid]
        if weapon_id is None:
            self.trying.pop(pid, None)
            # tell the NODE too — without this the phone stayed on the try-out screen and the gun stayed
            # armed until the next config push (e2e find, 2026-08-26). Teardown = the known end sequence.
            if p.get("node_id"):
                self.net.push(p["node_id"], "tutorial", {"end": True,
                                                          "frames": list(TRYOUT_TEARDOWN)})
            self._changed()
            return
        if self.lobby_pushed or self.in_play():
            raise ValueError("Try-outs are closed — the game has been pushed to the guns")   # A10 §4.4 (was: any node in LOBBY)
        w = next((w for w in self.compiler.weapon_catalog() if w["weapon_id"] == weapon_id), None)
        if not w:
            raise KeyError(weapon_id)
        frames = self.compiler.tutorial_frames(w, self.config["environment"],   # F282: a silenced game tries the quiet frame
                                               silent=bool(_pres.resolve(self.config).get("silent_weapons")),
                                               config=self.config)   # the game's head volume (Tony 2026-11-01)
        self.trying[pid] = weapon_id
        if p.get("node_id"):
            # A WeaponView, not the raw catalog row: the HUD's stat block draws from `bars`, which only
            # `weapon_views` produces (it needs the whole arsenal to rank against). Pushing the raw row
            # sent the try-out card back to the near-empty `stats.dmg` meter (review 2026-08-31).
            from .views import weapon_views
            wv = next((v for v in weapon_views(self._catalog_rows()[0], self.health_pool(p))
                       if v["weapon_id"] == w["weapon_id"]), None)
            self.net.push(p["node_id"], "tutorial", {"weapon": wv or w, "frames": frames})
        self._changed()

    # ---------- lobby ----------
    def _hit_plan(self):
        """A17: ONE hit-audio plan per MATCH, from the whole roster -- PINNED, not recomputed per call.

        It has to be shared. Every gun must carry a row for every cell any weapon in the match keys --
        a hit into a cell the victim's table lacks is dropped in silence (the F11 shape) -- so the plan
        is a property of the MATCH, never of the player being compiled.

        ⚠️ WHY IT IS CACHED, not just derived from the roster each time. This is called on SINGLE-PLAYER
        recompiles too: `_push_config_to` via `_resend` (a loadout or policy change after the lobby is
        pushed, including mid-match) and the late-joiner hydration in the hello path. `hitaudio.plan()`
        allocates free cells as a pure function of the CURRENT roster's weapon mix, so re-deriving it
        after that mix has shifted can hand the recompiled player a table keyed differently from the guns
        already armed. Those guns keep firing on the old cells; the new table has no row for them; every
        such hit is dropped in silence with both ends reporting healthy. `assert_sir_covers_weapons`
        cannot catch it -- it checks ONE head's internal consistency, never cross-player agreement.
        Cells move under `hit_audio_rekey` and under `--distinct-weapon-cells` (F315); either one makes the pin load-
        bearing. With both off the cells never move and the pin is inert.

        `push_config()` clears the pin, so a deliberate full re-push re-derives; nothing else does.

        A LATE JOINER whose weapons the pinned plan never saw is safe only when those weapons sit on a
        STOCK cell: `Plan.cell_for()` returns None, `Compiler._rekey` returns the frame unchanged, and the
        weapon stays on its stock cell, which every gun's table carries because `sir_table` never removes
        a stock row. That is pinned by
        `test_a_player_whose_weapons_the_pinned_plan_never_saw_falls_back_to_STOCK_cells`.

        It is NOT safe for a weapon whose row is conditional (a catalogue `sir_fn` on a cell the base table
        lacks: the Toxin Rifle, the Breacher, the Haze) or that declares `dot`. No gun in the match carries
        that row or that `dot` entry, so its hits vanish in silence. `_plan_gaps` finds such a weapon and the
        hot join is WITHHELD (`_hot_join_withheld`, S16 review 2026-09-19)."""
        if self._pinned_hit_plan is None:
            # `roster()` is the public wire view. S56 added a `weapons[]`/`hir` summary to it, but it
            # still carries no perk or override -- using it here produced an empty plan: conditional
            # Breacher/Toxin rows never reached any head and A17 stopped the push. The compiler needs
            # the authoritative Player records.
            # A56: the pickup weapons ride as a stand-in carrier, so every gun's `$SIR` covers their cells.
            carrier = _compile.Compiler._pickup_carrier(self.station_registry.powerup_slots())
            self._pinned_hit_plan = self.compiler.hit_plan(list(self.players.values()) + carrier,
                                                            rekey=bool(self.config.get("hit_audio_rekey", False)))
        return self._pinned_hit_plan

    def _compile_rolled(self, p: Player):
        """Compile with this push's voice roll (A15.1) and say what was drawn."""
        kw: dict[str, Any] = {"roll": self._voice_rng}
        plan = self._hit_plan()
        if plan is not None:
            kw["plan"] = plan
        try:
            bundle = self.compiler.compile(self._compile_config(), p, self.teams, **kw)
        except Exception as e:
            # F551 (field 2026-10-17): a push-blocking compile error left no trace in mc.log, so the field could not
            # read back why Armor Piercing refused twice. Log it with the traceback, tell the operator, then refuse.
            import logging
            who = p.get("display") or p["player_id"]
            logging.getLogger("brx.mc").exception("COULD NOT COMPILE %s's frames: %s", who, e)
            # Once per player and error while the line is in the feed: a phone retrying its hello every few seconds must
            # not flush it (Opus review), and a new session's empty feed tells it again (Codex review)
            line = f"COULD NOT COMPILE {who.upper()}'S FRAMES: {e}"
            if not any(f.get("text") == line for f in self.feed):
                self._on_feed(self._feed_alert("WITHHELD", line))
            raise
        rolled = (bundle.get("voice") or {}).get("rolled") if isinstance(bundle, dict) else None
        if rolled:
            import logging
            logging.getLogger("brx.mc").debug("voice roll for %s: %s", p.get("display"), rolled)
        return bundle

    def _took_this_config(self, p: Player) -> bool:
        """Is this player's node already PLAYING this match's config?

        Two independent signals, either of which is enough: it acked the config it was pushed (an ack is
        cleared by every push, so one that is standing belongs to the head the node holds now), or its own
        status reports it armed/live. Both mean a fresh head would un-spawn a gun that is in play.

        A node with neither has never taken this match's config — a late joiner, or a phone that arrived
        after the push — and for it a `config` + the same `start` is the HOT JOIN (contracts §5 `start`,
        node.md M-START E5): `engine.js resumeSchedule()` sees a phase that is not `live`, so it reaches
        `_spawn()` and logs "hot-join (+N s)". That path must stay open."""
        if self._ack_is_current(p["player_id"]):     # A36: an ack for a PREVIOUS head proves nothing here
            return True
        return (self.nodes.get(p.get("node_id") or "") or {}).get("arm_state") in ("armed", "live")

    def _compile_and_store(self, p: Player) -> None:
        """The COMPILE half of `_push_config_to`: recompute `p`'s frames and store them, sending
        nothing yet.

        Split out (S56) so a whole-roster repush (`_repush_lobby_config`, and the first `push_config`
        loop) can finish recompiling EVERY player before any push goes out. `roster()`, embedded in
        each `config` push, reads OTHER players' `self.bundles` for their `hir` magnitudes; sending
        inside the same pass that recompiles could hand an early player a roster naming a LATER
        player's brand-new weapon_id beside that later player's OLD, not-yet-recompiled hir numbers --
        a real defect this split exists to close, not a hypothetical one."""
        # The guard `push_config` carries, narrowed to ONE player: a `config` is a head write, and in
        # armed/live that head is the F121 disarmed table with nothing to re-spawn a gun already in play.
        # A node that never took this match's config is the exception — that write is its hot join.
        if self.in_play() and self._took_this_config(p):
            raise ConflictError(_KIT_LOCKED_HOST.format(phase=self.phase.upper(), what="the frames"))
        bundle = self._compile_rolled(p)
        self.bundles[p["player_id"]] = bundle
        self._head_sent_t[p["player_id"]] = self.now_ms()
        self.acks.pop(p["player_id"], None)
        # A36: a fresh head retires every judgement made about the old one. The ack above, the echo
        # that rode with it (derived from the ack, so it goes too) and the pool fault this gun earned
        # against the PREVIOUS `$PSET` all describe a head that no longer exists.
        self._pool_faults.pop(p["player_id"], None); self._pool_ambers.pop(p["player_id"], None)
        if nid := p.get("node_id"):
            # R2-4: `pool_life_n` and `pool_life_hit` too -- the "first life of the match" the below-
            # config advisory is judged on is the first life under THIS head, and a fresh head is a
            # fresh count. (`push_config` is refused in armed/live, so this never renumbers a life
            # inside a running match.)
            for k in ("pool_life_t", "pool_life_judged", "pool_life_hit", "pool_life_n",
                      "pool_amber_pending"):
                self._node_view(nid).pop(k, None)

    def _send_config_to(self, p: Player) -> None:
        """The SEND half of `_push_config_to` (see `_compile_and_store`): push the bundle already
        stored for `p`. A no-op for a player with no node or no stored bundle."""
        nid = p.get("node_id")
        bundle = self.bundles.get(p["player_id"])
        if nid and bundle is not None:
            self.net.push(nid, "config", {"config": self._wire_config(), "frames": bundle, "roster": self.roster()})

    def _push_config_to(self, p: Player):
        self._compile_and_store(p)
        self._send_config_to(p)

    _ONE_TEAM_REFUSAL = "ONLY ONE SIDE HAS PLAYERS (NO HIT CAN REGISTER): MOVE PLAYERS BETWEEN TEAMS"

    def populated_tids(self) -> set[int]:
        """The distinct `$TID` values that actually have somebody rostered on them.

        `$TID` and not `team_id`, because the TID is what the gun reads: two config teams sharing one
        tid are ONE side on the field however they are named, and `_merge_config` does not (yet —
        Tier 1) refuse that shape."""
        by_team = {t["team_id"]: int(t["tid"]) for t in (self.config.get("teams") or []) if "tid" in t}
        return {by_team[t] for p in self.players.values() if (t := p.get("team_id")) in by_team}

    def one_team_fault(self) -> bool:
        """THE team-fault predicate — round-2 fix pass B, corrected by round-3 MERGE-0 (2026-09-13).

        `(declared teams >= 2) and (rostered players >= 2) and (populated $TIDs < 2)`. Defined ONCE
        and read by the push/start gate (`_refuse_one_team`), the readiness fault
        (`readiness()["roster_faults"]`), FIELD-1's rebalance trigger (`_reteam_for_config`) and the
        console's demo mirror (`webapp/mc/src/mock/backend.ts rosterFault`). Two rules for this could
        disagree, and the one place they would disagree is a match that scores nothing.

        Field cause: `set_config` used to re-team every player whose team the new mode does not have
        onto `teams[0]`, so switching a four-player FFA session to TDM put all four on BLUE. The gun
        refuses friendly damage, so such a match registers NOTHING for its whole length and says
        nothing about it — the worst kind of failure this console can ship. (FIELD-1 now re-teams by
        INDEX and rebalances, so the gate should fire far less often; it is still the backstop.)

        Round-3 MERGE-0 replaced "every declared team is populated", which was wrong twice:
          * TDM advertises 2–4 teams and the objective modes allow three, so a 2/2/0 over three
            declared sides PLAYS — and the old rule refused it unforceably.
          * `counts` was keyed by `team_id`, so two teams sharing one `$TID` both read "populated"
            and the gate PASSED a roster where no hit can register.

        Scoped on the TEAM COUNT rather than the mode name: `ffa` AND `lms` both declare the single
        `ffa` team, where sharing it is the design. `< 2` players: "one side" says nothing about a
        roster that holds one person — a solo session has nobody to shoot whatever the teams say, and
        single-player fixtures/bench sessions are an ordinary way to drive MC. Uneven is not a fault —
        1 v 3 plays, and full auto-balance is a later tier.

        Deliberately NOT bypassable by `force`, for `_refuse_push_in_play`'s reason: `force` overrides a
        READINESS judgement the operator can see and accept. This is a statement about what the field
        can physically do, and no amount of operator intent changes it.
        """
        if len(self.config.get("teams") or []) < 2 or len(self.players) < 2:
            return False
        if self.config.get("mode") == "ffa":
            # Belt: `default_config("ffa")` declares the single `ffa` team, so the team-count clause
            # above already covers it HERE — but the console's demo backend applies a bare `{mode}`
            # patch without rebuilding `teams`, and sharing the one team is the design in FFA however
            # many teams the config still carries. One predicate for both sides means both clauses.
            return False
        return len(self.populated_tids()) < 2

    def _one_team_fault(self) -> str | None:
        """The one predicate, worded for the operator. Never a second rule."""
        return self._ONE_TEAM_REFUSAL if self.one_team_fault() else None

    def _refuse_one_team(self) -> None:
        if fault := self._one_team_fault():
            raise ValueError(fault)

    def _refuse_stale_ack(self) -> None:
        """A36: no whistle while a gun is on record as holding a PREVIOUS head.

        Deliberately NOT bypassable by `force`, for `_refuse_push_in_play`'s reason. `force` is the
        operator's override of a READINESS judgement they can see and accept -- a phone that is off,
        a battery MC never read. This is not a judgement: it is the gun telling us, in its own
        words, which game it is running, and it is exactly the field failure of 2026-09-12 (guns ran
        a previous push in nearly every match and nothing on screen said so). RE-PUSH clears it in
        one click; dropping the player to STANDBY clears it too.
        """
        stale = [(self.players[pid].get("display") or pid, cid)
                 for pid in self.players if (cid := self._stale_ack_id(pid))]
        if stale:
            who = ", ".join(f"{d} (acked {c})" for d, c in stale)
            raise ValueError(
                f"{len(stale)} gun(s) last answered an OLDER config: {who}. The head they are holding "
                f"is not the game you are about to start — RE-PUSH the config (or move them to "
                f"STANDBY) before the whistle")

    _RE_PUSH_ON_LOBBY = "RE-PUSH CONFIG on LOBBY"

    def _refuse_echo_mismatch(self, force: bool = False) -> None:
        """R2-5: nor while a gun has answered THIS head with another weapon's magazine.

        A36's echo proof was red on the board and silent at the whistle. An echo
        mismatch leaves the ack CURRENT (it is this config's ack; it is the ECHO inside it that
        disagrees), so `all_acked()` was true and `start()` had nothing to refuse on -- while the
        board was telling the operator the gun is carrying last game's loadout.

        FORCEABLE, unlike `_refuse_stale_ack` (F3-lane iteration 3, 2026-09-13). The stale ack is
        the gun NAMING another game; this one rests on an INFERENCE we have never benched.
        `protocol/brx-protocol.md` records `$ALCD` as streaming one frame per round FIRED and one
        per round RELOADED, and `engine.js` latches the first slot-0 `$ALCD` of the 1.5 s window
        after the head write -- nobody has measured what a v4.32 gun actually emits there. If a
        `$WEAP` write makes it emit a RELOAD burst, the echo carries a partial magazine, every
        re-push reproduces that byte for byte, and a force-proof refusal would leave STANDBY as the
        only way to field that player. The refusal therefore names BOTH exits.

        TODO-FOLLOWUP: bench what a v4.32 gun emits in the 1.5 s after a `$WEAP` head write (a full
        magazine `$ALCD`, a reload burst, or nothing). That measurement decides whether this
        refusal can go back to being force-proof.

        `not_echoed` NEVER refuses: on our v4.32 units the ordinary answer to a head write is
        `$START`'s `$LCD` and nothing more (A37), so refusing on it would refuse every whistle in
        the field. The absence of a proof is not a fault.
        """
        if force:
            return
        bad = [(self.players[pid].get("display") or pid) for pid in self.players
               if self._echo_state(pid) == "mismatch"]
        if bad:
            raise ValueError(
                f"{len(bad)} gun(s) echoed a weapon this config did not compile: {', '.join(bad)}. "
                f"They answered this push holding another loadout — {self._RE_PUSH_ON_LOBBY}, or "
                f"HOST OVERRIDE if the gun keeps echoing the same magazine (the echo rule is "
                f"unbenched on this firmware)")

    def _refuse_push_in_play(self) -> None:
        """A full config push during a running match is a SAFETY refusal, not a readiness one.

        The node writes `frames.head` on every `config` (`engine.js _applyConfig`) and sets
        `spawned = false` with no spawn or revive behind it. Since A23/F121 that head is the fn-28
        DISARMED `$SIR` table — every cell registers a `$HIR` with no sound, no flash and no pool
        movement — and the REAL table now rides `frames.spawn` / `frames.revive`. So a push to a live
        gun leaves a player who still hears their own gun fire, still gets hit, and takes no damage
        until their next life. Before F121 the same push merely re-armed the live table, which is why
        it was only ever a note ("never push config after START") and is now a guard.

        Deliberately NOT bypassable by `force`: `force` is the operator's override of a READINESS
        judgement (a red row they can see and accept). This is a statement about what the push does to
        a gun that is in play, and no amount of operator intent changes it. RECALL or END first.
        """
        if self.in_play():
            raise ValueError(f"the match is {self.phase.upper()}: pushing the config now would re-arm every "
                             "gun with the DISARMED head and leave it unable to take damage until its next "
                             "life. RECALL to return the field to KIT, or END the match first")

    def push_config(self, force: bool = False) -> dict:
        """Compile + push every player's bundle. `force` is the OPERATOR OVERRIDE.

        Field 2026-08-30: one phone dropped its BLE link, its row went red, and the push was refused
        with no way past it — the operator could see the whole field was otherwise ready and had no
        recourse. `start()` has had a `force` since A6; push did not, which is the inconsistency that
        stranded the session. A forced push still compiles and sends to every BOUND node; a player
        whose gun is not linked simply will not ack, which the lobby already shows.

        ⚠ NOT in ARMED or LIVE, and `force` does not open that door (`_refuse_push_in_play`).
        """
        self._refuse_push_in_play()       # before any side effect: a refused push must change nothing
        # F402: chaos/the CLI/an older console can reach this without ever calling `load_game()`, so the
        # hard hill gate has to live here too, or a direct push is the bypass LOAD itself was closed against.
        self._refuse_pending_roll()
        self._refuse_koth_hill()
        # A push after the whistle is for the NEXT match. The roll is the one side effect that may come
        # before a refusal below: the operator has already moved on, and the roll is what they asked for.
        self._roll_forward_from_recap()
        self._pinned_hit_plan = None      # A17: a full re-push is the ONE place the hit-audio plan re-derives
        rd = self.readiness()
        if not self.players:
            raise ValueError("no players — add someone to the roster first")   # force must not bypass this
        # A28.4: a mode that declares `requires_coverage` needs FULL coverage at push time. Not a red on
        # the board and not `force`-able: the mode is asking for something no gun can do alone, so a
        # push without it would arm a game that cannot be scored.
        if _requires_coverage(self.config.get("mode", "")):
            cov = self.coverage()
            if cov["level"] != "full":
                raise CoverageRequired(
                    f"{self.config.get('mode')} needs FULL coverage (every player's phone on cellular "
                    f"through the tunnel); {cov['on_cellular']} of {cov['bound']} bound phone(s) are", cov)
        # Round-2 B: read the BOARD, not `go` — `go` is now also false for a `roster_faults` entry,
        # which is a different refusal with its own (unforceable) wording further down. Gating the
        # override on `go` printed "readiness has reds — clear them before pushing" with an EMPTY list
        # for a one-team roster, and `force` then walked straight past the safety gate's own message.
        #
        # A37/F271: …minus the four proof prefixes that SAY "RE-PUSH" and are cured by
        # this very call (a fresh head clears the ack, the echo derived from it and the pool
        # judgement made against it), so counting them as reds in the push's own way left the
        # operator with `force` as the only exit from a state the board had just told them to leave.
        # `force` is the override of a judgement they can see and accept; this is not that. START is
        # untouched — `_refuse_stale_ack` refuses the whistle and `force` does not open it either.
        # F3 (iteration 3): `waiting` blocks the FIRST push only. A phone that has not arrived cannot
        # be handed a head it has never been offered one of -- that is the field rule of 2026-09-01 and
        # it still stands. But a RE-push is a different question: `lobby_pushed` is already True, this
        # roster has a compiled bundle per player (`_repush_lobby_config` loops the whole roster, not
        # the bound ones), and `_hydrate` hands the bundle over on the node's hello. So the head IS
        # delivered to the phone that is still walking to the field, and counting it as a blocker made
        # the ordinary re-push render on the console as the forcing variant -- "RE-PUSH CONFIG OVER 1
        # BLOCKED" -- because one operator had not switched their phone on yet.
        is_repush = self.lobby_pushed

        def _blocks_push(r) -> bool:
            if r["status"] == "waiting":
                return not is_repush              # first push only: no push reaches a phone that is not here
            return r["status"] == "red" and any(not cured_by_push(b) for b in r["blockers"])

        rows_blocked = any(_blocks_push(r) for r in rd["board"])
        if rows_blocked and not force:
            # R2-10 (polish loop iteration 2): NAME WHAT ACTUALLY BLOCKS. This listed the RED rows
            # only, so a roster held up solely by a phone that has never arrived -- the `waiting`
            # branch above, the commonest refusal of the whole muster -- printed "readiness has reds
            # ... : " and then nothing at all after the colon. An empty list is worse than no list:
            # it reads as a bug in MC rather than as a phone somebody has to go and switch on.
            waiting = [self.players[r["player_id"]].get("display") or r["sticker"]
                       for r in rd["board"] if _blocks_push(r) and r["status"] == "waiting"
                       and r["player_id"] in self.players]
            reds = [f"{r['player_num']}:{'/'.join(b for b in r['blockers'] if not cured_by_push(b))}"
                    for r in rd["board"] if r["status"] == "red" and _blocks_push(r)]
            parts = []
            if waiting:
                parts.append(f"{len(waiting)} phone(s) not arrived: " + ", ".join(waiting))
            if reds:
                parts.append("red: " + "; ".join(reds))
            raise ValueError("readiness blocks the push — clear it before pushing, or push with force: "
                             + " · ".join(parts))
        if rows_blocked:
            import logging
            logging.getLogger("brx.mc").warning(
                "FORCED push over %d red row(s): %s", sum(1 for r in rd["board"] if r["status"] == "red"),
                        "; ".join(f"{r['player_num']}:{'/'.join(r['blockers'])}"
                                  for r in rd["board"] if r["status"] == "red"))
        res = self._validate()
        if not res["ok"]:
            raise ValueError("config invalid: " + "; ".join(res["errors"]))
        # Round-2 B, AFTER `_validate()`: a config broken in its own right (F82's neutral team, a
        # missing objective source) has a more specific thing to say than "move somebody", and those
        # errors name the actual repair. This is the last gate before anything is sent.
        self._refuse_one_team()
        # Bench 2026-11-01: end each open try-out through its own path, so the node writes the try-out's teardown
        # before the head below instead of the try-out being dropped silently. This does NOT make the gun answer the
        # head's `$START` with a zeroed `$LCD` (the wire showed none even after the teardown's `$STOP`); the phone's
        # F636 proof is what stops that gun acking `no_config`.
        for pid in list(self.trying):
            if pid in self.players:
                self.tryout(pid, None)
        self.trying.clear()
        # R2-1 (polish loop iteration 2): a push onto an ALREADY-PUSHED lobby is a RE-PUSH, and it is
        # the same action `set_config` performs after an edit -- so it runs the SAME body. It had its
        # own inline version here, which bumped the game number (`_next_game_no`) for a game nobody
        # has started and re-derived "pushed" from scratch. Two bodies for one action is how the
        # console ended up with a button for only one of them: every new fault line says RE-PUSH, and
        # the only control that reached this path was labelled PUSH CONFIG & ARM, which disappears
        # the moment the first push lands. `repushed` is what lets the console say which one it did.
        if is_repush:
            # F6 (iteration 3): and it MINTS A FRESH `config_id`, exactly as the edit path does.
            # R2-1 kept the id on the grounds that a re-push is "the same head again" -- and that made
            # the re-push impossible to PROVE. `_repush_lobby_config` clears `acks`; an ack that was
            # already on the wire when it did lands a moment later carrying the SAME id, satisfies
            # `_ack_is_current`, and the board reads ACKED for a head that gun never took. That is the
            # exact failure A36 exists to catch, re-introduced by its own cure. With a fresh id the
            # in-flight ack is simply stale (the row says so, naming the old id) until the gun answers
            # the head it now holds, and the phone's own "start for a config I do not hold" check does
            # the same work on its side. No new wire field buys that.
            # ...the same operation a per-player recompile takes (`_fresh_head_repush`): fresh id,
            # fresh heads for everybody, acks/echo/pool judgements dropped.
            self._set_phase("lobby")            # A58: before the re-push, which re-arms the stations with the LOAD lock
            self._fresh_head_repush()
            self._auto_tunnel_kit()
            self._changed()
            return {"ok": True, "acks": self.acks, "repushed": True,
                    "config_id": self.config["config_id"]}
        self._next_game_no()
        # S56: compile everybody first, then send -- see `_repush_lobby_config`'s own note on why a
        # roster read (`hir`) needs every player's bundle to be the CURRENT one before any push goes out.
        for p in self.players.values():
            self._compile_and_store(p)
        for p in self.players.values():
            self._send_config_to(p)
        self.lobby_pushed = True
        self._set_phase("lobby")
        self.station_registry.reset_for_load()  # A58: the LOAD lock reads the phase set above
        self.station_registry.arm_stations()                    # A13.5: every assigned station learns this game's number
        self._auto_tunnel_kit()
        self._changed()
        self.persist_now()                     # A59: a crash in the snapshot debounce must not lose the game_no bump
        return {"ok": True, "acks": self.acks, "repushed": False,
                "config_id": self.config["config_id"]}

    # ---------- A36: is the ack we are holding an ack for the config we are about to start? ----------
    def _ack_is_current(self, pid: str) -> bool:
        """An ack proves the CURRENT head or it proves nothing.

        An ack with no `config_id` at all is NOT current. Every app that has ever shipped sends one
        (`envelope.REQUIRED["ack_config"]` has required it since the wire existed) and MC's own fakes
        send one, so the only way to reach this is a hand-built body -- and "I could not tell you
        which game I took" must never read as "I took yours"."""
        ack = self.acks.get(pid) or {}
        return bool(ack.get("ok") and ack.get("gun_echo")
                    and ack.get("config_id") == self.config.get("config_id"))

    def _stale_ack_id(self, pid: str) -> str | None:
        """The PREVIOUS `config_id` this player's gun answered for, when that is what it answered for.

        Only for an ack that is otherwise good (ok + an echo): a `{ok: false}` ack is already the
        board's "GUN DID NOT ANSWER CONFIG" and saying both about one row helps nobody."""
        ack = self.acks.get(pid) or {}
        if not (ack.get("ok") and ack.get("gun_echo")):
            return None
        cid = ack.get("config_id")
        return str(cid) if cid and cid != self.config.get("config_id") else None

    def _echo_fault(self, pid: str) -> str | None:
        """A36: does the gun's own answer to the head match the WEAPON that head wrote?

        `gun_echo` was only ever tested for truthiness. It is the gun repeating back the magazine it
        was just given (`$ALCD,<mag>,<acc>,<slot>,<reserve>,<heat>,*`), and comparing it to the
        `$WEAP,0` frame in the bundle MC pushed is the cheapest proof that the write landed -- a gun
        still on last game's loadout echoes last game's magazine.

        Silent (None) whenever the echo is not a slot-0 `$ALCD`, or the head carries no readable
        `$WEAP,0`. `$START` answers the head with `$LCD,0,0,0,0,0,0,*`, which proves the gun answered
        and says nothing about ammo, and an older app reports exactly that -- so "no evidence" has to
        stay quiet. `test_mc_config_proof` pins both halves so this can never quietly become a check
        that only ever reads its own artefact.

        A37: gated on `_ack_is_current`, not on `ack.ok` alone. The echo is DERIVED FROM the ack, so
        an ack that answered a previous head carries a previous head's magazine: reading it as a
        weapon mismatch printed two reds for one cause, and only one of them named the cause.
        """
        if self._echo_state(pid) != "mismatch":
            return None
        ack = self.acks.get(pid) or {}
        got = _frames.alcd_ammo(ack.get("gun_echo"))
        want = _frames.head_spawn_ammo((self.bundles.get(pid) or {}).get("head"))
        assert got is not None and want is not None      # `_echo_state` only says "mismatch" for these
        return (f"{ECHO_FAULT} (WEAPON {got[0]}/{got[1]} ECHOED, {want[0]}/{want[1]} "
                f"EXPECTED, MAG/RESERVE): RE-PUSH")

    def _echo_state(self, pid: str) -> Literal["proven", "mismatch", "not_echoed"] | None:
        """A37: `"proven"` / `"mismatch"` / `"not_echoed"`, or None when there is no check to report.

        THREE states, because the field has three. `protocol/brx-protocol.md` records the `$WEAP`
        echo as "never seen from our v4.32 units" and `$ALCD` as streaming on AMMO EVENTS only, so
        the ordinary answer to a head write on a real gun is `$START`'s `$LCD,0,0,0,0,0,0,*` and
        nothing more. Under the two-state reading that is "no fault", which on a board full of green
        rows says the weapon check PASSED -- a check that cannot fail, dressed as a proof. It now
        says out loud that it did not run, and the console paints it neutral rather than green.

        None (no check at all) when nothing has been pushed, when no ack has come back, when the ack
        answered ANOTHER head (`ACKED AN OLDER CONFIG` owns that row, `_echo_fault`'s A37 note), or
        when the head carries no readable `$WEAP,0` -- a stub compiler leaves nothing to compare, and
        that is a fact about MC, not about the gun.
        """
        if not self.lobby_pushed or not self._ack_is_current(pid):
            return None
        want = _frames.head_spawn_ammo((self.bundles.get(pid) or {}).get("head"))
        if want is None:
            return None
        got = _frames.alcd_ammo((self.acks.get(pid) or {}).get("gun_echo"))
        if got is None:
            return "not_echoed"
        return "proven" if got == want else "mismatch"

    def _gun_config_fault(self, pid: str) -> str | None:
        """F271: compare `$QUERY` read-back with the actual effective `$PSET`/`$TID` push."""
        if not self._ack_is_current(pid):
            return None
        got = (self.acks.get(pid) or {}).get("gun_config")
        if not isinstance(got, dict):
            return None
        want = _frames.head_gun_config((self.bundles.get(pid) or {}).get("head"))
        if want is None:
            return None
        differences = [f"{key.upper()} {got.get(key)} READ BACK, {want[key]} PUSHED"
                       for key in ("player_id", "team", "hp", "armor", "shield")
                       if got.get(key) != want[key]]
        if not differences:
            return None
        return f"{GUN_CONFIG_FAULT} ({'; '.join(differences)}): RE-PUSH"

    def _refuse_gun_config_mismatch(self) -> None:
        bad = [(self.players[pid].get("display") or pid, fault)
               for pid in self.players if (fault := self._gun_config_fault(pid))]
        if bad:
            who = "; ".join(f"{display}: {fault}" for display, fault in bad)
            raise ValueError(f"Gun config read-back does not match the pushed head: {who}")

    def all_acked(self) -> bool:
        return bool(self.players) and all(
            self._ack_is_current(p["player_id"])
            for p in self.players.values() if p.get("node_id"))

    # ---------- start ----------
    def _start_body(self) -> dict:
        s = self._m().head
        if s is None:
            # Unreachable today: every caller checks the head, and `_schedule` writes it
            # one statement before broadcasting. Said out loud so it stays that way.
            raise ConflictError("no match is scheduled — there is no start to send")
        return {"match_id": s["match_id"], "go_live_t": s["go_live_t"], "config_id": self.config["config_id"],
                "seq": s["seq"], "countdown_s": s["countdown_s"]}

    def _refuse_incompatible_app(self) -> None:
        """F121 compat (polish review, added after the merge): never start a match with a bound node
        MC knows cannot run it.

        `push_config`'s readiness board already reds a node whose `app_ver` it has SEEN by push time --
        but a node with no hello yet reads as WAITING FOR THE PHONE, the readiness board's single
        commonest row, and `push_config` is routinely forced past that (it must be: the whole point of
        a first push is to reach a phone that has not arrived). A phone that then connects between the
        push and the whistle, on an app below the tier, was never version-checked at all. An app that
        old never sends F121's `$TMP` off frame (`spawn_protect_off`), so its player would take no
        damage for the rest of that life — invisibly, since nothing on the gun says so.

        An UNPARSABLE version is amber on the readiness board (A1: amber never blocks a push), but it
        is not a version `compatible()` can vouch for either, so a bound node that has said hello with
        one blocks the START GATE here even though it leaves the board amber (polish review #2,
        2026-09-18): the board's amber wording is for the operator weighing a push; the whistle needs a
        yes/no.

        Deliberately NOT bypassable by `force`, for `_refuse_stale_ack`'s reason: this is a fact the
        node's own hello carries, not a readiness judgement the operator can see and weigh."""
        bad = [(self.players[pid].get("display") or pid, nv.get("app_ver"))
               for pid, p in self.players.items()
               if (nid := p.get("node_id")) and (nv := self.nodes.get(nid))
               and compatible(nv.get("app_ver")) is not True]
        if bad:
            who = ", ".join(f"{d} (app {v})" if v else f"{d} (app version unknown)" for d, v in bad)
            raise ValueError(
                f"{len(bad)} gun(s) are running an app MC cannot start a match with: {who}. An app not "
                f"on {app_tier()} never ends spawn protection (F121) — its player would take no damage "
                f"all life. UPDATE THE APP before the whistle")
        feature_bad = [(self.players[pid].get("display") or pid, blockers)
                       for pid, p in self.players.items()
                       if (nid := p.get("node_id")) and (nv := self.nodes.get(nid))
                       and (blockers := self._weapon_app_blockers(nv))]
        if feature_bad:
            who = "; ".join(f"{display}: {', '.join(blockers)}" for display, blockers in feature_bad)
            raise ValueError(f"phone app update required before this weapon can play: {who}")

    def start(self, runway_s: int | None = None, force: bool = False) -> dict:
        if not self.lobby_pushed:
            raise ValueError("push config first")
        self._refuse_one_team()           # round-2 B: a team can empty out between the push and the whistle
        self._refuse_koth_hill()          # F402: the hill can be unassigned in LOBBY after a legit LOAD; force-proof
        self._refuse_stale_ack()          # A36: and a gun can answer for LAST game's head at any moment
        self._refuse_incompatible_app()   # F121: and a gun can arrive on an old app at any moment too
        self._refuse_gun_config_mismatch() # F271: direct gun read-back is force-proof like a stale ack
        self._refuse_echo_mismatch(force)  # R2-5: ...or answer THIS head carrying another weapon (F2: forceable)
        # ...or never have answered at all. `all_acked()` below skips a player with no node bound, so
        # ABSENCE was invisible to it; LOAD makes that reachable in a new way (a phone can hold the
        # game while its gun has no head), which is why this gate arrives with it.
        self._refuse_unconfigured_gun(force)
        if not self.all_acked() and not force:
            raise ValueError("not every node has acked the config with a gun echo")
        return self._schedule(runway_s or DEFAULT_RUNWAY_S)

    def _schedule(self, runway_s: int) -> dict:
        self.start_seq += 1
        self._game_no_started = True           # the next muster push is a NEW match to every station
        self.station_registry.begin_match()     # A67: the last match's range-edit lines clear at this START
        # F411 LAST MATCH (games-presets.md §2): captured at every START, not just the first — a mode/
        # preset change since the last game must not leave LAST MATCH offering stale values. From
        # `self.config` (H2, polish round 1), not `game_pick["match"]`: `set_config` keeps the two in
        # sync already, but the config is the ground truth a match actually ran on.
        self.last_match = {**_gamepick.match_from_config(self.config), "countdown_s": runway_s, "mode": self.config["mode"]}
        now = self.now_ms()
        # A42: whether the LAST match's end reached every HUD is not a fact about THIS one. The operator
        # has moved on, and a straggler line left standing over a live board would be read as this match's.
        self._end_delivery, self._end_delivery_told = {}, None
        head = {"match_id": uuid.uuid4().hex[:10], "go_live_t": now + runway_s * 1000,
                "seq": self.start_seq, "countdown_s": runway_s}
        self._scheduled_ids.add(head["match_id"])
        sc = self._scorer_from_config(head["match_id"], head["go_live_t"], self.node_player)
        self._wire_live(sc)
        # A24/M2: the roster AS IT GOES IN. `_replay` builds its Scorer from this, never from the live
        # dict, so a re-team made after the whistle cannot re-play the match on teams nobody wore.
        played = {pid: p.copy() for pid, p in self.players.items()}
        self.match = Match.begin(head, sc, played, dict(self.node_player))
        for nv in self.nodes.values():
            nv.pop("protect_owed", None)       # F289: a window owed in the last match is not this one's
        # A25: the ~1 MB pulled-log budget is PER MATCH, not per session. It was never reset, so after
        # three or four matches of logs every node was over it and the recap ask stopped going out --
        # silently, on the match most likely to be the one worth debugging.
        self._log_bytes = {}
        self._log_asked = set()
        self._log_inflight = set()
        self._pending_limit_t = None           # a new match owes nothing to the last one's cap
        self._result_pushed = {}               # A24: nor to the last one's result
        self.end_reason = None
        self.feed = []
        # The delivery loop below must restate any WITHHELD phone after this feed reset. Keeping the
        # old dedupe keys erased the only operator-visible explanation on a reschedule.
        self._app_blocked_alerted.clear()
        self._plan_blocked_alerted.clear()
        self.last_recap = None
        self._clear_claims()      # O10: a Stick's count is only valid for the arm since this start (the game byte wraps)
        if self.store:
            try:
                # The config AND the compiled head we actually pushed. Tony, 2026-09-01: "as we debug,
                # you should be able to see every single setting for a game on MC. i had to tell you i
                # ran it again on outdoor." That round cost us a whole theory: I built a case on
                # `$GSET` outdoorMode without being able to see which venue had been used, or the
                # frame that carried it. The head is the ground truth — it shows the token, not a
                # setting that maps to it.
                snap = dict(self.config)
                snap["_heads"] = {pid: (b or {}).get("head", []) for pid, b in self.bundles.items()}
                self._archive("match_started", head["match_id"], snap, head["go_live_t"])
            except Exception:
                pass
        # A40 (T2 review S2): ADDRESSED, not broadcast. `net.broadcast()` reaches every live socket, and
        # that included a BENCHED phone -- which still holds the frames it took before the bench, so its
        # `config_id` matched, `startAt` carried it armed -> live, and the gun SPAWNED at T-0 for a player
        # who is not in `match.played` and therefore not in the scorer at all. Utility nodes are skipped
        # for the reason `abort_start` already skips them: a station never held this start.
        start_body = self._start_body()
        parked_nodes = self._standby_node_ids()
        for nid, nv in list(self.nodes.items()):
            if nv.get("node_type") == "utility" or nid in parked_nodes:
                continue
            # F121: an incompatible app never took a `config` that can turn spawn protection off, so
            # a `start` here would arm it invulnerable. `_bind`'s hot join already said WITHHELD.
            pid = self.node_player.get(nid)
            player = self.players.get(pid or "")
            # Address only the phone currently bound to a roster slot. A hot-swap leaves the old
            # socket connected and it may still hold this config; starting that stale holder creates
            # an unscored duplicate player and can bypass a replacement phone's app-version gate.
            if player is None or self._hot_join_withheld(player, nid):
                continue
            self.net.push(nid, "start", start_body)
        self._set_phase("armed")
        self.station_registry.lock_for_start()
        self.station_registry.arm_stations(relock=True)                    # A58: the exact lock, to every station still connected (held)
        self._role_due = []                    # a reschedule re-queues from scratch
        self._queue_roles_for_live()
        self._changed()
        self.persist_now()                     # bench 2026-09-17: a crash one second in still resumes this match
        return dict(head)

    def reschedule(self, runway_s: int) -> dict:
        if self.phase not in ("armed",):
            raise ValueError("can only reschedule a pending start")
        head = self._m().head or {}
        if self.now_ms() >= head.get("go_live_t", 0):
            # The phones went LIVE at go_live_t; the tick has not promoted MC yet. Retiring it as an aborted start
            # would call a match that started one that never did, so refuse (F531 review).
            raise ValueError("the start has already gone live: END or RECALL it")
        # F531: the new start supersedes this one, which never went live. A phone that misses the new `start` still
        # holds the old schedule, so retire it as an aborted start: its heartbeat then gets `abort_start` for the old
        # seq (F529) and the E5 hot join of the new match.
        self._record_ended(head.get("match_id"), None, self._m().played, aborted_seq=head.get("seq"))
        return self._schedule(runway_s)

    def abort_start(self) -> dict:
        if self.phase != "armed":
            raise ValueError("no pending start")
        head = self._m().head
        if not head:
            raise ValueError("no pending start")
        now = self.now_ms()
        reached = [pid for nid, pid in self.node_player.items() if now - self.nodes.get(nid, {}).get("last_seen_ms", 0) <= STALE_AFTER_MS]
        unreachable = [p["player_id"] for p in self.players.values() if p["player_id"] not in reached]
        # A utility station takes no player start. The same-game station_config clears a Stick hill clock.
        for nid, nv in list(self.nodes.items()):
            if nv.get("node_type") != "utility":
                self.net.push(nid, "control", {"cmd": "abort_start", "seq": head["seq"]})
        # A34 + F529: a node that missed the abort is told the abort again, never an end
        self._record_ended(head.get("match_id"), None, self._m().played, aborted_seq=head.get("seq"))
        if self.match is not None:
            self.match.clear_active()
        # F106(a): no match ran on this game number, so the NEXT muster push must not treat it as a new
        # match (`_next_game_no` bumps only when `_game_no_started` is True -- an abort must not leave it
        # set, or the following push silently skips a game number and re-arms every station for nothing).
        self._game_no_started = False
        self._set_phase("lobby")
        self.station_registry.unlock_after_abort()  # A58: the whistle never blew; the next START locks them again
        self.station_registry.arm_stations(relock=True)
        self._changed()
        self.persist_now()
        return {"ok": True, "reached": reached, "unreachable": unreachable}

    def mc_confidence(self) -> McConfidence:
        """A11.5: is MC's picture of the match complete RIGHT NOW? True only when every rostered player's
        HUD has a live socket, was heard from in the last few seconds, and reports nothing left to flush.
        MC-driven global-state events (lead, next-kill-wins, last survivor) are sent only then -- with a
        HUD offline, MC's alive/score picture is exactly what is most likely stale (Tony, 2026-09-04)."""
        now = self.now_ms()
        missing, stale, unflushed = [], [], []
        for p in self.players.values():
            nid = p.get("node_id")
            nv = self.nodes.get(nid or "", {})
            # liveness: the net keeps a record per node, with `ws` set while its socket is live
            rec = self.net.nodes.get(nid) if nid else None
            live = rec is not None and rec.ws is not None
            if not nid or not live:
                missing.append(p["player_id"])
            elif now - nv.get("last_seen_ms", 0) > 6_000:
                stale.append(p["player_id"])
            elif nv.get("pending") not in (0, None):
                unflushed.append(p["player_id"])
        ok = not (missing or stale or unflushed) and bool(self.players)
        return {"confident": ok, "missing": missing, "stale": stale, "unflushed": unflushed}

    def _display_for(self, ident: str | None) -> str | None:
        """An alert's subject id → what the OPERATOR reads: a player's display name, a team's name.

        F118, field 2026-09-11: the console printed `Your Team Takes The Lead (002803e7)`. The KILL
        rows in the same feed resolve their ids (`Scorer._name`) and the alert path simply did not —
        so the one line that names a winner named a hex string instead. Returns None for an id on
        neither the roster nor the team list; the caller decides what to say about that.
        """
        if not ident or ident == "all":
            return None
        p = self.players.get(ident)
        if p:
            return str(p.get("display") or ident)
        t = self.team(ident)
        if t:
            return str(t.get("name") or ident).replace(" TEAM", "")   # "RED TEAM" is the roster label, not a sentence
        return None

    def _alert_feed_text(self, kind: str, scope: str, extra: dict | None = None) -> str:
        """The MC console's line for an alert: third person, mode-aware, ids resolved (F118).

        The SUBJECT is whatever the event is about — `extra.player_id` when it carries one (who turned,
        who is the last standing), otherwise the `scope` itself, which for a lead change IS the new
        leader: a team_id in a team mode, a PLAYER id in FFA. `presentation.feed_text` supplies the
        operator's wording, so "YOUR TEAM TAKES THE LEAD" (right on the player's own phone, wrong on a
        host console, and meaningless in an FFA with no teams) becomes "QUILL takes the lead".
        """
        who = self._display_for((extra or {}).get("player_id")) or self._display_for(scope)
        tmpl = _pres.MC_TEXT.get(kind) or ""
        if who is None and "{who}" in tmpl:
            # F118 again (polish 2026-09-12): `feed_text` degrades a subject-less `{who}` template to the
            # HUD's own copy, and the HUD's copy is SECOND PERSON — so an id MC could not resolve put
            # "YOUR TEAM TAKES THE LEAD" back on the host console, which is the exact line F118 fixed.
            # The subject is unknown, not the sentence: say it in the third person and let the caller
            # append the raw id below.
            text = _MC_TEXT_NO_SUBJECT.get(kind, kind.replace("_", " ").upper())
        else:
            text = _pres.feed_text(kind, who)
        if who is None and scope != "all":
            text += f" ({scope})"        # an id on neither list: say so plainly rather than drop it
        return text

    def _alert(self, kind: str, scope: str, extra: dict | None = None) -> int:
        """A11.4: push a named game event to every node it concerns. `scope` = "all" | team_id | player_id.
        The node plays `cues[kind]` + `leds[kind]` from its OWN bundle (its presentation profile) and shows
        the text as a HUD alert; MC sends only the name. Returns how many nodes were reached.

        A11.5 gates: the profile's `mc_events` switch, and for GLOBAL-STATE kinds the confidence check --
        a "takes the lead" said on a stale picture is worse than silence."""
        prof = _pres.resolve(self.config)
        if not prof.get("mc_events", True):
            return 0
        if kind in _pres.GLOBAL_STATE_EVENTS and prof.get("mc_confidence", True):
            conf = self.mc_confidence()
            if not conf["confident"]:
                sc = self._m().scorer
                self._on_feed(self._feed_alert("WITHHELD", f"{self._alert_feed_text(kind, scope, extra)}: withheld, MC is not confident "
                                               f"(offline {len(conf['missing'])}, stale {len(conf['stale'])}, unflushed {len(conf['unflushed'])})",
                                               t_match_s=max(0, (self.now_ms() - (sc.go_live_t if sc else self.now_ms())) // 1000)))
                return 0
        team_sc = self._m().scorer
        if scope == "all":
            targets = list(self.players.values())
        elif scope in ({p.get("team_id") for p in self.players.values()}
                       | ({st.team_id for st in team_sc.stats.values()} if team_sc else set())):
            def current_team(p: Player) -> str | None:
                stat = team_sc.stats.get(p["player_id"]) if team_sc else None
                return stat.team_id if stat else p.get("team_id")
            targets = [p for p in self.players.values() if current_team(p) == scope]
        else:
            targets = [p for p in self.players.values() if p["player_id"] == scope]
        n = 0
        base = _pres.alert_body(kind, extra)
        for p in targets:
            if not p.get("node_id"):
                continue
            body = {**base, "player_id": p["player_id"], "t": self.now_ms()}
            if self.net.push(p["node_id"], "alert", body) is not False:   # False = no live socket
                n += 1
        sc = self._m().scorer
        self._on_feed(self._feed_alert("ALERT", self._alert_feed_text(kind, scope, extra),
                                        t_match_s=max(0, (self.now_ms() - (sc.go_live_t if sc else self.now_ms())) // 1000)))
        return n

    # ---------- held headset roles (A19 / S10, led-language.md §3.3) ----------
    # The node's own start flash (+1.0 s after $SPAWN, ~1 s long) and respawn flash paint the headset AFTER any
    # frame written just before them, so a role pushed at the whistle would be wiped a second later while the
    # node still believes it holds it (it re-asserts only on the next hit). MC therefore waits ROLE_SETTLE_MS
    # past go-live / past a respawn fact before pushing. ➡ A node that re-asserted its held role after its own
    # flashes would make this delay unnecessary; until then it is the honest timing.
    ROLE_SETTLE_MS = 3000

    def _queue_roles_for_live(self) -> None:
        vip = self.config.get("vip_player_id")
        head = self._m().head
        if vip in self.players and head:
            self._role_due.append((head["go_live_t"] + self.ROLE_SETTLE_MS, vip, "vip", True, None))

    def _queue_role(self, pid: str, name: str, on: bool, tid: int | None = None) -> None:
        self._role_due.append((self.now_ms() + self.ROLE_SETTLE_MS, pid, name, on, tid))

    def _push_due_roles(self, now: int) -> None:
        due = [r for r in self._role_due if r[0] <= now]
        if not due:
            return
        self._role_due = [r for r in self._role_due if r[0] > now]
        for _, pid, name, on, tid in due:
            self._push_role(pid, name, on, tid)

    def _push_role(self, pid: str, name: str, on: bool, tid: int | None = None) -> int:
        """Hand `pid`'s node a held headset role NOW (`alert.role`, contracts A19). Deliberately NOT gated by the
        profile's `mc_events` switch: a role is a rule of the match, not a flourish, and a silenced game must
        still tell its VIP who they are. Returns 1 if a socket took it, else 0."""
        p = self.players.get(pid)
        if not p or not p.get("node_id") or not self.in_play():
            return 0
        body = {**_pres.role_alert_body(name, on, tid), "player_id": pid, "t": self.now_ms()}
        ok = self.net.push(p["node_id"], "alert", body) is not False
        # The feed line is what the operator reads; a VIP whose phone is out of Wi-Fi at go-live is never
        # retried (MC is not live mid-match), so the line must say the role did NOT land rather than claim it.
        sc = self._m().scorer
        self._on_feed(self._feed_alert("ROLE" if ok else "WITHHELD",
                                       f"{name.upper()}: {p.get('display') or pid}" + ("" if on else " (ended)")
                                       + ("" if ok else " (NOT REACHED: phone offline)"),
                                        t_match_s=max(0, (self.now_ms() - (sc.go_live_t if sc else self.now_ms())) // 1000)))
        return 1 if ok else 0

    def _feedback(self, pid: str, body: dict):
        if body.get("kind") == "kill" and self.phase == "recap":
            return      # F357: no kill confirm after the whistle, any end (the Scorer gates it too: `_before_whistle`)
        p = self.players.get(pid)
        if p and p.get("node_id"):
            cues = (self.bundles.get(pid) or {}).get("cues") or {}
            kind = body.get("kind")
            if isinstance(kind, str) and (cue := cues.get(kind)):
                body = {**body, "cue": cue}   # A6.3: a full $PLAY frame
            body.setdefault("player_id", pid)                # envelope requires it; a node silently DROPS a feedback without it
            self.net.push(p["node_id"], "feedback", body)

    def _relay_hit_feedback(self, shooter_pid: str | None, victim_pid: str, dmg: int, t: int,
                             weapon_id: str | None = None, shot_group: int | str | None = None) -> None:
        """S56 ("what hit me"): tell the SHOOTER's own node the damage it just dealt, relaying the
        VICTIM's own `hit_taken` fact, so the shooter can book it as damage dealt. The shooter's own gun
        hears nothing of a hit it lands, so this relay is its only source; it may be late, or never come. The
        same best-effort contract as the existing "kill" feedback (`scoring.Scorer._death`, also
        relayed through `_feedback`): no queue, no retry -- a shooter with no socket simply misses it.

        LIVE only. Callers pass a hit ONLY from `Scorer.hits_log`'s own growth (`_on_event`,
        `ingest_batch`), which is already exactly "a genuinely new fact": never a duplicate seq,
        never parked onto another match, never past the A6.1 end freeze, and never a fact replayed
        while reconstructing a scorer (a replay's callbacks are wired up only AFTER the replay loop,
        so nothing here runs during one). `victim_pid == shooter_pid` (a self-inflicted `$HIR`, e.g.
        a grenade) never relays -- there is no THIRD party to tell."""
        if self.phase != "live" or not shooter_pid or shooter_pid == victim_pid:
            return
        vp = self.players.get(victim_pid) or {}
        body: dict = {"kind": "hit", "t": t, "victim": victim_pid, "victim_num": vp.get("player_num"),
                      "victim_display": vp.get("display"), "dmg": dmg}
        if weapon_id:
            body["weapon_id"] = weapon_id
        if shot_group is not None:
            body["shot_group"] = shot_group   # a two-word shot is two facts; the shooter counts it once by this
        self._feedback(shooter_pid, body)

    def _relay_batch_hits(self, new_hits: list[tuple[int, str, str, int]]) -> None:
        """S56: relay every hit `Scorer.ingest_batch` just newly scored (`new_hits`, a slice of
        `hits_log` -- see `_relay_hit_feedback`). No `weapon_id` here: `ingest_batch` sorts events by
        `t` before scoring them, so pairing one `hits_log` entry back to the wire event that produced
        it is not reliable across a whole batch. The single-fact path (`_on_event`) is where a
        `weapon_id` actually gets attached; a batched hit still relays, just without naming the gun.
        `shot_group` is also dropped here for the same reason, so the phone falls back to its own
        `DUAL_RELAY_MS` heuristic to tell a two-word shot from two separate hits."""
        for t, shooter, victim, dmg in new_hits:
            self._relay_hit_feedback(shooter, victim, dmg, t)

    NEW_IDENTITY_LINE = "NEW MC IDENTITY: EVERY PHONE WILL NEED ONE TAP OR THE QR"
    NEW_IDENTITY_NOTICE = ("NEW MC IDENTITY: EVERY PHONE NEEDS ONE TAP OR THE QR. ON A MATCH LAPTOP, COPY "
                           "~/.brx-mcp/mc-install-secret FROM THE LAPTOP YOU USED BEFORE, THEN RESTART MC")

    def note_new_identity(self) -> None:
        """F552 (field 2026-10-17): MC made a new install identity at launch, so no phone's stored trust key matches
        and each one asks for a tap (or the QR). The proof stays strict; the operator is told once, up front."""
        # Once per process (Codex and Opus review): matching the saved feed's text would skip a second rotation in a
        # later run and would read an old run's line as news
        if self._identity_told:
            return
        self._identity_told = True
        self._identity_notice = True
        self._on_feed(self._feed_alert("ALERT", self.NEW_IDENTITY_LINE))
        self._changed()

    def _feed_alert(self, tag: str, text: str, *, at_ms: int | None = None,
                    t_match_s: int | None = None) -> FeedEntry:
        """Build an alert with the phase-gated operator clock or a caller's existing clock."""
        return {"t_match_s": self._operator_t_match(self.now_ms() if at_ms is None else at_ms)
                if t_match_s is None else t_match_s, "tag": tag, "kind": "alert", "text": text}

    def _on_feed(self, entry: FeedEntry | dict[str, Any]):   # a FeedEntry from _feed_alert, a plain row from the scorer and stations
        self._feed_seq += 1
        entry["id"] = self._feed_seq       # F454: lets a later `feed_edit` name this row
        self.feed.insert(0, cast(dict, entry))
        del self.feed[200:]
        self._persist_dirty = True      # F319 (d): the feed is in the snapshot, so a feed-only change must flush too
        for cb in self._feed_listeners:
            cb(cast(dict, entry))

    def _broadcast_control(self, cmd: str) -> int:
        """Push `control{cmd}` to every non-utility node; return how many BOUND PLAYER nodes took it.

        broadcast() returns how many nodes it actually reached and `control` used to discard it, so END
        MATCH EARLY reported success even when it landed on nobody (field 2026-09-01: "end game early on
        MC did not go to each hud"). F31 residual (2026-09-11): `broadcast` counted every live SOCKET (a
        utility phone, a phone with no player) while `nodes` counts PLAYERS with a bound node, so
        "END REACHED 3 OF 2" was possible and "2 of 2" did not mean both HUDs.

        Delivery goes to EVERY non-utility node MC knows — a HUD whose binding was lost mid-match still
        runs the match on its gun and must still get END/PANIC (review 2026-09-11) — while the COUNT is
        over the bound player nodes, so it is the same population the operator sees as `nodes`.
        """
        # The match this `end` is about. The head is cleared by `_finish()`, so in RECAP -- where the
        # operator's SECOND end lands, the manual retry for a phone they can see did not stop -- it is
        # `_log_match` that names the match that just ended. Without this fallback that press carried no
        # `match_id` at all: nothing armed, nothing counted, and the try counter the operator is reading
        # never moved for the one delivery they made by hand. (A34's node rule makes the name safe: a phone
        # holding a different match ignores it, and A42's whole point is that an end may only ever stop the
        # match it names.)
        mid = (self._m().head or {}).get("match_id") or (self._log_match if self.phase == "recap" else None)
        # A42: the operator's END now NAMES its match. A34 gave `control{end}` an optional `match_id` and
        # taught the node to ignore an end naming a match it is not playing; the operator's end never
        # carried one, so re-delivering it would have been a blunt instrument able to stop a LATER match.
        # RECALL and PANIC stay deliberately unnamed: they are the stop-everything hammer, and a phone
        # running a match MC has lost track of is exactly what the operator reaches for them for.
        body = {"cmd": cmd, **({"match_id": mid} if cmd == "end" and mid else {})}
        bound_nodes = {p["node_id"] for p in self.players.values() if p.get("node_id")}
        if cmd == "end" and mid:
            self._arm_end_delivery(mid)
        reached = 0
        for nid, nv in list(self.nodes.items()):
            if nv.get("node_type") == "utility":
                continue
            ok = self.net.push(nid, "control", body)
            if nid in bound_nodes and ok is not False:
                reached += 1
            if cmd == "end" and mid and nid in bound_nodes:
                self._end_delivery_tried(nid, mid, ok is not False)
        return reached

    def control(self, cmd: str, confirm: bool = False) -> dict:
        """`reached` counts nodes an END/RECALL/PANIC that ACTUALLY HAPPENED got to — never a push alone.

        F125, field 2026-09-11: *"MC says end reached 2 of 2 nodes but game is still going."* `reached`
        was counted BEFORE the branch that ends anything, so an `end` that ended nothing still returned
        `{ok: True, reached: 2, nodes: 2}` (measured against the pre-fix build). The node ran on ~18 s
        and ended on its OWN time limit — `write end (time-expiry)` in the Android's log. That count has
        now been wrong three times; it is reported after the fact from here on.

        ⚠ The sheet's note on the old `:2018` branch ("NEVER sets phase") is not what the code did: the
        recall/panic branch DOES set `phase = "kit"`, so an END with no scorer used to perform a
        recall-shaped transition — silently, on a press that wrote no recap. That is the second half of
        the defect, and it is why the no-scorer case now changes no phase at all and names RECALL
        instead: an END press must never quietly do something else.
        """
        if cmd not in ("end", "recall", "panic"):
            raise ValueError("unknown control")
        if cmd == "panic" and not confirm:
            raise ValueError("panic requires confirm")
        bound = sum(1 for p in self.players.values() if p.get("node_id"))
        if cmd == "end" and self.phase == "recap":
            # The match is already over and its recap is written. A second END used to run `set_end` +
            # `_finish` again on the frozen scorer — re-writing the recap and re-pushing the victory cue to
            # the winners, who are standing in a debrief (polish review 2026-09-12). The press is still
            # FORWARDED (a node that missed the first END is exactly why an operator presses it twice), but
            # it ends nothing, so it must not claim to. PANIC and RECALL are untouched.
            pushed = self._broadcast_control("end")
            self._on_feed(self._feed_alert("WITHHELD", f"END AGAIN: the match already ended and the recap stands. "
                                           f"{pushed} node(s) were told to stop again", t_match_s=0))
            self._changed()
            return {"ok": False, "ended": False, "reached": 0, "pushed": pushed, "nodes": bound,
                    "phase": self.phase,
                    "error": "this match has already ended — the recap stands (RECALL returns the field to KIT)"}
        if cmd == "end" and self._m().scorer is None:
            # Nothing is being scored: there is no match to freeze and no recap to write, so this END
            # ends NOTHING and must not claim otherwise. The nodes are still told to stop — one of them
            # may well be running a match MC lost track of, which is exactly how this is reached.
            pushed = self._broadcast_control("end")
            self._on_feed(self._feed_alert("WITHHELD", f"END DID NOTHING: no match is being scored (phase {self.phase.upper()}). "
                                           f"{pushed} node(s) were told to stop; RECALL returns the field to KIT",
                                           t_match_s=0))
            self._changed()
            return {"ok": False, "ended": False, "reached": 0, "pushed": pushed, "nodes": bound,
                    "phase": self.phase,
                    "error": "no match is being scored — nothing to end (RECALL returns the field to KIT)"}
        reached = self._broadcast_control(cmd)
        if cmd == "end":
            sc = self._m().scorer
            if sc is not None:                  # an END with no scorer already returned above
                sc.set_end(self.now_ms(), rebound=False)   # A6.1 end freeze; MC's now, so no station re-bound
            self.end_reason = "host"                     # A24/M2: a whistle is a moment; it never moves
            self._finish()
        else:                                            # recall/panic stop a live game → KITTED (A5.9)
            self._record_ended((self._m().head or {}).get("match_id"), None, self._m().played)   # A34
            if self.match is not None:
                self.match.clear_active()
            self.lobby_pushed = False
            self.acks = {}
            self._set_phase("kit")
            self.station_registry.arm_stations(relock=True)                          # A58: lock_s 0 (END's is in `_finish`)
        self._changed()
        self.persist_now()                               # the snapshot must stop naming a match that ended
        return {"ok": True, "ended": True, "reached": reached, "pushed": reached, "nodes": bound,
                "phase": self.phase}

    def _on_frag_limit(self, t: int, scorer=None) -> None:
        """F124: the cap is reached — end the match, down the same path `control('end')` takes.

        `compile.py` already documents the intent ("frag_limit on a non-full-coverage venue is an
        in-coverage EARLY END only"): MC ends on the kills it can see. That is precisely why every node
        is pushed `control{end}` and not just the ones that scored — the cap is display-only on the HUD
        and the gun never reads `frag_limit` at all, so this push IS the thing that stops the field.

        `scorer` is the Scorer that fired, and it must be the one being played: a frozen recap scorer or
        one replaced by a re-start can still be handed a late fact, and it must not end the CURRENT match.

        The freeze is taken here, at the winning kill. The finish is not, when this arrives mid-batch:
        see `ingest_batch`.
        """
        if scorer is not None and scorer is not self._m().scorer:
            return
        sc = self._m().scorer
        if not sc or not self.in_play():
            return
        if self.is_adopted():
            # F-2026-09-17c: MC holds no config for an adopted match, so `frag_limit` here is the
            # operator's CURRENT DRAFT, not the number the phones are actually playing to. Never end
            # the phones' match on a cap MC cannot confirm is theirs.
            return
        sc.set_end(t)                           # A6.1 end freeze, at the kill that won it
        if self._batch_depth:
            self._pending_limit_t = t if self._pending_limit_t is None else min(self._pending_limit_t, t)
            return
        self._end_on_frag_limit(t)

    def _on_scorer_limit(self, t: int, scorer=None) -> None:
        """F415: `Scorer.on_limit` is wired to this, not `_on_frag_limit` directly -- dispatches to
        whichever ending actually applies, the frag cap (`win_by == "kills"`) or the KOTH hold target
        (`win_by == "objective"`). Exactly one of `Scorer._check_frag_limit`/`_check_hold_target` can
        ever fire `on_limit` for a given match, since a mode's `win_by` never changes mid-match, but the
        dispatch reads the SCORER THAT FIRED (not the current match's scorer), for the same late-fact-on-a-retired-
        scorer reason `_on_frag_limit`'s own docstring gives."""
        sc = scorer if scorer is not None else self._m().scorer
        if sc is not None and sc.win_by == "objective":
            self._on_hold_target(t, scorer)
        else:
            self._on_frag_limit(t, scorer)

    def _on_hold_target(self, t: int, scorer=None) -> None:
        """F415: KOTH's hold target reached — end the match, mirroring `_on_frag_limit`'s own path
        exactly (the A6.1-style freeze, the batch deferral, `is_adopted()`'s guard, `_finish()`)."""
        if scorer is not None and scorer is not self._m().scorer:
            return
        sc = self._m().scorer
        if not sc or not self.in_play():
            return
        if self.is_adopted():
            return
        sc.set_end(t)
        if self._batch_depth:
            self._pending_limit_t = t if self._pending_limit_t is None else min(self._pending_limit_t, t)
            return
        self._end_on_hold_target(t)

    def _flush_pending_limit(self) -> None:
        """Finish a cap/hold-target that was reached mid-batch, now that the whole batch is scored.
        One shared `_pending_limit_t`, dispatched by `win_by` (F415) -- the two endings never compete
        for it within one match, since `win_by` is fixed for the match's whole life."""
        t, self._pending_limit_t = self._pending_limit_t, None
        if t is None:
            return
        sc = self._m().scorer
        if sc is not None and sc.win_by == "objective":
            self._end_on_hold_target(t)
        else:
            self._end_on_frag_limit(t)

    def _end_on_frag_limit(self, t: int) -> None:
        sc = self._m().scorer
        if not sc or not self.in_play():
            return
        cap, t_match_s = sc.frag_limit, max(0, (t - sc.go_live_t) // 1000)
        reached = self._broadcast_control("end")
        bound = sum(1 for p in self.players.values() if p.get("node_id"))
        sc.set_end(t)
        if sc.cap_recv is None:     # F356: the whistle's arrival moment; keep the first
            sc.cap_recv = self.now_ms()
        self.end_reason = "frag_limit"       # A24/M2: THE one end a later fact can move (an earlier cap kill)
        self._finish()
        # One line, after the fact, saying what actually happened — the same honesty rule `control`
        # now follows. A node MC could not reach ends on its own time limit, so the operator needs
        # to see that this END was partial while they are still standing on the field.
        self._on_feed(self._feed_alert("ALERT" if reached >= bound else "WITHHELD",
                                       f"FRAG LIMIT {cap} REACHED · MATCH OVER · END REACHED {reached} OF {bound} NODE(S)",
                                       t_match_s=t_match_s))
        self._changed()

    def _end_on_hold_target(self, t: int) -> None:
        """F415: the KOTH mirror of `_end_on_frag_limit` -- same shape, `hold_target_s` in place of
        `frag_limit`, `end_reason` distinct so a debrief/CSV can tell the two endings apart."""
        sc = self._m().scorer
        if not sc or not self.in_play():
            return
        target, t_match_s = sc.hold_target_s, max(0, (t - sc.go_live_t) // 1000)
        reached = self._broadcast_control("end")
        bound = sum(1 for p in self.players.values() if p.get("node_id"))
        sc.set_end(t)
        if sc.cap_recv is None:
            sc.cap_recv = self.now_ms()
        self.end_reason = "hold_target"
        self._finish()
        mins = f"{target // 60}:{target % 60:02d}" if target else "?"
        # Review 2026-11-06: Domination's target is points (1000), not a time (16:40)
        what = (f"SCORE TARGET {target} POINTS" if self.config.get("mode") in OWNERSHIP_SCORED_MODES and target
                else f"HOLD TARGET {mins}")
        self._on_feed(self._feed_alert("ALERT" if reached >= bound else "WITHHELD",
                                       f"{what} REACHED · MATCH OVER · END REACHED {reached} OF {bound} NODE(S)",
                                       t_match_s=t_match_s))
        self._changed()

    def _push_victory(self, recap: RecapView | None) -> None:
        """At recap, the WINNING team's (or FFA winner's) connected nodes get the `victory` cue; losers
        get nothing extra. In-coverage only — a dispersed node just played its neutral `game_over` on its
        own timer. A6-shaped: `_feedback` attaches the pre-composed `$PLAY,VSF,4,6,JAY` frame from the bundle."""
        w = (recap or {}).get("winner") or {}
        wt, wp = w.get("team_id"), w.get("player_id")
        if wt is None and wp is None:
            return
        played_roster = self._m().played
        for pid, played in (played_roster if played_roster is not None else self.players).items():
            p = self.players.get(pid)
            node_id = p.get("node_id") if p else None
            if not p or not node_id or self._sync_owes(node_id):
                continue   # A83: a phone still sending gets no cue its own facts could contradict
            won = (wt is not None and played.get("team_id") == wt) or (wp is not None and pid == wp)
            if won:
                # feedback.player_id is required by the envelope contract (contracts §5)
                self._feedback(p["player_id"], {"kind": "victory", "player_id": p["player_id"], "t": self.now_ms()})

    def _score_silent_at_whistle(self) -> bool:
        """Tony 2026-11-07: Domination is scored from the phones' reports, so a phone out of Wi-Fi may hold a capture MC
        has not heard. When the match ends on its target or its clock with a bound phone silent for SCORE_SILENT_MS, the
        result is held: MC shows FINAL SCORE PENDING until every phone is in, or the operator presses END NOW. KOTH and an
        operator's END are unchanged."""
        if self.config.get("mode") not in OWNERSHIP_SCORED_MODES or self.end_reason not in ("hold_target", "time"):
            return False
        now = self.now_ms()
        # The match's own bindings, not the roster's node ids: a restart clears those, and a resumed end saw no phone at all
        # (Codex review). A phone that has not spoken to this MC since has no `last_seen_ms`, so it counts as silent.
        return any(now - self.nodes.get(nid, {}).get("last_seen_ms", 0) > SCORE_SILENT_MS for nid in self._whistle_map())

    def _finish(self, *, resuming: bool = False):
        self._resuming_recap = resuming
        try:
            self._finish_recap(resuming=resuming)
        finally:
            self._resuming_recap = False

    def _finish_recap(self, *, resuming: bool = False):
        # A24/M2: before the recap is taken, ask whether the cap was a DEAD HEAT — a second cap kill
        # inside the clock-sync band parks as post_end (A6.1) and would otherwise hand the match to
        # whichever of two indistinguishable kills MC happened to order first.
        sc = self._m().scorer
        if sc and self.end_reason == "frag_limit":
            sc.cap_tie = sc.check_cap_tie(CLOCK_TIE_MS)
        # A6: the stations row rides IN the recap dict from the moment it exists, same as `possession` --
        # a station is self-authoritative and reports at recap (§5c), so its own last heartbeat is all
        # there ever is to show, and it must be here even after the live scorer object is gone.
        # A25: which match the logs we are about to ask for belong to. Captured HERE because
        # The head is cleared a few lines down and the scorer object goes with the recap.
        sc = self._m().scorer
        self._log_match = (self._m().head or {}).get("match_id") or (sc.match_id if sc else None)
        # A24/M2: the roster as the field WORE it at the whistle -- mid-match re-teams included, recap
        # edits excluded. Everything `_replay` re-derives is measured against this copy.
        match = self.match
        if match is None:
            raise RuntimeError("_finish needs the match it ends")   # every caller runs with a Match (slice 4a review)
        if not resuming:
            match.end_reason = self.end_reason
            match.whistle_mono_ms = self.mono_ms()
            match.whistle_wall_ms = self.now_ms()
            match.score_pending = self._score_silent_at_whistle()
            # Tony 2026-11-07: a held Domination result has no bound; the phones or END NOW release it
            match.release_due_mono = None if match.score_pending else match.whistle_mono_ms + SYNC_STUCK_S * 1000
        if not resuming:
            match.sync_nodes = {}  # F596: a new whistle starts a new receive ledger
            match.played = {pid: p.copy() for pid, p in self.players.items()}
        # F206: freeze the station rows HERE, at the whistle -- a late fact for THIS match must recap
        # against what the stations reported at end of match, not whatever the NEXT match's stations
        # say by the time that late fact lands (`_ingest_retired`).
        if not resuming:
            for nid in list(self.station_registry.stations):   # F555: each hill's final word, before the rows freeze
                self._station_possession(nid, None)
        if match.frozen_stations is None:
            match.frozen_stations = self._recap_stations() if match.scorer else None
        self._match_end_t = match.scorer.end_t if match.scorer else None   # F401
        self._sync_pending = {r["node_id"]: f"{_STATION_KIND_LABEL.get(r['kind'], r['kind'].upper())} {r['id']}"
                              for r in match.frozen_stations or [] if r.get("node_id")}
        self.last_recap = self._scorer_recap(match.scorer, match.frozen_stations) if match.scorer else None
        if not resuming:
            self._record_ended(self._log_match, self.last_recap, match.played)   # A34: what a late phone is told
        # A42: watch for every bound HUD to confirm this end. Here rather than only in `_broadcast_control`
        # because the TIMED end pushes no `control` at all — every phone ends on its own clock — and that
        # is precisely the end where the operator has least to go on about the one phone that did not.
        if not resuming:
            self._arm_end_delivery(self._log_match)
        if not resuming and self.store and match.head and self.last_recap:
            # F560: the scorer's own end (a timed scorer is built with it); MC's clock, never the wall clock, if it has none
            end_t = match.scorer.end_t if match.scorer and match.scorer.end_t is not None else self.now_ms()
            self._archive("match_ended", match.head["match_id"], self.last_recap, end_t)
        match.ended_head = dict(match.head) if match.head else None
        match.head = None            # no re-hydrating a finished match's `start`
        if match.scorer and not resuming:
            match.scorer.node_player = self._whistle_map()   # 0.4.19 review: late facts are judged by the whistle's bindings
            match.whistle(match.scorer.node_player)
        self._set_phase("recap")
        # F106(d): a utility phone's log holds nothing about a MATCH (it never binds one, §5c) -- only
        # a player node's log is match debug gold.
        if not resuming:
            for _nid in list(self.nodes):
                self.pull_log(_nid, "recap")        # A25: gated by `log_sync`; utility nodes refused inside
        self.lobby_pushed = False
        # ...and the ANNOUNCED game goes with the pushed one. A finished match is not a loaded game:
        # the GAMES tab keys its ACTIVE GAME CONFIG state on `game_loaded`, so leaving it true would
        # strand the operator on the last match's settings instead of the card picker. The next match
        # starts from RECAP's NEXT MATCH, or from any GAMES action (`_roll_forward_from_recap`). RECALL is
        # deliberately NOT this: it returns the field to KIT with the same game still loaded.
        self.game_loaded = False
        self.game_cfg = None
        self.game_sent = {}
        self._game_retry_t = {}
        self.acks = {}
        # A32: `acks` is what turns the echo into a red "GUN DID NOT ANSWER CONFIG" for the NEXT lobby,
        # so the proof it set resets with it -- otherwise a gun whose headset died in the debrief reads
        # PROVEN through the whole next muster on an echo from the match before.
        for _nv in self.nodes.values():
            _nv.pop("headset", None)
        for p in self.players.values():
            p["ready"] = False
        if not resuming:
            self.station_registry.arm_stations(relock=True)               # A58: lock_s 0 to every station still connected
        self._validate()                  # F401: config_warnings must carry the fresh sync warning at once
        self._changed()
        self.persist_now()                # the snapshot must stop naming a match that ended

    def tick(self) -> None:
        """Call periodically (≥1 Hz): armed→live at go_live_t; live→recap at the timed end (+5 s grace)."""
        if self._resume_pending is not None:
            self.resume_match()       # `__main__` resumes once the store attaches; this is the fallback
        self._flush_pending_limit()   # last resort: a cap deferred mid-batch ends even if no fact follows
        # A42: ABOVE the head gate on purpose. `_finish()` clears the head, and RECAP is the
        # only phase an end re-delivery ever runs in. Below the gate it would be dead code.
        self._retry_end_delivery(self.now_ms())
        self._release_on_timeout()
        self._flush_result_release()
        self.station_registry.send_held_clears()   # F677: a station cleared or kicked in play gets its clear once play ends
        head = self._m().head
        if not head:
            return
        now = self.now_ms()
        if self.phase == "armed" and self._promote_phase(head["go_live_t"], now) == "live":
            self._changed()
            self.persist_now()   # F451: the LIVE flip is not left to the 2 s debounce; a crash just after it resumes LIVE
        self._push_due_roles(now)
        self.powerup_ledger.tick(now)                     # A56: the item spawn schedule (a no-op with the flag off)
        self._operator_no_answer(now)
        if self.phase == "live" and (sc := self._m().scorer) is not None:
            sc.tick_hold_target(now)   # Tony 2026-11-07: a Domination hill scores with no new report
        tl = self.config.get("time_limit_s")
        # F-2026-09-17c: an ADOPTED match has no config of its own at MC — `tl` is the operator's CURRENT
        # DRAFT, which need not match what the phones are actually running. Arming a timed end on it can
        # cut a running match short, so MC never ends an adopted match on the clock; the phones end
        # themselves, or the operator presses END.
        if (self.phase == "live" and tl and not self.is_adopted()
                and now >= head["go_live_t"] + tl * 1000 + 5000):
            self.end_reason = "time"         # A6.1: the clock every phone ran; it is not re-derived
            self._finish()

    def recap(self, now: int | None = None) -> RecapView | None:
        sc = self._m().scorer
        if sc:
            self._mark_flushed_live()
            # F206: in RECAP the stations must be the rows frozen at the whistle, not whatever the
            # (possibly re-armed) stations report right now (`_restore_recap` has the same fix).
            stations = self._m().frozen_stations if self.phase == "recap" else None
            r = self._scorer_recap(sc, stations)             # A6: live recap gets the row too, not just the final one
            if self.phase != "recap":
                r["provisional"] = True
            r.update(self.settling(now))     # advisory only — never gates, see settling()
            if self.phase == "recap":
                r["sync"] = self._recap_sync(r["winner"], r.get("stations") or [])
                if r["sync"]["pending"]:
                    r["winner"] = None
            return r
        return self.last_recap

    def finalise_recap(self) -> dict:
        """F596: the operator releases the result despite missing phones."""
        if self.phase != "recap" or self.match is None or self.match.scorer is None:
            raise ValueError("no match in RECAP to finalise")
        if not self.match.finalised:
            self.match.finalised = True
            if not self.match.released:
                self.match.release_pending = True
                self.match.release_reason = "finalise"
            self.match.released = True
            self.recap()  # capture the winner shown when the wait first ends
            self._changed()
            self.persist_now()
        return {"ok": True}

    @staticmethod
    def _human_age(ms: int) -> str:
        """`1093m32s` is not a duration anyone can read. Give it the right unit."""
        s = max(0, ms // 1000)
        if s < 60:
            return f"{s}s"
        if s < 3600:
            return f"{s // 60}m"
        if s < 86400:
            return f"{s // 3600}h{(s % 3600) // 60:02d}m"
        return f"{s // 86400}d{(s % 86400) // 3600:02d}h"

    def _mark_flushed_live(self) -> None:
        """A node that is CONNECTED, fresh, and reports pending == 0 has nothing left to flush — count its
        player as flushed even if it never sent a single fact (2026-08-26: a zero-event match stayed
        PROVISIONAL forever with the phone sitting right there)."""
        sc = self._m().scorer
        if not sc:
            return
        now = self.now_ms()
        for pid, st in sc.stats.items():
            if st.flushed:
                continue
            p = self.players.get(pid) or {}
            nv = self.nodes.get(p.get("node_id") or "", {})
            fresh = nv and (now - nv.get("last_seen_ms", 0)) < 30_000
            # F633: a node that still owes facts for the match (its hello's count, which the node view never holds) is
            # not flushed, whatever its last status said.
            if fresh and nv.get("pending") == 0 and not self._sync_owes(p.get("node_id") or ""):
                st.flushed = True

    def settling(self, now: int | None = None) -> dict:
        """Which bound nodes have NOT been heard from since the whistle (A8, field 2026-08-30).

        Tony: *"it kinda was showing the final results as if it was final and then it finally popped up
        and the totals changed."* `provisional` could not have caught that — `Scorer.ingest` marks a
        player flushed on their FIRST event, so anyone who fired a shot is flushed from second one and
        `missing()` is empty well before the end. The totals moved because late facts were still
        arriving, which is a different question: *has every node reported since the match ended?*

        This is deliberately ADVISORY and additive — it gates nothing. An earlier attempt folded this
        condition into `_mark_flushed_live` instead, which left a phone that went quiet at the whistle
        permanently un-flushable and the recap permanently PROVISIONAL. Never gate on this.
        """
        sc = self._m().scorer
        if not sc or sc.end_t is None:
            return {"settling": False, "awaiting": [], "since_end_ms": None}
        # F664: a snapshot passes its own `now`, so `t - since_end_ms` is exactly `end_t`. A second clock read here
        # drifted a few ms per snapshot, and a length near a half second rounded differently on each one.
        end_t = sc.end_t
        now = self.now_ms() if now is None else now
        if now < end_t:
            return {"settling": False, "awaiting": [], "since_end_ms": None}
        awaiting = [p["player_id"] for p in self.players.values()
                    if p.get("node_id")
                    and self.nodes.get(p["node_id"] or "", {}).get("last_seen_ms", 0) < end_t]
        return {"settling": bool(awaiting), "awaiting": awaiting, "since_end_ms": now - end_t}

    def _roll_forward_from_recap(self) -> bool:
        """In RECAP, start the next match: roster kept, config kept (same mode and settings).

        Tony, 2026-09-16: "why? just make a new one". MC rolls on the operator's FIRST action for the next
        match (NEXT MATCH, a config edit, LOAD, a push, a phase move), never at the whistle itself. The
        debrief keeps everything it reads while nobody has moved on, and a roll hides nothing that must
        outlive it: `new_session` keeps the finished scorer for late facts and the A42 end watch."""
        if self.phase != "recap":
            return False
        self._refuse_pending_roll()
        self.new_session(keep_roster=True)
        return True

    def _refuse_pending_roll(self) -> None:
        recap = self.recap() if self.phase == "recap" else None
        if recap and (recap.get("sync") or {}).get("pending"):
            raise ConflictError("Finalise the result first.")

    def next_match(self) -> dict:
        """`POST /api/match/next`: RECAP's NEXT MATCH. Roll forward, then LOAD the same game, so the operator
        lands on GAMES with the game loaded and one tap from KIT. LOAD's own rule (it never writes a gun,
        and it keeps the operator on GAMES) is unchanged."""
        if self.in_play():
            raise ConflictError(f"the match is {self.phase.upper()} — END it before starting the next one")
        self._roll_forward_from_recap()
        return self.load_game()

    def _retire_scorer(self) -> None:
        """Keep the finished scorer for late facts, with every callback muted: a fact for an old match
        must never cue a gun, write the new match's feed, raise an alert or end anything."""
        sc = self._m().scorer
        if sc is None:
            return
        self._wire(sc, live=False)
        if self.match is not None:
            self.retired = self.match.retire()

    def _ingest_retired(self, nid: str, events: list[Event], t_recv: int) -> None:
        """A late fact for the match the operator rolled past goes to THAT match's recap (2026-09-16).

        The fact is already in the store under its own match_id (`_log`). This re-takes the finished
        recap, rewrites its archive row (the RECAP history picker) and the A34 ledger (what a late phone
        is told). The field is not re-told: every phone was sent the new match's `assign` at the roll.
        A frag-cap END cannot move any more (A24/M2 `_reconcile_end` runs in RECAP only)."""
        retired = self.retired
        sc = retired.scorer if retired is not None else None
        if retired is None or sc is None or sc is self._m().scorer:
            return
        mid = sc.match_id
        moved = False
        for ev in events:
            if isinstance(ev, dict) and not self._scores_possession(nid, ev, retired.evicted):
                continue
            if isinstance(ev, dict) and ev.get("match_id") == mid:
                moved = sc.ingest(nid, cast(Event, dict(ev)), t_recv, seq=ev.get("seq")) not in ("dup", "ignored", "parked") or moved
        if not moved:
            return
        try:
            recap = self._scorer_recap(sc, retired.frozen_stations)
            if mid in self._ended:
                self._ended[mid]["recap"] = recap
            if self.store:
                self._archive("match_ended", mid, recap, sc.end_t)   # F560
        except Exception:
            import logging
            logging.getLogger("brx.mc").exception("late-fact re-store for a retired match failed (play continues)")
        self._changed()

    def new_session(self, keep_roster: bool = True) -> None:
        self._refuse_pending_roll()
        # O7: a failure for a row that is STILL missing is real and stays; one whose row exists now is pruned.
        for mid in list(self._archive_failures):
            try:
                if self.store and self.store.has_match(mid):
                    self._archive_failures.pop(mid, None)
            except Exception:
                pass
        head = self._m().head
        if head and self.in_play():
            self._record_ended(head.get("match_id"), None, self._m().played)   # A34
        # 2026-09-16: leaving a finished match with the roster kept is the NEXT MATCH, and the finished
        # match is still being delivered: late facts (`_ingest_retired`), the A42 end watch and the A34
        # re-tell ledger all carry across. A FRESH SESSION drops them, as before.
        rolling = keep_roster and self.phase == "recap"
        # F595: each match gets its own tries, so a tunnel that died after the last one restarts at kit.
        # The operator's OFF outlives NEXT MATCH and ends with a fresh session (or an MC restart).
        self._tunnel_auto_fired = set()
        self._tunnel_auto = None
        if not rolling:
            self._tunnel_operator_off = False
        if rolling:
            self._retire_scorer()
        else:
            # The old retired evicted set survived this path, but no reader used it without its scorer.
            self.retired = None
            self.match = None
        self.session_id = uuid.uuid4().hex[:8]
        self._set_phase("muster")
        if self.match is not None:
            self.match.clear_active()
        self.lobby_pushed = False              # F337 (d): before the re-send, or a pushed game would keep the lock
        self.station_registry.arm_stations(relock=True)         # A58: a new session ends any match: lock_s 0
        self.last_recap = None
        self.end_reason = None
        self._score_pushed = {}
        self._result_pushed = {}
        if self.match is not None:
            self.match.departed_stations = {}
        self.feed = []
        self.lobby_pushed = False
        self.game_loaded = False          # ...and the announced game goes with it
        self.game_cfg = None
        self.game_sent = {}
        self._game_retry_t = {}
        self.acks = {}
        self.bundles = {}
        self._head_sent_t = {}
        # A36 — RECAP → NEXT MATCH is a DETERMINISTIC RESET. Nothing about the last game may be
        # carried into this one, and with `lobby_pushed` false above, `start()` refuses until a FULL
        # fresh head has been pushed to every gun (`_resend`'s config leg is gated on the same flag,
        # so there is no incremental path back in either). `_pinned_hit_plan` in particular used to
        # survive: it is cleared in `push_config`, which made the invariant true by luck rather than
        # by statement, and one caller compiling before that would have re-used the last match's
        # plan (A17: a rekeyed cell on one gun with no row on another drops those hits in silence).
        self._pinned_hit_plan = None
        self._repush_pending = False
        self._pool_faults = {}
        self._pool_ambers = {}
        for nv in self.nodes.values():
            for k in ("pool_life_t", "pool_life_judged", "pool_life_hit", "pool_life_n",
                      "pool_amber_pending", "config_id"):
                nv.pop(k, None)
        self.trying = {}
        self.browsing = {}
        self.synced_at_lobby = {}
        self.clock_watch.clear_all()
        # A34: who we have already told to END. Never pruned and never cleared, an entry from the last
        # session could suppress a legitimate reconcile in this one -- and a phone still out on the field
        # holding the old match is exactly the case a NEW session is most likely to meet.
        #
        # 2026-09-16: except on a roll. A roll can come seconds after the whistle, and clearing the ledger
        # there would make the heartbeat re-tell and the A42 retry push in the same breath.
        if not rolling:
            self._stale_told = {}
            # A42: a new session ends the last watch. A ROLL does not: `_schedule` ends it at the next
            # START, the same as a match that never left RECAP, and the ~137 s ladder is often still going.
            self._end_delivery, self._end_delivery_told = {}, None
        if keep_roster:
            for p in self.players.values():
                p["ready"] = False
            # tell every bound node the new session exists — without this the HUD sat on MATCH COMPLETE
            # forever after NEW MATCH (Tony, 2026-08-26): a fresh assign resets the node to KITTED.
            for p in self.players.values():
                if p.get("node_id"):
                    try:
                        self.net.push(p["node_id"], "assign", self._assign_body(p))
                    except Exception:
                        pass
        else:
            self.players = {}
            self.standby = {}
            self.node_player = {}
            for nv in self.nodes.values():
                nv.pop("player_id", None)
            self.restored_from = None      # F142: FRESH SESSION is the answer to the restore notice
            # O1: ...and to the failed-restore notice, unless saving is still OFF (the bad file could not be
            # moved aside): that fact must stay on the board for the rest of the run.
            if self.restore_failed and self.restore_failed.get("kept") is not None:
                self.restore_failed = None
            # F364: a fresh session hands ids out from 1 again; a station still assigned keeps its own.
            self.station_registry.reset_for_session()  # NEXT MATCH keeps departures; a FRESH SESSION clears them
        self._changed()
        if keep_roster:
            self.persist_now()                       # roster survives a crash right after NEW MATCH
        elif self._persist_path:
            self._persist_dirty = False              # nothing to flush — and remove the file LAST so
            # our own _changed can't resurrect it. A demo session never removes a real session's file (Opus r1).
            if not (self.demo_session and SnapshotCodec._holds_real_session(self._persist_path)):
                try: self._persist_path.unlink(missing_ok=True)
                except Exception: pass

    # ---------- snapshot ----------
    def _live_view(self, now: int) -> LiveView | None:
        sc = self._m().scorer
        if not sc or self.phase not in ("armed", "live", "recap"):
            return None
        time_limit_s = self.config.get("time_limit_s")
        if time_limit_s is None:
            raise RuntimeError("active scorer has no time limit")
        view: LiveView = {"match_id": sc.match_id, "go_live_t": sc.go_live_t,
                          "time_limit_s": time_limit_s, "ends_t": sc.go_live_t + time_limit_s * 1000,
                          "score": sc.team_scores(),
                          "rows": self._with_operator(self._with_pool_stale(sc.live_rows(
                              now, {nid: nv.get("last_seen_ms", 0) for nid, nv in self.nodes.items()}, self.node_player)),
                              sc.match_id)}
        if self.phase == "live" and self.is_adopted() and self._phones_ended(sc.match_id):
            view["phones_ended"] = True
        # Visual QA H2 (2026-09-23): an objective match is won on possession, so the board needs the
        # tally the recap already has. Read-only, and absent until a node reports one.
        if (poss := sc.possession()) is not None:
            view["possession"] = poss
        return view

    def _note_protect(self, nid: str, events: list[Event]) -> None:
        """F289 (Tony, 2026-09-23): a `respawn` or infection `team_change` fact with `protect_ms > 0`
        says the phone armed spawn protection and owes the write that ends it. Only the phone lifts it,
        so a phone that dies inside the window leaves the gun unhittable. Facts go out at once, so MC
        learns of the window even when no status follows. A later status restates the truth either way:
        a replayed batch only reaches MC from a phone that is back, and its next heartbeat corrects this."""
        sc = self._m().scorer
        mid = sc.match_id if sc else None
        for ev in events:
            ms = ev.get("protect_ms")
            if (ev.get("type") in ("respawn", "team_change") and mid and ev.get("match_id") == mid
                    and isinstance(ms, int) and not isinstance(ms, bool) and ms > 0):
                self._node_view(nid)["protect_owed"] = True

    def _with_pool_stale(self, rows: list[LiveRow]) -> list[LiveRow]:
        """F208: stamp each LIVE row with its node's `pool_stale` claim, only while the node makes one.
        F264: also stamps `cure`, the node's own outcome, the same way.
        F272: stamps the positive `gun_locked` verdict; absence remains absent for older clients.
        F289: stamps `possibly_protected` on a stale row whose phone still owed the end of protection."""
        pid_node = {pid: nid for nid, pid in self.node_player.items()}
        for row in rows:
            nv = self.nodes.get(pid_node.get(row["player_id"], ""), {})
            if nv.get("pool_stale"):                     # `_on_status` keeps only a valid claim
                row["pool_stale"] = nv["pool_stale"]
                if "pool_stale_ms" in nv:
                    row["pool_stale_ms"] = nv["pool_stale_ms"]
            if nv.get("cure"):                            # F264: same gate, `_on_status` keeps only a valid claim
                row["cure"] = nv["cure"]
            if nv.get("gun_locked") is True:               # F272: strict true-only gate from `_on_status`
                row["gun_locked"] = True
            # F289: only for a phone MC can no longer hear. A connected phone ends its own protection
            # within seconds, so flagging it would cry wolf on every respawn.
            if row["status"] == "stale" and nv.get("protect_owed") is True:
                row["possibly_protected"] = True
        return rows

    def _start_view(self, now: int) -> StartView | None:
        if not self._m().head:
            return None
        per_node: dict[str, StartNodeView] = {}
        for nid, pid in self.node_player.items():
            nv = self.nodes.get(nid, {})
            raw_arm_state = nv.get("arm_state")
            arm_state = raw_arm_state if is_arm_state(raw_arm_state) else "idle"
            raw_t_minus = nv.get("t_minus_ms")
            per_node[pid] = {"arm_state": arm_state,
                             "t_minus_ms": raw_t_minus if type(raw_t_minus) is int else None,
                             "synced": nv.get("synced") is True,
                             "last_seen_ms": now - nv.get("last_seen_ms", 0)}
        body = self._start_body()
        return {"match_id": body["match_id"], "go_live_t": body["go_live_t"],
                "config_id": body["config_id"], "seq": body["seq"],
                "countdown_s": body["countdown_s"], "per_node": per_node}

    def _snapshot_config(self) -> ConfigView:
        """The served config is complete even though request-side GameConfig permits omissions."""
        if "loadout_policy" not in self.config:
            raise RuntimeError("served config is missing its normalized loadout policy")
        # F653 review: the console reads its rules line and editor pool from this policy, so a hidden id in it
        # is served as the remap the server enforces (only then: an unaffected config is served as stored).
        pol = _pieces.drop_retired_policy(self.config["loadout_policy"])
        if pol is not self.config["loadout_policy"]:
            return cast(ConfigView, {**self.config, "loadout_policy": pol})
        return cast(ConfigView, self.config)

    def _snapshot_kit(self, kitted: int) -> KitView:
        return {"kitted": kitted, "total": len(self.players), "trying": dict(self.trying),
                "browsing": dict(self.browsing)}

    def _updating(self) -> int:
        """F178 (Tony, 2026-09-23): READY stays the player's intent, and this is the part of it ARM
        (`start()`) will still refuse on. A READY player with a phone bound whose gun has not answered the head
        MC pushed: no ack yet, or an ack for an older `config_id` (`_refuse_stale_ack`). A refused
        `{ok: false}` ack is a red on the board, not an update in flight, so it is not counted."""
        if not self.lobby_pushed:
            return 0
        return sum(1 for pid, p in self.players.items()
                   if p.get("ready") and p.get("node_id")
                   and (pid not in self.acks or self._stale_ack_id(pid)))

    def _snapshot_lobby(self) -> LobbyView:
        return {"ready": sum(1 for p in self.players.values() if p["ready"]),
                "updating": self._updating(),
                "total": len(self.players), "pushed": self.lobby_pushed,
                "acks": cast(dict[str, LobbyAck], self.acks), "all_acked": self.all_acked()}

    def _snapshot_game(self) -> GameAnnouncementView:
        config_id = self.game_cfg
        view: GameAnnouncementView = {"loaded": self.game_loaded, "sent": self.game_sent_n(),
                                      "total": len(self.players)}
        if config_id is not None:
            view["config_id"] = config_id
        return view

    def _snapshot_options(self) -> SessionOptions:
        return cast(SessionOptions, dict(self.options))

    def _snapshot_feed(self) -> list[SnapshotFeedRow]:
        return cast(list[SnapshotFeedRow], self.feed[:50])

    def snapshot(self) -> State:
        now = self.now_ms()
        kitted = sum(1 for p in self.players.values() if p.get("node_id"))
        self._prune_browsing()
        live = self._live_view(now)
        start = self._start_view(now)
        end_delivery = self._end_delivery_view()        # A42: absent until a match has ended
        nodes: list[NodeView] = []
        for nv in self.nodes.values():
            # The node record stores an absolute receive timestamp; the public view exposes only its
            # age, and excludes internal bookkeeping such as `reach_claimed`.
            row = cast(NodeView, {
                key: nv[key] for key in (
                    "node_id", "node_type", "arm_state", "synced", "gun_name", "gun_tail", "player_id",
                    "preflight", "battery", "fw", "hp", "armor", "ammo", "alive", "pending", "app_ver",
                    "platform", "transport", "has_pub", "log", "reach", "last_reach", "pool_stale", "pool_stale_ms", "cure",
                    "gun_locked") if key in nv
            })
            if (lost := self._node_loss(nv, "outbox")) > 0:
                row["outbox_lost"] = lost
            if (lost := self._node_loss(nv, "claims")) > 0:
                row["claims_dropped"] = lost
            row.setdefault("node_id", "")
            row.setdefault("node_type", "phone")
            row.setdefault("arm_state", "idle")
            row.setdefault("synced", False)
            row["last_seen_ms"] = now - nv.get("last_seen_ms", 0)
            # 2026-09-19: MC's own freshness judgement (the net layer's `stale`, STALE_AFTER_MS = 8 s),
            # not left for the console to re-derive from `last_seen_ms` with a threshold of its own
            # invention -- three different ones had grown up in `webapp/mc/src` (8 s, 60 s, and none at
            # all), and none of them agreed with the one MC already computes.
            row["stale"] = bool(nv.get("stale"))
            nodes.append(row)
        failing = {part: v for part, track in (("store", self._store_failures), ("snapshot", self._snapshot_failures))
                   if (v := track.view())}
        if (av := self._archive_view()) is not None:
            failing["archive"] = av
        state: State = {"session_id": self.session_id, "phase": self.phase, "t": now, "lan": self._lan_view(),
                "coverage": self.coverage(),                    # A28.4: derived, not asserted
                "mc_confidence": self.mc_confidence(),          # A11.5: gates MC-driven global-state events
                "nodes": nodes,
                "stations": self.station_registry.stations_view(), "game_byte": self._game_byte(),   # A13.5: the ITEMS panel
                "station_departures": self.station_registry.departures_view(),            # bench 2026-10-02
                "readiness": self.readiness(), "config": self._snapshot_config(), "config_errors": self.config_errors,
                "options": self._snapshot_options(),      # A25: session options (log_sync)
                "versions": self.versions(),        # A29: the muster version header
                # F402 item 2: appended fresh here, never cached in `self.config_warnings` (see
                # `StationRegistry.koth_hill_offline_warning`'s docstring) -- a silent station going quiet has no edit
                # to re-run `_validate()` on.
                "config_warnings": self.config_warnings + self.station_registry.koth_hill_offline_warning(),
                "players": list(self.players.values()), "teams": self.teams,
                "standby": list(self.standby.values()),      # STANDBY: parked players, never counted above
                "kit": self._snapshot_kit(kitted),
                "loadout_pool": self.loadout_pool(),
                "game_pick": self.game_pick,
                "lobby": self._snapshot_lobby(),
                # LOAD: the GAME the phones have been told about. `loaded` is what the GAMES tab keys
                # its ACTIVE GAME CONFIG state on -- `lobby.pushed` no longer becomes true at LOAD,
                # which is the whole point of the split. `sent` is DELIVERY (see `load_game`).
                # `config_id` is `game_cfg`, the game that was ANNOUNCED -- NOT the live one. The two
                # diverge the moment a head is re-pushed without a re-announcement (a re-team after the
                # lobby push mints a fresh id: `_fresh_head_repush`), and reporting the live id here
                # made this block say the phones had been told about a game that never left MC.
                # ABSENT, not null, when nothing has been announced: the UI contract is
                # `config_id?: string` and "no announcement" is the absence, not an id.
                "game": self._snapshot_game(),
                "sync": self.sync_summary(),      # the pre-arm "is the field in sync" summary
                "start": start, "live": live, "recap": self.recap(now) if self.phase in ("live", "recap") else None,
                "notices": self._notices(),      # A31: standing host lines (absent keys = nothing to say)
                "feed": self._snapshot_feed()}
        if self.last_match is not None:
            state["last_match"] = self.last_match
        if self.restored_from is not None:
            state["restored_from"] = self.restored_from
        if self.restore_failed is not None:
            state["restore_failed"] = self.restore_failed
        armory_corrupt = self.armory.corrupt
        if armory_corrupt:
            state["armory_corrupt"] = armory_corrupt
        bench_volume = self.compiler.bench_volume
        if bench_volume is not None:
            state["bench_volume"] = bench_volume
        if end_delivery is not None:
            state["end_delivery"] = end_delivery
        orphan = self.orphan_match_view()
        if orphan is not None:
            state["orphan_match"] = orphan
        # O7/O8: absent = healthy. Each is a streak that ends at the next success.
        if failing:
            state["not_saving"] = cast(NotSavingView, failing)
        if (tick_failing := self._tick_failures.view()) is not None:
            state["ticker_failing"] = cast(FailureView, tick_failing)
        if self._join_error:
            state["join_error"] = {"error": self._join_error, "ws_url": self.lan.get("ws_url", "")}
        # S50 build 4: the SAME resolved perk numbers `FrameBundle.perk_effects` carries, per player,
        # for the console — `Compiler.perk_effects_resolved()` is the one arithmetic both read, so the
        # two can never disagree. Absent players carry no perk; the whole key absent when nobody does.
        pe_map = {pid: pe for pid, p in self.players.items()
                  if (pe := self.compiler.perk_effects_resolved(self.config, p)) is not None}
        if pe_map:
            state["perk_effects"] = pe_map
        return state
